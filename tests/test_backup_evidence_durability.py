"""R05 (PR 30 round 2): failed or uncertain evidence never authorises removal. A verified archive is external data; only
durably committed local evidence supports a removal offer or coverage. Reconciliation distinguishes the two and binds the
archive to the COMPLETE approved performance of the interrupted attempt (build identity, pinned gains, policy, required and
reserved capabilities), and the medium is synchronised and re-proved BEFORE any evidence is written. Simulation only."""
import dataclasses
import errno
import os
import shutil
import unittest

from cue.archive import writer as W
from cue.backup import service as S
from cue.storage import inventory as I
from cue.storage import review as RV
from cue.store import errors as E
from cue.store import view as V
from tests.backuprig import Lifecycle
from tests.storerig import Hook


class EvidenceBase(unittest.TestCase):
    def setUp(self):
        self.l = Lifecycle()
        self.addCleanup(self.l.cleanup)
        self.l.seed(2, setlist=True)
        self.store = self.l.r.store
        self.hook = Hook()
        self.store.fault = self.hook

    def inv(self):
        return V.inventory_from_snapshot(self.l.r.store.snapshot())

    def assert_no_removal_authority(self, sid='s1'):
        cov = I.coverage(self.inv(), self.inv().song(sid))
        self.assertEqual(cov['state'], I.NOT_BACKED_UP)
        plan = RV.plan(self.inv(), RV.ARCHIVE, [sid])
        item = plan.items[0]
        self.assertTrue(not item.eligible or item.ack_required)           # refused outright, or the "not backed up" confirmation
        self.assertEqual(plan.items[0].backup, I.NOT_BACKED_UP)

    def full(self, **sel):
        _, tx = self.l.backup('full', **(sel or {'entity_ids': ['s1']}))
        return tx['result']


class UnconfirmedReceiptTests(EvidenceBase):
    def test_a_receipt_whose_durability_is_unconfirmed_offers_no_removal_and_authorises_none(self):
        self.hook.arm('evidence.syncing', errno.EIO, nth=2)               # begin_attempt is the first evidence write
        r = self.full()
        self.assertEqual((r['outcome'], r['ok'], r['code']), ('verified_unconfirmed', False, S.EVIDENCE_NOT_RECORDED))
        self.assertIsNone(r['offer'])                                      # R05: the offer is cleared on every non-durable path
        self.assertEqual(r['evidence'], 'unconfirmed')
        self.assertFalse(r['safe_to_remove_media'])
        self.assert_no_removal_authority()
        self.assertEqual([x.status for x in self.store.snapshot().receipts], ['unverified'])

    def test_the_durable_path_offers_review_and_nothing_else(self):
        r = self.full()
        self.assertEqual((r['outcome'], r['ok'], r['offer']), ('verified', True, 'review_material_for_removal'))
        self.assertFalse(r['deleted_anything'])

    def test_after_a_restart_the_unconfirmed_receipt_is_reconciled_by_the_store_and_only_then_is_coverage(self):
        self.hook.arm('evidence.syncing', errno.EIO, nth=2)
        self.full()
        self.hook.disarm()
        self.assert_no_removal_authority()
        self.l.restart()
        self.store = self.l.r.store
        self.store.reconcile()
        self.assertEqual(I.coverage(self.inv(), self.inv().song('s1'))['state'], I.BACKED_UP)


