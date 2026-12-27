"""PR 28 review finding F01: the transaction commit boundary.

The rename is the commit point; confirmed directory synchronisation is a separate event. A failure AFTER the rename must
never run pre-commit cleanup against a remembered catalog or selection: it must preserve what the visible commit needs,
keep the evidence, refuse further writes until reconciled, account conservatively and say exactly what is visible.
These tests inject real exceptions (EIO, ENOSPC, EROFS) at named boundaries of a real store on a real temporary
filesystem; they complement the child-process-death tests (a different failure model) and are NOT power-loss evidence
(A21, A22 NOT RUN)."""
import errno
import os
import unittest
from unittest import mock

from cue.store import errors as E
from cue.store import fsio
from cue.store import layout as L
from cue.store.errors import StoreError
from tests.storerig import Hook, Rig, audio, baseline, rd, second_build, sha


def listing(r, d):
    return sorted(os.listdir(os.path.join(r.root, d)))


class Scenario:
    """One operation under test: how to prepare it, run it and check that its effect is the committed state."""

    def __init__(self, name, label, prep, op, effect):
        self.name, self.label, self.prep, self.op, self.effect = name, label, prep, op, effect


def _prep_none(r, ctx):
    ctx['b1'] = baseline(r)


def _prep_second(r, ctx):
    _prep_none(r, ctx)
    ctx['b2'] = second_build(r)


def _prep_rollbackable(r, ctx):
    _prep_second(r, ctx)
    r.store.activate(ctx['b2'], idle=True)


def _op_commit(r, ctx):
    return r.store.commit_library(sources=[r.source(3, 'gamma.wav')])


def _op_publish(r, ctx):
    return r.store.publish_build('show')


def _op_activate(r, ctx):
    return r.store.activate(ctx['b2'], idle=True)


def _op_rollback(r, ctx):
    return r.store.rollback(idle=True)


def _fx_commit(t, st, ctx):
    d = sha(audio(3))
    t.assertIn(d, st.catalog.objects)
    t.assertTrue(os.path.isfile(st.objects.path(d)))                 # the committed object did not disappear


def _fx_publish(t, st, ctx):
    t.assertEqual(len(st.catalog.builds), 3)           # b1, b2 and the one just published
    for rec in st.catalog.builds:
        t.assertTrue(os.path.isfile(os.path.join(st.root, L.BUILDS, rec.build_id + '.json')))   # no manifest vanished


def _fx_activate(t, st, ctx):
    t.assertEqual((st.selection.active, st.selection.previous), (ctx['b2'], ctx['b1']))


def _fx_rollback(t, st, ctx):
    t.assertEqual((st.selection.active, st.selection.previous), (ctx['b1'], ctx['b2']))


SCENARIOS = [
    Scenario('commit_library', 'catalog', _prep_none, _op_commit, _fx_commit),
    Scenario('publish_build', 'catalog', _prep_second, _op_publish, _fx_publish),
    Scenario('activate', 'selection', _prep_second, _op_activate, _fx_activate),
    Scenario('rollback', 'selection', _prep_rollbackable, _op_rollback, _fx_rollback),
]


class OutcomeBase(unittest.TestCase):
    def start(self, sc):
        self.hook = Hook()
        self.r = Rig(fault=self.hook)
        self.addCleanup(self.r.cleanup)
        self.ctx = {}
        sc.prep(self.r, self.ctx)
        self.sc = sc
        self.before = (self.r.store.catalog.generation, self.r.store.selection.seq)
        return self.r.store

    def reopened_clean(self):
        """Reopen (a fresh recovery) and require the committed state to be whole and verifiable."""
        st = self.r.reopen()
        self.assertEqual(st.verify(), [])
        self.assertEqual(listing(self.r, L.PENDING), [])
        self.assertEqual(listing(self.r, L.STAGING), [])
        self.assertEqual(st.snapshot().state, 'ready')
        return st


