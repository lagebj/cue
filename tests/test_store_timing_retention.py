"""V4T T2: the retention graph of timing material. Retained records are roots of exactly their documents; informational source
digests are not dependencies; retention fails closed on a missing, damaged, wrong-kind or invalid timing object; recovery never
collects a retained timing record; the catalog `objects` map equals exactly the roots. Real temporary store."""
import hashlib
import os
import unittest

from cue.domain import timing as T
from cue.store import errors as E
from cue.store import layout as L
from cue.store.store import derive_roots
from tests import timingrig as R
from tests.storerig import rd
from tests.timingstorerig import MODE, SONG, TimingRig


def put(path, data, mode='wb'):
    with open(path, mode) as f:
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

    def write_object(self, data: bytes) -> str:
        d = hashlib.sha256(data).hexdigest()
        p = os.path.join(self.r.root, 'objects', d)
        put(p, data)
        return d


class RootTests(Base):
    def test_every_record_roots_exactly_its_documents(self):
        roots = derive_roots(self.r.store.catalog, self.r.store.selection, ())
        ts = self.ts()
        for o in ts.observations:
            self.assertIn(f'timing-observation:{SONG}', roots[o.digest])
        for c in ts.candidates:
            self.assertIn(f'timing-candidate:{SONG}', roots[c.digest])
        for rv in ts.revisions:
            self.assertIn(f'timing-profile:{SONG}', roots[rv.profile_digest])
            self.assertIn(f'timing-revision:{SONG}', roots[rv.revision_digest])

    def test_the_catalog_objects_equal_exactly_the_roots_and_the_category_is_timing(self):
        cat = self.r.store.catalog
        self.assertEqual(set(cat.objects), set(derive_roots(cat, self.r.store.selection, ())))
        self.assertEqual({d for d, o in cat.objects.items() if o.category == 'timing'}, cat.timing.digests())

    def test_informational_source_digests_are_not_dependencies(self):
        info = {R.sha(1), R.sha(2)}               # the candidate lineage's `sources`
        self.assertFalse(info & set(self.r.store.catalog.objects))
        self.assertFalse(info & set(derive_roots(self.r.store.catalog, self.r.store.selection, ())))
        self.assertEqual(self.r.store.verify(), [])

    def test_an_in_flight_transaction_protects_its_documents_as_a_pending_root(self):
        from cue.store import schema as S
        d = self.write_object(b'in flight')
        roots = derive_roots(self.r.store.catalog, self.r.store.selection, [S.Intent('55555555-5555-4555-8555-555555555555', 'observe', 1, 0, (d,))])
        self.assertTrue(roots[d][0].startswith('pending:'))

    def test_the_audio_roots_are_unchanged_by_timing(self):
        cat = self.r.store.catalog
        audio = {d for d, o in cat.objects.items() if o.category != 'timing'}
        self.assertEqual(len(audio), 2)
        self.assertTrue(all(any(x.startswith(('asset:', 'song:')) for x in derive_roots(cat, None, ())[d]) for d in audio))


class NeverAutoCollectTests(Base):
    def test_recovery_never_collects_a_retained_timing_record_however_old(self):
        before = set(self.r.store.catalog.objects)
        for _ in range(2):
            self.r.store.recover()
            self.r.reopen()
        self.assertEqual(set(os.listdir(os.path.join(self.r.root, 'objects'))), before)
        self.assertEqual(self.r.store.verify(), [])

    def test_a_truly_unreferenced_object_is_collected_as_before(self):
        d = self.write_object(b'abandoned')
        rep = self.r.store.recover()
        self.assertEqual(rep.objects_removed, 1)
        self.assertFalse(os.path.exists(os.path.join(self.r.root, 'objects', d)))


