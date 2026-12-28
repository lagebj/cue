"""V4T T1: timing domain entities, document schemas, strict validation, hostile input and independent structural / byte bounds.

Pure unit tests of `cue.domain.timing` with synthetic fixtures (tests/timingrig.py). Nothing here touches a store, an archive, audio
or hardware, estimates a tempo, or persists timing knowledge. Passing these tests establishes document and structural validity only;
it is not playback readiness, capability support or qualification."""
import copy
import dataclasses
import itertools
import unittest
from unittest import mock

from cue.domain import timing as T
from tests import timingrig as R

KIND_DOCS = None


def docs():
    return R.all_documents()


def refused(tc, data, code, **kw):
    with tc.assertRaises(T.TimingError) as cm:
        T.decode_document(data, **kw)
    tc.assertEqual(cm.exception.code, code, str(cm.exception))
    return cm.exception


def mutated(kind, path, value):
    return R.raw(R.set_at(R.document_dict(docs()[kind]), path, value))


class EntityTests(unittest.TestCase):
    def test_every_entity_is_a_frozen_value_with_immutable_collections(self):
        for kind, d in docs().items():
            with self.subTest(kind=kind):
                with self.assertRaises(dataclasses.FrozenInstanceError):
                    d.kind = 'x'
                hash(d)                                       # hashable all the way down: tuples, never lists
        p = R.passage(2)
        self.assertIsInstance(p.transitions, tuple)
        self.assertIsInstance(p.uncertainty, tuple)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            p.tempo.min_mbpm = 1

    def test_a_list_given_to_a_constructor_is_copied_into_a_tuple_and_the_alias_is_dead(self):
        ps = list(R.passages())
        prof = R.profile(passages=ps)
        ps.append('mutated later')
        ps.pop(0)
        self.assertEqual(prof.passage_keys, ('p0', 'p1', 'p2'))
        srcs = [R.sha(1)]
        c = T.CandidateLineage(None, R.algorithm(), 1, 1, R.evidence(1, 0, 0), srcs)
        srcs.append('x')
        self.assertEqual(c.sources, (R.sha(1),))

    def test_the_six_kinds_of_timing_knowledge_are_separate_types(self):
        types = {type(v) for v in docs().values()} | {T.LogicalRevision, T.PublishedTimingPin}
        self.assertEqual(len(types), 6)
        self.assertNotIsInstance(R.candidate(), T.ApprovedProfile)             # nothing promotes a candidate implicitly
        self.assertFalse(hasattr(T, 'approve') or hasattr(T, 'promote') or hasattr(T, 'learn') or hasattr(T, 'merge'))

    def test_tempo_is_a_range_with_a_median_never_one_fixed_bpm(self):
        names = {f.name for f in dataclasses.fields(T.TempoRange)}
        self.assertEqual(names, {'min_mbpm', 'median_mbpm', 'max_mbpm'})
        self.assertEqual(T.TempoRange(20_000, 20_000, 20_000).median_mbpm, 20_000)         # a steady passage is a degenerate range
        self.assertEqual(T.TempoRange(20_000, 100_000, 400_000).max_mbpm, 400_000)

    def test_tempo_ordering_is_enforced_and_never_repaired(self):
        for lo, md, hi in ((130_000, 120_000, 140_000), (100_000, 150_000, 140_000), (140_000, 130_000, 120_000)):
            with self.subTest(order=(lo, md, hi)), self.assertRaises(T.TimingError) as cm:
                T.TempoRange(lo, md, hi)
            self.assertEqual(cm.exception.code, T.INVALID_TEMPO_ORDER)

    def test_an_opening_prior_describes_tempo_only(self):
        self.assertEqual({f.name for f in dataclasses.fields(T.OpeningPrior)}, {'tempo_mbpm', 'pulse_confidence_ppt'})
        self.assertTrue(T.OpeningPrior(120_000, 700).present)
        absent = T.OpeningPrior(None, 0)
        self.assertFalse(absent.present)
        with self.assertRaises(T.TimingError) as cm:
            T.OpeningPrior(None, 400)                       # confidence about nothing is contradictory
        self.assertEqual(cm.exception.code, T.INVALID_OPENING_PRIOR)

    def test_an_opening_prior_outside_the_passage_range_is_contradictory(self):
        with self.assertRaises(T.TimingError) as cm:
            R.passage(1, opening=T.OpeningPrior(200_000, 500))
        self.assertEqual(cm.exception.code, T.INVALID_OPENING_PRIOR)

    def test_prior_present_and_absent_both_round_trip_in_a_document(self):
        for opening in (T.OpeningPrior(120_000, 800), T.OpeningPrior(None, 0)):
            prof = R.profile(passages=(R.passage(0, opening=opening),) + R.passages()[1:])
            self.assertEqual(T.decode_document(T.encode_document(prof)), prof)

    def test_uncertainty_and_transition_vocabularies_are_closed_and_fully_usable(self):
        self.assertEqual(T.UNCERTAINTY_CODES, tuple(sorted(T.UNCERTAINTY_CODES)))
        tr = tuple(T.Transition('p1', k, 500) for k in T.TRANSITION_KINDS)
        for kind in T.TRANSITION_KINDS:
            prof = R.profile(passages=(R.passage(0), R.passage(1, transitions=(), uncertainty=T.UNCERTAINTY_CODES),
                                       R.passage(2, transitions=(T.Transition('p1', kind, 1),))))
            self.assertEqual(T.decode_document(T.encode_document(prof)), prof, kind)
        self.assertEqual(len(tr), len(set(tr)))
        for sub in (['vibes'], ['contradictory', 'zzz']):
            with self.assertRaises(T.TimingError) as cm:
                R.passage(1, uncertainty=tuple(sub))
            self.assertIn(cm.exception.code, (T.INVALID_ENUM,))

    def test_song_level_and_passage_level_timing_are_separate(self):
        song_only = R.profile(passages=(R.passage(0),))
        self.assertEqual(song_only.passage_keys, ('p0',))
        full = R.profile(passages=R.passages(3))
        self.assertEqual(full.passage_keys, ('p0', 'p1', 'p2'))
        self.assertNotEqual(full.passages[0], full.passages[1])        # different tempo, confidence, quality per passage
        gap = R.profile(passages=(R.passage(0), R.passage(7, transitions=(), uncertainty=())))   # keys need not be contiguous
        self.assertEqual(gap.passage_keys, ('p0', 'p7'))

    def test_a_logical_revision_uuid_is_never_a_digest(self):
        T.LogicalRevision('alpha', R.REVISION_ID, R.sha(1), R.sha(2))
        with self.assertRaises(T.TimingError) as cm:
            T.LogicalRevision('alpha', R.sha(1)[:36], R.sha(1), R.sha(2))
        self.assertEqual(cm.exception.code, T.INVALID_UUID)
        a = T.LogicalRevision('alpha', R.REVISION_ID, R.sha(1), R.sha(2))
        b = T.LogicalRevision('alpha', R.OTHER_REVISION_ID, R.sha(1), R.sha(2))
        self.assertNotEqual(a, b)                          # identical document digests, two logical revisions

    def test_no_entity_field_can_hold_phase_anchor_position_live_state_device_local_identity_or_audio(self):
        forbidden = ('phase', 'anchor', 'sample', 'position', 'live', 'tracking', 'device', 'port', 'channel', 'cue_id', 'layer',
                     'asset', 'song_id', 'path', 'audio', 'wav', 'recording', 'beat_time', 'downbeat', 'store')
        classes = [c for c in vars(T).values() if dataclasses.is_dataclass(c) and c.__module__ == T.__name__
                   and c not in (T.PublishedTimingPin, T.LogicalRevision)]       # the two LOCAL records, never embedded in a document
        for cls in classes:
            for f in dataclasses.fields(cls):
                for word in forbidden:
                    self.assertNotIn(word, f.name, f'{cls.__name__}.{f.name}')
        self.assertEqual({f.name for f in dataclasses.fields(T.PublishedTimingPin)}, {'song_id', 'revision_id', 'revision_digest'})
        self.assertEqual({f.name for f in dataclasses.fields(T.LogicalRevision)}, {'song_id', 'revision_id', 'revision_digest', 'profile_digest'})
        for kind, d in docs().items():            # and no document carries a local song identity or a logical revision id
            self.assertNotIn('song_id', T.encode_document(d).decode())

    def test_retention_policy_constants_are_the_confirmed_limits_and_derive_consistently(self):
        self.assertEqual((T.MAX_OBSERVATIONS_PER_SONG, T.MAX_CANDIDATES_PER_SONG, T.MAX_REVISIONS_PER_SONG), (12, 3, 16))
        self.assertEqual(T.UNIQUE_DOCUMENTS_PER_SONG, 47)
        self.assertEqual(T.MAX_TIMING_SONGS_PER_STORE, 512)
        self.assertEqual(T.MAX_LOGICAL_DOCUMENT_REFERENCES, 24_064)
        self.assertEqual((T.TIMING_CATEGORY_CEILING_BYTES, T.CATALOG_ENGINEERING_TARGET_BYTES, T.CATALOG_ADMISSION_CEILING_BYTES,
                          T.CATALOG_HARD_FORMAT_LIMIT_BYTES), (1 << 30, 8 << 20, 16 << 20, 32 << 20))
        self.assertEqual(dict(T.BYTE_LIMITS), {T.OBSERVATION: 32768, T.CANDIDATE: 32768, T.PROFILE: 32768, T.REVISION: 4096})
        self.assertEqual((T.MAX_PASSAGES, T.MAX_ASSOCIATIONS, T.MAX_TRANSITIONS, T.MAX_UNCERTAINTY, T.MAX_SOURCE_DIGESTS),
                         (40, 40, 4, 3, 64))