class ReconciliationDurabilityTests(EvidenceBase):
    def interrupt(self, **sel):
        """An archive that verified whose final receipt could not be written."""
        self.refuse = {'on': False}
        real = self.store._small_admission
        flag = self.refuse

        def gated(nbytes, extra=0):
            adm, n = real(nbytes, extra)
            if flag['on']:
                from cue.store.errors import StoreError

                def refused():
                    raise StoreError(E.STORAGE_REFUSED, 'storage admission refused: reserve', {'reasons': ['RESERVE']})
                adm.__class__ = type('Refusing', (adm.__class__,), {'__enter__': lambda s: refused()})
            return adm, n
        self.store._small_admission = gated
        fault = self.l.service.fault
        self.l.service.fault = lambda n: flag.update(on=True) if n == 'archive.parent.synced' else None
        r = self.full(**sel) if sel else self.full()
        self.l.service.fault = fault
        flag['on'] = False
        self.assertEqual(r['outcome'], 'verified_unrecorded')
        return r

    def reconcile(self):
        self.l.service.reconcile_evidence(self.l.media_id)
        return self.l.service.status()['transaction']['result']

    def test_reconciliation_that_cannot_confirm_its_own_record_is_not_reported_as_success(self):
        self.interrupt()
        self.hook.arm('evidence.syncing', errno.EIO, nth=1)
        r = self.reconcile()
        self.assertEqual((r['ok'], r['outcome'], r['code']), (False, 'reconciled_unconfirmed', S.EVIDENCE_NOT_RECORDED))
        self.assertEqual(r['settled'], [])
        self.assertEqual(len(r['unconfirmed']), 1)
        self.assertIsNone(r['offer'])
        self.assert_no_removal_authority()
        self.hook.disarm()
        self.store.reconcile()                                            # the store's own confirmation, later
        self.assertEqual(I.coverage(self.inv(), self.inv().song('s1'))['state'], I.BACKED_UP)

    def test_a_durable_reconciliation_is_reported_settled(self):
        self.interrupt()
        r = self.reconcile()
        self.assertEqual((r['ok'], r['outcome'], len(r['settled'])), (True, 'reconciled', 1))
        self.assertEqual(I.coverage(self.inv(), self.inv().song('s1'))['state'], I.BACKED_UP)

    def replace_archive_with_other_semantics(self, change):
        """The same audio, structure and EXPORT IDENTITY, written afresh with different approved-build semantics."""
        (rc,) = [x for x in self.store.snapshot().receipts if x.status == 'interrupted']
        snap = self.store.snapshot()
        pb = self.l.service._published(snap, 'show', None)
        src = self.l.service.build_source(snap, 'performance', 'setlist', ['s1', 's2'], 'show', pb=pb)
        src = change(src)
        shutil.rmtree(os.path.join(self.l.media_dir, next(n for n in self.l.archives())))
        target = self.l.manager.resolve_target(self.l.media_id, 'test', write=True)
        try:
            W.export(src, target, 'CUE_2026-12-27_v001_aaaaaa', export_id=rc.export_id, created='2026-12-27T10:00:00Z',
                     clock='reliable', chunk_size=1000)
        finally:
            target.release()

    def build_run(self):
        _, tx = self.l.backup('performance', setlist_id='show')
        return tx['result']

    def interrupted_performance(self):
        self.refuse = {'on': False}
        real = self.store._small_admission
        flag = self.refuse

        def gated(nbytes, extra=0):
            adm, n = real(nbytes, extra)
            if flag['on']:
                from cue.store.errors import StoreError

                def refused():
                    raise StoreError(E.STORAGE_REFUSED, 'storage admission refused: reserve', {'reasons': ['RESERVE']})
                adm.__class__ = type('Refusing', (adm.__class__,), {'__enter__': lambda s: refused()})
            return adm, n
        self.store._small_admission = gated
        self.l.service.fault = lambda n: flag.update(on=True) if n == 'archive.parent.synced' else None
        r = self.build_run()
        self.l.service.fault = lambda n: None
        flag['on'] = False
        self.assertEqual(r['outcome'], 'verified_unrecorded')

    def test_an_archive_with_the_same_audio_but_different_reserved_metadata_is_not_the_original(self):
        self.interrupted_performance()
        self.replace_archive_with_other_semantics(lambda s: dataclasses.replace(s, reserved={'adaptive_timing': {'x': 1}}))
        r = self.reconcile()
        self.assertEqual((r['outcome'], r['unmatched'][0]['reason']), ('nothing_to_reconcile', 'archive_differs_from_attempt'))
        self.assertEqual([x.status for x in self.store.snapshot().receipts], ['interrupted'])

    def test_an_archive_with_different_required_capabilities_is_not_the_original(self):
        self.interrupted_performance()
        self.replace_archive_with_other_semantics(lambda s: dataclasses.replace(s, required=tuple(sorted(set(s.required) | {'future_capability'}))))
        r = self.reconcile()
        self.assertEqual(r['unmatched'][0]['reason'], 'archive_differs_from_attempt')

    def test_the_identity_covers_the_pinned_gains_and_the_policy(self):
        from cue.domain import fingerprint as FP
        snap = self.store.snapshot()
        src = self.l.service.build_source(snap, 'performance', 'setlist', ['s1', 's2'], 'show',
                                          pb=self.l.service._published(snap, 'show', None))

        def ident(**kw):
            a = dict(profile='performance', export_id='x', scope=src.scope, setlist_id=src.setlist_id, songs=src.songs,
                     library=src.library, build=src.build, gains=src.gains, required=src.required, reserved=src.reserved)
            a.update(kw)
            return FP.export_identity(a['profile'], a['export_id'], a['scope'], a['setlist_id'], a['songs'], a['library'],
                                      a['build'], a['gains'], a['required'], a['reserved'])
        base = ident()
        g = {a: dict(v) for a, v in src.gains.items()}
        g[sorted(g)[0]]['gain_db'] = g[sorted(g)[0]]['gain_db'] - 3.0
        self.assertNotEqual(base, ident(gains=g))
        pol = dataclasses.replace(src.build, policy={**src.build.policy, 'target_lufs': -9.0})
        self.assertNotEqual(base, ident(build=pol))
        self.assertNotEqual(base, ident(export_id='y'))
        self.assertNotEqual(base, ident(reserved={'k': 1}))
        self.assertIsNotNone(ident(build=None, scope='songs', setlist_id=None))     # every scope has an identity

    def test_an_archive_naming_a_different_build_identity_is_not_the_original(self):
        self.interrupted_performance()
        self.replace_archive_with_other_semantics(lambda s: dataclasses.replace(
            s, build=dataclasses.replace(s.build, build_id='11111111-1111-4111-8111-111111111111')))
        self.assertEqual(self.reconcile()['unmatched'][0]['reason'], 'archive_differs_from_attempt')

    def test_the_unchanged_archive_still_reconciles_and_carries_the_identity(self):
        self.interrupted_performance()
        (rc,) = self.store.snapshot().receipts
        self.assertIsNotNone(rc.identity)
        r = self.reconcile()
        self.assertEqual((r['ok'], len(r['settled'])), (True, 1))


