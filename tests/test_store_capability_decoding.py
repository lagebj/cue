"""V4T T3 (PR 37 F07): untrusted persisted capability lists are validated in a SAFE order (container, length, element types, vocabulary,
canonical order, uniqueness, relationships) and every malformed representation is refused as STORE_CORRUPT through the existing
corruption machinery: no TypeError or ValueError may escape the decoding boundary, and nothing is coerced, dropped or normalised. The
real on-disk case keeps the corrupted bytes untouched."""
import json
import os
import unittest

from cue.domain import capabilities as CAP
from cue.store import errors as E
from cue.store import fsio
from cue.store import schema as S
from cue.store.errors import StoreError
from tests.pinrig import PinRig, tree

MALFORMED = {
    'dict element': [{}], 'nested list': [[]], 'mixed int and name': [1, 'adaptive_timing'], 'null element': [None],
    'boolean element': [True], 'invalid string': ['Bad Name'], 'empty string': [''], 'a bare string': 'adaptive_timing',
    'a mapping': {'adaptive_timing': 1}, 'null container': None, 'integer container': 7, 'duplicate': ['adaptive_timing', 'adaptive_timing'],
    'unsorted valid': ['legacy_cue', 'adaptive_timing'], 'too long': [f'cap{i:02d}' for i in range(CAP.MAX_REQUIRED + 1)],
    'float element': [1.5], 'nested dict in list': [['adaptive_timing']], 'bytes-like text': ['\x00'], 'over-long name': ['a' * 49],
}


class Base(unittest.TestCase):
    def setUp(self):
        self.r = PinRig()
        self.addCleanup(self.r.cleanup)
        self.rec = self.r.approved('alpha', 0)
        self.bid = self.r.publish(self.r.pin(self.rec))
        self.plain = self.r.publish()
        self.sid = self.r.store.store_id

    def doc(self, bid=None):
        return json.loads(self.r.build_bytes(bid or self.bid))


class DecodeBoundaryTests(Base):
    def corrupt(self, doc, bid=None, msg=''):
        with self.assertRaises(StoreError, msg=msg) as c:
            S.decode_build(doc, self.sid, bid or self.bid)
        self.assertEqual(c.exception.code, E.STORE_CORRUPT, msg)

    def test_every_malformed_stated_list_is_refused_as_corrupt_and_never_raises_a_python_error(self):
        for what, value in MALFORMED.items():
            d = self.doc()
            d['capabilities']['stated'] = value
            self.corrupt(d, msg='stated: ' + what)

    def test_every_malformed_required_list_is_refused_in_both_formats(self):
        for what, value in MALFORMED.items():
            for bid in (self.bid, self.plain):
                d = self.doc(bid)
                d['capabilities']['required'] = value
                self.corrupt(d, bid, 'required: ' + what)

    def test_missing_and_unexpected_fields_and_wrong_containers_are_refused(self):
        for mutate in (lambda c: c.pop('stated'), lambda c: c.pop('required'), lambda c: c.pop('reserved'),
                       lambda c: c.__setitem__('extra', []), lambda c: c.__setitem__('reserved', []), lambda c: c.__setitem__('reserved', None)):
            d = self.doc()
            mutate(d['capabilities'])
            self.corrupt(d)
        d = self.doc()
        d['capabilities'] = []
        self.corrupt(d)
        d['capabilities'] = None
        self.corrupt(d)

    def test_contradictory_derived_and_stated_requirements_are_refused(self):
        d = self.doc()
        d['capabilities']['stated'] = ['extra']                       # stated, so required would have to contain it
        self.corrupt(d)
        d = self.doc()
        d['capabilities']['required'] = ['adaptive_timing', 'extra', 'legacy_cue']
        self.corrupt(d)
        d = self.doc()
        d['capabilities']['required'] = ['legacy_cue']                # less than the pin derives
        self.corrupt(d)

    def test_the_canonical_documents_still_decode_and_format_1_semantics_are_unchanged(self):
        self.assertEqual(S.decode_build(self.doc(), self.sid, self.bid).stated, ())
        self.assertEqual(S.decode_build(self.doc(self.plain), self.sid, self.plain).required, ('legacy_cue',))
        d = self.doc(self.plain)
        d['capabilities']['stated'] = []
        self.corrupt(d, self.plain)

    def test_the_safe_validator_never_raises_whatever_it_is_given(self):
        for v in list(MALFORMED.values()) + [object(), (), ('legacy_cue',), ['legacy_cue'], [[1]], [{1: 2}], [b'x'], [frozenset()]]:
            self.assertIn(CAP.valid_names(v, 0), (True, False))
            self.assertIn(CAP.valid_capabilities(v, {}), (True, False))
        self.assertTrue(CAP.valid_names([], 0) and not CAP.valid_names([], 1))
        self.assertTrue(CAP.valid_names(['a', 'b']) and not CAP.valid_names(['b', 'a']) and not CAP.valid_names(['a', 'a']))


