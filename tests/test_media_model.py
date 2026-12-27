"""Media discovery, classification, marker and naming (V4.3, simulation only; no real device is touched)."""
import datetime
import inspect
import os
import tempfile
import unittest

from cue.media import facts, model as M, naming, system as S
from tests import mediarig as R


class MarkerTests(unittest.TestCase):
    def test_round_trip_and_clock_unavailable(self):
        u = M.new_media_uuid()
        for date in ('2026-12-27', None):
            st, m = M.parse_marker(M.encode_marker(u, date))
            self.assertEqual((st, m.media_uuid, m.prepared), ('valid', u, date))

    def test_missing_malformed_and_newer_are_distinct(self):
        self.assertEqual(M.parse_marker(None)[0], 'missing')
        for bad in (b'', b'{', b'[]', b'{"format":1}', b'x' * 2000,
                    b'{"format":1,"kind":"cue-backup-media","media":"nope","prepared":null}',
                    b'{"format":1,"kind":"cue-backup-media","media":"%s","prepared":null,"extra":1}'
                    % M.new_media_uuid().encode(),
                    b'{"format":1,"format":1,"kind":"cue-backup-media"}'):
            self.assertEqual(M.parse_marker(bad)[0], 'malformed', bad[:30])
        newer = b'{"format":2,"kind":"cue-backup-media","media":"x","prepared":"y"}'
        self.assertEqual(M.parse_marker(newer), ('newer', None))

    def test_marker_content_is_validated_on_encode(self):
        with self.assertRaises(ValueError):
            M.encode_marker('not-a-uuid', None)
        with self.assertRaises(ValueError):
            M.encode_marker(M.new_media_uuid(), 'yesterday')


