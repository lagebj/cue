"""V4.2 E. Recovery. Real child processes die at EVERY durable transition boundary the real implementation announces;
ENOSPC is injected at EVERY physical write; corruption of every kind of committed file is detected. After each
interruption the store is an older valid committed state, a complete new committed state, or an explicit safe
recovery-required state; recovery is idempotent; committed musical content is never deleted."""
import errno
import os
import shutil
import stat
import unittest

from cue.store import errors as E
from cue.store import layout as L
from cue.store.errors import StoreError
from cue.store.store import Store
from tests.storerig import (Rig, Recorder, add_songs_and_setlist, audio, die_at, enospc_at, rd, run_child, shared_for,
                            sha, one_cue_song)
from cue.domain.model import Setlist


def baseline(r: Rig):
    """Committed state every scenario starts from: two retained songs, a published and ACTIVE build."""
    r.store.commit_library(sources=[r.source(1), r.source(2)],
                           edit=add_songs_and_setlist([('alpha', 'Alpha', 0), ('beta', 'Beta', 1)]))
    b1 = r.store.publish_build('show')
    r.store.activate(b1, idle=True)
    return b1


def op_commit(r):
    return lambda st: st.commit_library(sources=[r.source(3), r.source(4)],
                                        edit=lambda lib, new: lib.with_setlist(Setlist('two', 'Two', ('alpha', 'beta'))),
                                        pins_add=[sha(audio(1))])


def op_publish(r):
    return lambda st: st.publish_build('show')


def op_activate(r):
    def f(st):
        b2 = [b.build_id for b in st.snapshot().builds if b.build_id != st.snapshot().active][0]
        st.activate(b2, idle=True)
    return f


def op_rollback(r):
    return lambda st: st.rollback(idle=True)


class Scenario:
    """A fresh store at a committed baseline, plus whatever the operation under test needs published first."""

    def __init__(self, extra=None):
        self.r = Rig()
        self.b1 = baseline(self.r)
        if extra:
            extra(self.r)
        self.base = self.r.store.snapshot()
        self.r.store.close()

    def child(self, op, fault):
        def run():
            st = Store.open(self.r.root, shared_for(self.r.tmp), fault=fault)
            op(st)
        return run_child(run)

    def cleanup(self):
        shutil.rmtree(self.r.tmp, ignore_errors=True)


def second_build(r):
    r.store.commit_library(edit=lambda lib, new: lib.rename_song('beta', 'Beta (new)'))
    r.store.publish_build('show')


def two_selections(r):
    second_build(r)
    st = r.store
    b2 = [b.build_id for b in st.snapshot().builds if b.build_id != st.snapshot().active][0]
    st.activate(b2, idle=True)


OPS = {
    'commit_library': (None, op_commit),
    'publish_build': (None, op_publish),
    'activate': (second_build, op_activate),
    'rollback': (two_selections, op_rollback),
}


def boundaries_of(name):
    extra, mk = OPS[name]
    sc = Scenario(extra)
    try:
        sc.r.reopen()
        rec = Recorder()
        sc.r.store.fault = rec
        sc.r.store.objects.fault = rec
        mk(sc.r)(sc.r.store)
        return rec.boundaries()
    finally:
        sc.cleanup()


