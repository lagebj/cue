"""V4T T2: the timing transactions (observe, candidate, approve, retire, return, discard, reset), their authority, preconditions,
identity rules and every confirmed bound at its boundary and one beyond. Real temporary store; the documents are built through the
production constructors and validated by the production decoder."""
import json
import os
import unittest
from dataclasses import replace

from cue.domain import timing as T
from cue.store import errors as E
from cue.store import timing_records as TR
from cue.store.errors import StoreError
from tests import timingrig as R
from tests.storerig import rd
from tests.timingstorerig import MODE, SONG, TimingRig


class Base(unittest.TestCase):
    def setUp(self):
        self.r = TimingRig(enable=True)
        self.addCleanup(self.r.cleanup)

    def ts(self, song=SONG):
        return self.r.store.catalog.timing.song(song)

    def refuses(self, code, fn, reason=None, constraint=None):
        gen, cat = self.r.gen, rd(os.path.join(self.r.root, 'catalog.json'))
        with self.assertRaises(StoreError) as c:
            fn()
        self.assertEqual(c.exception.code, code, c.exception.detail)
        if reason:
            self.assertEqual(c.exception.detail.get('reason'), reason)
        if constraint:
            self.assertEqual(c.exception.detail.get('constraint'), constraint)
        self.assertEqual((self.r.gen, rd(os.path.join(self.r.root, 'catalog.json'))), (gen, cat))      # nothing changed
        self.assertEqual((os.listdir(os.path.join(self.r.root, 'pending')), os.listdir(os.path.join(self.r.root, 'staging'))), ([], []))
        return c.exception


class AuthorityTests(Base):
    def test_performance_has_no_timing_write_path_at_all(self):
        r = self.r
        r.observe(0)
        r.add_candidate(0)
        r.approve()
        rev = self.ts().revisions[0].revision_id
        cur = self.ts().current_candidate
        forbidden = dict(mode='performance', authorised=True)
        calls = [lambda: r.store.observe(SONG, r.observation(1), **forbidden, expected_generation=r.gen),
                 lambda: r.store.candidate(SONG, r.candidate(1), working=r.working(), **forbidden, expected_generation=r.gen),
                 lambda: r.store.approve(SONG, song_revision_id='r1', candidate_id=cur.candidate_id, candidate_digest=cur.digest,
                                         working=dict(self.ts().working), **forbidden, idle=True, expected_generation=r.gen),
                 lambda: r.store.retire(SONG, rev, **forbidden, idle=True, expected_generation=r.gen),
                 lambda: r.store.return_to_revision(SONG, rev, song_revision_id='r1', **forbidden, idle=True, expected_generation=r.gen),
                 lambda: r.store.discard(SONG, observation=self.ts().observations[0].digest, **forbidden, idle=True, expected_generation=r.gen),
                 lambda: r.store.reset(SONG, reviewed=[], **forbidden, idle=True, expected_generation=r.gen)]
        for call in calls:
            self.refuses(E.TIMING_WRITE_FORBIDDEN, call)

    def test_only_rehearsal_may_retain_an_observation(self):
        for mode in ('creative', 'management'):
            self.refuses(E.TIMING_WRITE_FORBIDDEN, lambda m=mode: self.r.store.observe(
                SONG, self.r.observation(), mode=m, authorised=True, expected_generation=self.r.gen))

    def test_approval_needs_creative_or_rehearsal_and_never_management(self):
        self.r.observe(0)
        self.r.add_candidate(0)
        cur = self.ts().current_candidate
        self.refuses(E.TIMING_WRITE_FORBIDDEN, lambda: self.r.approve(mode='management'))
        self.r.approve(mode='creative')
        self.assertEqual(len(self.ts().revisions), 1)

    def test_an_explicit_authorisation_idle_and_fresh_revision_are_each_required(self):
        self.r.observe(0)
        self.r.add_candidate(0)
        self.refuses(E.TIMING_REFUSED, lambda: self.r.approve(authorised=False), reason='NOT_AUTHORISED')
        self.refuses(E.NOT_IDLE, lambda: self.r.approve(idle=False))
        self.refuses(E.REVISION_CONFLICT, lambda: self.r.approve(expected_generation=self.r.gen - 1))
        self.refuses(E.TIMING_REFUSED, lambda: self.r.approve(expected_generation=None), reason='REVISION_REQUIRED')

    def test_reset_is_management_only(self):
        self.r.observe(0)
        self.refuses(E.TIMING_WRITE_FORBIDDEN, lambda: self.r.store.reset(
            SONG, reviewed=[self.ts().observations[0].digest], mode='rehearsal', authorised=True, idle=True, expected_generation=self.r.gen))


