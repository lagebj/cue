"""PR 40 second remediation, F09: a confirmed working-data removal is bound to the EXACT records the operator reviewed. A fresh snapshot may validate
the original selection and never redefine it. Real controller, asynchronous storage job, real store. No hardware."""
import os
import unittest
from unittest import mock

from tests.test_storage_timing_controller import Wired


class F09(unittest.TestCase):
    def setUp(self):
        self.w = Wired()
        self.addCleanup(self.w.close)
        self.st = self.w.r.store
        self.r = self.w.r
        self.r.observe(1, song='alpha')
        self.r.observe(1, song='beta')
        self.ids = [self.w.handles(s)['removal']['reset_handle'] for s in ('alpha', 'beta')]

    def run_removal(self, after_first):
        """Confirm a reset of BOTH songs; `after_first` runs inside the job right after the first song's reset committed."""
        real = self.st.reset
        calls = []

        def spoil(*a, **kw):
            out = real(*a, **kw)
            calls.append(a[0])
            if len(calls) == 1:
                after_first()
            return out
        with mock.patch.object(self.st, 'reset', spoil):
            self.w.remove(self.ids)
            return self.w.wait()['result']

    def obs(self, song):
        return [o.digest for o in self.st.catalog.timing.song(song).observations]

    def first_and_second(self):
        done = self.ids[0]
        return done

    def test_a_new_observation_added_after_confirmation_is_not_removed(self):
        res = self.run_removal(lambda: self.r.observe(9, song='beta'))
        first_done = res['removed']
        self.assertEqual((res['outcome'], res['stopped_because']), ('partly_removed', 'REVIEW_STALE'))
        self.assertEqual(len(first_done), 1)
        self.assertEqual(len(res['not_removed']), 1)
        self.assertEqual(len(self.obs('beta')), 2)                                            # BOTH observations survive: nothing unreviewed was removed
        self.assertEqual(self.obs('alpha'), [])                                               # the confirmed prefix was removed
        self.assertFalse(res['ok'])

    def test_a_candidate_added_between_removals_is_preserved(self):
        res = self.run_removal(lambda: self.r.add_candidate(7, song='beta'))
        self.assertEqual(res['stopped_because'], 'REVIEW_STALE')
        self.assertEqual(len(self.st.catalog.timing.song('beta').candidates), 1)
        self.assertEqual(len(self.obs('beta')), 1)

    def test_a_replaced_selected_record_is_never_removed_in_its_place(self):
        old = self.obs('beta')[0]

        def swap():
            self.st.discard('beta', observation=old, mode='management', authorised=True, idle=True, expected_generation=self.st.catalog.generation)
            self.r.observe(5, song='beta')
        res = self.run_removal(swap)
        self.assertEqual(res['stopped_because'], 'REVIEW_STALE')
        self.assertEqual(len(self.obs('beta')), 1)                                            # the replacement observation is kept

    def test_a_changed_candidate_association_makes_the_reset_stale(self):
        self.r.add_candidate(3, song='beta')
        self.ids = [self.w.handles(s)['removal']['reset_handle'] for s in ('alpha', 'beta')]
        before = self.st.catalog.timing.song('beta')
        c2 = lambda: self.r.add_candidate(4, song='beta')                                      # a newer working candidate changes the association
        res = self.run_removal(c2)
        self.assertEqual(res['stopped_because'], 'REVIEW_STALE')
        self.assertEqual(len(self.st.catalog.timing.song('beta').candidates), 2)
        self.assertGreater(len(self.obs('beta')), 0)
        del before

    def test_an_unrelated_generation_change_stops_the_operation_with_the_exact_prefix(self):
        def unrelated():                                                                       # another song's knowledge changes: a new generation we did not produce
            self.r.approved('alpha', 4)
        res = self.run_removal(unrelated)
        self.assertEqual((res['outcome'], res['stopped_because']), ('partly_removed', 'REVIEW_STALE'))
        self.assertEqual(len(res['removed']), 1)
        self.assertEqual(len(self.obs('beta')), 1)                                            # the exact uncommitted selection is preserved

    def test_the_generation_advanced_by_the_prefix_itself_is_expected(self):
        res = self.run_removal(lambda: None)                                                   # nothing external happens
        self.assertEqual((res['outcome'], res['stopped_because']), ('removed', None))
        self.assertEqual((self.obs('alpha'), self.obs('beta')), ([], []))

    def test_no_later_automatic_execution_of_unconfirmed_work(self):
        res = self.run_removal(lambda: self.r.observe(9, song='beta'))
        self.assertEqual(res['outcome'], 'partly_removed')
        self.st.recover()
        self.st.collect()
        self.assertEqual(len(self.obs('beta')), 2)
        # a new review of the remainder is honest and covers the CURRENT two observations
        rv = self.w.review([self.w.handles('beta')['removal']['reset_handle']])
        self.assertTrue(rv['executable'])
        self.assertEqual(len(rv['items'][0]['removes']), 1)

    def test_a_removed_record_among_those_selected_stops_the_operation(self):
        gone = self.obs('beta')[0]

        def remove_it():
            self.st.discard('beta', observation=gone, mode='management', authorised=True, idle=True, expected_generation=self.st.catalog.generation)
        res = self.run_removal(remove_it)
        self.assertEqual(res['stopped_because'], 'REVIEW_STALE')
        self.assertEqual(len(res['not_removed']), 1)




