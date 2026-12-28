"""V4T T1 remediation: passage-only knowledge (optional p0), portable observation attribution and the bounded evidence span.

Pure tests over synthetic documents: no store, archive, estimator, audio or hardware. Nothing here is hardware evidence and nothing
tests learning or playback, which are later work packages."""
import copy
import dataclasses
import unittest

from cue.domain import timing as T
from tests import timingrig as R


def refused(tc, code, fn, *a, **kw):
    with tc.assertRaises(T.TimingError) as cm:
        fn(*a, **kw)
    tc.assertEqual(cm.exception.code, code, str(cm.exception))
    return cm.exception


def refused_bytes(tc, doc_dict, code):
    return refused(tc, code, T.decode_document, R.raw(doc_dict))


class PassageOnlyKnowledgeTests(unittest.TestCase):
    def setUp(self):
        self.lib = R.library()
        self.st = T.song_revision_structure(self.lib, 'alpha', 'r1')
        self.docs = R.passage_only_documents()

    def test_every_kind_round_trips_with_specific_passages_and_no_whole_song_passage(self):
        for kind, d in self.docs.items():
            with self.subTest(kind=kind):
                data = T.encode_document(d)
                self.assertEqual(T.decode_document(data, expected_kind=kind), d)
                self.assertNotIn(b'"p0"', data)                                   # nothing was synthesised

    def test_one_passage_and_several_passages_without_p0_are_valid_observations(self):
        one = R.observation(attribution=R.attribution(('p3',), (1,), self.st.digest, 2), passages=R.passage_only(('p3',)))
        several = R.observation(attribution=R.attribution(('p1', 'p5', 'p9'), (0, 1, 1), self.st.digest, 2),
                                passages=R.passage_only(('p1', 'p5', 'p9')))
        for o in (one, several):
            self.assertEqual(T.decode_document(T.encode_document(o)), o)
            self.assertEqual(o.attribution.scope, 'passages')
            self.assertNotIn('p0', o.attribution.keys)

    def test_an_empty_passage_collection_is_refused_in_every_kind(self):
        for kind, d in R.all_documents().items():
            if kind == T.REVISION:
                continue
            doc = R.document_dict(d)
            doc['passages'] = []
            if kind == T.OBSERVATION:
                doc['attribution']['associations'] = []
            with self.subTest(kind=kind):
                refused_bytes(self, doc, T.MISSING_PASSAGES if kind != T.OBSERVATION else T.INVALID_ASSOCIATION)
        refused(self, T.MISSING_PASSAGES, R.profile, passages=())
        refused(self, T.MISSING_PASSAGES, R.candidate, passages=())

    def test_a_candidate_from_passage_only_evidence_and_an_approved_passage_only_profile(self):
        cand, prof = self.docs[T.CANDIDATE], self.docs[T.PROFILE]
        self.assertEqual(cand.passages, prof.passages)
        self.assertNotIn('p0', prof.passage_keys)
        self.assertNotEqual(T.document_digest(cand), T.document_digest(prof))        # different kinds, different documents

    def test_a_passage_only_revision_verifies_and_exposes_no_whole_song_knowledge(self):
        rev, prof = self.docs[T.REVISION], self.docs[T.PROFILE]
        pb, rb = T.encode_document(prof), T.encode_document(rev)
        m = T.verify_approved_meaning(revision_bytes=rb, expected_revision_digest=T.content_digest(rb),
                                      profile_lookup={T.content_digest(pb): pb}.get, library=self.lib, song_id='alpha', song_revision_id='r1')
        self.assertEqual([a.key for a in m.revision.associations], ['p1', 'p2'])
        self.assertIsNone(m.whole_song)                                               # no invented song-level prior
        self.assertEqual([p.key for p in m.passages_for_cue(0)], ['p1'])
        self.assertEqual([p.key for p in m.passages_for_cue(1)], ['p2'])

    def test_a_full_song_profile_with_p0_still_verifies_and_exposes_p0(self):
        d = R.all_documents()
        pb, rb = T.encode_document(d[T.PROFILE]), T.encode_document(d[T.REVISION])
        m = T.verify_approved_meaning(revision_bytes=rb, expected_revision_digest=T.content_digest(rb),
                                      profile_lookup={T.content_digest(pb): pb}.get, library=self.lib, song_id='alpha', song_revision_id='r1')
        self.assertEqual(m.whole_song.key, 'p0')
        self.assertEqual(m.whole_song.opening.tempo_mbpm, 120_000)

    def verify_with(self, prof, rev):
        pb, rb = T.encode_document(prof), T.encode_document(rev)
        return T.verify_approved_meaning(revision_bytes=rb, expected_revision_digest=T.content_digest(rb),
                                         profile_lookup={T.content_digest(pb): pb}.get, library=self.lib, song_id='alpha', song_revision_id='r1')

    def test_associations_must_cover_exactly_the_passages_present(self):
        prof = self.docs[T.PROFILE]
        digest = T.document_digest(prof)
        for label, keys, ords in (('unexpected p0 association', ('p0', 'p1', 'p2'), (None, 0, 1)),
                                  ('missing a passage', ('p1',), (0,)),
                                  ('extra passage', ('p1', 'p2', 'p3'), (0, 1, 1)),
                                  ('different passage', ('p1', 'p3'), (0, 1))):
            with self.subTest(label):
                rev = R.revision(digest, self.st.digest, 2, associations=R.associations(keys, ords))
                refused(self, T.INVALID_ASSOCIATION, self.verify_with, prof, rev)

    def test_p0_in_the_profile_requires_its_null_association_and_other_passages_need_a_valid_ordinal(self):
        full = R.profile()
        digest = T.document_digest(full)
        no_p0 = R.revision(digest, self.st.digest, 2, associations=R.associations(('p1', 'p2'), (0, 1)))
        refused(self, T.INVALID_ASSOCIATION, self.verify_with, full, no_p0)
        refused(self, T.INVALID_ASSOCIATION, R.revision, digest, self.st.digest, 2, associations=R.associations(('p0', 'p1', 'p2'), (None, None, 1)))
        refused(self, T.INVALID_ASSOCIATION, R.revision, digest, self.st.digest, 2, associations=R.associations(('p0', 'p1', 'p2'), (0, 0, 1)))
        refused(self, T.INVALID_ORDINAL, R.revision, digest, self.st.digest, 2, associations=R.associations(('p1', 'p2'), (0, 2)))

    def test_several_passages_may_share_a_cue_but_that_never_selects_one(self):
        ps = R.passage_only(('p1', 'p2'))
        prof = R.profile(passages=ps)
        rev = R.revision(T.document_digest(prof), self.st.digest, 2, associations=R.associations(('p1', 'p2'), (1, 1)))
        m = self.verify_with(prof, rev)
        both = m.passages_for_cue(1)
        self.assertEqual([p.key for p in both], ['p1', 'p2'])                          # ambiguity is visible, never resolved silently
        self.assertEqual(m.passages_for_cue(0), ())                                    # no association: no knowledge ...

    def test_there_is_no_implicit_fallback_between_passage_and_song_knowledge(self):
        song_only = R.profile(passages=(R.passage(0),))
        rev = R.revision(T.document_digest(song_only), self.st.digest, 2, associations=R.associations(('p0',), (None,)))
        m = self.verify_with(song_only, rev)
        self.assertIsNotNone(m.whole_song)
        self.assertEqual(m.passages_for_cue(0), ())                                    # song knowledge is not a passage for a cue
        self.assertEqual(m.passages_for_cue(1), ())
        passage_only = self.verify_with(self.docs[T.PROFILE], self.docs[T.REVISION])
        self.assertIsNone(passage_only.whole_song)                                     # and passage knowledge is not song knowledge

    def test_nothing_in_a_passage_only_document_becomes_a_song_level_tempo(self):
        prof = self.docs[T.PROFILE]
        self.assertTrue(all(p.key != 'p0' for p in prof.passages))
        fields = {f.name for f in dataclasses.fields(T.ApprovedProfile)}
        self.assertEqual(fields, {'provenance', 'passages'})                          # no separate song-level tempo field exists

    def test_the_absent_opening_prior_is_distinct_from_missing_passages_and_from_uncertainty(self):
        absent = R.passage(1, opening=T.OpeningPrior(None, 0), transitions=(), uncertainty=())
        self.assertFalse(absent.opening.present)
        refused(self, T.INVALID_OPENING_PRIOR, T.OpeningPrior, None, 1)
        flagged = R.passage(1, uncertainty=('contradictory', 'insufficient_evidence'), transitions=())
        self.assertTrue(flagged.opening.present)
        self.assertEqual(flagged.uncertainty, ('contradictory', 'insufficient_evidence'))
        prof = R.profile(passages=(absent,))
        self.assertEqual(prof.passage_keys, ('p1',))                                   # a passage that is absent from the profile is just absent
        self.assertNotIn('p2', prof.passage_keys)

    def test_the_opening_prior_must_lie_within_the_passage_tempo_range(self):
        refused(self, T.INVALID_OPENING_PRIOR, R.passage, 1, opening=T.OpeningPrior(500_00, 100), tempo=T.TempoRange(110_000, 120_000, 130_000))