class ObservationTests(unittest.TestCase):
    def test_completion_clock_convention(self):
        for clock, date in (('reliable', '2026-12-28T20:15:30Z'), ('unreliable', '2026-12-28T20:15:30Z'), ('unreliable', None),
                            ('unavailable', None)):
            with self.subTest(clock=clock, date=date):
                T.RunEnd(clock, date)
        for clock, date in (('reliable', None), ('unavailable', '2026-12-28T20:15:30Z')):
            with self.subTest(clock=clock, date=date), self.assertRaises(T.TimingError) as cm:
                T.RunEnd(clock, date)
            self.assertEqual(cm.exception.code, T.INVALID_DATE)

    def test_invalid_dates_are_refused_never_normalised(self):
        for bad in ('2026-02-30T00:00:00Z', '2026-12-28', '2026-12-28T20:15:30', '2026-12-28T20:15:30+00:00', '2026-12-28t20:15:30z',
                    '2026-13-01T00:00:00Z', '2026-12-28T24:00:00Z', '2026-12-28T20:60:00Z', '2026-12-28T20:15:60Z', '0000-01-01T00:00:00Z',
                    '2025-02-29T00:00:00Z', ' 2026-12-28T20:15:30Z', '2026-12-28T20:15:30Z\n', '２０２６-12-28T20:15:30Z'):
            with self.subTest(bad=bad), self.assertRaises(T.TimingError) as cm:
                T.RunEnd('reliable', bad)
            self.assertEqual(cm.exception.code, T.INVALID_DATE)
        T.RunEnd('reliable', '2024-02-29T23:59:59Z')                    # a real leap day

    def test_the_reference_is_a_class_never_a_device(self):
        self.assertTrue(all(c.replace('_', '').isalpha() for c in T.REFERENCE_CLASSES))
        with self.assertRaises(T.TimingError) as cm:
            T.ReferenceSource('reference_only', 'focusrite-usb-1234')
        self.assertEqual(cm.exception.code, T.INVALID_ENUM)
        with self.assertRaises(T.TimingError):
            T.ReferenceSource('live_tracking', 'kick')

    def test_estimator_metadata_is_provenance_text_not_a_selection(self):
        o = R.observation()
        self.assertEqual({f.name for f in dataclasses.fields(T.Algorithm)}, {'name', 'version'})
        self.assertEqual(T.decode_document(T.encode_document(o)).estimator, o.estimator)

    def test_run_duration_is_one_millisecond_to_one_day(self):
        for ok in (1, 86_400_000):
            R.observation(run=T.ObservationRun(R.RUN_ID, ok, T.RunEnd('unavailable', None)))
        for bad in (0, -1, 86_400_001):
            with self.assertRaises(T.TimingError) as cm:
                T.ObservationRun(R.RUN_ID, bad, T.RunEnd('unavailable', None))
            self.assertEqual(cm.exception.code, T.OUT_OF_RANGE)


