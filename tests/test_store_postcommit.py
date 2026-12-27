"""PR 28 second review, F01a and F01b.

F01a: once an authoritative commit is confirmed durable, NO exception path may reach pre-commit cleanup, however many
housekeeping, measurement, settlement, reconciliation or diagnostic steps fail afterwards and in any combination. The
transaction outcome (committed) is independent of the housekeeping outcome (residue, accounted, retryable).

F01b: an uncertain commit stays uncertain across a restart. A fresh Store inherits nothing from the previous process; it
must read the evidence (the intent and the visible state), synchronise the metadata directories and succeed before it
clears that evidence. Real files on a real temporary filesystem; failures are injected exceptions and killed child
processes. None of this is power-loss evidence (A21, A22 NOT RUN)."""
import errno
import os
import unittest
from unittest import mock

from cue.store import errors as E
from cue.store import fsio
from cue.store import layout as L
from cue.store.errors import StoreError
from cue.store.shared import SharedStorage
from cue.store.store import Store
from tests.storerig import Hook, Rig, baseline, die_at, rd, run_child, second_build, shared_for
from tests.test_store_commit_outcome import SCENARIOS, OutcomeBase, listing

EIO = OSError(errno.EIO, 'EIO')


class Compound:
    """A set of simultaneous failures. `hooks` fire at named boundaries; `physical` makes residue measurement fail once
    the commit is durable; `patches` replace collaborators."""

    def __init__(self, name, hooks=(), physical=False, patches=()):
        self.name, self.hooks, self.physical, self.patches = name, hooks, physical, patches


class MultiHook(Hook):
    """Fires every armed boundary (a compound failure) and reports when the commit has become durable."""

    def __init__(self):
        super().__init__()
        self.armed = {}
        self.durable = False

    def arm_all(self, names):
        self.armed = {n: errno.EIO for n in names}

    def __call__(self, name):
        self.log.append(name)
        if name.endswith('.durable') or name == 'intent.clearing' or name == 'staging.removing':
            self.durable = True
        if name in self.armed:
            self.fired += 1
            raise OSError(self.armed[name], 'injected')


COMPOUNDS = [
    Compound('staging removal then residue measurement', ('staging.removing',), True),
    Compound('intent removal then residue measurement', ('intent.clearing',), True),
    Compound('intent removal, staging removal and measurement', ('intent.clearing', 'staging.removing'), True),
    Compound('consecutive cleanup failures', ('intent.clearing', 'staging.removing', 'staging.removed')),
    Compound('ledger settlement then reconciliation', (), False,
             ('settle', 'collect')),
    Compound('diagnostic snapshot failure', (), False, ('snapshot',)),
    Compound('settlement, reconciliation and snapshot', ('staging.removing',), True, ('settle', 'collect', 'snapshot')),
]


def run_with(test, sc, comp):
    hook = MultiHook()
    r = Rig(fault=hook)
    test.addCleanup(r.cleanup)
    ctx = {}
    sc.prep(r, ctx)
    st = r.store
    real_physical = fsio.physical_bytes

    def physical(path):
        if hook.durable and comp.physical:
            raise OSError(errno.EIO, 'cannot measure')
        return real_physical(path)
    hook.arm_all(comp.hooks)
    patches = [mock.patch.object(fsio, 'physical_bytes', physical)]
    if 'settle' in comp.patches:
        patches.append(mock.patch.object(type(r.shared.ledger), 'commit', side_effect=RuntimeError('settle')))
    if 'collect' in comp.patches:
        patches.append(mock.patch.object(SharedStorage, 'collect', side_effect=RuntimeError('reconcile')))
    if 'snapshot' in comp.patches:
        patches.append(mock.patch.object(Store, '_publish_snapshot', side_effect=RuntimeError('diagnostic')))
    for p in patches:
        p.start()
    try:
        result = sc.op(r, ctx)               # a durable commit is a SUCCESS whatever happens afterwards
    finally:
        for p in reversed(patches):
            p.stop()
    return r, st, ctx, hook, result


