"""V4T T2 second remediation (F12): ONE classification of transaction evidence guards EVERY generation-changing entry point (library
commit, build publication, activation, rollback, archival and the timing operations). Unknown is not absence: unreadable, malformed,
unknown-format or unresolved catalog-changing evidence refuses the mutation and nothing changes; a legitimate export intent protects its
closure and blocks nothing; residue of a CONFIRMED commit never blocks; reconciliation restores operations. Real temporary store with
real killed child processes; refusals leave catalog, selection, objects and evidence byte-identical."""
import os
import unittest

from cue.store import errors as E
from cue.store import fsio
from cue.store import schema as S
from cue.store.errors import StoreError
from cue.store.store import Store
from tests.storerig import Hook, Rig, baseline, die_at, rd, run_child, second_build
from tests.timingstorerig import TimingRig

TXN = '88888888-8888-4888-8888-888888888888'


def put(path, data):
    with open(path, 'wb') as f:
        f.write(data)


class Base(unittest.TestCase):
    def setUp(self):
        self.r = Rig()
        self.addCleanup(self.r.cleanup)
        self.b1 = baseline(self.r)
        self.b2 = second_build(self.r)

    def pend(self, name=TXN + '.json'):
        return os.path.join(self.r.root, 'pending', name)

    def state(self):
        root = self.r.root
        out = {}
        for sub in ('pending', 'staging', 'objects', 'builds'):
            for base, dirs, names in os.walk(os.path.join(root, sub)):
                for n in names:
                    out[os.path.relpath(os.path.join(base, n), root)] = rd(os.path.join(base, n))
        for n in ('catalog.json', 'selection.json'):
            p = os.path.join(root, n)
            if os.path.exists(p):
                out[n] = rd(p)
        return out

    def operations(self):
        st, r = self.r.store, self.r
        return {
            'commit_library': lambda: st.commit_library(sources=[r.source(41)]),
            'publish_build': lambda: st.publish_build('show'),
            'activate': lambda: st.activate(self.b2, idle=True),
            'rollback': lambda: st.rollback(idle=True),
            'archive_songs': lambda: st.archive_songs(['beta'], idle=True),
        }

    def assert_all_refused_unchanged(self):
        before = self.state()
        for name, op in self.operations().items():
            with self.assertRaises(StoreError, msg=name) as c:
                op()
            self.assertEqual(c.exception.code, E.STORE_UNRECONCILED, f'{name}: {c.exception.code} {c.exception.detail}')
            self.assertEqual(self.state(), before, f'{name} must change nothing')


class UnknownEvidenceBlocksEveryGenerationChangingOperationTests(Base):
    def test_unreadable_garbage_intent(self):
        put(self.pend(), b'\xff not json')
        self.r.reopen()
        self.assert_all_refused_unchanged()

    def test_unknown_intent_format(self):
        put(self.pend(), fsio.dumps({'format': 99, 'kind': 'intent'}))
        self.r.reopen()
        self.assert_all_refused_unchanged()

    def test_unreadable_evidence_discovered_while_the_store_is_open(self):
        put(self.pend(), b'garbage')
        self.assertEqual(self.r.store._intents, [])
        self.assert_all_refused_unchanged()

    def test_a_directory_in_the_pending_area(self):
        os.mkdir(self.pend())
        self.r.reopen()
        self.assert_all_refused_unchanged()

    def test_the_review_reproduction_an_ordinary_commit_cannot_advance_the_generation_around_unreadable_evidence(self):
        put(self.pend(), b'garbage')
        st = self.r.reopen()
        gen = st.catalog.generation
        with self.assertRaises(StoreError):
            st.commit_library(sources=[self.r.source(42)])
        self.assertEqual(st.catalog.generation, gen)

    def test_a_valid_unresolved_catalog_changing_intent_blocks_unrelated_changes_until_recovery(self):
        st = self.r.store
        st._write_intent(S.Intent(TXN, 'commit', st.catalog.generation, 0, ()), os.path.join(self.r.root, 'staging'), 'intent')
        self.assert_all_refused_unchanged()
        st.recover()                                                               # the one authority: abandoned technical residue
        self.assertFalse(os.path.exists(self.pend()))
        st.commit_library(sources=[self.r.source(43)])

    def test_a_timing_intent_under_a_format_1_catalog_is_invalid_evidence_and_nothing_migrates(self):
        t = TimingRig()
        self.addCleanup(t.cleanup)
        t.store._write_intent(S.Intent(TXN, 'observe', t.gen, 0, ()), os.path.join(t.root, 'staging'), 'intent')
        st = t.reopen()
        self.assertIn(E.PENDING_UNREADABLE, {p.code for p in st.snapshot().problems})
        with self.assertRaises(StoreError) as c:
            st.commit_library(sources=[t.source(44)])
        self.assertEqual(c.exception.code, E.STORE_UNRECONCILED)
        self.assertIsNone(st.catalog.timing)
        self.assertTrue(os.path.exists(os.path.join(t.root, 'pending', TXN + '.json')))

    def test_reconciliation_restores_normal_operations(self):
        put(self.pend(), b'garbage')
        self.r.reopen()
        self.assert_all_refused_unchanged()
        os.unlink(self.pend())                                                     # the operator's explicit disposal of the evidence
        st = self.r.reopen()
        st.recover()
        st.commit_library(sources=[self.r.source(45)])
        st.publish_build('show')