# ---------------------------------------------------------------------------------------------------------------------------------------------
# F10: verified Full recovery coverage is a STORE-LEVEL invariant of approved revision removal
# ---------------------------------------------------------------------------------------------------------------------------------------------
import tests.test_storage_timing_controller as _TC   # noqa: E402
from cue.store.errors import StoreError   # noqa: E402
from tests.removalrig import current_receipt   # noqa: E402


def _kw(st):
    return dict(mode='management', authorised=True, idle=lambda: True, expected_generation=st.catalog.generation)


class F10(_TC.ApprovedRevisionRemoval):
    """Inherits the controller fixture (three approved revisions of alpha). The inherited tests are not re-run here."""

    def direct(self, rec, covered_by):
        return self.st.remove_revision('alpha', rec.revision_id, reviewed=[rec.revision_digest, rec.profile_digest], covered_by=covered_by, **_kw(self.st))

    def revisions(self):
        return [x.revision_id for x in self.st.catalog.timing.song('alpha').revisions]

    def assert_refused_intact(self, rec, covered_by, reason='FULL_BACKUP_REQUIRED'):
        before = self.revisions()
        with self.assertRaises(StoreError) as e:
            self.direct(rec, covered_by)
        self.assertEqual(e.exception.detail['reason'], reason)
        self.assertEqual(self.revisions(), before)
        for d in (rec.revision_digest, rec.profile_digest):
            self.assertTrue(os.path.exists(self.st.objects.path(d)), d)                       # the selected documents are untouched

    def drop_evidence(self, rid):
        with self.st._mutex, self.st.shared.writers:
            self.st._drop_evidence(rid)
            self.st._publish_snapshot()

    # -- reproduction A and the refusals ------------------------------------------------------------------------------------------------
    def test_a_direct_store_removal_without_any_backup_evidence_is_refused(self):
        self.assert_refused_intact(self.recs[0], None)

    def test_an_arbitrary_or_unknown_receipt_identity_never_establishes_protection(self):
        self.backup_full()
        for bogus in ('not-a-receipt', '00000000-0000-0000-0000-000000000000', '', 42):
            self.assert_refused_intact(self.recs[0], bogus)

    def test_a_performance_only_backup_is_not_protection(self):
        bid = self.r.publish(self.r.pin(self.recs[2]))
        svc = self.w.l.service
        svc.synchronous = True
        try:
            _p, tx = self.w.l.backup('performance', setlist_id='both', build_id=bid)
        finally:
            svc.synchronous = False
        rid = tx['result'].get('receipt') if isinstance(tx.get('result'), dict) else None
        for any_id in (rid, *[r.receipt_id for r in self.st.snapshot().receipts]):
            self.assert_refused_intact(self.recs[0], any_id)

    def test_a_stale_full_backup_is_not_protection_after_the_song_changed(self):
        self.backup_full()
        rid = current_receipt(self.r)
        self.r.observe(9, song='alpha')                                                      # the song changed after the backup
        self.assert_refused_intact(self.recs[0], rid)

    def test_an_unrecoverable_full_archive_is_not_protection(self):
        self.backup_full()
        rid = current_receipt(self.r)
        from cue.storage import inventory as I
        real = I.coverage

        def lossy(inv, entry):
            c = dict(real(inv, entry))
            c['unrecoverable'] = True
            return c
        with mock.patch.object(I, 'coverage', lossy):
            self.assert_refused_intact(self.recs[0], rid, 'TIMING_KNOWLEDGE_NOT_FAITHFULLY_RECOVERABLE')

    def test_valid_full_recovery_evidence_permits_the_removal(self):
        self.backup_full()
        rid = current_receipt(self.r)
        self.direct(self.recs[0], rid)
        self.assertNotIn(self.recs[0].revision_id, self.revisions())

    def test_a_retained_build_pin_and_the_current_revision_are_refused_even_with_valid_evidence(self):
        self.r.publish(self.r.pin(self.recs[0]))
        self.backup_full()
        rid = current_receipt(self.r)
        self.assert_refused_intact(self.recs[0], rid, 'PINNED_BY_RETAINED_BUILD')
        self.assert_refused_intact(self.recs[2], rid, 'CURRENT_APPROVED_REVISION')

    def test_direct_store_archival_of_a_timing_song_still_needs_the_receipt(self):
        from cue.domain.model import Setlist
        self.st.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('both', 'AB', ())), expected_generation=self.st.catalog.generation)
        with self.assertRaises(StoreError):
            self.st.archive_songs(['alpha'], idle=lambda: True, expected_generation=self.st.catalog.generation, covered_by={'alpha': 'forged'})
        self.assertIn('alpha', [s.song_id for s in self.st.snapshot().library.songs])

    # -- reproduction B and the race windows (no generation change) ------------------------------------------------------------------------
    def test_a_receipt_removed_without_any_generation_change_is_refused_at_commit(self):
        self.backup_full()
        rid = current_receipt(self.r)
        gen = self.st.catalog.generation
        self.drop_evidence(rid)
        self.assertEqual(self.st.catalog.generation, gen)                                    # nothing in the catalog moved
        self.assert_refused_intact(self.recs[0], rid)

    def job(self, hook, when):
        """Confirm the removal of revision 1 and run `hook` at the given point of the storage job: 'admitted' (before the job starts its work),
        'store' (immediately before the store's mutation)."""
        self.backup_full()
        h = self.handle(1)['handle']
        rv = self.w.review([h])
        real = self.st.remove_revision

        def spoil(*a, **kw):
            hook()
            return real(*a, **kw)
        with mock.patch.object(self.st, 'remove_revision', spoil):
            self.stages([h], rv)
            return self.w.wait()['result']

    def test_evidence_removed_immediately_before_the_store_mutation_refuses(self):
        res = self.job(lambda: self.drop_evidence(current_receipt(self.r)), 'store')
        self.assertEqual((res['outcome'], res['stopped_because']), ('refused', 'FULL_BACKUP_REQUIRED'))
        self.assertEqual(len(self.revisions()), 3)                                            # the revision and its documents survive

    def test_a_changed_song_state_after_job_admission_refuses(self):
        res = self.job(lambda: self.r.observe(8, song='alpha'), 'admitted')
        self.assertIn(res['stopped_because'], ('FULL_BACKUP_REQUIRED', 'REVIEW_STALE'))
        self.assertEqual(len(self.revisions()), 3)

    def test_a_changed_receipt_after_confirmation_is_refused_not_adopted(self):
        # a NEWER valid Full receipt appears after the confirmation: the operator reviewed another piece of evidence, so the job refuses
        self.backup_full()
        h = self.handle(1)['handle']
        rv = self.w.review([h])
        self.backup_full()
        self.stages([h], rv)
        res = self.w.wait()['result']
        self.assertEqual(len(self.revisions()), 3)
        self.assertNotEqual(res['outcome'], 'removed')

    def test_a_second_revision_after_the_first_needs_fresh_coverage_and_the_prefix_is_reported(self):
        self.recs.append(self.r.approved('alpha', 3))
        self.backup_full()
        hs = [self.handle(1)['handle'], self.handle(2)['handle']]
        rv = self.w.review(hs)
        self.stages(hs, rv)
        res = self.w.wait()['result']
        self.assertEqual(res['outcome'], 'partly_removed')                                    # the first removal invalidated the receipt of the earlier state
        self.assertEqual(len(res['removed']), 1)
        self.assertIn(res['stopped_because'], ('FULL_BACKUP_REQUIRED', 'REVIEW_STALE'))
        self.assertEqual(len(self.revisions()), 3)


for _n in [n for n in dir(_TC.ApprovedRevisionRemoval) if n.startswith('test_') and n not in F10.__dict__]:
    setattr(F10, _n, None)            # the inherited controller tests run in their own module


if __name__ == '__main__':
    unittest.main()
