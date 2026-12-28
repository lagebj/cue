"""The guarded preparation workflow, targets, safe removal and failure honesty (simulated media only)."""
import os
import tempfile
import unittest

from cue.media import helper as H, model as M
from cue.media.prepare import MediaManager, MediaRefused
from tests import mediarig as R

S, E = 's1', 1


def mid_of(raw):
    return M.make_media_id(raw.identity, raw.size_bytes)


class Base(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.addCleanup(self.t.cleanup)
        self.journal = os.path.join(self.t.name, 'journal')
        self.stick = R.device('sdb', 'SPARE')
        self.sys = R.system(R.internal(), self.stick)
        self.prep = H.MockPreparer(self.sys, mount_root=self.t.name)
        self.imports = set()
        self.mgr = MediaManager(self.sys, self.prep, import_identities=lambda: self.imports, journal_dir=self.journal,
                                today=lambda: '2026-12-27')
        self.mid = mid_of(self.stick)

    def stage1(self, **kw):
        return self.mgr.begin(self.mid, kw.pop('session', S), kw.pop('epoch', E), **kw)

    def stage2(self, **kw):
        return self.mgr.confirm(self.stage1()['token'], S, E, **kw)

    def refused(self, code, fn, *a, **kw):
        with self.assertRaises(MediaRefused) as cm:
            fn(*a, **kw)
        self.assertEqual(cm.exception.code, code)
        return cm.exception

    def assertUntouched(self):
        self.assertEqual(self.prep.calls, [])


class InsertionAndRecognitionTests(Base):
    def test_insertion_and_scanning_never_prepare_anything(self):
        for _ in range(3):
            self.mgr.scan()
            self.mgr.public_views()
        self.sys.add(R.device('sdc', 'NEW'))
        self.mgr.scan()
        self.assertUntouched()
        self.assertEqual(self.mgr.outstanding(), 0)

    def test_eligible_spare_device_is_offered_and_internal_disk_is_not(self):
        views = {v['role']: v for v in self.mgr.public_views()}
        self.assertEqual(views['unprepared']['state'], M.AVAILABLE)
        self.assertTrue(views['unprepared']['eligible_for_preparation'])
        self.assertFalse(views['protected']['eligible_for_preparation'])

    def test_prepared_media_is_recognised_and_retains_archives_without_formatting(self):
        raw = R.prepared('sdc', 'KEPT', root=self.t.name, archives=True)
        self.sys.add(raw)
        d = self.mgr.descriptor(mid_of(raw))
        self.assertEqual((d.role, d.archive_capable), (M.PREPARED_BACKUP, True))
        self.assertUntouched()
        self.assertEqual(self.sys.devices['sdc'], raw)           # byte-for-byte the same facts: nothing was touched

    def test_prepared_media_never_triggers_setlist_import_role(self):
        raw = R.prepared('sdc', 'KEPT', root_names=('01 a.wav', M.MARKER_NAME))
        self.assertEqual(M.classify(raw).role, M.PREPARED_BACKUP)

    def test_compatible_media_with_archives_and_no_marker_is_usable_without_reformatting(self):
        raw = R.device('sdc', 'OLD', fs='vfat', has_archives=True, mounts=('/media/old',), mount_root=self.t.name)
        self.sys.add(raw)
        tgt = self.mgr.resolve_target(mid_of(raw), 'restore')
        self.assertEqual(tgt.max_file_bytes, (4 << 30) - 1)
        tgt.release()

    def test_a_malformed_marker_blocks_nothing_but_trusts_nothing(self):
        raw = R.device('sdc', 'BAD', marker_bytes=b'{nope', mounts=('/media/x',), mount_root=self.t.name)
        self.sys.add(raw)
        self.refused(M.NOT_PREPARED, self.mgr.resolve_target, mid_of(raw), 'export')


class ConfirmationTests(Base):
    def test_two_distinct_stages_are_required_and_the_label_is_fixed(self):
        s1 = self.stage1()
        self.assertEqual(s1['stage'], 1)
        self.assertIn('ERASES', s1['warning'])
        self.refused(M.CONFIRMATION_INVALID, self.mgr.execute, s1['token'], S, E)   # stage 1 cannot execute
        s2 = self.mgr.confirm(self.stage1()['token'], S, E)
        self.assertEqual((s2['stage'], s2['action']), (2, 'Erase and prepare'))
        self.assertEqual(s2['target']['capacity_bytes'], self.stick.size_bytes)
        self.assertUntouched()
        res = self.mgr.execute(s2['token'], S, E)
        self.assertEqual(res['state'], M.READY)
        self.assertEqual(len(self.prep.calls), 1)

    def test_a_stage_one_token_cannot_be_replayed_or_reused(self):
        t1 = self.stage1()['token']
        self.mgr.confirm(t1, S, E)
        self.refused(M.CONFIRMATION_INVALID, self.mgr.confirm, t1, S, E)
        t2 = self.stage2()['token']
        self.mgr.execute(t2, S, E)
        self.refused(M.CONFIRMATION_INVALID, self.mgr.execute, t2, S, E)
        self.assertEqual(len(self.prep.calls), 1)

    def test_tokens_are_bound_to_session_and_epoch(self):
        for bad in ((S, 2), ('other', E)):
            t = self.stage1()['token']
            self.refused(M.CONFIRMATION_INVALID, self.mgr.confirm, t, *bad)
            self.assertEqual(self.mgr.outstanding(), 0)       # a mismatch voids it
        t2 = self.stage2()['token']
        self.refused(M.CONFIRMATION_INVALID, self.mgr.execute, t2, S, 99)
        self.assertUntouched()

    def test_epoch_session_and_media_invalidation(self):
        t = self.stage2()['token']
        self.assertEqual(self.mgr.invalidate(below_epoch=2), 1)
        self.refused(M.CONFIRMATION_INVALID, self.mgr.execute, t, S, E)
        self.stage1()
        self.assertEqual(self.mgr.invalidate(session=S), 1)
        self.stage1()
        self.assertEqual(self.mgr.invalidate(media_id=self.mid), 1)

    def test_outstanding_confirmations_are_bounded(self):
        for _ in range(40):
            self.stage1()
        self.assertLessEqual(self.mgr.outstanding(), 8)

    def test_not_idle_refuses_at_every_stage(self):
        self.refused(M.NOT_IDLE, self.mgr.begin, self.mid, S, E, idle=False)
        t = self.stage1()['token']
        self.refused(M.NOT_IDLE, self.mgr.confirm, t, S, E, idle=False)
        t2 = self.stage2()['token']
        self.refused(M.NOT_IDLE, self.mgr.execute, t2, S, E, idle=False)
        self.assertUntouched()

    def test_stale_revision_at_review_is_refused(self):
        self.refused(M.CONFIRMATION_STALE, self.mgr.begin, self.mid, S, E, expected_revision='0' * 16)

    def test_unknown_or_garbage_media_ids(self):
        for bad in ('m-0000', None, 5, '/dev/sdb', '../x'):
            with self.assertRaises(MediaRefused):
                self.mgr.begin(bad, S, E)

    def test_preparing_does_not_start_a_backup(self):
        res = self.mgr.execute(self.stage2()['token'], S, E)
        self.assertFalse(res['starts_backup'])
        self.assertFalse(res['secure_erase'])


class ProtectionTests(Base):
    def assertProtected(self, raw, code, **kw):
        self.sys.add(raw)
        e = self.refused(code, self.mgr.begin, mid_of(raw), S, E, **kw)
        self.assertUntouched()
        return e

    def test_boot_internal_system_store_swap_lvm_raid_and_dependencies(self):
        self.assertProtected(R.device('sdc', 'BOOT', boot=True), M.BOOT_DEVICE)
        self.assertProtected(R.device('sdd', 'STORE', store=True), M.STORE_DEVICE)
        self.assertProtected(R.device('sde', 'SYS', mounts=('/usr',)), M.SYSTEM_MOUNT)
        self.assertProtected(R.device('sdf', 'SWAP', partitions=(R.part('sdf1', 'swap', swap=True),)), M.SWAP_ACTIVE)
        self.assertProtected(R.device('sdg', 'LVM', partitions=(R.part('sdg1', 'LVM2_member', lvm_member=True),)),
                             M.LVM_MEMBER)
        self.assertProtected(R.device('sdh', 'RAID', partitions=(R.part('sdh1', 'x', raid_member=True),)), M.RAID_MEMBER)
        self.assertProtected(R.device('sdi', 'DEP', holders=('dm-3',)), M.DEPENDENT_DEVICE)

    def test_ambiguous_identity_cannot_even_be_named(self):
        self.sys.add(R.anonymous('sdj'))
        self.assertEqual([d.media_id for d in self.mgr.scan() if d.role == M.UNKNOWN], [None])
        self.refused(M.MEDIA_UNKNOWN, self.mgr.begin, None, S, E)

    def test_internal_disk_by_id_is_refused(self):
        raw = self.sys.devices['sda']
        self.assertProtected(raw, M.NOT_USB)

    def test_active_import_source_is_refused_until_import_no_longer_holds_it(self):
        self.imports.add(self.stick.identity)
        self.refused(M.IMPORT_SOURCE, self.mgr.begin, self.mid, S, E)
        self.imports.clear()
        self.assertEqual(self.stage1()['stage'], 1)               # explicit repurposing once unprotected

    def test_media_in_a_transaction_is_refused(self):
        self.mgr.claim(self.mid, 'export')
        self.refused(M.IN_TRANSACTION, self.mgr.begin, self.mid, S, E)
        self.mgr.release(self.mid, 'export')
        self.stage1()

    def test_protection_that_appears_after_confirmation_blocks_execution(self):
        t = self.stage2()['token']
        self.sys.mutate('sdb', boot=True)
        self.refused(M.BOOT_DEVICE, self.mgr.execute, t, S, E)
        self.assertUntouched()

    def test_import_that_starts_after_confirmation_blocks_execution(self):
        t = self.stage2()['token']
        self.imports.add(self.stick.identity)
        self.refused(M.IMPORT_SOURCE, self.mgr.execute, t, S, E)
        self.assertUntouched()


class ChangeBetweenConfirmationAndExecutionTests(Base):
    def test_removal_invalidates(self):
        t = self.stage2()['token']
        self.sys.remove('sdb')
        self.refused(M.DEVICE_GONE, self.mgr.execute, t, S, E)
        self.assertUntouched()

    def test_replacement_at_the_reused_path_never_inherits_confirmation(self):
        t = self.stage2()['token']
        self.sys.replace_at('sdb', R.device('sdb', 'OTHER-STICK'))
        e = self.refused(M.DEVICE_REPLACED, self.mgr.execute, t, S, E)
        self.assertUntouched()
        self.assertNotIn('OTHER', str(e))
        # and the replacement can be prepared only through its own two stages
        other = mid_of(self.sys.devices['sdb'])
        self.assertNotEqual(other, self.mid)

    def test_same_hardware_with_a_changed_layout_is_stale(self):
        t = self.stage2()['token']
        self.sys.mutate('sdb', partitions=(R.part('sdb1', 'ntfs'), R.part('sdb2', 'ext4')))
        self.refused(M.CONFIRMATION_STALE, self.mgr.execute, t, S, E)
        self.assertUntouched()

    def test_mount_change_is_a_topology_change(self):
        t = self.stage2()['token']
        self.sys.mutate('sdb', partitions=(R.part('sdb1', 'exfat', mounts=('/media/new',)),))
        self.refused(M.CONFIRMATION_STALE, self.mgr.execute, t, S, E)

    def test_capacity_change_is_a_replacement(self):
        t = self.stage2()['token']
        self.sys.mutate('sdb', size_bytes=32 * R.GiB)
        self.refused(M.DEVICE_GONE, self.mgr.execute, t, S, E)
        self.assertUntouched()


class OutcomeTests(Base):
    def run_flow(self):
        return self.mgr.execute(self.stage2()['token'], S, E)

    def test_success_verifies_marker_label_and_filesystem(self):
        res = self.run_flow()
        self.assertEqual((res['state'], res['ready'], res['mutated']), (M.READY, True, True))
        d = self.mgr.descriptor(self.mid)
        self.assertEqual((d.role, d.filesystem, d.label, d.marker), (M.PREPARED_BACKUP, 'exfat', 'CUE_BACKUP', 'valid'))
        self.assertEqual(self.mgr.state_of(self.mid, d), M.READY)
        self.assertEqual(self.prep.calls[0].date, '2026-12-27')
        self.assertFalse(os.path.exists(os.path.join(self.journal, self.mid + '.json')))

    def test_unreliable_clock_records_no_date(self):
        self.mgr._today = lambda: '1970-01-01'
        self.run_flow()
        self.assertIsNone(self.prep.calls[0].date)
        self.assertEqual(M.parse_marker(self.sys.devices['sdb'].marker_bytes)[1].prepared, None)

    def test_missing_privilege_or_utility_is_a_refusal_before_mutation(self):
        before = self.sys.devices['sdb']
        for code in (M.PRIVILEGE_UNAVAILABLE, M.UTILITY_MISSING):
            self.prep.mode, self.prep.code = 'refuse', code
            res = self.run_flow()
            self.assertEqual((res['state'], res['code'], res['mutated']), (M.REFUSED, code, False))
            self.assertTrue(res['former_content_preserved'])
            self.assertEqual(self.sys.devices['sdb'], before)
        self.assertEqual(self.mgr.state_of(self.mid, self.mgr.descriptor(self.mid)), M.REFUSED)

    def test_no_preparer_configured_refuses(self):
        self.mgr.preparer = None
        self.refused(M.PRIVILEGE_UNAVAILABLE, self.mgr.execute, self.stage2()['token'], S, E)

    def test_failed_formatting_never_claims_success_or_preservation(self):
        self.prep.mode = 'fail_after'
        res = self.run_flow()
        self.assertEqual((res['state'], res['code'], res['mutated']), (M.FAILED, M.FORMAT_FAILED, True))
        self.assertFalse(res['former_content_preserved'])
        self.assertFalse(res['ready'])
        self.assertNotEqual(self.mgr.descriptor(self.mid).role, M.PREPARED_BACKUP)

    def test_failed_verification_is_not_ready(self):
        self.prep.mode = 'verify_fail'
        res = self.run_flow()
        self.assertEqual((res['state'], res['code']), (M.FAILED, M.VERIFY_FAILED))
        self.assertFalse(res['ready'])

    def test_removal_during_preparation(self):
        self.prep.mode = 'removed'
        res = self.run_flow()
        self.assertEqual((res['state'], res['code'], res['mutated']), (M.DEVICE_REMOVED, M.DEVICE_GONE, True))

    def test_removal_before_verification_is_reported(self):
        orig = self.prep.prepare

        def prepare_then_unplug(req):
            out = orig(req)
            self.sys.remove('sdb')
            return out
        self.prep.prepare = prepare_then_unplug
        self.assertEqual(self.run_flow()['state'], M.DEVICE_REMOVED)

    def test_unknown_helper_failure_is_interrupted_not_success(self):
        self.prep.mode = 'raise'
        res = self.run_flow()
        self.assertEqual((res['state'], res['ready']), (M.INTERRUPTED, False))

    def test_process_death_leaves_evidence_and_is_reported_interrupted_after_restart_without_resuming(self):
        self.prep.mode = 'crash'
        with self.assertRaises(H.ProcessKilled):
            self.run_flow()
        calls_before = len(self.prep.calls)
        again = MediaManager(self.sys, self.prep, journal_dir=self.journal)          # "restart"
        d = again.descriptor(self.mid)
        self.assertEqual(again.state_of(self.mid, d), M.INTERRUPTED)
        self.assertEqual(again.public_views()[1 if again.public_views()[0]['role'] == 'protected' else 0]['state'],
                         M.INTERRUPTED)
        self.assertEqual(len(self.prep.calls), calls_before)            # nothing resumed, nothing re-issued
        self.assertEqual(again.outstanding(), 0)
        self.refused(M.CONFIRMATION_INVALID, again.execute, 'anything', S, E)
        again.acknowledge(self.mid)
        self.assertEqual(again.state_of(self.mid, again.descriptor(self.mid)), M.AVAILABLE)
        self.assertEqual(MediaManager(self.sys, self.prep, journal_dir=self.journal).state_of(self.mid), '')

    def test_unwritable_journal_refuses_before_mutation(self):
        open(self.journal, 'w').close()                 # a file where the directory should be
        self.refused('JOURNAL_UNAVAILABLE', self.mgr.execute, self.stage2()['token'], S, E)
        self.assertUntouched()

    def test_prepared_media_can_be_explicitly_reprepared_but_warns_about_archives(self):
        self.run_flow()
        self.sys.mutate('sdb', has_archives=True)
        self.assertTrue(self.stage1()['will_erase_existing_archives'])


class TargetAndSafeRemovalTests(Base):
    def setUp(self):
        super().setUp()
        self.root = os.path.join(self.t.name, 'vol')
        os.makedirs(self.root)
        self.raw = R.prepared('sdc', 'TGT', root=self.root, archives=True)
        self.sys.add(self.raw)
        self.tid = mid_of(self.raw)

    def test_target_resolution_and_claim(self):
        tgt = self.mgr.resolve_target(self.tid, 'export')
        self.assertEqual((tgt.media_id, tgt.label), (self.tid, 'CUE_BACKUP'))
        self.assertRegex(tgt.root, r'^/proc/self/fd/\d+$')          # anchored to the held volume root, never a path
        self.assertTrue(tgt.writable and tgt.still_present())
        self.assertIsInstance(tgt.free_bytes(), int)
        self.refused(M.BUSY, self.mgr.resolve_target, self.tid, 'restore')
        self.assertIn(M.IN_TRANSACTION, self.mgr.descriptor(self.tid).refusal_reasons)
        self.assertEqual(self.mgr.safe_removal_status(self.tid)['state'], 'in_use')
        tgt.release()
        self.mgr.resolve_target(self.tid, 'export').release()

    def test_target_detects_replacement_removal_and_layout_change(self):
        for change in (lambda: self.sys.replace_at('sdc', R.prepared('sdc', 'OTHER', root=self.root)),
                       lambda: self.sys.remove('sdc'),
                       lambda: self.sys.mutate('sdc', partitions=(R.part('sdc1', 'exfat', mounts=('/media/z',)),))):
            tgt = self.mgr.resolve_target(self.tid, 'export')
            self.assertTrue(tgt.still_present(fresh=True))
            change()
            self.assertFalse(tgt.still_present(fresh=True))
            self.assertFalse(tgt.still_present())                  # once lost, always lost: a return is a new medium
            tgt.release()
            self.sys.add(self.raw)

    def test_free_bytes_is_the_media_measurement(self):
        self.sys.mutate('sdc', free_bytes=12345)
        tgt = self.mgr.resolve_target(self.tid, 'export')
        self.assertEqual(tgt.free_bytes(), 12345)
        tgt.release()

    def test_setlist_import_protected_and_unprepared_media_are_never_targets(self):
        stick = R.device('sdd', 'SET', root_names=('a.wav',), mounts=('/media/s',), mount_root=self.root)
        self.sys.add(stick)
        self.refused(M.IMPORT_SOURCE, self.mgr.resolve_target, mid_of(stick), 'export')
        self.refused(M.NOT_PREPARED, self.mgr.resolve_target, self.mid, 'export')
        self.refused(M.DEVICE_GONE, self.mgr.resolve_target, 'm-ffffffffffffffff', 'export')
        boot = R.prepared('sde', 'BOOTY', root=self.root, boot=True)
        self.sys.add(boot)
        self.refused(M.BOOT_DEVICE, self.mgr.resolve_target, mid_of(boot), 'export')

    def test_unmounted_prepared_media_has_no_target(self):
        raw = R.prepared('sde', 'UNM')
        self.sys.add(raw)
        self.refused(M.NOT_MOUNTED, self.mgr.resolve_target, mid_of(raw), 'export')

    def test_safe_removal_is_honest(self):
        self.assertEqual(self.mgr.safe_removal_status(self.tid)['state'], 'mounted')       # mounted, nothing done
        tgt = self.mgr.resolve_target(self.tid, 'export')
        tgt.release(synced=True)
        st = self.mgr.safe_removal_status(self.tid)
        self.assertEqual((st['state'], st['safe']), ('synchronised', False))               # flushed but STILL MOUNTED
        self.sys.mutate('sdc', partitions=(R.part('sdc1', 'exfat', mounts=('/media/q',)),))
        self.assertEqual(self.mgr.safe_removal_status(self.tid)['state'], 'unknown')       # it changed after the sync
        tgt = self.mgr.resolve_target(self.tid, 'export')
        tgt.release(synced=False)
        self.assertFalse(self.mgr.safe_removal_status(self.tid)['safe'])
        self.sys.remove('sdc')
        st = self.mgr.safe_removal_status(self.tid)
        self.assertEqual((st['state'], st['safe']), ('absent', False))

    def test_existing_archives_survive_everything_but_an_explicit_preparation(self):
        marker = os.path.join(self.root, 'ARCH')
        os.makedirs(marker)
        open(os.path.join(marker, 'COMPLETE'), 'w').close()
        for _ in range(3):
            self.mgr.scan()
            self.mgr.resolve_target(self.tid, 'restore').release()
        self.assertTrue(os.path.exists(os.path.join(marker, 'COMPLETE')))
        self.assertUntouched()


if __name__ == '__main__':
    unittest.main()