class ClassificationTests(unittest.TestCase):
    def test_roles(self):
        self.assertEqual(M.classify(R.device()).role, M.UNPREPARED)
        self.assertEqual(M.classify(R.prepared()).role, M.PREPARED_BACKUP)
        stick = R.device(root_names=('01 intro.wav', '02 song.mp3'))
        self.assertEqual(M.classify(stick).role, M.SETLIST)
        self.assertEqual(M.classify(R.device(fs=None)).role, M.DAMAGED_OR_UNSUPPORTED)
        self.assertEqual(M.classify(R.internal()).role, M.PROTECTED)

    def test_a_valid_marker_wins_over_audio_files_but_a_marker_grants_no_eligibility(self):
        d = R.prepared(root_names=('a.wav',), boot=True)
        c = M.classify(d)
        self.assertEqual(c.role, M.PROTECTED)
        self.assertFalse(c.eligible_for_preparation)
        self.assertFalse(c.archive_capable)

    def test_newer_or_malformed_marker(self):
        newer = M.classify(R.device(marker_bytes=b'{"format":9,"kind":"cue-backup-media"}'))
        self.assertEqual((newer.role, newer.marker, newer.archive_capable), (M.DAMAGED_OR_UNSUPPORTED, 'newer', False))
        bad = M.classify(R.device(marker_bytes=b'garbage'))
        self.assertEqual((bad.role, bad.marker), (M.UNPREPARED, 'malformed'))
        self.assertTrue(bad.eligible_for_preparation)       # offered for explicit preparation, never trusted as prepared

    def test_existing_compatible_media_with_archives_but_no_marker_is_archive_capable(self):
        for fs in ('vfat', 'exfat', 'ntfs', 'ext4'):
            d = M.classify(R.device(fs=fs, has_archives=True))
            self.assertTrue(d.archive_capable, fs)
            self.assertEqual(d.role, M.UNPREPARED)
        self.assertFalse(M.classify(R.device()).archive_capable)

    def test_every_protection_is_a_refusal_reason(self):
        cases = {
            M.BOOT_DEVICE: R.device(boot=True), M.STORE_DEVICE: R.device(store=True),
            M.IDENTITY_AMBIGUOUS: R.anonymous(),
            M.NOT_USB: R.internal(),
            M.SYSTEM_MOUNT: R.device(mounts=('/var',)),
            M.SWAP_ACTIVE: R.device(partitions=(R.part('sdb1', 'swap', swap=True),)),
            M.LVM_MEMBER: R.device(partitions=(R.part('sdb1', 'LVM2_member', lvm_member=True),)),
            M.RAID_MEMBER: R.device(partitions=(R.part('sdb1', 'linux_raid_member', raid_member=True),)),
            M.DEPENDENT_DEVICE: R.device(holders=('dm-0',)),
            M.TOPOLOGY_UNREADABLE: R.device(unreadable=True),
        }
        for code, raw in cases.items():
            d = M.classify(raw)
            self.assertIn(code, d.refusal_reasons, code)
            self.assertFalse(d.eligible_for_preparation, code)

    def test_usb_transport_removable_flag_or_label_alone_prove_nothing(self):
        d = R.device(label=M.BACKUP_LABEL, boot=True)
        self.assertFalse(M.classify(d).eligible_for_preparation)
        self.assertTrue(M.classify(R.device()).eligible_for_preparation)

    def test_import_source_and_transactions_make_media_ineligible_without_changing_its_role(self):
        raw = R.device()
        imp = M.classify(raw, import_identities={raw.identity})
        self.assertIn(M.IMPORT_SOURCE, imp.refusal_reasons)
        self.assertFalse(imp.eligible_for_preparation)
        mid = M.make_media_id(raw.identity, raw.size_bytes)
        busy = M.classify(raw, busy={mid: 'export'})
        self.assertIn(M.IN_TRANSACTION, busy.refusal_reasons)
        self.assertEqual(busy.busy, 'export')

    def test_media_id_is_not_derived_from_the_kernel_path(self):
        a, b = R.device('sdb', 'S1'), R.device('sdc', 'S1')
        self.assertEqual(M.classify(a).media_id, M.classify(b).media_id)
        self.assertNotEqual(M.classify(a).media_id, M.classify(R.device('sdb', 'S2')).media_id)

    def test_public_view_exposes_no_path_name_or_hardware_identity(self):
        raw = R.prepared(root='/media/secret-place')
        d = M.classify(raw)
        text = repr(d.public_view())
        for forbidden in ('/media', 'sdb', 'usb:0781', raw.identity, 'secret-place', 'sha256'):
            self.assertNotIn(forbidden, text)
        self.assertEqual(set(d.public_view()), {'media_id', 'role', 'capacity_bytes', 'filesystem', 'label', 'state',
                                                'eligible_for_preparation', 'refusal_reasons', 'archive_capable',
                                                'marker', 'in_use', 'uses'})

    def test_fat32_has_a_file_limit_others_do_not(self):
        self.assertEqual(M.classify(R.device(fs='vfat', has_archives=True)).max_file_bytes, (4 << 30) - 1)
        self.assertIsNone(M.classify(R.device(fs='exfat')).max_file_bytes)

    def test_topology_revision_changes_with_layout_but_not_with_listing(self):
        a = R.device()
        self.assertEqual(M.topology_revision(a), M.topology_revision(R.device(root_names=('x.wav',))))
        self.assertNotEqual(M.topology_revision(a), M.topology_revision(R.device(mounts=('/mnt/x',))))
        self.assertNotEqual(M.topology_revision(a), M.topology_revision(R.device(serial='other')))