class DeathAtEveryBoundaryTests(unittest.TestCase):
    def check_invariants(self, sc, op_name, boundary, exit_code):
        r = sc.r
        st = r.reopen()
        where = f'{op_name} @ {boundary}'
        snap = st.snapshot()
        self.assertEqual(snap.state, 'ready', where)
        self.assertEqual(snap.problems, (), where)
        self.assertEqual(st.verify(), [], where)                       # every committed byte is intact
        self.assertEqual(snap.pending, (), where)
        self.assertEqual(os.listdir(os.path.join(r.root, 'staging')), [], where)
        self.assertEqual(os.listdir(os.path.join(r.root, 'pending')), [], where)
        # an older valid committed state or a complete new one: generation and selection each moved by 0 or 1
        self.assertIn(snap.generation, (sc.base.generation, sc.base.generation + 1), where)
        self.assertIn(snap.selection_seq, (sc.base.selection_seq, sc.base.selection_seq + 1), where)
        if snap.generation == sc.base.generation:
            self.assertEqual(snap.library, sc.base.library, where)
            self.assertEqual(snap.builds, sc.base.builds, where)
            self.assertEqual(set(os.listdir(os.path.join(r.root, 'objects'))), set(sc.base.objects), where)
            self.assertEqual(sorted(os.listdir(os.path.join(r.root, 'builds'))),
                             sorted(b.build_id + '.json' for b in sc.base.builds), where)   # no partial revision
        if snap.selection_seq == sc.base.selection_seq:
            self.assertEqual((snap.active, snap.previous), (sc.base.active, sc.base.previous), where)
        # committed musical content is never lost
        self.assertTrue(set(sc.base.objects) <= set(snap.objects), where)
        self.assertTrue({a.asset_id for a in sc.base.library.assets} <= {a.asset_id for a in snap.library.assets}, where)
        self.assertTrue({b.build_id for b in sc.base.builds} <= {b.build_id for b in snap.builds}, where)
        # a published build named by the selection is always one the catalog holds
        for role in (snap.active, snap.previous):
            if role:
                self.assertIn(role, {b.build_id for b in snap.builds}, where)
        # repeated recovery is idempotent and changes nothing
        again = st.recover()
        self.assertEqual((again.staging_removed, again.intents_cleared, again.builds_removed, again.objects_removed),
                         (0, 0, 0, 0), where)
        self.assertEqual(st.snapshot().revision, snap.revision, where)

    def run_op(self, name):
        names = boundaries_of(name)
        self.assertGreater(len(names), 8, name)
        for b in names:
            extra, mk = OPS[name]
            sc = Scenario(extra)
            try:
                code = sc.child(mk(sc.r), die_at(b))
                self.assertEqual(code, 9, f'{name} @ {b}: the child must die at its boundary, got {code}')
                self.check_invariants(sc, name, b, code)
            finally:
                sc.cleanup()
        return names

    def test_commit_library(self):
        names = self.run_op('commit_library')
        for expect in ('intent.renamed', 'object.staged', 'object.renamed', 'objects.durable', 'catalog.written',
                       'catalog.renamed', 'catalog.durable', 'intent.cleared'):
            self.assertIn(expect, names)

    def test_publish_build(self):
        names = self.run_op('publish_build')
        for expect in ('build.written', 'build.renamed', 'build.durable', 'catalog.renamed', 'intent.cleared'):
            self.assertIn(expect, names)

    def test_activate(self):
        names = self.run_op('activate')
        for expect in ('selection.written', 'selection.renamed', 'selection.durable', 'intent.cleared'):
            self.assertIn(expect, names)

    def test_rollback(self):
        self.run_op('rollback')

    def test_the_commit_point_is_exactly_the_rename(self):
        """Before the rename the old state; from the rename on the new state, whatever happens next."""
        for op, rename, field in (('commit_library', 'catalog.renamed', 'generation'),
                                  ('publish_build', 'catalog.renamed', 'generation'),
                                  ('activate', 'selection.renamed', 'selection_seq')):
            names = boundaries_of(op)
            at = names.index(rename)
            for b in names:
                extra, mk = OPS[op]
                sc = Scenario(extra)
                try:
                    sc.child(mk(sc.r), die_at(b))
                    snap = sc.r.reopen().snapshot()
                    moved = getattr(snap, field) > getattr(sc.base, field)
                    self.assertEqual(moved, names.index(b) >= at, f'{op} @ {b}')
                finally:
                    sc.cleanup()

    def test_initialisation_is_resumable_after_death_at_every_boundary(self):
        import tempfile
        tmp = tempfile.mkdtemp(prefix='cue-init-')
        self.addCleanup(shutil.rmtree, tmp, True)
        rec = Recorder()
        probe = os.path.join(tmp, 'probe')
        Store.open(probe, shared_for(tmp), create=True, fault=rec).close()
        names = rec.boundaries()
        self.assertIn('init.marker.renamed', names)
        for b in names:
            root = os.path.join(tmp, 'x-' + b.replace('.', '-').replace(':', '-'))
            code = run_child(lambda: Store.open(root, shared_for(tmp), create=True, fault=die_at(b)))
            self.assertEqual(code, 9, b)
            st = Store.open(root, shared_for(tmp), create=True)       # resumes, never adopts a foreign directory
            self.assertEqual((st.state, st.snapshot().generation), ('ready', 0), b)
            sid = st.store_id
            st.close()
            st = Store.open(root, shared_for(tmp))
            self.assertEqual(st.store_id, sid, b)
            st.close()