class RangeTests(unittest.TestCase):
    """Every ranged integer, at its edges, through the whole document path."""

    CASES = {  # kind -> [(path, low, high)]
        T.OBSERVATION: [(('run', 'duration_ms'), 1, 86_400_000), (('passages', 0, 'variation_ppt'), 0, 1000),
                        (('passages', 0, 'confidence_ppt'), 0, 1000), (('passages', 0, 'tempo', 'min_mbpm'), 20_000, None),
                        (('passages', 0, 'tempo', 'max_mbpm'), None, 400_000), (('passages', 0, 'subdivision', 'pulses_per_beat'), 1, 16),
                        (('passages', 0, 'subdivision', 'confidence_ppt'), 0, 1000), (('passages', 0, 'quality', 'beats_observed'), 0, 1_000_000),
                        (('passages', 0, 'quality', 'dropouts'), 0, 1_000_000), (('passages', 0, 'quality', 'usable_ppt'), 0, 1000),
                        (('passages', 0, 'opening', 'pulse_confidence_ppt'), 0, 1000),
                        (('passages', 1, 'transitions', 0, 'confidence_ppt'), 0, 1000)],
        T.CANDIDATE: [(('lineage', 'observation_count'), 0, 1_000_000), (('lineage', 'usable_ppt'), 0, 1000)],
        T.PROFILE: [(('provenance', 'observation_count'), 0, 1_000_000), (('provenance', 'usable_ppt'), 0, 1000)],
        T.REVISION: [(('context', 'cue_count'), None, 4096), (('provenance', 'observation_count'), 0, 1_000_000)],
    }

    def test_boundaries_are_accepted_and_one_beyond_is_refused(self):
        """`None` marks a side that another documented relation (tempo order, cue count) bounds more tightly than the field range."""
        for kind, cases in self.CASES.items():
            for path, lo, hi in cases:
                base = R.document_dict(docs()[kind])
                for value, ok in ((lo, True), (hi, True), (None if lo is None else lo - 1, False), (None if hi is None else hi + 1, False)):
                    if value is None:
                        continue
                    with self.subTest(kind=kind, path=path, value=value):
                        doc = R.set_at(base, path, value)
                        if path[-1] == 'observation_count' and kind != T.REVISION:   # the evidence span must keep summing to it
                            doc = R.set_at(doc, (path[0], 'evidence'), {'reliable': 0, 'unreliable': 0, 'unavailable': value,
                                                                         'earliest': None, 'latest': None})
                        data = R.raw(doc)
                        if ok:
                            self.assertEqual(T.decode_document(data).kind, kind)
                        else:
                            refused(self, data, T.OUT_OF_RANGE)

    def test_tempo_extremes(self):
        for lo, md, hi in ((20_000, 20_000, 20_000), (400_000, 400_000, 400_000), (20_000, 210_000, 400_000)):
            T.TempoRange(lo, md, hi)
        for bad in (19_999, 400_001, 0, -120_000):
            with self.assertRaises(T.TimingError) as cm:
                T.TempoRange(bad, 120_000, 130_000)
            self.assertEqual(cm.exception.code, T.OUT_OF_RANGE)

    def test_integers_are_exact_never_coerced(self):
        for bad in (True, False, 120_000.0, 120_000.5, '120000', None, [120_000], {'v': 1}, float('nan'), float('inf'), 2 ** 70, -2 ** 70):
            with self.subTest(bad=bad), self.assertRaises(T.TimingError) as cm:
                T.TempoRange(bad, 120_000, 130_000)
            self.assertIn(cm.exception.code, (T.INVALID_TYPE, T.OUT_OF_RANGE))
        with self.assertRaises(T.TimingError) as cm:
            T.EvidenceQuality(True, 0, 0)
        self.assertEqual(cm.exception.code, T.INVALID_TYPE)

    def test_numbers_in_a_document_are_integers_only(self):
        for kind in T.KINDS:
            base = R.document_dict(docs()[kind])
            ints = [(p, v) for p, v in R.paths(base) if type(v) is int and p and p[-1] != 'schema']
            self.assertTrue(ints)
            for path, _ in ints:
                for bad in (True, 1.5, '7', []):
                    with self.subTest(kind=kind, path=path, bad=bad):
                        refused(self, R.raw(R.set_at(base, path, bad)), T.INVALID_TYPE)

    def test_extremely_large_integers_are_out_of_range_not_a_crash(self):
        base = R.document_dict(R.observation())
        for digits in (19, 25, 400, 5000, 30_000):
            data = R.raw(R.set_at(base, ('run', 'duration_ms'), 1)).replace(b'"duration_ms":1', b'"duration_ms":' + b'9' * digits)
            if len(data) > max(T.BYTE_LIMITS.values()):
                refused(self, data, T.BYTE_LIMIT)
            else:
                refused(self, data, T.OUT_OF_RANGE)
        neg = R.raw(base).replace(b'"duration_ms":214500', b'"duration_ms":-' + b'9' * 5000)
        refused(self, neg, T.OUT_OF_RANGE)

    def test_float_literals_and_exponents_are_refused(self):
        raw = R.raw(R.document_dict(R.observation()))
        for lit in (b'214500.0', b'2.145e5', b'214500e0', b'1e999', b'-0.0'):
            refused(self, raw.replace(b'214500', lit, 1), T.INVALID_TYPE)

    def test_nan_and_infinity_are_not_json(self):
        raw = R.raw(R.document_dict(R.observation()))
        for lit in (b'NaN', b'Infinity', b'-Infinity'):
            refused(self, raw.replace(b'214500', lit, 1), T.INVALID_JSON)


