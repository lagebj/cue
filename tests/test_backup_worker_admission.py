"""V4T T2 second remediation (F08): the worker's REVALIDATED plan decision binds. A matching plan identity is not admission: execution
refuses before any attempt, intent, receipt, partial archive or payload write when the plan, derived again from the current snapshot and
destination, is not executable. Production service interfaces on a real temporary store behind a fake media system (no hardware)."""
import os
import unittest
from unittest import mock

from cue.archive import viability as VB
from cue.archive import writer as W
from cue.backup.service import SELECTION_INVALID, ServiceError
from tests.backuprig import Lifecycle
from tests.timingstorerig import TimingRig


class Base(unittest.TestCase):
    def nothing_new(self, life, receipts=0):
        self.assertEqual(life.archives(), [])
        self.assertEqual(len(life.r.store.snapshot().receipts), receipts)
        self.assertEqual(os.listdir(os.path.join(life.r.root, 'pending')), [])
        self.assertEqual(os.listdir(os.path.join(life.r.root, 'staging')), [])
        self.assertEqual([n for n in os.listdir(life.media_dir)], [])                 # not even a partial archive on the medium

    def launched_error(self, life):
        tx = life.service.status()['transaction']
        self.assertEqual(tx['state'], 'failed', tx)
        return tx['error']


class SixtyFiveSongSetlistTests(Base):
    def setUp(self):
        self.life = Lifecycle()
        self.addCleanup(self.life.cleanup)
        self.life.seed(65)

    def test_the_plan_is_not_executable_and_names_the_structural_violation(self):
        plan = self.life.service.plan_backup('performance', self.life.media_id, setlist_id='show')
        self.assertEqual((plan['executable'], plan['refusals'], plan['structural_violations']), (False, ['BACKUP_NOT_VIABLE'], ['songs']))

    def test_explicitly_launching_the_known_non_executable_plan_refuses_before_anything_is_created(self):
        plan = self.life.service.plan_backup('performance', self.life.media_id, setlist_id='show')
        self.life.service.launch_backup(plan['plan'], 'performance', self.life.media_id, setlist_id='show')
        err = self.launched_error(self.life)
        self.assertEqual(err['code'], 'BACKUP_NOT_VIABLE')
        self.nothing_new(self.life)

    def test_the_confirmation_path_refuses_the_same_plan(self):
        plan = self.life.service.plan_backup('performance', self.life.media_id, setlist_id='show')
        with self.assertRaises(ServiceError) as c:
            self.life.service.start_backup(plan['plan'], 'performance', self.life.media_id, setlist_id='show')
        self.assertEqual(c.exception.code, 'BACKUP_NOT_VIABLE')
        self.nothing_new(self.life)

    def test_the_full_profile_of_the_same_setlist_is_refused_too(self):
        plan = self.life.service.plan_backup('full', self.life.media_id, setlist_id='show')
        self.assertFalse(plan['executable'])
        self.life.service.launch_backup(plan['plan'], 'full', self.life.media_id, setlist_id='show')
        self.assertEqual(self.launched_error(self.life)['code'], 'BACKUP_NOT_VIABLE')
        self.nothing_new(self.life)


class RevalidationTests(Base):
    def setUp(self):
        self.life = Lifecycle()
        self.addCleanup(self.life.cleanup)
        self.life.seed(3)

    def reviewed(self, profile='full'):
        sel = {'entity_ids': ['s1']}
        plan = self.life.service.plan_backup(profile, self.life.media_id, **sel)
        self.assertTrue(plan['executable'])
        return plan, sel

    def test_a_valid_unchanged_plan_completes_normally(self):
        plan, tx = self.life.backup('full', entity_ids=['s1'])
        self.assertEqual(tx['result']['outcome'], 'verified')
        self.assertEqual(len(self.life.archives()), 1)

    def test_a_previously_executable_plan_that_became_structurally_inadmissible_is_refused(self):
        plan, sel = self.reviewed()
        with mock.patch.dict(VB.LIMITS, {'chunks': 1}):                             # changed chunk constraints before execution
            self.life.service.launch_backup(plan['plan'], 'full', self.life.media_id, **sel)
        self.assertEqual(self.launched_error(self.life)['code'], 'BACKUP_NOT_VIABLE')
        self.nothing_new(self.life)

    def test_changed_destination_availability_is_refused_before_any_write(self):
        plan, sel = self.reviewed()
        media_id = self.life.media_id
        self.life.system.remove('sdb')
        self.life.service.launch_backup(plan['plan'], 'full', media_id, **sel)
        self.assertIn(self.launched_error(self.life)['code'], ('MEDIA_UNAVAILABLE', 'MEDIA_NOT_ELIGIBLE', 'MEDIA_NOT_MOUNTED', 'MEDIA_NOT_PREPARED'))
        self.assertEqual(self.life.archives(), [])
        self.assertEqual(len(self.life.r.store.snapshot().receipts), 0)
        self.assertEqual(os.listdir(os.path.join(self.life.r.root, 'pending')), [])

    def test_a_destination_whose_effective_chunk_size_changes_the_structure_is_refused(self):
        """The effective chunk size is the destination's file limit when smaller: planning and the worker apply the SAME rule."""
        with mock.patch.dict(VB.LIMITS, {'chunks': 5}):
            plan, sel = self.reviewed()
            with mock.patch.object(W, 'effective_chunk_size', return_value=100):          # the medium now forces 100-byte chunks
                self.assertFalse(self.life.service.plan_backup('full', self.life.media_id, **sel)['executable'])
                self.life.service.launch_backup(plan['plan'], 'full', self.life.media_id, **sel)
        self.assertEqual(self.launched_error(self.life)['code'], 'BACKUP_NOT_VIABLE')
        self.nothing_new(self.life)

    def test_a_refused_operation_offers_no_removal(self):
        plan, sel = self.reviewed()
        with mock.patch.dict(VB.LIMITS, {'chunks': 1}):
            self.life.service.launch_backup(plan['plan'], 'full', self.life.media_id, **sel)
        self.assertEqual(self.life.r.store.snapshot().receipts, ())
        inv_receipts = [r for r in self.life.r.store.snapshot().receipts if r.verified]
        self.assertEqual(inv_receipts, [])


class TimingGuardAtTheWorkerTests(Base):
    def test_a_timing_dependent_full_backup_cannot_be_executed_by_the_worker(self):
        t = TimingRig(enable=True, songs=('alpha', 'beta'))
        life = Lifecycle(store_rig=t)
        self.addCleanup(life.cleanup)
        plan = life.service.plan_backup('full', life.media_id, entity_ids=['alpha'])        # reviewed before alpha retained timing
        t.observe(0, song='alpha')
        life.service.launch_backup(plan['plan'], 'full', life.media_id, entity_ids=['alpha'])
        tx = life.service.status()['transaction']
        self.assertEqual(tx['state'], 'failed')
        self.nothing_new(life)


if __name__ == '__main__':
    unittest.main()
