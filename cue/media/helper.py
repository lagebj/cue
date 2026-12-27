"""The PRIVILEGED media-preparation helper core, its unprivileged client and a test double (ADR 0042, Proposed).

Trust boundary. Cue Core never runs as root. This module's `prepare_backup_media` runs in a separate root process that
is started only by a local, owner-restricted Unix socket (systemd socket activation, `Accept=yes`, see
docs/MEDIA-PREPARATION.md), reads ONE bounded JSON request from stdin and writes ONE JSON response to stdout. It:

* supports exactly one operation, `prepare_backup_media`; every other key, operation or value is rejected;
* accepts a stable hardware identity, capacity and the confirmed device INSTANCE (kernel disk sequence and device
  number), NEVER a path, a command, a filesystem or a label: the device nodes (by-diskseq names), the partition layout,
  the filesystem and the label are fixed by this code;
* opens the disk once, verifies the open descriptor, and fences (re-checks instance, eligibility and protection) before
  EVERY phase: after a failed fence nothing destructive runs;
* re-derives the device facts itself from /sys and /proc and re-decides eligibility with the shared pure rules; it does
  not trust anything the caller observed (the caller only names an identity it must independently find exactly once);
* builds only fixed argv lists (never a shell), and a guard rejects any argv that is not one of the fixed shapes, before
  the runner sees it;
* fails safely before any mutation when it is not root or a required utility is missing;
* writes one bounded audit line per step. Formatting is NOT secure erasure and the response says so.

Nothing in the tests runs a real command: the `Runner` is injected and mocked."""
import contextlib
import fcntl
import json
import os
import re
import shutil
import socket
import stat
import struct
import subprocess
import sys
import hashlib
from dataclasses import dataclass

from . import facts
from . import model as M

OPERATION = 'prepare_backup_media'
MAX_REQUEST_BYTES = 2048
MAX_RESPONSE_BYTES = 4096
MOUNTPOINT = '/run/cue-media/prepare'
SOCKET_PATH = '/run/cue-media-helper.sock'
CONFIG_PATH = '/etc/cue/media-helper.json'
REQUIRED_UTILITIES = ('umount', 'udevadm', 'mkfs.exfat', 'mount', 'fsck.exfat', 'sync')
_IDENTITY = re.compile(r'usb:[0-9a-f]{4}:[0-9a-f]{4}:[A-Za-z0-9._:\- ]{1,100}')
_SEQ = re.compile(r'[0-9]{1,20}')
_DEVT = re.compile(r'[0-9]{1,6}:[0-9]{1,7}')
_NAME = re.compile(r'[a-z][a-z0-9]{0,30}')
_NODE = re.compile(r'/dev/disk/by-diskseq/[0-9]{1,20}(-part[1-9][0-9]{0,2})?')
STEP_TIMEOUT = 600
WIPE_BYTES = 4 << 20                  # head and tail of the whole disk are zeroed through the retained handle
BLKGETDISKSEQ, BLKRRPART = 0x80081280, 0x125F
# Argv that destroy or create content. After a failed instance fence none of them (nor a marker write) may run.
DESTRUCTIVE = frozenset(('mkfs.exfat', 'mount'))

# -- the enforced deployment gate (R02) --------------------------------------------------------------------------------
# What is established by IMPLEMENTATION: the wipe and the partition table are written through the retained descriptor (the
# bytes cannot reach another device), and the mount / filesystem steps are fenced and detected. What is only PLATFORM
# BEHAVIOUR (a by-diskseq name is a udev symlink, and `mkfs.exfat` and `mount` re-open their node by path; the retained
# descriptor keeps the disk's kernel minor reserved, so a replacement cannot take it over, but that is a kernel property
# no test here can show) is NOT established. Until the owner has the mechanism independently reviewed and has qualified it
# on the hardware (docs/MEDIA-PREPARATION.md Q11, Q12 and Q14 to Q18), the destructive path stays closed: it opens only
# when this reviewed constant names the qualification record AND the root-owned configuration repeats it. A configuration
# cannot open it alone, a request cannot open it at all, and ADR 0042 is Proposed, so the constant is None.
MECHANISM_ID = 'retained-descriptor-1'
QUALIFICATION = None
MBR_SECTOR, MBR_FIRST_LBA, MBR_MAX_SECTORS = 512, 2048, 0xFFFFFFFF


