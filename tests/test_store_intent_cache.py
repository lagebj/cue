"""V4T T3 housekeeping (the PR 35 independent review's non-blocking finding): `Store._intent_raw` is the exact-byte evidence that lets the
store notice a changed or corrupted pending intent (F14). It must describe PENDING and unresolved evidence only: an entry for a
transaction whose intent was safely cleared protects nothing and accumulated for the life of a long-running process. The cache must
converge on the outstanding evidence, WITHOUT a full recovery after every transaction and without any background work, and must never
drop evidence that is still needed. Real store, real files; the failures are injected."""
import errno
import os
import unittest

from cue.store import errors as E
from cue.store import schema as S
from cue.store.errors import StoreError
from tests.pinrig import PinRig
from tests.storerig import Hook, Rig, baseline, die_at, rd, run_child


def put(path, data):
    with open(path, 'wb') as f:
        f.write(data)


def pending_names(r):
    return sorted(n[:-5] for n in os.listdir(os.path.join(r.root, 'pending')))


class Base(unittest.TestCase):
    def setUp(self):
        self.h = Hook()
        self.r = PinRig(fault=self.h)
        self.addCleanup(self.r.cleanup)

    @property
    def st(self):
        return self.r.store

    def assertCacheIsExactlyTheOutstandingEvidence(self, where=''):
        st = self.st
        self.assertEqual(set(st._intent_raw), {i.txn for i in st._intents}, f'{where}: the cache and the known intents agree')
        self.assertLessEqual(set(st._intent_raw), set(pending_names(self.r)) | set(), f'{where}: nothing cached for a cleared file')

    def attempt(self, n=0):
        st = self.st
        song = st.catalog.library.songs[0]
        closure = sorted({a.digest.value for a in st.catalog.library.assets})[:1]
        return st.begin_attempt(profile='performance', scope='songs', setlist_id=None,
                                songs=[(song.song_id, 1, song.revisions[-1].revision_id)], closure=closure,
                                export_id=f'{n:08x}-0000-4000-8000-000000000000', media_id='m', media_label='L', clock='reliable')


class AccumulationTests(Base):
    def test_repeated_successful_transactions_leave_no_entries(self):
        st = self.st
        rec = self.r.approved('alpha', 0)
        for k in range(6):
            st.commit_library(sources=[self.r.source(60 + k)], expected_generation=self.r.gen)
            self.assertEqual(st._intent_raw, {}, f'library commit {k}')
        for k in range(4):
            if k % 2:
                self.r.publish(self.r.pin(rec))                         # a pinned build is published but never selectable in this release
                self.assertEqual(st._intent_raw, {}, f'pinned publication {k}')
            b = self.r.publish()
            self.assertEqual(st._intent_raw, {}, f'publication {k}')
            st.activate(b, idle=True)
            self.assertEqual(st._intent_raw, {}, f'activation {k}')
        st.rollback(idle=True)
        self.r.observe(5, song='alpha')
        self.assertEqual(st._intent_raw, {})
        self.assertEqual((st._intents, pending_names(self.r)), ([], []))

    def test_repeated_export_transactions_leave_no_entries(self):
        st = self.st
        for k in range(5):
            att = self.attempt(k)
            self.assertEqual(len(st._intent_raw), 1, 'an ACTIVE export keeps its evidence')
            self.assertCacheIsExactlyTheOutstandingEvidence(f'during export {k}')
            st.end_attempt(att['attempt'], status='cancelled')
            self.assertEqual(st._intent_raw, {}, f'finished export {k}')

    def test_the_cache_never_exceeds_the_pending_intents_across_a_mixed_history(self):
        st = self.st
        att = self.attempt(1)
        for k in range(3):
            st.commit_library(sources=[self.r.source(70 + k)], expected_generation=self.r.gen)
            self.assertCacheIsExactlyTheOutstandingEvidence(f'commit {k}')
        self.assertEqual(len(st._intent_raw), 1)                         # exactly the one active export
        st.end_attempt(att['attempt'], status='cancelled')
        self.assertEqual(st._intent_raw, {})

    def test_no_full_recovery_runs_after_a_successful_transaction(self):
        calls = []
        real = type(self.st).recover
        type(self.st).recover = lambda self, *a, **k: (calls.append(1), real(self, *a, **k))[1]
        try:
            self.st.commit_library(sources=[self.r.source(80)], expected_generation=self.r.gen)
            self.r.publish()
        finally:
            type(self.st).recover = real
        self.assertEqual(calls, [])
        self.assertEqual(self.st._intent_raw, {})


