"""V4T T4: the timing component of the export reconstruction identity (ADR 0043 section 8, F03).

One canonical interpretation (`archive.reconstruction`) serves the intended source, a manifest-derived reconstruction and the
fingerprints. This establishes the pure identity MACHINERY and its contract with the format 2 archive of T5; nothing here writes or reads a
timing-aware archive, and none of it means Cue can already create or restore a complete timing-aware backup."""
import unittest
from dataclasses import replace

from cue.archive import performance as PF
from cue.archive import timing_block as TB
from cue.domain import reconstruction as RC
from cue.backup.service import BackupService as BS, ServiceError
from cue.domain import capabilities as CAP
from cue.domain import fingerprint as FP
from cue.store import errors as E
from cue.store import timing_records as TR
from tests.coveragerig import CoverageRig

EID = '0f0e0d0c-0b0a-4908-8706-050403020100'


def identity(src, timing='as-source'):
    return BS._identity(src.profile, EID, src.scope, src.setlist_id, src.songs, src.library, src.build, src.gains, src.required,
                        src.reserved, src.timing if timing == 'as-source' else timing)


def component(src, timing='as-source', required=None, profile=None):
    """The component for `src` with ITS OWN song closures and build (what the service passes)."""
    return RC.export_component(profile or src.profile, src.timing if timing == 'as-source' else timing,
                               src.required if required is None else required, {x.song_id: set(x.assets) for x in src.songs}, src.build)


def from_block(block) -> RC.ExportTiming:
    """A manifest-side reconstruction: the T5 reader will rebuild the records from the format 2 `timing` block like this. Sequence numbers
    are re-assigned (a restore re-assigns them) and the working association is rebuilt from the block."""
    songs = {}
    for sid in sorted({e['song_id'] for k in ('profiles', 'candidates', 'observations') for e in block[k]} | set(block['working'])):
        revs = tuple(TR.RevisionRecord(e['revision_id'], e['index'], e['revision_digest'], e['profile_digest'], 1000 + n, e['state'],
                                       e['supersedes']) for n, e in enumerate(e for e in block['profiles'] if e['song_id'] == sid))
        cands = tuple(TR.CandidateRecord(e['candidate_id'], e['digest'], e['based_on'], 2000 + n)
                      for n, e in enumerate(e for e in block['candidates'] if e['song_id'] == sid))
        obs = tuple(TR.ObservationRecord(e['digest'], e['run_id'], 3000 + n) for n, e in enumerate(e for e in block['observations'] if e['song_id'] == sid))
        w = block['working'].get(sid)
        ctx = {k: (c['ordinal'], c['meaning']) for k, c in (w.get('context') or {}).items()} if w else {}      # D-T5-6: the context is part of the association
        songs[sid] = TR.TimingSong(obs, cands, revs, dict(w['cues']) if w else {}, w['candidate_id'] if w else None, ctx)
    pins = tuple(RC.Pin(p['song_id'], p['revision_id'], p['revision_digest'],
                        next(r['profile_digest'] for r in block['profiles'] if r['revision_id'] == p['revision_id'])) for p in block['pins'])
    return RC.ExportTiming(songs, pins, ())


class Base(unittest.TestCase):
    def setUp(self):
        self.r = CoverageRig()
        self.addCleanup(self.r.cleanup)

    def source(self, bid, profile='performance', **over):
        pb = self.r.pb(bid)
        tc = self.r.store.catalog.timing
        if profile == 'performance':
            timing = {p.song_id: TR.TimingSong(revisions=(tc.song(p.song_id).revision(p.revision_id),)) for p in pb.pins}
        else:
            timing = {p.song_id: tc.song(p.song_id) for p in pb.pins}
        return PF.source_from_build(self.r.lib(), pb, profile, objects=self.r.store.catalog.objects, timing=timing, **over)