class PassageSetTests(unittest.TestCase):
    def build(self, *ps):
        return R.profile(passages=ps)

    def test_passage_keys_are_p0_to_p39_unique_canonical_and_ordered(self):
        for bad in ('p40', 'P1', 'p01', 'p-1', 'p', '', ' p1', 'p1 ', 'p1\n', 'q1', 'p１', 'p100', None, 1):
            with self.subTest(key=bad), self.assertRaises(T.TimingError) as cm:
                R.passage(1, key=bad)
            self.assertIn(cm.exception.code, (T.INVALID_PASSAGE_KEY, T.INVALID_TYPE))
        with self.assertRaises(T.TimingError) as cm:
            self.build(R.passage(0), R.passage(1, transitions=()), R.passage(1, transitions=()))
        self.assertEqual(cm.exception.code, T.DUPLICATE_PASSAGE_KEY)
        with self.assertRaises(T.TimingError) as cm:
            self.build(R.passage(0), R.passage(3, transitions=()), R.passage(2, transitions=()))
        self.assertEqual(cm.exception.code, T.NOT_CANONICAL)

    def test_the_whole_song_passage_p0_is_optional_but_at_least_one_passage_is_required(self):
        with self.assertRaises(T.TimingError) as cm:
            self.build()
        self.assertEqual(cm.exception.code, T.MISSING_PASSAGES)
        for keys in (('p0',), ('p1',), ('p39',), ('p3', 'p7'), ('p0', 'p3')):
            ps = self.build(*(R.passage(int(k[1:]), transitions=(), uncertainty=()) for k in keys))
            self.assertEqual(ps.passage_keys, keys)                         # nothing synthesised: no p0 is added, none is dropped
        self.assertNotIn('p0', self.build(R.passage(2, transitions=(), uncertainty=())).passage_keys)

    def test_p0_takes_no_part_in_transitions(self):
        with self.assertRaises(T.TimingError) as cm:
            R.passage(0, transitions=(T.Transition('p1', 'continues', 1),))
        self.assertEqual(cm.exception.code, T.INVALID_TRANSITION)
        with self.assertRaises(T.TimingError) as cm:
            R.passage(1, transitions=(T.Transition('p0', 'continues', 1),))
        self.assertEqual(cm.exception.code, T.INVALID_TRANSITION)

    def test_dangling_transition_targets_are_refused_wherever_they_occur(self):
        with self.assertRaises(T.TimingError) as cm:
            self.build(R.passage(0), R.passage(1, transitions=(T.Transition('p9', 'continues', 5),)))
        self.assertEqual(cm.exception.code, T.DANGLING_TRANSITION_TARGET)
        self.assertIn('passages[1].transitions[0]', cm.exception.path)
        # the same through bytes, in every kind of document that carries passages
        for kind in (T.OBSERVATION, T.CANDIDATE, T.PROFILE):
            refused(self, mutated(kind, ('passages', 1, 'transitions', 0, 'to'), 'p39'), T.DANGLING_TRANSITION_TARGET)

    def test_transitions_and_uncertainty_are_canonically_ordered_and_unique(self):
        a, b = T.Transition('p1', 'continues', 1), T.Transition('p2', 'continues', 1)
        for trs in ((b, a), (a, a)):
            with self.assertRaises(T.TimingError) as cm:
                R.passage(3, transitions=trs)
            self.assertEqual(cm.exception.code, T.NOT_CANONICAL)
        R.passage(3, transitions=(a, T.Transition('p1', 'pauses', 1), b))        # same target, different kind: ordered by kind
        for un in (('insufficient_evidence', 'contradictory'), ('contradictory', 'contradictory')):
            with self.assertRaises(T.TimingError) as cm:
                R.passage(1, uncertainty=un)
            self.assertEqual(cm.exception.code, T.NOT_CANONICAL)

    def test_a_self_transition_is_a_repeat_not_a_dangling_reference(self):
        R.profile(passages=(R.passage(0), R.passage(1, transitions=(T.Transition('p1', 'continues', 9),))))

    def test_exactly_forty_passages_are_valid_and_a_forty_first_is_a_structural_refusal(self):
        ps = tuple(R.passage(i, transitions=(), uncertainty=()) if i else R.passage(0) for i in range(40))
        self.assertEqual(len(R.profile(passages=ps).passages), 40)
        with self.assertRaises(T.TimingError) as cm:
            R.profile(passages=ps + (R.passage(1, transitions=()),))
        self.assertEqual(cm.exception.code, T.STRUCTURAL_LIMIT)