class ObserveCandidateTests(Base):
    def test_an_observation_and_its_candidate_commit_atomically_in_one_generation(self):
        g = self.r.gen
        self.r.store.observe(SONG, self.r.observation(0), candidate=self.r.candidate(0), working=self.r.working(), **MODE, expected_generation=g)
        self.assertEqual(self.r.gen, g + 1)
        ts = self.ts()
        self.assertEqual((len(ts.observations), len(ts.candidates), ts.observations[0].seq, ts.candidates[0].seq), (1, 1, g + 1, g + 1))
        self.assertEqual(dict(ts.working), self.r.working())

    def test_an_invalid_candidate_leaves_the_observation_unretained_too(self):
        bad = dict(self.r.working(), p1='no-such-cue')
        self.refuses(E.TIMING_INVALID, lambda: self.r.store.observe(
            SONG, self.r.observation(0), candidate=self.r.candidate(0), working=bad, **MODE, expected_generation=self.r.gen))
        self.assertTrue(self.ts().empty)
        self.assertEqual(os.listdir(os.path.join(self.r.root, 'objects')).__len__(), 2)       # the two audio assets only

    def test_a_document_is_validated_from_its_actual_bytes_kind_and_canonical_form(self):
        obs = self.r.observation(0)
        self.refuses(E.TIMING_INVALID, lambda: self.r.store.observe(SONG, obs[:-3], **MODE, expected_generation=self.r.gen))
        self.refuses(E.TIMING_INVALID, lambda: self.r.store.observe(SONG, self.r.candidate(0), **MODE, expected_generation=self.r.gen))   # wrong kind
        self.refuses(E.TIMING_INVALID, lambda: self.r.store.observe(SONG, obs + b' ', **MODE, expected_generation=self.r.gen))           # not canonical
        self.refuses(E.TIMING_INVALID, lambda: self.r.store.observe(SONG, 'text', **MODE, expected_generation=self.r.gen))

    def test_a_duplicate_run_or_document_is_refused(self):
        self.r.observe(0)
        self.refuses(E.TIMING_REFUSED, lambda: self.r.observe(0), reason='DUPLICATE_OBSERVATION')

    def test_an_observation_of_a_structure_the_song_never_had_is_refused(self):
        other = T.encode_document(replace(R.observation(), attribution=R.attribution()))          # the fixture structure, not this song's
        self.refuses(E.TIMING_STALE, lambda: self.r.store.observe(SONG, other, **MODE, expected_generation=self.r.gen), reason='STRUCTURE_UNKNOWN')

    def test_an_unknown_song_is_refused(self):
        self.refuses(E.TIMING_UNKNOWN, lambda: self.r.store.observe('nobody', self.r.observation(), **MODE, expected_generation=self.r.gen))

    def test_a_working_association_needs_a_candidate(self):
        self.refuses(E.TIMING_REFUSED, lambda: self.r.store.observe(
            SONG, self.r.observation(), working=self.r.working(), **MODE, expected_generation=self.r.gen), reason='CANDIDATE_MISSING')

    def test_the_association_must_name_exactly_the_candidates_passages_and_map_p0_to_none(self):
        w = self.r.working()
        for bad in ({**w, 'p0': w['p1']}, {k: v for k, v in w.items() if k != 'p2'}, {**w, 'p9': w['p1']}, None):
            self.refuses(E.TIMING_INVALID, lambda b=bad: self.r.store.candidate(
                SONG, self.r.candidate(0), working=b, **MODE, expected_generation=self.r.gen))

    def test_the_latest_candidate_is_the_last_in_catalog_order_not_the_newest_by_any_clock(self):
        self.r.add_candidate(0)
        self.r.add_candidate(1)
        ids = [c.candidate_id for c in self.ts().candidates]
        self.assertEqual(self.ts().current_candidate.candidate_id, ids[-1])
        self.assertEqual([c.seq for c in self.ts().candidates], sorted(c.seq for c in self.ts().candidates))

    def test_a_candidate_names_its_base_revision_consistently(self):
        self.r.add_candidate(0)
        self.r.approve()
        rv = self.ts().revisions[0]
        self.refuses(E.TIMING_STALE, lambda: self.r.add_candidate(1, based_on=rv.revision_id, based_digest=None), reason='BASE_MISMATCH')
        self.refuses(E.TIMING_UNKNOWN, lambda: self.r.add_candidate(1, based_on='44444444-4444-4444-8444-444444444444', based_digest=rv.revision_digest))
        self.r.add_candidate(1, based_on=rv.revision_id, based_digest=rv.revision_digest)
        self.assertEqual(self.ts().current_candidate.based_on, rv.revision_id)