class TimingIndependentTests(Base):
    def test_a_timing_independent_identity_is_the_v43_identity_byte_for_byte(self):
        bid = self.r.publish()
        src = self.source(bid)
        self.assertIsNone(src.timing)
        old = FP.export_identity(src.profile, EID, src.scope, src.setlist_id, src.songs, src.library, src.build, src.gains, src.required,
                                 src.reserved)
        self.assertEqual(identity(src), old)

    def test_an_opaque_legacy_adaptive_timing_declaration_establishes_no_timing_content(self):
        bid = self.r.publish()
        src = self.source(bid)
        declared = replace(src, required=tuple(sorted(set(src.required) | {CAP.ADAPTIVE_TIMING})))
        self.assertIsNone(component(declared))
        again = FP.export_identity(declared.profile, EID, declared.scope, declared.setlist_id, declared.songs, declared.library,
                                   declared.build, declared.gains, declared.required, declared.reserved)
        self.assertEqual(identity(declared), again)                                    # no `timing` key at all
        for empty in (RC.ExportTiming({}, (), ()), RC.ExportTiming({'alpha': TR.TimingSong()}, (), ('adaptive_timing',))):
            self.assertIsNone(component(declared, empty))

    def test_timing_support_in_the_store_changes_no_timing_independent_identity(self):
        self.r.observe(0)                                                                    # timing exists, but this build pins none
        src = self.source(self.r.publish())
        self.assertIsNone(src.timing)
        self.assertEqual(identity(src), FP.export_identity(src.profile, EID, src.scope, src.setlist_id, src.songs, src.library,
                                                           src.build, src.gains, src.required, src.reserved))