class EnospcAtEveryWriteTests(unittest.TestCase):
    def run_op(self, name):
        extra, mk = OPS[name]
        probe = Scenario(extra)
        try:
            probe.r.reopen()
            rec = enospc_at(10 ** 9)
            probe.r.store.fault = rec
            probe.r.store.objects.fault = rec
            mk(probe.r)(probe.r.store)
            writes = rec.count[0]
        finally:
            probe.cleanup()
        self.assertGreaterEqual(writes, 2, name)
        for i in range(writes):
            sc = Scenario(extra)
            try:
                st = sc.r.reopen()
                hook = enospc_at(i)
                st.fault = hook
                st.objects.fault = hook
                with self.assertRaises(StoreError, msg=f'{name} write {i}') as c:
                    mk(sc.r)(st)
                self.assertEqual(c.exception.code, E.STORAGE_FULL, f'{name} write {i}')
                snap = st.snapshot()
                # nothing committed, nothing exposed, nothing lost
                self.assertEqual((snap.generation, snap.selection_seq), (sc.base.generation, sc.base.selection_seq))
                self.assertEqual(st.verify(), [])
                self.assertEqual(os.listdir(os.path.join(sc.r.root, 'staging')), [], f'{name} write {i}')
                self.assertEqual(os.listdir(os.path.join(sc.r.root, 'pending')), [], f'{name} write {i}')
                self.assertEqual(set(os.listdir(os.path.join(sc.r.root, 'objects'))), set(sc.base.objects))
                # the reservation ended and the ledger is not left holding it
                self.assertEqual(sc.r.shared.ledger.pending()[0], 0, f'{name} write {i}')
                # the store still works afterwards
                st.fault = lambda n: None
                st.objects.fault = st.fault
                mk(sc.r)(st)
            finally:
                sc.cleanup()

    def test_commit_library(self):
        self.run_op('commit_library')

    def test_publish_build(self):
        self.run_op('publish_build')

    def test_activate(self):
        self.run_op('activate')

    def test_rollback(self):
        self.run_op('rollback')


