"""V4T T3: publication, activation and rollback of a build that pins timing under real child-process death at EVERY announced durability
boundary, injected EIO and ENOSPC, uncertain durability and failed cleanup. The existing transaction machine and fault points are reused;
nothing was weakened for the new operation. Real temporary filesystem; the disk failure is an injected errno, so this is not appliance
evidence (A21 and A22 stay NOT RUN)."""
import errno
import os
import shutil
import unittest

from cue.store import errors as E
from cue.store import fsio
from cue.store.errors import StoreError
from cue.store.store import Store
from tests.pinrig import POL, PinRig, timing_supported
from tests.storerig import Hook, Recorder, die_at, enospc_at, rd, run_child, shared_for


class Scenario:
    """A store with an approved revision, a retained plain build and (for selection scenarios) a pinned build, closed before the child runs."""

    def __init__(self, op):
        self.r = PinRig()
        self.rec = self.r.approved('alpha', 0)
        self.pin = self.r.pin(self.rec)
        self.decisions = self.r.decisions()
        self.plain = self.r.publish()
        self.pinned = self.r.publish(self.pin) if op in ('activate', 'rollback') else None
        if op == 'activate':
            self.r.store.activate(self.plain, idle=True)
        if op == 'rollback':
            with timing_supported():           # a historical selection (D-T3-1: this release would refuse it); the synthetic configuration is scoped
                self.r.store.activate(self.pinned, idle=True)
            self.r.store.activate(self.plain, idle=True)
        self.base = self.r.store.snapshot()
        self.base_cat = rd(os.path.join(self.r.root, 'catalog.json'))
        self.base_sel = rd(os.path.join(self.r.root, 'selection.json'))
        self.base_builds = sorted(os.listdir(os.path.join(self.r.root, 'builds')))
        self.op = {'publish': self.do_publish, 'activate': self.do_select(lambda st: st.activate(self.pinned, idle=True)),
                   'rollback': self.do_select(lambda st: st.rollback(idle=True))}[op]
        self.name = op
        self.r.store.close()

    @staticmethod
    def do_select(fn):
        """A selection that would otherwise be valid: only under the strictly scoped SYNTHETIC capability configuration, so the commit
        boundaries are exercised. Production never supports adaptive timing; the refusal itself is tested separately."""
        def run(st):
            with timing_supported():
                return fn(st)
        return run

    def do_publish(self, st):
        return st.publish_build('both', policy=POL, decisions=self.decisions, timing=[self.pin])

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
    def check(self, sc, where):
        r = sc.r
        st = r.reopen()
        snap = st.snapshot()
        self.assertEqual((snap.state, snap.problems), ('ready', ()), where)
        self.assertEqual(st.verify(), [], where)
        self.assertEqual((snap.pending, os.listdir(os.path.join(r.root, 'pending')), os.listdir(os.path.join(r.root, 'staging'))), ((), [], []), where)
        # a committed build is complete: every pin of every retained build verifies and both documents are retained roots of that build
        for rec in st.catalog.builds:
            pb = st.published_build(rec.build_id)
            self.assertEqual(st._pin_findings(pb), [], where)
            for p in pb.pins:
                self.assertTrue({p.revision_digest, p.profile_digest} <= set(rec.digests), where)
                self.assertTrue(all(f'build:{rec.build_id}' in st.references()[d] for d in (p.revision_digest, p.profile_digest)), where)
        self.assertEqual(set(os.listdir(os.path.join(r.root, 'objects'))), set(snap.objects), where)
        self.assertEqual(set(snap.objects), set(snap.roots), where)
        # no manifest outside the catalog's records: a failed publication leaves no orphan build file
        self.assertEqual(sorted(os.listdir(os.path.join(r.root, 'builds'))), sorted(b.build_id + '.json' for b in st.catalog.builds), where)
        again = st.recover()
        self.assertEqual((again.staging_removed, again.intents_cleared, again.objects_removed, again.builds_removed), (0, 0, 0, 0), where)
        self.assertEqual(st.snapshot().revision, snap.revision, where)
        # nothing silently active: the selection is the old one or the one complete new one, and a pinned build is never playable
        sel = st.selection
        for bid in (sel.active, sel.previous):
            if bid and st.published_build(bid).pins:
                self.assertEqual(snap.playback[bid][0], False, where)
        return snap


