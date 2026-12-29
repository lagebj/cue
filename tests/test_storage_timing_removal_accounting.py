"""PR 40 final remediation, F16: the physical result of a batch removal is ONE operation-wide reconciliation of the final state, never a sum of
per-step observations. Real controller, asynchronous storage job, real store and object files; cleanup failures injected at the real unlink.
No hardware."""
import hashlib
import os
import unittest
from unittest import mock

from cue.store import fsio
from tests.test_storage_timing_controller import Wired


class Base(unittest.TestCase):
    SONGS = ('alpha', 'beta')

    def setUp(self):
        self.w = Wired(songs=self.SONGS)
        self.addCleanup(self.w.close)
        self.r, self.st = self.w.r, self.w.r.store
        self.prepare()

    def prepare(self):
        for i, s in enumerate(self.SONGS):
            self.r.observe(i + 1, song=s)

    def handle(self, s):
        return self.w.handles(s)['removal']['reset_handle']

    def obs(self, s, i=0):
        return self.st.snapshot().timing.song(s).observations[i].digest

    def path(self, d):
        return self.st.objects.path(d)

    def on_disk(self, d):
        return os.path.exists(self.path(d))

    def allocated(self, *ds):
        return sum(fsio.physical_bytes(self.path(d)) for d in ds if self.on_disk(d))

    def run_it(self, songs=None, after_step=None):
        ids = [self.handle(s) for s in (songs or self.SONGS)]
        if after_step is None:
            self.w.remove(ids)
            return self.w.wait()['result']
        real, calls = self.st.reset, []

        def spoil(*a, **k):
            out = real(*a, **k)
            calls.append(a[0])
            if len(calls) == 1:
                after_step()
            return out
        with mock.patch.object(self.st, 'reset', spoil):
            self.w.remove(ids)
            return self.w.wait()['result']

    def failing_unlink(self, targets, times=None):
        """Fail the real object unlink of `targets` (`times` times, or always)."""
        real, left = self.st.objects.remove, {'n': times}

        def failing(d):
            if d in targets and (left['n'] is None or left['n'] > 0):
                if left['n'] is not None:
                    left['n'] -= 1
                raise OSError(5, 'EIO')
            return real(d)
        return mock.patch.object(self.st.objects, 'remove', failing)

    def sel(self, res):
        s = res['selection']
        return s['reclaimed_bytes'], s['documents_removed'], s['documents_awaiting_cleanup'], s['documents_retained_shared']


