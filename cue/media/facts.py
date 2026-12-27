"""READ-ONLY discovery of USB storage facts from /sys, /proc and (optionally) a read-only look at the first bytes of a
device node and at the root of an already mounted volume. This module never writes, mounts, formats or executes
anything; every root is injectable so it is tested against a fabricated tree.

Used twice, deliberately: by the unprivileged `LinuxMediaSystem` and, re-derived from scratch, by the privileged helper
(which never trusts the facts the caller observed)."""
import os
import re
import stat
from dataclasses import replace

from .model import MARKER_NAME, MAX_MARKER_BYTES, RawDevice, RawPartition

SKIP = re.compile(r'(loop|ram|zram|dm-|md|sr|fd|nbd)\d*')
_NAME = re.compile(r'[a-z][a-z0-9]{0,30}')
MAX_ROOT_NAMES = 256
MAX_ARCHIVE_DIRS = 64
SYSTEM_MOUNTS = ('/', '/boot', '/boot/efi', '/efi', '/usr', '/var', '/home', '/etc', '/srv', '/opt')


def _read(path: str, limit: int = 4096) -> str | None:
    try:
        with open(path, 'rb') as f:
            return f.read(limit).decode('utf-8', 'replace').strip()
    except OSError:
        return None


def _unescape(s: str) -> str:
    return re.sub(r'\\([0-7]{3})', lambda m: chr(int(m.group(1), 8)), s)


def sniff_fstype(head: bytes) -> str | None:
    """Recognise a filesystem (or an LVM, RAID or swap member) from the first superblock bytes. Read-only, conservative."""
    if len(head) >= 0x43a and head[0x438:0x43a] == b'\x53\xef':
        return 'ext4'
    if head[3:11] == b'EXFAT   ':
        return 'exfat'
    if head[3:11] == b'NTFS    ':
        return 'ntfs'
    if head[0x52:0x5a] == b'FAT32   ':
        return 'vfat'
    if head[0x36:0x3b] in (b'FAT16', b'FAT12'):
        return 'fat16'
    if head[512:520] == b'LABELONE':
        return 'LVM2_member'
    if head[4096:4100] == b'\xfc\x4e\x2b\xa9':
        return 'linux_raid_member'
    if head[4086:4096] == b'SWAPSPACE2':
        return 'swap'
    return None


def _mountinfo(proc_root: str):
    """[(major:minor, mountpoint, fstype, read_only)] from /proc/self/mountinfo, or None when it cannot be read or parsed
    (an unreadable mount table is never evidence that nothing is mounted)."""
    txt = _read(os.path.join(proc_root, 'self', 'mountinfo'), 1 << 22)
    if not txt:
        return None
    out = []
    for line in txt.splitlines():
        f = line.split(' ')
        if '-' not in f[6:]:
            return None
        i = f.index('-', 6)
        if len(f) < i + 3 or not re.fullmatch(r'\d+:\d+', f[2]):
            return None
        out.append((f[2], _unescape(f[4]), f[i + 1], 'ro' in f[5].split(',')))
    return out


def _swaps(proc_root: str):
    """Swap targets (device paths or files) from /proc/swaps, or None when unreadable."""
    txt = _read(os.path.join(proc_root, 'swaps'), 1 << 16)
    if txt is None:
        return None
    return [_unescape(l.split()[0]) for l in txt.splitlines()[1:] if l.split()]


def _majmin_real(sys_root: str, mm: str):
    p = os.path.join(sys_root, 'dev', 'block', mm)
    return os.path.realpath(p) if os.path.lexists(p) else None


def _leaf_disks(sys_root: str, name: str, seen=None):
    """Whole physical disks beneath a device-mapper or md device (partitions resolved to their parent disk). None when the
    dependency list cannot be read: an unknown dependency is never treated as none."""
    seen = seen if seen is not None else set()
    if name in seen:
        return set()
    seen.add(name)
    try:
        slaves = os.listdir(os.path.join(sys_root, 'block', name, 'slaves'))
    except OSError:
        return None
    out = set()
    for s in slaves:
        d = _parent_disk(sys_root, s)
        if d.startswith(('dm-', 'md')):
            sub = _leaf_disks(sys_root, d, seen)
            if sub is None:
                return None
            out |= sub
        else:
            out.add(d)
    return out


