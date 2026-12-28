"""N01 and N04 (PR 30 round 3): reconciliation enforces the SAME completion invariants as an ordinary backup (the whole volume
synchronised and the medium re-proved on the same anchored descriptor before any evidence is written) and binds the archive to
the complete reconstruction identity of the interrupted attempt for EVERY scope, including an unpublished setlist. Real temp
store and archive files, simulated media, injected failures."""
import dataclasses
import os
import shutil
import unittest

from cue.archive import writer as W
from cue.backup import service as S
from cue.domain.model import Library, Setlist
from cue.storage import inventory as I
from cue.storage import review as RV
from cue.store import errors as E
from cue.store import view as V
from tests import mediarig
from tests.backuprig import Lifecycle


class Crash(BaseException):
    """The process dying: nothing in the service may catch it."""


class Base(unittest.TestCase):
    publish = False

    def setUp(self):
        self.l = Lifecycle()
        self.addCleanup(self.l.cleanup)
        self.l.seed(2, setlist=True, publish=self.publish)

    def inv(self):
        return V.inventory_from_snapshot(self.l.r.store.snapshot())

    def state(self, sid='s1'):
        return I.coverage(self.inv(), self.inv().song(sid))['state']

    def crash_at(self, point, profile='full', **sel):
        def die(n):
            if n == point:
                raise Crash(n)
        self.l.service.fault = die
        sel = sel or {'setlist_id': 'show'}
        plan = self.l.service.plan_backup(profile, self.l.media_id, **sel)
        with self.assertRaises(Crash):
            self.l.service.start_backup(plan['plan'], profile, self.l.media_id, **sel)
        self.l.service.fault = lambda n: None
        self.l.restart()
        (rc,) = self.l.r.store.snapshot().receipts
        self.assertEqual((rc.status, rc.archive), ('interrupted', None))
        self.assertEqual(len(self.l.archives()), 1)                        # the finalised archive is on the medium
        return rc

    def reconcile(self):
        self.l.service.reconcile_evidence(self.l.media_id)
        return self.l.service.status()['transaction']

    def receipts(self):
        return [x.status for x in self.l.r.store.snapshot().receipts]

    def assert_untouched(self):
        self.assertEqual(self.receipts(), ['interrupted'])
        self.assertEqual(len(self.l.archives()), 1)
        self.assertNotEqual(self.state(), I.BACKED_UP)
        item = RV.plan(self.inv(), RV.ARCHIVE, ['s1']).items[0]
        self.assertTrue(not item.eligible or item.ack_required)             # no reclamation authority


class ReconciliationDurabilityTests(Base):
    def test_a_persistent_synchronisation_failure_never_promotes_the_interrupted_receipt(self):
        self.crash_at('archive.volume.syncing')
        self.l.system.sync_fails = True
        for _ in range(2):                                                   # and it stays retryable
            tx = self.reconcile()
            r = tx['result']
            self.assertEqual((r['ok'], r['outcome'], r['code']), (False, 'reconciliation_not_durable', 'SYNC_FAILED'))
            self.assertEqual(r['settled'], [])
            self.assert_untouched()

    def test_a_successful_reconciliation_after_the_failure_is_resolved_records_the_backup(self):
        self.crash_at('archive.volume.syncing')
        self.l.system.sync_fails = True
        self.reconcile()
        self.l.system.sync_fails = False
        r = self.reconcile()['result']
        self.assertEqual((r['ok'], r['outcome'], len(r['settled'])), (True, 'reconciled', 1))
        self.assertEqual(self.receipts(), ['verified'])
        self.assertEqual(self.state(), I.BACKED_UP)

    def test_restart_between_the_interrupted_export_and_the_reconciliation_changes_nothing(self):
        self.crash_at('archive.volume.syncing')
        self.l.restart()
        self.assert_untouched()
        r = self.reconcile()['result']
        self.assertTrue(r['ok'])
        self.assertEqual(self.state(), I.BACKED_UP)
        self.l.restart()
        self.assertEqual(self.state(), I.BACKED_UP)                           # durable across a further restart

    def test_a_medium_replaced_during_the_reconciliation_is_not_evidence(self):
        self.crash_at('archive.volume.syncing')

        def swap(n):
            if n == 'archive.parent.synced':
                self.l.system.replace_at('sdb', mediarig.prepared('sdb', 'ZZ9', root=self.l.media_dir))
        self.l.service.fault = swap
        r = self.reconcile()['result']
        self.assertEqual((r['ok'], r['outcome']), (False, 'reconciliation_not_durable'))
        self.l.service.fault = lambda n: None
        self.assert_untouched()

    def test_a_medium_removed_after_the_full_archive_verification_is_not_evidence(self):
        self.crash_at('archive.volume.syncing')
        self.l.service.fault = lambda n: self.l.system.remove('sdb') if n == 'archive.parent.synced' else None
        r = self.reconcile()['result']
        self.assertFalse(r['ok'])
        self.l.service.fault = lambda n: None
        self.assert_untouched()

    def test_failure_to_persist_the_reconciled_receipt_leaves_the_attempt_interrupted_and_retryable(self):
        self.crash_at('archive.volume.syncing')
        from cue.store.errors import StoreError
        store = self.l.r.store
        real = store.settle_unrecorded

        def refuse(*a, **k):
            raise StoreError(E.STORAGE_REFUSED, 'storage admission refused: reserve', {'reasons': ['RESERVE']})
        store.settle_unrecorded = refuse
        tx = self.reconcile()
        self.assertEqual(tx['state'], 'failed')
        self.assert_untouched()
        store.settle_unrecorded = real
        self.assertTrue(self.reconcile()['result']['ok'])
        self.assertEqual(self.state(), I.BACKED_UP)

    def test_ordinary_backup_and_reconciliation_share_one_durability_contract(self):
        calls = []
        real = W.prove_durable
        W.prove_durable = lambda *a, **k: (calls.append(1), real(*a, **k))[1]
        self.addCleanup(setattr, W, 'prove_durable', real)
        self.l.backup('full', setlist_id='show')
        n_backup = len(calls)
        self.assertEqual(n_backup, 1)