class ApproveTests(Base):
    def setUp(self):
        super().setUp()
        self.r.observe(0)
        self.r.add_candidate(0)

    def test_approval_writes_profile_and_revision_in_one_transaction_with_a_new_identity(self):
        g, sel, builds = self.r.gen, rd(os.path.join(self.r.root, 'selection.json')), sorted(os.listdir(os.path.join(self.r.root, 'builds')))
        self.r.approve()
        self.assertEqual(self.r.gen, g + 1)
        rv = self.ts().revisions[0]
        self.assertEqual((rv.index, rv.state, rv.supersedes, rv.seq), (1, 'approved', None, g + 1))
        for d in (rv.profile_digest, rv.revision_digest):
            self.assertEqual(self.r.store.catalog.objects[d].category, 'timing')
        self.assertEqual((rd(os.path.join(self.r.root, 'selection.json')), sorted(os.listdir(os.path.join(self.r.root, 'builds')))), (sel, builds))

    def test_a_second_approval_supersedes_the_first_and_never_touches_it(self):
        self.r.approve()
        first = self.ts().revisions[0]
        self.r.add_candidate(1)
        self.r.approve()
        a, b = self.ts().revisions
        self.assertEqual((a, b.index, b.supersedes), (first, 2, first.revision_id))
        self.assertEqual(self.ts().current_approved.revision_id, b.revision_id)

    def test_equal_document_bytes_do_not_collapse_logical_revisions(self):
        self.r.approve()
        first = self.ts().revisions[0]
        self.r.store.return_to_revision(SONG, first.revision_id, song_revision_id='r1', **MODE, idle=True, expected_generation=self.r.gen)
        a, b = self.ts().revisions
        self.assertNotEqual(a.revision_id, b.revision_id)
        self.assertEqual((a.revision_digest, a.profile_digest), (b.revision_digest, b.profile_digest))
        self.assertEqual(b.index, 2)

    def test_the_exact_reviewed_candidate_and_working_association_are_required(self):
        cur = self.ts().current_candidate
        self.refuses(E.TIMING_STALE, lambda: self.r.approve(candidate_digest='0' * 64), reason='CANDIDATE_CHANGED')
        self.refuses(E.TIMING_STALE, lambda: self.r.approve(candidate_id='44444444-4444-4444-8444-444444444444'), reason='CANDIDATE_CHANGED')
        self.refuses(E.TIMING_STALE, lambda: self.r.approve(working={**self.r.working(), 'p1': self.r.cue_ids()[1]}), reason='WORKING_CHANGED')
        self.r.add_candidate(1)
        self.refuses(E.TIMING_STALE, lambda: self.r.approve(candidate_id=cur.candidate_id, candidate_digest=cur.digest), reason='CANDIDATE_CHANGED')

    def test_the_song_revision_must_be_a_published_revision_of_this_song(self):
        self.refuses(E.TIMING_STALE, lambda: self.r.approve(song_revision_id='draft'))

    def test_approval_binds_the_meaning_to_the_exact_revision_structure_not_a_name(self):
        self.r.approve()
        rv = self.ts().revisions[0]
        doc = T.decode_document(rd(self.r.store.objects.path(rv.revision_digest)), expected_kind=T.REVISION)
        st = self.r.structure()
        self.assertEqual((doc.context.structure, doc.context.cue_count), (st.digest, st.cue_count))
        self.assertEqual([(a.key, a.cue_ordinal) for a in doc.associations], [('p0', None), ('p1', 0), ('p2', 1)])


