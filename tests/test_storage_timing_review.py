"""V4T T6: the reviewed, confirmed removal of WORKING timing data (`cue.storage.timing_review`, the storage job `BackupService.start_timing_removal`) over a real temporary
store: explicit selection, authoritative review, revalidation at commit, actual results. Software evidence only."""
import os
import unittest
from dataclasses import replace
from unittest import mock

from types import SimpleNamespace

from cue.backup.service import BackupService, ServiceError
from cue.controller.storage_capability import StorageProvider
from cue.storage import review as R
from cue.store import errors as E
from cue.store import view as V
from cue.store.errors import StoreError
from tests.pinrig import PinRig
from tests.timingarchiverig import ArchRig


class WorkingTimingExecutor:
    """Test adapter over the PRODUCTION storage job (synchronous mode: the job body runs in the caller): maps its transaction result to
    (outcome, reason, result). The controller-path tests (test_storage_timing_controller) drive the real asynchronous path."""

    def __init__(self, store, inventory_of=None, idle=lambda: True):
        self.svc = BackupService(store, store.shared, None, idle=idle, synchronous=True)

    def execute(self, op, entity_ids, review_id):
        try:
            self.svc.start_timing_removal(entity_ids, review_id)
        except ServiceError as e:
            return SimpleNamespace(outcome='rejected', reason=e.code, result=None)
        tx = self.svc.status()['transaction']
        r = dict(tx['result'])
        r.update(r['selection'])
        if r['metadata'] == 'unchanged':
            return SimpleNamespace(outcome='rejected', reason=r['stopped_because'], result=r)
        return SimpleNamespace(outcome='accepted', reason=None, result=r)


def inv_of(r):
    return V.inventory_from_snapshot(r.store.snapshot())


class Base(unittest.TestCase):
    def setUp(self):
        self.r = PinRig()
        self.addCleanup(self.r.cleanup)
        self.ex = WorkingTimingExecutor(self.r.store, V.inventory_from_snapshot)

    @property
    def st(self):
        return self.r.store

    def inv(self):
        return inv_of(self.r)

    def handles(self, song='alpha'):
        ws = self.inv().working_song(song)
        return ws, [i.handle for i in ws.items]

    def review(self, ids):
        p = R.plan(self.inv(), R.REMOVE, ids)
        return p

    def run_it(self, ids, review=None):
        p = review or self.review(ids)
        return self.ex.execute(R.REMOVE, ids, p.review_id)

    def on_disk(self, d):
        return os.path.exists(os.path.join(self.r.root, 'objects', d))


class Selection(Base):
    def test_nothing_is_preselected_and_a_review_removes_nothing(self):
        self.r.observe(1, song='alpha')
        before = self.r.state()
        ws, hs = self.handles()
        p = self.review(hs[:1])
        v = p.view()
        self.assertEqual((v['preselected'], v['default_action']), ([], None))
        self.assertEqual(self.r.state(), before)

    def test_unknown_duplicate_empty_and_mixed_selections_are_invalid(self):
        self.r.observe(1, song='alpha')
        ws, hs = self.handles()
        for bad in ([], ['tw-' + '0' * 24], [hs[0], hs[0]], [hs[0], 'beta'], [hs[0], ws.reset_handle]):
            self.assertIsNone(R.plan(self.inv(), R.REMOVE, bad), bad)
        self.assertIsNone(R.plan(self.inv(), R.ARCHIVE, hs))                               # working data is never archived by this path
        self.assertEqual(R.revalidate(self.inv(), R.REMOVE, ['tw-' + '0' * 24], 'x'), R.SELECTION_INVALID)

    def test_an_approved_revision_cannot_be_selected_by_any_identifier(self):
        rec = self.r.approved('alpha', 0)
        for ident in (rec.revision_id, rec.revision_digest, f'tw-{rec.revision_id[:24]}'):
            self.assertIsNone(R.plan(self.inv(), R.REMOVE, [ident]))

    def test_a_review_explains_what_goes_what_stays_and_the_backup_state(self):
        for n in range(2):
            self.r.observe(n, song='alpha')
        self.r.approved('alpha', 3)
        ws, hs = self.handles()
        it = self.review([ws.reset_handle]).view()['items'][0]
        self.assertEqual(it['kind'], 'timing_reset')
        self.assertTrue(any('rehearsal observation' in x for x in it['removes']))
        self.assertTrue(any('approved timing revision' in x and 'none is removed' in x for x in it['remains']))
        self.assertTrue(any('published performances' in x for x in it['remains']))
        self.assertEqual((it['recovery'], it['covered_by_verified_backup']), ('missing', False))
        self.assertTrue(it['ack_required'])
        self.assertTrue(it['frees_storage'])