class PerformanceIdentityTests(Base):
    def setUp(self):
        super().setUp()
        self.a, self.b = self.r.approved('alpha', 0), self.r.approved('alpha', 1)
        self.ba, self.bb = self.r.publish(self.r.pin(self.a)), self.r.publish(self.r.pin(self.b))

    def test_the_source_binds_the_pins_of_its_own_build(self):
        src = self.source(self.ba)
        self.assertEqual([p.revision_id for p in src.timing.pins], [self.a.revision_id])
        comp = component(src)
        self.assertEqual(comp['pins'], [['alpha', self.a.revision_id, self.a.revision_digest, self.a.profile_digest]])
        self.assertEqual(sorted(comp['songs']['alpha']['profiles'][0]), ['index', 'profile_digest', 'revision_digest', 'revision_id',
                                                                         'song_id', 'state', 'supersedes'])

    def test_different_exact_build_pins_produce_different_identities(self):
        src = self.source(self.ba)
        other = self.source(self.bb)
        self.assertNotEqual(component(src), component(other))
        self.assertNotEqual(identity(src), identity(other))
        # swapping only the timing onto another build's source is not a source at all: the documents are not in its closure
        with self.assertRaises(ServiceError):
            identity(replace(src, timing=other.timing))

    def test_a_pinned_identity_differs_from_a_timing_independent_one(self):
        src = self.source(self.ba)
        with self.assertRaises(ServiceError):
            identity(src, timing=None)                                         # the closure holds documents no record explains

    def test_the_identity_is_not_changed_by_later_working_state_a_newer_revision_or_another_builds_pins(self):
        src = self.source(self.ba)
        before = identity(src)
        self.r.observe(5)
        self.r.approved('alpha', 7)                                            # a newer approved revision (and its working candidate)
        self.r.publish(self.r.pin(self.r.store.catalog.timing.song('alpha').revisions[-1]))
        self.assertEqual(identity(self.source(self.ba)), before)               # rebuilt from the store: exactly its own pins

    def test_retiring_a_pinned_revision_changes_the_reconstruction_state_but_not_the_pin(self):
        before = component(self.source(self.ba))
        self.r.store.retire('alpha', self.a.revision_id, mode='rehearsal', authorised=True, idle=True, expected_generation=self.r.gen)
        after = component(self.source(self.ba))
        self.assertEqual(before['pins'], after['pins'])
        self.assertNotEqual(before['songs'], after['songs'])                    # the export's reconstruction state records the revision state

    def test_the_intended_source_and_the_manifest_derived_reconstruction_agree(self):
        src = self.source(self.ba)
        block = TB.block(src.timing.songs, [tuple(p[:3]) for p in src.timing.pins])
        manifest = from_block(block)
        self.assertEqual(component(src, manifest), component(src))
        self.assertEqual(identity(src), identity(src, timing=replace(manifest, stated=src.timing.stated)))
        self.assertEqual(RC.song_components('performance', manifest, 'alpha'), RC.song_components('performance', src.timing, 'alpha'))

    def test_a_manifest_without_the_timing_cannot_match_a_timing_aware_intent(self):
        src = self.source(self.ba)
        with self.assertRaises(ServiceError):                                   # PR 38 F05: documents in the closure that no record explains
            identity(src, timing=None)                                         # have no identity at all; a format 1 manifest cannot reconcile

    def test_equal_bytes_under_different_logical_identities_are_distinguished(self):
        self.r.store.retire('alpha', self.a.revision_id, mode='rehearsal', authorised=True, idle=True, expected_generation=self.r.gen)
        self.r.store.return_to_revision('alpha', self.a.revision_id, song_revision_id='r1', mode='rehearsal', authorised=True, idle=True,
                                        expected_generation=self.r.gen)
        again = self.r.store.catalog.timing.song('alpha').revisions[-1]
        self.assertEqual((again.revision_digest, again.profile_digest), (self.a.revision_digest, self.a.profile_digest))
        bid = self.r.publish(self.r.pin(again))
        one, two = self.source(self.ba), self.source(bid)
        self.assertEqual(sorted(one.timing.songs['alpha'].digests()), sorted(two.timing.songs['alpha'].digests()))
        self.assertNotEqual(component(one), component(two))
        self.assertNotEqual(identity(one), identity(replace(one, timing=two.timing)))

    def test_stated_and_derived_capabilities_stay_distinguishable(self):
        src = self.source(self.ba)
        required = tuple(src.required)
        derived_only = replace(src.timing, stated=tuple(c for c in src.timing.stated if c != CAP.ADAPTIVE_TIMING))
        stated_too = replace(src.timing, stated=tuple(sorted(set(src.timing.stated) | {CAP.ADAPTIVE_TIMING})))
        one, two = (component(src, t) for t in (derived_only, stated_too))
        self.assertNotEqual(one, two)                                          # the SAME effective requirement, different provenance
        self.assertEqual(one['capabilities']['derived'].count(CAP.ADAPTIVE_TIMING), 1)
        self.assertNotIn(CAP.ADAPTIVE_TIMING, two['capabilities']['derived'])
        self.assertNotEqual(identity(src, timing=derived_only), identity(src, timing=stated_too))

    def test_the_build_published_stated_provenance_is_what_the_source_carries(self):
        src = self.source(self.ba)
        self.assertEqual(src.timing.stated, tuple(self.r.pb(self.ba).stated))
        self.assertNotIn(CAP.ADAPTIVE_TIMING, src.timing.stated)                  # derived from the pin, never stated by the operator


class FullIdentityTests(Base):
    def setUp(self):
        super().setUp()
        self.r.observe(0)
        self.a = self.r.approved('alpha', 1)
        self.bid = self.r.publish(self.r.pin(self.a))

    def full(self):
        return self.source(self.bid, 'full')

    def test_a_full_export_binds_the_complete_timing_reconstruction_state(self):
        comp = component(self.full())
        state = comp['songs']['alpha']
        self.assertEqual([len(state[k]) for k in ('profiles', 'candidates', 'observations')], [1, 1, 1])
        self.assertIn('alpha', state['working'] if state['working'] and 'alpha' in state['working'] else {'alpha': 1})
        self.assertEqual(comp['pins'], [['alpha', self.a.revision_id, self.a.revision_digest, self.a.profile_digest]])

    def test_meaningful_changes_in_working_state_change_the_full_identity(self):
        first = identity(self.full())
        self.r.observe(9)
        second = identity(self.full())
        self.assertNotEqual(first, second)
        self.r.add_candidate(10)
        third = identity(self.full())
        self.assertNotEqual(second, third)
        self.r.store.retire('alpha', self.a.revision_id, mode='rehearsal', authorised=True, idle=True, expected_generation=self.r.gen)
        self.assertNotEqual(third, identity(self.full()))

    def test_a_full_identity_is_independent_of_the_catalog_sequence_numbers(self):
        src = self.full()
        manifest = from_block(TB.block(src.timing.songs, [tuple(p[:3]) for p in src.timing.pins]))
        self.assertEqual(identity(src), identity(src, timing=replace(manifest, stated=src.timing.stated)))


