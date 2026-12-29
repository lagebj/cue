"""V4T T4 remediation F05 (PR 38 second review): a reconstruction identity exists only for a representation that is internally VALID and
COMPLETE in both directions, and the same contract binds the intended source, the manifest-derived representation and reconciliation.

The reviewer built five inconsistent representations that all acquired identities: (1) the whole timing section removed while its
documents stayed in the closure, (2) a Full export with an observation record removed, (3) an identical pin declared twice, (4) a working
association referencing a candidate that does not exist, (5) a revision with an invalid state. Matching malformed intent and manifest then
reconciled. Inputs here are plain namespaces and explicit digests built apart from the implementation's validators; every refusal is
checked at the service boundary (`_identity`, `_fingerprints`, `_matches_attempt`) with a matching malformed manifest AND with a forged or
historical intent that is valid."""
import unittest
from dataclasses import replace
from types import SimpleNamespace

from cue.backup.service import BackupService as BS, ServiceError
from cue.domain import fingerprint as FP
from cue.store import errors as E
from cue.store import timing_records as TR
from tests.test_export_dependency_completeness import Base as DepBase, EID

GHOST = '12345678-1234-4234-8234-123456789abc'


class Base(DepBase):
    def setUp(self):
        self.r = __import__('tests.coveragerig', fromlist=['CoverageRig']).CoverageRig()
        self.addCleanup(self.r.cleanup)
        self.r.observe(0)
        self.rec = self.r.approved('alpha', 1)
        self.other = self.r.approved('alpha', 2)                  # a second approved revision, never pinned
        self.bid = self.r.publish(self.r.pin(self.rec))

    def ts(self):
        return self.r.store.catalog.timing.song('alpha')

    def with_ts(self, src, **changes):
        base = src.timing.songs['alpha']
        new = TR.TimingSong(*(changes.get(k, getattr(base, k)) for k in ('observations', 'candidates', 'revisions', 'working', 'current')))
        return replace(src.timing, songs={**src.timing.songs, 'alpha': new})

    def assert_valid(self, src, timing='as-source'):
        ident = self.identity(src, timing)
        self.assertTrue(self.matches(src, src, ident, timing))
        return ident

    def assert_refused(self, bad, timing='as-source', valid=None):
        super().assert_refused(bad, timing)
        # a valid (or historical) intent never lets a malformed manifest reconcile
        good = valid or self.source(bad.profile)
        self.assertFalse(self.matches(good, bad, self.identity(good), timing))
        # nor does an intent that merely FORGES the malformed manifest's own fingerprints with the valid identity
        self.assertFalse(BS._matches_attempt(self.attempt(bad, self.identity(good)), self.manifest(bad),
                                             bad.timing if timing == 'as-source' else timing))


class FiveReproductionsTests(Base):
    def test_1_the_whole_timing_section_removed_while_its_documents_stay_in_the_closure(self):
        self.assert_refused(self.source(), None)
        self.assert_refused(self.source('full'), None)

    def test_1b_an_empty_timing_representation_with_nonempty_timing_dependencies(self):
        from cue.domain import reconstruction as RC
        self.assert_refused(self.source(), RC.ExportTiming({}, (), ()))
        self.assert_refused(self.source('full'), RC.ExportTiming({}, (), ()))

    def test_2_a_full_export_with_an_observation_record_removed(self):
        src = self.source('full')
        self.assert_refused(src, self.with_ts(src, observations=()))

    def test_2b_a_candidate_record_omitted(self):
        src = self.source('full')
        keep = tuple(c for c in self.ts().candidates if c.candidate_id == self.ts().current)
        self.assertLess(len(keep), len(self.ts().candidates))
        self.assert_refused(src, self.with_ts(src, candidates=keep))

    def test_2c_an_unpinned_revision_record_omitted_while_its_documents_stay(self):
        src = self.source('full')
        self.assert_refused(src, self.with_ts(src, revisions=tuple(r for r in self.ts().revisions if r.revision_id == self.rec.revision_id)))

    def test_3_an_identical_pin_declared_twice(self):
        src = self.source()
        self.assert_refused(src, replace(src.timing, pins=src.timing.pins + src.timing.pins))

    def test_4_a_working_association_referencing_a_nonexistent_candidate(self):
        src = self.source('full')
        self.assert_refused(src, self.with_ts(src, current=GHOST))

    def test_4b_working_state_without_any_candidate(self):
        src = self.source('full')
        self.assert_refused(src, self.with_ts(src, candidates=()))

    def test_5_a_revision_with_an_unsupported_state(self):
        for profile in ('performance', 'full'):
            src = self.source(profile)
            revs = tuple(replace(r, state='bogus') if r.revision_id == self.rec.revision_id else r for r in src.timing.songs['alpha'].revisions)
            self.assert_refused(src, self.with_ts(src, revisions=revs))


