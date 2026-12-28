"""Fixtures for the removable-media tests: a fake media system and device builders. No real device is ever touched."""
import hashlib

from cue.media import model as M
from cue.media.system import FakeMediaSystem

GiB = 1 << 30


def part(name, fs='exfat', label='', mounts=(), **kw):
    return M.RawPartition(name, 8 * GiB, fs, label, tuple(mounts), **kw)


def seq_of(name, serial, size=16 * GiB):
    """A deterministic kernel disk sequence for a (name, serial, size) device: equal arguments, one instance."""
    return str(1000 + int(hashlib.sha256(f'{name}|{serial}|{size}'.encode()).hexdigest()[:6], 16) % 1000000)


def devt_of(name):
    return f'8:{(ord(name[2]) - 97) * 16}' if len(name) > 2 and name[:2] == 'sd' else '259:0'


def device(name='sdb', serial='A1', size=16 * GiB, fs='exfat', label='', mounts=(), **kw):
    """A removable USB stick with one partition, by default an unprepared exFAT volume without a marker. `diskseq` makes
    a different physical INSTANCE (a replacement) under the same name and serial."""
    parts = kw.pop('partitions', (part(name + '1', fs, label, mounts),))
    kw.setdefault('diskseq', seq_of(name, serial, size))
    kw.setdefault('devt', devt_of(name))
    return M.RawDevice(name, f'usb:0781:5567:{serial}', size, 'usb', True, parts, **kw)


def prepared(name='sdb', serial='B1', root=None, archives=False, **kw):
    mp = ('/media/backup',) if root else ()
    base = dict(mount_root=root, marker_bytes=M.encode_marker(M.new_media_uuid(), '2026-12-27'),
                root_names=(M.MARKER_NAME,), has_archives=archives)
    base.update(kw)
    return device(name, serial, fs='exfat', label=M.BACKUP_LABEL, mounts=mp, **base)


def internal(name='sda'):
    return M.RawDevice(name, 'ata:INTERNAL:SSD1', 128 * GiB, 'other', False,
                       (part(name + '1', 'ext4', mounts=('/',)), part(name + '2', 'vfat', mounts=('/boot/efi',))),
                       boot=True, diskseq='1', devt='8:0')


def system(*devs):
    s = FakeMediaSystem()
    for d in devs:
        s.add(d)
    return s


def anonymous(name='sdb'):
    """A USB stick whose hardware identity cannot be established."""
    from dataclasses import replace
    return replace(device(name), identity=None)


class SysTree:
    """A fabricated /sys, /proc and /dev tree on disk (read by the real discovery code). Nothing real is touched."""

    def __init__(self, root):
        import os
        self.root = os.path.realpath(root)
        for d in ('sys/block', 'sys/dev/block', 'proc/self', 'dev', 'sys/devices/pci0/usb1/1-2/host/block',
                  'sys/devices/pci0/usb1/1-3/host/block', 'sys/devices/pci0/ata1/block'):
            os.makedirs(os.path.join(self.root, d))
        self.majmin = {}
        self.entries = []
        self.nextid = 1

    def w(self, rel, text=''):
        import os
        p = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, 'w') as f:
            f.write(text)

    def disk(self, name, usb=True, serial='SER1', size=1000, removable=1, parts=(), seq=None, devt=None, port='1-2',
             holders=True, diskseq=True):
        import os
        base = f'sys/devices/pci0/usb1/{port}/host/block/{name}' if usb else f'sys/devices/pci0/ata1/block/{name}'
        if usb:
            self.w(f'sys/devices/pci0/usb1/{port}/idVendor', '0781')
            self.w(f'sys/devices/pci0/usb1/{port}/idProduct', '5567')
            if serial:
                self.w(f'sys/devices/pci0/usb1/{port}/serial', serial)
        self.w(base + '/size', str(size))
        self.w(base + '/removable', str(removable))
        n = len(self.majmin) + 1
        devt = devt or f'8:{16 * n}'
        self.w(base + '/dev', devt)
        if diskseq:
            self.w(base + '/diskseq', str(seq or 100 + n))
        if holders:
            os.makedirs(os.path.join(self.root, base, 'holders'), exist_ok=True)
        self.majmin[name] = devt
        os.symlink(os.path.join(self.root, base), os.path.join(self.root, 'sys/block', name))
        os.symlink(os.path.join(self.root, base), os.path.join(self.root, 'sys/dev/block', devt))
        for i, p in enumerate(parts, 1):
            self.w(f'{base}/{p}/size', '500')
            self.w(f'{base}/{p}/partition', str(i))
            os.makedirs(os.path.join(self.root, base, p, 'holders'), exist_ok=True)
            pm = f'{devt.split(":")[0]}:{int(devt.split(":")[1]) + i}'
            self.majmin[p] = pm
            os.symlink(os.path.join(self.root, base, p), os.path.join(self.root, 'sys/dev/block', pm))
        return base

    def dm(self, name, slaves, major=253, minor=0):
        """A device-mapper device (for example LVM) stacked on partitions or disks."""
        import os
        base = f'sys/devices/virtual/block/{name}'
        os.makedirs(os.path.join(self.root, base, 'slaves'), exist_ok=True)
        os.makedirs(os.path.join(self.root, base, 'holders'), exist_ok=True)
        self.w(base + '/size', '1000')
        for s in slaves:
            os.symlink('.', os.path.join(self.root, base, 'slaves', s))
        os.symlink(os.path.join(self.root, base), os.path.join(self.root, 'sys/block', name))
        mm = f'{major}:{minor}'
        os.symlink(os.path.join(self.root, base), os.path.join(self.root, 'sys/dev/block', mm))
        self.majmin[name] = mm
        return mm

    def mounts(self, *rows):
        """rows: (device name or 'anon', mountpoint, fstype[, opts])."""
        lines = []
        for i, r in enumerate(rows, 1):
            name, mp, fst = r[0], r[1], r[2]
            opts = r[3] if len(r) > 3 else 'rw,noatime'
            mm = '0:' + str(40 + i) if name == 'anon' else self.majmin[name]
            lines.append(f'{i} 1 {mm} / {mp} {opts} - {fst} /dev/{name} rw')
        self.w('proc/self/mountinfo', '\n'.join(lines) + '\n')

    def swaps(self, *paths):
        self.w('proc/swaps', 'Filename Type Size Used Priority\n' + ''.join(f'{p} partition 1 0 -2\n' for p in paths))

    def scan(self, **kw):
        import os
        from cue.media import facts
        return facts.read_devices(os.path.join(self.root, 'sys'), os.path.join(self.root, 'proc'),
                                  os.path.join(self.root, 'dev'), sniffer=kw.pop('sniffer', lambda n: None), **kw)