class FinalMediaDurabilityTests(EvidenceBase):
    def test_a_failed_final_filesystem_synchronisation_is_not_a_backup(self):
        self.l.system.sync_fails = True
        r = self.full()
        self.assertEqual((r['ok'], r['code'], r['uncertain_durability']), (False, 'SYNC_FAILED', True))
        self.assertNotIn('offer', r)
        self.assert_no_removal_authority()
        self.assertNotIn('verified', [x.status for x in self.store.snapshot().receipts])

    def test_a_medium_replaced_after_finalisation_but_before_evidence_is_not_a_backup(self):
        self.l.service.fault = lambda n: setattr(self.l.system, 'volume_fault', 'MEDIA_CHANGED') if n == 'archive.parent.synced' else None
        r = self.full()
        self.assertEqual((r['ok'], r['code']), (False, 'SYNC_FAILED'))
        self.assert_no_removal_authority()

    def test_the_sync_happens_before_the_receipt_is_written(self):
        order = []
        real = self.l.system.sync_volume
        self.l.system.sync_volume = lambda fd: (order.append('sync'), real(fd))[1]
        orig = self.store.end_attempt
        self.store.end_attempt = lambda *a, **k: (order.append('evidence'), orig(*a, **k))[1]
        self.full()
        self.assertLess(order.index('sync'), order.index('evidence'))

    def test_a_sync_that_succeeds_changes_nothing_about_the_durable_outcome(self):
        r = self.full()
        self.assertTrue(r['ok'])
        self.assertEqual(I.coverage(self.inv(), self.inv().song('s1'))['state'], I.BACKED_UP)


if __name__ == '__main__':
    unittest.main()
