"""F05 (PR 30 remediation): every terminal path of a backup attempt settles its resources and in-process claim, a verified
archive without durable local evidence never authorises reclamation, and the missing evidence is reconcilable in a bounded,
verified way. Simulation only."""
import errno
import os
import unittest

from cue.backup import service as S
from cue.storage import inventory as I
from cue.storage import review as RV
from cue.store import errors as E
from cue.store import view as V
from tests.backuprig import Lifecycle


class ReceiptSettlementTests(unittest.TestCase):
    def setUp(self):
        self.l = Lifecycle()
        self.addCleanup(self.l.cleanup)
        self.l.seed(2, setlist=False)
        self.refuse = {'on': False}
        store = self.l.r.store
        real = store._small_admission

        def gated(nbytes, extra=0):
            adm, n = real(nbytes, extra)
            if self.refuse['on']:
                from cue.store.errors import StoreError

                def refused():
                    raise StoreError(E.STORAGE_REFUSED, 'storage admission refused: reserve', {'reasons': ['RESERVE']})
                adm.__enter__ = refused
                adm.__class__ = type('Refusing', (adm.__class__,), {'__enter__': lambda self_: refused()})
            return adm, n
        store._small_admission = gated

    def trip_at_final_receipt(self):
        """Refuse storage admission ONLY for the final receipt write: begin_attempt has already been admitted."""
        self.l.service.fault = lambda n: self.refuse.update(on=True) if n == 'archive.parent.synced' else None

    def run_backup(self):
        _, tx = self.l.backup('full', entity_ids=['s1'])
        return tx['result']

    def inv(self):
        return V.inventory_from_snapshot(self.l.r.store.snapshot())

    def test_admission_refusal_of_the_final_receipt_leaks_no_claim_no_pin_and_no_active_attempt(self):
        self.trip_at_final_receipt()
        r = self.run_backup()
        st = self.l.r.store
        self.assertEqual((r['outcome'], r['code'], r['ok']), ('verified_unrecorded', S.EVIDENCE_NOT_RECORDED, False))
        self.assertEqual(st._active_exports, {})                                   # no in-process export claim
        self.assertEqual(st.snapshot().pending, ())                                 # no protecting intent survives
        self.assertFalse([d for d, why in self.inv().retained.items() if 'in_transaction' in why])
        self.assertEqual(self.l.service.status()['active'], False)

    def test_no_deletion_offer_and_no_false_durable_coverage(self):
        self.trip_at_final_receipt()
        self.run_backup()
        cov = I.coverage(self.inv(), self.inv().song('s1'))
        self.assertEqual(cov['state'], I.NOT_BACKED_UP)
        plan = RV.plan(self.inv(), RV.ARCHIVE, ['s1'])
        self.assertTrue(plan.items[0].ack_required)                                 # unbacked: needs the doubled confirmation
        self.assertEqual(plan.items[0].backup, I.NOT_BACKED_UP)
        self.assertEqual(self.l.service.backup_status()['songs'][0]['state'], 'last_attempt_interrupted_or_failed')

    def test_durable_recovery_evidence_survives_restart_as_an_interrupted_attempt(self):
        self.trip_at_final_receipt()
        self.run_backup()
        self.refuse['on'] = False
        self.l.restart()
        (rc,) = self.l.r.store.snapshot().receipts
        self.assertEqual((rc.status, rc.archive, rc.media_id is not None), ('interrupted', None, True))
        self.assertEqual(I.coverage(self.inv(), self.inv().song('s1'))['state'], I.NOT_BACKED_UP)

    def test_a_later_transaction_is_not_blocked_by_the_leak_that_used_to_exist(self):
        self.trip_at_final_receipt()
        self.run_backup()
        self.refuse['on'] = False
        self.l.service.fault = lambda n: None
        r = self.run_backup()
        self.assertEqual(r['outcome'], 'verified')
        self.assertEqual(I.coverage(self.inv(), self.inv().song('s1'))['state'], I.BACKED_UP)

    # -- bounded, verified reconciliation ---------------------------------------------------------------------------------
    def reconcile(self):
        self.l.service.reconcile_evidence(self.l.media_id)
        return self.l.service.status()['transaction']

    def test_reconciliation_records_the_verified_archive_and_only_then_is_it_coverage(self):
        self.trip_at_final_receipt()
        r = self.run_backup()
        self.refuse['on'] = False
        self.l.service.fault = lambda n: None
        tx = self.reconcile()
        self.assertEqual(tx['result']['outcome'], 'reconciled')
        self.assertEqual(len(tx['result']['settled']), 1)
        cov = I.coverage(self.inv(), self.inv().song('s1'))
        self.assertEqual((cov['state'], cov['covers_editing']), (I.BACKED_UP, True))
        self.l.restart()                                                           # and it is durable
        self.assertEqual(I.coverage(self.inv(), self.inv().song('s1'))['state'], I.BACKED_UP)
        self.assertEqual(self.l.r.store.snapshot().receipts[-1].archive['name'], r['archive'])

    def test_reconciliation_while_storage_still_refuses_changes_nothing(self):
        self.trip_at_final_receipt()
        self.run_backup()
        tx = self.reconcile()                                                      # admission still refuses
        self.assertEqual(tx['state'], 'failed')
        self.assertEqual(I.coverage(self.inv(), self.inv().song('s1'))['state'], I.NOT_BACKED_UP)
        self.assertEqual(self.l.r.store._active_exports, {})

    def test_an_archive_that_is_gone_or_different_is_never_adopted(self):
        self.trip_at_final_receipt()
        r = self.run_backup()
        self.refuse['on'] = False
        import shutil
        shutil.rmtree(os.path.join(self.l.media_dir, r['archive']))
        tx = self.reconcile()
        self.assertEqual((tx['result']['outcome'], tx['result']['unmatched'][0]['reason']),
                         ('nothing_to_reconcile', 'archive_not_on_medium'))
        self.assertEqual(I.coverage(self.inv(), self.inv().song('s1'))['state'], I.NOT_BACKED_UP)

    def test_a_modified_song_is_not_covered_by_a_reconciled_archive_of_an_older_structure(self):
        self.trip_at_final_receipt()
        self.run_backup()
        self.refuse['on'] = False
        self.l.service.fault = lambda n: None
        self.l.r.store.commit_library(edit=lambda lib, new: lib.rename_song('s1', 'Changed after the export'))
        self.reconcile()
        self.assertNotEqual(I.coverage(self.inv(), self.inv().song('s1'))['state'], I.BACKED_UP)

    # -- every other terminal path settles ---------------------------------------------------------------------------------
    def test_receipt_persistence_failure_by_the_filesystem_also_settles(self):
        from tests.storerig import Hook
        h = Hook()
        self.l.r.store.fault = h
        h.arm('evidence.begin', errno.EIO, nth=2)
        r = self.run_backup()
        self.assertEqual(r['outcome'], 'verified_unrecorded')
        self.assertEqual((self.l.r.store._active_exports, self.l.r.store.snapshot().pending), ({}, ()))

    def test_an_unexpected_exception_while_recording_also_settles(self):
        st = self.l.r.store
        real = st._put_evidence

        def boom(doc, data):
            if getattr(doc, 'status', '') == 'verified':
                raise RuntimeError('unexpected')
            return real(doc, data)
        st._put_evidence = boom
        r = self.run_backup()
        self.assertEqual((r['outcome'], r['evidence_code']), ('verified_unrecorded', 'INTERNAL_ERROR'))
        self.assertEqual((st._active_exports, st.snapshot().pending), ({}, ()))

    def test_cancellation_and_removal_still_settle(self):
        self.l.service.fault = lambda n: None
        self.l.service.fault = lambda n: self.l.system.remove('sdb') if n == 'archive.chunk.done' else None
        self.run_backup()
        st = self.l.r.store
        self.assertEqual((st._active_exports, st.snapshot().pending), ({}, ()))


if __name__ == '__main__':
    unittest.main()