class DeathAtEveryBoundaryTests(Invariants):
    def test_publication_of_a_pinned_build_survives_a_killed_process_at_every_boundary(self):
        bounds = boundaries_of('publish')
        self.assertIn('catalog.before', bounds)
        for b in bounds:
            for nth in (1, 2):
                sc = Scenario('publish')
                try:
                    code = sc.child(die_at(b, nth))
                    self.assertIn(code, (0, 9), f'{b}#{nth}')
                    snap = self.check(sc, f'publish @ {b}#{nth}')
                    self.assertIn(snap.generation, (sc.base.generation, sc.base.generation + 1), b)
                    if snap.generation == sc.base.generation:
                        self.assertEqual(rd(os.path.join(sc.r.root, 'catalog.json')), sc.base_cat, b)      # the old catalog, byte for byte
                        self.assertEqual(sorted(os.listdir(os.path.join(sc.r.root, 'builds'))), sc.base_builds, b)
                    else:
                        new = [x for x in snap.builds if x.build_id not in (sc.plain,)][-1]
                        pb = sc.r.store.published_build(new.build_id)
                        self.assertEqual([(p.revision_id, p.revision_digest) for p in pb.pins], [(sc.rec.revision_id, sc.rec.revision_digest)], b)
                    self.assertEqual(rd(os.path.join(sc.r.root, 'selection.json')), sc.base_sel, b)       # publication never selects
                finally:
                    sc.cleanup()

    def test_a_death_after_the_catalog_rename_leaves_the_complete_build_and_before_it_none(self):
        sc = Scenario('publish')
        try:
            self.assertEqual(sc.child(die_at('catalog.renamed')), 9)
            self.assertEqual(self.check(sc, 'after').generation, sc.base.generation + 1)
        finally:
            sc.cleanup()
        sc = Scenario('publish')
        try:
            self.assertEqual(sc.child(die_at('catalog.before')), 9)
            self.assertEqual(self.check(sc, 'before').generation, sc.base.generation)
        finally:
            sc.cleanup()

    def test_activation_and_rollback_of_a_pinned_build_are_atomic_at_every_boundary(self):
        for name in ('activate', 'rollback'):
            for b in boundaries_of(name):
                sc = Scenario(name)
                try:
                    code = sc.child(die_at(b))
                    self.assertIn(code, (0, 9), f'{name} @ {b}')
                    snap = self.check(sc, f'{name} @ {b}')
                    self.assertIn(snap.selection_seq, (sc.base.selection_seq, sc.base.selection_seq + 1), b)
                    if snap.selection_seq == sc.base.selection_seq:
                        self.assertEqual(rd(os.path.join(sc.r.root, 'selection.json')), sc.base_sel, b)
                    self.assertEqual(rd(os.path.join(sc.r.root, 'catalog.json')), sc.base_cat, b)         # a selection never touches the catalog
                finally:
                    sc.cleanup()