class NamingTests(unittest.TestCase):
    def test_example_shape(self):
        self.assertEqual(naming.archive_name(date='2026-12-27', revision=4, unique='a83f2c'), 'CUE_2026-12-27_v004_a83f2c')
        self.assertEqual(naming.archive_name(date=datetime.date(2026, 12, 27), unique='a83f2c'), 'CUE_2026-12-27_a83f2c')

    def test_clock_uncertainty_falls_back_without_guessing(self):
        for d in (None, '1970-01-01', '2999-01-01', 'junk', 5, datetime.date(2001, 1, 1)):
            self.assertTrue(naming.archive_name(date=d, unique='abcdef').startswith('CUE_undated_'), d)

    def test_uniqueness_is_independent_of_the_clock_and_never_overwrites(self):
        taken = set()
        names = [naming.archive_name(date=None, exists=taken.__contains__) for _ in range(200)]
        for n in names:
            self.assertNotIn(n, taken)
            taken.add(n)
        self.assertEqual(len(set(names)), 200)
        again = naming.archive_name(unique='aaaaaa', exists={'CUE_undated_aaaaaa'}.__contains__)
        self.assertNotEqual(again, 'CUE_undated_aaaaaa')
        self.assertTrue(naming.archive_name(unique='bbbbbb', exists={'CUE_undated_bbbbbb.partial'}.__contains__)
                        != 'CUE_undated_bbbbbb')

    def test_exhaustion_is_an_error_not_a_reuse(self):
        with self.assertRaises(naming.NameExhausted):
            naming.archive_name(exists=lambda n: True)

    def test_names_are_portable_and_generic(self):
        n = naming.archive_name(date='2026-12-27', revision=12)
        self.assertRegex(n, r'^CUE_[0-9a-z-]+(_v\d{3})?_[0-9a-f]{6,12}$')
        for bad in ('cue', 'a b', 'X' * 17, ''):
            with self.assertRaises(ValueError):
                naming.archive_name(app=bad)
        with self.assertRaises(ValueError):
            naming.archive_name(unique='../x')


