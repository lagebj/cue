"""R02 (PR 30 round 2): what binds a destructive operation to the authorised kernel instance, and the enforced gate that keeps
it closed. Everything here is a SIMULATION (fake machine, recording runner, temporary directories): it shows what the
implementation does when the platform behaves as assumed or as an adversary would. It cannot show how `mkfs.exfat` and `mount`
re-open their node on a real kernel; that stays gated and subject to qualification (docs/MEDIA-PREPARATION.md, Q11, Q14 to Q18)."""
import contextlib
import errno
import json
import os
import tempfile
import unittest
from unittest import mock

from cue.media import helper as H, model as M
from cue.media.prepare import MediaManager, MediaRefused
from tests import mediarig as R
from tests.test_media_helper import HelperBase, RecordingRunner, request


class GateTests(HelperBase):
    def test_the_gate_is_closed_in_this_release(self):
        self.assertIsNone(H.QUALIFICATION)                      # ADR 0042 is Proposed: no qualification record exists

    def test_the_default_helper_refuses_before_probing_opening_or_writing_anything(self):
        res = H.prepare_backup_media(request(), runner=self.runner, probe=self.world.probe, which=lambda n: '/x',
                                     geteuid=lambda: 0, fs=self.fs, audit=self.audit.append, ops=R.FakeOps(self.world))
        self.assertEqual((res.ok, res.code, res.mutated), (False, M.MECHANISM_NOT_QUALIFIED, False))
        self.assertEqual((self.world.events, self.runner.calls, self.fs.locked), ([], [], 0))

    def test_a_configuration_alone_cannot_open_it(self):
        cfg = H.HelperConfig(('/srv/store',), (), qualification='QR-1')
        res = H.prepare_backup_media(request(), runner=self.runner, probe=self.world.probe, which=lambda n: '/x',
                                     geteuid=lambda: 0, fs=self.fs, audit=self.audit.append, ops=R.FakeOps(self.world),
                                     config=cfg)
        self.assertEqual(res.code, M.MECHANISM_NOT_QUALIFIED)
        self.assertEqual(self.world.events, [])

    def test_a_request_cannot_carry_a_qualification(self):
        with self.assertRaises(ValueError):
            H.parse_request(json.dumps(request(qualified=True)).encode())

    def test_matching_constant_and_configuration_open_it_and_a_mismatch_does_not(self):
        with mock.patch.object(H, 'QUALIFICATION', 'QR-1'):
            for q, ok in (('QR-1', True), ('QR-2', False), (None, False)):
                self.setUp()
                res = self.run_helper(qualified=None, config=H.HelperConfig(('/srv',), (), q))
                self.assertEqual(res.ok, ok, q)
                if not ok:
                    self.assertEqual((res.code, self.world.events), (M.MECHANISM_NOT_QUALIFIED, []))

    def test_the_configuration_loader_accepts_only_a_short_token(self):
        with tempfile.TemporaryDirectory() as t:
            path = os.path.join(t, 'c.json')
            for q, good in (('QR-1', True), ('x y', False), ('a' * 65, False), (5, False)):
                open(path, 'w').write(json.dumps({'store_paths': ['/srv'], 'import_roots': [], 'qualification': q}))
                if good:
                    self.assertEqual(H.load_config(path, trust_owner=False).qualification, q)
                else:
                    with self.assertRaises(H.ConfigError):
                        H.load_config(path, trust_owner=False)

    def test_the_client_is_disabled_unless_the_operator_wires_it_and_the_manager_refuses_to_offer_it(self):
        self.assertFalse(H.PrivilegedPreparer().enabled)
        sysm = R.system(R.internal(), R.device('sdc', 'SPARE'))
        with tempfile.TemporaryDirectory() as t:
            mgr = MediaManager(sysm, H.PrivilegedPreparer())
            self.assertFalse(mgr.preparation_enabled())
            mgr.preparer = H.PrivilegedPreparer(enabled=True)
            self.assertTrue(mgr.preparation_enabled())


class BindingTests(HelperBase):
    def test_the_retained_handle_is_held_until_after_the_last_destructive_event(self):
        ops = R.FakeOps(self.world)
        res = self.run_helper(ops=ops)
        self.assertTrue(res.ok)
        self.assertEqual(ops.last.closed_after, len(self.world.events))      # never closed (and reopened) between phases

    def test_the_partition_table_and_the_wipe_go_through_the_handle_and_no_tool_partitions(self):
        self.run_helper()
        names = [e[0] if e[0] != 'argv' else e[1][0] for e in self.world.events]
        self.assertEqual(names[:2], ['wipe', 'partition'])
        self.assertNotIn('sfdisk', names)

    def test_a_stale_by_diskseq_name_that_does_not_open_this_instance_stops_before_the_filesystem_tool(self):
        def go(argv):
            if argv[0] == 'udevadm':
                self.world.stale_nodes = True
        self.runner.on_run = go
        res = self.run_helper()
        self.assertFalse(res.ok)
        self.assertEqual(res.code, M.DEVICE_REPLACED)
        self.assertFalse([e for e in self.world.events if e[0] == 'argv' and e[1][0] in ('mkfs.exfat', 'mount')])
        self.assertTrue(res.mutated)

    def test_a_partition_that_something_else_mounts_after_partitioning_stops_before_mkfs(self):
        from dataclasses import replace

        def go(argv):
            if argv[0] == 'udevadm':
                i = 0
                d = self.world.devs[[x.name for x in self.world.devs].index('sdb')]
                self.world.devs[[x.name for x in self.world.devs].index('sdb')] = replace(
                    d, partitions=tuple(replace(p, mountpoints=('/media/other',)) for p in d.partitions))
        self.runner.on_run = go
        res = self.run_helper()
        self.assertFalse(res.ok)
        self.assertFalse([e for e in self.world.events if e[0] == 'argv' and e[1][0] in ('mkfs.exfat', 'mount')])

    def test_a_concurrent_claim_of_the_whole_device_is_refused_before_the_wipe(self):
        self.world.busy = True
        res = self.run_helper()
        self.assertEqual((res.code, res.mutated), (M.BUSY, False))
        self.assertEqual(self.destructive(), [])

    def test_replacement_after_the_fence_but_before_the_tool_opens_its_node_is_DETECTED_not_prevented(self):
        """The window the platform has to close (a retained descriptor keeps the kernel minor reserved; by-path tools re-open
        their node). The helper cannot show it is closed, so it detects the swap at the next fence and goes no further. The
        gate keeps this path closed in production until it is qualified."""
        def swap(argv):
            if argv[0] == 'mkfs.exfat':
                self.world.replace_stick()
        self.runner.on_run = swap
        res = self.run_helper()
        self.assertFalse(res.ok)
        self.assertIn(res.code, (M.DEVICE_REPLACED, M.DEVICE_GONE))
        self.assertFalse([e for e in self.world.events if e[0] in ('marker',) or (e[0] == 'argv' and e[1][0] == 'mount')])