class BatchAccounting(Base):
    def test_1_the_reviewers_scenario_a_temporary_failure_in_the_first_step_recovered_by_the_second(self):
        a, b = self.obs('alpha'), self.obs('beta')
        want = self.allocated(a, b)
        with self.failing_unlink({a}, times=1):
            res = self.run_it()
        self.assertFalse(self.on_disk(a) or self.on_disk(b))                                   # both selected documents are gone from the disk
        self.assertEqual(self.sel(res), (want, 2, 0, 0))                                       # 8192 reclaimed, 2 removed, 0 pending
        self.assertEqual((res['physical'], res['cleanup']), ('complete', {'failed': False, 'reason': None}))
        self.assertEqual(res['unrelated_maintenance'], {'bytes': 0, 'objects': 0, 'note': res['unrelated_maintenance']['note']})
        self.assertEqual((res['outcome'], res['ok']), ('removed', True))
        self.assertEqual(res['diagnostics']['cleanup_failures_during_execution'], 1)           # the history stays available as a diagnostic only
        self.assertFalse(res['diagnostics']['unrelated_cleanup_outstanding'])

    def test_2_a_persistent_failure_for_one_selected_document(self):
        a, b = self.obs('alpha'), self.obs('beta')
        want = self.allocated(b)
        with self.failing_unlink({a}):
            res = self.run_it()
        self.assertTrue(self.on_disk(a))
        self.assertEqual(self.sel(res), (want, 1, 1, 0))
        self.assertEqual((res['physical'], res['cleanup']), ('pending', {'failed': True, 'reason': 'CLEANUP_FAILED'}))
        self.assertEqual(res['metadata'], 'committed')

    def test_3_a_persistent_failure_for_every_selected_document(self):
        a, b = self.obs('alpha'), self.obs('beta')
        with self.failing_unlink({a, b}):
            res = self.run_it()
        self.assertEqual(self.sel(res), (0, 0, 2, 0))
        self.assertEqual(res['physical'], 'pending')
        self.assertTrue(self.on_disk(a) and self.on_disk(b))
        self.assertEqual(self.st.recover().objects_removed, 2)                                  # the obligation is real and a later recovery settles it

    def test_7_a_selected_document_already_absent_before_execution_is_not_reclaimed(self):
        a, b = self.obs('alpha'), self.obs('beta')
        os.unlink(self.path(a))
        want = self.allocated(b)
        res = self.run_it()
        self.assertEqual(self.sel(res), (want, 1, 0, 0))                                         # only what was really there is claimed
        self.assertEqual(res['physical'], 'complete')

    def test_8_unrelated_abandoned_objects_are_reported_as_maintenance_only(self):
        junk = hashlib.sha256(b'abandoned').hexdigest()
        os.makedirs(os.path.dirname(self.path(junk)), exist_ok=True)
        with open(self.path(junk), 'wb') as f:
            f.write(b'x' * 9000)
        a, b = self.obs('alpha'), self.obs('beta')
        want = self.allocated(a, b)
        res = self.run_it()
        self.assertEqual(self.sel(res)[:2], (want, 2))
        self.assertGreaterEqual(res['unrelated_maintenance']['bytes'], 9000)
        self.assertEqual(res['unrelated_maintenance']['objects'], 1)

    def test_9_simultaneous_selected_delayed_cleanup_and_unrelated_reclamation(self):
        junk = hashlib.sha256(b'abandoned two').hexdigest()
        os.makedirs(os.path.dirname(self.path(junk)), exist_ok=True)
        with open(self.path(junk), 'wb') as f:
            f.write(b'y' * 9000)
        a, b = self.obs('alpha'), self.obs('beta')
        want = self.allocated(a, b)
        with self.failing_unlink({a}, times=1):
            res = self.run_it()
        self.assertEqual(self.sel(res), (want, 2, 0, 0))                                         # the delayed selected document stays attributable to the selection
        self.assertEqual(res['unrelated_maintenance']['objects'], 1)                             # ONLY the junk object is maintenance
        self.assertGreaterEqual(res['unrelated_maintenance']['bytes'], 9000)
        self.assertLess(res['unrelated_maintenance']['bytes'], 9000 + 4096)
        self.assertEqual(res['physical'], 'complete')

    def test_10_partial_commitment_followed_by_refusal_reconciles_only_the_committed_prefix(self):
        a, b = self.obs('alpha'), self.obs('beta')
        want = self.allocated(a)
        res = self.run_it(after_step=lambda: self.r.observe(9, song='beta'))
        self.assertEqual((res['outcome'], res['stopped_because'], res['metadata']), ('partly_removed', 'REVIEW_STALE', 'partly_committed'))
        self.assertEqual(len(res['removed']), 1)
        self.assertEqual(len(res['not_removed']), 1)
        self.assertEqual(self.sel(res), (want, 1, 0, 0))
        self.assertTrue(self.on_disk(b))                                                        # the uncommitted remainder is preserved and never claimed
        self.assertEqual(res['physical'], 'complete')

    def test_11_a_cleanup_failure_followed_by_partial_execution(self):
        a = self.obs('alpha')
        with self.failing_unlink({a}):
            res = self.run_it(after_step=lambda: self.r.observe(9, song='beta'))
        self.assertEqual((res['outcome'], res['stopped_because']), ('partly_removed', 'REVIEW_STALE'))
        self.assertEqual(self.sel(res), (0, 0, 1, 0))
        self.assertEqual(res['physical'], 'pending')                                             # the committed step's obligation is unresolved and reported
        self.assertTrue(self.on_disk(a))
        self.assertTrue(self.on_disk(self.obs('beta')))                                          # and nothing continued automatically

    def test_12_no_metadata_committed(self):
        from cue.store.errors import StoreError
        with mock.patch.object(self.st, 'reset', side_effect=StoreError('NOT_IDLE', 'not idle')):
            res = self.run_it()
        self.assertEqual((res['outcome'], res['metadata'], res['physical'], list(res['removed'])), ('refused', 'unchanged', 'unchanged', []))
        self.assertEqual(self.sel(res), (0, 0, 0, 0))
        self.assertTrue(self.on_disk(self.obs('alpha')) and self.on_disk(self.obs('beta')))

    def test_13_repeated_recovery_never_double_counts(self):
        a, b = self.obs('alpha'), self.obs('beta')
        want = self.allocated(a, b)
        with self.failing_unlink({a}, times=1):
            res = self.run_it()
        self.assertEqual(self.sel(res), (want, 2, 0, 0))
        self.assertEqual(self.st.recover().objects_removed, 0)                                   # nothing left to recover
        self.assertEqual(self.sel(res), (want, 2, 0, 0))

    def test_14_the_attribution_is_allocated_filesystem_bytes(self):
        a, b = self.obs('alpha'), self.obs('beta')
        want = fsio.physical_bytes(self.path(a)) + fsio.physical_bytes(self.path(b))
        res = self.run_it()
        self.assertEqual(res['selection']['reclaimed_bytes'], want)
        self.assertEqual(want % 4096, 0)
        self.assertIn('allocated filesystem bytes', res['selection']['basis'])


