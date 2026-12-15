"""Discovery eligibility and read-only mounting: lsblk fixtures and fake runners (SIMULATED; no real device)."""
import json
import os
import shutil
import subprocess
import unittest
from types import SimpleNamespace

from cue.usb import DirectoryProvider, LsblkProvider, Source, SourceError, parse_lsblk, readonly_flags
from tests.helpers import TempDirCase


def part(name, fstype='vfat', uuid='AAAA-1111', label='STAGE', mounts=(None,), **kw):
    return {'name': name, 'path': f'/dev/{name}', 'type': 'part', 'fstype': fstype, 'uuid': uuid, 'label': label,
            'mountpoints': list(mounts), 'size': 1000, **kw}


def disk(name, tran='usb', children=(), **kw):
    return {'name': name, 'path': f'/dev/{name}', 'type': 'disk', 'tran': tran, 'rm': True,
            'mountpoints': [None], 'children': list(children), **kw}


FS = ('vfat', 'exfat')


class EligibilityTests(unittest.TestCase):
    def scan(self, *disks, fs=FS, cache='/var/lib/cue/setlists'):
        return parse_lsblk({'blockdevices': list(disks)}, fs, cache)

    def test_usb_stick_is_eligible_with_stable_identity_not_device_name(self):
        a = self.scan(disk('sdb', children=[part('sdb1')])).sources
        b = self.scan(disk('sdz', children=[part('sdz9')])).sources
        self.assertEqual([s.identity for s in a], ['uuid:AAAA-1111'])
        self.assertEqual(a[0].identity, b[0].identity)

    def test_system_disk_and_other_transports_excluded(self):
        sys = disk('sda', tran='sata', children=[part('sda1', 'ext4', mounts=['/'])])
        usb_with_root = disk('sdc', children=[part('sdc1', mounts=['/boot/efi']), part('sdc2', 'ext4', 'u2', mounts=['/'])])
        s = self.scan(sys, usb_with_root)
        self.assertEqual(s.sources, [])
        self.assertTrue(any('system' in m for m in s.ignored))

    def test_disk_holding_the_cache_is_excluded(self):
        d = disk('sdd', children=[part('sdd1', 'exfat', mounts=['/data'])])
        self.assertEqual(self.scan(d, cache='/data/cue/setlists').sources, [])
        self.assertEqual(len(self.scan(d, cache='/var/lib/cue/setlists').sources), 1)

    def test_unsupported_and_missing_filesystems_reported(self):
        s = self.scan(disk('sdb', children=[part('sdb1', 'ext4'), part('sdb2', None, uuid=None)]))
        self.assertEqual(s.sources, [])
        self.assertIn('unsupported filesystem "ext4"', ' '.join(s.ignored))
        self.assertIn('no filesystem', ' '.join(s.ignored))

    def test_ntfs_only_when_configured(self):
        d = disk('sdb', children=[part('sdb1', 'ntfs')])
        self.assertEqual(self.scan(d).sources, [])
        self.assertEqual(len(self.scan(d, fs=('vfat', 'ntfs')).sources), 1)

    def test_multiple_partitions_and_devices_listed_deterministically(self):
        d1 = disk('sdb', children=[part('sdb1', uuid='B'), part('sdb2', 'exfat', uuid='A')])
        d2 = disk('sdc', children=[part('sdc1', uuid='C')])
        ids = [s.identity for s in self.scan(d1, d2).sources]
        self.assertEqual(ids, ['uuid:A', 'uuid:B', 'uuid:C'])
        self.assertEqual(ids, [s.identity for s in self.scan(d2, d1).sources])

    def test_whole_disk_filesystem_and_missing_identifier(self):
        self.assertEqual(len(self.scan(disk('sdb', fstype='vfat', uuid='X', label=None)).sources), 1)
        s = self.scan(disk('sdb', children=[part('sdb1', uuid=None)]))
        self.assertEqual(s.sources, [])
        self.assertIn('no stable', ' '.join(s.ignored))

    def test_label_change_keeps_identity(self):
        a = self.scan(disk('sdb', children=[part('sdb1', label='ONE')])).sources[0]
        b = self.scan(disk('sdb', children=[part('sdb1', label='TWO')])).sources[0]
        self.assertEqual(a.identity, b.identity)

    def test_non_storage_usb_peripherals_never_appear_as_block_devices(self):
        # HID controllers and audio interfaces have no lsblk entry; non-disk types are ignored too.
        self.assertEqual(self.scan({'name': 'sr0', 'type': 'rom', 'tran': 'usb'}, {'name': 'loop0', 'type': 'loop'}).sources, [])