class ObservationAttributionTests(unittest.TestCase):
    def setUp(self):
        self.lib = R.library()
        self.r1 = T.song_revision_structure(self.lib, 'alpha', 'r1')
        self.r2 = T.song_revision_structure(self.lib, 'alpha', 'r2')

    def obs(self, structure, ordinals=(0,), keys=('p1',), cue_count=2):
        return R.observation(attribution=R.attribution(keys, ordinals, structure, cue_count), passages=R.passage_only(keys))

    def test_identical_p1_keys_referring_to_different_cue_ordinals_are_different_musical_passages(self):
        intro, verse = self.obs(self.r1.digest, (0,)), self.obs(self.r1.digest, (1,))
        self.assertEqual(intro.passages, verse.passages)                               # same document-local key and same numbers ...
        self.assertNotEqual(intro.passage_context('p1'), verse.passage_context('p1'))  # ... different musical context
        self.assertNotEqual(T.document_digest(intro), T.document_digest(verse))
        self.assertEqual(intro.passage_context('p1'), T.PassageContext(self.r1.digest, 2, 0))

    def test_identical_p1_keys_in_different_structures_are_different_musical_passages(self):
        a, b = self.obs(self.r1.digest, (0,)), self.obs(self.r2.digest, (0,), cue_count=3)
        self.assertNotEqual(a.passage_context('p1'), b.passage_context('p1'))
        self.assertNotEqual(T.document_digest(a), T.document_digest(b))
        same_ordinal_other_count = self.obs(self.r1.digest, (0,), cue_count=5)
        self.assertNotEqual(a.passage_context('p1'), same_ordinal_other_count.passage_context('p1'))

    def test_the_same_context_is_recognised_across_observations_only_by_structure_and_ordinal(self):
        a = self.obs(self.r1.digest, (1,), ('p1',))
        b = self.obs(self.r1.digest, (1,), ('p7',))                                    # a different key, the same musical context
        self.assertNotEqual(a.passages[0].key, b.passages[0].key)
        self.assertEqual(a.passage_context('p1'), b.passage_context('p7'))

    def test_attribution_survives_local_identity_remapping_byte_for_byte(self):
        restored = T.song_revision_structure(R.remapped(), 'x-alpha-copy', 'x-r1')
        self.assertEqual(restored, self.r1)
        a, b = self.obs(self.r1.digest), self.obs(restored.digest)
        self.assertEqual(T.encode_document(a), T.encode_document(b))
        for local in (b'alpha', b'x-alpha-copy', b'asset-', b'Intro', b'"c1"', b'"r1"'):
            self.assertNotIn(local, T.encode_document(a))

    def test_attribution_changes_when_the_structure_or_the_association_changes(self):
        base = T.document_digest(self.obs(self.r1.digest))
        self.assertNotEqual(base, T.document_digest(self.obs(self.r2.digest)))                                # structure
        self.assertNotEqual(base, T.document_digest(self.obs(self.r1.digest, (1,))))                          # association
        self.assertNotEqual(base, T.document_digest(self.obs(self.r1.digest, (0,), cue_count=3)))             # cue count
        changed = R.with_song_revision(self.lib, 'alpha', 'r1', lambda r: dataclasses.replace(r, cues=tuple(reversed(r.cues))))
        self.assertNotEqual(T.song_revision_structure(changed, 'alpha', 'r1').digest, self.r1.digest)

    def test_the_attribution_covers_exactly_the_observed_passage_keys(self):
        for label, keys, ords in (('fewer', ('p1',), (0,)), ('more', ('p0', 'p1', 'p2', 'p3'), (None, 0, 1, 1)), ('different', ('p0', 'p1', 'p3'), (None, 0, 1))):
            with self.subTest(label):
                refused(self, T.INVALID_ASSOCIATION, R.observation, attribution=R.attribution(keys, ords, self.r1.digest, 2))
        doc = R.document_dict(R.all_documents()[T.OBSERVATION])
        doc['passages'].pop(0)                                                         # through bytes: attribution of an absent passage
        refused_bytes(self, doc, T.INVALID_ASSOCIATION)

    def test_invalid_ordinals_and_associations_are_refused(self):
        for ords, code in (((None, 0, 2), T.INVALID_ORDINAL), ((None, 0, 4095), T.INVALID_ORDINAL), ((0, 0, 1), T.INVALID_ASSOCIATION),
                           ((None, None, 1), T.INVALID_ASSOCIATION)):
            with self.subTest(ords=ords):
                refused(self, code, R.attribution, ('p0', 'p1', 'p2'), ords, self.r1.digest, 2)
        refused(self, T.INVALID_ORDINAL, T.PassageAssociation, 'p1', -1)
        refused(self, T.INVALID_TYPE, T.PassageAssociation, 'p1', True)
        refused(self, T.OUT_OF_RANGE, T.RevisionContext, self.r1.digest, 0)
        refused(self, T.OUT_OF_RANGE, T.RevisionContext, self.r1.digest, 4097)
        refused(self, T.INVALID_DIGEST, T.RevisionContext, 'x', 2)
        doc = R.document_dict(R.all_documents()[T.OBSERVATION])
        for path, value, code in ((('attribution', 'associations', 2, 'cue_ordinal'), 2, T.INVALID_ORDINAL),
                                  (('attribution', 'associations', 2, 'cue_ordinal'), 1.0, T.INVALID_TYPE),
                                  (('attribution', 'cue_count'), 0, T.OUT_OF_RANGE),
                                  (('attribution', 'structure'), 'nope', T.INVALID_DIGEST)):
            with self.subTest(path=path):
                refused_bytes(self, R.set_at(doc, path, value), code)

    def test_whole_song_and_specific_passage_scope(self):
        whole = R.observation()
        self.assertEqual(whole.attribution.scope, 'whole_song')
        self.assertEqual(whole.passage_context('p0').cue_ordinal, None)
        self.assertEqual(self.obs(self.r1.digest).attribution.scope, 'passages')
        mixed = R.observation(attribution=R.attribution(('p0', 'p3'), (None, 1), self.r1.digest, 2), passages=(R.passage(0), R.passage(3)))
        self.assertEqual(mixed.attribution.scope, 'whole_song')
        self.assertEqual(mixed.passage_context('p3').cue_ordinal, 1)
        self.assertEqual(mixed.passage_context('p0').cue_ordinal, None)
        refused(self, T.INVALID_PASSAGE_KEY, whole.passage_context, 'p9')

    def test_a_retained_observation_keeps_its_original_meaning_when_other_associations_are_created_later(self):
        o = self.obs(self.r1.digest, (0,))
        data, digest = T.encode_document(o), T.document_digest(o)
        prof = R.profile(passages=R.passage_only(('p1',)))
        # a later approval associates the same key with a different cue, and the song later gains a revision
        other = R.revision(T.document_digest(prof), self.r2.digest, 3, associations=R.associations(('p1',), (2,)))
        T.encode_document(other)
        again = T.decode_document(data)
        self.assertEqual(again, o)
        self.assertEqual(T.content_digest(data), digest)
        self.assertEqual(again.passage_context('p1'), T.PassageContext(self.r1.digest, 2, 0))
        with self.assertRaises(dataclasses.FrozenInstanceError):
            again.attribution.context = None

    def test_attribution_is_mandatory_closed_and_cannot_hold_local_identity(self):
        doc = R.document_dict(R.all_documents()[T.OBSERVATION])
        gone = copy.deepcopy(doc)
        del gone['attribution']
        refused_bytes(self, gone, T.MISSING_FIELD)
        for extra in ('song_id', 'cue_id', 'asset_id', 'label'):
            refused_bytes(self, R.set_at(doc, ('attribution', extra), 'x'), T.UNKNOWN_FIELD)
        refused_bytes(self, R.set_at(doc, ('attribution', 'associations', 1, 'cue_id'), 'c1'), T.UNKNOWN_FIELD)
        self.assertEqual(set(doc['attribution']), {'structure', 'cue_count', 'associations'})

    def test_only_observations_carry_attribution(self):
        for kind, d in R.all_documents().items():
            self.assertEqual('attribution' in d.as_document(), kind == T.OBSERVATION)