class AfterTheRenameTests(OutcomeBase):
    """The rename happened and then something failed: the commit stands, evidence stays, nothing is cleaned up."""

    def run_case(self, sc, boundary, err):
        st = self.start(sc)
        self.hook.arm(f'{sc.label}.{boundary}', err)
        with self.assertRaises(StoreError) as cm:
            sc.op(self.r, self.ctx)
        self.assertEqual(self.hook.fired, 1)
        e = cm.exception
        self.assertEqual(e.code, E.COMMIT_UNCERTAIN)                  # neither a false success nor a false non-commit
        self.assertEqual(e.detail['visible'], 'committed')
        self.assertEqual(e.detail['boundary'], sc.label)
        self.hook.disarm()
        # the in-memory view equals the authoritative file, not the remembered pre-commit state
        after = (st.catalog.generation, st.selection.seq)
        self.assertEqual(after[0] + after[1], self.before[0] + self.before[1] + 1)
        snap = st.snapshot()
        self.assertTrue(snap.unreconciled)
        self.assertIn(E.COMMIT_UNCONFIRMED, {p.code for p in snap.problems})
        self.assertEqual(snap.revision, after[0] + after[1])
        # evidence preserved: the intent of the transaction is still on disk, and nothing a commit needs was deleted
        self.assertEqual(len(listing(self.r, L.PENDING)), 1)
        sc.effect(self, st, self.ctx)
        # no further unsafe mutation until reconciled, and the refusal is actionable
        with self.assertRaises(StoreError) as c2:
            st.commit_library(sources=[self.r.source(9)])
        self.assertEqual(c2.exception.code, E.STORE_UNRECONCILED)
        # accounting is conservative: the ledger never believes less is used than the filesystem holds
        self.r.shared.collect()
        self.assertGreaterEqual(sum(self.r.shared.ledger.usage().values()), sum(st.usage_by_category().values()))
        self.assertEqual(self.r.shared.ledger.pending()[0], 0)
        return st

    def test_eio_immediately_after_the_rename(self):
        for sc in SCENARIOS:
            with self.subTest(sc.name):
                st = self.run_case(sc, 'renamed', errno.EIO)
                rep = st.reconcile()                               # directory sync now succeeds: the commit is confirmed
                self.assertFalse(st.snapshot().unreconciled)
                self.assertEqual(rep.cleanup_refused, None)
                sc.effect(self, st, self.ctx)
                self.assertEqual(st.verify(), [])
                self.assertEqual(listing(self.r, L.PENDING), [])
                self.assertEqual(listing(self.r, L.STAGING), [])
                st.commit_library(sources=[self.r.source(11)])     # writes resume after reconciliation
                self.r.cleanup()
                self.tearDown_rig = None

    def test_every_filesystem_error_kind_at_the_directory_sync_is_uncertain_never_a_clean_failure(self):
        for err in (errno.EIO, errno.ENOSPC, errno.EROFS, errno.EDQUOT):
            for sc in SCENARIOS:
                with self.subTest(sc.name, err=errno.errorcode[err]):
                    self.run_case(sc, 'syncing', err)
                    self.reopened_clean()
                    sc.effect(self, self.r.store, self.ctx)
                    self.r.cleanup()

    def test_reopening_after_an_uncertain_commit_recovers_it_exactly_once_and_repeated_recovery_is_safe(self):
        for sc in SCENARIOS:
            with self.subTest(sc.name):
                self.run_case(sc, 'renamed', errno.EIO)
                st = self.reopened_clean()
                sc.effect(self, st, self.ctx)
                gen = (st.catalog.generation, st.selection.seq)
                for _ in range(2):
                    st = self.reopened_clean()
                    self.assertEqual((st.catalog.generation, st.selection.seq), gen)
                self.r.cleanup()

    def test_reconcile_stays_unconfirmed_and_deletes_nothing_while_the_sync_keeps_failing(self):
        sc = SCENARIOS[1]
        st = self.run_case(sc, 'renamed', errno.EIO)
        with mock.patch('cue.store.fsio.fsync_dir', side_effect=OSError(errno.EIO, 'EIO')):
            with self.assertRaises(StoreError) as cm:
                st.reconcile()
        self.assertEqual(cm.exception.code, E.COMMIT_UNCERTAIN)
        self.assertTrue(st.snapshot().unreconciled)
        self.assertEqual(len(listing(self.r, L.PENDING)), 1)
        sc.effect(self, st, self.ctx)
        st.reconcile()
        self.assertFalse(st.snapshot().unreconciled)

    def test_recovery_while_unreconciled_cleans_nothing(self):
        st = self.run_case(SCENARIOS[0], 'renamed', errno.EIO)
        rep = st.recover()
        self.assertEqual(rep.cleanup_refused, 'a commit outcome is not reconciled')
        self.assertEqual(len(listing(self.r, L.PENDING)), 1)
        self.assertTrue(os.path.isfile(st.objects.path(sha(audio(3)))))

    def test_a_failure_after_the_directory_sync_is_a_confirmed_durable_commit(self):
        for sc in SCENARIOS:
            with self.subTest(sc.name):
                st = self.start(sc)
                self.hook.arm(f'{sc.label}.durable', errno.EIO)
                sc.op(self.r, self.ctx)                            # durable: this is success, not an error
                self.hook.disarm()
                self.assertFalse(st.snapshot().unreconciled)
                sc.effect(self, st, self.ctx)
                self.assertEqual(st.verify(), [])
                self.r.cleanup()


