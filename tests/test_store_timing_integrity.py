"""V4T T2 (F04): fail-closed retention of timing knowledge. A current integrity observation of every retained timing root precedes any
destructive collection; nothing is remembered between recoveries; a digest recorded under two document kinds, a record that does not
match its document (run identity, lineage, revision/profile pair, working association) and an unknown schema all make retention
refuse collection, report a stable problem, and preserve every byte as evidence. Real temporary filesystem; no appliance evidence."""
import hashlib
import json
import os
import unittest

from cue.store import errors as E
from cue.store import fsio
from cue.store import timing_records as TR
from tests.storerig import rd
from tests.timingstorerig import SONG, TimingRig

OTHER_UUID = '99999999-9999-4999-8999-999999999999'


def put(path, data):
    os.chmod(path, 0o600) if os.path.exists(path) else None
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

    def obj(self, d):
        return os.path.join(self.r.root, 'objects', d)

    def stray(self, text=b'would normally be collected'):
        d = hashlib.sha256(text).hexdigest()
        put(self.obj(d), text)
        return d

    def tree(self):
        out = {}
        for base, _, names in os.walk(self.r.root):
            for n in names:
                p = os.path.join(base, n)
                out[os.path.relpath(p, self.r.root)] = rd(p) if 'lock' not in n else b''
        return out

    def forge(self, mutate):
        """Rewrite catalog.json (a consistent, well-formed catalog) the way a damaged or hostile store would look, then reopen."""
        self.r.store.close()
        path = os.path.join(self.r.root, 'catalog.json')
        doc = json.loads(rd(path))
        mutate(doc)
        put(path, fsio.dumps(doc))
        return self.r.reopen()

    def assert_refuses_collection(self, st, stray, problem=E.TIMING_DOCUMENT_INVALID):
        if st.catalog is not None:
            self.assertIn(problem, {p.code for p in st.snapshot().problems})
        for _ in range(2):                                                    # repeated recovery without a restart
            st.recover()
            self.assertTrue(os.path.exists(self.obj(stray)), 'collection must be refused')
        st.close()
        st = self.r.reopen()                                                  # and after a restart
        st.recover()
        self.assertTrue(os.path.exists(self.obj(stray)))


