#!/usr/bin/python3
"""Provision (or inspect, or non-destructively repair) the optional creative SSD of a Cue appliance (ADR 0044).

    provision_creative_ssd.py --serial SERIAL --model MODEL --size-bytes N            # check only: discover, validate, print the plan
    sudo provision_creative_ssd.py --serial ... --model ... --size-bytes ... --apply   # execute the plan (fresh disk only)
    sudo provision_creative_ssd.py --serial ... --model ... --size-bytes ... --repair  # fix configuration of an existing CUE-CREATIVE

Sequence (every step is a function; nothing destructive happens before step 4 is complete):
  1 DISCOVER   read-only facts about the block devices, mounts, swap, holders, fstab, the mount point and the service account
  2 VALIDATE   refuse unless every safety fact is positively established (a fact that cannot be established is a refusal)
  3 PLAN       one complete plan, identified by device numbers, never by /dev names
  4 REFUSE     any unsafe, ambiguous or unknown condition ends the run with exit code 2 and no change
  5 APPLY      prepare the mount point and fstab text, re-validate the target, then wipe, partition, format (UUID chosen up front),
               write fstab (backup first, validated, atomic), mount
  6 VERIFY     the mounted filesystem is the new partition of the target disk, has the planned UUID, is not the primary filesystem
  7 CONFIGURE  ownership and directories, only through a descriptor whose device was verified
  8 FINAL      service-user write, trim, Cue service unchanged

An already provisioned CUE-CREATIVE filesystem is never reformatted: it is reported, and `--repair` fixes the fstab entry, the mount
point protection and the mount without touching its content. There is no reformat option.

If a failure happens after formatting but before the configuration is complete the disk carries a valid, empty ext4 filesystem labelled
CUE-CREATIVE; nothing else was changed (fstab is replaced atomically or not at all). Re-run with `--repair`.

Disk selection is by exact serial number (read from udev), then model substring, exact size, non-rotational, non-removable ATA topology.
The serial is an argument and is never stored in the repository. The tool never touches another disk, installs nothing, and neither
stops nor restarts a service.
"""
import argparse
import os
import re
import stat
import subprocess
import sys
import time
import uuid as uuidlib
from dataclasses import dataclass, field

MOUNT_POINT = '/srv/cue/creative'
LABEL = 'CUE-CREATIVE'
AREAS = ('durable', 'resources', 'disposable')
SYSTEM_PATHS = ('/', '/boot', '/boot/efi', '/var/lib/cue', '/opt/cue', '/etc/cue')
FSTAB = '/etc/fstab'
OPTIONS = ('noatime', 'nodev', 'nosuid', 'nofail', 'x-systemd.device-timeout=10s', 'x-systemd.mount-timeout=10s')
REQUIRED_COMMANDS = ('lsblk', 'udevadm', 'wipefs', 'parted', 'mkfs.ext4', 'chattr', 'lsattr', 'mount', 'findmnt', 'runuser')
OPTIONAL_COMMANDS = ('fstrim', 'systemctl')
SERVICE_USER = 'cue'


class Refusal(Exception):
    """A safety fact is unsafe, ambiguous or unknown. Nothing was changed."""

    def __init__(self, code, message):
        super().__init__(f'{code}: {message}')
        self.code, self.message = code, message


class Failure(Exception):
    """A step failed after it had begun."""


# --------------------------------------------------------------------------------------------------------------------------
# The system adapter: every read and every mutation the tool performs. Tests substitute a fake; nothing else touches the host.
# --------------------------------------------------------------------------------------------------------------------------
class System:
    DESTRUCTIVE = ('wipefs', 'partition', 'mkfs')
    MUTATING = DESTRUCTIVE + ('make_mount_point', 'protect_mount_point', 'unprotect_mount_point', 'backup_fstab', 'write_fstab',
                              'daemon_reload', 'mount', 'configure_root')

    # reads
    def euid(self) -> int: raise NotImplementedError
    def commands(self) -> set: raise NotImplementedError                  # names of the required commands that are available
    def user_exists(self, name) -> bool: raise NotImplementedError
    def block_devices(self) -> list: raise NotImplementedError            # flat list of dicts, see RealSystem
    def mountinfo(self) -> list: raise NotImplementedError                # [{'majmin','target','fstype','source'}] in mount order
    def swap_devices(self) -> set: raise NotImplementedError              # {'maj:min'} (None entry: a swap file whose device is unknown)
    def holders(self, majmin) -> list: raise NotImplementedError          # names of device-mapper, md and similar holders
    def whole_disks_of(self, majmin) -> set: raise NotImplementedError    # {'maj:min'} of the physical disks backing a device (OSError)
    def path_device(self, path) -> str | None: raise NotImplementedError  # 'maj:min' of the filesystem holding an existing path
    def fstab_text(self) -> str: raise NotImplementedError
    def resolve_spec(self, spec) -> str | None: raise NotImplementedError  # fstab spec (UUID=, LABEL=, PARTUUID=, /dev/..) -> 'maj:min'
    def verify_fstab(self, text) -> str | None: raise NotImplementedError  # None when acceptable, else a message
    def inspect_path(self, path) -> dict: raise NotImplementedError       # exists, symlink, isdir, entries, immutable, unsafe_component
    def inspect_root(self, path) -> dict: raise NotImplementedError       # owner, group, mode, areas (after mounting)
    def service_pid(self, unit) -> str | None: raise NotImplementedError
    def trim_timer(self) -> str: raise NotImplementedError
    def now(self) -> str: raise NotImplementedError
    # mutations
    def make_mount_point(self, path) -> None: raise NotImplementedError
    def protect_mount_point(self, path) -> None: raise NotImplementedError      # chattr +i while unmounted
    def unprotect_mount_point(self, path) -> None: raise NotImplementedError    # only to undo a protection this run added
    def wipefs(self, disk_path) -> None: raise NotImplementedError
    def partition(self, disk_path) -> None: raise NotImplementedError
    def settle(self) -> None: raise NotImplementedError
    def mkfs(self, part_path, label, fs_uuid) -> None: raise NotImplementedError
    def backup_fstab(self) -> str: raise NotImplementedError
    def write_fstab(self, text) -> None: raise NotImplementedError
    def daemon_reload(self) -> None: raise NotImplementedError
    def mount(self, path) -> None: raise NotImplementedError
    def configure_root(self, path, expected_majmin, user, areas) -> None: raise NotImplementedError
    def service_write_test(self, user, path) -> None: raise NotImplementedError
    def fstrim(self, path) -> str: raise NotImplementedError