class KnownSafeEvidenceKeepsItsBehaviourTests(Base):
    def attempt(self, st):
        closure = sorted(st.catalog.objects)[:1]
        songs = [(s.song_id, 1, s.revisions[-1].revision_id) for s in st.catalog.library.songs[:1]]
        return st.begin_attempt(profile='full', scope='songs', setlist_id=None, songs=songs, closure=closure, export_id='e' * 8 + '-0000-4000-8000-000000000000',
                                media_id='m', media_label='L', clock='reliable'), closure

    def test_a_legitimate_active_export_intent_blocks_nothing_and_advances_no_generation(self):
        st = self.r.store
        gen = st.catalog.generation
        att, closure = self.attempt(st)
        self.assertEqual(st.catalog.generation, gen)
        st.commit_library(sources=[self.r.source(46)])                             # ordinary work proceeds during a backup
        st.publish_build('show')
        self.assertTrue(any(i.kind == 'export' for i in st._intents))

    def test_an_active_export_intent_still_protects_its_dependency_closure(self):
        st = self.r.store
        att, closure = self.attempt(st)
        self.assertTrue(any(i.kind == 'export' and set(closure) <= set(i.digests) for i in st._intents))
        st.recover()
        for d in closure:
            self.assertTrue(os.path.exists(st.objects.path(d)))

    def test_residue_of_a_confirmed_commit_whose_intent_could_not_be_cleared_does_not_block(self):
        h = Hook()
        r = Rig(fault=h)
        self.addCleanup(r.cleanup)
        baseline(r)
        h.arm('intent.clearing', 5)
        r.store.commit_library(sources=[r.source(47)])                             # committed durably; the intent stays behind
        h.disarm()
        self.assertEqual(len(os.listdir(os.path.join(r.root, 'pending'))), 1)
        r.store.commit_library(sources=[r.source(48)])                             # confirmed residue is not unresolved evidence


class KilledChildTests(Base):
    def test_an_abandoned_timing_transaction_is_never_misclassified_as_committed(self):
        t = TimingRig(enable=True)
        self.addCleanup(t.cleanup)
        obs = t.observation(0)
        gen = t.gen
        code = run_child(lambda: (setattr(t.store, 'fault', die_at('catalog.before')), setattr(t.store.objects, 'fault', die_at('catalog.before')),
                                  t.store.observe('alpha', obs, mode='rehearsal', authorised=True, expected_generation=gen)))
        self.assertEqual(code, 9)
        st = t.reopen()
        self.assertEqual(st.catalog.generation, gen)                                # the intent was abandoned, not committed
        self.assertTrue(st.catalog.timing.song('alpha').empty)
        st.recover()
        self.assertEqual(os.listdir(os.path.join(t.root, 'pending')), [])
        t.observe(1)                                                                # operations are normal again after recovery

    def test_an_unreadable_file_left_beside_a_killed_transaction_keeps_everything_refused_and_preserved(self):
        t = TimingRig(enable=True)
        self.addCleanup(t.cleanup)
        put(os.path.join(t.root, 'pending', TXN + '.json'), b'garbage')
        obs, gen = t.observation(0), t.gen

        def child():
            try:
                t.store.observe('alpha', obs, mode='rehearsal', authorised=True, expected_generation=gen)
            except StoreError:
                os._exit(4)                                                           # refused before anything was written
        self.assertEqual(run_child(child), 4)
        st = t.reopen()
        self.assertEqual(st.catalog.generation, gen)
        with self.assertRaises(StoreError):
            t.observe(2)
        self.assertEqual(rd(os.path.join(t.root, 'pending', TXN + '.json')), b'garbage')