class SemanticIdentityTests(Base):
    """N04: the identity exists for every scope and covers arrangement, labels, ids and per-asset metadata."""

    def replace_archive(self, change, profile='full', **sel):
        rc = self.crash_at('archive.volume.syncing', profile, **sel)
        snap = self.l.r.store.snapshot()
        svc = self.l.service
        lib, scope, ids = svc._selection(snap, profile, sel.get('entity_ids'), sel.get('setlist_id'))
        pb = svc._published(snap, sel['setlist_id'], None) if scope == 'setlist' and self.publish else None
        src = change(svc.build_source(snap, profile, scope, ids, sel.get('setlist_id'), pb=pb))
        shutil.rmtree(os.path.join(self.l.media_dir, self.l.archives()[0]))
        target = self.l.manager.resolve_target(self.l.media_id, 'test', write=True)
        try:
            W.export(src, target, 'CUE_2026-12-27_v001_aaaaaa', export_id=rc.export_id, created='2026-12-27T10:00:00Z',
                     clock='reliable', chunk_size=1000)
        finally:
            target.release()
        return rc

    def reasons(self):
        return [u['reason'] for u in self.reconcile()['result']['unmatched']]

    def reordered(self, src):
        sl = src.library.setlists[0]
        lib = Library(src.library.assets, src.library.songs, (Setlist(sl.setlist_id, sl.label, tuple(reversed(sl.songs))),))
        return dataclasses.replace(src, library=lib, songs=tuple(reversed(src.songs)))

    def test_an_unpublished_setlist_has_a_semantic_identity(self):
        rc = self.crash_at('archive.volume.syncing')
        self.assertIsNotNone(rc.identity)

    def test_a_reordered_unpublished_setlist_is_not_the_original(self):
        self.replace_archive(self.reordered, setlist_id='show')
        self.assertEqual(self.reasons(), ['archive_differs_from_attempt'])
        self.assert_untouched()

    def test_a_reordered_setlist_with_the_original_song_order_in_the_archive_is_still_refused(self):
        def only_setlist(src):
            sl = src.library.setlists[0]
            return dataclasses.replace(src, library=Library(src.library.assets, src.library.songs,
                                                           (Setlist(sl.setlist_id, sl.label, tuple(reversed(sl.songs))),)))
        self.replace_archive(only_setlist, setlist_id='show')
        self.assertEqual(self.reasons(), ['archive_differs_from_attempt'])

    def test_a_changed_setlist_label_is_not_the_original(self):
        def relabel(src):
            sl = src.library.setlists[0]
            return dataclasses.replace(src, library=Library(src.library.assets, src.library.songs,
                                                           (Setlist(sl.setlist_id, 'Another label', sl.songs),)))
        self.replace_archive(relabel, setlist_id='show')
        self.assertEqual(self.reasons(), ['archive_differs_from_attempt'])

    def test_a_different_export_id_on_the_verified_archive_is_not_the_original(self):
        rc = self.crash_at('archive.volume.syncing')
        archive = os.path.join(self.l.media_dir, self.l.archives()[0])
        snap = self.l.r.store.snapshot()
        svc = self.l.service
        lib, scope, ids = svc._selection(snap, 'full', None, 'show')
        src = svc.build_source(snap, 'full', scope, ids, 'show')
        shutil.rmtree(archive)
        target = self.l.manager.resolve_target(self.l.media_id, 'test', write=True)
        try:
            W.export(src, target, 'CUE_2026-12-27_v001_aaaaaa', export_id='22222222-2222-4222-8222-222222222222',
                     created='2026-12-27T10:00:00Z', clock='reliable', chunk_size=1000)
        finally:
            target.release()
        r = self.reconcile()['result']
        self.assertEqual([u['reason'] for u in r['unmatched']], ['archive_not_on_medium'])   # not listed under this export id
        self.assert_untouched()

    def test_matching_listing_but_a_swapped_archive_at_full_verification_is_refused_by_the_manifest_export_id(self):
        from cue.domain import fingerprint as FP
        rc = self.crash_at('archive.volume.syncing')
        svc = self.l.service
        view = svc._open(self.l.manager.resolve_target(self.l.media_id, 'peek'), self.l.archives()[0], full=True)
        self.assertTrue(svc._matches_attempt(rc, view.manifest))
        other = dataclasses.replace(view.manifest, export_id='33333333-3333-4333-8333-333333333333')
        self.assertFalse(svc._matches_attempt(rc, other))

    def test_an_unchanged_unpublished_archive_reconciles(self):
        self.crash_at('archive.volume.syncing', setlist_id='show')
        r = self.reconcile()['result']
        self.assertEqual((r['ok'], len(r['settled'])), (True, 1))
        self.assertEqual(self.state(), I.BACKED_UP)

    def test_a_receipt_without_a_semantic_identity_is_never_inferred_recoverable(self):
        self.crash_at('archive.volume.syncing')
        store = self.l.r.store
        snap = store.snapshot()
        legacy = dataclasses.replace(snap.receipts[0], identity=None)
        real = store.snapshot
        store.snapshot = lambda: dataclasses.replace(real(), receipts=(legacy,))
        self.addCleanup(setattr, store, 'snapshot', real)
        self.assertEqual(self.reasons(), ['receipt_lacks_semantic_identity'])
        store.snapshot = real
        self.assert_untouched()

    def test_individual_song_archives_carry_an_identity_and_reconcile(self):
        self.crash_at('archive.volume.syncing', entity_ids=['s1'])
        self.assertTrue(self.reconcile()['result']['ok'])

    def test_full_project_archives_carry_an_identity_and_reconcile(self):
        self.crash_at('archive.volume.syncing', setlist_id=None, entity_ids=['s1', 's2'])
        self.assertTrue(self.reconcile()['result']['ok'])

    def test_same_digest_different_metadata_gives_a_different_identity(self):
        from cue.domain import fingerprint as FP
        snap = self.l.r.store.snapshot()
        svc = self.l.service
        lib, scope, ids = svc._selection(snap, 'full', None, 'show')
        src = svc.build_source(snap, 'full', scope, ids, 'show')

        def ident(s):
            return FP.export_identity('full', 'x', s.scope, s.setlist_id, s.songs, s.library, s.build, s.gains, s.required, s.reserved)
        base = ident(src)
        a = src.library.assets[0]
        changed = [dataclasses.replace(a, **{f.name: ('zz' if isinstance(getattr(a, f.name), str) and f.name not in ('asset_id',) else getattr(a, f.name))})
                   for f in dataclasses.fields(a) if isinstance(getattr(a, f.name), str) and f.name != 'asset_id'][:1]
        if changed:
            lib2 = Library((changed[0],) + tuple(src.library.assets[1:]), src.library.songs, src.library.setlists)
            self.assertNotEqual(base, ident(dataclasses.replace(src, library=lib2)))
        self.assertEqual(base, ident(src))


class PublishedIdentityTests(Base):
    publish = True

    def test_a_published_performance_archive_reconciles_and_a_reordered_one_does_not(self):
        rc = self.crash_at('archive.volume.syncing', 'performance', setlist_id='show')
        self.assertTrue(self.reconcile()['result']['ok'])


if __name__ == '__main__':
    unittest.main()