class EvidenceSpanTests(unittest.TestCase):
    def test_a_reliable_span_round_trips_through_candidates_and_approved_profiles(self):
        span = R.evidence(5, 0, 0, '2026-11-02T18:00:00Z', '2026-12-27T21:10:00Z')
        cand = R.candidate(lineage=T.CandidateLineage(None, R.algorithm(), 5, 800, span, ()))
        prof = R.profile(provenance=T.ApprovedProvenance(R.algorithm(), 5, 800, span, ()))
        for d in (cand, prof):
            self.assertEqual(T.decode_document(T.encode_document(d)), d)
        doc = T.canonical_json(prof.as_document())
        self.assertIn(b'"earliest":"2026-11-02T18:00:00Z"', doc)
        self.assertIn(b'"latest":"2026-12-27T21:10:00Z"', doc)

    def test_unknown_and_unreliable_clock_information_is_explicit_and_manufactures_no_timestamp(self):
        none_known = T.EvidenceSpan(0, 2, 3, None, None)
        self.assertEqual(none_known.observations, 5)
        T.ApprovedProvenance(R.algorithm(), 5, 100, none_known, ())
        partial = T.EvidenceSpan(2, 1, 1, '2026-12-01T10:00:00Z', '2026-12-02T10:00:00Z')    # partially known history
        T.ApprovedProvenance(R.algorithm(), 4, 100, partial, ())
        T.EvidenceSpan(0, 0, 0, None, None)                                                   # no observations at all
        refused(self, T.INVALID_DATE, T.EvidenceSpan, 0, 2, 0, '2026-12-01T10:00:00Z', None)  # a date without a reliable clock
        refused(self, T.INVALID_DATE, T.EvidenceSpan, 0, 0, 2, None, '2026-12-01T10:00:00Z')
        refused(self, T.INVALID_DATE, T.EvidenceSpan, 2, 0, 0, None, None)                    # a reliable clock must carry its dates
        refused(self, T.INVALID_DATE, T.EvidenceSpan, 2, 0, 0, '2026-12-01T10:00:00Z', None)

    def test_date_ordering_and_conventions(self):
        refused(self, T.INVALID_DATE, T.EvidenceSpan, 3, 0, 0, '2026-12-02T10:00:00Z', '2026-12-01T10:00:00Z')
        refused(self, T.INVALID_DATE, T.EvidenceSpan, 1, 0, 0, '2026-12-01T10:00:00Z', '2026-12-01T10:00:01Z')   # one observation, one date
        T.EvidenceSpan(2, 0, 0, '2026-12-01T10:00:00Z', '2026-12-01T10:00:00Z')                                  # equal dates are fine
        for bad in ('2026-12-01 10:00:00', '2026-12-01T10:00:00+01:00', '2026-02-30T00:00:00Z', '２０２６-12-01T10:00:00Z', 5):
            refused(self, T.INVALID_DATE if bad != 5 else T.INVALID_TYPE, T.EvidenceSpan, 2, 0, 0, bad, '2026-12-28T10:00:00Z')

    def test_the_counts_must_sum_to_the_observation_count(self):
        span = R.evidence(2, 1, 0)
        refused(self, T.INVALID_PROVENANCE, T.ApprovedProvenance, R.algorithm(), 4, 100, span, ())
        refused(self, T.INVALID_PROVENANCE, T.CandidateLineage, None, R.algorithm(), 2, 100, span, ())
        refused(self, T.INVALID_TYPE, T.ApprovedProvenance, R.algorithm(), 3, 100, None, ())
        refused(self, T.INVALID_TYPE, T.ApprovedProvenance, R.algorithm(), 3, 100, {'reliable': 3}, ())
        for bad in (-1, 1_000_001, True, 1.0):
            refused(self, T.OUT_OF_RANGE if type(bad) is int else T.INVALID_TYPE, T.EvidenceSpan, bad, 0, 0, None, None)

    def test_the_span_is_closed_and_mandatory_in_the_bytes(self):
        for kind, path in ((T.CANDIDATE, ('lineage', 'evidence')), (T.PROFILE, ('provenance', 'evidence'))):
            doc = R.document_dict(R.all_documents()[kind])
            node = doc
            for p in path[:-1]:
                node = node[p]
            span = node.pop('evidence')
            refused_bytes(self, doc, T.MISSING_FIELD)
            node['evidence'] = dict(span, extra=1)
            refused_bytes(self, doc, T.UNKNOWN_FIELD)
            node['evidence'] = dict(span, earliest='2026-13-01T00:00:00Z')
            refused_bytes(self, doc, T.INVALID_DATE)
            node['evidence'] = dict(span, reliable=span['reliable'] + 1)
            refused_bytes(self, doc, T.INVALID_PROVENANCE)
            node['evidence'] = [1]
            refused_bytes(self, doc, T.INVALID_OBJECT)

    def test_observations_carry_their_own_run_end_not_a_span_and_the_revision_none(self):
        self.assertNotIn('evidence', R.observation().as_document())
        self.assertNotIn('evidence', R.all_documents()[T.REVISION].as_document())

    def test_the_span_is_aggregate_and_no_passage_carries_freshness(self):
        names = {f.name for c in (T.PassageTiming, T.OpeningPrior, T.TempoRange, T.Subdivision, T.Transition, T.EvidenceQuality)
                 for f in dataclasses.fields(c)}
        self.assertFalse({n for n in names if any(w in n for w in ('date', 'time', 'span', 'fresh', 'earliest', 'latest', 'observed_at'))}, names)
        self.assertEqual({f.name for f in dataclasses.fields(T.EvidenceSpan)}, {'reliable', 'unreliable', 'unavailable', 'earliest', 'latest'})

    def test_provenance_stays_valid_when_the_source_observations_no_longer_resolve(self):
        prof = R.profile()
        self.assertTrue(prof.provenance.sources)                                       # informational digests exist ...
        self.assertEqual(T.decode_document(T.encode_document(prof)), prof)             # ... and resolve to nothing: still valid
        bare = R.profile(provenance=T.ApprovedProvenance(R.algorithm(), 6, 910, R.evidence(4, 1, 1), ()))
        self.assertEqual(T.decode_document(T.encode_document(bare)), bare)             # the span is the self-contained history
        self.assertEqual(bare.provenance.evidence.observations, bare.provenance.observation_count)

    def test_whole_song_and_passage_specific_evidence_use_the_same_span(self):
        span = R.evidence(3)
        whole = R.profile(provenance=T.ApprovedProvenance(R.algorithm(), 3, 700, span, ()))
        only = R.profile(provenance=T.ApprovedProvenance(R.algorithm(), 3, 700, span, ()), passages=R.passage_only(('p4',)))
        self.assertEqual(whole.provenance, only.provenance)
        for d in (whole, only):
            self.assertEqual(T.decode_document(T.encode_document(d)), d)

    def test_approved_documents_are_immutable_and_the_span_cannot_be_edited_in_place(self):
        prof = R.profile()
        with self.assertRaises(dataclasses.FrozenInstanceError):
            prof.provenance.evidence.latest = '2030-01-01T00:00:00Z'
        with self.assertRaises(dataclasses.FrozenInstanceError):
            prof.provenance = None
        a = T.document_digest(prof)
        b = T.document_digest(R.profile(provenance=T.ApprovedProvenance(
            R.algorithm('merge-fixture', '0.2'), 6, 910, R.evidence(4, 1, 1, latest='2026-12-29T00:00:00Z'), (R.sha(3),))))
        self.assertNotEqual(a, b)                                                       # evidence history is part of the document identity

    def test_dates_are_never_identity_or_ordering_inputs(self):
        names = {f.name for c in (T.LogicalRevision, T.PublishedTimingPin, T.RevisionContext, T.ApprovedRevisionDocument)
                 for f in dataclasses.fields(c)}
        self.assertFalse({n for n in names if 'date' in n or 'time' in n or n in ('earliest', 'latest')})


if __name__ == '__main__':
    unittest.main()
