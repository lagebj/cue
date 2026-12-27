"""F01: a destructive operation is bound to the device INSTANCE the operator confirmed. Adversarial tests: a replacement
must never receive a destructive write. Every test uses a simulated machine (no argv is executed, no device exists)."""
import json
import os
import tempfile
import threading
import unittest

from cue.media import helper as H, model as M
from cue.media.prepare import MediaManager, MediaRefused, PrepareOutcome
from tests import mediarig as R
from tests.test_media_helper import HelperBase, RecordingRunner, SEQ, request

PHASES = ['wipe', 'partition', 'settle', 'mkfs', 'mount', 'marker', 'unmount_new', 'fsck', 'sync']
LATE = {M.DEVICE_REPLACED, M.DEVICE_GONE}


class SwapBetweenPhases(HelperBase):
    """The confirmed device is swapped (or pulled) right after phase N. Nothing destructive may follow, and the response must
    be a refusal-to-continue with a truthful `mutated`."""

    def check(self, n, how):
        self.setUp()
        fired = []

        def hook(count):
            if count == n and not fired:
                fired.append(count)
                (self.world.replace_stick if how == 'replace' else self.world.remove_stick)()
        self.world.hook = hook
        res = self.run_helper()
        self.assertTrue(fired, PHASES[n - 1])
        self.assertFalse(res.ok, (PHASES[n - 1], how))
        self.assertIn(res.code, LATE, (PHASES[n - 1], how, res))
        self.assertTrue(res.mutated)
        after = self.world.events[n:]
        # only the cleanup of OUR private mountpoint may still run: never a wipe, partition, mkfs, mount or marker write
        self.assertEqual(self.destructive(after=n), [], (PHASES[n - 1], how, after))
        self.assertTrue(all(e == ('argv', H._argv_umount_mp()) for e in after), (PHASES[n - 1], how, after))

    def test_replacement_after_every_phase_receives_no_further_destructive_step(self):
        for n in range(1, len(PHASES) + 1):
            with self.subTest(phase=PHASES[n - 1]):
                self.check(n, 'replace')

    def test_removal_after_every_phase_ends_the_operation(self):
        for n in range(1, len(PHASES) + 1):
            with self.subTest(phase=PHASES[n - 1]):
                self.check(n, 'remove')

    def test_replacement_is_reported_as_replaced_not_as_gone(self):
        self.world.hook = lambda n: self.world.replace_stick() if n == 2 else None
        self.assertEqual(self.run_helper().code, M.DEVICE_REPLACED)


class BeforeExecution(HelperBase):
    def test_a_replacement_at_the_same_node_serial_and_capacity_is_refused_with_no_event(self):
        self.world.replace_stick()               # the operator confirmed SEQ; the kernel now reports another instance
        res = self.run_helper()
        self.assertEqual((res.ok, res.code, res.mutated), (False, M.DEVICE_REPLACED, False))
        self.assertEqual(self.world.events, [])

    def test_node_reuse_with_the_same_device_number_but_another_disk_sequence(self):
        self.world.devs[1] = R.device('sdb', 'SPARE', diskseq='424242', devt=R.devt_of('sdb'))
        res = self.run_helper()
        self.assertEqual((res.code, res.mutated), (M.DEVICE_REPLACED, False))
        self.assertEqual(self.world.events, [])

    def test_replacement_while_waiting_for_execution_admission(self):
        self.world.lock_hook = self.world.replace_stick     # swapped while the helper waited for its lock
        res = self.run_helper()
        self.assertEqual((res.ok, res.code, res.mutated), (False, M.DEVICE_REPLACED, False))
        self.assertEqual(self.world.events, [])

    def test_replacement_between_the_fence_and_opening_the_handle(self):
        self.world.open_hook = self.world.replace_stick
        res = self.run_helper()
        self.assertEqual((res.ok, res.mutated), (False, False))
        self.assertIn(res.code, LATE)
        self.assertEqual(self.world.events, [])

    def test_identical_serials_on_two_devices_are_refused(self):
        self.world.devs.append(R.device('sdc', 'SPARE', diskseq='999'))
        res = self.run_helper()
        self.assertEqual((res.code, res.mutated), (M.IDENTITY_AMBIGUOUS, False))
        self.assertEqual(self.world.events, [])

    def test_two_devices_claiming_one_disk_sequence_are_refused(self):
        self.world.devs.append(R.device('sdc', 'OTHER', diskseq=SEQ))
        res = self.run_helper()
        self.assertEqual((res.code, res.mutated), (M.IDENTITY_AMBIGUOUS, False))
        self.assertEqual(self.world.events, [])

    def test_a_device_without_a_serial_cannot_be_named_by_a_request(self):
        self.world.devs[1] = R.anonymous('sdb')
        res = self.run_helper()
        self.assertEqual((res.code, res.mutated), (M.MEDIA_UNKNOWN, False))
        self.assertEqual(self.world.events, [])

    def test_a_dead_retained_handle_stops_everything(self):
        class Dead(R.FakeHandle):
            def alive(self):
                return False

        class Ops(R.FakeOps):
            def open(self, seq, devt):
                super().open(seq, devt)
                return Dead(self.w, seq)
        res = self.run_helper(ops=Ops(self.world))
        self.assertEqual((res.code, res.mutated), (M.DEVICE_GONE, False))
        self.assertEqual(self.world.events, [])

    def test_a_partition_node_that_does_not_open_this_instance_is_never_used(self):
        class Ops(R.FakeOps):
            def open(self, seq, devt):
                h = super().open(seq, devt)
                h.check_node = lambda node: False
                return h
        res = self.run_helper(ops=Ops(self.world))
        self.assertFalse(res.ok)
        self.assertEqual([e for e in self.world.events if e[0] == 'argv' and e[1][0] in ('mkfs.exfat', 'mount')], [])


