"""Fixtures for the removable-media tests: a fake media system and device builders. No real device is ever touched."""
from cue.media import model as M
from cue.media.system import FakeMediaSystem

GiB = 1 << 30


def part(name, fs='exfat', label='', mounts=(), **kw):
    return M.RawPartition(name, 8 * GiB, fs, label, tuple(mounts), **kw)


def device(name='sdb', serial='A1', size=16 * GiB, fs='exfat', label='', mounts=(), **kw):
    """A removable USB stick with one partition, by default an unprepared exFAT volume without a marker."""
    parts = kw.pop('partitions', (part(name + '1', fs, label, mounts),))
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
                       boot=True)


def system(*devs):
    s = FakeMediaSystem()
    for d in devs:
        s.add(d)
    return s


def anonymous(name='sdb'):
    """A USB stick whose hardware identity cannot be established."""
    from dataclasses import replace
    return replace(device(name), identity=None)