class Individual(Base):
    def test_one_observation_frees_exactly_its_own_bytes(self):
        self.r.observe(1, song='alpha')
        self.r.observe(2, song='alpha')
        ws, hs = self.handles()
        p = self.review([hs[0]])
        o = self.st.snapshot().timing.song('alpha').observations[0]
        self.assertEqual(p.items[0].reclaimable_bytes, self.st.snapshot().objects[o.digest].size)
        res = self.run_it([hs[0]], p)
        self.assertEqual(res.outcome, "accepted", res)
        self.assertEqual(res.result['estimated_bytes'], p.freed_bytes)
        self.assertGreaterEqual(res.result['reclaimed_bytes'], p.freed_bytes)                 # allocated blocks: the ACTUAL figure, reported as such
        self.assertEqual((res.result['documents_removed'], res.result['physical']), (1, 'complete'))
        self.assertEqual(len(self.st.catalog.timing.song('alpha').observations), 1)
        self.assertFalse(self.on_disk(o.digest))

    def test_the_current_candidate_clears_its_association_and_never_promotes_an_older_one(self):
        self.r.add_candidate(1, song='alpha')
        self.r.add_candidate(2, song='alpha')
        ws, hs = self.handles()
        cur = [i for i in ws.items if i.current]
        self.assertEqual(len(cur), 1)
        p = self.review([cur[0].handle])
        self.assertTrue(p.items[0].view()['clears_working_association'])
        self.assertEqual(self.run_it([cur[0].handle], p).outcome, 'accepted')
        ts = self.st.catalog.timing.song('alpha')
        self.assertEqual((len(ts.candidates), ts.current, dict(ts.working)), (1, None, {}))

    def test_a_non_current_candidate_leaves_the_association(self):
        self.r.add_candidate(1, song='alpha')
        self.r.add_candidate(2, song='alpha')
        ws, hs = self.handles()
        old = [i for i in ws.items if i.kind == 'candidate' and not i.current][0]
        p = self.review([old.handle])
        self.assertFalse(p.items[0].view()['clears_working_association'])
        self.run_it([old.handle], p)
        self.assertIsNotNone(self.st.catalog.timing.song('alpha').current)

    def test_several_records_of_different_songs_in_one_review(self):
        self.r.observe(1, song='alpha')
        self.r.observe(2, song='beta')
        a, b = self.handles('alpha')[1][0], self.handles('beta')[1][0]
        p = self.review([a, b])
        res = self.run_it([a, b], p)
        self.assertEqual(res.outcome, 'accepted')
        self.assertEqual(sorted(res.result['removed']), sorted([a, b]))
        self.assertEqual(res.result['documents_removed'], 2)
        self.assertGreaterEqual(res.result['reclaimed_bytes'], p.freed_bytes)


class Reset(Base):
    def setUp(self):
        super().setUp()
        for n in range(3):
            self.r.observe(n, song='alpha')
        self.r.add_candidate(1, song='alpha')
        self.rec = self.r.approved('alpha', 5)
        self.r.observe(8, song='alpha')
        self.r.add_candidate(9, song='alpha')
        self.bid = self.r.publish(self.r.pin(self.rec))
        self.r.publish()                                                                     # and a second retained build without timing

    def test_a_reset_removes_only_working_data_and_nothing_else(self):
        ws, _ = self.handles()
        before_build = self.r.build_bytes(self.bid)
        before_audio = {a.asset_id: a.digest.value for a in self.st.catalog.library.assets}
        revs = self.st.catalog.timing.song('alpha').revisions
        builds = [b.build_id for b in self.st.catalog.builds]
        p = self.review([ws.reset_handle])
        res = self.run_it([ws.reset_handle], p)
        self.assertEqual(res.outcome, "accepted", res)
        ts = self.st.catalog.timing.song('alpha')
        self.assertEqual((ts.observations, ts.candidates, ts.current, dict(ts.working)), ((), (), None, {}))
        self.assertEqual(ts.revisions, revs)                                                 # approved knowledge is untouched, lineage included
        self.assertEqual(self.r.build_bytes(self.bid), before_build)
        self.assertEqual([b.build_id for b in self.st.catalog.builds], builds)
        self.assertEqual({a.asset_id: a.digest.value for a in self.st.catalog.library.assets}, before_audio)
        for d in (self.rec.revision_digest, self.rec.profile_digest):
            self.assertTrue(self.on_disk(d))
        self.assertEqual((res.result['approved_revisions_removed'], res.result['performances_changed']), (0, 0))
        self.assertEqual(res.result['documents_removed'], len(ws.items))
        self.assertGreaterEqual(res.result['reclaimed_bytes'], p.freed_bytes)                 # the actual figure is its own number, never the estimate

    def test_the_other_song_and_the_store_format_are_untouched(self):
        self.r.observe(4, song='beta')
        other = self.st.catalog.timing.song('beta')
        ws, _ = self.handles()
        self.run_it([ws.reset_handle])
        self.assertEqual(self.st.catalog.timing.song('beta'), other)
        self.assertIsNotNone(self.st.catalog.timing)

    def test_reset_of_a_song_with_no_working_data_has_no_handle(self):
        self.assertIsNone(self.inv().working_song('beta'))

    def test_a_second_run_of_the_same_review_does_nothing(self):
        ws, _ = self.handles()
        p = self.review([ws.reset_handle])
        self.run_it([ws.reset_handle], p)
        state = self.r.state()
        again = self.ex.execute(R.REMOVE, [ws.reset_handle], p.review_id)
        self.assertEqual(again.outcome, 'rejected')
        self.assertEqual(self.r.state(), state)