class MarkerAndMountpointTests(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.addCleanup(self.t.cleanup)
        self.mp = os.path.join(self.t.name, 'run', 'prepare')
        patcher = mock.patch.object(H, 'MOUNTPOINT', self.mp)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.fs = H.RealFs()

    def test_a_private_directory_is_accepted(self):
        self.fs.ensure_mountpoint()
        self.assertTrue(os.path.isdir(self.mp))

    def test_a_symlinked_mountpoint_is_refused(self):
        os.makedirs(os.path.dirname(self.mp), mode=0o700)
        elsewhere = os.path.join(self.t.name, 'elsewhere')
        os.mkdir(elsewhere, 0o700)
        os.symlink(elsewhere, self.mp)
        with self.assertRaises(OSError):
            self.fs.ensure_mountpoint()

    def test_a_group_or_world_accessible_mountpoint_or_parent_is_refused(self):
        self.fs.ensure_mountpoint()
        os.chmod(self.mp, 0o755)
        with self.assertRaises(OSError):
            self.fs.ensure_mountpoint()
        os.chmod(self.mp, 0o700)
        os.chmod(os.path.dirname(self.mp), 0o777)
        with self.assertRaises(OSError):
            self.fs.ensure_mountpoint()

    def test_a_directory_that_is_not_the_mounted_new_filesystem_receives_no_marker(self):
        self.fs.ensure_mountpoint()
        st = os.stat(self.mp)
        own = f'{os.major(st.st_dev)}:{os.minor(st.st_dev)}'
        # the mount silently failed (same device as the parent) or another filesystem is there (another device number)
        for expect in (own, '8:99', None, ''):
            self.assertFalse(self.fs.write_marker(b'data', expect), expect)
        self.assertEqual(os.listdir(self.mp), [])

    def test_a_substituted_mountpoint_link_is_never_followed(self):
        self.fs.ensure_mountpoint()
        os.rmdir(self.mp)
        victim = os.path.join(self.t.name, 'victim')
        os.mkdir(victim, 0o700)
        os.symlink(victim, self.mp)
        with self.assertRaises(OSError):
            self.fs.write_marker(b'data', '8:1')
        self.assertEqual(os.listdir(victim), [])

    def test_the_marker_is_written_completely_verified_and_never_replaced(self):
        d = os.open(self.t.name, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, d)
        data = M.encode_marker(M.new_media_uuid(), '2026-12-27')
        self.assertTrue(H.write_marker_at(d, data))
        self.assertEqual(open(os.path.join(self.t.name, M.MARKER_NAME), 'rb').read(), data)
        with self.assertRaises(FileExistsError):
            H.write_marker_at(d, b'other')
        self.assertEqual(open(os.path.join(self.t.name, M.MARKER_NAME), 'rb').read(), data)

    def test_short_writes_are_continued_and_a_stalled_write_is_an_error(self):
        out = bytearray()

        def one_byte(fd, view):
            out.extend(bytes(view[:1]))
            return 1
        r, w = os.pipe()
        self.addCleanup(os.close, r)
        self.addCleanup(os.close, w)
        H.write_all(w, b'abcdef', one_byte)
        self.assertEqual(bytes(out), b'abcdef')
        with self.assertRaises(OSError):
            H.write_all(w, b'abc', lambda fd, view: 0)
        d = os.open(self.t.name, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, d)
        with self.assertRaises(OSError):
            H.write_marker_at(d, b'abc', lambda fd, view: 0)


class PartitionTableTests(unittest.TestCase):
    def test_one_mbr_partition_from_lba_2048_to_the_end(self):
        t = H.mbr_one_partition(16 * R.GiB, b'\x01\x02\x03\x04')
        self.assertEqual((len(t), t[510:], t[440:444], t[450]), (512, b'\x55\xaa', b'\x01\x02\x03\x04', 7))
        self.assertEqual(int.from_bytes(t[454:458], 'little'), 2048)
        self.assertEqual(int.from_bytes(t[458:462], 'little'), 16 * R.GiB // 512 - 2048)

    def test_a_device_that_cannot_take_one_mbr_partition_is_refused_not_truncated(self):
        for size in (0, 1024 * 1024 - 1, 3 * (1 << 40)):
            with self.assertRaises(ValueError):
                H.mbr_one_partition(size, b'\0\0\0\0')


if __name__ == '__main__':
    unittest.main()