class OnDiskTests(Base):
    """The real failure: the manifest is replaced by malformed provenance and the catalog record is made to match its size and digest, so
    only schema validation (not a hash discrepancy) can detect it."""

    def plant(self, value, which='stated'):
        d = self.doc()
        d['capabilities'][which] = value
        data = fsio.dumps(d)
        path = os.path.join(self.r.root, 'builds', self.bid + '.json')
        os.chmod(path, 0o644)
        with open(path, 'wb') as f:
            f.write(data)
        cat = self.r.store.catalog
        recs = tuple(S.BuildRecord(b.build_id, b.setlist_id, fsio.sha256_bytes(data), len(data), b.library_generation, b.digests)
                     if b.build_id == self.bid else b for b in cat.builds)
        new = S.Catalog(cat.store_id, cat.generation, cat.library, cat.objects, recs, cat.pins, cat.extensions, cat.timing)
        cpath = os.path.join(self.r.root, 'catalog.json')
        os.chmod(cpath, 0o644)
        with open(cpath, 'wb') as f:
            f.write(S.encode_catalog(new))
        self.r.store.close()
        return data

    def test_each_malformed_value_is_detected_by_schema_validation_and_reopening_never_raises(self):
        for what in ('dict element', 'nested list', 'mixed int and name', 'null element'):
            with self.subTest(what):
                r = PinRig()
                self.addCleanup(r.cleanup)
                self.r = r
                rec = r.approved('alpha', 0)
                self.bid = r.publish(r.pin(rec))
                other = r.publish()
                before_objects = tree(os.path.join(r.root, 'objects'))
                data = self.plant(MALFORMED[what])
                st = r.reopen()                                          # must not raise
                pb, prob = st._load_build(self.bid)
                self.assertIsNone(pb)
                self.assertEqual(prob.code, E.BUILD_CORRUPT)             # the document, not a hash mismatch: its size and digest match
                self.assertEqual(st.catalog.build(self.bid).manifest_sha256, fsio.sha256_bytes(data))
                for call in (lambda: st.activate(self.bid, idle=True), lambda: st.prepare(self.bid)):
                    with self.assertRaises(StoreError):
                        call()
                self.assertNotEqual(st.readiness(self.bid)[0], 'prepared')
                self.assertEqual(st.readiness(other)[0] != 'damaged', True)
                self.assertTrue(any(self.bid in str(f) for f in st.verify()))
                with open(os.path.join(r.root, 'builds', self.bid + '.json'), 'rb') as f:
                    self.assertEqual(f.read(), data)                       # the corrupt bytes are evidence: never rewritten or repaired
                st.recover()
                with open(os.path.join(r.root, 'builds', self.bid + '.json'), 'rb') as f:
                    self.assertEqual(f.read(), data)
                self.assertEqual(tree(os.path.join(r.root, 'objects')), before_objects)       # nothing collected: the roots are still protected
                self.assertTrue(set(st.catalog.build(self.bid).digests) <= set(st.catalog.objects))

    def test_a_malformed_required_list_is_refused_the_same_way(self):
        data = self.plant([{}], 'required')
        st = self.r.reopen()
        pb, prob = st._load_build(self.bid)
        self.assertEqual((pb, prob.code), (None, E.BUILD_CORRUPT))
        with open(os.path.join(self.r.root, 'builds', self.bid + '.json'), 'rb') as f:
            self.assertEqual(f.read(), data)


if __name__ == '__main__':
    unittest.main()