class Staleness(Base):
    def setUp(self):
        super().setUp()
        self.r.observe(1, song='alpha')
        self.r.observe(2, song='alpha')
        self.ws, self.hs = self.handles()
        self.p = self.review([self.ws.reset_handle])

    def check_stale(self):
        why = R.revalidate(self.inv(), R.REMOVE, [self.ws.reset_handle] if self.inv().working_song('alpha') else [], self.p.review_id, True)
        return why

    def execute_old(self, ids=None):
        return self.ex.execute(R.REMOVE, ids or [self.ws.reset_handle], self.p.review_id)

    def test_a_new_observation_after_review_makes_it_stale_and_nothing_is_removed(self):
        self.r.observe(3, song='alpha')
        state = self.r.state()
        res = self.execute_old()
        self.assertEqual((res.outcome, res.reason), ('rejected', 'REVIEW_STALE'))
        self.assertEqual(self.r.state(), state)

    def test_a_new_pinned_build_after_review_makes_it_stale(self):
        rec = self.r.approved('alpha', 6)
        self.p = self.review([self.ws.reset_handle])
        self.r.publish(self.r.pin(rec))
        res = self.execute_old()
        self.assertEqual((res.outcome, res.reason), ('rejected', 'REVIEW_STALE'))

    def test_a_changed_backup_coverage_after_review_makes_it_stale(self):
        a = ArchRig()
        self.addCleanup(a.cleanup)
        a.t.observe(1, song='alpha')
        ex = WorkingTimingExecutor(a.t.store, V.inventory_from_snapshot)
        ids = [V.inventory_from_snapshot(a.t.store.snapshot()).working_song('alpha').reset_handle]
        p = R.plan(V.inventory_from_snapshot(a.t.store.snapshot()), R.REMOVE, ids)
        self.assertTrue(p.requires_acknowledgement)
        a.export('full', entity_ids=['alpha'])                                                # coverage changes without any store commit
        res = ex.execute(R.REMOVE, ids, p.review_id)
        self.assertEqual((res.outcome, res.reason), ('rejected', 'REVIEW_STALE'))
        self.assertEqual(len(a.t.store.catalog.timing.song('alpha').observations), 1)
        fresh = R.plan(V.inventory_from_snapshot(a.t.store.snapshot()), R.REMOVE, ids)
        self.assertFalse(fresh.requires_acknowledgement)                                      # a NEW review is needed; it was not silently refreshed
        self.assertEqual(fresh.items[0].view()['covered_by_verified_backup'], True)
        self.assertEqual(ex.execute(R.REMOVE, ids, fresh.review_id).outcome, 'accepted')

    def test_a_different_review_id_is_refused(self):
        res = self.ex.execute(R.REMOVE, [self.ws.reset_handle], 'f' * 32)
        self.assertEqual((res.outcome, res.reason), ('rejected', 'REVIEW_STALE'))

    def test_store_generation_is_fenced_at_the_mutation(self):
        real = self.st.reset

        def raced(*a, **kw):
            self.r.observe(5, song='beta')                                                     # a concurrent commit between review and mutation
            return real(*a, **kw)
        with mock.patch.object(self.st, 'reset', raced):
            res = self.execute_old()
        self.assertEqual((res.outcome, res.reason), ('rejected', 'REVIEW_STALE'))
        self.assertEqual(len(self.st.catalog.timing.song('alpha').observations), 2)