SEARCH_PATH = '/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin'


def _run(argv, check=True, input=None):
    """Fixed argument vectors only (never a shell), a fixed search path (a sudo environment may lack /usr/sbin)."""
    env = {**os.environ, 'PATH': SEARCH_PATH, 'LC_ALL': 'C'}
    try:
        r = subprocess.run(argv, capture_output=True, text=True, input=input, env=env)
    except OSError as e:
        raise Failure(f'{argv[0]} could not be run: {e}')
    if check and r.returncode != 0:
        raise Failure(f'{argv[0]} failed ({r.returncode}): {(r.stderr or r.stdout).strip()[:300]}')
    return r


def _majmin(st_rdev):
    return f'{os.major(st_rdev)}:{os.minor(st_rdev)}'


class RealSystem(System):
    def euid(self): return os.geteuid()

    def commands(self):
        return {c for c in REQUIRED_COMMANDS + OPTIONAL_COMMANDS
                if any(os.access(os.path.join(d, c), os.X_OK) for d in SEARCH_PATH.split(':'))}

    def user_exists(self, name):
        return _run(['id', '-u', name], check=False).returncode == 0

    def block_devices(self):
        import json
        cols = 'NAME,KNAME,PATH,MAJ:MIN,TYPE,SIZE,MODEL,ROTA,RM,PKNAME,FSTYPE,LABEL,UUID,PTTYPE'
        data = json.loads(_run(['lsblk', '-J', '-b', '-o', cols]).stdout)
        flat = []

        def walk(node, parent=None):
            flat.append({'kname': node.get('kname'), 'path': node.get('path'), 'majmin': node.get('maj:min'), 'type': node.get('type'),
                         'size': int(node['size']) if node.get('size') is not None else None, 'model': node.get('model'),
                         'rota': node.get('rota'), 'rm': node.get('rm'), 'pkname': parent or node.get('pkname'),
                         'fstype': node.get('fstype'), 'label': node.get('label'), 'uuid': node.get('uuid'), 'pttype': node.get('pttype')})
            for ch in node.get('children', []) or []:
                walk(ch, node.get('kname'))
        for n in data.get('blockdevices', []):
            walk(n)
        for d in flat:
            if d['type'] == 'disk':
                props = {}
                for line in _run(['udevadm', 'info', '-q', 'property', '-n', d['path']], check=False).stdout.splitlines():
                    k, _, v = line.partition('=')
                    props[k] = v
                d['serial'] = props.get('ID_SERIAL_SHORT')
                d['bus'] = props.get('ID_BUS')
                d['id_path'] = props.get('ID_PATH')
        return flat

    def mountinfo(self):
        out = []
        with open('/proc/self/mountinfo') as f:
            for line in f:
                left, _, right = line.rstrip('\n').partition(' - ')
                a, b = left.split(' '), right.split(' ')
                out.append({'majmin': a[2], 'target': a[4].encode().decode('unicode_escape'), 'fstype': b[0], 'source': b[1]})
        return out

    def swap_devices(self):
        out = set()
        with open('/proc/swaps') as f:
            for line in list(f)[1:]:
                p = line.split()[0]
                st = os.stat(p)
                out.add(_majmin(st.st_rdev) if stat.S_ISBLK(st.st_mode) else _majmin(st.st_dev))
        return out

    def holders(self, majmin):
        base = f'/sys/dev/block/{majmin}/holders'
        try:
            return sorted(os.listdir(base))
        except FileNotFoundError:
            return []

    def whole_disks_of(self, majmin):
        seen, out, todo = set(), set(), [majmin]
        while todo:
            mm = todo.pop()
            if mm in seen:
                continue
            seen.add(mm)
            real = os.path.realpath(f'/sys/dev/block/{mm}')
            if not os.path.isdir(real):
                raise OSError(f'cannot resolve block device {mm}')
            slaves = os.path.join(real, 'slaves')
            if os.path.isdir(slaves) and os.listdir(slaves):
                for s in os.listdir(slaves):
                    with open(os.path.join(slaves, s, 'dev')) as f:
                        todo.append(f.read().strip())
                continue
            if os.path.exists(os.path.join(real, 'partition')):
                real = os.path.dirname(real)
            with open(os.path.join(real, 'dev')) as f:
                out.add(f.read().strip())
        return out

    def path_device(self, path):
        try:
            return _majmin(os.stat(path).st_dev)
        except OSError:
            return None

    def fstab_text(self):
        with open(FSTAB) as f:
            return f.read()

    def resolve_spec(self, spec):
        spec = spec.strip()
        m = re.fullmatch(r'(UUID|LABEL|PARTUUID|PARTLABEL)=(.+)', spec)
        path = {'UUID': '/dev/disk/by-uuid/', 'LABEL': '/dev/disk/by-label/', 'PARTUUID': '/dev/disk/by-partuuid/',
                'PARTLABEL': '/dev/disk/by-partlabel/'}[m.group(1)] + m.group(2).strip('"') if m else spec
        if not path.startswith('/dev/'):
            return None
        try:
            return _majmin(os.stat(path).st_rdev)
        except OSError:
            return None

    def verify_fstab(self, text):
        import tempfile
        with tempfile.NamedTemporaryFile('w', suffix='.fstab') as t:
            t.write(text)
            t.flush()
            r = _run(['findmnt', '--verify', '--tab-file', t.name], check=False)
        text_out = r.stdout + r.stderr
        m = re.search(r'(\d+) parse errors?', text_out)
        if r.returncode not in (0, 1) or m is None:
            return f'findmnt --verify gave no usable verdict (exit {r.returncode})'
        if int(m.group(1)) > 0:
            return f'{m.group(1)} parse error(s)'
        # an error is acceptable only when it says that a SOURCE is not present now (the planned filesystem does not exist yet)
        bad = [l.strip() for l in text_out.splitlines() if l.strip().startswith('[E]')
               and not re.search(r'unreachable|cannot find|does not exist|no such', l, re.I)]
        return '; '.join(bad)[:300] or None

    def inspect_path(self, path):
        out = {'path': path, 'unsafe_component': None}
        cur = ''
        for part in [p for p in path.split('/') if p]:
            cur += '/' + part
            try:
                st = os.lstat(cur)
            except FileNotFoundError:
                break
            if stat.S_ISLNK(st.st_mode):
                out['unsafe_component'] = cur
                break
        try:
            st = os.lstat(path)
        except FileNotFoundError:
            out.update(exists=False, symlink=False, isdir=False, entries=[], immutable=False, dev=None)
            return out
        out.update(exists=True, symlink=stat.S_ISLNK(st.st_mode), isdir=stat.S_ISDIR(st.st_mode), dev=_majmin(st.st_dev), entries=[])
        if stat.S_ISDIR(st.st_mode) and not stat.S_ISLNK(st.st_mode):
            try:
                out['entries'] = sorted(os.listdir(path))
            except PermissionError:
                out['entries'] = None                      # unknown: a refusal wherever emptiness matters
        la = _run(['lsattr', '-d', path], check=False).stdout.split()
        out['immutable'] = bool(la) and 'i' in la[0]
        return out

    def inspect_root(self, path):
        import grp
        import pwd
        st = os.stat(path)
        out = {'owner': pwd.getpwuid(st.st_uid).pw_name, 'group': grp.getgrgid(st.st_gid).gr_name, 'mode': stat.S_IMODE(st.st_mode),
               'dev': _majmin(st.st_dev), 'areas': {}}
        for a in AREAS:
            try:
                s = os.stat(os.path.join(path, a))
                out['areas'][a] = (pwd.getpwuid(s.st_uid).pw_name, stat.S_IMODE(s.st_mode))
            except FileNotFoundError:
                out['areas'][a] = None
        return out

    def service_pid(self, unit):
        r = _run(['systemctl', 'show', unit, '-p', 'MainPID', '--value'], check=False)
        return r.stdout.strip() or None

    def trim_timer(self):
        return _run(['systemctl', 'is-enabled', 'fstrim.timer'], check=False).stdout.strip() or 'unknown'

    def now(self):
        return time.strftime('%Y%m%d%H%M%S')

    def make_mount_point(self, path):
        os.makedirs(path, mode=0o755, exist_ok=True)

    def protect_mount_point(self, path):
        _run(['chattr', '+i', path])

    def unprotect_mount_point(self, path):
        _run(['chattr', '-i', path])

    def wipefs(self, disk_path):
        _run(['wipefs', '--all', disk_path])

    def partition(self, disk_path):
        _run(['parted', '--script', '--align', 'optimal', disk_path, 'mklabel', 'gpt', 'mkpart', LABEL, 'ext4', '1MiB', '100%'])

    def settle(self):
        _run(['udevadm', 'settle', '--timeout=20'], check=False)

    def mkfs(self, part_path, label, fs_uuid):
        _run(['mkfs.ext4', '-q', '-L', label, '-U', fs_uuid, '-m', '1', part_path])

    def backup_fstab(self):
        dst = f'{FSTAB}.cue-{self.now()}.bak'
        with open(FSTAB, 'rb') as f, open(dst, 'xb') as g:
            g.write(f.read())
        return dst

    def write_fstab(self, text):
        tmp = f'{FSTAB}.cue-new'
        mode = stat.S_IMODE(os.stat(FSTAB).st_mode)
        with open(tmp, 'w') as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, FSTAB)

    def daemon_reload(self):
        _run(['systemctl', 'daemon-reload'])

    def mount(self, path):
        _run(['mount', path])

    def configure_root(self, path, expected_majmin, user, areas):
        """Ownership and directories, through ONE directory descriptor whose filesystem device is verified first, so a mount that
        changes between the check and the change cannot receive them. Refuses (changing nothing) on a device mismatch."""
        import pwd
        pw = pwd.getpwnam(user)
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            if _majmin(os.fstat(fd).st_dev) != expected_majmin:
                raise Failure(f'{path} is not the expected filesystem ({_majmin(os.fstat(fd).st_dev)} != {expected_majmin}); nothing was changed')
            os.fchown(fd, pw.pw_uid, pw.pw_gid)
            os.fchmod(fd, 0o750)
            for a in areas:
                try:
                    os.mkdir(a, 0o750, dir_fd=fd)
                except FileExistsError:
                    pass
                sub = os.open(a, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
                try:
                    if _majmin(os.fstat(sub).st_dev) != expected_majmin:
                        raise Failure(f'{a} is not on the expected filesystem')
                    os.fchown(sub, pw.pw_uid, pw.pw_gid)
                    os.fchmod(sub, 0o750)
                finally:
                    os.close(sub)
        finally:
            os.close(fd)

    def service_write_test(self, user, path):
        probe = os.path.join(path, 'disposable', f'.provision-{uuidlib.uuid4().hex}')
        _run(['runuser', '-u', user, '--', 'touch', probe])
        _run(['runuser', '-u', user, '--', 'rm', '-f', probe])

    def fstrim(self, path):
        r = _run(['fstrim', '-v', path], check=False)
        return (r.stdout or r.stderr).strip()


# --------------------------------------------------------------------------------------------------------------------------
# Discovery, validation, plan
# --------------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class TargetIdentity:
    """Everything that identifies the target, by device number: compared again immediately before the first destructive step."""
    majmin: str
    serial: str
    model: str
    size: int
    id_path: str
    partitions: tuple      # (majmin, ...) of the partitions present at discovery
    pttype: str | None


@dataclass
class Plan:
    mode: str                                   # 'fresh' | 'existing'
    identity: TargetIdentity
    disk_path: str
    fs_uuid: str                                # planned (fresh) or found (existing) filesystem UUID
    partition_majmin: str | None = None         # existing mode
    notes: list = field(default_factory=list)
    findings: list = field(default_factory=list)   # inconsistencies of an existing provisioning


def _need(cond, code, msg):
    if not cond:
        raise Refusal(code, msg)


def discover_target(sysm, serial, model, size):
    """The ONE disk with this serial, positively identified. Unknown facts refuse."""
    devs = sysm.block_devices()
    disks = [d for d in devs if d.get('type') == 'disk' and d.get('serial') == serial]
    _need(len(disks) != 0, 'TARGET_NOT_FOUND', 'no disk has that serial number')
    _need(len(disks) == 1, 'TARGET_NOT_UNIQUE', 'more than one disk has that serial number')
    d = disks[0]
    _need(model and d.get('model') and model.lower() in d['model'].lower(), 'MODEL_MISMATCH', 'the model does not match')
    _need(isinstance(d.get('size'), int) and d['size'] == size, 'SIZE_MISMATCH', f'the size is {d.get("size")}, expected {size}')
    _need(str(d.get('rota')) in ('0', 'False', 'false'), 'NOT_SOLID_STATE', 'the disk is rotational or its type is unknown')
    _need(str(d.get('rm')) in ('0', 'False', 'false'), 'REMOVABLE', 'the disk is removable or its type is unknown')
    _need(d.get('bus') == 'ata' and '-ata-' in (d.get('id_path') or ''), 'TOPOLOGY', 'the disk is not an internal ATA/SATA device')
    _need(d.get('majmin') and d.get('path') and d.get('kname'), 'IDENTITY_UNKNOWN', 'the device numbers of the disk are unknown')
    parts = [p for p in devs if p.get('pkname') == d['kname'] and p.get('type') == 'part']
    for p in parts:
        _need(p.get('majmin'), 'IDENTITY_UNKNOWN', 'a partition has no device number')
    ident = TargetIdentity(d['majmin'], serial, d['model'], d['size'], d['id_path'], tuple(sorted(p['majmin'] for p in parts)), d.get('pttype'))
    return d, parts, devs, ident


def immutable_identity(ident):
    """What must never change during a provisioning: the physical disk. The partition table and the partitions are EXPECTED to
    change (that is the operation), so they are deliberately not part of it."""
    return (ident.serial, ident.model, ident.size, ident.id_path, ident.majmin)


def check_physical(sysm, ident, stage):
    """Re-establish, from the system now, that the disk with the authorised serial is still the SAME physical disk (serial,
    model, capacity, ATA topology and device number all as at discovery) and that no other disk answers to that serial. A device
    number or path alone is never accepted as proof. Refuses (TARGET_CHANGED) otherwise; any unknown fact is a refusal."""
    try:
        _d, _p, _devs, now = discover_target(sysm, ident.serial, ident.model, ident.size)
    except Refusal as r:
        raise Refusal('TARGET_CHANGED', f'before {stage}: the authorised disk can no longer be positively identified ({r.code}: {r.message})')
    if immutable_identity(now) != immutable_identity(ident):
        raise Refusal('TARGET_CHANGED', f'before {stage}: the physical identity of the target changed since discovery')
    holder = [d for d in sysm.block_devices() if d.get('majmin') == ident.majmin and d.get('type') == 'disk']
    if len(holder) != 1 or holder[0].get('serial') != ident.serial:
        raise Refusal('TARGET_CHANGED', f'before {stage}: device {ident.majmin} is not the authorised disk')
    return now


def check_stage_safety(sysm, ident, stage, expected_partitions):
    """The safety facts that must still hold immediately before a destructive stage, with the disk's own expected state: EXACTLY
    the partitions in `expected_partitions` (device numbers) exist under the authorised disk, each resolves to it as its only
    physical backing, none is mounted, swap or held, and no CUE-CREATIVE filesystem has appeared. A missing, extra or unresolvable
    partition refuses. Returns the current partition records, from which a destructive target must be taken."""
    now = check_physical(sysm, ident, stage)
    devs = sysm.block_devices()
    mine = [d for d in devs if d.get('pkname') == _kname(devs, ident.majmin) and d.get('type') == 'part']
    found = sorted(p['majmin'] for p in mine)
    _need(found == sorted(expected_partitions), 'TARGET_CHANGED',
          f'before {stage}: the partitions of the target are {found}, expected exactly {sorted(expected_partitions)}')
    for p in mine:
        _need(p.get('path') and p.get('majmin'), 'TARGET_CHANGED', f'before {stage}: a partition has no device path or number')
        try:
            backing = sysm.whole_disks_of(p['majmin'])
        except OSError as e:
            raise Refusal('TARGET_CHANGED', f'before {stage}: cannot establish the disk behind partition {p["majmin"]}: {e}')
        _need(backing == {ident.majmin}, 'TARGET_CHANGED', f'before {stage}: partition {p["majmin"]} is not backed by the authorised disk')
    devnums = {ident.majmin, *(p['majmin'] for p in mine)}
    _need(not [m for m in sysm.mountinfo() if m['majmin'] in devnums], 'TARGET_MOUNTED', f'before {stage}: the target (or a partition) is mounted')
    swaps = sysm.swap_devices()
    _need(None not in swaps and not (swaps & devnums), 'TARGET_SWAP', f'before {stage}: the target is swap, or swap cannot be established')
    for mm in sorted(devnums):
        _need(not sysm.holders(mm), 'TARGET_HELD', f'before {stage}: {mm} is held by another device')
    for d in devs:
        _need((d.get('label') or '').casefold() != LABEL.casefold(),
              'EXISTING_CREATIVE', f'before {stage}: a {LABEL} filesystem exists: it is never overwritten')
    return mine


def _kname(devs, majmin):
    for d in devs:
        if d.get('majmin') == majmin and d.get('type') == 'disk':
            return d.get('kname')
    return None


def _fstab_entries(text):
    for n, line in enumerate(text.splitlines(), 1):
        s = line.split('#', 1)[0].strip()
        if s:
            f = s.split()
            yield n, line, f


def _is_ours(fields, resolve, target_devs):
    """A line that concerns the creative mount point or a device belonging to the target."""
    if len(fields) >= 2 and fields[1].rstrip('/') == MOUNT_POINT:
        return True
    mm = resolve(fields[0])
    return mm is not None and mm in target_devs


def validate(sysm, args):
    """Everything must be positively established. Returns a Plan or raises Refusal. Read-only."""
    have = sysm.commands()
    missing = [c for c in REQUIRED_COMMANDS if c not in have]
    _need(not missing, 'COMMAND_MISSING', 'required commands are not available: ' + ', '.join(missing))
    _need(sysm.user_exists(SERVICE_USER), 'SERVICE_ACCOUNT_MISSING', f'the service account "{SERVICE_USER}" does not exist')
    d, parts, devs, ident = discover_target(sysm, args.serial, args.model, args.size_bytes)
    target_devs = {ident.majmin, *ident.partitions}

    # an existing, correctly placed provisioning may be mounted at the creative mount point; nothing else of the target may be mounted
    existing = [p for p in parts if (p.get('label') or '').casefold() == LABEL.casefold()]
    ours = {existing[0]['majmin']} if len(existing) == 1 and existing[0].get('fstype') == 'ext4' else set()
    for m in sysm.mountinfo():
        legit = m['target'] == MOUNT_POINT and m['majmin'] in ours and m['fstype'] == 'ext4'
        _need(m['majmin'] not in target_devs or legit, 'TARGET_MOUNTED', f'a filesystem of the target disk is mounted at {m["target"]}')
    swaps = sysm.swap_devices()
    _need(None not in swaps, 'SWAP_UNKNOWN', 'a swap area whose device cannot be determined exists')
    _need(not (swaps & target_devs), 'TARGET_SWAP', 'the target disk or one of its partitions is used as swap')
    for mm in sorted(target_devs):
        h = sysm.holders(mm)
        _need(not h, 'TARGET_HELD', f'{mm} is held by {", ".join(h)} (device-mapper, LVM, RAID)')

    # system, boot, EFI and Cue storage dependencies, resolved to physical disks
    for path in SYSTEM_PATHS:
        mm = sysm.path_device(path)
        if mm is None:
            _need(path in ('/boot', '/boot/efi', '/var/lib/cue', '/opt/cue', '/etc/cue'), 'SYSTEM_UNKNOWN', f'cannot determine the device of {path}')
            continue
        try:
            disks = sysm.whole_disks_of(mm)
        except OSError as e:
            raise Refusal('SYSTEM_UNKNOWN', f'cannot resolve the physical disks behind {path}: {e}')
        _need(disks, 'SYSTEM_UNKNOWN', f'no physical disk resolved for {path}')
        _need(ident.majmin not in disks, 'TARGET_IS_SYSTEM', f'{path} is backed by the target disk')

    # existing labels, existing provisioning: a CUE-CREATIVE filesystem is never erased, whatever its layout
    _need((d.get('label') or '').casefold() != LABEL.casefold(), 'EXISTING_LAYOUT_UNSUPPORTED',
          f'a {LABEL} filesystem sits directly on the whole disk: that layout is not provisioned by this tool and is preserved untouched')
    labelled = [x for x in devs if (x.get('label') or '').casefold() == LABEL.casefold()]
    elsewhere = [x for x in labelled if x.get('kname') != d['kname'] and x.get('pkname') != d['kname']]
    _need(not elsewhere, 'LABEL_ELSEWHERE', f'a filesystem labelled {LABEL} exists on another device')
    _need(len(existing) <= 1, 'LABEL_AMBIGUOUS', f'more than one partition of the target is labelled {LABEL}')
    _need(not [x for x in labelled if x.get('type') not in ('disk', 'part')], 'EXISTING_LAYOUT_UNSUPPORTED',
          f'a {LABEL} filesystem exists in an unsupported layout: it is preserved untouched')

    # mount point
    mp = sysm.inspect_path(MOUNT_POINT)
    _need(not mp.get('unsafe_component'), 'MOUNT_POINT_SYMLINK', f'{mp.get("unsafe_component")} is a symbolic link')
    if mp['exists']:
        _need(mp['isdir'] and not mp['symlink'], 'MOUNT_POINT_NOT_DIRECTORY', f'{MOUNT_POINT} exists and is not a plain directory')
    already = [m for m in sysm.mountinfo() if m['target'] == MOUNT_POINT]

    # fstab
    text = sysm.fstab_text()
    bad = sysm.verify_fstab(text)
    _need(bad is None, 'FSTAB_INVALID', f'the current fstab does not verify: {bad}')
    entries = list(_fstab_entries(text))
    mine = [(n, l, f) for n, l, f in entries if _is_ours(f, sysm.resolve_spec, target_devs)]

    if existing:
        return _existing_plan(sysm, args, d, existing[0], ident, mp, already, mine, parts)
    # a fresh provisioning needs a clean slate for the mount point and fstab
    _need(not mine, 'FSTAB_CONFLICT', f'fstab already has {len(mine)} entr{"y" if len(mine) == 1 else "ies"} for {MOUNT_POINT} or the target disk')
    _need(not already, 'MOUNT_POINT_OCCUPIED', f'something is already mounted at {MOUNT_POINT}')
    if mp['exists']:
        _need(mp['entries'] is not None, 'MOUNT_POINT_UNREADABLE', f'{MOUNT_POINT} cannot be read, so its emptiness cannot be established (run as root)')
        _need(not mp['entries'], 'MOUNT_POINT_NOT_EMPTY', f'{MOUNT_POINT} is not empty ({len(mp["entries"])} entries): it would be hidden by the mount')
    plan = Plan('fresh', ident, d['path'], str(uuidlib.uuid4()))
    plan.notes.append(f'the disk currently holds {len(parts)} partition(s), partition table {ident.pttype or "none"}: ALL OF IT WILL BE DESTROYED')
    for p in parts:
        plan.notes.append(f'  partition {p["majmin"]}: {p.get("fstype") or "no filesystem"}'
                          + (f' labelled {p["label"]}' if p.get('label') else ''))
    return plan


def _existing_plan(sysm, args, d, part, ident, mp, already, mine, parts):
    _need(part.get('fstype') == 'ext4' and part.get('uuid') and part.get('majmin'), 'EXISTING_UNUSABLE',
          f'a partition labelled {LABEL} exists but is not an identifiable ext4 filesystem: it will not be modified')
    plan = Plan('existing', ident, d['path'], part['uuid'].lower(), part['majmin'])
    plan.notes.append(f'{LABEL} is already provisioned on this disk (partition {part["majmin"]}); it will NOT be reformatted')
    if not mp['exists']:
        plan.findings.append('MOUNT_POINT_MISSING')
    else:
        if not mp['immutable'] and not already:
            plan.findings.append('MOUNT_POINT_UNPROTECTED')
        if not already and mp['entries'] is None:
            raise Refusal('MOUNT_POINT_UNREADABLE', f'{MOUNT_POINT} cannot be read, so its emptiness cannot be established (run as root)')
        if not already and mp['entries']:
            raise Refusal('MOUNT_POINT_NOT_EMPTY', f'{MOUNT_POINT} is not empty and nothing is mounted there')
    if already:
        ok = len(already) == 1 and already[0]['majmin'] == part['majmin'] and already[0]['fstype'] == 'ext4'
        _need(ok, 'MOUNT_UNEXPECTED', f'{MOUNT_POINT} has a mount that is not the {LABEL} partition of the target disk')
    else:
        plan.findings.append('NOT_MOUNTED')
    good = [n for n, l, f in mine if f[0] == f'UUID={plan.fs_uuid}' and len(f) >= 3 and f[1].rstrip('/') == MOUNT_POINT and f[2] == 'ext4'
            and set(OPTIONS) <= set((f[3] if len(f) > 3 else '').split(','))]
    if len(mine) == 0:
        plan.findings.append('FSTAB_MISSING')
    elif len(mine) != 1 or len(good) != 1:
        plan.findings.append('FSTAB_INCONSISTENT')
    return plan


def fstab_line(fs_uuid):
    return f'UUID={fs_uuid} {MOUNT_POINT} ext4 {",".join(OPTIONS)} 0 0'


def new_fstab_text(text, fs_uuid, resolve, target_devs):
    """The existing text with every line concerning the creative mount or the target disk removed and exactly one correct entry
    appended. Unrelated lines are preserved byte for byte."""
    keep = []
    for line in text.splitlines():
        s = line.split('#', 1)[0].strip()
        if s and _is_ours(s.split(), resolve, target_devs):
            continue
        keep.append(line)
    out = '\n'.join(keep).rstrip('\n') + '\n' + fstab_line(fs_uuid) + '\n'
    return out


def check_new_fstab(sysm, text, fs_uuid):
    ours = [f for _, _, f in _fstab_entries(text) if len(f) >= 2 and f[1].rstrip('/') == MOUNT_POINT]
    _need(len(ours) == 1 and ours[0][0] == f'UUID={fs_uuid}', 'FSTAB_PLAN_INVALID', 'the planned fstab does not contain exactly one correct entry')
    for _, _, f in _fstab_entries(text):
        _need(len(f) >= 4, 'FSTAB_PLAN_INVALID', 'a planned fstab line has fewer than four fields')
    bad = sysm.verify_fstab(text)
    _need(bad is None, 'FSTAB_PLAN_INVALID', f'the planned fstab does not verify: {bad}')


# --------------------------------------------------------------------------------------------------------------------------
# The run
# --------------------------------------------------------------------------------------------------------------------------
class Provisioner:
    def __init__(self, sysm, args, out=print):
        self.sys, self.args, self.out = sysm, args, out
        self.stage = None
        self.done = []
        self.touched = False
        self.fs_uuid = None

    def report(self, plan):
        i = plan.identity
        self.out(f'target: disk {i.majmin}, model "{i.model}", {i.size} bytes, path id {i.id_path}')
        self.out(f'mode:   {plan.mode}')
        for n in plan.notes:
            self.out(f'  {n}')
        if plan.mode == 'existing':
            self.out('findings: ' + (', '.join(plan.findings) if plan.findings else 'none (correctly configured)'))
        else:
            self.out(f'plan:   wipe signatures, GPT with one partition, ext4 label {LABEL} uuid {plan.fs_uuid}, mount {MOUNT_POINT} by UUID')

    def run(self):
        a = self.args
        try:
            _need(not (a.apply and a.repair), 'USAGE', '--apply and --repair are exclusive')
            _need(a.serial and a.model and a.size_bytes, 'USAGE', '--serial, --model and --size-bytes are all required')
            plan = validate(self.sys, a)                           # 1-4
            self.report(plan)
            if not (a.apply or a.repair):
                self.out('check only: nothing was changed' + ('' if plan.mode == 'fresh' else '; use --repair to fix findings without erasing anything'))
                return 0 if plan.mode == 'fresh' or not plan.findings else 3
            _need(self.sys.euid() == 0, 'NOT_ROOT', 'this mode needs root')
            if a.apply:
                _need(plan.mode == 'fresh', 'ALREADY_PROVISIONED', f'{LABEL} already exists: it is never reformatted. Use --repair to fix its configuration')
                self.apply_fresh(plan)
            else:
                _need(plan.mode == 'existing', 'NOTHING_TO_REPAIR', f'no {LABEL} filesystem exists on the target disk')
                self.repair(plan)
            self.out('completed stages: ' + ', '.join(self.done))
            return 0
        except Refusal as r:
            self.out(f'REFUSED [{r.code}]: {r.message}')
            self.out(self.state_after_failure())
            return 2
        except OSError as e:                                  # a fact could not be read: that is a refusal, never permission
            self.out(f'REFUSED [FACT_UNKNOWN]: a safety fact could not be established: {e}')
            self.out(self.state_after_failure())
            return 2
        except Failure as f:
            self.out(f'FAILED: {f}')
            self.out(self.state_after_failure())
            return 1

    # -- state after a failure ---------------------------------------------------------------------------------------------
    # The stage is set to the INCOMPLETE form before a step starts and to the COMPLETE form only when the step (and, for the
    # filesystem, its verification) has really finished. `done` lists the stages that actually completed.
    STAGE_TEXT = {
        None: 'no changes were made',
        'mount_point_prepared': f'only the empty mount point {MOUNT_POINT} was prepared; the disk was not touched',
        'wiping': 'signature removal was started and may be incomplete: the disk has NO usable content; it holds no valid filesystem. '
                  'Safe next action: run this tool in check mode; if it reports a fresh disk, --apply may be run again (it re-verifies the disk)',
        'signatures_removed': 'the signatures were removed; the disk has no partition table and no filesystem. '
                              'Safe next action: check mode, then --apply again',
        'partitioning': 'partitioning was started and may be incomplete; the disk holds NO filesystem. '
                        'Safe next action: check mode, then --apply again',
        'partitioned': 'the disk is partitioned but holds NO filesystem yet. Safe next action: check mode, then --apply again',
        'filesystem_incomplete': 'filesystem creation was started and its result is not verified: NO valid ext4 filesystem is established '
                                 'and --repair is not available. Safe next action: check mode; if the disk is reported fresh, --apply again, '
                                 'otherwise inspect the disk by hand',
        'formatted': f'a valid ext4 filesystem labelled {LABEL} (uuid {{uuid}}) was created and verified on the authorised disk; '
                     'the mount configuration was not started. Re-run with --repair to finish it (--repair never reformats)',
        'configuring': f'a valid ext4 filesystem labelled {LABEL} (uuid {{uuid}}) exists but the mount configuration is incomplete: fstab may or may '
                       'not have been replaced (a backup was written first). Re-run with --repair to finish it (--repair never reformats)',
        'configured': 'the filesystem is mounted and configured; only the final verification did not complete. '
                      'Re-run with --repair to repeat the final checks (it never reformats)',
    }
    REPAIRABLE = ('formatted', 'configuring', 'configured')

    def enter(self, stage):
        self.stage = stage

    def complete(self, stage, label):
        self.stage = stage
        self.done.append(label)

    def state_after_failure(self):
        text = self.STAGE_TEXT[self.stage].replace('{uuid}', str(self.fs_uuid))
        return ('completed stages: ' + (', '.join(self.done) or 'none') + '\n' + text)

    # -- apply (fresh) -----------------------------------------------------------------------------------------------------
    def apply_fresh(self, plan):
        s, ident = self.sys, plan.identity
        target_devs = {ident.majmin, *ident.partitions}
        # prepare everything that can be prepared and checked BEFORE the disk is touched
        text = s.fstab_text()
        new_text = new_fstab_text(text, plan.fs_uuid, s.resolve_spec, target_devs)
        check_new_fstab(s, new_text, plan.fs_uuid)
        pid_before = s.service_pid('cue.service')
        self.prepare_mount_point()
        self.complete('mount_point_prepared', 'mount point prepared')
        # every destructive stage is preceded by a fresh proof that this is still the authorised physical disk
        self.revalidate(plan)                                          # full validation before the first destructive command
        self.touched = True
        self.enter('wiping')
        s.wipefs(plan.disk_path)
        s.settle()
        self.complete('signatures_removed', 'signatures removed')
        check_stage_safety(s, ident, 'partition-table creation', expected_partitions=())
        self.enter('partitioning')
        s.partition(plan.disk_path)
        s.settle()
        part = self.find_new_partition(ident)
        self.complete('partitioned', 'partition table and partition created')
        current, = check_stage_safety(s, ident, 'filesystem creation', expected_partitions=(part['majmin'],))
        _need(current['path'] == part['path'], 'TARGET_CHANGED', 'before filesystem creation: the partition device path changed')
        self.fs_uuid = plan.fs_uuid
        self.enter('filesystem_incomplete')
        s.mkfs(current['path'], LABEL, plan.fs_uuid)         # the destination is the partition just validated, never an earlier path
        s.settle()
        self.verify_new_filesystem(plan, part['majmin'])
        self.complete('formatted', 'filesystem created and verified')
        self.enter('configuring')
        self.finish_configuration(plan, part['majmin'], new_text)
        self.done.append('configuration complete')
        self.final_checks(pid_before)

    def verify_new_filesystem(self, plan, part_majmin):
        """Only now is the filesystem reported as valid: the same authorised disk, and on it the single new partition carrying
        exactly the planned ext4 filesystem."""
        s, ident = self.sys, plan.identity
        check_physical(s, ident, 'filesystem verification')
        devs = s.block_devices()
        kname = _kname(devs, ident.majmin)
        mine = [d for d in devs if d.get('pkname') == kname and d.get('type') == 'part']
        _need([p['majmin'] for p in mine] == [part_majmin], 'TARGET_CHANGED', 'the partitions of the authorised disk are not as created')
        p = mine[0]
        _need(p.get('fstype') == 'ext4' and (p.get('uuid') or '').lower() == plan.fs_uuid.lower() and p.get('label') == LABEL,
              'FILESYSTEM_UNVERIFIED', 'the new filesystem is not the planned ext4 filesystem')
        try:
            _need(s.whole_disks_of(part_majmin) == {ident.majmin}, 'TARGET_CHANGED', 'the new partition is not on the authorised disk')
        except OSError as e:
            raise Refusal('TARGET_CHANGED', f'cannot establish the disk behind the new partition: {e}')

    def revalidate(self, plan):
        check_physical(self.sys, plan.identity, 'the first destructive command')
        again = validate(self.sys, self.args)
        _need(again.mode == plan.mode == 'fresh', 'TARGET_CHANGED', 'the provisioning state changed since discovery')
        _need(again.identity == plan.identity, 'TARGET_CHANGED', 'the target disk identity changed since discovery')
        return again

    def prepare_mount_point(self):
        s = self.sys
        mp = s.inspect_path(MOUNT_POINT)
        if not mp['exists']:
            s.make_mount_point(MOUNT_POINT)
            mp = s.inspect_path(MOUNT_POINT)
        _need(mp['exists'] and mp['isdir'] and not mp['symlink'] and not mp.get('unsafe_component'), 'MOUNT_POINT_NOT_DIRECTORY',
              'the mount point is not a plain directory')
        _need(mp['entries'] == [], 'MOUNT_POINT_NOT_EMPTY', 'the mount point is not empty or cannot be read')
        if not mp['immutable']:
            s.protect_mount_point(MOUNT_POINT)
        _need(s.inspect_path(MOUNT_POINT)['immutable'], 'MOUNT_POINT_UNPROTECTED', 'the unmounted mount point could not be made immutable')

    def find_new_partition(self, ident):
        for _ in range(10):
            devs = self.sys.block_devices()
            disk = [d for d in devs if d.get('type') == 'disk' and d.get('majmin') == ident.majmin]
            if len(disk) == 1:
                parts = [p for p in devs if p.get('pkname') == disk[0]['kname'] and p.get('type') == 'part']
                if len(parts) == 1 and parts[0].get('path') and parts[0].get('majmin'):
                    try:
                        backing = self.sys.whole_disks_of(parts[0]['majmin'])
                    except OSError as e:
                        raise Refusal('TARGET_CHANGED', f'cannot establish the disk behind the new partition: {e}')
                    _need(backing == {ident.majmin}, 'TARGET_CHANGED', 'the new partition is not on the authorised disk')
                    return parts[0]
            self.sys.settle()
        check_physical(self.sys, ident, 'partition discovery')            # a vanished or replaced disk is a refusal, not a plain failure
        raise Failure('the new partition did not appear (or more than one exists) on the target disk')

    # -- shared by apply and repair ------------------------------------------------------------------------------------
    def finish_configuration(self, plan, part_majmin, new_text):
        s = self.sys
        check_new_fstab(s, new_text, plan.fs_uuid)
        check_physical(s, plan.identity, 'mount configuration')          # immediately before the first configuration change
        if new_text != s.fstab_text():
            self.out(f'fstab backup: {s.backup_fstab()}')
            s.write_fstab(new_text)
        s.daemon_reload()
        if not [m for m in s.mountinfo() if m['target'] == MOUNT_POINT]:
            s.mount(MOUNT_POINT)
        self.verify_mount(plan, part_majmin)                           # 6: before ANY ownership or directory change
        s.configure_root(MOUNT_POINT, part_majmin, SERVICE_USER, AREAS)   # 7 (verified by device again, through the descriptor)
        self.enter('configured')

    def verify_mount(self, plan, part_majmin):
        s, ident = self.sys, plan.identity
        mp = s.inspect_path(MOUNT_POINT)
        _need(not mp.get('unsafe_component') and not mp['symlink'], 'MOUNT_POINT_SYMLINK', 'the mount point is a symbolic link')
        found = [m for m in s.mountinfo() if m['target'] == MOUNT_POINT]
        _need(len(found) == 1, 'MOUNT_UNEXPECTED', f'{len(found)} mounts are stacked at {MOUNT_POINT}, expected exactly one')
        m = found[0]
        _need(m['majmin'] == part_majmin and m['fstype'] == 'ext4', 'MOUNT_UNEXPECTED', 'the filesystem mounted there is not the new partition')
        _need(mp['dev'] == part_majmin, 'MOUNT_UNEXPECTED', 'the path does not resolve to the mounted partition')
        devs = {d['majmin']: d for d in s.block_devices() if d.get('majmin')}
        d = devs.get(part_majmin)
        _need(d is not None and (d.get('uuid') or '').lower() == plan.fs_uuid.lower(), 'MOUNT_UNEXPECTED', 'the mounted filesystem UUID is not the planned one')
        _need(d.get('label') == LABEL, 'MOUNT_UNEXPECTED', 'the mounted filesystem label is not the expected one')
        try:
            _need(s.whole_disks_of(part_majmin) == {ident.majmin}, 'MOUNT_UNEXPECTED', 'the mounted device is not on the target disk')
        except OSError as e:
            raise Refusal('MOUNT_UNEXPECTED', f'cannot establish the disk behind the mount: {e}')
        root = s.path_device('/')
        _need(root is not None and root != part_majmin, 'MOUNT_UNEXPECTED', 'the mount is the primary filesystem')

    def final_checks(self, pid_before):
        s = self.sys
        info = s.inspect_root(MOUNT_POINT)
        _need(info['owner'] == SERVICE_USER and info['mode'] == 0o750 and all(info['areas'].get(a) == (SERVICE_USER, 0o750) for a in AREAS),
              'FINAL_STATE', f'ownership or mode of {MOUNT_POINT} is not as planned: {info}')
        s.service_write_test(SERVICE_USER, MOUNT_POINT)
        self.out('service user write test: ok')
        self.out('fstrim: ' + s.fstrim(MOUNT_POINT))
        self.out('fstrim.timer: ' + s.trim_timer())
        pid_after = s.service_pid('cue.service')
        _need(pid_before == pid_after, 'SERVICE_CHANGED', f'cue.service MainPID changed ({pid_before} -> {pid_after})')
        self.out(f'cue.service MainPID unchanged ({pid_after})')
        self.out('done: record the filesystem UUID in /etc/cue/storage.yaml (creative.filesystem_uuid)')

    # -- repair (existing) -------------------------------------------------------------------------------------------------
    def repair(self, plan):
        s, ident = self.sys, plan.identity
        target_devs = {ident.majmin, *ident.partitions}
        pid_before = s.service_pid('cue.service')
        self.fs_uuid = plan.fs_uuid
        self.done.append('existing filesystem found (not modified)')
        check_physical(s, ident, 'repair')
        self.enter('configuring')
        if not plan.findings:
            self.out('nothing to repair')
        mp = s.inspect_path(MOUNT_POINT)
        already = [m for m in s.mountinfo() if m['target'] == MOUNT_POINT]
        if not mp['exists']:
            s.make_mount_point(MOUNT_POINT)
        if not already and not s.inspect_path(MOUNT_POINT)['immutable']:
            _need(s.inspect_path(MOUNT_POINT)['entries'] == [], 'MOUNT_POINT_NOT_EMPTY', 'the mount point is not empty or cannot be read')
            s.protect_mount_point(MOUNT_POINT)
        new_text = new_fstab_text(s.fstab_text(), plan.fs_uuid, s.resolve_spec, target_devs)
        self.touched = True
        self.finish_configuration(plan, plan.partition_majmin, new_text)
        self.done.append('configuration complete')
        self.final_checks(pid_before)


def parse_args(argv):
    p = argparse.ArgumentParser(description='Provision the optional creative SSD (ADR 0044).')
    p.add_argument('--serial', help='exact serial number of the target disk (ID_SERIAL_SHORT)')
    p.add_argument('--model', help='substring of the target disk model')
    p.add_argument('--size-bytes', type=int, help='exact size of the target disk in bytes')
    p.add_argument('--apply', action='store_true', help='execute the plan on a fresh disk (erases the whole disk)')
    p.add_argument('--repair', action='store_true', help='fix the configuration of an existing CUE-CREATIVE filesystem; never erases data')
    return p.parse_args(argv)


def main(argv=None, sysm=None, out=print):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    return Provisioner(sysm or RealSystem(), args, out).run()


if __name__ == '__main__':
    sys.exit(main())