class CorruptionTests(unittest.TestCase):
    def setUp(self):
        self.sc = Scenario(second_build)
        self.r = self.sc.r
        self.addCleanup(self.sc.cleanup)

    def damage(self, rel, fn):
        p = os.path.join(self.r.root, rel)
        os.chmod(p, 0o644)
        data = rd(p)
        with open(p, 'wb') as f:
            f.write(fn(data))

    def test_a_corrupt_object_is_reported_deterministically_and_nothing_is_deleted(self):
        d = sha(audio(1))
        self.damage('objects/' + d, lambda b: b'\x00' + b[1:])
        st = self.r.reopen()
        self.assertEqual(st.state, 'ready')                          # opening does not hash (cheap), verify does
        found = [(p.code, p.subject) for p in st.verify()]
        self.assertEqual(found, [(E.OBJECT_CORRUPT, d[:16])])
        self.assertEqual(found, [(p.code, p.subject) for p in st.verify()])    # deterministic
        self.assertEqual(st.collect().objects_removed, 0)
        self.assertTrue(os.path.exists(os.path.join(self.r.root, 'objects', d)))

    def test_a_missing_or_resized_object_is_a_problem_at_open(self):
        d = sha(audio(2))
        self.damage('objects/' + d, lambda b: b[:-1])
        st = self.r.reopen()
        self.assertEqual({p.code for p in st.snapshot().problems}, {E.OBJECT_SIZE})
        self.assertEqual(st.state, 'degraded')
        os.unlink(os.path.join(self.r.root, 'objects', d))
        st = self.r.reopen()
        self.assertEqual({p.code for p in st.snapshot().problems}, {E.OBJECT_MISSING})

    def test_a_corrupt_manifest_blocks_collection_and_selection_of_that_build_only(self):
        b = self.r.store.snapshot().builds[0].build_id
        self.damage('builds/' + b + '.json', lambda x: x.replace(b'Alpha', b'Alphx'))
        st = self.r.reopen()
        self.assertEqual(st.state, 'degraded')
        self.assertIn((E.BUILD_CORRUPT, b), {(p.code, p.subject) for p in st.snapshot().problems})
        self.assertIn('BUILD_CORRUPT', st.collect().collection_refused)
        self.assertTrue(os.path.exists(os.path.join(self.r.root, 'builds', b + '.json')))      # not deleted
        self.assertEqual(st.commit_library(sources=[self.r.source(40)]).generation, st.snapshot().generation)  # library still writable

    def test_a_dangling_selection_fails_closed_for_selection_and_collection(self):
        st = self.r.reopen()
        sel = os.path.join(self.r.root, 'selection.json')
        dangling = L.new_id()
        os.chmod(sel, 0o644)
        with open(sel, 'wb') as f:
            f.write(b'{"active":"%s","format":1,"kind":"selection","previous":null,"seq":9,"store_id":"%s"}'
                    % (dangling.encode(), st.store_id.encode()))
        st = self.r.reopen()
        self.assertIn(E.SELECTION_DANGLING, {p.code for p in st.snapshot().problems})
        self.assertIn('SELECTION_DANGLING', st.collect().collection_refused)
        self.assertEqual(st.collect().objects_removed, 0)
        self.assertEqual(rd(sel).count(dangling.encode()), 1)        # preserved, not "repaired"

    def test_a_corrupt_selection_refuses_selection_but_keeps_the_library(self):
        sel = os.path.join(self.r.root, 'selection.json')
        os.chmod(sel, 0o644)
        with open(sel, 'wb') as f:
            f.write(b'{garbage')
        st = self.r.reopen()
        self.assertEqual(st.snapshot().state, 'degraded')
        with self.assertRaises(StoreError) as c:
            st.rollback(idle=True)
        self.assertEqual(c.exception.code, E.STORE_UNAVAILABLE)
        self.assertEqual(rd(sel), b'{garbage')
        self.assertTrue(st.snapshot().library.songs)

    def test_a_corrupt_catalog_is_never_recreated(self):
        cat = os.path.join(self.r.root, 'catalog.json')
        os.chmod(cat, 0o644)
        with open(cat, 'wb') as f:
            f.write(b'\x00' * 10)
        before = sorted(os.listdir(os.path.join(self.r.root, 'objects')))
        st = self.r.reopen()
        self.assertEqual(st.state, 'unavailable')
        self.assertEqual(rd(cat), b'\x00' * 10)
        self.assertEqual(sorted(os.listdir(os.path.join(self.r.root, 'objects'))), before)
        self.assertEqual(st.collect().objects_removed, 0)

    def test_a_symlinked_layout_directory_is_unsafe_and_untouched(self):
        victim = os.path.join(self.r.tmp, 'victim')
        os.mkdir(victim)
        self.r.store.close()
        shutil.rmtree(os.path.join(self.r.root, 'builds'))
        os.symlink(victim, os.path.join(self.r.root, 'builds'))
        st = Store.open(self.r.root, shared_for(self.r.tmp))
        self.assertEqual(st.state, 'unavailable')
        self.assertIn(E.UNSAFE_LAYOUT, {p.code for p in st.snapshot().problems})
        self.assertEqual(os.listdir(victim), [])

    def test_an_unreadable_intent_is_kept_and_blocks_collection(self):
        self.r.store.close()
        junk = os.path.join(self.r.root, 'pending', L.new_id() + '.json')
        with open(junk, 'wb') as f:
            f.write(b'nonsense')
        st = Store.open(self.r.root, shared_for(self.r.tmp))
        self.assertIn(E.PENDING_UNREADABLE, {p.code for p in st.snapshot().problems})
        self.assertTrue(os.path.exists(junk))
        self.assertIn('PENDING_UNREADABLE', st.collect().collection_refused)