@dataclass(frozen=True)
class Result:
    ok: bool
    code: str | None = None
    mutated: bool = False
    detail: str = ''

    def wire(self) -> dict:
        return {'ok': self.ok, 'code': self.code, 'mutated': self.mutated, 'detail': self.detail[:160],
                'secure_erase': False}


@dataclass(frozen=True)
class HelperConfig:
    """ROOT-OWNED helper configuration: where the appliance keeps durable storage and where setlist media is mounted. It
    never comes from a request. Anything on the disks that hold these paths is protected."""
    store_paths: tuple
    import_roots: tuple
    qualification: str | None = None       # repeats the reviewed constant `QUALIFICATION`; never sufficient on its own


class ConfigError(Exception):
    pass


def load_config(path: str = CONFIG_PATH, *, trust_owner: bool = True) -> HelperConfig:
    """Strict. Fails closed (ConfigError) when the file is absent, not owned by root, writable by anyone else, not exactly
    {store_paths: [abs...], import_roots: [abs...]} or names no store path."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | os.O_CLOEXEC)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_size > 8192:
                raise ConfigError('configuration is not a small regular file')
            if trust_owner and (st.st_uid != 0 or st.st_mode & 0o022):
                raise ConfigError('configuration is not root-owned and private')
            raw = os.read(fd, 8193)
        finally:
            os.close(fd)
        doc = json.loads(raw.decode('utf-8'))
    except (OSError, ValueError) as e:
        raise ConfigError('configuration unavailable: ' + type(e).__name__) from None
    if not isinstance(doc, dict) or not {'store_paths', 'import_roots'} <= set(doc) <= {'store_paths', 'import_roots', 'qualification'}:
        raise ConfigError('configuration has unexpected fields')
    q = doc.get('qualification')
    if q is not None and not (isinstance(q, str) and re.fullmatch(r'[A-Za-z0-9._:\-]{1,64}', q)):
        raise ConfigError('qualification must be a short token')
    for k in ('store_paths', 'import_roots'):
        v = doc[k]
        if not isinstance(v, list) or len(v) > 16 or not all(isinstance(x, str) and x.startswith('/') and '\0' not in x
                                                              and '..' not in x.split('/') for x in v):
            raise ConfigError(k + ' must be a short list of absolute paths')
    if not doc['store_paths']:
        raise ConfigError('at least one store path is required')
    return HelperConfig(tuple(doc['store_paths']), tuple(doc['import_roots']), q)


# -- fixed argv shapes ----------------------------------------------------------------------------------------------
# Every device argument is `/dev/disk/by-diskseq/<kernel disk sequence>[-part<N>]`: a name of the INSTANCE, which a
# replacement device can never answer to, never a reusable /dev/sdX name.
def disk_node(seq: str) -> str:
    return f'/dev/disk/by-diskseq/{seq}'


def part_node(seq: str, n: int) -> str:
    return f'/dev/disk/by-diskseq/{seq}-part{n}'


def _argv_umount(node): return ('umount', '--', node)
def _argv_settle(): return ('udevadm', 'settle', '--timeout=15')
def _argv_mkfs(node): return ('mkfs.exfat', '-L', M.BACKUP_LABEL, node)
def _argv_mount(node): return ('mount', '-t', 'exfat', '-o', 'nosuid,nodev,noexec', '--', node, MOUNTPOINT)
def _argv_umount_mp(): return ('umount', '--', MOUNTPOINT)
def _argv_fsck(node): return ('fsck.exfat', '-n', node)
def _argv_sync(): return ('sync',)


def argv_allowed(argv) -> bool:
    """The allow-list. An argv is accepted only if it is exactly one of the fixed shapes with one instance-bound node."""
    if not isinstance(argv, tuple) or not argv or not all(isinstance(a, str) and '\0' not in a for a in argv):
        return False
    nodes = [a for a in argv if a.startswith('/dev/')]
    if len(nodes) > 1 or any(not _NODE.fullmatch(n) for n in nodes):
        return False
    if argv in (_argv_settle(), _argv_umount_mp(), _argv_sync()):
        return True
    if len(nodes) == 1:
        n = nodes[0]
        whole = '-part' not in n
        shapes = () if whole else (_argv_umount(n), _argv_mkfs(n), _argv_mount(n), _argv_fsck(n))
        return argv in shapes
    return False


class ArgvRejected(Exception):
    """An argv that is not one of the fixed shapes was about to be run; it never reaches the runner."""


class Runner:
    def run(self, argv: tuple, input: bytes | None = None, timeout: int = STEP_TIMEOUT) -> tuple:
        raise NotImplementedError


class SubprocessRunner(Runner):
    """The real runner. Only ever invoked in the root helper process on hardware; never by a test. No shell."""

    def run(self, argv, input=None, timeout=STEP_TIMEOUT):
        p = subprocess.run(list(argv), input=input, capture_output=True, timeout=timeout, shell=False, check=False,
                           env={'PATH': '/usr/sbin:/usr/bin:/sbin:/bin', 'LC_ALL': 'C'})
        return p.returncode, (p.stdout + p.stderr)[:512].decode('utf-8', 'replace')


class GuardedRunner(Runner):
    """Wraps any runner so an argv outside the allow-list can never reach it."""

    def __init__(self, inner: Runner):
        self.inner = inner

    def run(self, argv, input=None, timeout=STEP_TIMEOUT):
        if not argv_allowed(argv):
            raise ArgvRejected('argv is not an allowed fixed command')
        return self.inner.run(argv, input, timeout)


def write_all(fd: int, data: bytes, write=os.write) -> None:
    """Every byte or an error: a short write is continued, a write that makes no progress is a failure."""
    view = memoryview(data)
    while view:
        n = write(fd, view)
        if not n or n < 0:
            raise OSError('the write made no progress')
        view = view[n:]


def write_marker_at(dfd: int, data: bytes, write=os.write) -> bool:
    """Create the marker beneath the held directory (never replacing, never following), make it durable, read it back."""
    fd = os.open(M.MARKER_NAME, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o644, dir_fd=dfd)
    try:
        write_all(fd, data, write)
        os.fsync(fd)
    finally:
        os.close(fd)
    os.fsync(dfd)
    rd = os.open(M.MARKER_NAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=dfd)
    try:
        return os.read(rd, M.MAX_MARKER_BYTES + 1) == data
    finally:
        os.close(rd)


def mbr_one_partition(size_bytes: int, disk_signature: bytes) -> bytes:
    """One MBR partition (type 0x07: exFAT/NTFS) from LBA 2048 to the end. MBR is limited to 2 TiB: a larger device is
    refused (ValueError), never silently truncated."""
    total = size_bytes // MBR_SECTOR
    count = total - MBR_FIRST_LBA
    if count <= 0 or count > MBR_MAX_SECTORS or len(disk_signature) != 4:
        raise ValueError('the device cannot take a single MBR partition')
    entry = (b'\x00\xfe\xff\xff\x07\xfe\xff\xff' + MBR_FIRST_LBA.to_bytes(4, 'little') + count.to_bytes(4, 'little'))
    return (bytes(440) + disk_signature + b'\x00\x00' + entry + bytes(48) + b'\x55\xaa')


# -- the retained device handle ---------------------------------------------------------------------------------------
class DeviceChanged(Exception):
    """The device named by the request is not (or is no longer) the confirmed instance."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