class StructuralBoundTests(unittest.TestCase):
    def test_every_list_limit_is_exact_and_one_over_is_a_structural_refusal(self):
        cases = {
            'transitions': (lambda n: R.passage(30, transitions=tuple(T.Transition(f'p{i}', 'continues', 1) for i in range(1, n + 1))), 4),
            'uncertainty': (lambda n: R.passage(1, uncertainty=tuple(T.UNCERTAINTY_CODES[:1]) * n if n > 3 else T.UNCERTAINTY_CODES[:n]), 3),
            'sources': (lambda n: T.ApprovedProvenance(R.algorithm(), 1, 1, R.evidence(1, 0, 0), tuple(sorted(R.sha(i) for i in range(n)))), 64),
        }
        for name, (make, limit) in cases.items():
            with self.subTest(list=name):
                make(limit)
                with self.assertRaises(T.TimingError) as cm:
                    make(limit + 1)
                self.assertEqual(cm.exception.code, T.STRUCTURAL_LIMIT)

    def test_associations_limit(self):
        def make(n):
            keys = [f'p{i}' for i in range(n)] if n <= 40 else [f'p{i}' for i in range(39)] + ['p39', 'p39']
            return T.ApprovedRevisionDocument(R.sha(1), T.RevisionContext(R.sha(2), 100),
                                              tuple(T.PassageAssociation(k, None if k == 'p0' else 5) for k in keys),
                                              T.RevisionProvenance(R.algorithm(), 1))
        make(40)
        with self.assertRaises(T.TimingError) as cm:
            make(41)
        self.assertEqual(cm.exception.code, T.STRUCTURAL_LIMIT)

    def test_structural_limits_through_bytes_are_refused_while_the_document_is_tiny(self):
        base = R.document_dict(R.profile())
        over = copy.deepcopy(base)
        over['passages'] += [copy.deepcopy(over['passages'][1]) for _ in range(40)]          # 43 passages
        data = R.raw(over)
        self.assertLess(len(data), T.BYTE_LIMITS[T.PROFILE])                                   # a small document, over a structural bound
        refused(self, data, T.STRUCTURAL_LIMIT)
        for field, n, extra in (('transitions', 5, {'to': 'p1', 'kind': 'continues', 'confidence_ppt': 1}),
                                ('uncertainty', 4, 'contradictory')):
            d = copy.deepcopy(base)
            d['passages'][1][field] = [copy.deepcopy(extra) for _ in range(n)]
            refused(self, R.raw(d), T.STRUCTURAL_LIMIT)
        d = copy.deepcopy(base)
        d['provenance']['sources'] = sorted(R.sha(i) for i in range(65))
        refused(self, R.raw(d), T.STRUCTURAL_LIMIT)
        rev = R.document_dict(docs()[T.REVISION])
        rev['associations'] = [{'key': 'p0', 'cue_ordinal': None}] + [{'key': 'p1', 'cue_ordinal': 0}] * 40
        data = R.raw(rev)
        self.assertLess(len(data), T.BYTE_LIMITS[T.REVISION])
        refused(self, data, T.STRUCTURAL_LIMIT)

    def test_the_saturated_maximum_documents_fit_their_byte_bounds_and_round_trip(self):
        sizes = {}
        for kind, d in R.saturated_documents().items():
            data = T.encode_document(d)
            sizes[kind] = len(data)
            self.assertLessEqual(len(data), T.BYTE_LIMITS[kind], kind)
            self.assertEqual(T.decode_document(data), d)
            self.assertIn(b'\\"' * 64, data)
            self.assertIn(b'\\\\' * 64, data)
        # Regression pin of the T0 saturation finding under the FINAL schema (documentation quotes these numbers).
        self.assertEqual(sizes, {T.OBSERVATION: 26_901, T.CANDIDATE: 29_807, T.PROFILE: 29_730, T.REVISION: 1_885})

    def test_with_the_final_schema_no_structurally_valid_document_can_exceed_its_byte_bound(self):
        """The accepted bounds are consistent with the final fields: the saturated documents leave room. The byte bound is therefore
        a second, independent defence, tested separately below."""
        for kind, d in R.saturated_documents().items():
            self.assertLess(len(T.encode_document(d)), T.BYTE_LIMITS[kind])


class ByteBoundTests(unittest.TestCase):
    def pad_to(self, data, n):
        return data + b' ' * (n - len(data))

    def test_each_kinds_byte_bound_is_exact_at_the_boundary_and_one_over(self):
        for kind, d in docs().items():
            limit = T.BYTE_LIMITS[kind]
            data = T.encode_document(d)
            with self.subTest(kind=kind):
                at = self.pad_to(data, limit)
                e = refused(self, at, T.NOT_CANONICAL)                   # within the byte bound: judged on its content, not its size
                self.assertEqual(e.code, T.NOT_CANONICAL)
                refused(self, self.pad_to(data, limit + 1), T.BYTE_LIMIT)

    def test_a_revision_between_four_and_thirty_two_kib_is_refused_by_its_own_kind_limit(self):
        data = T.encode_document(docs()[T.REVISION])
        refused(self, self.pad_to(data, 4097), T.BYTE_LIMIT)
        refused(self, self.pad_to(T.encode_document(docs()[T.PROFILE]), 4097), T.NOT_CANONICAL)    # same size is fine for a profile

    def test_input_beyond_every_limit_is_refused_before_parsing(self):
        refused(self, b'{' * (32 * 1024 + 1), T.BYTE_LIMIT)
        refused(self, b'x' * (10 * 1024 * 1024), T.BYTE_LIMIT)
        refused(self, b' ' * 40_000 + T.encode_document(R.profile()), T.BYTE_LIMIT)

    def test_a_structurally_valid_document_over_its_byte_bound_is_refused_by_the_byte_bound(self):
        d = R.profile()
        data = T.encode_document(d)
        with mock.patch.object(T, 'BYTE_LIMITS', {**T.BYTE_LIMITS, T.PROFILE: len(data) - 1}):
            with self.assertRaises(T.TimingError) as cm:
                T.encode_document(d)
            self.assertEqual(cm.exception.code, T.BYTE_LIMIT)
            refused(self, data, T.BYTE_LIMIT)
        with mock.patch.object(T, 'BYTE_LIMITS', {**T.BYTE_LIMITS, T.PROFILE: len(data)}):
            self.assertEqual(T.decode_document(T.encode_document(d)), d)                 # exactly at the bound is accepted

    def test_a_small_document_over_a_structural_bound_is_refused_by_the_structural_bound(self):
        with mock.patch.object(T, 'BYTE_LIMITS', {k: 10 ** 6 for k in T.KINDS}):         # no byte pressure at all
            with self.assertRaises(T.TimingError) as cm:
                R.profile(passages=tuple(R.passage(i % 40, transitions=()) for i in range(41)))
            self.assertEqual(cm.exception.code, T.STRUCTURAL_LIMIT)

    def test_lists_are_never_truncated_to_fit(self):
        d = R.saturated_documents()[T.PROFILE]
        with mock.patch.object(T, 'BYTE_LIMITS', {**T.BYTE_LIMITS, T.PROFILE: 1000}):
            with self.assertRaises(T.TimingError) as cm:
                T.encode_document(d)
            self.assertEqual(cm.exception.code, T.BYTE_LIMIT)
        self.assertEqual(len(d.passages), 40)                                            # the object is untouched