class IndependentProtection(HelperBase):
    """The helper reads the kernel's topology itself (through the real discovery code over a fabricated tree)."""

    def setUp(self):
        super().setUp()
        self.t = tempfile.TemporaryDirectory()
        self.addCleanup(self.t.cleanup)
        self.tree = R.SysTree(self.t.name)

    def helper(self, **scan):
        probe = lambda: self.tree.scan(**scan)
        return H.prepare_backup_media(
            request(identity='usb:0781:5567:SER1', diskseq=self.seq, devt=self.devt, size_bytes=512000), runner=self.runner,
            probe=probe, which=lambda n: '/x', geteuid=lambda: 0, fs=self.fs, audit=self.audit.append,
            ops=R.FakeOps(self.world), qualified=True)

    def build(self, **kw):
        self.tree.disk('sda', False, parts=('sda1',), seq=7)
        self.tree.disk('sdb', True, parts=('sdb1',), seq=8, size=1000, **kw)
        self.seq, self.devt = '8', self.tree.majmin['sdb']
        self.world.devs = [R.device('sdb', 'SER1', size=512000, diskseq='8', devt=self.devt)]

    def refused(self, code, **scan):
        res = self.helper(**scan)
        self.assertEqual((res.ok, res.code, res.mutated), (False, code, False), res)
        self.assertEqual(self.world.events, [])

    def test_the_root_disk_is_refused(self):
        self.build()
        self.tree.mounts(('sdb1', '/', 'ext4'))
        self.tree.swaps()
        self.refused(M.BOOT_DEVICE)

    def test_a_disk_behind_the_roots_lvm_is_refused(self):
        self.build()
        self.tree.dm('dm-0', ['sdb1'])
        self.tree.mounts(('dm-0', '/', 'ext4'), ('sda1', '/boot', 'ext4'))
        self.tree.swaps()
        self.refused(M.BOOT_DEVICE)

    def test_an_efi_partition_on_the_disk_is_refused(self):
        self.build()
        self.tree.mounts(('sda1', '/', 'ext4'), ('sdb1', '/boot/efi', 'vfat'))
        self.tree.swaps()
        self.refused(M.BOOT_DEVICE)

    def test_the_appliance_store_disk_is_refused(self):
        self.build()
        self.tree.mounts(('sda1', '/', 'ext4'))
        self.tree.swaps()
        self.refused(M.STORE_DEVICE, store_disks={'sdb'})

    def test_active_import_media_is_refused(self):
        self.build()
        self.tree.mounts(('sda1', '/', 'ext4'), ('sdb1', '/media/import/a', 'vfat'))
        self.tree.swaps()
        self.refused(M.IMPORT_SOURCE, import_roots=('/media/import',))

    def test_swap_on_the_disk_is_refused(self):
        self.build()
        self.tree.mounts(('sda1', '/', 'ext4'))
        self.tree.swaps('/dev/sdb1')
        self.refused(M.SWAP_ACTIVE)

    def test_unreadable_topology_is_refused_not_assumed_safe(self):
        self.build()
        self.tree.mounts(('sda1', '/', 'ext4'))
        self.refused(M.TOPOLOGY_UNREADABLE)                 # /proc/swaps does not exist: that is not "no swap"

    def test_unreadable_mount_table_is_refused(self):
        self.build()
        self.tree.swaps()
        self.refused(M.TOPOLOGY_UNREADABLE)

    def test_unreadable_holders_are_refused(self):
        self.tree.disk('sda', False, parts=('sda1',), seq=7)
        self.tree.disk('sdb', True, parts=('sdb1',), seq=8, holders=False)
        self.seq, self.devt = '8', self.tree.majmin['sdb']
        self.world.devs = [R.device('sdb', 'SER1', size=512000, diskseq='8', devt=self.devt)]
        self.tree.mounts(('sda1', '/', 'ext4'))
        self.tree.swaps()
        self.refused(M.TOPOLOGY_UNREADABLE)

    def test_a_stack_member_with_holders_is_refused(self):
        self.build()
        os.makedirs(self.t.name + '/sys/block/sdb/sdb1/holders/dm-9', exist_ok=True)
        self.tree.mounts(('sda1', '/', 'ext4'))
        self.tree.swaps()
        self.refused(M.DEPENDENT_DEVICE)

    def test_an_unmappable_store_path_refuses_everything(self):
        self.build()
        self.tree.mounts(('sda1', '/', 'ext4'))
        self.tree.swaps()
        self.refused(M.TOPOLOGY_UNREADABLE, store_paths=('/nonexistent/store',))