class ExactClosureTests(Base):
    def test_an_unexplained_timing_digest_is_refused(self):
        src = self.source()
        extra = tuple(sorted(set(src.songs[0].assets) | {self.other.profile_digest}))
        self.assert_refused(replace(src, songs=(replace(src.songs[0], assets=extra),) + src.songs[1:]))

    def test_a_timing_document_assigned_to_another_song_is_unexplained_there(self):
        src = self.source()
        songs = tuple(replace(s, assets=tuple(sorted(set(s.assets) | {self.rec.profile_digest}))) if s.song_id == 'beta' else s for s in src.songs)
        self.assert_refused(replace(src, songs=songs))

    def test_a_dependency_moved_to_another_song_leaves_its_own_song_incomplete(self):
        self.assert_refused(self.without(self.source(), self.rec.profile_digest, into='beta'))

    def test_unexpected_content_that_the_profile_cannot_explain_is_refused_even_without_timing(self):
        bid = self.r.publish()
        from cue.archive import performance as PF
        src = PF.source_from_build(self.r.lib(), self.r.pb(bid), 'performance', objects=self.r.store.catalog.objects)
        bad = replace(src, songs=(replace(src.songs[0], assets=tuple(sorted(set(src.songs[0].assets) | {'ab' * 32}))),) + src.songs[1:])
        with self.assertRaises(ServiceError):
            self.identity(bad)
        self.assertFalse(self.matches(src, bad, self.identity(src)))

    def test_a_song_missing_an_audio_dependency_is_refused(self):
        bid = self.r.publish()
        from cue.archive import performance as PF
        src = PF.source_from_build(self.r.lib(), self.r.pb(bid), 'performance', objects=self.r.store.catalog.objects)
        bad = replace(src, songs=(replace(src.songs[0], assets=src.songs[0].assets[1:]),) + src.songs[1:])
        with self.assertRaises(ServiceError):
            self.identity(bad)

    def test_complete_and_valid_performance_and_full_sources_reconcile(self):
        self.assert_valid(self.source())
        self.assert_valid(self.source('full'))


class RecordValidationTests(Base):
    def test_duplicate_logical_revision_candidate_and_observation(self):
        src = self.source('full')
        ts = self.ts()
        self.assert_refused(src, self.with_ts(src, revisions=ts.revisions + ts.revisions[:1]))
        self.assert_refused(src, self.with_ts(src, candidates=ts.candidates + ts.candidates[:1]))
        self.assert_refused(src, self.with_ts(src, observations=ts.observations + ts.observations[:1]))

    def test_contradictory_pins_for_one_song(self):
        src = self.source()
        p = src.timing.pins[0]
        self.assert_refused(src, replace(src.timing, pins=(p, p._replace(revision_id=self.other.revision_id,
                                                                         revision_digest=self.other.revision_digest,
                                                                         profile_digest=self.other.profile_digest))))

    def test_invalid_lineage_and_supersession_in_a_full_export(self):
        src = self.source('full')
        ts = self.ts()
        self.assert_refused(src, self.with_ts(src, candidates=tuple(replace(c, based_on=GHOST) for c in ts.candidates)))
        revs = tuple(replace(r, supersedes=GHOST) if r.revision_id == self.other.revision_id else r for r in ts.revisions)
        self.assert_refused(src, self.with_ts(src, revisions=revs))

    def test_shared_physical_content_under_distinct_logical_identities_is_legitimate(self):
        a = self.r.approved('alpha', 3)
        self.r.store.retire('alpha', a.revision_id, mode='rehearsal', authorised=True, idle=True, expected_generation=self.r.gen)
        self.r.store.return_to_revision('alpha', a.revision_id, song_revision_id='r1', mode='rehearsal', authorised=True, idle=True,
                                        expected_generation=self.r.gen)
        again = self.ts().revisions[-1]
        self.assertEqual(again.revision_digest, a.revision_digest)
        bid = self.r.publish(self.r.pin(again))
        self.bid = bid
        self.assert_valid(self.source())
        self.assert_valid(self.source('full'))