class HostileInputTests(unittest.TestCase):
    def test_invalid_json_and_encodings(self):
        good = T.encode_document(R.profile())
        for data in (b'', b'{', b'[]', b'null', b'3', b'"x"', good + b'x', good + good, b'{"a":}', good[:-1], b"{'schema':1}",
                     b'\xef\xbb\xbf' + good):
            with self.subTest(data=data[:30]):
                e = refused(self, data, self.code(data))
                self.assertIn(e.code, (T.INVALID_JSON, T.INVALID_OBJECT))
        for data in (b'\xff\xfe{}', good.replace(b'merge-fixture', b'merge-fixtur\xe9'), b'{"a":"\xc3"}', good[:10] + b'\xc0\xaf' + good[10:]):
            refused(self, data, T.INVALID_UTF8)
        for bad in (None, 'str', 5, [1], bytearray, object()):
            if bad is bytearray:
                continue
            with self.assertRaises(T.TimingError) as cm:
                T.decode_document(bad)
            self.assertEqual(cm.exception.code, T.INVALID_TYPE)

    @staticmethod
    def code(data):
        try:
            T.decode_document(data)
        except T.TimingError as e:
            return e.code

    def test_duplicate_keys_at_every_level(self):
        good = T.encode_document(R.profile()).decode()
        for dup in (good.replace('"kind":"timing-profile"', '"kind":"timing-profile","kind":"timing-profile"'),
                    good.replace('"min_mbpm":110000', '"min_mbpm":110000,"min_mbpm":110000', 1),
                    good.replace('"algorithm":{', '"algorithm":{"name":"a",', 1).replace('"name":"a","name"', '"name":"a","name"'),
                    '{"schema":1,"schema":1}'):
            refused(self, dup.encode(), T.DUPLICATE_KEY)

    def test_non_canonical_encodings_are_refused_not_rewritten(self):
        d = R.profile()
        good = T.encode_document(d)
        text = good.decode()
        import json
        obj = json.loads(text)
        variants = {
            'whitespace': json.dumps(obj, sort_keys=True, separators=(', ', ': ')).encode(),
            'indent': json.dumps(obj, sort_keys=True, indent=2).encode(),
            'unsorted keys': json.dumps(dict(sorted(obj.items(), reverse=True)), separators=(',', ':')).encode(),
            'trailing newline': good + b'\n',
            'leading space': b' ' + good,
            'negative zero': good.replace(b'"dropouts":0', b'"dropouts":-0'),
            'escaped plain char': good.replace(b'"timing-profile"', b'"timing\\u002dprofile"'),
            'escaped letter': good.replace(b'"timing-profile"', b'"timing-profil\\u0065"'),
            'escaped slash': good.replace(b'merge-fixture', b'merge\\/fixture'),
        }
        for label, data in variants.items():
            with self.subTest(label=label):
                self.assertNotEqual(data, good)
                refused(self, data, T.NOT_CANONICAL)
        # raw non-ASCII text is not even valid provenance text, whatever its encoding
        refused(self, good.replace(b'merge-fixture', 'merge-fixtur\u00e9'.encode()), T.INVALID_PROVENANCE)
        self.assertEqual(T.decode_document(good), d)                    # while the canonical bytes themselves are accepted

    def test_nesting_and_malformed_collections(self):
        refused(self, b'[' * 20_000, T.NESTING_TOO_DEEP)
        refused(self, b'{"a":' * 5_000 + b'1' + b'}' * 5_000, T.NESTING_TOO_DEEP)
        refused(self, b'[' * 9 + b']' * 9, T.NESTING_TOO_DEEP)
        deep = R.document_dict(R.profile())
        node = deep['passages'][0]
        for _ in range(10):
            node['transitions'] = [{'x': None}]
            node = node['transitions'][0]
        refused(self, R.raw(deep), T.NESTING_TOO_DEEP)
        for bad in ({}, 5, 'x', None, [[]], [None]):
            for fld in ('passages',):
                refused(self, mutated(T.PROFILE, (fld,), bad), self.code(mutated(T.PROFILE, (fld,), bad)))
        text_with_brackets = R.profile(provenance=T.ApprovedProvenance(T.Algorithm('[[[[[[[[[[[[[[[', '{{{{{{{{{{{{{{{{'), 1, 1, R.evidence(1, 0, 0), ()))
        self.assertEqual(T.decode_document(T.encode_document(text_with_brackets)), text_with_brackets)   # brackets in strings are text

    def test_unknown_kind_unsupported_and_malformed_schema(self):
        base = R.document_dict(R.profile())
        refused(self, R.raw({**base, 'kind': 'timing-mystery'}), T.UNKNOWN_KIND)
        refused(self, R.raw({**base, 'kind': 7}), T.INVALID_TYPE)
        for newer in (2, 3, 99, 2 ** 70):
            refused(self, R.raw({**base, 'schema': newer}), T.UNSUPPORTED_SCHEMA)
        refused(self, R.raw({**base, 'schema': 2, 'kind': 'timing-mystery', 'novel': {'x': 1}}), T.UNSUPPORTED_SCHEMA)   # newer wins
        for bad in (True, 1.0, '1', None, [1]):
            refused(self, R.raw({**base, 'schema': bad}), T.INVALID_TYPE)
        for low in (0, -1):
            refused(self, R.raw({**base, 'schema': low}), T.OUT_OF_RANGE)
        for k in ('schema', 'kind'):
            refused(self, R.raw({x: y for x, y in base.items() if x != k}), T.MISSING_FIELD)

    def test_a_newer_schema_is_never_partly_interpreted_or_downgraded(self):
        for kind, d in docs().items():
            doc = R.document_dict(d)
            doc['schema'] = 2
            doc['a_field_of_the_future'] = {'anything': [1, 2, 3]}
            e = refused(self, R.raw(doc), T.UNSUPPORTED_SCHEMA)
            self.assertIn('newer Cue', e.detail)

    def test_wrong_kind_is_distinct_from_unknown_kind(self):
        for kind, d in docs().items():
            data = T.encode_document(d)
            for other in T.KINDS:
                if other != kind:
                    refused(self, data, T.WRONG_KIND, expected_kind=other)
            self.assertEqual(T.decode_document(data, expected_kind=kind), d)

    def test_unknown_and_missing_fields_at_every_object_level(self):
        for kind, d in docs().items():
            base = R.document_dict(d)
            objects = [(p, v) for p, v in R.paths(base) if isinstance(v, dict)]
            for path, obj in objects:
                with self.subTest(kind=kind, path=path):
                    refused(self, R.raw(R.set_at(base, path + ('zz_unknown',), 1)), T.UNKNOWN_FIELD)
                    for key in obj:
                        if path == () and key in ('schema', 'kind'):
                            continue
                        trimmed = copy.deepcopy(base)
                        node = trimmed
                        for p in path:
                            node = node[p]
                        del node[key]
                        refused(self, R.raw(trimmed), T.MISSING_FIELD)

    def test_nothing_can_persist_phase_anchor_position_state_device_or_local_identity(self):
        banned = ('beat_phase', 'beat_phase_us', 'phase', 'beat_anchor', 'anchor_us', 'sample_position', 'position', 'tempo_state',
                  'live_tempo_mbpm', 'tracking_state', 'tracking', 'device_id', 'device', 'usb_id', 'port', 'cue_id', 'layer_id',
                  'asset_id', 'song_id', 'store_id', 'path', 'raw_audio', 'audio', 'samples', 'beats', 'beat_positions', 'metadata',
                  'extensions', 'extra', 'notes', 'comment', 'label', 'tags')
        for kind, d in docs().items():
            base = R.document_dict(d)
            for path, obj in ((p, v) for p, v in R.paths(base) if isinstance(v, dict)):
                for name in banned:
                    for value in (1, 'x', [], {'nested': 1}, None, [1, 2]):
                        with self.subTest(kind=kind, path=path, name=name):
                            refused(self, R.raw(R.set_at(base, path + (name,), value)), T.UNKNOWN_FIELD)

    def test_free_text_is_bounded_ascii_so_it_cannot_carry_structure(self):
        for bad in ('', 'x' * 65, ' x', 'x ', 'a\nb', 'a\tb', 'café', '‮evil', 'a\x00b', 'a\x7fb', '\ud800', 'emoji\U0001f600', 5, None):
            with self.subTest(text=repr(bad)[:20]), self.assertRaises(T.TimingError) as cm:
                T.Algorithm(bad, 'v')
            self.assertIn(cm.exception.code, (T.INVALID_PROVENANCE, T.INVALID_TYPE))
        T.Algorithm('x', 'y')
        T.Algorithm('x' * 64, 'a b c')
        for good in ('say "hi"', 'back\\slash', "it's", '<script>', '{"k":1}', 'a/b:c', '~!@#$%^&*()'):
            a = T.Algorithm(good, good)
            p = R.profile(provenance=T.ApprovedProvenance(a, 1, 1, R.evidence(1, 0, 0), ()))
            self.assertEqual(T.decode_document(T.encode_document(p)), p)

    def test_invalid_uuid_and_digest_syntax(self):
        for bad in ('3B1F6A52-9C3E-4D8A-8F41-2E6A7C9D0B15', '3b1f6a52-9c3e-1d8a-8f41-2e6a7c9d0b15', '3b1f6a52-9c3e-4d8a-cf41-2e6a7c9d0b15',
                    '3b1f6a529c3e4d8a8f412e6a7c9d0b15', '', 'x', None, 5):
            with self.subTest(uuid=bad), self.assertRaises(T.TimingError) as cm:
                T.ObservationRun(bad, 5, T.RunEnd('unavailable', None))
            self.assertEqual(cm.exception.code, T.INVALID_UUID)
        for kind, path in ((T.CANDIDATE, ('lineage', 'based_on')), (T.REVISION, ('profile',)), (T.REVISION, ('context', 'structure')),
                           (T.PROFILE, ('provenance', 'sources', 0)), (T.CANDIDATE, ('lineage', 'sources', 0))):
            for bad in (R.sha(1).upper(), R.sha(1)[:63], R.sha(1) + '0', 'sha256:' + R.sha(1), '0' * 64 + '\n', 'g' * 64, 5, ''):
                with self.subTest(path=path, digest=str(bad)[:12]):
                    refused(self, mutated(kind, path, bad), T.INVALID_DIGEST)

    def test_nested_object_shapes(self):
        for kind in T.KINDS:
            base = R.document_dict(docs()[kind])
            for path, v in R.paths(base):
                if isinstance(v, dict) and path:
                    for bad in ([], 5, 'x', None, True):
                        with self.subTest(kind=kind, path=path, bad=bad):
                            refused(self, R.raw(R.set_at(base, path, bad)), self.code(R.raw(R.set_at(base, path, bad))))

    def test_only_documented_refusals_ever_escape_for_any_single_hostile_substitution(self):
        hostile = (True, False, None, 0, -1, 1.5, 2 ** 70, '', 'x', '5', [], {}, [None], {'a': 1}, 'p1', 'p40', R.sha(9)[:-1])
        n = 0
        for kind, d in docs().items():
            base = R.document_dict(d)
            for path, _ in R.paths(base):
                if not path:
                    continue
                for value in hostile:
                    data = R.raw(R.set_at(base, path, value))
                    try:
                        T.decode_document(data)
                    except T.TimingError as e:
                        self.assertIn(e.code, T.REFUSAL_CODES)
                    n += 1
        self.assertGreater(n, 1500)

    def test_every_refusal_code_is_documented_unique_and_upper_snake(self):
        self.assertEqual(len(set(T.REFUSAL_CODES)), len(T.REFUSAL_CODES))
        for c in T.REFUSAL_CODES:
            self.assertRegex(c, r'[A-Z][A-Z_]+')
            self.assertEqual(getattr(T, c), c)
        declared = {v for k, v in vars(T).items() if k.isupper() and isinstance(v, str) and k == v}
        self.assertEqual(declared, set(T.REFUSAL_CODES))

    def test_refusal_messages_never_echo_unbounded_input(self):
        base = R.document_dict(R.profile())
        base['x' * 5000] = 1
        e = refused(self, R.raw(base), T.UNKNOWN_FIELD)
        self.assertLess(len(str(e)), 300)