class KnownEvidenceMustStillBeTheEvidenceTests(unittest.TestCase):
    """F14: a familiar filename is not evidence. A pending intent classified as safe (an export intent, or the residue of a commit
    confirmed durable) is safe only while its CURRENT bytes are the ones this store validated or wrote. Real filesystem; a real
    backup attempt creates the legitimate export intent."""

    def setUp(self):
        self.t = TimingRig(enable=True, songs=('alpha', 'beta'))
        self.addCleanup(self.t.cleanup)
        st = self.t.store
        song = st.catalog.library.songs[0]
        self.closure = sorted({a.digest.value for a in st.catalog.library.assets})[:1]
        st.begin_attempt(profile='performance', scope='songs', setlist_id=None, songs=[(song.song_id, 1, song.revisions[-1].revision_id)],
                         closure=self.closure, export_id='e' * 8 + '-0000-4000-8000-000000000000', media_id='m', media_label='L',
                         clock='reliable')
        names = os.listdir(os.path.join(self.t.root, 'pending'))
        self.assertEqual(len(names), 1)
        self.name = names[0]
        self.txn = self.name[:-5]
        self.path = os.path.join(self.t.root, 'pending', self.name)
        self.original = rd(self.path)

    def snapshot(self):
        root = self.t.root
        out = {}
        for sub in ('pending', 'objects', 'builds', 'receipts'):
            for base, _, names in os.walk(os.path.join(root, sub)):
                for n in names:
                    out[os.path.relpath(os.path.join(base, n), root)] = rd(os.path.join(base, n))
        for n in ('catalog.json', 'selection.json'):
            if os.path.exists(os.path.join(root, n)):
                out[n] = rd(os.path.join(root, n))
        return out

    def operations(self):
        t, st = self.t, self.t.store
        return {
            'timing observe': lambda: t.observe(0),
            'commit_library': lambda: st.commit_library(sources=[t.source(91)]),
            'publish_build': lambda: st.publish_build('nope'),
            'activate': lambda: st.activate('f' * 8 + '-0000-4000-8000-000000000000', idle=True),
            'rollback': lambda: st.rollback(idle=True),
            'archive_songs': lambda: st.archive_songs(['beta'], idle=True),
        }

    def assert_everything_refused(self, content):
        put(self.path, content)
        before = self.snapshot()
        gen = self.t.store.catalog.generation
        for name, op in self.operations().items():
            with self.assertRaises(StoreError, msg=name) as c:
                op()
            self.assertIn(c.exception.code, (E.STORE_UNRECONCILED, E.TIMING_REFUSED), f'{name} {c.exception.code} {c.exception.detail}')
            self.assertEqual(self.t.store.catalog.generation, gen, name)
            self.assertEqual(self.snapshot(), before, name)
        self.assertEqual(rd(self.path), content)                                    # preserved, not repaired or removed

    def intent(self, kind='export', store_id=None, txn=None, digests=None, gen=None):
        st = self.t.store
        return S.encode_intent(S.Intent(txn or self.txn, kind, st.catalog.generation if gen is None else gen, 0,
                                        tuple(self.closure if digests is None else digests)), store_id or st.store_id)

    def test_the_independent_reproduction_a_corrupted_known_export_intent_blocks_a_timing_mutation(self):
        put(self.path, b'\xff not an intent')
        gen = self.t.store.catalog.generation
        with self.assertRaises(StoreError):
            self.t.observe(0)
        self.assertEqual(self.t.store.catalog.generation, gen)
        self.assertEqual(rd(self.path), b'\xff not an intent')

    def test_the_corrupted_known_export_intent_blocks_every_generation_changing_operation(self):
        self.assert_everything_refused(b'garbage')

    def test_a_truncated_or_emptied_known_intent_is_refused(self):
        self.assert_everything_refused(self.original[:20])

    def test_a_valid_but_inconsistent_replacement_is_refused(self):
        self.assert_everything_refused(self.intent(digests=()))

    def test_a_different_transaction_kind_is_refused(self):
        self.assert_everything_refused(self.intent(kind='commit'))

    def test_a_different_base_generation_is_refused(self):
        self.assert_everything_refused(self.intent(gen=self.t.store.catalog.generation + 5))

    def test_an_incompatible_store_identity_is_refused(self):
        self.assert_everything_refused(self.intent(store_id='11111111-1111-4111-8111-111111111111'))

    def test_an_incompatible_transaction_identity_is_refused(self):
        self.assert_everything_refused(self.intent(txn='99999999-9999-4999-8999-999999999999'))

    def test_a_file_replaced_by_a_directory_is_refused(self):
        os.unlink(self.path)
        os.mkdir(self.path)
        with self.assertRaises(StoreError):
            self.t.observe(0)

    def test_a_legitimate_unchanged_export_intent_blocks_nothing_and_still_protects_its_closure(self):
        gen = self.t.store.catalog.generation
        self.t.observe(0)
        self.t.store.commit_library(sources=[self.t.source(92)])
        self.assertGreater(self.t.store.catalog.generation, gen)
        self.assertEqual(rd(self.path), self.original)
        self.t.store.recover()
        for d in self.closure:
            self.assertTrue(os.path.exists(self.t.store.objects.path(d)))

    def test_the_transaction_machinery_updating_its_own_intent_keeps_it_known(self):
        st = self.t.store
        newer = S.Intent(self.txn, 'export', st.catalog.generation, 0, tuple(self.closure))
        st._write_intent(newer, os.path.join(self.t.root, 'staging'), 'intent')
        self.assertEqual(rd(self.path), S.encode_intent(newer, st.store_id))
        self.t.observe(0)                                                          # the store's own rewrite is the current known evidence

    def test_reopening_with_the_untouched_intent_is_still_legitimate(self):
        self.t.reopen()                                  # recovery judges the abandoned attempt; ordinary work continues
        self.t.observe(0)

    def test_reconciliation_restores_operations_after_the_evidence_is_resolved(self):
        put(self.path, b'garbage')
        with self.assertRaises(StoreError):
            self.t.observe(0)
        os.unlink(self.path)                                                       # the operator's explicit disposal
        st = self.t.reopen()
        st.recover()
        self.t.observe(0)

    def test_previously_confirmed_durable_residue_that_is_later_corrupted_blocks_mutation(self):
        h = Hook()
        r = Rig(fault=h)
        self.addCleanup(r.cleanup)
        baseline(r)
        h.arm('intent.clearing', 5)
        r.store.commit_library(sources=[r.source(47)])                             # committed durably; the intent stays behind
        h.disarm()
        names = os.listdir(os.path.join(r.root, 'pending'))
        self.assertEqual(len(names), 1)
        r.store.commit_library(sources=[r.source(48)])                             # confirmed and unchanged residue is harmless
        path = os.path.join(r.root, 'pending', os.listdir(os.path.join(r.root, 'pending'))[0])
        before = rd(path)
        put(path, b'garbage')
        gen = r.store.catalog.generation
        with self.assertRaises(StoreError) as c:
            r.store.commit_library(sources=[r.source(49)])
        self.assertEqual(c.exception.code, E.STORE_UNRECONCILED)
        self.assertEqual(r.store.catalog.generation, gen)
        self.assertEqual(rd(path), b'garbage')
        self.assertNotEqual(before, b'garbage')

    def test_residue_replaced_by_a_different_valid_intent_is_refused(self):
        h = Hook()
        r = Rig(fault=h)
        self.addCleanup(r.cleanup)
        baseline(r)
        h.arm('intent.clearing', 5)
        r.store.commit_library(sources=[r.source(47)])
        h.disarm()
        name = os.listdir(os.path.join(r.root, 'pending'))[0]
        other = S.encode_intent(S.Intent(name[:-5], 'publish', 0, 0, ()), r.store.store_id)
        put(os.path.join(r.root, 'pending', name), other)
        with self.assertRaises(StoreError):
            r.store.commit_library(sources=[r.source(49)])


if __name__ == '__main__':
    unittest.main()
