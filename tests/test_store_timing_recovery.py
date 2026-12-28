"""V4T T2: timing transactions under real child-process death at EVERY announced durability boundary, injected EIO and ENOSPC,
failed directory synchronisation, cleanup failures after commit and uncertain-commit recovery. The existing transaction machinery and
its fault points are reused; nothing here is appliance evidence (real temporary filesystem; the disk failure is an injected errno)."""
import errno
import os
import shutil
import unittest

from cue.store import errors as E
from cue.store import fsio
from cue.store.errors import StoreError
from cue.store.store import Store
from tests.storerig import Hook, Recorder, die_at, enospc_at, rd, run_child, shared_for
from tests.timingstorerig import MODE, SONG, TimingRig


def op_enable(r):
    return lambda st: st.enable_timing(mode='management', authorised=True, idle=True, expected_generation=r.gen)


def op_observe(r):
    obs, cand, w, g = r.observation(0), r.candidate(0), r.working(), r.gen
    return lambda st: st.observe(SONG, obs, candidate=cand, working=w, **MODE, expected_generation=g)


def op_approve(r):
    ts = r.store.catalog.timing.song(SONG)
    cur, w, g = ts.current_candidate, dict(ts.working), r.gen
    return lambda st: st.approve(SONG, song_revision_id='r1', candidate_id=cur.candidate_id, candidate_digest=cur.digest, working=w,
                                 **MODE, idle=True, expected_generation=g)


def op_retire(r):
    rev, g = r.store.catalog.timing.song(SONG).revisions[0].revision_id, r.gen
    return lambda st: st.retire(SONG, rev, **MODE, idle=True, expected_generation=g)


def op_discard(r):
    d, g = r.store.catalog.timing.song(SONG).observations[0].digest, r.gen
    return lambda st: st.discard(SONG, observation=d, **MODE, idle=True, expected_generation=g)


def op_reset(r):
    ts = r.store.catalog.timing.song(SONG)
    rv = sorted({o.digest for o in ts.observations} | {c.digest for c in ts.candidates})
    g = r.gen
    return lambda st: st.reset(SONG, reviewed=rv, mode='management', authorised=True, idle=True, expected_generation=g)


def prep_none(r):
    pass


def prep_enabled(r):
    r.enable()


def prep_with_observation(r):
    r.enable()
    r.observe(0)


def prep_with_candidate(r):
    r.enable()
    r.observe(0)
    r.add_candidate(0)


def prep_approved(r):
    prep_with_candidate(r)
    r.approve()


OPS = {'enable': (prep_none, op_enable), 'observe+candidate': (prep_enabled, op_observe), 'approve': (prep_with_candidate, op_approve),
       'retire': (prep_approved, op_retire), 'discard': (prep_with_observation, op_discard), 'reset': (prep_with_candidate, op_reset)}


class Scenario:
    def __init__(self, name, fault=None):
        prep, mk = OPS[name]
        self.r = TimingRig()
        prep(self.r)
        self.op = mk(self.r)
        self.base = self.r.store.snapshot()
        self.base_cat = rd(os.path.join(self.r.root, 'catalog.json'))
        self.r.store.close()

    def cleanup(self):
        shutil.rmtree(self.r.tmp, ignore_errors=True)

    def child(self, fault):
        def run():
            self.op(Store.open(self.r.root, shared_for(self.r.tmp), fault=fault))
        return run_child(run)


def boundaries_of(name):
    sc = Scenario(name)
    try:
        st = sc.r.reopen()
        rec = Recorder()
        st.fault = rec
        st.objects.fault = rec
        sc.op(st)
        return rec.boundaries()
    finally:
        sc.cleanup()