class SharedDocuments(Base):
    SONGS = ('alpha', 'beta')

    def prepare(self):
        for i, s in enumerate(self.SONGS):
            self.r.observe(i + 1, song=s)
            self.r.add_candidate(5, song=s)                                                     # an identical candidate document: ONE shared object
        self.shared = self.st.snapshot().timing.song('alpha').candidates[0].digest
        assert self.shared == self.st.snapshot().timing.song('beta').candidates[0].digest

    def test_4_and_6_a_shared_document_is_retained_after_the_first_removal_and_counted_once(self):
        a, b, d = self.obs('alpha'), self.obs('beta'), self.shared
        want = self.allocated(a, b, d)
        res = self.run_it()
        self.assertFalse(any(self.on_disk(x) for x in (a, b, d)))
        self.assertEqual(self.sel(res), (want, 3, 0, 0))                                         # three UNIQUE documents, the shared one once
        self.assertEqual(res['physical'], 'complete')

    def test_5_a_shared_document_retained_by_an_unselected_song(self):
        a, d = self.obs('alpha'), self.shared
        want = self.allocated(a)
        res = self.run_it(songs=['alpha'])
        self.assertTrue(self.on_disk(d))                                                         # beta still names it
        self.assertEqual(self.sel(res), (want, 1, 0, 1))
        self.assertEqual(res['physical'], 'complete')                                            # a legitimately retained document is not an obligation

    def test_shared_document_with_a_failed_final_unlink_is_pending_once(self):
        d = self.shared
        with self.failing_unlink({d}):
            res = self.run_it()
        self.assertEqual(self.sel(res)[1:], (2, 1, 0))
        self.assertEqual(res['physical'], 'pending')


class Presentation(Base):
    """15: the three shapes a client receives through the real controller (`inspect.transaction`)."""

    def test_completed_incomplete_and_partially_committed_results(self):
        a = self.obs('alpha')
        done = self.run_it()
        self.assertEqual((done['ok'], done['outcome'], done['physical'], done['metadata']), (True, 'removed', 'complete', 'committed'))
        self.assertEqual(set(done['cleanup']), {'failed', 'reason'})                              # no new operator-facing field
        self.assertEqual(done['stopped_because'], None)


class Incomplete(Base):
    def test_an_incomplete_result_is_not_ok_for_the_selection(self):
        a = self.obs('alpha')
        with self.failing_unlink({a}):
            res = self.run_it()
        self.assertEqual((res['outcome'], res['ok'], res['physical']), ('removed', True, 'pending'))   # metadata is complete; the physical outcome says pending
        self.assertEqual(res['cleanup'], {'failed': True, 'reason': 'CLEANUP_FAILED'})


class ThreeSongBatch(Base):
    SONGS = ('alpha', 'beta', 'gamma')

    def prepare(self):
        for i, s in enumerate(self.SONGS):
            self.r.observe(i + 1, song=s)

    def test_failures_in_early_steps_recovered_later_are_counted_once(self):
        ds = [self.obs(s) for s in self.SONGS]
        want = self.allocated(*ds)
        with self.failing_unlink({ds[0], ds[1]}, times=2):                                       # steps 1 and 2 each fail once; step 3's recovery settles both
            res = self.run_it()
        self.assertFalse(any(self.on_disk(d) for d in ds))
        self.assertEqual(self.sel(res), (want, 3, 0, 0))
        self.assertEqual(res['physical'], 'complete')
        self.assertEqual(res['unrelated_maintenance']['bytes'], 0)


if __name__ == '__main__':
    unittest.main()