class ConfigTests(unittest.TestCase):
    def write(self, doc, mode=0o600):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        p = os.path.join(t.name, 'c.json')
        with open(p, 'w') as f:
            f.write(doc if isinstance(doc, str) else json.dumps(doc))
        os.chmod(p, mode)
        return p

    def test_valid_configuration(self):
        c = H.load_config(self.write({'store_paths': ['/var/lib/cue'], 'import_roots': ['/run/cue/usb']}), trust_owner=False)
        self.assertEqual((c.store_paths, c.import_roots), (('/var/lib/cue',), ('/run/cue/usb',)))

    def test_everything_else_fails_closed(self):
        bad = [{}, {'store_paths': [], 'import_roots': []}, {'store_paths': ['rel'], 'import_roots': []},
               {'store_paths': ['/a/../b'], 'import_roots': []}, {'store_paths': ['/a'], 'import_roots': [], 'x': 1},
               {'store_paths': '/a', 'import_roots': []}, 'not json', '[]']
        for doc in bad:
            with self.assertRaises(H.ConfigError, msg=str(doc)[:40]):
                H.load_config(self.write(doc), trust_owner=False)
        with self.assertRaises(H.ConfigError):
            H.load_config('/nonexistent/cue-helper.json')

    def test_a_file_that_is_not_root_owned_or_is_writable_by_others_is_refused(self):
        p = self.write({'store_paths': ['/a'], 'import_roots': []}, 0o666)
        with self.assertRaises(H.ConfigError):
            H.load_config(p)                    # trust_owner: the test user is not root and the mode is open

    def test_main_refuses_when_no_configuration_exists(self):
        import io
        out = io.BytesIO()
        H.main(io.BytesIO(json.dumps(request()).encode()), out, runner=RecordingRunner(), which=lambda n: '/x',
               geteuid=lambda: 0)
        r = json.loads(out.getvalue())
        self.assertEqual((r['ok'], r['code'], r['mutated']), (False, M.HELPER_CONFIG, False))


class RealOpsRefuse(unittest.TestCase):
    def test_a_node_for_an_instance_that_does_not_exist_is_gone(self):
        with self.assertRaises(H.DeviceChanged) as c:
            H.RealOps().open('99999999999999', '8:0')          # opens a non-existent by-diskseq name: harmless
        self.assertEqual(c.exception.code, M.DEVICE_GONE)

    def test_a_partition_node_check_rejects_anything_that_is_not_a_by_diskseq_name(self):
        h = H.RealHandle(-1, '1', '8:0', 0)
        for n in ('/dev/sda1', '/etc/passwd', '/dev/disk/by-diskseq/../../sda', '/dev/disk/by-diskseq/1-part0'):
            self.assertFalse(h.check_node(n))