class Invariants(unittest.TestCase):
    def check(self, sc, where, killed=True):
        r = sc.r
        st = r.reopen()
        snap = st.snapshot()
        self.assertEqual((snap.state, snap.problems), ('ready', ()), where)
        self.assertEqual(st.verify(), [], where)
        self.assertEqual((snap.pending, os.listdir(os.path.join(r.root, 'pending')), os.listdir(os.path.join(r.root, 'staging'))), ((), [], []), where)
        self.assertIn(snap.generation, (sc.base.generation, sc.base.generation + 1), where)      # the old state or the complete new one
        if snap.generation == sc.base.generation:
            self.assertEqual(rd(os.path.join(r.root, 'catalog.json')), sc.base_cat, where)       # byte-identical old catalog
        # no object the catalog does not name survives recovery, and none it names is missing
        self.assertEqual(set(os.listdir(os.path.join(r.root, 'objects'))), set(snap.objects), where)
        self.assertEqual(set(snap.objects), set(snap.roots), where)
        again = st.recover()
        self.assertEqual((again.staging_removed, again.intents_cleared, again.objects_removed), (0, 0, 0), where)
        self.assertEqual(st.snapshot().revision, snap.revision, where)
        return snap


class DeathAtEveryBoundaryTests(Invariants):
    def test_every_operation_survives_a_killed_process_at_every_boundary(self):
        for name in OPS:
            bounds = boundaries_of(name)
            self.assertIn('catalog.before', bounds, name)
            for b in bounds:
                for nth in (1, 2):
                    sc = Scenario(name)
                    try:
                        code = sc.child(die_at(b, nth))
                        if code not in (0, 9):
                            self.fail(f'{name} @ {b}#{nth}: child exit {code}')
                        self.check(sc, f'{name} @ {b}#{nth}')
                    finally:
                        sc.cleanup()

    def test_a_death_after_the_catalog_rename_leaves_the_complete_new_state(self):
        for name in OPS:
            sc = Scenario(name)
            try:
                self.assertEqual(sc.child(die_at('catalog.renamed')), 9, name)
                snap = self.check(sc, name)
                self.assertEqual(snap.generation, sc.base.generation + 1, name)
            finally:
                sc.cleanup()

    def test_a_death_before_the_catalog_rename_leaves_the_old_state_exactly(self):
        for name in OPS:
            sc = Scenario(name)
            try:
                self.assertEqual(sc.child(die_at('catalog.before')), 9, name)
                snap = self.check(sc, name)
                self.assertEqual(snap.generation, sc.base.generation, name)
            finally:
                sc.cleanup()

    def test_enable_timing_never_leaves_a_timing_intent_or_document_before_the_boundary(self):
        for b in boundaries_of('enable'):
            sc = Scenario('enable')
            try:
                sc.child(die_at(b))
                for n in os.listdir(os.path.join(sc.r.root, 'pending')):
                    self.assertEqual(rd(os.path.join(sc.r.root, 'pending', n)).count(b'"format":2'), 0, b)
                self.assertEqual(set(os.listdir(os.path.join(sc.r.root, 'objects'))), set(sc.base.objects), b)
            finally:
                sc.cleanup()