class RetireReturnTests(Base):
    def setUp(self):
        super().setUp()
        self.r.add_candidate(0)
        self.r.approve()
        self.rv = self.ts().revisions[0]

    def test_retire_is_a_state_change_only(self):
        objs = sorted(os.listdir(os.path.join(self.r.root, 'objects')))
        self.r.store.retire(SONG, self.rv.revision_id, **MODE, idle=True, expected_generation=self.r.gen)
        got = self.ts().revisions[0]
        self.assertEqual((got.state, got.revision_digest, got.profile_digest, got.index), ('retired', self.rv.revision_digest, self.rv.profile_digest, 1))
        self.assertEqual(sorted(os.listdir(os.path.join(self.r.root, 'objects'))), objs)

    def test_retiring_twice_or_an_unknown_revision_is_refused(self):
        self.r.store.retire(SONG, self.rv.revision_id, **MODE, idle=True, expected_generation=self.r.gen)
        self.refuses(E.TIMING_REFUSED, lambda: self.r.store.retire(SONG, self.rv.revision_id, **MODE, idle=True, expected_generation=self.r.gen),
                     reason='ALREADY_RETIRED')
        self.refuses(E.TIMING_UNKNOWN, lambda: self.r.store.retire(SONG, 'nope', **MODE, idle=True, expected_generation=self.r.gen))

    def test_return_creates_a_new_logical_revision_reusing_the_documents_and_writes_no_object(self):
        objs = sorted(os.listdir(os.path.join(self.r.root, 'objects')))
        self.r.store.retire(SONG, self.rv.revision_id, **MODE, idle=True, expected_generation=self.r.gen)
        self.r.store.return_to_revision(SONG, self.rv.revision_id, song_revision_id='r1', **MODE, idle=True, expected_generation=self.r.gen)
        old, new = self.ts().revisions
        self.assertEqual((old.state, new.state, new.index), ('retired', 'approved', 2))
        self.assertEqual((new.revision_digest, new.profile_digest), (old.revision_digest, old.profile_digest))
        self.assertEqual(sorted(os.listdir(os.path.join(self.r.root, 'objects'))), objs)

    def test_return_is_refused_against_a_structure_the_earlier_meaning_was_not_approved_for(self):
        from dataclasses import replace as rep
        from cue.domain.model import Cue, Extent, Layer, Termination

        def edit(lib, new):
            lib = lib.begin_revision(SONG)
            s = lib.song(SONG)
            extra = Cue('alpha-c3', 'third', Termination.LEGACY, (Layer('alpha-l3', lib.assets[0].asset_id, 'A', Extent.FINITE),))
            songs = tuple(rep(x, draft=rep(x.draft, cues=x.draft.cues + (extra,))) if x.song_id == SONG else x for x in lib.songs)
            return rep(lib, songs=songs).publish_draft(SONG, 'r2')
        self.r.store.commit_library(edit=edit, expected_generation=self.r.gen)
        self.refuses(E.TIMING_STALE, lambda: self.r.store.return_to_revision(
            SONG, self.rv.revision_id, song_revision_id='r2', **MODE, idle=True, expected_generation=self.r.gen))