class PostCommitFailureTests(unittest.TestCase):
    def test_the_reviewed_two_failure_scenario_publication_staging_removal_then_measurement(self):
        hook = MultiHook()
        r = Rig(fault=hook)
        self.addCleanup(r.cleanup)
        b1 = baseline(r)
        hook.arm_all(('staging.removing',))
        real = fsio.physical_bytes

        def physical(path):
            if hook.durable:
                raise OSError(errno.EIO, 'cannot measure')
            return real(path)
        with mock.patch.object(fsio, 'physical_bytes', physical):
            b2 = r.store.publish_build('show')                       # it is committed: this must be a success
        self.assertEqual({b.build_id for b in r.store.catalog.builds}, {b1, b2})
        for bid in (b1, b2):
            self.assertTrue(os.path.isfile(os.path.join(r.root, L.BUILDS, bid + '.json')))   # no manifest deleted
        st = r.reopen(fault=lambda n: None)
        self.assertEqual(st.verify(), [])                                 # nothing like BUILD_MISSING
        self.assertEqual({b.build_id for b in st.catalog.builds}, {b1, b2})
        self.assertEqual(listing(r, L.STAGING), [])                       # and recovery completed once the FS was healthy

    def test_every_compound_failure_leaves_the_commit_intact_reported_as_success_and_recoverable(self):
        for sc in SCENARIOS:
            for comp in COMPOUNDS:
                with self.subTest(f'{sc.name} / {comp.name}'):
                    r, st, ctx, hook, result = run_with(self, sc, comp)
                    self.assertGreaterEqual(hook.fired + len(comp.patches), 1)
                    sc.effect(self, st, ctx)                               # every committed object / manifest / selection
                    self.assertEqual(st.verify(), [])
                    self.assertFalse(st.snapshot().unreconciled)           # a durable commit is not an uncertain one
                    self.assertEqual(r.shared.ledger.pending()[0], 0)      # nothing stays reserved
                    r.shared.collect()
                    self.assertGreaterEqual(sum(r.shared.ledger.usage().values()), sum(st.usage_by_category().values()))
                    st2 = r.reopen(fault=lambda n: None)                   # the filesystem is healthy again
                    sc.effect(self, st2, ctx)
                    self.assertEqual((st2.verify(), listing(r, L.PENDING), listing(r, L.STAGING)), ([], [], []))
                    self.assertEqual(st2.snapshot().state, 'ready')
                    self.assertEqual(st2.recover().intents_cleared, 0)
                    r.cleanup()

    def test_cleanup_failures_are_reported_as_housekeeping_not_as_an_uncommitted_operation(self):
        sc = SCENARIOS[1]
        r, st, ctx, hook, _ = run_with(self, sc, COMPOUNDS[2])
        self.assertIn(E.CLEANUP_FAILED, {p.code for p in st.snapshot().problems})
        self.assertEqual(st.snapshot().state, 'degraded')
        self.assertNotIn(E.IO_FAILED, {p.code for p in st.snapshot().problems})
        self.assertEqual(len(listing(r, L.PENDING)), 1)                    # the evidence for unresolved housekeeping stays

    def test_unmeasurable_residue_is_accounted_conservatively_never_as_zero(self):
        sc = SCENARIOS[0]
        r, st, ctx, hook, _ = run_with(self, sc, COMPOUNDS[0])
        self.assertEqual(r.shared.ledger.pending()[0], 0)
        r.shared.collect()
        self.assertGreaterEqual(r.shared.ledger.usage().get('temporary', 0), sum(
            fsio.physical_bytes(os.path.join(r.root, d)) for d in (L.STAGING, L.PENDING)))

    def test_consecutive_failures_across_two_operations_still_never_lose_content(self):
        hook = MultiHook()
        r = Rig(fault=hook)
        self.addCleanup(r.cleanup)
        b1 = baseline(r)
        hook.arm_all(('intent.clearing', 'staging.removing'))
        r.store.commit_library(sources=[r.source(3, 'gamma.wav')])
        b2 = r.store.publish_build('show')
        r.store.activate(b2, idle=True)
        hook.arm_all(())
        st = r.reopen(fault=lambda n: None)
        self.assertEqual((st.verify(), st.selection.active, st.selection.previous), ([], b2, b1))
        self.assertEqual((listing(r, L.PENDING), listing(r, L.STAGING)), ([], []))


# -- F01b ---------------------------------------------------------------------------------------------------------------
def op_commit(st, r, ctx):
    return st.commit_library(sources=[r.source(3, 'gamma.wav')])


def op_publish(st, r, ctx):
    return st.publish_build('show')


def op_activate(st, r, ctx):
    return st.activate(ctx['b2'], idle=True)


def op_rollback(st, r, ctx):
    return st.rollback(idle=True)


OPS = {s.name: o for s, o in zip(SCENARIOS, (op_commit, op_publish, op_activate, op_rollback))}