class World:
    """A simulated machine for the privileged helper: the devices the kernel reports, the ordered events the helper caused
    (argv, wipe, marker write) and hooks that swap or remove a device at a chosen moment. Nothing real exists here."""

    def __init__(self, *devs):
        self.devs = list(devs)
        self.events = []
        self.hook = None               # called with the index of each new event (1-based) AFTER it happened
        self.busy = False
        self.lock_hook = None
        self.open_hook = None

    def probe(self):
        return tuple(self.devs)

    def record(self, ev):
        self.events.append(ev)
        if self.hook:
            self.hook(len(self.events))

    def stick(self):
        return next(d for d in self.devs if d.name == 'sdb')

    def replace_stick(self, **kw):
        """A different physical instance answers at the same name, serial and capacity."""
        from dataclasses import replace
        i = next(i for i, d in enumerate(self.devs) if d.name == 'sdb')
        old = self.devs[i]
        self.devs[i] = replace(old, diskseq=str(int(old.diskseq) + 7777), partitions=(part('sdb1', 'exfat'),), **kw)

    def remove_stick(self):
        self.devs = [d for d in self.devs if d.name != 'sdb']

    def seqs(self):
        return {d.diskseq for d in self.devs}


class FakeHandle:
    def __init__(self, world, seq):
        self.w, self.seq = world, seq

    def alive(self):
        return self.seq in self.w.seqs()

    def exclusive_free(self):
        return not self.w.busy

    def wipe(self):
        if not self.alive():
            raise OSError('the retained handle is dead')
        self.w.record(('wipe',))

    def write_partition_table(self, table):
        from dataclasses import replace
        if not self.alive():
            raise OSError('the retained handle is dead')
        if len(table) != 512 or table[510:] != b'\x55\xaa':
            raise OSError('not a partition table')
        self.w.record(('partition', table))
        i = next((i for i, d in enumerate(self.w.devs) if d.diskseq == self.seq), None)
        if i is None:
            raise OSError('the retained handle is dead')
        d = self.w.devs[i]
        self.w.devs[i] = replace(d, partitions=(part(d.name + '1', None),))

    def partition_devt(self, n):
        return f'8:{n}'

    def check_node(self, node):
        if getattr(self.w, 'stale_nodes', False):
            return False
        return node.startswith('/dev/disk/by-diskseq/') and node.split('/')[-1].split('-')[0] in self.w.seqs()

    def close(self):
        self.closed_after = len(self.w.events)


class FakeOps:
    def __init__(self, world):
        self.w = world

    def open(self, seq, devt):
        from cue.media import helper as H
        if self.w.open_hook:
            self.w.open_hook()
        d = next((d for d in self.w.devs if d.diskseq == seq), None)
        if d is None:
            raise H.DeviceChanged(M.DEVICE_GONE)
        if d.devt != devt:
            raise H.DeviceChanged(M.DEVICE_REPLACED)
        self.last = FakeHandle(self.w, seq)
        self.last.closed_after = None
        return self.last
