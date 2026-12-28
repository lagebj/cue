"""V4T T3 (PR 37 F02): a published build can require `adaptive_timing` for two DIFFERENT reasons, and a format 2 build keeps both.
(1) a real dependency derived from its own timing pins; (2) an explicitly stated or inherited requirement, which is song provenance
that every later publication of those songs inherits (V4.3). The distinction is persisted in the immutable build, validated strictly and
used identically by admission (F15) and by later inspection, so nothing depends on process state, on whether another build still
exists or on a heuristic. Real temporary store."""
import dataclasses
import json
import unittest
from unittest import mock

from cue.domain import capabilities as CAP
from cue.domain.model import Setlist
from cue.store import errors as E
from cue.store import schema as S
from cue.store.errors import StoreError
from tests.pinrig import PinRig


class Base(unittest.TestCase):
    def setUp(self):
        self.r = PinRig()
        self.addCleanup(self.r.cleanup)
        self.rec = self.r.approved('alpha', 0)
        self.st.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('beta-only', 'B', ('beta',))).with_setlist(
            Setlist('alpha-only', 'A', ('alpha',))), expected_generation=self.r.gen)

    @property
    def st(self):
        return self.r.store

    def restore_opaque(self, setlist, required):
        pb = self.r.store.published_build(self.r.publish(setlist=setlist))
        return self.r.store.restore_build(setlist, [(e.song_id, e.revision.revision_id) for e in pb.build.entries],
                                          {a: {k: getattr(g, k) for k in S._GAIN_KEYS} for a, g in pb.gains.items()},
                                          dataclasses.asdict(pb.policy), required=tuple(required), reserved=None)

    def required(self, bid):
        return self.r.store.published_build(bid).required

    def doc(self, bid):
        return json.loads(self.r.build_bytes(bid))


class ProvenanceTests(Base):
    def alpha_beta(self):
        self.restore_opaque('beta-only', ('adaptive_timing',))                    # a stated requirement WITHOUT any timing pin
        return self.r.publish(self.r.pin(self.rec))                                # Alpha and Beta, a genuine pin for Alpha

    def test_the_review_reproduction_the_stated_requirement_survives_a_pinned_publication(self):
        both = self.alpha_beta()
        self.assertIn('adaptive_timing', self.required(both))
        alone = self.r.publish(setlist='alpha-only')
        self.assertIn('adaptive_timing', self.required(alone))                     # the inherited requirement is NOT lost
        pb = self.r.store.published_build(alone)
        self.assertEqual(pb.pins, ())
        from cue.store.store import playback_support
        self.assertEqual(playback_support(pb.build, pb.required)[0], False)

    def test_it_survives_a_restart_and_a_later_publication(self):
        self.alpha_beta()
        alone = self.r.publish(setlist='alpha-only')
        st = self.r.reopen()
        self.assertIn('adaptive_timing', st.published_build(alone).required)
        later = self.r.publish(setlist='alpha-only')
        self.assertIn('adaptive_timing', st.published_build(later).required)

    def test_both_reasons_are_persisted_in_the_format_2_build(self):
        both = self.alpha_beta()
        c = self.doc(both)['capabilities']
        self.assertEqual(sorted(c), ['required', 'reserved', 'stated'])
        self.assertIn('adaptive_timing', c['stated'])
        self.assertEqual(self.doc(both)['format'], 2)
        self.assertEqual(self.r.store.published_build(both).stated, tuple(c['stated']))

    def test_a_requirement_derived_only_from_the_pin_does_not_contaminate_later_timing_independent_publication(self):
        pinned = self.r.publish(self.r.pin(self.rec))
        self.assertEqual(self.doc(pinned)['capabilities']['stated'], [])
        self.assertIn('adaptive_timing', self.required(pinned))
        alone = self.r.publish(setlist='alpha-only')
        self.assertEqual(self.required(alone), ('legacy_cue',))
        self.assertEqual(self.doc(alone)['format'], 1)

    def test_transitive_provenance_stays_correct_across_publications(self):
        self.alpha_beta()
        a1 = self.r.publish(setlist='alpha-only')
        again = self.r.publish(self.r.pin(self.rec), setlist='alpha-only')           # pinned again, and it also inherits the stated requirement
        self.assertIn('adaptive_timing', self.doc(again)['capabilities']['stated'])
        a2 = self.r.publish(setlist='alpha-only')
        self.assertIn('adaptive_timing', self.required(a2))
        self.assertIn('adaptive_timing', self.required(a1))

    def test_the_persisted_build_alone_carries_the_provenance_without_consulting_the_originating_build(self):
        both = self.alpha_beta()
        st = self.r.reopen()
        pb = st.published_build(both)                       # nothing but the immutable document: no process state, no other build, no library
        self.assertIn('adaptive_timing', CAP.provenance(pb.required, pb.pins, pb.stated))
        self.assertEqual(pb.stated, ('adaptive_timing',))
        # a later pinned publication of Alpha alone inherits the stated requirement too
        twin = self.r.publish(self.r.pin(self.rec), setlist='alpha-only')
        tb = st.published_build(twin)
        self.assertIn('adaptive_timing', tb.stated)          # still stated: alpha is a song of the combined build whose requirement it inherits

    def test_unknown_capabilities_and_reserved_metadata_keep_their_semantics_next_to_pins(self):
        self.restore_opaque('beta-only', ('future_cap',))
        both = self.r.publish(self.r.pin(self.rec))
        self.assertIn('future_cap', self.doc(both)['capabilities']['stated'])
        self.assertIn('future_cap', self.required(self.r.publish(setlist='alpha-only')))
        self.assertEqual(self.r.store.published_build(both).required, ('adaptive_timing', 'future_cap', 'legacy_cue'))

    def test_the_provenance_judged_by_admission_is_the_provenance_the_committed_build_carries(self):
        self.alpha_beta()
        seen = []
        real = type(self.r.store)._guard_build_for_timing

        def spy(this, old, new, bid, build, caps, reserved):
            seen.append(tuple(sorted(c for c in caps)))
            return real(this, old, new, bid, build, caps, reserved)
        with mock.patch.object(type(self.r.store), '_guard_build_for_timing', spy):
            bid = self.r.publish(self.r.pin(self.rec))
        pb = self.r.store.published_build(bid)
        self.assertEqual(seen[-1], tuple(sorted(CAP.provenance(pb.required, pb.pins, pb.stated))))
        later, _ = self.r.store._inherited_capabilities(['alpha'], self.r.store.catalog)
        self.assertEqual(set(later), set(CAP.unsupported(CAP.provenance(pb.required, pb.pins, pb.stated))) | {'adaptive_timing'})