class DiscardResetTests(Base):
    def setUp(self):
        super().setUp()
        self.r.observe(0)
        self.r.add_candidate(0)
        self.r.approve()
        self.r.observe(1)
        self.r.add_candidate(1)

    def test_discarding_the_current_candidate_removes_its_working_association(self):
        cur = self.ts().current_candidate
        self.r.store.discard(SONG, candidate_id=cur.candidate_id, **MODE, idle=True, expected_generation=self.r.gen)
        ts = self.ts()
        self.assertNotIn(cur.candidate_id, [c.candidate_id for c in ts.candidates])
        self.assertEqual(dict(ts.working), {})
        self.assertEqual(len(ts.revisions), 1)

    def test_discarding_an_older_candidate_keeps_the_current_association(self):
        old = self.ts().candidates[0]
        w = dict(self.ts().working)
        self.r.store.discard(SONG, candidate_id=old.candidate_id, **MODE, idle=True, expected_generation=self.r.gen)
        self.assertEqual(dict(self.ts().working), w)

    def test_discarding_an_observation_leaves_everything_else(self):
        o = self.ts().observations[0]
        self.r.store.discard(SONG, observation=o.digest, **MODE, idle=True, expected_generation=self.r.gen)
        self.assertEqual(len(self.ts().observations), 1)
        self.assertEqual(len(self.ts().revisions), 1)

    def test_exactly_one_target_is_required_and_an_approved_revision_is_never_a_target(self):
        self.refuses(E.TIMING_REFUSED, lambda: self.r.store.discard(SONG, **MODE, idle=True, expected_generation=self.r.gen), reason='TARGET_REQUIRED')
        rv = self.ts().revisions[0]
        self.refuses(E.TIMING_UNKNOWN, lambda: self.r.store.discard(SONG, candidate_id=rv.revision_id, **MODE, idle=True, expected_generation=self.r.gen))

    def test_reset_removes_all_working_data_and_never_an_approved_revision(self):
        ts = self.ts()
        reviewed = sorted({o.digest for o in ts.observations} | {c.digest for c in ts.candidates})
        keep = ts.revisions
        self.r.store.reset(SONG, reviewed=reviewed, mode='management', authorised=True, idle=True, expected_generation=self.r.gen)
        got = self.ts()
        self.assertEqual((got.observations, got.candidates, dict(got.working), got.revisions), ((), (), {}, keep))
        self.assertIsNotNone(self.r.store.catalog.timing)                               # and the store stays format 2
        self.assertEqual(json.loads(rd(os.path.join(self.r.root, 'catalog.json')))['format'], 2)

    def test_reset_refuses_a_set_the_operator_did_not_review(self):
        ts = self.ts()
        reviewed = sorted({o.digest for o in ts.observations} | {c.digest for c in ts.candidates})
        self.refuses(E.TIMING_STALE, lambda: self.r.store.reset(SONG, reviewed=reviewed[:-1], mode='management', authorised=True, idle=True,
                                                                expected_generation=self.r.gen), reason='REVIEW_STALE')

    def test_unreferenced_working_documents_are_collected_only_by_recovery_and_approved_ones_never(self):
        ts = self.ts()
        reviewed = sorted({o.digest for o in ts.observations} | {c.digest for c in ts.candidates})
        rv = ts.revisions[0]
        self.r.store.reset(SONG, reviewed=reviewed, mode='management', authorised=True, idle=True, expected_generation=self.r.gen)
        names = set(os.listdir(os.path.join(self.r.root, 'objects')))
        self.assertTrue({rv.profile_digest, rv.revision_digest} <= names)
        self.assertFalse(set(reviewed) & names)         # the root-understanding recovery removed what no root names

    def test_no_dangling_association_survives_any_removal(self):
        for c in list(self.ts().candidates):
            self.r.store.discard(SONG, candidate_id=c.candidate_id, **MODE, idle=True, expected_generation=self.r.gen)
        self.assertEqual((self.ts().candidates, dict(self.ts().working)), ((), {}))