class FailedCleanupTests(Base):
    def test_a_failed_clearing_after_a_confirmed_commit_keeps_the_evidence_and_it_stays_protected(self):
        st = self.st
        real = os.unlink

        def failing(path, *a, **k):
            if str(path).endswith('.json') and os.sep + 'pending' + os.sep in str(path):
                raise OSError(errno.EIO, 'injected')
            return real(path, *a, **k)
        os.unlink = failing
        try:
            st.commit_library(sources=[self.r.source(81)], expected_generation=self.r.gen)
        finally:
            os.unlink = real
        (txn,) = pending_names(self.r)
        self.assertEqual(set(st._intent_raw), {txn}, 'the unresolved evidence keeps its exact bytes')
        self.assertIn(txn, st._durable_residue)
        # confirmed durable residue is protected: it blocks nothing while unchanged ...
        st.commit_library(sources=[self.r.source(82)], expected_generation=self.r.gen)
        # ... and a changed file is no longer the evidence that was validated
        path = os.path.join(self.r.root, 'pending', txn + '.json')
        put(path, rd(path).replace(b'"commit"', b'"commiT"'))
        with self.assertRaises(StoreError) as c:
            st.commit_library(sources=[self.r.source(83)], expected_generation=self.r.gen)
        self.assertEqual(c.exception.code, E.STORE_UNRECONCILED)
        self.assertEqual(set(st._intent_raw), {txn}, 'a refusal never drops the evidence it relies on')

    def test_recovery_converges_the_cache_on_what_is_outstanding(self):
        st = self.st
        real = os.unlink
        os.unlink = lambda path, *a, **k: (_ for _ in ()).throw(OSError(errno.EIO, 'injected')) \
            if str(path).endswith('.json') and os.sep + 'pending' + os.sep in str(path) else real(path, *a, **k)
        try:
            st.commit_library(sources=[self.r.source(84)], expected_generation=self.r.gen)
        finally:
            os.unlink = real
        self.assertEqual(len(st._intent_raw), 1)
        st.recover()
        self.assertEqual((st._intent_raw, st._intents, pending_names(self.r)), ({}, [], []))
        self.assertCacheIsExactlyTheOutstandingEvidence('after recover')

    def test_a_recovery_that_cannot_remove_an_abandoned_intent_keeps_its_entry_and_a_later_one_clears_it(self):
        from cue.store.store import Store
        from tests.storerig import shared_for
        self.st.close()
        code = run_child(lambda: Store.open(self.r.root, shared_for(self.r.tmp), fault=die_at('catalog.before')).commit_library(
            sources=[self.r.source(92)], expected_generation=self.r.gen))
        self.assertEqual(code, 9)
        real = os.unlink
        os.unlink = lambda path, *a, **k: (_ for _ in ()).throw(OSError(errno.EIO, 'injected')) \
            if str(path).endswith('.json') and os.sep + 'pending' + os.sep in str(path) else real(path, *a, **k)
        try:
            st = self.r.reopen()                                    # opening recovers; the file cannot be removed
            names = pending_names(self.r)
            self.assertEqual(len(names), 1)
            self.assertEqual(set(st._intent_raw), set(names), 'the unremoved abandoned intent is still known evidence')
            self.assertEqual({i.txn for i in st._intents}, set(names))
        finally:
            os.unlink = real
        st.recover()
        self.assertEqual((st._intent_raw, st._intents, pending_names(self.r)), ({}, [], []))

    def test_an_aborted_pre_commit_transaction_forgets_its_intent_once_the_file_is_gone(self):
        st = self.st
        self.h.arm('catalog.before', errno.EIO)
        with self.assertRaises(StoreError):
            st.commit_library(sources=[self.r.source(85)], expected_generation=self.r.gen)
        self.h.disarm()
        self.assertEqual((st._intent_raw, st._intents, pending_names(self.r)), ({}, [], []))

    def test_an_aborted_transaction_whose_file_cannot_be_removed_keeps_its_evidence(self):
        st = self.st
        real = os.unlink
        os.unlink = lambda path, *a, **k: (_ for _ in ()).throw(OSError(errno.EIO, 'injected')) \
            if str(path).endswith('.json') and os.sep + 'pending' + os.sep in str(path) else real(path, *a, **k)
        self.h.arm('catalog.before', errno.EIO)
        try:
            with self.assertRaises(StoreError):
                st.commit_library(sources=[self.r.source(86)], expected_generation=self.r.gen)
        finally:
            os.unlink = real
            self.h.disarm()
        names = pending_names(self.r)
        self.assertEqual(len(names), 1)
        self.assertEqual(set(st._intent_raw), set(names), 'the leftover intent is still the known evidence')
        st.recover()
        self.assertEqual(st._intent_raw, {})