class Handle:
    def alive(self) -> bool:
        """True while THIS kernel device instance (not merely a node with the same name or number) is still present."""
        raise NotImplementedError

    def exclusive_free(self) -> bool:
        raise NotImplementedError

    def wipe(self) -> None:
        raise NotImplementedError

    def write_partition_table(self, table: bytes) -> None:
        """Write the one-partition table through THIS descriptor and ask the kernel to re-read it. Not a tool, not a path."""
        raise NotImplementedError

    def partition_devt(self, n: int) -> str | None:
        """The kernel device number ('major:minor') partition `n` of THIS disk has: derived from the retained descriptor."""
        raise NotImplementedError

    def check_node(self, node: str) -> bool:
        """True when `node` (a by-diskseq path) opens the SAME instance (block device, expected disk sequence)."""
        raise NotImplementedError

    def close(self) -> None:
        pass


class DeviceOps:
    def open(self, seq: str, devt: str) -> Handle:
        raise NotImplementedError


class RealHandle(Handle):
    def __init__(self, fd: int, seq: str, devt: str, size: int):
        self.fd, self.seq, self.devt, self.size = fd, seq, devt, size

    @staticmethod
    def _identify(fd: int):
        st = os.fstat(fd)
        if not stat.S_ISBLK(st.st_mode):
            return None
        buf = bytearray(8)
        fcntl.ioctl(fd, BLKGETDISKSEQ, buf)
        return f'{os.major(st.st_rdev)}:{os.minor(st.st_rdev)}', str(struct.unpack('=Q', bytes(buf))[0])

    def alive(self) -> bool:
        try:
            return self._identify(self.fd) == (self.devt, self.seq) and os.lseek(self.fd, 0, os.SEEK_END) == self.size
        except OSError:
            return False

    def exclusive_free(self) -> bool:
        try:
            fd = os.open(disk_node(self.seq), os.O_RDWR | os.O_EXCL | os.O_CLOEXEC)
        except OSError:
            return False                      # EBUSY: mounted, held by a holder or claimed by someone else
        try:
            return self._identify(fd) == (self.devt, self.seq)
        except OSError:
            return False
        finally:
            os.close(fd)

    def wipe(self) -> None:
        """Destroy the old partition table, filesystem signatures and backup GPT through the retained handle: if the device
        was removed (or replaced) the handle is dead and the write fails, it cannot reach another device."""
        zeros = bytes(1 << 20)
        end = os.lseek(self.fd, 0, os.SEEK_END)
        for off in (*range(0, min(WIPE_BYTES, end), 1 << 20), *range(max(end - WIPE_BYTES, WIPE_BYTES), end, 1 << 20)):
            os.pwrite(self.fd, zeros[:min(1 << 20, end - off)], off)
        os.fsync(self.fd)
        fcntl.ioctl(self.fd, BLKRRPART)

    def write_partition_table(self, table: bytes) -> None:
        if len(table) != MBR_SECTOR:
            raise OSError('unexpected partition table size')
        n = os.pwrite(self.fd, table, 0)
        if n != MBR_SECTOR:
            raise OSError('short write of the partition table')
        os.fsync(self.fd)
        fcntl.ioctl(self.fd, BLKRRPART)

    def partition_devt(self, n: int) -> str | None:
        major, minor = self.devt.split(':')
        return f'{major}:{int(minor) + n}'            # sd and nvme style minors are consecutive within one disk's range

    def check_node(self, node: str) -> bool:
        if not _NODE.fullmatch(node):
            return False
        try:
            fd = os.open(node, os.O_RDONLY | os.O_CLOEXEC)
        except OSError:
            return False
        try:
            ident = self._identify(fd)
            return ident is not None and ident[1] == self.seq
        except OSError:
            return False
        finally:
            os.close(fd)

    def close(self) -> None:
        try:
            os.close(self.fd)
        except OSError:
            pass


