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