class BeforeTheRenameTests(OutcomeBase):
    """A failure before the rename is a clean non-commit: nothing visible, residue cleaned, the retry works."""

    def test_file_sync_write_and_temp_failures_commit_nothing(self):
        for sc in SCENARIOS:
            for boundary, err in (('begin', errno.EIO), ('fsyncing', errno.EIO), ('written', errno.EIO),
                                  ('fsyncing', errno.ENOSPC)):
                with self.subTest(sc.name, boundary=boundary, err=errno.errorcode[err]):
                    st = self.start(sc)
                    gen = (st.catalog.generation, st.selection.seq)
                    objs = listing(self.r, L.OBJECTS)
                    self.hook.arm(f'{sc.label}.{boundary}', err)
                    with self.assertRaises(StoreError) as cm:
                        sc.op(self.r, self.ctx)
                    self.assertEqual(cm.exception.code, E.STORAGE_FULL if err == errno.ENOSPC else E.IO_FAILED)
                    self.hook.disarm()
                    self.assertEqual((st.catalog.generation, st.selection.seq), gen)
                    self.assertFalse(st.snapshot().unreconciled)
                    self.assertEqual(listing(self.r, L.OBJECTS), objs)          # an uncommitted object is not left behind
                    self.assertEqual(listing(self.r, L.PENDING), [])
                    self.assertEqual(listing(self.r, L.STAGING), [])
                    self.assertEqual(st.verify(), [])
                    self.assertEqual(self.r.shared.ledger.pending()[0], 0)
                    sc.op(self.r, self.ctx)                                    # and the retry succeeds
                    sc.effect(self, st, self.ctx)
                    self.r.cleanup()


