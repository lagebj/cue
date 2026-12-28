"""V4T T2 (F07): unknown transaction evidence is never read as the absence of a transaction. EVERY timing mutation, the one-way
enablement included, refuses while a pending transaction file is unreadable, malformed, of an unknown format, a valid unresolved
timing intent, or an uncertain commit; nothing is advanced, resolved or deleted by the refusal (recover() and reconcile() remain the
only authorities), and the mutation succeeds after a legitimate reconciliation. A timing intent under a format 1 catalog is not an
ordinary legacy transaction. Real temporary store; no appliance evidence."""
import errno
import os
import unittest

from cue.store import errors as E
from cue.store import fsio
from cue.store import schema as S
from cue.store.errors import StoreError
from tests.storerig import rd
from tests.timingstorerig import MODE, SONG, TimingRig

TXN = '77777777-7777-4777-8777-777777777777'


def put(path, data):
    with open(path, 'wb') as f:
        f.write(data)


class Base(unittest.TestCase):
    def setUp(self):
        self.r = TimingRig(enable=True)
        self.addCleanup(self.r.cleanup)
        self.r.observe(0)
        self.r.add_candidate(0)
        self.r.approve()
        self.r.observe(1)
        self.r.add_candidate(1)

    def ts(self):
        return self.r.store.catalog.timing.song(SONG)

    def pend(self, name=TXN + '.json'):
        return os.path.join(self.r.root, 'pending', name)

    def operations(self):
        """Every timing mutation, each built from the CURRENT state."""
        r, st = self.r, self.r.store
        ts = self.ts()
        cur = ts.current_candidate
        rv = ts.revisions[0]
        g = lambda: r.gen
        return {
            'observe': lambda: r.observe(7),
            'candidate': lambda: r.add_candidate(7),
            'approve': lambda: st.approve(SONG, song_revision_id='r1', candidate_id=cur.candidate_id, candidate_digest=cur.digest,
                                          working=dict(ts.working), **MODE, idle=True, expected_generation=g()),
            'retire': lambda: st.retire(SONG, rv.revision_id, **MODE, idle=True, expected_generation=g()),
            'return': lambda: st.return_to_revision(SONG, rv.revision_id, song_revision_id='r1', **MODE, idle=True,
                                                    expected_generation=g()),
            'discard': lambda: st.discard(SONG, observation=ts.observations[0].digest, **MODE, idle=True, expected_generation=g()),
            'reset': lambda: st.reset(SONG, reviewed=sorted({o.digest for o in ts.observations} | {c.digest for c in ts.candidates}),
                                      mode='management', authorised=True, idle=True, expected_generation=g()),
        }

    def snapshot_state(self):
        root = self.r.root
        files = {}
        for sub in ('pending', 'staging', 'objects'):
            for base, dirs, names in os.walk(os.path.join(root, sub)):
                for n in sorted(names):
                    files[os.path.relpath(os.path.join(base, n), root)] = rd(os.path.join(base, n))
                for n in sorted(dirs):
                    files[os.path.relpath(os.path.join(base, n), root) + '/'] = b''
        return rd(os.path.join(root, 'catalog.json')), files, self.r.gen

    def assert_all_refused_and_nothing_changed(self, code=E.TIMING_REFUSED):
        before = self.snapshot_state()
        for name, op in self.operations().items():
            with self.assertRaises(StoreError, msg=name) as c:
                op()
            self.assertIn(c.exception.code, (code, E.STORE_UNRECONCILED, E.COMMIT_UNCERTAIN), f'{name}: {c.exception.code}')
            self.assertEqual(self.snapshot_state(), before, f'{name} must change nothing')
        self.assertEqual(self.r.store.shared.ledger.pending()[0], 0)


class UnreadableEvidenceTests(Base):
    def test_a_malformed_intent_blocks_every_timing_mutation_and_is_preserved(self):
        put(self.pend(), b'this is not json')
        st = self.r.reopen()
        self.assertIn(E.PENDING_UNREADABLE, {p.code for p in st.snapshot().problems})
        self.assert_all_refused_and_nothing_changed()
        self.assertEqual(rd(self.pend()), b'this is not json')

    def test_an_intent_of_an_unknown_format_blocks_every_timing_mutation(self):
        put(self.pend(), fsio.dumps({'format': 99, 'kind': 'intent'}))
        self.r.reopen()
        self.assert_all_refused_and_nothing_changed()
        self.assertIn(b'"format":99', rd(self.pend()))

    def test_an_unreadable_file_blocks_every_timing_mutation(self):
        os.mkdir(self.pend())                                                    # not a regular file: cannot be read as an intent
        self.r.reopen()
        self.assert_all_refused_and_nothing_changed()
        self.assertTrue(os.path.isdir(self.pend()))

    def test_unreadable_evidence_added_while_the_store_is_open_is_noticed_without_a_decoded_intent(self):
        """The reproduction of the review: the problem list is degraded and no decoded intent exists."""
        put(self.pend(), b'\xff\xfe garbage')
        self.assertEqual(self.r.store._intents, [])
        self.assert_all_refused_and_nothing_changed()

    def test_the_enablement_is_refused_too(self):
        r = TimingRig()
        self.addCleanup(r.cleanup)
        put(os.path.join(r.root, 'pending', TXN + '.json'), b'garbage')
        r.reopen()
        gen = r.gen
        with self.assertRaises(StoreError) as c:
            r.enable()
        self.assertEqual(c.exception.code, E.TIMING_REFUSED)
        self.assertEqual((r.gen, r.store.catalog.timing), (gen, None))

    def test_a_catalog_generation_is_never_advanced_around_unresolved_evidence(self):
        put(self.pend(), b'x')
        self.r.reopen()
        gen = self.r.gen
        for op in self.operations().values():
            with self.assertRaises(StoreError):
                op()
        self.assertEqual(self.r.gen, gen)


