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
SYSTEM_MOUNTS = ('/', '/boot', '/boot/efi', '/usr', '/var', '/home', '/etc')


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


def _mounts(proc_root: str) -> dict:
    """kernel device name -> [(mountpoint, fstype, read_only)] from proc/mounts. Source paths resolve through links."""
    out: dict = {}
    txt = _read(os.path.join(proc_root, 'mounts'), 1 << 20) or ''
    for line in txt.splitlines():
        f = line.split(' ')
        if len(f) < 4 or not f[0].startswith('/dev/'):
            continue
        src = os.path.realpath(f[0]) if os.path.exists(f[0]) else f[0]
        out.setdefault(os.path.basename(src), []).append((_unescape(f[1]), f[2], 'ro' in f[3].split(',')))
    return out


def _swaps(proc_root: str) -> set:
    txt = _read(os.path.join(proc_root, 'swaps'), 1 << 16) or ''
    return {os.path.basename(os.path.realpath(l.split()[0])) for l in txt.splitlines()[1:] if l.split()}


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


def _holders(path: str) -> tuple:
    try:
        return tuple(sorted(os.listdir(os.path.join(path, 'holders'))))
    except OSError:
        return ()


def _slaves_closure(sys_root: str, name: str, seen=None) -> set:
    """Whole disks beneath a dm/md device (so a root on LVM or RAID marks its backing disks as boot devices)."""
    seen = seen if seen is not None else set()
    if name in seen:
        return set()
    seen.add(name)
    try:
        slaves = os.listdir(os.path.join(sys_root, 'block', name, 'slaves'))
    except OSError:
        return set()
    out = set()
    for s in slaves:
        out |= _slaves_closure(sys_root, s, seen) or {s}
    return out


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


def read_devices(sys_root='/sys', proc_root='/proc', dev_root='/dev', *, store_disks=(), sniffer=None) -> tuple:
    """RawDevice for every whole disk. Duplicate identities are made ambiguous (None) for BOTH devices. Unknown or
    unreadable topology is flagged, never guessed: if '/' cannot be mapped to a disk, every device is unreadable."""
    blk = os.path.join(sys_root, 'block')
    mounts, swaps = _mounts(proc_root), _swaps(proc_root)
    try:
        names = sorted(os.listdir(blk))
    except OSError:
        return ()
    boot_disks = set()
    for mp_name, entries in mounts.items():
        for mp, _fs, _ro in entries:
            if mp in SYSTEM_MOUNTS:
                disks = _slaves_closure(sys_root, mp_name) if mp_name.startswith(('dm-', 'md')) else \
                    {_parent_disk(sys_root, mp_name)}
                boot_disks |= disks
    root_unmapped = not any(e[0] == '/' for m in mounts.values() for e in m)
    devs = []
    for name in names:
        if SKIP.fullmatch(name) or not _NAME.fullmatch(name):
            continue
        base = os.path.join(blk, name)
        real = os.path.realpath(base)
        try:
            size = int(_read(os.path.join(base, 'size'), 32) or '0') * 512
        except ValueError:
            size = 0
        removable = _read(os.path.join(base, 'removable'), 8) == '1'
        subs = sorted(e for e in os.listdir(base) if e.startswith(name) and os.path.isdir(os.path.join(base, e)))
        parts = []
        for pn in subs or [name]:
            whole = pn == name
            pdir = base if whole else os.path.join(base, pn)
            try:
                psize = size if whole else int(_read(os.path.join(pdir, 'size'), 32) or '0') * 512
            except ValueError:
                psize = 0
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
            parts.append(RawPartition(pn, psize, fst, _label(dev_root, pn), tuple(sorted(mpts)), ro,
                                      pn in swaps or fst == 'swap', fst == 'LVM2_member', fst == 'linux_raid_member',
                                      _holders(pdir)))
        root = next((m for p in parts for m in p.mountpoints), None)
        listing, marker, arch = read_marker_and_root(root) if root else ((), None, False)
        devs.append(RawDevice(name, _identity(real, sys_root), size, _transport(real, name), removable, tuple(parts),
                              _holders(base), name in boot_disks, name in store_disks, root_unmapped, root, listing,
                              marker, arch))
    count: dict = {}
    for d in devs:
        count[d.identity] = count.get(d.identity, 0) + 1
    return tuple(replace(d, identity=None) if d.identity and count[d.identity] > 1 else d for d in devs)