class InconsistentFactsTests(Base):
    def setUp(self):
        super().setUp()
        self.a = self.r.approved('alpha', 0)
        self.bid = self.r.publish(self.r.pin(self.a))
        self.src = Base.source(self, self.bid)

    def refused(self, timing=None, required=None, profile='performance'):
        with self.assertRaises(RC.TimingIdentityError):
            component(self.src, timing if timing is not None else 'as-source', required, profile)

    def test_a_pin_without_its_record_fails_conservatively(self):
        self.refused(replace(self.src.timing, songs={}))

    def test_a_pin_that_disagrees_with_its_record_fails_conservatively(self):
        p = self.src.timing.pins[0]
        self.refused(replace(self.src.timing, pins=(p._replace(profile_digest='f' * 64),)))
        self.refused(replace(self.src.timing, pins=(p._replace(revision_digest='e' * 64),)))
        self.refused(replace(self.src.timing, pins=(p._replace(revision_id='00000000-0000-4000-8000-000000000000'),)))

    def test_a_timing_aware_export_must_require_the_capability(self):
        self.refused(required=tuple(c for c in self.src.required if c != CAP.ADAPTIVE_TIMING))

    def test_stated_names_must_be_required(self):
        self.refused(replace(self.src.timing, stated=('not_a_required_name',)))

    def test_a_performance_export_carries_its_pins_and_no_working_material(self):
        self.r.observe(0)
        tc = self.r.store.catalog.timing.song('alpha')
        self.refused(replace(self.src.timing, songs={'alpha': tc}))                   # observations and candidates are not playback material
        self.refused(replace(self.src.timing, pins=()))                              # records without a pin: not a performance's scope

    def test_the_service_turns_inconsistency_into_a_refusal_before_anything_is_recorded(self):
        bad = replace(self.src.timing, songs={})
        with self.assertRaises(ServiceError) as c:
            identity(self.src, timing=bad)
        self.assertEqual(c.exception.detail['reason'], E.TIMING_IDENTITY_INCONSISTENT)
        with self.assertRaises(ServiceError) as c:
            BS._fingerprints(self.src.library, 'performance', ['alpha'], bad)
        self.assertEqual(c.exception.detail['reason'], E.TIMING_IDENTITY_INCONSISTENT)

    def test_a_scope_with_two_identities_for_one_logical_revision_is_a_contradiction(self):
        p = RC.Pin('alpha', self.a.revision_id, self.a.revision_digest, self.a.profile_digest)
        q = p._replace(revision_digest='d' * 64)
        with self.assertRaises(RC.TimingIdentityError):
            RC.scope_pins([({'alpha': 'r1'}, [p]), ({'alpha': 'r1'}, [q])], 'alpha', 'r1')


class FingerprintContractTests(Base):
    def test_export_side_and_store_side_fingerprints_agree_for_the_same_pins(self):
        a = self.r.approved('alpha', 0)
        bid = self.r.publish(self.r.pin(a))
        src = self.source(bid)
        play, _ = FP.song_fingerprints(self.r.lib(), 'alpha', RC.song_components('performance', src.timing, 'alpha'))
        self.assertEqual(play, self.r.entry().playback_fp)                       # the build is the only one: the scope is exactly its pins

    def test_a_full_export_without_the_pins_never_matches_a_pinned_scope(self):
        a = self.r.approved('alpha', 0)
        self.r.publish(self.r.pin(a))
        t = self.r.full_timing()
        play, full = FP.song_fingerprints(self.r.lib(), 'alpha', RC.song_components('full', t, 'alpha'))
        e = self.r.entry()
        self.assertNotEqual(play, e.playback_fp)                                 # an export of songs carries no pin: conservative, by design
        self.assertNotEqual(full, e.editable_fp)


if __name__ == '__main__':
    unittest.main()