class ManagerBinding(unittest.TestCase):
    """The operator's confirmation names an instance; no replacement inherits it, and the helper is never given more."""

    def setUp(self):
        self.stick = R.device('sdb', 'SPARE')
        self.sysm = R.system(R.internal(), self.stick)
        self.mid = M.make_media_id(self.stick.identity, self.stick.size_bytes)
        self.reqs = []
        outer = self

        class P:
            def prepare(self_, req):
                outer.reqs.append(req)
                return PrepareOutcome(False, M.FORMAT_FAILED, True)
        self.m = MediaManager(self.sysm, P())

    def staged(self):
        t = self.m.begin(self.mid, 's', 1)['token']
        return self.m.confirm(t, 's', 1)['token']

    def test_the_helper_is_given_the_confirmed_instance(self):
        self.m.execute(self.staged(), 's', 1)
        r = self.reqs[0]
        self.assertEqual((r.diskseq, r.devt, r.identity), (self.stick.diskseq, self.stick.devt, self.stick.identity))

    def test_a_replacement_instance_never_inherits_either_confirmation(self):
        for swap_at in ('stage1', 'stage2'):
            t = self.m.begin(self.mid, 's', 1)['token']
            if swap_at == 'stage1':
                self.sysm.replace_at('sdb', R.device('sdb', 'SPARE', diskseq='31337'))
                with self.assertRaises(MediaRefused) as c:
                    self.m.confirm(t, 's', 1)
            else:
                t2 = self.m.confirm(t, 's', 1)['token']
                self.sysm.replace_at('sdb', R.device('sdb', 'SPARE', diskseq='31338'))
                with self.assertRaises(MediaRefused) as c:
                    self.m.execute(t2, 's', 1)
            self.assertIn(c.exception.code, (M.DEVICE_REPLACED, M.CONFIRMATION_STALE))
            self.assertEqual(self.reqs, [])
            self.sysm.replace_at('sdb', self.stick)

    def test_a_stale_or_replayed_confirmation_is_refused(self):
        t = self.staged()
        self.m.execute(t, 's', 1)
        with self.assertRaises(MediaRefused) as c:
            self.m.execute(t, 's', 1)
        self.assertEqual(c.exception.code, M.CONFIRMATION_INVALID)
        with self.assertRaises(MediaRefused):
            self.m.execute(self.staged(), 'other-session', 1)
        with self.assertRaises(MediaRefused):
            self.m.execute(self.staged(), 's', 2)
        self.assertEqual(len(self.reqs), 1)

    def test_a_stage_one_token_cannot_execute(self):
        t = self.m.begin(self.mid, 's', 1)['token']
        with self.assertRaises(MediaRefused) as c:
            self.m.execute(t, 's', 1)
        self.assertEqual(c.exception.code, M.CONFIRMATION_INVALID)

    def test_a_device_without_a_kernel_instance_number_cannot_be_staged(self):
        from dataclasses import replace
        self.sysm.replace_at('sdb', replace(self.stick, diskseq=None))
        with self.assertRaises(MediaRefused) as c:
            self.m.begin(self.mid, 's', 1)
        self.assertEqual(c.exception.code, M.INSTANCE_UNKNOWN)

    def test_mock_preparer_never_formats_another_instance(self):
        from cue.media.helper import MockPreparer
        mp = MockPreparer(self.sysm)
        from cue.media.prepare import PrepareRequest
        self.sysm.replace_at('sdb', R.device('sdb', 'SPARE', diskseq='555'))
        out = mp.prepare(PrepareRequest(self.mid, self.stick.identity, self.stick.size_bytes, M.new_media_uuid(), None,
                                        self.stick.diskseq, self.stick.devt))
        self.assertEqual((out.ok, out.code, out.mutated), (False, M.DEVICE_REPLACED, False))
        self.assertIsNone(self.sysm.devices['sdb'].marker_bytes)

    def test_a_second_preparation_is_refused_not_queued_and_discovery_stays_responsive(self):
        other = R.device('sdc', 'OTHER')
        self.sysm.add(other)
        mid2 = M.make_media_id(other.identity, other.size_bytes)
        gate, entered = threading.Event(), threading.Event()
        outer = self

        class Slow:
            def prepare(self_, req):
                entered.set()
                gate.wait(5)
                return PrepareOutcome(False, M.FORMAT_FAILED, True)
        self.m.preparer = Slow()
        t1 = self.staged()
        t2 = self.m.confirm(self.m.begin(mid2, 's', 1)['token'], 's', 1)['token']
        th = threading.Thread(target=lambda: self.m.execute(t1, 's', 1))
        th.start()
        self.assertTrue(entered.wait(5))
        try:
            done = []
            threading.Thread(target=lambda: done.append(self.m.scan())).start()     # must not wait for the helper
            for _ in range(100):
                if done:
                    break
                threading.Event().wait(0.02)
            self.assertTrue(done, 'discovery blocked behind a running preparation')
            with self.assertRaises(MediaRefused) as c:
                self.m.execute(t2, 's', 1)
            self.assertEqual(c.exception.code, M.BUSY)
        finally:
            gate.set()
            th.join(5)


if __name__ == '__main__':
    unittest.main()