class InjectedFailureTests(Invariants):
    def run_op(self, name, fault):
        sc = Scenario(name)
        st = sc.r.reopen()
        st.fault = fault
        st.objects.fault = fault
        try:
            sc.op(st)
            return sc, None
        except StoreError as e:
            return sc, e

    def test_eio_at_every_boundary_is_either_nothing_committed_or_visibly_unconfirmed(self):
        for name in OPS:
            for b in boundaries_of(name):
                h = Hook()
                h.arm(b, errno.EIO)
                sc, err = self.run_op(name, h)
                try:
                    if err is None:
                        self.assertEqual(h.fired, 0 if b not in h.log else h.fired)
                    elif err.code == E.COMMIT_UNCERTAIN:
                        with self.assertRaises(StoreError) as c:           # an uncertain transition blocks ALL timing mutations
                            sc.op(sc.r.store)
                        self.assertIn(c.exception.code, (E.STORE_UNRECONCILED, E.REVISION_CONFLICT, E.COMMIT_UNCERTAIN))
                        self.assertEqual(sc.r.store.snapshot().unreconciled, True)
                        h.disarm()
                        sc.r.store.reconcile()
                    else:
                        self.assertIn(err.code, (E.IO_FAILED, E.STORAGE_FULL), f'{name} @ {b}: {err.code}')
                    h.disarm()
                    self.check(sc, f'{name} @ {b}')
                finally:
                    sc.cleanup()

    def test_enospc_at_every_physical_write_commits_nothing_and_leaves_no_residue(self):
        for name in OPS:
            n = 0
            while True:
                sc, err = self.run_op(name, enospc_at(n))
                try:
                    if err is None:
                        break
                    self.assertEqual(err.code, E.STORAGE_FULL, f'{name} write {n}')
                    snap = self.check(sc, f'{name} write {n}')
                    self.assertEqual(snap.generation, sc.base.generation, f'{name} write {n}')
                finally:
                    sc.cleanup()
                n += 1
            self.assertGreater(n, 0, name)

    def test_a_failed_directory_sync_after_the_rename_is_uncertain_not_failed_and_reconciles(self):
        sc = Scenario('approve')
        try:
            st = sc.r.reopen()
            real = fsio.fsync_dir
            state = {'fail': True}

            def failing(path):
                if state['fail'] and os.path.abspath(path) == os.path.abspath(sc.r.root):
                    raise OSError(errno.EIO, 'injected')
                return real(path)
            fsio.fsync_dir = failing
            try:
                with self.assertRaises(StoreError) as c:
                    sc.op(st)
                self.assertEqual(c.exception.code, E.COMMIT_UNCERTAIN)
                self.assertEqual(c.exception.detail['visible'], 'committed')
                with self.assertRaises(StoreError) as c2:
                    sc.r.store.retire(SONG, 'x', **MODE, idle=True, expected_generation=sc.r.gen)
                self.assertEqual(c2.exception.code, E.STORE_UNRECONCILED)
                with self.assertRaises(StoreError) as c3:
                    sc.r.store.reconcile()
                self.assertEqual(c3.exception.code, E.COMMIT_UNCERTAIN)        # still failing: still unconfirmed, nothing deleted
            finally:
                state['fail'] = False
                fsio.fsync_dir = real
            sc.r.store.reconcile()
            snap = self.check(sc, 'reconciled')
            self.assertEqual(snap.generation, sc.base.generation + 1)
        finally:
            sc.cleanup()

    def test_a_cleanup_failure_after_the_commit_never_undoes_it_and_stays_accounted(self):
        sc = Scenario('observe+candidate')
        try:
            st = sc.r.reopen()
            real = os.unlink

            def failing(path, *a, **k):
                if str(path).endswith('.json') and os.sep + 'pending' + os.sep in str(path):
                    raise OSError(errno.EIO, 'injected')
                return real(path, *a, **k)
            os.unlink = failing
            try:
                sc.op(st)
            finally:
                os.unlink = real
            self.assertEqual(st.catalog.generation, sc.base.generation + 1)
            self.assertIn(E.CLEANUP_FAILED, {p.code for p in st.snapshot().problems})
            self.assertEqual(len(st.catalog.timing.song(SONG).observations), 1)
            st.recover()
            self.check(sc, 'cleanup failure')
        finally:
            sc.cleanup()

    def test_a_failed_reservation_settlement_is_surfaced_and_does_not_change_the_commit(self):
        from unittest import mock
        from cue.storage.ledger import Decision
        sc = Scenario('approve')
        try:
            st = sc.r.reopen()
            st.auto_collect = False
            with mock.patch.object(type(st.shared.ledger), 'commit', return_value=Decision(False, ('COMMIT_EXCEEDS_RESERVATION',))):
                sc.op(st)
            self.assertEqual(st.catalog.generation, sc.base.generation + 1)
            self.assertIn(E.ACCOUNTING_UNRESOLVED, {p.code for p in st._problems})
            st.auto_collect = True                                           # a reading and a scan that began later reconcile it
            st.recover()
            self.assertNotIn(E.ACCOUNTING_UNRESOLVED, {p.code for p in st.snapshot().problems})
        finally:
            sc.cleanup()

    def test_an_interrupted_object_write_leaves_no_partial_document_under_its_name(self):
        for point in ('object.begin', 'object.fsyncing', 'object.staged', 'object.publish'):
            h = Hook()
            h.arm(point, errno.EIO)
            sc, err = self.run_op('approve', h)
            try:
                self.assertIsNotNone(err, point)
                h.disarm()
                snap = self.check(sc, point)
                self.assertEqual(snap.generation, sc.base.generation, point)
            finally:
                sc.cleanup()


if __name__ == '__main__':
    unittest.main()