class BoundTests(Base):
    """Every confirmed per-song bound, at its limit and one beyond: refused before commit with a stable constraint, nothing trimmed."""

    def test_twelve_observations_are_accepted_and_the_thirteenth_refused(self):
        for n in range(T.MAX_OBSERVATIONS_PER_SONG):
            self.r.observe(n)
        self.assertEqual(len(self.ts().observations), 12)
        self.refuses(E.TIMING_BOUND_EXCEEDED, lambda: self.r.observe(12), constraint=TR.OBSERVATIONS_PER_SONG)
        self.assertEqual(len(self.ts().observations), 12)                                   # nothing silently trimmed

    def test_three_candidates_are_accepted_and_the_fourth_refused(self):
        for n in range(T.MAX_CANDIDATES_PER_SONG):
            self.r.add_candidate(n)
        self.refuses(E.TIMING_BOUND_EXCEEDED, lambda: self.r.add_candidate(3), constraint=TR.CANDIDATES_PER_SONG)
        self.assertEqual(len(self.ts().candidates), 3)

    def test_sixteen_revisions_including_retired_are_accepted_and_the_seventeenth_refused(self):
        self.r.add_candidate(0)
        self.r.approve()
        first = self.ts().revisions[0].revision_id
        for k in range(1, T.MAX_REVISIONS_PER_SONG):
            self.r.store.return_to_revision(SONG, first, song_revision_id='r1', **MODE, idle=True, expected_generation=self.r.gen)
        self.assertEqual(len(self.ts().revisions), 16)
        self.refuses(E.TIMING_BOUND_EXCEEDED, lambda: self.r.store.return_to_revision(
            SONG, first, song_revision_id='r1', **MODE, idle=True, expected_generation=self.r.gen), constraint=TR.REVISIONS_PER_SONG)
        self.r.store.retire(SONG, first, **MODE, idle=True, expected_generation=self.r.gen)           # a retired revision still counts
        self.assertEqual(len(self.ts().revisions), 16)

    def test_the_unique_document_bound_is_the_sum_of_the_per_kind_bounds(self):
        self.assertEqual(T.UNIQUE_DOCUMENTS_PER_SONG, 12 + 3 + 16 * 2)

    def test_the_store_wide_bounds_are_checked_on_the_records(self):
        songs = {f's{n}': TR.TimingSong((TR.ObservationRecord('%064x' % n, '11111111-1111-4111-8111-%012d' % n, 1),)) for n in range(513)}
        self.assertEqual(TR.bounds_problem(TR.TimingCatalog(songs)), TR.SONGS_PER_STORE)
        self.assertIsNone(TR.bounds_problem(TR.TimingCatalog({k: v for k, v in list(songs.items())[:512]})))
        many = TR.TimingSong(tuple(TR.ObservationRecord('%064x' % n, '11111111-1111-4111-8111-%012d' % n, n + 1) for n in range(12)))
        self.assertEqual(T.MAX_LOGICAL_DOCUMENT_REFERENCES, 512 * 47)
        self.assertEqual(TR.TimingCatalog({'a': many}).logical_references(), 12)

    def test_document_byte_bounds_are_a_stable_refusal_before_anything_is_written(self):
        forged = b'{"x":' + b'1' * (T.BYTE_LIMITS[T.OBSERVATION] + 1) + b'}'
        self.refuses(E.TIMING_BOUND_EXCEEDED, lambda: self.r.store.observe(SONG, forged, **MODE, expected_generation=self.r.gen), constraint='DOCUMENT_BYTES')

    def test_the_production_constructors_refuse_more_than_forty_passages(self):
        with self.assertRaises(T.TimingError):
            T.encode_document(replace(R.candidate(), passages=tuple(R.passage(i) for i in range(T.MAX_PASSAGES + 1))))

    def test_the_catalog_admission_ceiling_is_measured_on_the_projected_canonical_bytes(self):
        from cue.store import timing_ops as O
        orig = T.CATALOG_ADMISSION_CEILING_BYTES
        O.T.CATALOG_ADMISSION_CEILING_BYTES = len(rd(os.path.join(self.r.root, 'catalog.json'))) + 10
        self.addCleanup(setattr, O.T, 'CATALOG_ADMISSION_CEILING_BYTES', orig)
        self.refuses(E.TIMING_BOUND_EXCEEDED, lambda: self.r.observe(0), constraint=TR.CATALOG_ADMISSION_CEILING)

    def test_the_constants_are_the_confirmed_values(self):
        self.assertEqual((T.MAX_OBSERVATIONS_PER_SONG, T.MAX_CANDIDATES_PER_SONG, T.MAX_REVISIONS_PER_SONG, T.UNIQUE_DOCUMENTS_PER_SONG),
                         (12, 3, 16, 47))
        self.assertEqual((T.MAX_TIMING_SONGS_PER_STORE, T.MAX_LOGICAL_DOCUMENT_REFERENCES, T.TIMING_CATEGORY_CEILING_BYTES),
                         (512, 24064, 1 << 30))
        self.assertEqual((T.CATALOG_ADMISSION_CEILING_BYTES, T.MAX_PASSAGES), (16 << 20, 40))
        self.assertEqual(T.BYTE_LIMITS, {'timing-observation': 32768, 'timing-candidate': 32768, 'timing-profile': 32768, 'timing-revision': 4096})


if __name__ == '__main__':
    unittest.main()