class Protection(Base):
    def test_a_pending_transaction_protects_and_no_acknowledgement_overrides_it(self):
        self.r.observe(1, song='alpha')
        inv = self.inv()
        w = inv.working_song('alpha')
        inv = replace(inv, working=(replace(w, in_use=True),))
        p = R.plan(inv, R.REMOVE, [w.reset_handle])
        self.assertFalse(p.executable)
        self.assertEqual(p.items[0].protected_by, ('currently_in_use',))
        self.assertEqual(p.freed_bytes, 0)
        self.assertEqual(R.revalidate(inv, R.REMOVE, [w.reset_handle], p.review_id, acknowledged=True), R.ASSET_REFERENCED)

    def test_content_kept_by_a_retained_build_or_an_approved_revision_stays_and_is_not_promised(self):
        self.r.observe(1, song='alpha')
        inv = self.inv()
        w = inv.working_song('alpha')
        d = w.items[0].digest
        kept = replace(inv, timing_roots={**inv.timing_roots, d: inv.timing_roots[d] + ('build:abc',)})
        it = R.plan(kept, R.REMOVE, [w.reset_handle]).items[0]
        self.assertEqual((it.reclaimable_bytes, it.protected_bytes), (0, kept.assets[d].size))
        self.assertFalse(it.view()['frees_storage'])

    def test_content_shared_by_a_second_song_is_freed_only_when_both_are_selected(self):
        self.r.observe(1, song='alpha')
        self.r.observe(2, song='beta')
        inv = self.inv()
        a, b = inv.working_song('alpha'), inv.working_song('beta')
        d = a.items[0].digest
        # synthetic: beta's record holds the same document (identical bytes under two songs)
        shared_b = replace(b, items=(replace(b.items[0], digest=d),))
        roots = {**inv.timing_roots, d: (a.items[0].own_root, shared_b.items[0].own_root)}
        inv2 = replace(inv, working=(a, shared_b), timing_roots=roots)
        one = R.plan(inv2, R.REMOVE, [a.reset_handle])
        self.assertEqual((one.freed_bytes, one.items[0].reclaimable_bytes, one.items[0].shared_bytes), (0, 0, inv.assets[d].size))
        both = R.plan(inv2, R.REMOVE, [a.reset_handle, shared_b.reset_handle])
        self.assertEqual(both.freed_bytes, inv.assets[d].size)                                   # counted once, never twice

    def test_a_document_with_no_known_roots_is_never_offered(self):
        self.r.observe(1, song='alpha')
        inv = self.inv()
        w = inv.working_song('alpha')
        none = replace(inv, timing_roots={})
        self.assertEqual(R.plan(none, R.REMOVE, [w.reset_handle]).items[0].reclaimable_bytes, 0)

    def test_uncertain_retention_offers_no_review_at_all(self):
        self.r.observe(1, song='alpha')
        from cue.store.errors import Problem
        bad = replace(self.st.snapshot(), problems=(Problem(E.CATALOG_CORRUPT, 'x'),))
        self.assertIsNone(V.inventory_from_snapshot(bad))
        with mock.patch.object(self.st, 'snapshot', return_value=bad):
            res = self.ex.execute(R.REMOVE, ['tw-' + '0' * 24], 'x')
        self.assertEqual((res.outcome, res.reason), ('rejected', 'STORAGE_RECOVERY_REQUIRED'))

    def test_every_pinned_revision_and_both_documents_survive_the_removal_and_collection(self):
        recs = [self.r.approved('alpha', n) for n in range(3)]
        self.r.observe(9, song='alpha')
        for rec in recs[:2]:
            self.r.publish(self.r.pin(rec))
        ws, _ = self.handles()
        self.run_it([ws.reset_handle])
        for rec in recs:
            for d in (rec.revision_digest, rec.profile_digest):
                self.assertTrue(self.on_disk(d))
        self.assertEqual(len(self.st.catalog.timing.song('alpha').revisions), 3)