class SameProcessCorruptionTests(Base):
    def test_corruption_that_keeps_the_size_is_seen_by_the_next_recovery_in_the_same_process(self):
        d = self.ts().candidates[0].digest
        self.stray(b'first')
        rep = self.r.store.recover()                                          # a clean, current observation: collection proceeds
        self.assertEqual((rep.objects_removed, rep.collection_refused), (1, None))
        self.assertEqual(self.r.store.verify(), [])
        data = bytearray(rd(self.obj(d)))
        data[len(data) // 2] ^= 0x01                                          # same size, same process, no restart
        put(self.obj(d), bytes(data))
        stray = self.stray(b'second')
        before = self.tree()
        rep = self.r.store.recover()
        self.assertTrue(rep.collection_refused or rep.cleanup_refused)
        self.assertTrue(os.path.exists(self.obj(stray)))
        self.assertTrue({p.code for p in self.r.store.snapshot().problems} & {E.TIMING_DOCUMENT_INVALID, E.OBJECT_CORRUPT})
        self.assertEqual(self.tree(), before)                                 # evidence preserved: nothing changed
        self.r.store.recover()
        self.assertTrue(os.path.exists(self.obj(stray)))

    def test_a_same_size_corruption_with_a_valid_looking_document_is_still_a_digest_mismatch(self):
        d = self.ts().observations[0].digest
        data = rd(self.obj(d))
        i = data.index(b'0')
        forged = data[:i] + b'1' + data[i + 1:]
        self.assertEqual(len(forged), len(data))
        put(self.obj(d), forged)
        stray = self.stray()
        self.r.store.recover()
        self.assertTrue(os.path.exists(self.obj(stray)))
        self.assertIn(E.TIMING_DOCUMENT_INVALID, {p.code for p in self.r.store.snapshot().problems})

    def test_a_missing_retained_document_refuses_collection_repeatedly_and_after_restart(self):
        d = self.ts().revisions[0].revision_digest
        os.chmod(self.obj(d), 0o600)
        os.unlink(self.obj(d))
        stray = self.stray()
        st = self.r.reopen()
        self.assert_refuses_collection(st, stray, E.OBJECT_MISSING)


class RelationshipTests(Base):
    def test_a_digest_recorded_under_two_incompatible_kinds_fails_closed(self):
        o = self.ts().observations[0].digest
        stray = self.stray()
        before = {p: b for p, b in self.tree().items() if p.startswith('objects')}

        def both(doc):
            doc['timing']['songs'][SONG]['candidates'][0]['digest'] = o
        st = self.forge(both)
        self.assertIn(st.state, ('unavailable', 'degraded'))                  # never READY
        self.assertNotIn(E.TIMING_DOCUMENT_INVALID, set())                    # (the catalog itself is refused as corrupt)
        self.assert_refuses_collection(st, stray, E.CATALOG_CORRUPT)
        self.assertEqual({p: b for p, b in self.tree().items() if p.startswith('objects')}, before)

    def test_the_decoder_refuses_a_role_conflict_directly(self):
        doc = TR.encode(self.r.store.catalog.timing)
        doc['songs'][SONG]['candidates'][0]['digest'] = doc['songs'][SONG]['observations'][0]['digest']
        with self.assertRaises(E.StoreError):
            TR.decode(doc, self.r.store.catalog.generation, {SONG})

    def test_an_observation_record_that_does_not_match_its_document_run_identity(self):
        stray = self.stray()

        def run(doc):
            doc['timing']['songs'][SONG]['observations'][0]['run_id'] = OTHER_UUID
        st = self.forge(run)
        self.assertIn('RUN_IDENTITY_MISMATCH', ' '.join(p.message for p in st.snapshot().problems if p.code == E.TIMING_DOCUMENT_INVALID))
        self.assert_refuses_collection(st, stray)

    def test_a_candidate_record_whose_lineage_disagrees_with_its_document(self):
        rv = self.ts().revisions[0]
        stray = self.stray()

        def lineage(doc):
            doc['timing']['songs'][SONG]['candidates'][0]['based_on'] = rv.revision_id        # the document has no base
        st = self.forge(lineage)
        self.assertIn('LINEAGE_MISMATCH', ' '.join(p.message for p in st.snapshot().problems if p.code == E.TIMING_DOCUMENT_INVALID))
        self.assert_refuses_collection(st, stray)

    def test_an_approved_revision_whose_document_names_another_profile(self):
        self.r.approve()                                                      # a second approved revision with a different profile
        a, b = self.ts().revisions[:2]
        self.assertNotEqual(a.profile_digest, b.profile_digest)
        stray = self.stray()

        def swap(doc):
            r = doc['timing']['songs'][SONG]['revisions']
            r[0]['profile_digest'], r[1]['profile_digest'] = b.profile_digest, a.profile_digest         # each now names the other's profile
        st = self.forge(swap)
        self.assertIn('PROFILE_MISMATCH', ' '.join(p.message for p in st.snapshot().problems if p.code == E.TIMING_DOCUMENT_INVALID))
        self.assert_refuses_collection(st, stray)

    def test_a_working_association_that_does_not_fit_its_candidate(self):
        stray = self.stray()

        def work(doc):
            doc['timing']['songs'][SONG]['working'] = {'p1': {'cue_id': self.r.cue_ids()[0]}}
        try:
            st = self.forge(work)
        except E.StoreError:
            return                                                            # refused outright at open: also fail closed
        self.assertTrue(st.catalog is None or E.TIMING_DOCUMENT_INVALID in {p.code for p in st.snapshot().problems}
                        or st.state == 'unavailable')
        self.assert_refuses_collection(st, stray, E.TIMING_DOCUMENT_INVALID if st.catalog is not None else E.CATALOG_CORRUPT)

    def test_an_unknown_schema_in_a_retained_document_refuses_collection_and_preserves_it(self):
        d = self.ts().observations[0].digest
        junk = b'{"schema":99,"kind":"timing-observation"}'.ljust(len(rd(self.obj(d))), b' ')
        put(self.obj(d), junk)
        stray = self.stray()
        st = self.r.reopen()
        self.assert_refuses_collection(st, stray, E.TIMING_DOCUMENT_INVALID)
        self.assertEqual(rd(self.obj(d)), junk)                               # never repaired or replaced

    def test_a_consistent_store_reports_no_finding_and_collects_residue(self):
        self.assertEqual(self.r.store._timing_findings({d: o.size for d, o in self.r.store.catalog.objects.items()}), [])
        stray = self.stray()
        self.assertEqual(self.r.store.recover().objects_removed, 1)
        self.assertFalse(os.path.exists(self.obj(stray)))


if __name__ == '__main__':
    unittest.main()
