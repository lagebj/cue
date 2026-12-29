"""V4T T4 remediation F01 (PR 38): a timing-aware export identity exists only for a source whose timing dependencies are COMPLETE.

The review reproduced an identity for a pinned build whose song closure lacked the pinned profile document, and `_matches_attempt` returned
True for matching incomplete intent and manifest. Agreement between two incomplete representations is not completeness. These tests build the
reconciliation inputs independently of the implementation's own validators (plain namespaces, explicit digests) and exercise the service
boundary (`_identity`, `_fingerprints`, `_matches_attempt`), not only hash comparisons."""
import unittest
from dataclasses import replace
from types import SimpleNamespace

from cue.archive import performance as PF
from cue.backup.service import BackupService as BS, ServiceError
from cue.domain import fingerprint as FP
from cue.store import errors as E
from cue.store import timing_records as TR
from tests.coveragerig import CoverageRig

EID = '0f0e0d0c-0b0a-4908-8706-050403020100'


class Base(unittest.TestCase):
    def setUp(self):
        self.r = CoverageRig()
        self.addCleanup(self.r.cleanup)
        self.r.observe(0)
        self.rec = self.r.approved('alpha', 1)
        self.bid = self.r.publish(self.r.pin(self.rec))

    def source(self, profile='performance'):
        pb, tc = self.r.pb(self.bid), self.r.store.catalog.timing
        if profile == 'performance':
            t = {p.song_id: TR.TimingSong(revisions=(tc.song(p.song_id).revision(p.revision_id),)) for p in pb.pins}
        else:
            t = {p.song_id: tc.song(p.song_id) for p in pb.pins}
        return PF.source_from_build(self.r.lib(), pb, profile, objects=self.r.store.catalog.objects, timing=t)

    @staticmethod
    def without(src, digest, song='alpha', into=None):
        songs = []
        for s in src.songs:
            a = tuple(d for d in s.assets if d != digest) if s.song_id == song else s.assets
            if into == s.song_id:
                a = tuple(sorted(set(a) | {digest}))
            songs.append(replace(s, assets=a))
        return replace(src, songs=tuple(songs))

    @staticmethod
    def identity(src, timing='as-source'):
        return BS._identity(src.profile, EID, src.scope, src.setlist_id, src.songs, src.library, src.build, src.gains, src.required,
                            src.reserved, src.timing if timing == 'as-source' else timing)

    def attempt(self, src, identity):
        fps = [(sid, p, f) for sid, p, f in BS._fingerprints(src.library, src.profile, [s.song_id for s in src.songs], src.timing)]
        return SimpleNamespace(profile=src.profile, songs={(s.song_id, s.revision_index, s.revision_id) for s in src.songs},
                               closure=sorted({d for s in src.songs for d in s.assets}), fingerprints=fps, scope=src.scope,
                               setlist_id=src.setlist_id, export_id=EID, identity=identity)

    @staticmethod
    def manifest(src):
        return SimpleNamespace(profile=src.profile, export_id=EID, scope=src.scope, setlist_id=src.setlist_id, songs=src.songs,
                               library=src.library, build=src.build, gains=src.gains, required=src.required, reserved=src.reserved)

    def matches(self, intent_src, manifest_src, identity, timing='as-source'):
        t = manifest_src.timing if timing == 'as-source' else timing
        return BS._matches_attempt(self.attempt(intent_src, identity), self.manifest(manifest_src), t)

    def assert_refused(self, bad, timing='as-source'):
        """No identity for the invalid source; and matching incomplete intent and manifest never reconcile."""
        with self.assertRaises(ServiceError) as c:
            self.identity(bad, timing)
        self.assertEqual(c.exception.detail['reason'], E.TIMING_IDENTITY_INCONSISTENT)
        try:
            forged = self.identity(bad, timing)
        except ServiceError:
            forged = 'f' * 64                                       # no identity can exist for the intent either
        try:
            ok = self.matches(bad, bad, forged, timing)
        except ServiceError:
            ok = False
        self.assertFalse(ok)