@unittest.skipIf(os.geteuid() == 0, 'file permissions do not stop root')
class FailedCleanupTests(unittest.TestCase):
    def test_a_failed_cleanup_is_reported_not_hidden_and_repeated_recovery_finishes_it(self):
        sc = Scenario()
        self.addCleanup(sc.cleanup)
        r = sc.r
        residue = os.path.join(r.root, 'staging', L.new_id())
        os.makedirs(os.path.join(residue, 'deep'))
        with open(os.path.join(residue, 'deep', 'x'), 'wb') as f:
            f.write(b'x' * 100)
        os.chmod(os.path.join(residue, 'deep'), stat.S_IRUSR | stat.S_IXUSR)
        self.addCleanup(lambda: os.path.exists(os.path.join(residue, 'deep')) and os.chmod(os.path.join(residue, 'deep'), 0o700))
        st = Store.open(r.root, shared_for(r.tmp))
        self.assertEqual(st.state, 'degraded')
        self.assertIn(E.CLEANUP_FAILED, {p.code for p in st.snapshot().problems})
        self.assertTrue(os.path.exists(residue))
        self.assertGreater(st.usage_by_category().get('temporary', 0), 0)        # the residue stays accounted
        os.chmod(os.path.join(residue, 'deep'), 0o700)
        rep = st.recover()
        self.assertFalse(os.path.exists(residue))
        self.assertEqual((st.state, rep.problems), ('ready', ()))
        self.assertEqual(st.recover().staging_removed, 0)


class BoundedResidueTests(unittest.TestCase):
    def test_repeated_failures_and_recoveries_leave_no_unbounded_technical_residue(self):
        sc = Scenario()
        self.addCleanup(sc.cleanup)
        r = sc.r
        st = r.reopen()
        led = r.shared.ledger
        for i in range(40):
            hook = enospc_at(i % 4)
            st.fault = hook
            st.objects.fault = hook
            with self.assertRaises(StoreError):
                st.commit_library(sources=[r.source(100 + i)])
        st.fault = st.objects.fault = lambda n: None
        self.assertEqual(os.listdir(os.path.join(r.root, 'staging')), [])
        self.assertEqual(os.listdir(os.path.join(r.root, 'pending')), [])
        self.assertEqual(set(os.listdir(os.path.join(r.root, 'objects'))), set(sc.base.objects))
        self.assertEqual(led.pending()[0], 0)
        self.assertLessEqual(len(led._unobserved), 64)
        for _ in range(3):
            st.recover()
        r.shared.collect()
        self.assertEqual(led.pending()[0], 0)
        usage = led.usage()
        self.assertEqual(sum(usage.values()), sum(st.usage_by_category().values()))   # accounting equals reality


if __name__ == '__main__':
    unittest.main()