class ProfileSpecificTests(Base):
    def test_a_performance_export_with_a_historical_pinned_revision_and_no_working_material(self):
        old = self.r.pb(self.bid)
        self.r.store.retire('alpha', self.rec.revision_id, mode='rehearsal', authorised=True, idle=True, expected_generation=self.r.gen)
        src = self.source()
        self.assertEqual(src.timing.songs['alpha'].revisions[0].state, 'retired')
        self.assertEqual((src.timing.songs['alpha'].candidates, src.timing.songs['alpha'].observations), ((), ()))
        self.assert_valid(src)
        self.assertEqual(old.build_id, self.bid)

    def test_a_performance_pinned_revision_may_have_a_predecessor_outside_its_archive(self):
        src = self.source()
        rev = replace(src.timing.songs['alpha'].revisions[0], index=7, supersedes=GHOST)      # provenance: not required to resolve
        self.assert_valid(replace(src, timing=self.with_ts(src, revisions=(rev,))))

    def test_a_performance_export_may_not_carry_observations_candidates_or_working_state(self):
        src = self.source()
        self.assert_refused(src, self.with_ts(src, observations=self.ts().observations))
        self.assert_refused(src, self.with_ts(src, candidates=self.ts().candidates[:1]))

    def test_a_full_export_carries_the_complete_retained_history(self):
        self.assert_valid(self.source('full'))

    def test_timing_independent_exports_keep_the_v43_identity(self):
        from cue.archive import performance as PF
        bid = self.r.publish()
        src = PF.source_from_build(self.r.lib(), self.r.pb(bid), 'performance', objects=self.r.store.catalog.objects)
        old = FP.export_identity(src.profile, EID, src.scope, src.setlist_id, src.songs, src.library, src.build, src.gains, src.required,
                                 src.reserved)
        self.assertEqual(self.assert_valid(src), old)
        legacy = replace(src, required=tuple(sorted(set(src.required) | {'adaptive_timing'})))     # an opaque declaration infers no timing
        self.assertEqual(self.assert_valid(legacy), FP.export_identity(legacy.profile, EID, legacy.scope, legacy.setlist_id, legacy.songs,
                                                                       legacy.library, legacy.build, legacy.gains, legacy.required,
                                                                       legacy.reserved))


class AuthoritativeBindingTests(Base):
    def bind(self, src, pb):
        BS._bind_source(self.r.store.snapshot(), src, src.profile, src.scope, pb.setlist_id, None, pb)

    def test_a_source_that_represents_its_authoritative_build_is_bound(self):
        self.bind(self.source(), self.r.pb(self.bid))

    def test_a_source_that_omits_both_a_record_and_its_document_is_not_the_authoritative_source(self):
        src = self.source()
        bare = replace(src, timing=None, songs=tuple(replace(s, assets=tuple(d for d in s.assets if d not in
                                                                              (self.rec.profile_digest, self.rec.revision_digest)))
                                                       for s in src.songs))
        self.identity(bare)                                                       # internally consistent and complete ...
        with self.assertRaises(ServiceError) as c:                                # ... but not what the build pinned
            self.bind(bare, self.r.pb(self.bid))
        self.assertEqual(c.exception.detail['reason'], E.TIMING_IDENTITY_INCONSISTENT)

    def test_pins_of_another_retained_build_or_newer_revisions_do_not_enter_the_source(self):
        other = self.r.publish(self.r.pin(self.other))
        wrong = self.source()
        newer = self.r.pb(other).pins
        with self.assertRaises(ServiceError):
            self.bind(replace(wrong, timing=replace(wrong.timing, pins=newer)), self.r.pb(self.bid))

    def test_a_song_list_performance_export_carries_no_timing_and_no_working_state(self):
        from cue.archive import performance as PF
        bid = self.r.publish()
        src = PF.source_from_build(self.r.lib(), self.r.pb(bid), 'performance', objects=self.r.store.catalog.objects)
        self.bind(src, self.r.pb(bid))


if __name__ == '__main__':
    unittest.main()