class StrictFormatTests(Base):
    def setUp(self):
        super().setUp()
        self.bid = self.r.publish(self.r.pin(self.rec))

    def decode(self, mutate):
        doc = self.doc(self.bid)
        mutate(doc)
        return S.decode_build(doc, self.r.store.store_id, self.bid)

    def refused(self, mutate):
        with self.assertRaises(StoreError):
            self.decode(mutate)

    def test_the_canonical_document_decodes(self):
        self.assertEqual(self.decode(lambda d: None).stated, ())

    def test_malformed_or_contradictory_provenance_is_refused(self):
        def put(k, v):
            return lambda d: d['capabilities'].__setitem__(k, v)
        self.refused(lambda d: d['capabilities'].pop('stated'))                       # format 2 requires the field
        self.refused(put('stated', ['zzz']))                                          # stated, but not required
        self.refused(put('stated', ['legacy_cue', 'adaptive_timing', 'adaptive_timing']))
        self.refused(put('stated', ['legacy_cue', 'adaptive_timing']))             # unsorted
        self.refused(put('stated', 'adaptive_timing'))
        self.refused(put('stated', ['Bad Name']))
        self.refused(put('required', ['adaptive_timing', 'extra', 'legacy_cue']))     # required more than stated plus derived
        self.refused(put('required', ['legacy_cue']))                                 # required less than the pin needs
        self.refused(lambda d: d['capabilities'].__setitem__('derived', []))          # unknown key

    def test_a_format_1_build_has_no_stated_field_and_is_byte_identical(self):
        plain = self.r.publish()
        c = self.doc(plain)['capabilities']
        self.assertEqual(sorted(c), ['required', 'reserved'])
        doc = self.doc(plain)
        doc['capabilities']['stated'] = []
        with self.assertRaises(StoreError):
            S.decode_build(doc, self.r.store.store_id, plain)


if __name__ == '__main__':
    unittest.main()