class AssociationTests(unittest.TestCase):
    def rev(self, associations, cue_count=3):
        return T.ApprovedRevisionDocument(R.sha(1), T.RevisionContext(R.sha(2), cue_count), tuple(associations),
                                          T.RevisionProvenance(R.algorithm(), 1))

    def test_valid_associations(self):
        r = self.rev(R.associations())
        self.assertEqual([a.key for a in r.associations], ['p0', 'p1', 'p2'])
        self.assertIsNone(r.associations[0].cue_ordinal)
        self.rev([T.PassageAssociation('p0', None)])                      # a song-level-only approval
        self.rev([T.PassageAssociation('p1', 0)])                         # a passage-only approval: p0 is optional
        self.rev([T.PassageAssociation('p3', 2), T.PassageAssociation('p9', 0)])
        self.rev([T.PassageAssociation('p0', None), T.PassageAssociation('p1', 2), T.PassageAssociation('p2', 2)])   # two passages, one cue

    def test_invalid_incomplete_or_ambiguous_associations(self):
        P0 = T.PassageAssociation('p0', None)
        cases = {
            'empty': ([], T.INVALID_ASSOCIATION),
            'p0 with an ordinal': ([T.PassageAssociation('p0', 0)], T.INVALID_ASSOCIATION),
            'other passage with null': ([P0, T.PassageAssociation('p1', None)], T.INVALID_ASSOCIATION),
            'duplicate key': ([P0, T.PassageAssociation('p1', 0), T.PassageAssociation('p1', 1)], T.INVALID_ASSOCIATION),
            'unsorted': ([P0, T.PassageAssociation('p2', 0), T.PassageAssociation('p1', 1)], T.NOT_CANONICAL),
            'ordinal at cue count': ([P0, T.PassageAssociation('p1', 3)], T.INVALID_ORDINAL),
            'ordinal beyond': ([P0, T.PassageAssociation('p1', 4095)], T.INVALID_ORDINAL),
        }
        for label, (assoc, code) in cases.items():
            with self.subTest(label=label), self.assertRaises(T.TimingError) as cm:
                self.rev(assoc)
            self.assertEqual(cm.exception.code, code)
        for bad in (-1, 4096, 10 ** 9):
            with self.assertRaises(T.TimingError) as cm:
                T.PassageAssociation('p1', bad)
            self.assertEqual(cm.exception.code, T.INVALID_ORDINAL)
        for bad in (True, 1.0, '1', []):
            with self.assertRaises(T.TimingError) as cm:
                T.PassageAssociation('p1', bad)
            self.assertEqual(cm.exception.code, T.INVALID_TYPE)

    def test_association_keys_and_ordinals_through_bytes(self):
        base = R.document_dict(docs()[T.REVISION])
        refused(self, R.raw(R.set_at(base, ('associations', 1, 'cue_ordinal'), 2)), T.INVALID_ORDINAL)          # cue_count is 2
        refused(self, R.raw(R.set_at(base, ('associations', 1, 'cue_ordinal'), -1)), T.INVALID_ORDINAL)
        refused(self, R.raw(R.set_at(base, ('associations', 1, 'key'), 'p0')), T.INVALID_ASSOCIATION)
        refused(self, R.raw(R.set_at(base, ('associations', 2, 'key'), 'p1')), T.INVALID_ASSOCIATION)
        refused(self, R.raw(R.set_at(base, ('associations', 2, 'key'), 'p77')), T.INVALID_PASSAGE_KEY)
        refused(self, R.raw(R.set_at(base, ('associations',), list(reversed(base['associations'])))), T.NOT_CANONICAL)
        refused(self, R.raw(R.set_at(base, ('associations',), [])), T.INVALID_ASSOCIATION)
        refused(self, R.raw(R.set_at(base, ('context', 'cue_count'), 0)), T.OUT_OF_RANGE)

    def test_associations_must_cover_exactly_the_profile_passages(self):
        prof = R.profile()
        T.check_associations(R.revision(R.sha(1), R.sha(2), 3), prof)
        for keys, ords in ((('p0', 'p1'), (None, 0)), (('p0', 'p1', 'p2', 'p3'), (None, 0, 1, 2)), (('p0', 'p1', 'p3'), (None, 0, 1))):
            with self.subTest(keys=keys), self.assertRaises(T.TimingError) as cm:
                T.check_associations(R.revision(R.sha(1), R.sha(2), 3, associations=R.associations(keys, ords)), prof)
            self.assertEqual(cm.exception.code, T.INVALID_ASSOCIATION)