class Authority(Base):
    def test_not_idle_refuses_and_changes_nothing(self):
        self.r.observe(1, song='alpha')
        ex = WorkingTimingExecutor(self.st, V.inventory_from_snapshot, idle=lambda: False)
        ws, _ = self.handles()
        p = self.review([ws.reset_handle])
        state = self.r.state()
        res = ex.execute(R.REMOVE, [ws.reset_handle], p.review_id)
        self.assertEqual((res.outcome, res.reason), ('rejected', 'NOT_IDLE'))
        self.assertEqual(self.r.state(), state)

    def test_the_provider_routes_timing_handles_and_still_serves_the_review(self):
        self.r.observe(1, song='alpha')
        from cue.store.view import storage_view
        view = storage_view(self.st, self.r.shared if hasattr(self.r, 'shared') else self.st.shared)
        prov = StorageProvider(view, backup=self.ex.svc)
        self.assertTrue(prov.available('reclaim_remove'))
        ws, _ = self.handles()
        review = prov.view.review(R.REMOVE, [ws.reset_handle])
        self.assertTrue(review['executable'])
        self.assertTrue(review['requires_backup_acknowledgement'])
        self.assertEqual(prov.confirmation_stages('storage.remove', {'entity_ids': [ws.reset_handle]}), 2)
        text = prov.consequences('storage.remove', {'entity_ids': [ws.reset_handle]})
        self.assertIn('Approved timing revisions', text)
        done = prov.handle('storage.remove', {'entity_ids': [ws.reset_handle], 'review_id': review['review']})
        self.assertEqual(done.outcome, 'accepted', done)
        self.assertEqual(self.st.catalog.timing.song('alpha').observations, ())


class Failure(Base):
    def test_a_failure_part_way_reports_the_exact_prefix_and_the_rest_is_intact(self):
        for n in range(3):
            self.r.observe(n, song='alpha')
        ws, hs = self.handles()
        p = self.review(hs[:3])
        real = self.st.discard
        calls = []

        def flaky(*a, **kw):
            calls.append(1)
            if len(calls) == 2:
                raise StoreError(E.NOT_IDLE, 'not idle')
            return real(*a, **kw)
        with mock.patch.object(self.st, 'discard', flaky):
            res = self.ex.execute(R.REMOVE, hs[:3], p.review_id)
        self.assertEqual(res.outcome, 'accepted')
        self.assertEqual(res.result['metadata'], 'partly_committed')
        self.assertEqual(len(res.result['removed']), 1)
        self.assertEqual(len(res.result['not_removed']), 2)
        self.assertEqual(len(self.st.catalog.timing.song('alpha').observations), 2)
        # a new review of the remainder is still honest and executable
        _, rest = self.handles()
        self.assertEqual(len(rest), 2)
        self.assertTrue(self.review(rest).executable)

    def test_a_failure_before_any_change_is_a_plain_refusal(self):
        self.r.observe(1, song='alpha')
        ws, hs = self.handles()
        p = self.review(hs)
        state = self.r.state()
        with mock.patch.object(self.st, 'discard', side_effect=StoreError(E.NOT_IDLE, 'busy')):
            res = self.ex.execute(R.REMOVE, hs, p.review_id)
        self.assertEqual((res.outcome, res.reason), ('rejected', 'NOT_IDLE'))
        self.assertEqual(self.r.state(), state)

    def test_a_refused_collection_is_reported_as_pending_not_as_freed(self):
        self.r.observe(1, song='alpha')
        ws, hs = self.handles()
        p = self.review(hs)
        with mock.patch.object(self.st, 'recover', side_effect=OSError('disk')):
            res = self.ex.execute(R.REMOVE, hs, p.review_id)
        self.assertEqual(res.outcome, 'accepted')
        self.assertEqual(res.result['metadata'], 'committed')
        self.assertEqual(res.result['physical'], 'pending')
        self.assertEqual(res.result['reclaimed_bytes'], 0)                                        # never the estimate
        self.assertGreater(res.result['estimated_bytes'], 0)


class AutomaticMaintenanceNeverRemovesRootedKnowledge(Base):
    def test_recovery_and_collection_keep_every_retained_record_and_document(self):
        for n in range(3):
            self.r.observe(n, song='alpha')
        rec = self.r.approved('alpha', 5)
        self.r.publish(self.r.pin(rec))
        before = {d: self.on_disk(d) for d in self.st.references()}
        self.assertTrue(all(before.values()))
        self.st.recover()
        self.st.collect()
        after = self.st.snapshot().timing.song('alpha')
        self.assertEqual((len(after.observations), len(after.candidates), len(after.revisions)), (3, 1, 1))
        self.assertTrue(all(self.on_disk(d) for d in before))


if __name__ == '__main__':
    unittest.main()