class AfterDurableCommitCleanupTests(OutcomeBase):
    """The commit is durable; what fails afterwards is housekeeping. It is success with residue, never a failure."""

    def test_failure_clearing_the_intent_is_reported_accounted_and_retried_by_recovery(self):
        for sc in SCENARIOS:
            with self.subTest(sc.name):
                st = self.start(sc)
                self.hook.arm('intent.clearing', errno.EIO)
                sc.op(self.r, self.ctx)                                       # the commit is durable: success
                self.hook.disarm()
                sc.effect(self, st, self.ctx)
                self.assertIn(E.CLEANUP_FAILED, {p.code for p in st.snapshot().problems})
                self.assertFalse(st.snapshot().unreconciled)
                self.assertEqual(len(listing(self.r, L.PENDING)), 1)           # visible residue, kept
                self.r.shared.collect()
                self.assertGreater(self.r.shared.ledger.usage().get('temporary', 0), 0)    # and accounted
                rep = st.recover()
                self.assertEqual(rep.intents_cleared, 1)
                self.assertEqual(listing(self.r, L.PENDING), [])
                self.assertEqual(st.verify(), [])
                self.r.cleanup()

    def test_failure_removing_staging_leaves_accounted_residue_that_recovery_removes(self):
        for sc in SCENARIOS:
            with self.subTest(sc.name):
                st = self.start(sc)
                self.hook.arm('staging.removing', errno.EIO)
                sc.op(self.r, self.ctx)
                self.hook.disarm()
                sc.effect(self, st, self.ctx)
                self.assertIn(E.CLEANUP_FAILED, {p.code for p in st.snapshot().problems})
                self.assertEqual(len(listing(self.r, L.STAGING)), 1)
                allocated = fsio.physical_bytes(os.path.join(self.r.root, L.STAGING, listing(self.r, L.STAGING)[0]))
                rep = st.recover()
                self.assertEqual(rep.staging_removed, 1)
                self.assertGreaterEqual(rep.bytes_freed, allocated)       # as measured: tmpfs may report 0 for a directory
                self.assertEqual(listing(self.r, L.STAGING), [])
                self.assertEqual(st.verify(), [])
                self.r.cleanup()

    def test_a_failing_ledger_settlement_never_turns_a_durable_commit_into_a_failure(self):
        for sc in SCENARIOS:
            with self.subTest(sc.name):
                st = self.start(sc)
                with mock.patch.object(type(self.r.shared.ledger), 'commit', side_effect=RuntimeError('bookkeeping')):
                    sc.op(self.r, self.ctx)
                sc.effect(self, st, self.ctx)
                self.assertEqual(self.r.shared.ledger.pending()[0], 0)        # nothing is left reserved
                self.r.shared.collect()
                self.assertGreaterEqual(sum(self.r.shared.ledger.usage().values()), sum(st.usage_by_category().values()))
                self.assertEqual(st.verify(), [])
                self.r.cleanup()

    def test_a_settlement_the_ledger_refuses_is_surfaced_until_reconciled(self):
        st = self.start(SCENARIOS[0])
        from cue.storage.ledger import Decision
        st.auto_collect = False                      # no collector has run yet: the refused report is still unreconciled
        with mock.patch.object(type(self.r.shared.ledger), 'commit',
                               return_value=Decision(False, ('COMMIT_EXCEEDS_RESERVATION',))):
            _op_commit(self.r, self.ctx)
        self.assertIn(E.ACCOUNTING_UNRESOLVED, {p.code for p in st._problems})
        st.auto_collect = True                       # a reading and a scan that began later reconcile it
        st.recover()
        self.assertNotIn(E.ACCOUNTING_UNRESOLVED, {p.code for p in st.snapshot().problems})


class InitialisationOutcomeTests(unittest.TestCase):
    def test_a_failure_after_an_initial_file_rename_is_resumable_and_never_destructive(self):
        import shutil
        import tempfile
        from cue.store.store import Store
        from tests.storerig import shared_for
        for boundary in ('init.catalog.renamed', 'init.catalog.syncing', 'init.selection.renamed', 'init.marker.renamed',
                         'init.marker.syncing'):
            with self.subTest(boundary):
                tmp = tempfile.mkdtemp(prefix='cue-store-')
                try:
                    root = os.path.join(tmp, 'library')
                    hook = Hook()
                    hook.arm(boundary)
                    with self.assertRaises(OSError):
                        Store.open(root, shared_for(tmp), create=True, fault=hook)
                    st = Store.open(root, shared_for(tmp), create=True)        # resumed with the same identity
                    self.assertEqual(st.state, 'ready')
                    self.assertEqual(st.verify(), [])
                    st.close()
                finally:
                    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    unittest.main()
