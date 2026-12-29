"""V4T T4 final remediation F07 (PR 38, reviewed 8efb3ae): a content digest has exactly ONE timing document role in an export.

The durable store refuses a digest recorded under two kinds (`timing_records.role_conflict`); the export reconstruction validator did not,
so a profile digest also declared as an observation produced an identity and matching intent and manifest reconciled. The validator now
applies the store's own invariant to the complete selected timing state, across songs, and refuses with TIMING_IDENTITY_INCONSISTENT.
Legitimate deduplication (same-kind sharing, one logical identity per return to identical bytes, the same pin in several builds) is kept."""
import unittest
from dataclasses import replace

from cue.archive import schema as A
from cue.backup.service import BackupService as BS
from cue.domain import reconstruction as RC
from cue.store import timing_records as TR
from tests.coveragerig import CoverageRig
from tests.test_export_dependency_completeness import Base as DepBase


class Base(DepBase):
    def setUp(self):
        self.r = CoverageRig()
        self.addCleanup(self.r.cleanup)
        self.r.observe(0)
        self.r.observe(1, song='beta')
        self.ra = self.r.approved('alpha', 1)
        self.rb = self.r.approved('beta', 2)
        self.bid = self.r.publish(self.r.pin(self.ra), self.r.pin(self.rb, 'beta'))

    def reshaped(self, src, **by_song):
        """A source whose timing records are changed per song and whose closures are recomputed to stay exactly consistent: the ONLY
        defect left is the role of a digest."""
        ts = {sid: by_song[sid](t) if sid in by_song else t for sid, t in src.timing.songs.items()}
        songs = tuple(replace(s, assets=tuple(sorted(set(A.song_closure(src.library, s.song_id, src.profile)) | set(ts[s.song_id].digests()))))
                      for s in src.songs)
        return replace(src, songs=songs, timing=replace(src.timing, songs=ts))

    def valid(self, src):
        ident = self.identity(src)
        self.assertTrue(self.matches(src, src, ident))
        return ident


def obs_as(d):
    return lambda t: replace(t, observations=(replace(t.observations[0], digest=d),) + t.observations[1:])


def cand_as(d):
    return lambda t: replace(t, candidates=tuple(replace(c, digest=d) if i == 0 else c for i, c in enumerate(t.candidates)))


def rev_profile_as_revision(t):
    return replace(t, revisions=tuple(replace(r, profile_digest=r.revision_digest) for r in t.revisions))


class IncompatibleRoleTests(Base):
    def test_an_observation_and_a_profile_sharing_a_digest(self):
        self.assert_refused(self.reshaped(self.source('full'), alpha=obs_as(self.ra.profile_digest)))

    def test_a_candidate_and_an_approved_profile_sharing_a_digest(self):
        self.assert_refused(self.reshaped(self.source('full'), alpha=cand_as(self.ra.profile_digest)))

    def test_a_candidate_and_an_observation_sharing_a_digest(self):
        ts = self.r.store.catalog.timing.song('alpha')
        self.assert_refused(self.reshaped(self.source('full'), alpha=cand_as(ts.observations[0].digest)))

    def test_a_profile_and_an_immutable_revision_document_sharing_a_digest(self):
        self.assert_refused(self.reshaped(self.source('performance'), alpha=rev_profile_as_revision))
        self.assert_refused(self.reshaped(self.source('full'), alpha=rev_profile_as_revision))

    def test_incompatible_roles_declared_across_different_exported_songs(self):
        full = self.source('full')
        self.assert_refused(self.reshaped(full, beta=obs_as(self.ra.profile_digest)))                 # beta's observation is alpha's profile
        self.assert_refused(self.reshaped(self.source('performance'), beta=lambda t: replace(t, revisions=(replace(
            t.revisions[0], profile_digest=self.ra.revision_digest),))))                              # beta's profile is alpha's revision

    def test_matching_malformed_intent_and_manifest_do_not_reconcile_even_with_a_valid_historical_intent(self):
        good = self.source('full')
        bad = self.reshaped(good, alpha=obs_as(self.ra.profile_digest))
        self.assertFalse(self.matches(good, bad, self.identity(good)))
        self.assert_refused(bad)

    def test_the_stores_own_invariant_is_the_one_applied(self):
        full = self.source('full')
        bad = self.reshaped(full, alpha=obs_as(self.ra.profile_digest))
        self.assertIsNotNone(TR.role_conflict(type('C', (), {'songs': bad.timing.songs})()))
        self.assertIsNone(TR.role_conflict(type('C', (), {'songs': full.timing.songs})()))


class LegitimateSharingTests(Base):
    def test_same_kind_content_shared_across_songs_is_legitimate(self):
        full = self.source('full')
        a = self.r.store.catalog.timing.song('alpha').observations[0].digest
        self.valid(self.reshaped(full, beta=obs_as(a)))                                   # one observation document under two songs

    def test_the_same_profile_bytes_referenced_by_distinct_logical_revisions(self):
        extra = self.r.approved('alpha', 3)
        self.r.store.retire('alpha', extra.revision_id, mode='rehearsal', authorised=True, idle=True, expected_generation=self.r.gen)
        self.r.store.return_to_revision('alpha', extra.revision_id, song_revision_id='r1', mode='rehearsal', authorised=True, idle=True,
                                        expected_generation=self.r.gen)
        t = self.r.store.catalog.timing.song('alpha')
        self.assertEqual(len({r.revision_id for r in t.revisions}), len(t.revisions))
        self.assertLess(len({r.profile_digest for r in t.revisions}), len(t.revisions))
        self.valid(self.source('full'))

    def test_the_same_pinned_revision_in_several_retained_builds(self):
        other = self.r.publish(self.r.pin(self.ra), self.r.pin(self.rb, 'beta'))
        self.assertNotEqual(other, self.bid)
        self.valid(self.source('performance'))
        builds = [({e.song_id: e.revision.revision_id for e in self.r.pb(b).build.entries}, self.r.pb(b).pins) for b in (self.bid, other)]
        rid = builds[0][0]['alpha']
        self.assertEqual(RC.scope_pins(builds, 'alpha', rid), tuple(p for p in RC.pins_of(self.r.pb(self.bid).pins) if p.song_id == 'alpha'))

    def test_a_complete_performance_and_full_source_and_a_timing_independent_export(self):
        self.valid(self.source('performance'))
        self.valid(self.source('full'))
        bare = CoverageRig()
        self.addCleanup(bare.cleanup)
        src = __import__('cue.archive.performance', fromlist=['x']).source_from_build(bare.lib(), bare.pb(bare.publish()), 'performance',
                                                                                         objects=bare.store.catalog.objects)
        self.valid(src)
        self.assertIsNone(src.timing)
        BS._check_records('performance', None)                                           # nothing to check, nothing refused


if __name__ == '__main__':
    unittest.main()