class FailClosedTests(Base):
    """A retained timing object that is not what its record says makes retention fail closed: nothing is collected."""

    def stray(self):
        return self.write_object(b'would normally be collected')

    def damage(self, digest, how):
        p = os.path.join(self.r.root, 'objects', digest)
        os.chmod(p, 0o600)
        if how == 'missing':
            os.unlink(p)
        elif how == 'hash':
            data = bytearray(rd(p))
            data[10] ^= 1
            put(p, bytes(data))
        elif how == 'size':
            put(p, b' ', 'ab')
        elif how == 'kind':                            # a valid document of ANOTHER kind under this name's size: replace by content is hash-wrong
            raise AssertionError
        else:
            put(p, how)

    def assert_closed(self, digest, how, code_in):
        stray = self.stray()
        self.damage(digest, how)
        st = self.r.reopen()
        codes = {p.code for p in st.snapshot().problems}
        self.assertTrue(codes & code_in, (how, codes))
        self.assertTrue(os.path.exists(os.path.join(self.r.root, 'objects', stray)), f'{how}: collection must be refused')
        rep = st.recover()
        self.assertIsNotNone(rep.collection_refused, how)
        self.assertTrue(os.path.exists(os.path.join(self.r.root, 'objects', stray)))

    def test_missing(self):
        self.assert_closed(self.ts().observations[0].digest, 'missing', {E.OBJECT_MISSING})

    def test_hash_mismatch(self):
        self.assert_closed(self.ts().candidates[0].digest, 'hash', {E.OBJECT_CORRUPT, E.TIMING_DOCUMENT_INVALID})

    def test_wrong_size(self):
        self.assert_closed(self.ts().revisions[0].profile_digest, 'size', {E.OBJECT_SIZE})

    def test_the_right_hash_but_a_wrong_kind_is_invalid(self):
        """A document that decodes but is a CANDIDATE where the record says OBSERVATION: forged consistently into catalog and object."""
        import json
        from cue.store import fsio
        ts = self.ts()
        o = ts.observations[0]
        wrong = self.r.candidate(5)
        d = self.write_object(wrong)
        st = self.r.store
        st.close()
        doc = json.loads(rd(os.path.join(self.r.root, 'catalog.json')))
        rec = doc['timing']['songs'][SONG]['observations'][0]
        del doc['objects'][o.digest]
        rec['digest'] = d
        doc['objects'][d] = {'size': len(wrong), 'category': 'timing'}
        put(os.path.join(self.r.root, 'catalog.json'), fsio.dumps(doc))
        stray = self.stray()
        st = self.r.reopen()
        self.assertIn(E.TIMING_DOCUMENT_INVALID, {p.code for p in st.snapshot().problems})
        st.recover()
        self.assertTrue(os.path.exists(os.path.join(self.r.root, 'objects', stray)))

    def test_unparseable_and_unknown_schema_content_is_invalid(self):
        for k, junk in enumerate((b'not json at all', b'{"schema":99,"kind":"timing-observation"}')):
            r = TimingRig(enable=True)
            self.addCleanup(r.cleanup)
            r.observe(0)
            d = r.store.catalog.timing.song(SONG).observations[0].digest
            p = os.path.join(r.root, 'objects', d)
            junk = junk.ljust(len(rd(p)), b' ')
            os.chmod(p, 0o600)
            put(p, junk)
            st = r.reopen()
            self.assertTrue({p.code for p in st.snapshot().problems} & {E.OBJECT_CORRUPT, E.TIMING_DOCUMENT_INVALID}, k)

    def test_an_unreadable_root_refuses_collection(self):
        stray = self.stray()
        pend = os.path.join(self.r.root, 'pending', '66666666-6666-4666-8666-666666666666.json')
        put(pend, b'garbage')
        st = self.r.reopen()
        st.recover()
        self.assertTrue(os.path.exists(os.path.join(self.r.root, 'objects', stray)))
        self.assertTrue(os.path.exists(pend))

    def test_verify_reports_an_invalid_timing_document_by_name_of_the_problem(self):
        d = self.ts().observations[0].digest
        p = os.path.join(self.r.root, 'objects', d)
        os.chmod(p, 0o600)
        data = bytearray(rd(p))
        data[12] ^= 1
        put(p, bytes(data))
        probs = self.r.store.verify()
        self.assertTrue({x.code for x in probs} & {E.OBJECT_CORRUPT, E.TIMING_DOCUMENT_INVALID})


class InventoryTests(Base):
    def test_timing_objects_are_reported_in_their_own_category_and_usage(self):
        usage = self.r.store.usage_by_category()
        self.assertGreater(usage.get('timing', 0), 0)
        self.assertEqual(self.r.store.snapshot().timing, self.r.store.catalog.timing)

    def test_the_timing_category_is_placed_on_performance_storage_only_with_a_one_gib_ceiling(self):
        from cue.storage import domains as D
        from cue.storage import policy as P
        self.assertEqual(D.DEFAULT_PLACEMENT['timing'].new, (D.PERFORMANCE,))
        self.assertEqual(D.DEFAULT_PLACEMENT['timing'].resides, (D.PERFORMANCE,))
        self.assertEqual(P.Policy.build(0).categories['timing'].ceiling, 1 << 30)
        self.assertNotIn('timing', D.domain_categories(D.CREATIVE))


if __name__ == '__main__':
    unittest.main()