class LinuxDiscoveryTests(unittest.TestCase):
    """Read-only discovery against a fabricated /sys and /proc tree (mountinfo, major:minor resolution)."""

    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.addCleanup(self.t.cleanup)
        self.tree = R.SysTree(self.t.name)
        self.root = self.tree.root
        self.w, self.disk, self.scan = self.tree.w, self.tree.disk, self.tree.scan

    def test_usb_stick_is_identified_by_hardware_and_internal_disk_is_boot(self):
        self.disk('sda', False, parts=('sda1',), seq=7)
        self.disk('sdb', True, parts=('sdb1',), seq=8)
        self.tree.mounts(('sda1', '/', 'ext4'), ('sdb1', '/media/x', 'vfat'))
        self.tree.swaps()
        devs = {d.name: d for d in self.scan()}
        self.assertTrue(devs['sda'].boot)
        self.assertEqual(devs['sda'].transport, 'other')
        self.assertEqual(devs['sdb'].identity, 'usb:0781:5567:SER1')
        self.assertEqual((devs['sdb'].diskseq, devs['sdb'].devt), ('8', self.tree.majmin['sdb']))
        self.assertFalse(devs['sdb'].boot)
        self.assertEqual(devs['sdb'].partitions[0].mountpoints, ('/media/x',))
        self.assertTrue(M.classify(devs['sdb']).eligible_for_preparation)
        self.assertFalse(M.classify(devs['sda']).eligible_for_preparation)

    def test_no_serial_or_duplicate_serial_is_ambiguous(self):
        self.disk('sda', False, parts=('sda1',))
        self.disk('sdb', True, serial='', parts=('sdb1',))
        self.tree.mounts(('sda1', '/', 'ext4'))
        self.tree.swaps()
        d = {x.name: x for x in self.scan()}['sdb']
        self.assertIsNone(d.identity)
        self.assertIn(M.IDENTITY_AMBIGUOUS, M.classify(d).refusal_reasons)

    def test_two_sticks_with_the_same_serial_are_both_ambiguous(self):
        self.disk('sda', False, parts=('sda1',))
        self.disk('sdb', True, serial='SAME', parts=('sdb1',))
        self.disk('sdc', True, serial='SAME', parts=('sdc1',), port='1-3')
        self.tree.mounts(('sda1', '/', 'ext4'))
        self.tree.swaps()
        devs = {x.name: x for x in self.scan()}
        self.assertEqual((devs['sdb'].identity, devs['sdc'].identity), (None, None))
        self.assertFalse(M.classify(devs['sdb']).eligible_for_preparation)

    def test_unmappable_root_makes_everything_unreadable_not_eligible(self):
        self.disk('sdb', True, parts=('sdb1',))
        self.tree.mounts(('anon', '/', 'overlay'))
        self.tree.swaps()
        d = self.scan()[0]
        self.assertTrue(d.unreadable)
        self.assertFalse(M.classify(d).eligible_for_preparation)

    def test_unreadable_proc_files_and_holders_are_never_evidence_of_safety(self):
        import os
        self.disk('sda', False, parts=('sda1',))
        self.disk('sdb', True, parts=('sdb1',))
        self.tree.mounts(('sda1', '/', 'ext4'))
        self.tree.swaps()
        self.assertFalse(any(d.unreadable for d in self.scan()))
        os.unlink(os.path.join(self.root, 'proc/swaps'))
        self.assertTrue(all(d.unreadable for d in self.scan()))
        self.tree.swaps()
        os.unlink(os.path.join(self.root, 'proc/self/mountinfo'))
        self.assertTrue(all(d.unreadable for d in self.scan()))
        self.tree.mounts(('sda1', '/', 'ext4'))
        os.rmdir(os.path.join(self.root, 'sys/block/sdb/holders'))
        devs = {d.name: d for d in self.scan()}
        self.assertTrue(devs['sdb'].unreadable)
        self.assertFalse(devs['sda'].unreadable)

    def test_malformed_mountinfo_is_unreadable(self):
        self.disk('sda', False, parts=('sda1',))
        self.disk('sdb', True, parts=('sdb1',))
        self.tree.swaps()
        self.w('proc/self/mountinfo', 'garbage\n')
        self.assertTrue(all(d.unreadable for d in self.scan()))

    def test_missing_kernel_instance_number_is_refused(self):
        self.disk('sda', False, parts=('sda1',))
        self.disk('sdb', True, parts=('sdb1',), diskseq=False)
        self.tree.mounts(('sda1', '/', 'ext4'))
        self.tree.swaps()
        d = {x.name: x for x in self.scan()}['sdb']
        self.assertIsNone(d.diskseq)
        self.assertIn(M.INSTANCE_UNKNOWN, M.classify(d).refusal_reasons)
        self.assertFalse(M.classify(d).eligible_for_preparation)

    def test_swap_store_and_marker_and_archives_are_read(self):
        import os
        self.disk('sda', False, parts=('sda1',))
        self.disk('sdb', True, parts=('sdb1',))
        self.disk('sdc', True, serial='SER2', parts=('sdc1',), port='1-3')
        os.makedirs(os.path.join(self.root, 'mnt/vol/ARCH'))
        self.w('mnt/vol/ARCH/COMPLETE', 'x')
        self.w('mnt/vol/' + M.MARKER_NAME, M.encode_marker(M.new_media_uuid(), None).decode())
        self.tree.mounts(('sda1', '/', 'ext4'), ('sdc1', f'{self.root}/mnt/vol', 'exfat', 'ro,noatime'))
        self.tree.swaps('/dev/sdb1')
        devs = {d.name: d for d in self.scan(store_disks={'sdc'})}
        self.assertTrue(devs['sdb'].partitions[0].swap)
        self.assertIn(M.SWAP_ACTIVE, M.classify(devs['sdb']).refusal_reasons)
        c = devs['sdc']
        self.assertTrue(c.store and c.has_archives)
        self.assertEqual(M.parse_marker(c.marker_bytes)[0], 'valid')
        self.assertTrue(c.partitions[0].mount_ro)
        self.assertIn(M.STORE_DEVICE, M.classify(c).refusal_reasons)

    def test_partition_mounts_resolve_to_the_parent_disk_and_store_paths_to_their_disk(self):
        import os
        self.disk('sda', False, parts=('sda1', 'sda2'))
        self.disk('sdb', True, parts=('sdb1',))
        self.disk('sdc', True, serial='S2', parts=('sdc1',), port='1-3')
        os.makedirs(os.path.join(self.root, 'var/lib/cue'))
        self.tree.mounts(('sda2', '/', 'ext4'), ('sda1', '/boot/efi', 'vfat'))
        self.tree.swaps()
        devs = {d.name: d for d in self.scan()}
        self.assertTrue(devs['sda'].boot and not devs['sdb'].boot)
        # a configured store path that cannot be mapped to a disk fails closed for every device
        self.assertTrue(all(d.unreadable for d in self.scan(store_paths=(os.path.join(self.root, 'var/lib/cue'),))))
        self.assertTrue(all(d.unreadable for d in self.scan(store_paths=('/nonexistent/store',))))

    def test_root_on_lvm_marks_every_backing_disk_as_boot(self):
        self.disk('sda', False, parts=('sda1', 'sda2'))
        self.disk('sdb', False, parts=('sdb1',), seq=55)
        self.disk('sdc', True, serial='S3', parts=('sdc1',), port='1-3')
        self.tree.dm('dm-0', ['sda2', 'sdb1'])
        self.tree.mounts(('dm-0', '/', 'ext4'), ('sda1', '/boot', 'ext4'))
        self.tree.swaps()
        devs = {d.name: d for d in self.scan()}
        self.assertTrue(devs['sda'].boot and devs['sdb'].boot and not devs['sdc'].boot)

    def test_a_dm_device_whose_dependencies_cannot_be_read_is_unreadable_everywhere(self):
        import shutil
        self.disk('sda', False, parts=('sda1',))
        self.disk('sdc', True, serial='S3', parts=('sdc1',), port='1-3')
        self.tree.dm('dm-0', ['sda1'])
        shutil.rmtree(self.root + '/sys/devices/virtual/block/dm-0/slaves')
        self.tree.mounts(('dm-0', '/', 'ext4'))
        self.tree.swaps()
        self.assertTrue(all(d.unreadable for d in self.scan()))

    def test_a_usb_stack_member_with_holders_is_dependent(self):
        import os
        self.disk('sda', False, parts=('sda1',))
        self.disk('sdc', True, serial='S3', parts=('sdc1',), port='1-3')
        os.makedirs(self.root + '/sys/block/sdc/sdc1/holders/dm-3')
        self.tree.mounts(('sda1', '/', 'ext4'))
        self.tree.swaps()
        d = {x.name: x for x in self.scan()}['sdc']
        self.assertIn(M.DEPENDENT_DEVICE, M.classify(d).refusal_reasons)

    def test_active_import_media_is_found_from_the_mount_table(self):
        self.disk('sda', False, parts=('sda1',))
        self.disk('sdb', True, parts=('sdb1',))
        self.tree.mounts(('sda1', '/', 'ext4'), ('sdb1', '/run/cue/usb', 'vfat'))
        self.tree.swaps()
        d = {x.name: x for x in self.scan(import_roots=('/run/cue/usb',))}['sdb']
        self.assertTrue(d.import_active)
        self.assertIn(M.IMPORT_SOURCE, M.classify(d).refusal_reasons)
        self.assertFalse(M.classify(d).eligible_for_preparation)

    def test_sniffing_recognises_filesystems_and_members(self):
        self.assertEqual(facts.sniff_fstype(b'\0' * 3 + b'EXFAT   ' + b'\0' * 100), 'exfat')
        self.assertEqual(facts.sniff_fstype(b'\0' * 3 + b'NTFS    ' + b'\0' * 100), 'ntfs')
        self.assertEqual(facts.sniff_fstype(b'\0' * 0x52 + b'FAT32   ' + b'\0' * 100), 'vfat')
        self.assertEqual(facts.sniff_fstype(b'\0' * 512 + b'LABELONE' + b'\0' * 9000), 'LVM2_member')
        e4 = bytearray(2048)
        e4[0x438:0x43a] = b'\x53\xef'
        self.assertEqual(facts.sniff_fstype(bytes(e4)), 'ext4')
        self.assertIsNone(facts.sniff_fstype(b'\0' * 9000))

    def test_the_real_system_class_is_read_only(self):
        public = {n for n in dir(S.LinuxMediaSystem) if not n.startswith('_')}
        self.assertEqual(public, {'scan', 'find', 'verify_volume', 'sync_volume', 'can_unmount', 'unmount_volume'})
        import re
        for mod in (facts, S):
            src = inspect.getsource(mod)
            for banned in ('subprocess', 'os.system', 'mkfs', "'w'", '"w"', "'wb'", 'O_WRONLY', 'O_RDWR', 'unlink',
                           'os.remove', 'rmdir', 'rename', 'os.replace'):
                if mod is S and banned in ('unlink',):
                    continue
                self.assertNotIn(banned, re.sub(r'""".*?"""', '', src, flags=re.S), (mod.__name__, banned))


if __name__ == '__main__':
    unittest.main()