class CompleteSourcesTests(Base):
    def test_a_complete_performance_source_has_an_identity_and_reconciles(self):
        src = self.source()
        ident = self.identity(src)
        self.assertTrue(self.matches(src, src, ident))

    def test_a_complete_full_source_has_an_identity_and_reconciles(self):
        src = self.source('full')
        self.assertTrue(self.matches(src, src, self.identity(src)))

    def test_a_manifest_without_timing_never_reconciles_a_timing_aware_attempt(self):
        src = self.source()
        self.assertFalse(self.matches(src, src, self.identity(src), timing=None))

    def test_v43_identities_are_unchanged_for_timing_independent_exports(self):
        bid = self.r.publish()
        pb = self.r.pb(bid)
        src = PF.source_from_build(self.r.lib(), pb, 'performance', objects=self.r.store.catalog.objects)
        self.assertIsNone(src.timing)
        old = FP.export_identity(src.profile, EID, src.scope, src.setlist_id, src.songs, src.library, src.build, src.gains, src.required,
                                 src.reserved)
        self.assertEqual(self.identity(src), old)
        self.assertTrue(self.matches(src, src, old))

    def test_an_opaque_legacy_capability_without_timing_content_is_unchanged(self):
        bid = self.r.publish()
        src = PF.source_from_build(self.r.lib(), self.r.pb(bid), 'performance', objects=self.r.store.catalog.objects)
        src = replace(src, required=tuple(sorted(set(src.required) | {'adaptive_timing'})))
        old = FP.export_identity(src.profile, EID, src.scope, src.setlist_id, src.songs, src.library, src.build, src.gains, src.required,
                                 src.reserved)
        self.assertEqual(self.identity(src), old)


class MissingDependencyTests(Base):
    def test_a_missing_profile_document_is_refused(self):
        self.assert_refused(self.without(self.source(), self.rec.profile_digest))

    def test_a_missing_revision_document_is_refused(self):
        self.assert_refused(self.without(self.source(), self.rec.revision_digest))

    def test_a_missing_observation_document_is_refused_in_a_full_export(self):
        tc = self.r.store.catalog.timing.song('alpha')
        self.assert_refused(self.without(self.source('full'), tc.observations[0].digest))

    def test_a_missing_candidate_document_is_refused_in_a_full_export(self):
        tc = self.r.store.catalog.timing.song('alpha')
        self.assert_refused(self.without(self.source('full'), tc.candidates[-1].digest))

    def test_a_dependency_present_only_in_another_songs_closure_does_not_count(self):
        self.assert_refused(self.without(self.source(), self.rec.profile_digest, into='beta'))
        self.assert_refused(self.without(self.source('full'), self.r.store.catalog.timing.song('alpha').observations[0].digest, into='beta'))

    def test_the_closure_check_is_made_by_the_service_fingerprint_and_identity_boundary_alike(self):
        bad = self.without(self.source(), self.rec.profile_digest)
        with self.assertRaises(ServiceError):
            self.identity(bad)


class ScopeTests(Base):
    def test_timing_records_for_a_song_outside_the_export_scope_are_refused(self):
        src = self.source()
        stray = dict(src.timing.songs)
        stray['gamma'] = self.r.store.catalog.timing.song('alpha')
        self.assert_refused(src, replace(src.timing, songs=stray))

    def test_a_pin_for_a_song_the_build_does_not_contain_is_refused(self):
        src = self.source()
        other = replace(src.build, entries=tuple(e for e in src.build.entries if e[0] != 'alpha'))
        self.assert_refused(replace(src, build=other))

    def test_a_pin_without_a_published_build_is_refused(self):
        self.assert_refused(replace(self.source(), build=None))

    def test_a_pin_naming_the_wrong_song_is_refused(self):
        src = self.source()
        p = src.timing.pins[0]
        self.assert_refused(src, replace(src.timing, pins=(p._replace(song_id='beta'),)))

    def test_two_pins_for_one_song_are_ambiguous_and_refused(self):
        other = self.r.approved('alpha', 2)
        src = self.source()
        tc = self.r.store.catalog.timing.song('alpha')
        both = replace(src.timing, songs={'alpha': TR.TimingSong(revisions=tuple(r for r in tc.revisions)) },
                       pins=src.timing.pins + (type(src.timing.pins[0])('alpha', other.revision_id, other.revision_digest, other.profile_digest),))
        self.assert_refused(src, both)

    def test_duplicate_logical_records_are_refused(self):
        src = self.source('full')
        ts = src.timing.songs['alpha']
        dup = TR.TimingSong(ts.observations + ts.observations[:1], ts.candidates, ts.revisions, ts.working, ts.current)
        self.assert_refused(src, replace(src.timing, songs={'alpha': dup}))

    def test_a_performance_source_carries_exactly_its_builds_dependencies(self):
        src = self.source()
        tc = self.r.store.catalog.timing.song('alpha')
        extra = replace(src.timing, songs={'alpha': TR.TimingSong(observations=tc.observations, revisions=(tc.revision(self.rec.revision_id),))})
        self.assert_refused(src, extra)


if __name__ == '__main__':
    unittest.main()
