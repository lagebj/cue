"""PR 40 F02 and F04: reviewed removal of working timing data through the REAL logical controller path (core, arbitration lock, confirmation
sequence, domain fence, storage job, inspect.transaction), and the exact outcome of the selected documents under injected storage faults.
A real temporary store and a simulated medium; slow work is an injected stall. No hardware."""
import hashlib
import os
import threading
import time
import unittest
from unittest import mock

from cue.controller.storage_capability import StorageProvider
from cue.modes import Mode
from cue.store.view import library_view, storage_view, timing_page_of
from tests.backuprig import Lifecycle
from tests.controllerrig import SimulatedController, enter, make_core
from tests.pinrig import PinRig

ALL = (Mode.PERFORMANCE, Mode.CREATIVE, Mode.MANAGEMENT)
PROMPT = 1.0


class Wired:
    def __init__(self, songs=None, backup=True):
        self.r = PinRig(**({'songs': songs} if songs else {}))
        self.l = Lifecycle(store_rig=self.r)
        self.l.service.synchronous = False
        self.app = None
        self.l.service.idle = lambda: self.app is not None and not self.app.playback_active
        self.provider = StorageProvider(storage_view(self.r.store, self.r.shared if hasattr(self.r, 'shared') else self.r.store.shared), None,
                                        lambda: library_view(self.r.store.snapshot()),
                                        backup=self.l.service if backup else None, timing_page=timing_page_of(self.r.store))
        self.core, self.app, self.player = make_core(modes=ALL, creative=self.provider)
        self.c = SimulatedController(self.core)
        self.c.connect()
        if self.app.mode is not Mode.PERFORMANCE:
            enter(self.app, Mode.PERFORMANCE)
        enter(self.app, Mode.MANAGEMENT)
        self.c.refresh()

    def rev(self):
        return {'domain': self.provider.domain_revision()}

    def handles(self, song='alpha'):
        row = next(x for x in library_view(self.r.store.snapshot())['timing']['songs'] if x['song_id'] == song)
        return row['working']

    def review(self, ids):
        return self.c.send('inspect.storage_review', {'disposition': 'remove', 'entity_ids': ids}).result

    def remove(self, ids, review=None, confirm_twice=None):
        rv = review or self.review(ids)
        p = {'entity_ids': ids, 'review_id': rv['review']}
        first = self.c.send('storage.remove', p, expect=self.rev())
        assert first.reason == 'CONFIRMATION_REQUIRED', (first.reason, first.detail)
        r = first
        for _ in range(4):
            if r.reason == 'CONFIRMATION_REQUIRED':
                r = self.c.send('storage.remove', p, expect=self.rev(), confirmation=r.result['confirmation_token'])
            elif r.reason == 'BACKUP_ACKNOWLEDGEMENT_REQUIRED':       # the second stage: ask again for ITS token, then confirm it
                r = self.c.send('storage.remove', p, expect=self.rev())
            else:
                break
        return r

    def wait(self, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            tx = self.c.send('inspect.transaction').result['transaction']
            if tx and tx['state'] != 'running':
                return tx
            time.sleep(0.01)
        raise AssertionError('the transaction did not finish')

    def close(self):
        self.l.cleanup()


class Base(unittest.TestCase):
    def setUp(self):
        self.w = Wired()
        self.addCleanup(self.w.close)
        self.st = self.w.r.store
        for n in range(3):
            self.w.r.observe(n, song='alpha')

    def backup_full(self):
        svc = self.w.l.service
        svc.synchronous = True
        try:
            plan, tx = self.w.l.backup('full', entity_ids=['alpha'])
        finally:
            svc.synchronous = False
        assert tx['state'] == 'succeeded', tx

    def on_disk(self, d):
        return os.path.exists(self.st.objects.path(d))


class ControllerPath(Base):
    def test_the_removal_is_a_confirmed_storage_job_read_with_inspect_transaction(self):
        work = self.w.handles()
        ids = [work['removal']['reset_handle']]
        r = self.w.remove(ids)
        self.assertEqual(r.outcome, 'in_progress')
        tx = self.w.wait()
        self.assertEqual(tx['kind'], 'timing_removal')
        self.assertEqual(tx['state'], 'succeeded')
        res = tx['result']
        self.assertEqual((res['metadata'], res['physical'], res['outcome']), ('committed', 'complete', 'removed'))
        self.assertEqual(res['selection']['documents_removed'], 3)
        self.assertGreaterEqual(res['selection']['reclaimed_bytes'], res['selection']['estimated_bytes'])
        self.assertEqual(self.st.catalog.timing.song('alpha').observations, ())

    def test_unbacked_working_data_needs_two_confirmations_and_it_is_management_only(self):
        ids = [self.w.handles()['removal']['reset_handle']]
        rv = self.w.review(ids)
        first = self.w.c.send('storage.remove', {'entity_ids': ids, 'review_id': rv['review']}, expect=self.w.rev())
        self.assertEqual((first.reason, first.result['stages']), ('CONFIRMATION_REQUIRED', 2))
        enter(self.w.app, Mode.PERFORMANCE)
        self.w.c.refresh()
        r = self.w.c.send('storage.remove', {'entity_ids': ids, 'review_id': rv['review']}, expect=self.w.rev())
        self.assertEqual((r.outcome, r.reason), ('rejected', 'MODE_NOT_ADMITTED'))
        self.assertEqual(len(self.st.catalog.timing.song('alpha').observations), 3)

    def test_a_stalled_removal_never_holds_the_arbitration_lock(self):
        ids = [self.w.handles()['removal']['reset_handle']]
        entered, release = threading.Event(), threading.Event()
        real = self.st.reset

        def slow(*a, **kw):
            entered.set()
            release.wait(10)
            return real(*a, **kw)
        self.addCleanup(release.set)
        other = SimulatedController(self.w.core)
        other.connect()
        with mock.patch.object(self.st, 'reset', slow):
            t0 = time.monotonic()
            r = self.w.remove(ids)
            self.assertLess(time.monotonic() - t0, PROMPT)                            # admission returned at once; the slow work is the job's
            self.assertEqual(r.outcome, 'in_progress')
            self.assertTrue(entered.wait(3))
            for what, fn in (('status', lambda: other.send('inspect.status')), ('snapshot', lambda: self.w.core.snapshot(other.session)),
                             ('physical STOP', lambda: self.w.app.execute('stop')), ('transaction', lambda: other.send('inspect.transaction'))):
                t0 = time.monotonic()
                fn()
                self.assertLess(time.monotonic() - t0, PROMPT, what)
            tx = other.send('inspect.transaction').result
            self.assertTrue(tx['active'])                                             # the running reclamation is identifiable
            self.assertEqual(tx['transaction']['kind'], 'timing_removal')
            self.assertTrue(self.w.provider.foreground_active())                      # and it keeps the appliance not idle for other storage work
            second = self.w.c.send('storage.remove', {'entity_ids': ids, 'review_id': 'x'}, expect=self.w.rev())
            self.assertEqual(second.outcome, 'rejected')
            release.set()
            self.assertEqual(self.w.wait()['state'], 'succeeded')

    def test_a_receipt_change_between_review_and_confirmation_is_refused(self):
        ids = [self.w.handles()['removal']['reset_handle']]
        rv = self.w.review(ids)
        p = {'entity_ids': ids, 'review_id': rv['review']}
        first = self.w.c.send('storage.remove', p, expect=self.w.rev())
        self.backup_full()
        r = self.w.c.send('storage.remove', p, expect=self.w.rev(), confirmation=first.result['confirmation_token'])
        self.assertNotEqual(r.outcome, 'in_progress')
        self.assertEqual(len(self.st.catalog.timing.song('alpha').observations), 3)

    def test_unsupported_selections_refuse_cleanly_without_a_timing_executor(self):
        w = self.w
        r = w.c.send('storage.remove', {'entity_ids': ['s-unknown'], 'review_id': 'x'}, expect=w.rev())
        self.assertEqual(r.outcome, 'rejected')
        self.assertEqual(len(self.st.catalog.timing.song('alpha').observations), 3)


class Outcomes(Base):
    """F02: the result states what happened to the SELECTED documents, not whether collection was refused as a whole."""

    def run_it(self, ids=None, stage=None):
        w = self.w
        ids = ids or [w.handles()['removal']['reset_handle']]
        w.remove(ids)
        return w.wait()['result']

    def test_an_object_that_could_not_be_unlinked_is_never_reported_as_complete(self):
        real = self.st.objects.remove
        target = self.st.snapshot().timing.song('alpha').observations[0].digest

        def failing(d):
            if d == target:
                raise OSError(5, 'EIO')
            return real(d)
        with mock.patch.object(self.st.objects, 'remove', failing):
            res = self.run_it()
        self.assertEqual(res['metadata'], 'committed')                                # the records are gone
        self.assertEqual(res['physical'], 'pending')                                  # but the physical cleanup is NOT complete
        self.assertEqual(res['cleanup'], {'failed': True, 'reason': 'CLEANUP_FAILED'})
        self.assertEqual((res['selection']['documents_removed'], res['selection']['documents_awaiting_cleanup']), (2, 1))
        self.assertTrue(self.on_disk(target))
        removed = res['selection']['reclaimed_bytes']
        self.assertGreater(removed, 0)
        self.assertLess(removed, res['selection']['estimated_bytes'] + 3 * 4096)       # only the two removed documents are attributed
        # a subsequent successful recovery finishes it and is idempotent
        rep = self.st.recover()
        self.assertFalse(self.on_disk(target))
        self.assertEqual(self.st.recover().objects_removed, 0)
        del rep

    def test_a_refused_collection_is_pending_and_nothing_is_reported_freed(self):
        with mock.patch.object(self.st, 'recover', side_effect=OSError('disk')):
            res = self.run_it()
        self.assertEqual((res['metadata'], res['physical'], res['selection']['reclaimed_bytes']), ('committed', 'pending', 0))
        self.assertEqual(res['selection']['documents_awaiting_cleanup'], 3)

    def test_general_maintenance_is_reported_separately_and_never_attributed_to_the_selection(self):
        junk = hashlib.sha256(b'abandoned residue').hexdigest()
        path = self.st.objects.path(junk)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as f:
            f.write(b'x' * 9000)
        res = self.run_it()
        self.assertEqual(res['physical'], 'complete')
        self.assertFalse(os.path.exists(path))                                         # the general recovery collected the unrelated object
        self.assertGreaterEqual(res['unrelated_maintenance']['bytes'], 9000)
        self.assertEqual(res['unrelated_maintenance']['objects'], 1)
        self.assertEqual(res['selection']['documents_removed'], 3)
        self.assertLess(res['selection']['reclaimed_bytes'], 3 * 4096 + 1)              # only the three selected documents

    def test_an_interrupted_multi_item_removal_reports_the_exact_prefix(self):
        work = self.w.handles()
        hs = [x['handle'] for x in work['rehearsal_observations']['items']]
        real = self.st.discard
        calls = []

        def flaky(*a, **kw):
            calls.append(1)
            if len(calls) == 2:
                from cue.store.errors import StoreError
                raise StoreError('NOT_IDLE', 'busy')
            return real(*a, **kw)
        with mock.patch.object(self.st, 'discard', flaky):
            self.w.remove(hs)
            tx = self.w.wait()
        res = tx['result']
        self.assertEqual((tx['state'], res['outcome'], res['metadata']), ('failed', 'partly_removed', 'partly_committed'))
        self.assertEqual((len(res['removed']), len(res['not_removed']), res['stopped_because']), (1, 2, 'NOT_IDLE'))
        self.assertEqual(len(self.st.catalog.timing.song('alpha').observations), 2)

    def test_coverage_lost_between_steps_stops_the_sequence_and_unconfirmed_removals_never_happen(self):
        self.backup_full()                                                              # coverage exists: the operator confirms ONE stage
        work = self.w.handles()
        hs = [x['handle'] for x in work['rehearsal_observations']['items']]
        rv = self.w.review(hs)
        self.assertFalse(rv['requires_backup_acknowledgement'])
        real = self.st.discard
        calls = []

        def spoil(*args, **kw):
            out = real(*args, **kw)
            calls.append(1)
            if len(calls) == 1:                                                         # the first commit changes the state the receipt covered
                self.w.r.observe(9, song='alpha')
            return out
        with mock.patch.object(self.st, 'discard', spoil):
            self.w.remove(hs, review=rv)
            tx = self.w.wait()
        res = tx['result']
        self.assertEqual((res['outcome'], res['stopped_because']), ('partly_removed', 'REVIEW_STALE'))
        self.assertEqual(len(res['removed']), 1)
        self.assertEqual(len(self.st.catalog.timing.song('alpha').observations), 3)     # 3 - 1 removed + 1 new: the others were NOT removed
        self.st.recover()
        self.assertEqual(len(self.st.catalog.timing.song('alpha').observations), 3)     # recovery never performs unconfirmed removals

    def test_failure_before_the_commit_changes_nothing(self):
        from cue.store.errors import StoreError
        state = self.w.r.state()
        with mock.patch.object(self.st, 'reset', side_effect=StoreError('NOT_IDLE', 'busy')):
            self.w.remove([self.w.handles()['removal']['reset_handle']])
            tx = self.w.wait()
        self.assertEqual((tx['state'], tx['result']['metadata'], tx['result']['stopped_because']), ('failed', 'unchanged', 'NOT_IDLE'))
        self.assertEqual(self.w.r.state(), state)


if __name__ == '__main__':
    unittest.main()


class ApprovedRevisionRemoval(unittest.TestCase):
    """ADR 0046 / D-T6-1 through the real controller path: reviewed, separately confirmed, Full-backup-gated removal of ONE approved revision."""

    def setUp(self):
        self.w = Wired()
        self.addCleanup(self.w.close)
        self.r, self.st = self.w.r, self.w.r.store
        self.recs = []
        for n in range(3):
            self.recs.append(self.r.approved('alpha', n))
            for c in self.st.catalog.timing.song('alpha').candidates:
                self.st.discard('alpha', candidate_id=c.candidate_id, mode='management', authorised=True, idle=lambda: True,
                                expected_generation=self.st.catalog.generation)

    def backup_full(self):
        svc = self.w.l.service
        svc.synchronous = True
        try:
            plan, tx = self.w.l.backup('full', entity_ids=['alpha'])
        finally:
            svc.synchronous = False
        assert tx['state'] == 'succeeded', tx

    def handle(self, number):
        row = next(x for x in library_view(self.st.snapshot())['timing']['songs'] if x['song_id'] == 'alpha')
        return next(x for x in row['approved']['revisions'] if x['revision'] == number)['removal']

    def stages(self, ids, review=None):
        rv = review or self.w.review(ids)
        p = {'entity_ids': ids, 'review_id': rv['review']}
        r = self.w.c.send('storage.remove', p, expect=self.w.rev())
        seen = [r.reason]
        for _ in range(4):
            if r.reason == 'CONFIRMATION_REQUIRED':
                r = self.w.c.send('storage.remove', p, expect=self.w.rev(), confirmation=r.result['confirmation_token'])
            elif r.reason == 'BACKUP_ACKNOWLEDGEMENT_REQUIRED':
                r = self.w.c.send('storage.remove', p, expect=self.w.rev())
            else:
                break
            seen.append(r.reason)
        return r, seen, rv

    def test_without_a_verified_full_backup_the_revision_is_not_eligible_and_no_acknowledgement_changes_that(self):
        rem = self.handle(1)
        self.assertFalse(rem['eligible'])
        self.assertEqual(rem['reasons'], ['FULL_BACKUP_REQUIRED'])
        rv = self.w.review([rem['handle']])
        self.assertFalse(rv['executable'])
        self.assertEqual(list(rv['items'][0]['protected_by']), ['FULL_BACKUP_REQUIRED'])
        r, seen, _ = self.stages([rem['handle']], rv)
        self.assertEqual(r.outcome, 'rejected')
        self.assertEqual([x.index for x in self.st.catalog.timing.song('alpha').revisions], [1, 2, 3])
        self.backup_full_performance_only()

    def backup_full_performance_only(self):
        """A Performance backup is not enough: the song's unpinned revision is an editable obligation only a Full archive carries."""
        bid = self.r.publish(self.r.pin(self.recs[2]))
        svc = self.w.l.service
        svc.synchronous = True
        try:
            plan, tx = self.w.l.backup('performance', setlist_id='both', build_id=bid)
        finally:
            svc.synchronous = False
        self.assertEqual(tx['state'], 'succeeded')
        self.assertFalse(self.handle(1)['eligible'])
        self.assertEqual(self.handle(1)['reasons'], ['FULL_BACKUP_REQUIRED'])

    def test_the_full_lifecycle_review_two_confirmations_job_result_and_the_next_number(self):
        self.backup_full()
        rem = self.handle(1)
        self.assertTrue(rem['eligible'])
        self.assertFalse(rem['preselected'])
        r, seen, rv = self.stages([rem['handle']])
        self.assertEqual(r.outcome, 'in_progress')
        self.assertEqual(seen.count('CONFIRMATION_REQUIRED') + seen.count('BACKUP_ACKNOWLEDGEMENT_REQUIRED'), 3)   # two distinct stages were required
        it = rv['items'][0]
        self.assertTrue(it['removes_approved_knowledge'])
        self.assertEqual((it['revision'], it['candidate_dependencies'], list(it['build_dependencies'])), (1, 0, []))
        self.assertTrue(it['covered_by_verified_backup'])
        tx = self.w.wait()
        res = tx['result']
        self.assertEqual((tx['state'], res['outcome'], res['approved_revisions_removed'], res['physical']), ('succeeded', 'removed', 1, 'complete'))
        self.assertGreater(res['selection']['reclaimed_bytes'], 0)
        ts = self.st.catalog.timing.song('alpha')
        self.assertEqual([x.index for x in ts.revisions], [2, 3])                               # numbers kept, nothing renumbered
        self.assertEqual(ts.next_index, 4)
        self.assertEqual(self.st.verify(), [])
        # the freed slot admits a new revision with a NEW number
        self.assertEqual(self.r.approved('alpha', 9).index, 4)

    def test_the_sixteenth_revision_dead_end_is_resolved_by_a_reviewed_removal(self):
        from cue.domain import timing as T
        while len(self.st.catalog.timing.song('alpha').revisions) < T.MAX_REVISIONS_PER_SONG:
            self.recs.append(self.r.approved('alpha', len(self.recs)))
            for c in self.st.catalog.timing.song('alpha').candidates:
                self.st.discard('alpha', candidate_id=c.candidate_id, mode='management', authorised=True, idle=lambda: True,
                                expected_generation=self.st.catalog.generation)
        from cue.store.errors import StoreError
        with self.assertRaises(StoreError):
            self.r.approved('alpha', 99)
        self.backup_full()
        r, _, _ = self.stages([self.handle(1)['handle']])
        self.assertEqual(r.outcome, 'in_progress')
        self.assertEqual(self.w.wait()['state'], 'succeeded')
        self.assertEqual(self.r.approved('alpha', 98).index, T.MAX_REVISIONS_PER_SONG + 1)

    def test_current_pinned_and_changed_song_state_are_refused_and_a_stale_review_is_refused(self):
        self.backup_full()
        pinned = self.recs[1]
        self.r.publish(self.r.pin(pinned))
        self.backup_full()
        self.assertEqual(self.handle(3)['reasons'], ['CURRENT_APPROVED_REVISION'])
        self.assertIn('USED_BY_PUBLISHED_PERFORMANCE', self.handle(2)['reasons'])
        ok = self.handle(1)
        self.assertTrue(ok['eligible'])
        rv = self.w.review([ok['handle']])
        self.r.observe(5, song='alpha')                                                          # the song changes after the review: the receipt no longer covers it
        r, _, _ = self.stages([ok['handle']], rv)
        self.assertNotEqual(r.outcome, 'in_progress')
        self.assertEqual([x.index for x in self.st.catalog.timing.song('alpha').revisions], [1, 2, 3])
        self.assertFalse(self.handle(1)['eligible'])                                             # and nothing is eligible until a new verified Full backup exists

    def test_candidates_based_on_the_removed_revision_keep_their_provenance(self):
        base = self.recs[0]
        self.r.add_candidate(21, song='alpha', based_on=base.revision_id, based_digest=base.revision_digest)
        cand = self.st.catalog.timing.song('alpha').current_candidate
        self.backup_full()
        rem = self.handle(1)
        self.assertEqual(rem['candidate_dependencies'], 1)
        self.assertTrue(rem['eligible'])
        r, _, _ = self.stages([rem['handle']])
        self.assertEqual(self.w.wait()['state'], 'succeeded')
        ts = self.st.catalog.timing.song('alpha')
        self.assertEqual((ts.current_candidate.digest, ts.current_candidate.based_on), (cand.digest, base.revision_id))
        self.assertIsNotNone(ts.removed_marker(base.revision_id))

    def test_working_and_approved_selections_are_never_mixed_in_one_review(self):
        self.r.observe(1, song='alpha')
        self.backup_full()
        work = self.w.handles()['removal']['reset_handle']
        rv = self.w.c.send('inspect.storage_review', {'disposition': 'remove', 'entity_ids': [work, self.handle(1)['handle']]})
        self.assertEqual(rv.outcome, 'rejected')

    def test_a_removal_interrupted_between_two_revisions_reports_the_exact_prefix_and_never_continues_unconfirmed(self):
        self.recs.append(self.r.approved('alpha', 3))
        self.backup_full()
        hs = [self.handle(1)['handle'], self.handle(2)['handle']]
        rv = self.w.review(hs)
        real = self.st.remove_revision
        calls = []

        def spoil(*a, **kw):
            out = real(*a, **kw)
            calls.append(1)
            if len(calls) == 1:                                                                   # the song changes after the first removal
                self.r.observe(8, song='alpha')
            return out
        with mock.patch.object(self.st, 'remove_revision', spoil):
            self.stages(hs, rv)
            tx = self.w.wait()
        res = tx['result']
        self.assertEqual((res['outcome'], res['stopped_because'], res['approved_revisions_removed']), ('partly_removed', 'REVIEW_STALE', 1))
        self.assertEqual(len(res['removed']), 1)
        self.assertEqual(len(self.st.catalog.timing.song('alpha').revisions), 3)                 # 4 - 1: the second was NOT removed
        self.st.recover()
        self.assertEqual(len(self.st.catalog.timing.song('alpha').revisions), 3)                 # recovery never performs an unconfirmed removal