class UnresolvedAndUncertainEvidenceTests(Base):
    def valid_intent(self):
        return S.Intent(TXN, 'observe', self.r.gen, 0, ())

    def test_a_valid_unresolved_timing_intent_blocks_until_recovery_resolves_it(self):
        st = self.r.store
        st._write_intent(self.valid_intent(), os.path.join(self.r.root, 'staging'), 'intent')
        self.assert_all_refused_and_nothing_changed()
        st.recover()                                                          # the one authority classifies it as abandoned residue
        self.assertFalse(os.path.exists(self.pend()))
        self.r.observe(9)                                                     # and a legitimate mutation now succeeds

    def test_a_mutation_succeeds_after_the_unreadable_evidence_is_legitimately_reconciled(self):
        put(self.pend(), b'garbage')
        self.r.reopen()
        self.assert_all_refused_and_nothing_changed()
        os.unlink(self.pend())                                                # the operator's explicit removal of the evidence
        st = self.r.reopen()
        st.recover()
        self.r.observe(9)
        self.assertEqual(len(self.ts().observations), 3)

    def test_an_uncertain_catalog_commit_blocks_every_timing_mutation_until_reconciled(self):
        real = fsio.fsync_dir
        state = {'fail': True}

        def failing(path):
            if state['fail'] and os.path.abspath(path) == os.path.abspath(self.r.root):
                raise OSError(errno.EIO, 'injected')
            return real(path)
        fsio.fsync_dir = failing
        try:
            with self.assertRaises(StoreError) as c:
                self.r.observe(9)
            self.assertEqual(c.exception.code, E.COMMIT_UNCERTAIN)
            self.assert_all_refused_and_nothing_changed(E.STORE_UNRECONCILED)
        finally:
            state['fail'] = False
            fsio.fsync_dir = real
        self.r.store.reconcile()
        self.r.observe(10)

    def test_a_timing_intent_under_a_format_1_catalog_is_not_an_ordinary_legacy_transaction(self):
        r = TimingRig()
        self.addCleanup(r.cleanup)
        it = S.Intent(TXN, 'observe', r.gen, 0, ())
        r.store._write_intent(it, os.path.join(r.root, 'staging'), 'intent')
        st = r.reopen()
        self.assertIn(E.PENDING_UNREADABLE, {p.code for p in st.snapshot().problems})
        self.assertTrue(os.path.exists(os.path.join(r.root, 'pending', TXN + '.json')))          # preserved as evidence
        with self.assertRaises(StoreError) as c:
            r.enable()
        self.assertEqual(c.exception.code, E.TIMING_REFUSED)
        st.recover()
        self.assertTrue(os.path.exists(os.path.join(r.root, 'pending', TXN + '.json')))          # recovery does not delete it either
        self.assertIsNone(r.store.catalog.timing)

    def test_a_legacy_intent_remains_valid_under_a_format_2_catalog(self):
        it = S.Intent(TXN, 'commit', self.r.gen, 0, ())
        self.r.store._write_intent(it, os.path.join(self.r.root, 'staging'), 'intent')
        st = self.r.reopen()
        self.assertNotIn(E.PENDING_UNREADABLE, {p.code for p in st.snapshot().problems})

    def test_a_format_2_intent_for_a_legacy_kind_and_the_reverse_do_not_decode(self):
        good = S.decode_intent(fsio.parse_json(S.encode_intent(S.Intent(TXN, 'observe', 1, 0, ()), self.r.store.store_id)),
                               self.r.store.store_id)
        self.assertEqual(good.kind, 'observe')
        raw = fsio.parse_json(S.encode_intent(S.Intent(TXN, 'observe', 1, 0, ()), self.r.store.store_id))
        raw['format'] = 1
        with self.assertRaises(StoreError):
            S.decode_intent(raw, self.r.store.store_id)
        raw = fsio.parse_json(S.encode_intent(S.Intent(TXN, 'commit', 1, 0, ()), self.r.store.store_id))
        raw['format'] = 2
        with self.assertRaises(StoreError):
            S.decode_intent(raw, self.r.store.store_id)


if __name__ == '__main__':
    unittest.main()