class UnsupportedRefusalTests(unittest.TestCase):
    def test_the_production_refusal_reaches_no_selection_commit_boundary_and_changes_no_byte(self):
        for name in ('activate', 'rollback'):
            sc = Scenario(name)
            try:
                st = sc.r.reopen()
                rec = Recorder()
                st.fault = rec
                st.objects.fault = rec
                with self.assertRaises(StoreError) as c:
                    (lambda s: s.activate(sc.pinned, idle=True) if name == 'activate' else s.rollback(idle=True))(st)   # NO synthetic support
                self.assertEqual(c.exception.detail['reason'], 'CAPABILITY_UNSUPPORTED')
                self.assertFalse([b for b in rec.boundaries() if 'selection' in str(b) or 'staging' in str(b) or 'intent' in str(b)])
                self.assertEqual(rd(os.path.join(sc.r.root, 'selection.json')), sc.base_sel)
                self.assertEqual(rd(os.path.join(sc.r.root, 'catalog.json')), sc.base_cat)
                self.assertEqual(os.listdir(os.path.join(sc.r.root, 'pending')), [])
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

    def test_eio_at_every_boundary_is_nothing_committed_or_visibly_unconfirmed(self):
        for name in ('publish', 'activate', 'rollback'):
            for b in boundaries_of(name):
                h = Hook()
                h.arm(b, errno.EIO)
                sc, err = self.run_op(name, h)
                try:
                    if err is not None and err.code == E.COMMIT_UNCERTAIN:
                        self.assertTrue(sc.r.store.snapshot().unreconciled)
                        h.disarm()
                        sc.r.store.reconcile()
                    elif err is not None:
                        self.assertIn(err.code, (E.IO_FAILED, E.STORAGE_FULL), f'{name} @ {b}: {err.code}')
                    h.disarm()
                    snap = self.check(sc, f'{name} @ {b}')
                    if err is not None and err.code in (E.IO_FAILED, E.STORAGE_FULL):
                        self.assertEqual((snap.generation, snap.selection_seq), (sc.base.generation, sc.base.selection_seq), f'{name} @ {b}')
                finally:
                    sc.cleanup()

    def test_enospc_at_every_physical_write_commits_nothing_and_leaves_no_residue(self):
        for name in ('publish', 'activate'):
            n = 0
            while True:
                sc, err = self.run_op(name, enospc_at(n))
                try:
                    if err is None:
                        break
                    self.assertEqual(err.code, E.STORAGE_FULL, f'{name} write {n}')
                    snap = self.check(sc, f'{name} write {n}')
                    self.assertEqual((snap.generation, snap.selection_seq), (sc.base.generation, sc.base.selection_seq), f'{name} write {n}')
                    self.assertEqual(rd(os.path.join(sc.r.root, 'catalog.json')), sc.base_cat, name)
                finally:
                    sc.cleanup()
                n += 1
            self.assertGreater(n, 0, name)

    def test_a_failed_directory_sync_after_the_rename_is_uncertain_and_reconciles_to_the_complete_build(self):
        sc = Scenario('publish')
        try:
            st = sc.r.reopen()
            real, state = fsio.fsync_dir, {'fail': True}

            def failing(path):
                if state['fail'] and os.path.abspath(path) == os.path.abspath(sc.r.root):
                    raise OSError(errno.EIO, 'injected')
                return real(path)
            fsio.fsync_dir = failing
            try:
                with self.assertRaises(StoreError) as c:
                    sc.op(st)
                self.assertEqual(c.exception.code, E.COMMIT_UNCERTAIN)
                with self.assertRaises(StoreError) as c2:
                    sc.op(sc.r.store)                        # no publication, no timing write proceeds while the outcome is unconfirmed
                self.assertIn(c2.exception.code, (E.STORE_UNRECONCILED, E.COMMIT_UNCERTAIN))
            finally:
                state['fail'] = False
                fsio.fsync_dir = real
            sc.r.store.reconcile()
            self.assertEqual(self.check(sc, 'reconciled').generation, sc.base.generation + 1)
        finally:
            sc.cleanup()

    def test_a_cleanup_failure_after_the_commit_never_undoes_the_pinned_build(self):
        sc = Scenario('publish')
        try:
            st = sc.r.reopen()
            real = os.unlink

            def failing(path, *a, **k):
                if str(path).endswith('.json') and os.sep + 'pending' + os.sep in str(path):
                    raise OSError(errno.EIO, 'injected')
                return real(path, *a, **k)
            os.unlink = failing
            try:
                bid = sc.op(st)
            finally:
                os.unlink = real
            self.assertEqual(st.catalog.generation, sc.base.generation + 1)
            self.assertEqual(len(st.published_build(bid).pins), 1)
            self.assertIn(E.CLEANUP_FAILED, {p.code for p in st.snapshot().problems})
            st.recover()
            self.check(sc, 'cleanup failure')
        finally:
            sc.cleanup()


if __name__ == '__main__':
    unittest.main()