class FakeRun:
    """Records argv lists; answers lsblk/udisksctl like a minimal system."""
    def __init__(self, mounted=None, mount_ok=True, mp='/media/cue/STAGE'):
        self.calls, self.mounted, self.mount_ok, self.mp = [], mounted, mount_ok, mp

    def __call__(self, argv, timeout):
        self.calls.append(list(argv))
        if argv[0] == 'lsblk':
            node = {'name': 'sdb1', 'mountpoints': [self.mounted]}
            return SimpleNamespace(returncode=0, stdout=json.dumps({'blockdevices': [node]}), stderr='')
        if argv[:2] == ['udisksctl', 'mount']:
            if not self.mount_ok:
                return SimpleNamespace(returncode=1, stdout='', stderr='Error mounting: bad superblock')
            self.mounted = self.mp
            return SimpleNamespace(returncode=0, stdout='Mounted', stderr='')
        if argv[:2] == ['udisksctl', 'unmount']:
            self.mounted = None
            return SimpleNamespace(returncode=0, stdout='', stderr='')
        raise AssertionError(argv)

    def verbs(self):
        return [c[1] for c in self.calls if c[0] == 'udisksctl']


def flags(ro=True, nosuid=True, nodev=True, noexec=True):
    v = (os.ST_RDONLY if ro else 0) | (os.ST_NOSUID if nosuid else 0) | (os.ST_NODEV if nodev else 0) | (os.ST_NOEXEC if noexec else 0)
    return lambda path: SimpleNamespace(f_flag=v)


class MountTests(unittest.TestCase):
    SRC = Source('uuid:AAAA-1111', '/dev/sdb1; rm -rf /', 'vfat')

    def provider(self, run, **kw):
        return LsblkProvider(FS, mount_timeout=5, run=run, statvfs=flags(**kw))

    def test_mounts_read_only_with_safe_options_without_shell_and_unmounts_own_mount(self):
        run = FakeRun()
        with self.provider(run).open(self.SRC) as root:
            self.assertEqual(root, '/media/cue/STAGE')
        mount = next(c for c in run.calls if c[:2] == ['udisksctl', 'mount'])
        self.assertIn('ro,nosuid,nodev,noexec', mount)
        self.assertIn('/dev/sdb1; rm -rf /', mount)          # a single argv element, never shell-interpolated
        self.assertEqual(run.verbs(), ['mount', 'unmount'])

    def test_rw_mount_is_rejected_and_cleaned_up(self):
        run = FakeRun()
        with self.assertRaises(SourceError) as cm:
            with self.provider(run, ro=False).open(self.SRC):
                self.fail('must not yield a writable source')
        self.assertIn('read-write', str(cm.exception))
        self.assertEqual(run.verbs(), ['mount', 'unmount'])

    def test_foreign_read_only_mount_is_used_but_never_unmounted(self):
        run = FakeRun(mounted='/mnt/other')
        with self.provider(run).open(self.SRC) as root:
            self.assertEqual(root, '/mnt/other')
        self.assertEqual(run.verbs(), [])

    def test_foreign_read_write_mount_is_refused_and_left_mounted(self):
        run = FakeRun(mounted='/mnt/other')
        with self.assertRaises(SourceError):
            with self.provider(run, ro=False).open(self.SRC):
                pass
        self.assertEqual(run.verbs(), [])
        self.assertEqual(run.mounted, '/mnt/other')

    def test_mount_failure_reported_without_unmount(self):
        run = FakeRun(mount_ok=False)
        with self.assertRaises(SourceError) as cm:
            with self.provider(run).open(self.SRC):
                pass
        self.assertIn('bad superblock', str(cm.exception))
        self.assertEqual(run.verbs(), ['mount'])

    def test_unmount_happens_even_if_import_raises(self):
        run = FakeRun()
        with self.assertRaises(RuntimeError):
            with self.provider(run).open(self.SRC):
                raise RuntimeError('import failed')
        self.assertEqual(run.verbs(), ['mount', 'unmount'])

    def test_scan_failure_is_a_diagnostic_not_a_crash(self):
        def boom(argv, timeout):
            raise FileNotFoundError('lsblk')
        scan = LsblkProvider(FS, run=boom).scan()
        self.assertEqual(scan.sources, [])
        self.assertIn('device listing failed', scan.ignored[0])

    def test_readonly_flags_report_missing_hardening(self):
        self.assertEqual(readonly_flags('/x', flags(noexec=False)), (True, ['noexec']))
        self.assertEqual(readonly_flags('/x', flags(ro=False))[0], False)

    @unittest.skipUnless(shutil.which('lsblk'), 'lsblk not installed')
    def test_real_lsblk_output_parses(self):
        """REAL lsblk on this machine: proves the command line and parser agree; sees no USB in a container."""
        scan = LsblkProvider(FS).scan()
        self.assertIsInstance(scan.sources, list)
        self.assertFalse(any('failed' in m for m in scan.ignored), scan.ignored)


class DirectoryProviderTests(TempDirCase):
    def test_simulated_source_yields_directory_and_disappears_with_it(self):
        p = DirectoryProvider(self.tmp)
        (src,) = p.scan().sources
        with p.open(src) as root:
            self.assertEqual(root, os.path.realpath(self.tmp))
        shutil.rmtree(self.tmp)
        self.assertEqual(p.scan().sources, [])


if __name__ == '__main__':
    unittest.main()