class PinTests(unittest.TestCase):
    def test_a_valid_pin_and_its_syntax(self):
        pin = T.PublishedTimingPin('alpha', R.REVISION_ID, R.sha(1))
        self.assertEqual(pin.as_document(), {'song_id': 'alpha', 'revision_id': R.REVISION_ID, 'revision_digest': R.sha(1)})
        for bad in ('', ' x', 'x' * 129, 'a/b', None, 5, '../x'):
            with self.subTest(song=bad), self.assertRaises(T.TimingError) as cm:
                T.PublishedTimingPin(bad, R.REVISION_ID, R.sha(1))
            self.assertEqual(cm.exception.code, T.INVALID_IDENTITY)
        with self.assertRaises(T.TimingError) as cm:
            T.PublishedTimingPin('alpha', 'not-a-uuid', R.sha(1))
        self.assertEqual(cm.exception.code, T.INVALID_UUID)
        with self.assertRaises(T.TimingError) as cm:
            T.PublishedTimingPin('alpha', R.REVISION_ID, 'abc')
        self.assertEqual(cm.exception.code, T.INVALID_DIGEST)

    def test_a_pin_carries_no_profile_digest_and_is_not_a_portable_document(self):
        self.assertNotIn('profile', {f.name for f in dataclasses.fields(T.PublishedTimingPin)})
        self.assertNotIsInstance(T.PublishedTimingPin('a', R.REVISION_ID, R.sha(1)), T.DOCUMENT_TYPES)
        with self.assertRaises(T.TimingError):
            T.encode_document(T.PublishedTimingPin('a', R.REVISION_ID, R.sha(1)))


if __name__ == '__main__':
    unittest.main()