class RestartTests(OutcomeBase):
    def failing_sync(self):
        return mock.patch('cue.store.fsio.fsync_dir', side_effect=OSError(errno.EIO, 'EIO'))

    def uncertain_then_restart(self, sc, restart_by_death=False):
        if restart_by_death:
            self.hook = Hook()
            self.r = Rig(fault=self.hook)
            self.addCleanup(self.r.cleanup)
            self.ctx = {}
            sc.prep(self.r, self.ctx)
            self.r.store.close()
            op = OPS[sc.name]

            def child():
                st = Store.open(self.r.root, shared_for(self.r.tmp), fault=die_at(sc.label + '.renamed'))
                op(st, self.r, self.ctx)
            self.assertEqual(run_child(child), 9)
        else:
            st = self.start(sc)
            self.hook.arm(f'{sc.label}.renamed', errno.EIO)
            with self.assertRaises(StoreError) as cm:
                sc.op(self.r, self.ctx)
            self.assertEqual(cm.exception.code, E.COMMIT_UNCERTAIN)
            self.hook.disarm()
            self.r.store.close()

    def check_still_uncertain(self, sc, st):
        snap = st.snapshot()
        self.assertTrue(snap.unreconciled)                                   # inherited from evidence, not from memory
        self.assertIn(E.COMMIT_UNCONFIRMED, {p.code for p in snap.problems})
        self.assertEqual(len(listing(self.r, L.PENDING)), 1)                  # the intent is kept
        self.assertEqual(st.report.intents_cleared, 0)
        self.assertEqual(st.report.cleanup_refused, 'a commit outcome is not reconciled')
        sc.effect(self, st, self.ctx)                                         # nothing protected was removed
        with self.assertRaises(StoreError) as cm:
            st.commit_library(sources=[self.r.source(9)])
        self.assertEqual(cm.exception.code, E.STORE_UNRECONCILED)             # unsafe writes stay unavailable

    def test_a_restart_while_synchronisation_keeps_failing_preserves_the_uncertainty(self):
        for death in (False, True):
            for sc in SCENARIOS:
                with self.subTest(scenario=sc.name, process_death=death):
                    self.uncertain_then_restart(sc, death)
                    with self.failing_sync():
                        st = self.r.reopen()
                        self.check_still_uncertain(sc, st)
                        with self.assertRaises(StoreError) as cm:             # and an explicit retry cannot pretend either
                            st.reconcile()
                        self.assertEqual(cm.exception.code, E.COMMIT_UNCERTAIN)
                        self.check_still_uncertain(sc, st)
                        st.close()
                        st = self.r.reopen()                                 # a second restart changes nothing
                        self.check_still_uncertain(sc, st)
                    self.r.cleanup()

    def test_once_synchronisation_succeeds_reconciliation_completes_and_is_idempotent(self):
        for death in (False, True):
            for sc in SCENARIOS:
                with self.subTest(scenario=sc.name, process_death=death):
                    self.uncertain_then_restart(sc, death)
                    with self.failing_sync():
                        st = self.r.reopen()
                        self.assertTrue(st.snapshot().unreconciled)
                    rep = st.reconcile()                                      # the filesystem is healthy now
                    self.assertFalse(st.snapshot().unreconciled)
                    self.assertEqual(rep.intents_cleared, 1)
                    sc.effect(self, st, self.ctx)
                    self.assertEqual((st.verify(), listing(self.r, L.PENDING), listing(self.r, L.STAGING)), ([], [], []))
                    for _ in range(2):                                        # repeated recovery is idempotent
                        st = self.reopened_clean()
                        sc.effect(self, st, self.ctx)
                    st.commit_library(sources=[self.r.source(21)])             # writes resume
                    self.r.cleanup()

    def test_a_healthy_restart_after_an_uncertain_commit_recovers_it_exactly_once(self):
        for death in (False, True):
            for sc in SCENARIOS:
                with self.subTest(scenario=sc.name, process_death=death):
                    self.uncertain_then_restart(sc, death)
                    st = self.reopened_clean()
                    self.assertEqual(st.report.intents_cleared, 1)
                    sc.effect(self, st, self.ctx)
                    self.r.cleanup()

    def test_a_proven_uncommitted_transaction_does_not_need_synchronisation(self):
        st = self.start(SCENARIOS[1])
        self.hook.arm('catalog.written')                                        # dies before the rename: not committed
        with self.assertRaises(StoreError):
            SCENARIOS[1].op(self.r, self.ctx)
        self.hook.disarm()
        self.r.store.close()
        with self.failing_sync():
            st = self.r.reopen()
        self.assertFalse(st.snapshot().unreconciled)
        self.assertEqual(st.snapshot().state, 'ready')


if __name__ == '__main__':
    unittest.main()