class EvidenceStillProtectedTests(Base):
    def test_a_changed_active_export_intent_still_blocks_mutation_and_the_entry_survives_the_refusal(self):
        st = self.st
        self.attempt(3)
        (txn,) = pending_names(self.r)
        path = os.path.join(self.r.root, 'pending', txn + '.json')
        original = rd(path)
        put(path, original.replace(b'"export"', b'"exporT"'))
        for op in (lambda: st.commit_library(sources=[self.r.source(87)], expected_generation=self.r.gen), lambda: self.r.publish(),
                   lambda: st.rollback(idle=True)):
            with self.assertRaises(StoreError) as c:
                op()
            self.assertIn(c.exception.code, (E.STORE_UNRECONCILED, E.NO_PREVIOUS))
        self.assertEqual(st._intent_raw[txn], original)

    def test_an_unchanged_active_export_blocks_nothing_and_keeps_its_exact_bytes_until_it_ends(self):
        st = self.st
        att = self.attempt(4)
        (txn,) = pending_names(self.r)
        raw = rd(os.path.join(self.r.root, 'pending', txn + '.json'))
        st.commit_library(sources=[self.r.source(88)], expected_generation=self.r.gen)
        self.r.publish()
        self.assertEqual(st._intent_raw, {txn: raw})

    def test_an_uncertain_commit_keeps_every_outstanding_entry_until_it_is_reconciled(self):
        st = self.st
        real, state = __import__('cue.store.fsio', fromlist=['x']).fsync_dir, {'fail': True}
        from cue.store import fsio

        def failing(path):
            if state['fail'] and os.path.abspath(path) == os.path.abspath(self.r.root):
                raise OSError(errno.EIO, 'injected')
            return real(path)
        fsio.fsync_dir = failing
        try:
            with self.assertRaises(StoreError) as c:
                st.commit_library(sources=[self.r.source(89)], expected_generation=self.r.gen)
            self.assertEqual(c.exception.code, E.COMMIT_UNCERTAIN)
            (txn,) = pending_names(self.r)
            self.assertEqual(set(st._intent_raw), {txn}, 'an unconfirmed outcome keeps its evidence')
        finally:
            state['fail'] = False
            fsio.fsync_dir = real
        st.reconcile()
        self.assertEqual((st._intent_raw, pending_names(self.r)), ({}, []))

    def test_unreadable_evidence_is_never_cached_and_never_cleared_by_the_cache(self):
        put(os.path.join(self.r.root, 'pending', '99999999-9999-4999-8999-999999999999.json'), b'garbage')
        st = self.r.reopen()
        self.assertEqual(st._intent_raw, {})
        with self.assertRaises(StoreError):
            st.commit_library(sources=[self.r.source(90)], expected_generation=self.r.gen)

    def test_a_killed_transaction_is_recovered_and_the_cache_agrees_after_the_restart(self):
        self.st.close()
        from cue.store.store import Store
        from tests.storerig import shared_for
        code = run_child(lambda: Store.open(self.r.root, shared_for(self.r.tmp), fault=die_at('catalog.before')).commit_library(
            sources=[self.r.source(91)], expected_generation=self.r.gen))
        self.assertEqual(code, 9)
        st = self.r.reopen()
        self.assertEqual(set(st._intent_raw), set(pending_names(self.r)))
        st.recover()
        self.assertEqual((st._intent_raw, st._intents, pending_names(self.r)), ({}, [], []))


if __name__ == '__main__':
    unittest.main()