def disks_of_majmin(sys_root: str, mm: str):
    """The whole physical disks that back a mounted device number; set() for anonymous devices (major 0); None if unknown."""
    if mm.startswith('0:'):
        return set()
    real = _majmin_real(sys_root, mm)
    if real is None:
        return None
    name = os.path.basename(real)
    disk = os.path.basename(os.path.dirname(real)) if os.path.exists(os.path.join(real, 'partition')) else name
    if disk.startswith(('dm-', 'md')):
        return _leaf_disks(sys_root, disk)
    return {disk}


def disks_of_path(sys_root: str, path: str):
    """The physical disks that hold `path` (None when that cannot be established)."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return disks_of_majmin(sys_root, f'{os.major(st.st_dev)}:{os.minor(st.st_dev)}')


def _identity(real: str, sys_root: str) -> str | None:
    """Stable hardware identity: USB vendor, product and serial, found by walking up from the block device. A device
    with no serial has no identity (None): it cannot be told apart from a replacement."""
    top = os.path.realpath(sys_root)
    d = real
    for _ in range(12):
        d = os.path.dirname(d)
        if not d.startswith(top) or d == top:
            break
        v, p, s = _read(os.path.join(d, 'idVendor'), 16), _read(os.path.join(d, 'idProduct'), 16), \
            _read(os.path.join(d, 'serial'), 128)
        if v and p:
            return f'usb:{v}:{p}:{s}' if s and re.fullmatch(r'[A-Za-z0-9._:\- ]{1,100}', s) else None
    return None


def _transport(real: str, name: str) -> str:
    if any(re.fullmatch(r'usb\d+', p) for p in real.split(os.sep)):
        return 'usb'
    return 'nvme' if name.startswith('nvme') else 'other'


def _holders(path: str):
    """Names of the devices stacked on this one, or None when the list cannot be read."""
    try:
        return tuple(sorted(os.listdir(os.path.join(path, 'holders'))))
    except OSError:
        return None


def _parent_disk(sys_root: str, name: str) -> str:
    """Whole-disk name of a partition (or the name itself)."""
    blk = os.path.join(sys_root, 'block')
    if os.path.isdir(os.path.join(blk, name)):
        return name
    for d in (os.listdir(blk) if os.path.isdir(blk) else ()):
        if os.path.isdir(os.path.join(blk, d, name)):
            return d
    return name


def read_marker_and_root(root: str) -> tuple:
    """(names, marker bytes or None, has_archives) of a mounted volume root. Read-only, bounded, never follows links."""
    names, marker, archives = [], None, False
    try:
        with os.scandir(root) as it:
            for e in it:
                if len(names) >= MAX_ROOT_NAMES:
                    break
                names.append(e.name)
    except OSError:
        return (), None, False
    try:
        fd = os.open(os.path.join(root, MARKER_NAME), os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
        try:
            if stat.S_ISREG(os.fstat(fd).st_mode):
                marker = os.read(fd, MAX_MARKER_BYTES + 1)
        finally:
            os.close(fd)
    except OSError:
        marker = None
    for n in sorted(names)[:MAX_ARCHIVE_DIRS]:
        p = os.path.join(root, n)
        try:
            if stat.S_ISDIR(os.lstat(p).st_mode) and stat.S_ISREG(os.lstat(os.path.join(p, 'COMPLETE')).st_mode):
                archives = True
                break
        except OSError:
            continue
    return tuple(names), marker, archives


def _label(dev_root: str, name: str) -> str | None:
    base = os.path.join(dev_root, 'disk', 'by-label')
    try:
        for e in os.listdir(base):
            if os.path.basename(os.path.realpath(os.path.join(base, e))) == name:
                return _unescape(e)[:32]
    except OSError:
        pass
    return None


def _under(mp: str, root: str) -> bool:
    root = root.rstrip('/') or '/'
    return mp == root or mp.startswith(root + '/')


def read_devices(sys_root='/sys', proc_root='/proc', dev_root='/dev', *, store_disks=(), store_paths=(),
                 import_roots=(), sniffer=None) -> tuple:
    """RawDevice for every whole disk. Fail closed: a mount table, swap list, holder list, dependency list or device
    number that cannot be read, or a root filesystem that cannot be mapped to a disk, flags the devices unreadable (never
    safe). Duplicate identities are made ambiguous (None) for BOTH devices. `store_paths` (the durable store, cache) and
    `import_roots` (where setlist media is mounted) come from the caller's trusted configuration."""
    blk = os.path.join(sys_root, 'block')
    mi, swp = _mountinfo(proc_root), _swaps(proc_root)
    try:
        names = sorted(os.listdir(blk))
    except OSError:
        return ()
    global_bad = mi is None or swp is None
    mi, swp = mi or [], swp or []
    boot_disks, import_disks, store_all, mounts, swap_names, swap_disks = set(), set(), set(store_disks), {}, set(), set()
    for mm, mp, fst, ro in mi:
        disks = disks_of_majmin(sys_root, mm)
        if disks is None:
            global_bad = True
            continue
        real = _majmin_real(sys_root, mm)
        if real is not None:
            mounts.setdefault(os.path.basename(real), []).append((mp, fst, ro))
        if mp in SYSTEM_MOUNTS:
            boot_disks |= disks
        if any(_under(mp, r) for r in import_roots):
            import_disks |= disks
    for sp in swp:
        if sp.startswith('/dev/'):
            name = os.path.basename(os.path.realpath(os.path.join(dev_root, sp[5:])))
            swap_names.add(name)
            disk = _parent_disk(sys_root, name)
            disks = _leaf_disks(sys_root, disk) if disk.startswith(('dm-', 'md')) else {disk}
        else:
            disks = disks_of_path(sys_root, sp)
        if disks is None:
            global_bad = True
        else:
            swap_disks |= disks
    for sp in store_paths:
        disks = disks_of_path(sys_root, sp)
        if not disks:                       # unknown, or on an anonymous filesystem: the store's device is not established
            global_bad = True
        else:
            store_all |= disks
    if not boot_disks:
        global_bad = True                                   # '/' is not on a block device we can name: nothing is safe
    devs = []
    for name in names:
        if SKIP.fullmatch(name) or not _NAME.fullmatch(name):
            continue
        base = os.path.join(blk, name)
        real = os.path.realpath(base)
        bad = global_bad
        try:
            size = int(_read(os.path.join(base, 'size'), 32) or '') * 512
        except ValueError:
            size, bad = 0, True
        rem = _read(os.path.join(base, 'removable'), 8)
        removable = rem == '1'
        bad |= rem not in ('0', '1')
        seq, devt = _read(os.path.join(base, 'diskseq'), 24), _read(os.path.join(base, 'dev'), 24)
        seq = seq if seq and re.fullmatch(r'[0-9]{1,20}', seq) else None
        devt = devt if devt and re.fullmatch(r'[0-9]{1,6}:[0-9]{1,7}', devt) else None
        try:
            subs = sorted(e for e in os.listdir(base) if e.startswith(name) and os.path.isdir(os.path.join(base, e)))
        except OSError:
            subs, bad = [], True
        dh = _holders(base)
        bad |= dh is None
        parts = []
        for pn in subs or [name]:
            whole = pn == name
            pdir = base if whole else os.path.join(base, pn)
            try:
                psize = size if whole else int(_read(os.path.join(pdir, 'size'), 32) or '') * 512
            except ValueError:
                psize, bad = 0, True
            fst, mpts, ro = None, [], False
            for mp, f, r in mounts.get(pn, ()):
                mpts.append(mp)
                fst, ro = f, r
            if fst is None:
                try:
                    if sniffer is not None:
                        fst = sniffer(pn)
                    else:
                        with open(os.path.join(dev_root, pn), 'rb') as fh:
                            fst = sniff_fstype(fh.read(8192))
                except OSError:
                    fst = None                      # unreadable: unknown, so unsupported, never "empty"
            ph = _holders(pdir)
            bad |= ph is None
            parts.append(RawPartition(pn, psize, fst, _label(dev_root, pn), tuple(sorted(mpts)), ro,
                                      pn in swap_names or name in swap_disks or fst == 'swap', fst == 'LVM2_member',
                                      fst == 'linux_raid_member', ph or ()))
        root = next((m for p in parts for m in p.mountpoints), None)
        listing, marker, arch = read_marker_and_root(root) if root else ((), None, False)
        devs.append(RawDevice(name, _identity(real, sys_root), size, _transport(real, name), removable, tuple(parts),
                              dh or (), name in boot_disks, name in store_all, bad, root, listing, marker, arch,
                              diskseq=seq, devt=devt, import_active=name in import_disks))
    count: dict = {}
    for d in devs:
        count[d.identity] = count.get(d.identity, 0) + 1
    return tuple(replace(d, identity=None) if d.identity and count[d.identity] > 1 else d for d in devs)