class RealOps(DeviceOps):
    def open(self, seq, devt):
        try:
            fd = os.open(disk_node(seq), os.O_RDWR | os.O_CLOEXEC)
        except FileNotFoundError:
            raise DeviceChanged(M.DEVICE_GONE) from None
        except OSError:
            raise DeviceChanged(M.TOPOLOGY_UNREADABLE) from None
        try:
            ident = RealHandle._identify(fd)
            if ident != (devt, seq):
                raise DeviceChanged(M.DEVICE_REPLACED)
            return RealHandle(fd, seq, devt, os.lseek(fd, 0, os.SEEK_END))
        except OSError:
            os.close(fd)
            raise DeviceChanged(M.TOPOLOGY_UNREADABLE) from None
        except DeviceChanged:
            os.close(fd)
            raise


class RealFs:
    """The few filesystem actions of the helper besides commands: the private mountpoint, the marker, the lock."""

    def ensure_mountpoint(self):
        """The helper's private mountpoint must be a real directory, root-owned, private and not a link, below a parent that
        nobody else can write to. Anything else is refused: `mount` follows links."""
        parent = os.path.dirname(MOUNTPOINT)
        os.makedirs(parent, mode=0o700, exist_ok=True)
        os.makedirs(MOUNTPOINT, mode=0o700, exist_ok=True)
        for path in (parent, MOUNTPOINT):
            st = os.lstat(path)
            if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid() or st.st_mode & 0o077:
                raise OSError('the private mountpoint is not a private root-owned directory')
        if os.path.ismount(MOUNTPOINT):
            raise OSError('the private mountpoint is already in use')

    def write_marker(self, data: bytes, expect_devt: str | None = None) -> bool:
        """Write and verify the marker through a descriptor on the MOUNTED ROOT, proven to be the new filesystem: its device
        number must be the expected partition's (and differ from the mountpoint's parent), so a substituted mountpoint, a
        stale mount or another filesystem can never receive it. Every write is complete or an error."""
        if not expect_devt:
            return False
        dfd = os.open(MOUNTPOINT, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            st, parent = os.fstat(dfd), os.stat(os.path.dirname(MOUNTPOINT))
            if f'{os.major(st.st_dev)}:{os.minor(st.st_dev)}' != expect_devt or st.st_dev == parent.st_dev:
                return False
            return write_marker_at(dfd, data)
        finally:
            os.close(dfd)

    @contextlib.contextmanager
    def lock(self):
        import fcntl
        os.makedirs(os.path.dirname(MOUNTPOINT), mode=0o700, exist_ok=True)
        fd = os.open(os.path.dirname(MOUNTPOINT) + '/lock', os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield
        finally:
            os.close(fd)


def parse_request(data: bytes) -> dict:
    """Strict, bounded. Raises ValueError with a fixed message (never echoing input)."""
    if not isinstance(data, (bytes, bytearray)) or len(data) > MAX_REQUEST_BYTES:
        raise ValueError('request too large')
    try:
        doc = json.loads(bytes(data).decode('ascii'))
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise ValueError('request is not JSON') from None
    keys = {'op', 'identity', 'size_bytes', 'media_uuid', 'date', 'diskseq', 'devt'}
    if not isinstance(doc, dict) or set(doc) != keys or doc['op'] != OPERATION:
        raise ValueError('request has unsupported fields or operation')
    if not isinstance(doc['identity'], str) or not _IDENTITY.fullmatch(doc['identity']):
        raise ValueError('identity is not a stable USB hardware identity')
    if not isinstance(doc['diskseq'], str) or not _SEQ.fullmatch(doc['diskseq']) \
            or not isinstance(doc['devt'], str) or not _DEVT.fullmatch(doc['devt']):
        raise ValueError('the device instance is not identified')
    if type(doc['size_bytes']) is not int or not 1 <= doc['size_bytes'] < 1 << 50:
        raise ValueError('size is invalid')
    try:
        M.encode_marker(doc['media_uuid'], doc['date'])
    except (ValueError, TypeError):
        raise ValueError('marker content is invalid') from None
    return doc


def _audit_line(event: str, identity: str | None, **kw) -> str:
    who = hashlib.sha256((identity or '').encode()).hexdigest()[:8]
    return json.dumps({'event': event, 'media': who, **{k: str(v)[:40] for k, v in kw.items()}}, sort_keys=True)[:200]


class _Fence(Exception):
    def __init__(self, code, detail=''):
        self.code, self.detail = code, detail
        super().__init__(code)


def prepare_backup_media(request: dict, *, runner: Runner, probe=None, config: HelperConfig | None = None,
                         ops: DeviceOps | None = None, which=shutil.which, geteuid=os.geteuid, fs=None,
                         audit=None, qualified: bool | None = None) -> Result:
    """Prepare ONE device instance named by hardware identity + kernel disk sequence + device number + capacity.

    Every safety decision is re-made here from the kernel's own view. The device is opened ONCE (the retained handle) and
    verified through that open descriptor; before EVERY phase an explicit fence re-reads the topology and requires the very
    same instance, still eligible, still unprotected. A failed fence ends the operation: no later destructive step runs.
    A tool that cannot be bound to the instance is refused, never run against a bare /dev/sdX name."""
    fs, ops = fs or RealFs(), ops or RealOps()
    audit = audit or (lambda line: print(line, file=sys.stderr))
    ident, seq, devt, size = request['identity'], request['diskseq'], request['devt'], request['size_bytes']
    guarded = GuardedRunner(runner)
    audit(_audit_line('request', ident, op=request['op']))
    if qualified is None:
        qualified = QUALIFICATION is not None and config is not None and config.qualification == QUALIFICATION
    if not qualified:              # the enforced deployment gate: closed before anything is probed, opened or written
        return _refuse(audit, ident, M.MECHANISM_NOT_QUALIFIED,
                       'destructive preparation is not qualified on this installation (ADR 0042 is Proposed)')
    if geteuid() != 0:
        return _refuse(audit, ident, M.PRIVILEGE_UNAVAILABLE, 'the helper is not running with privilege')
    missing = [u for u in REQUIRED_UTILITIES if which(u) is None]
    if missing:
        return _refuse(audit, ident, M.UTILITY_MISSING, 'a required utility is missing: ' + missing[0])
    if probe is None:
        if config is None:
            return _refuse(audit, ident, M.HELPER_CONFIG, 'the root-owned helper configuration is unavailable')
        probe = lambda: facts.read_devices(store_paths=config.store_paths, import_roots=config.import_roots)
    state = {'destructive': False, 'steps': 0}

    def fence(phase, *, unmounted=False):
        """Same instance, same facts, still eligible; otherwise the operation ends here."""
        try:
            devs = tuple(probe())
        except Exception:
            raise _Fence(M.TOPOLOGY_UNREADABLE, 'the topology could not be read') from None
        same = [d for d in devs if d.identity == ident]
        if not same:
            raise _Fence(M.DEVICE_GONE if phase != 'admit' else M.MEDIA_UNKNOWN, 'the device was not found')
        if len(same) != 1 or sum(1 for d in devs if d.diskseq == seq) > 1:
            raise _Fence(M.IDENTITY_AMBIGUOUS, 'the identity is not unique')
        d = same[0]
        if d.diskseq != seq or d.devt != devt or d.size_bytes != size:
            raise _Fence(M.DEVICE_REPLACED, 'a different device instance answers to this identity')
        if not _NAME.fullmatch(d.name):
            raise _Fence(M.TOPOLOGY_UNREADABLE, 'unexpected device name')
        bad = [r for r in M.classify(d).refusal_reasons if r in M.PROTECTIONS or r == M.IMPORT_SOURCE]
        if bad:
            raise _Fence(bad[0], 'the device is protected')
        if unmounted and any(p.mountpoints for p in d.partitions):
            raise _Fence(M.FORMAT_FAILED, 'a filesystem on the device is still mounted')
        if handle is not None and not handle.alive():
            raise _Fence(M.DEVICE_GONE, 'the retained device handle is dead')
        audit(_audit_line('fence', ident, phase=phase))
        return d

    def step(label, argv, data=None):
        state['steps'] += 1
        if argv[0] in DESTRUCTIVE:
            state['destructive'] = True
        rc, _out = guarded.run(argv, data)
        audit(_audit_line('step', ident, step=label, rc=rc))
        return rc == 0

    def node_of(d, label):
        """The instance-bound node of the single new partition; refused unless it opens THIS instance."""
        if len(d.partitions) != 1 or not d.partitions[0].name.startswith(d.name):
            raise _Fence(M.FORMAT_FAILED, 'the new layout could not be established')
        tail = d.partitions[0].name[len(d.name):]
        if not tail.isdigit() or tail == '0':
            raise _Fence(M.FORMAT_FAILED, 'unexpected partition name')
        node = part_node(seq, int(tail))
        if not handle.check_node(node):
            raise _Fence(M.DEVICE_REPLACED, 'the partition node is not bound to this instance')
        return node

    handle = None
    try:
        with fs.lock():
            try:
                d = fence('admit')                              # exactly one device matches ALL of the confirmed facts
                handle = ops.open(seq, devt)                    # retained; verified through the open descriptor
            except DeviceChanged as e:
                return _refuse(audit, ident, e.code, 'the device is not the confirmed instance')
            d = fence('admitted')
            for p in d.partitions:
                if p.mountpoints:
                    n = p.name[len(d.name):]
                    if not p.name.startswith(d.name) or not n.isdigit() or n == '0':
                        return _refuse(audit, ident, M.TOPOLOGY_UNREADABLE, 'unexpected partition name')
                    fence('unmount')
                    if not handle.check_node(part_node(seq, int(n))):
                        return _refuse(audit, ident, M.DEVICE_REPLACED, 'the partition is not bound to this instance')
                    if not step('unmount', _argv_umount(part_node(seq, int(n)))):
                        return _refuse(audit, ident, M.FORMAT_FAILED, 'a mounted filesystem could not be unmounted')
            fence('unmounted', unmounted=True)
            if not handle.exclusive_free():
                return _refuse(audit, ident, M.BUSY, 'the device is in use by something else')
            fence('wipe')
            state['destructive'] = True
            handle.wipe()
            audit(_audit_line('step', ident, step='wipe', rc=0))
            fence('partition')
            try:
                table = mbr_one_partition(size, os.urandom(4))
                handle.write_partition_table(table)          # through the retained descriptor: no tool, no path
            except (ValueError, OSError):
                fence('partition-failed')          # a dead or replaced instance is reported as such, not as a tool failure
                return _failed(audit, ident, 'partitioning failed')
            audit(_audit_line('step', ident, step='partition', rc=0))
            fence('settle')
            if not step('settle', _argv_settle()):
                return _failed(audit, ident, 'partitioning failed')
            again = fence('layout', unmounted=True)
            part = node_of(again, 'layout')
            fence('mkfs', unmounted=True)
            if not step('mkfs', _argv_mkfs(part)):
                return _failed(audit, ident, 'filesystem creation failed')
            fence('mount', unmounted=True)
            node_of(again, 'mount')
            try:
                fs.ensure_mountpoint()
            except OSError:
                return _failed(audit, ident, 'the private mountpoint is not usable')
            if not step('mount', _argv_mount(part)):
                return _failed(audit, ident, 'the new filesystem could not be mounted')
            try:
                try:
                    m = fence('marker')
                    if not any(MOUNTPOINT in p.mountpoints for p in m.partitions):
                        raise _Fence(M.FORMAT_FAILED, 'the new filesystem is not the one mounted')
                    ok = fs.write_marker(M.encode_marker(request['media_uuid'], request['date']), handle.partition_devt(1))
                finally:
                    unmounted = step('unmount_new', _argv_umount_mp())     # cleanup of OUR private mountpoint only
            except _Fence as f:
                return _failed(audit, ident, f.detail, code=f.code, gone=f.code == M.DEVICE_GONE)
            if not unmounted:
                return _failed(audit, ident, 'the new filesystem could not be unmounted')
            if not ok:
                return _failed(audit, ident, 'the marker could not be verified')
            fence('fsck')
            node_of(again, 'fsck')
            if not step('fsck', _argv_fsck(part)):
                return _failed(audit, ident, 'filesystem verification failed', code=M.VERIFY_FAILED)
            fence('sync')
            if not step('sync', _argv_sync()):
                return _failed(audit, ident, 'synchronisation failed', code=M.FORMAT_FAILED)
            fence('final', unmounted=True)
    except _Fence as f:
        if not state['destructive']:
            return _refuse(audit, ident, f.code, f.detail)
        return _failed(audit, ident, f.detail, code=f.code, gone=f.code == M.DEVICE_GONE)
    except ArgvRejected:
        return _failed(audit, ident, 'an internal command was rejected by the allow-list', code=M.REQUEST_INVALID)
    except BlockingIOError:
        return _refuse(audit, ident, M.BUSY, 'another preparation is running')
    except (OSError, subprocess.TimeoutExpired) as e:
        if not state['destructive']:
            return _refuse(audit, ident, M.FORMAT_FAILED, 'an operation failed: ' + type(e).__name__)
        return _failed(audit, ident, 'an operation failed: ' + type(e).__name__)
    finally:
        if handle is not None:
            handle.close()
    audit(_audit_line('done', ident, steps=state['steps']))
    return Result(True, None, True, 'prepared; this was formatting, not secure erasure')


def _refuse(audit, ident, code, detail) -> Result:
    audit(_audit_line('refused', ident, code=code))
    return Result(False, code, False, detail)


def _failed(audit, ident, detail, code=M.FORMAT_FAILED, gone=False) -> Result:
    audit(_audit_line('failed', ident, code=code))
    return Result(False, M.DEVICE_GONE if gone else code, True, detail)


def main(stdin=None, stdout=None, **deps) -> int:
    """Entry point of the helper process: one request on stdin, one response on stdout. Exit 0 whenever a response was
    produced (the response says whether the operation succeeded)."""
    stdin = stdin or sys.stdin.buffer
    stdout = stdout or sys.stdout.buffer
    try:
        req = parse_request(stdin.read(MAX_REQUEST_BYTES + 1))
    except ValueError as e:
        stdout.write(json.dumps(Result(False, M.REQUEST_INVALID, False, str(e)).wire()).encode('ascii'))
        return 0
    deps.setdefault('runner', SubprocessRunner())
    if deps.get('probe') is None and deps.get('config') is None:
        try:
            deps['config'] = load_config()
        except ConfigError:
            stdout.write(json.dumps(Result(False, M.HELPER_CONFIG, False, 'the helper configuration is unavailable').wire())
                         .encode('ascii'))
            return 0
    res = prepare_backup_media(req, **deps)
    stdout.write(json.dumps(res.wire()).encode('ascii'))
    return 0


# -- unprivileged client ----------------------------------------------------------------------------------------------
class PrivilegedPreparer:
    """Cue Core's side: sends ONE request to the helper's local Unix socket and reads ONE bounded response. It cannot
    execute anything itself and has no shell, command or path parameter. A helper that is not reachable is a refusal
    BEFORE any mutation (PRIVILEGE_UNAVAILABLE); a connection that breaks AFTER the request was sent is an unknown
    outcome and raises (the manager then reports INTERRUPTED, never success)."""

    def __init__(self, socket_path: str = SOCKET_PATH, timeout: float = 900.0, connect=None, enabled: bool = False):
        # `enabled` is the operator's explicit wiring decision on the Cue side; the helper's own gate (QUALIFICATION) is the
        # authority and is closed in this release. Neither alone opens destructive preparation.
        self.enabled = enabled
        self.socket_path, self.timeout = socket_path, timeout
        self._connect = connect or self._unix

    def _unix(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.settimeout(self.timeout)
            s.connect(self.socket_path)
        except BaseException:
            s.close()
            raise
        return s

    def prepare(self, req):
        from .prepare import PrepareOutcome
        body = json.dumps({'op': OPERATION, 'identity': req.identity, 'size_bytes': req.size_bytes,
                           'media_uuid': req.media_uuid, 'date': req.date, 'diskseq': req.diskseq,
                           'devt': req.devt}, sort_keys=True).encode('ascii')
        if not req.diskseq or not req.devt:
            return PrepareOutcome(False, M.INSTANCE_UNKNOWN, False, 'the device instance is not identified')
        try:
            s = self._connect()
        except (OSError, ConnectionError):
            return PrepareOutcome(False, M.PRIVILEGE_UNAVAILABLE, False, 'the preparation helper is not reachable')
        try:
            s.sendall(body)
            s.shutdown(socket.SHUT_WR)
            data = b''
            while len(data) <= MAX_RESPONSE_BYTES:
                chunk = s.recv(1024)
                if not chunk:
                    break
                data += chunk
        finally:
            s.close()
        try:
            doc = json.loads(data.decode('ascii'))
            ok, code, mutated = doc['ok'], doc['code'], doc['mutated']
            if type(ok) is not bool or type(mutated) is not bool or not (code is None or isinstance(code, str)):
                raise ValueError
        except (ValueError, KeyError, TypeError, UnicodeDecodeError):
            raise RuntimeError('the helper response was not understood; the outcome is unknown') from None
        return PrepareOutcome(ok, code, mutated, str(doc.get('detail', ''))[:160])


# -- test double -----------------------------------------------------------------------------------------------------
class ProcessKilled(BaseException):
    """Simulates the process dying mid-operation (not an Exception: nothing may catch it and carry on)."""


class MockPreparer:
    """Applies a preparation to a `FakeMediaSystem` instead of a disk. `mode`: 'success', 'refuse', 'fail_after',
    'verify_fail', 'removed', 'crash', 'raise'. Records every request; nothing here can touch a device."""

    def __init__(self, system, mode='success', code=None, mount_root=None):
        self.system, self.mode, self.code, self.mount_root = system, mode, code, mount_root
        self.calls = []

    def prepare(self, req):
        from .prepare import PrepareOutcome
        self.calls.append(req)
        raw = next((d for d in self.system.scan() if d.identity == req.identity), None)
        if raw is None:
            return PrepareOutcome(False, M.DEVICE_GONE, False)
        if raw.diskseq != req.diskseq or raw.devt != req.devt or raw.size_bytes != req.size_bytes:
            return PrepareOutcome(False, M.DEVICE_REPLACED, False)           # never formats a different instance
        if self.mode == 'refuse':
            return PrepareOutcome(False, self.code or M.PRIVILEGE_UNAVAILABLE, False)
        wipe = dict(partitions=(), marker_bytes=None, root_names=(), has_archives=False, mount_root=None)
        if self.mode == 'crash':
            self.system.mutate(raw.name, **wipe)
            raise ProcessKilled()
        if self.mode == 'raise':
            self.system.mutate(raw.name, **wipe)
            raise RuntimeError('helper connection lost')
        if self.mode == 'fail_after':
            self.system.mutate(raw.name, **wipe)
            return PrepareOutcome(False, self.code or M.FORMAT_FAILED, True)
        if self.mode == 'removed':
            self.system.remove(raw.name)
            return PrepareOutcome(False, M.DEVICE_GONE, True)
        marker = M.encode_marker(req.media_uuid, req.date)
        if self.mode == 'verify_fail':
            marker = b'{broken'
        part = M.RawPartition(raw.name + '1', raw.size_bytes, 'exfat', M.BACKUP_LABEL,
                              ('/media/cue-backup',) if self.mount_root else ())
        self.system.mutate(raw.name, partitions=(part,), marker_bytes=marker, root_names=(M.MARKER_NAME,),
                           has_archives=False, mount_root=self.mount_root)
        return PrepareOutcome(True, None, True)


if __name__ == "__main__":
    sys.exit(main())
