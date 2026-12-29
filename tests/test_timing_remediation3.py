"""PR 42 third review pass, F14 to F16: integrated regressions. F14 composition of overlapping timing conditions, F15 phase freshness
measured from the BEAT evidence, F16 approved profile identity bound to the actual song and cue. SIMULATED evidence, synthetic policies."""
import dataclasses
import unittest

from cue.domain.model import Termination
from cue.schedule import degrade as D
from cue.schedule import plan as P
from cue.schedule.clock import ClockRelationship, MusicalClock, TimingState as S, prior_from_approved, prior_refusal
from cue.schedule.devices import Purpose
from cue.schedule.timed import admit_timing
from cue.state import State
from tests import timingrig as TR
from tests.test_timing_layers import GO_MONO, OFF, REL, VERIFIED, band, go, pre_go_ctx, prior, starts, states_of
from tests.v5trig import *
from tests.v5trig import verified

try:
    from cue.schedule.clock import approved_context
except ImportError:                                    # pragma: no cover - the reviewed revision
    approved_context = None

OE = [Termination.OPERATOR_ENDED, Termination.FINITE]


def tempo_only(start, stop, mbpm, every=2000, cap=OFF):
    return [(f, est(f + cap, mbpm)) for f in range(start, stop, every)]


# ---- F14 ------------------------------------------------------------------------------------------------------------------------
class F14OverlappingConditionsNeverBypassARequirementTests(unittest.TestCase):
    """The prior says 120 BPM; the live band plays 150 BPM. Live may lead, but ONLY while every other prerequisite of the layer holds."""

    def beat(self, lid='b1', **kw):
        kw.setdefault('opening', Opening(prior_allowed=True))
        return adaptive(lid, B_, entries=EntryGrid(0, 1920, 100), bus='A', **kw)

    def run_(self, items, ev, total, *, ctx=None, **kw):
        return go(items, ev, total, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO, prior=prior(), verified=VERIFIED, kinds=OE, **kw)

    def test_profile_disagreement_plus_anchor_disagreement_is_the_layers_fallback(self):
        """Before: the layer stayed 'following' (profile_disagreement=True and measured phase) despite its 50-frame anchor limit."""
        a = self.beat(anchor=ProvisionalAnchor(0, 24000, 50))
        pb, eng, r = go([free('f1', repeat=P.UntilStop(), bus='B'), a], steady(4000, 100000, 2000, 150_000, origin=80), 12000,
                        prior=prior(), verified=VERIFIED, kinds=OE)
        v = pb.session.timing.clock.evaluate(12000, 1500)
        self.assertTrue(v.profile_disagreement)                                          # the profile does disagree ...
        self.assertEqual(pb.session.timing.layer_states(), {'b1': 'fallback'})           # ... and the layer's own limit still decides
        self.assertEqual(pb.session.sched.layer_state('f1'), 'sounding')
        self.assertEqual(eng.state, State.PLAYING)

    def test_a_layer_within_its_limit_keeps_following_live_when_live_disagrees_with_the_profile(self):
        """The positive control: eligible live timing legitimately leads, for beat and for pulse layers, and nothing falls back."""
        ctx = pre_go_ctx(mbpm=150_000)                                                    # the band at 150 BPM, phase measured before GO
        a = self.beat('b1')
        p = adaptive('p1', P_, opening=Opening(prior_allowed=True), bus='B')
        pb, eng, r = self.run_([free('f1', repeat=P.UntilStop(), bus='B'), a, p], band(0, 100000, 2000, 150_000), 20000, ctx=ctx)
        v = pb.session.timing.clock.evaluate(20000, GO_MONO + 2500)
        self.assertTrue(v.profile_disagreement and v.tempo_source == 'live' and v.phase == 'measured')
        self.assertEqual(pb.session.timing.layer_states(), {'b1': 'following', 'p1': 'following'})
        self.assertFalse([e for e in pb.log if e.kind == 'layer_timing' and ('fallback' in e.detail or 'omitted' in e.detail)])

    def historical_phase_run(self, items, total=60000, **kw):
        """Pre-GO band at 150 BPM with phase; then live TEMPO-ONLY reports at 150: the profile disagrees, the phase becomes historical."""
        ctx = pre_go_ctx(mbpm=150_000)
        ev = band(0, 4000, 2000, 150_000) + tempo_only(4000, 200000, 150_000)
        return self.run_(items, ev, total, ctx=ctx)

    def test_profile_disagreement_plus_historical_phase_falls_back_for_the_beat_layer_only(self):
        """Before: PROFILE_DISAGREEMENT outranked TEMPO_WITHOUT_PHASE and the beat layer followed an old map indefinitely."""
        items = [free('f1', repeat=P.UntilStop(), bus='B'), self.beat('b1'), adaptive('p1', P_, opening=Opening(prior_allowed=True), bus='B')]
        pb, eng, r = self.historical_phase_run(items)
        self.assertEqual(pb.session.timing.layer_states(), {'b1': 'fallback', 'p1': 'following'})         # the pulse layer needs tempo only
        self.assertEqual(states_of(pb, 'b1')[-1][1], 'fallback:tempo_without_phase')
        v = pb.session.timing.clock.evaluate(60000, GO_MONO + 7500)
        self.assertTrue(v.profile_disagreement and v.phase == 'historical')
        self.assertEqual(pb.session.sched.layer_state('f1'), 'sounding')
        self.assertEqual(eng.state, State.PLAYING)

    def test_the_fallback_frame_is_the_end_of_phase_freshness_at_every_block_size_and_origin(self):
        traces = {}
        for block in (1, 7, 1000, 40000):
            ctx = pre_go_ctx(mbpm=150_000)
            ev = band(0, 4000, 2000, 150_000) + tempo_only(4000, 200000, 150_000)
            pb, eng, plan = harness([self.beat('b1'), free('f1', repeat=P.UntilStop(), bus='B')], kinds=OE,
                                    environment=env(items=ev, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO, prior=prior(), verified=VERIFIED))
            self.assertTrue(pb.go().started)
            done = 0
            while done < 40000:
                step = min(block, 40000 - done)
                pb.advance(step)
                done += step
            traces[block] = [(e.frame, e.kind, e.layer_id, e.detail) for e in pb.log]
        self.assertTrue(all(t == traces[1] for t in traces.values()))
        fb = [f for f, k, l, d in traces[1] if k == 'layer_timing' and d == 'fallback:tempo_without_phase']
        self.assertEqual(fb, [-(-(2001) * RATE // 1000)])             # the beat captured at frame 0 stops being current 2001 ms later

    def test_profile_disagreement_plus_unavailable_phase_never_follows(self):
        """Live tempo only (no phase evidence at all) disagreeing with the prior: a beat layer with an anchor outside its expiry never follows."""
        a = self.beat('b1', anchor=ProvisionalAnchor(0, 6000, 600))
        pb, eng, r = self.run_([a, adaptive('p1', P_, opening=Opening(prior_allowed=True), bus='B'), free('f1', repeat=P.UntilStop(), bus='B')],
                               steady(2000, 100000, 2000, 150_000, phase=False), 30000)
        self.assertEqual(pb.session.timing.layer_states(), {'b1': 'fallback', 'p1': 'following'})
        self.assertEqual(next(f for f, d in states_of(pb, 'b1') if d.startswith('fallback')), 6000)       # at ITS anchor's expiry, not later

    def test_recovery_without_usable_phase_does_not_reenter_a_beat_layer_but_returns_a_pulse_layer(self):
        ctx = pre_go_ctx(mbpm=150_000)
        ev = band(0, 4000, 2000, 150_000) + tempo_only(60000, 200000, 150_000)                  # loss, then tempo-only recovery under profile disagreement
        items = [self.beat('b1'), adaptive('p1', P_, opening=Opening(prior_allowed=True), allow_return=True, bus='B'),
                 free('f1', repeat=P.UntilStop(), bus='B')]
        pb, eng, r = self.run_(items, ev, 110000, ctx=ctx)
        st = pb.session.timing.layer_states()
        self.assertEqual(st['b1'], 'fallback')                                                      # never restarted without usable phase
        self.assertEqual(st['p1'], 'following')                                                     # tempo-only recovery is enough for a pulse layer
        self.assertEqual(starts(pb)['b1'], 0)                                                       # started once, never re-entered

    def test_essential_and_optional_layers_use_their_own_authorised_strategy(self):
        opt = adaptive('b2', B_, importance=Importance.OPTIONAL, kind=FallbackKind.OMIT, entries=EntryGrid(0, 1920, 100), opening=Opening(prior_allowed=True), bus='A')
        items = [self.beat('b1'), opt, free('f1', repeat=P.UntilStop(), bus='B')]
        pb, eng, r = self.historical_phase_run(items)
        self.assertEqual(pb.session.timing.layer_states(), {'b1': 'fallback', 'b2': 'omitted'})
        self.assertEqual(eng.state, State.PLAYING)

    def test_an_essential_layer_without_an_authorised_fallback_ends_the_cue_in_the_controlled_failure(self):
        none = self.beat('b1', kind=FallbackKind.NONE)
        pb, eng, r = self.historical_phase_run([none, free('f1', repeat=P.UntilStop(), bus='B')])
        self.assertEqual(eng.state, State.ERROR)
        self.assertEqual([e.cause for e in pb.log if e.kind == 'cue_failed'], ['timing_loss'])
        self.assertTrue(pb.silence_confirmed)
        self.assertIsNone(pb.stop())
        self.assertEqual((eng.state, eng.index), (State.READY, 0))

    def test_authorised_bounded_holding_is_preserved_for_the_pulse_layer(self):
        ctx = pre_go_ctx(mbpm=150_000)
        held = adaptive('p1', P_, opening=Opening(prior_allowed=True), hold=6000, bus='B')
        pb, eng, r = self.run_([held, free('f1', repeat=P.UntilStop(), bus='B')], band(0, 4000, 2000, 150_000), 33000, ctx=ctx)
        self.assertIn('holding', [d.split(':')[0] for f, d in states_of(pb, 'p1')])                   # held, within its authored bound, then ...
        self.assertEqual(pb.session.timing.layer_states()['p1'], 'fallback')                          # ... the authored fallback: nothing invented

    def test_pulse_following_layers_never_require_beat_phase(self):
        pb, eng, r = self.run_([adaptive('p1', P_, opening=Opening(prior_allowed=True)), free('f1', repeat=P.UntilStop(), bus='A')],
                               steady(2000, 100000, 2000, 150_000, phase=False), 20000)
        self.assertEqual(pb.session.timing.layer_states(), {'p1': 'following'})


# ---- F15 ------------------------------------------------------------------------------------------------------------------------
class F15PhaseFreshnessIsMeasuredFromTheBeatTests(unittest.TestCase):
    def clock(self, rel=SINGLE_CLOCK):
        return MusicalClock(POLICY, RATE, rel)

    def test_a_beat_that_is_old_on_arrival_is_not_phase_even_when_the_report_alone_is_acceptable(self):
        """Before: beat 0, report at capture 15000, arrival at playback frame 30000 (3750 ms): accepted, phase_age 1875 ms, measured, usable."""
        c = self.clock()
        self.assertEqual(c.observe(est(15000, beat=0, tick=0), c.scope, 30000, 3750), 'accepted')       # the report is 1875 ms old: fine for tempo
        v = c.evaluate(30000, 3750)
        self.assertEqual(v.tempo_mbpm, BPM120)                                                        # independently valid tempo evidence preserved
        self.assertIsNone(v.map)                                                                       # stale phase creates no map ...
        self.assertEqual(v.phase, 'none')
        self.assertFalse(D.phase_usable(v, True))

    def test_independently_acceptable_delays_cannot_combine_beyond_the_bound(self):
        for beat_to_report, report_to_arrival, fresh in ((1500, 0, True), (0, 1500, True), (1500, 1500, False), (1000, 1000, True), (1000, 1001, False)):
            with self.subTest(delays=(beat_to_report, report_to_arrival)):
                c = self.clock()
                cf = 30000
                bcf = cf - beat_to_report * RATE // 1000
                arrive = cf + report_to_arrival * RATE // 1000
                c.observe(est(cf, beat=bcf, tick=0), c.scope, arrive, arrive * 1000 // RATE)
                v = c.evaluate(arrive, arrive * 1000 // RATE)
                self.assertEqual(v.phase == 'measured', fresh)
                self.assertEqual(v.tempo_mbpm, BPM120)

    def test_phase_age_and_the_deadline_are_those_of_the_beat_capture_instant(self):
        c = self.clock()
        c.observe(est(8000, beat=0, tick=0), c.scope, 12000, 1500)                   # beat captured at 0 ms; reported at 1000 ms; arrived at 1500 ms
        v = c.evaluate(12000, 1500)
        self.assertEqual((v.phase, v.phase_age_ms), ('measured', 1500))               # NOT 500 ms (the report's own age)
        self.assertEqual(c.evaluate(16000, 2000).phase, 'measured')
        self.assertEqual(c.evaluate(16008, 2001).phase, 'historical')
        self.assertEqual(c.next_deadline(1500), 2001)                                   # the wake is the same instant

    def test_a_stale_beat_never_refreshes_an_existing_measured_phase_or_its_map(self):
        c = self.clock()
        c.observe(est(2000, beat=2000, tick=960), c.scope, 2000, 250)
        m, good = c.map, c.phase_good
        c.observe(est(40000, beat=2400, tick=1920), c.scope, 40000, 5000)              # a NEW but 4.7 s old beat in a current report
        self.assertEqual((c.map, c.phase_good), (m, good))
        self.assertNotEqual(c.evaluate(40000, 5000).phase, 'measured')

    def test_repeated_beat_with_collapsed_phase_confidence_invalidates_phase_and_repeats_cannot_restore_it(self):
        """Before: the same beat re-reported with phase confidence 1/1000 left measured phase usable."""
        c = self.clock()
        c.observe(est(2000, beat=2000, tick=0), c.scope, 2000, 250)
        self.assertTrue(D.phase_usable(c.evaluate(2000, 250), True))
        c.observe(est(4000, beat=2000, tick=0, pconf=1), c.scope, 4000, 500)
        v = c.evaluate(4000, 500)
        self.assertEqual(v.phase, 'historical')
        self.assertFalse(D.phase_usable(v, True))
        self.assertEqual((v.state, v.tempo_source), (S.TRACKING, 'live'))                # tempo is untouched
        c.observe(est(6000, beat=2000, tick=0, pconf=900), c.scope, 6000, 750)         # a repeat claiming good confidence restores NOTHING
        self.assertFalse(D.phase_usable(c.evaluate(6000, 750), True))
        c.observe(est(8000, beat=8000, tick=960), c.scope, 8000, 1000)                  # genuinely NEW reliable evidence does
        self.assertTrue(D.phase_usable(c.evaluate(8000, 1000), True))

    def test_legitimately_repeated_latest_beat_information_remains_allowed_for_slow_material(self):
        c = self.clock()
        mbpm = 60_000
        fpb = RATE * 60_000 // mbpm
        for f in range(0, 4 * fpb, 2000):
            k = f // fpb
            self.assertEqual(c.observe(est(f, mbpm, beat=k * fpb, tick=k * 960), c.scope, f, f * 1000 // RATE), 'accepted')
            if f >= fpb:
                self.assertTrue(D.phase_usable(c.evaluate(f, f * 1000 // RATE), True), f)

    def test_declared_drift_and_a_nonzero_origin_apply_to_the_beat_age(self):
        rel = ClockRelationship('unsynchronised', offset_frames=OFF, drift_ppm=40)
        for extra, fresh in ((0, True), (8, False)):             # 8 frames = 1 ms at 8 kHz
            with self.subTest(extra):
                c = self.clock(rel)
                now = 30000
                cap_now = rel.capture_at(now)
                bcf = cap_now - 16000 - extra                                                  # exactly stale_ms (2000 ms) old on arrival (+1 frame)
                c.observe(est(bcf, beat=bcf, tick=0), c.scope, now, 5000)
                self.assertEqual(c.evaluate(now, 5000).phase == 'measured', fresh)

    def test_integrated_phase_expiry_is_identical_at_every_block_size_with_a_delayed_beat(self):
        traces = {}
        for block in (1, 997, 10000):
            ctx = pre_go_ctx()
            # new beats keep arriving, each 1.5 s old on arrival, but then stop; tempo-only reports continue
            late = [(f, est(f + OFF - 4000, BPM120, 900, beat=OFF + (f // 4000) * 4000 - 12000, tick=((f // 4000) - 3) * 960, pconf=900)) for f in range(12000, 28000, 4000)]
            ev = late + tempo_only(28000, 200000, BPM120)
            pb, eng, plan = harness([adaptive('b1', B_, entries=EntryGrid(0, 1920, 100)), free('f1', repeat=P.UntilStop(), bus='B')], kinds=OE,
                                    environment=env(items=ev, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO))
            self.assertTrue(pb.go().started)
            done = 0
            while done < 80000:
                step = min(block, 80000 - done)
                pb.advance(step)
                done += step
            traces[block] = [(e.frame, e.kind, e.layer_id, e.detail) for e in pb.log]
        self.assertTrue(all(t == traces[1] for t in traces.values()))


# ---- F16 ------------------------------------------------------------------------------------------------------------------------
@unittest.skipIf(approved_context is None, 'the song-context binding does not exist on the reviewed revision')
class F16ApprovedProfileIdentityTests(unittest.TestCase):
    LIB = TR.library()

    def refusal(self, p, ver, *, mode=TimingMode.PERFORMANCE, song='alpha', passage='p1', cue='c1'):
        return prior_refusal(p, mode=mode, song_id=song, passage_key=passage, verified=ver, policy=POLICY, cue_id=cue)

    def test_a_correct_song_passage_and_cue_association_is_eligible(self):
        p = prior()
        self.assertIsNone(self.refusal(p, VERIFIED))
        unpublished = approved_context(self.LIB, 'alpha', 'r1', VERIFIED.meaning)
        self.assertIsNone(self.refusal(prior_from_approved(unpublished, 'p1'), unpublished, mode=TimingMode.REHEARSAL))
        self.assertEqual(VERIFIED.song_id, 'alpha')
        self.assertEqual(VERIFIED.ordinal_of('c1'), 0)                                         # the ordinal comes from the song revision, not from a setlist

    def test_a_relabelled_approved_meaning_is_refused(self):
        """Before: a meaning verified for alpha, with a prior labelled beta, was admitted for a beta rehearsal."""
        mean = VERIFIED.meaning
        relabelled = prior_from_approved(mean, 'p1', song_id='beta')
        self.assertEqual(self.refusal(relabelled, mean, mode=TimingMode.REHEARSAL, song='beta', cue='bc1'), 'PRIOR_SONG_UNVERIFIED')
        with self.assertRaises(ValueError):
            approved_context(self.LIB, 'beta', 'b1', mean)                                      # its portable structure is not beta's
        with self.assertRaises(ValueError):
            approved_context(self.LIB, 'beta', 'b1', VERIFIED.verified)                         # nor is a pin of alpha usable for beta
        bound = approved_context(self.LIB, 'alpha', 'r1', mean)
        self.assertEqual(self.refusal(prior_from_approved(bound, 'p1'), bound, mode=TimingMode.REHEARSAL, song='beta', cue='bc1'), 'PRIOR_WRONG_SONG')
        plan, data = timed_plan([adaptive('p1', P_, opening=Opening(prior_allowed=True))], song='beta')
        adm, rt = admit_timing(plan, env(TimingMode.REHEARSAL, prior=relabelled, verified=mean), Purpose.SIMULATION)
        self.assertEqual(adm.prior_refusal, 'PRIOR_SONG_UNVERIFIED')
        self.assertEqual(adm.openings[0][1], 'authored_rate')                                       # the prior did not serve

    def test_the_wrong_cue_is_refused_whether_or_not_an_ordinal_is_supplied(self):
        """Before: p1 (cue ordinal 0) was accepted at cue ordinal 1 whenever the optional cue_ordinal was omitted."""
        p = prior()
        self.assertEqual(self.refusal(p, VERIFIED, cue='c2'), 'PRIOR_PASSAGE_UNASSOCIATED')
        self.assertEqual(self.refusal(p, VERIFIED, cue='not-a-cue'), 'PRIOR_CUE_UNKNOWN')
        plan, data = timed_plan([adaptive('p1', P_, opening=Opening(prior_allowed=True))], cue_id='c2')
        adm, rt = admit_timing(plan, env(prior=p, verified=VERIFIED), Purpose.SIMULATION)
        self.assertEqual(adm.prior_refusal, 'PRIOR_PASSAGE_UNASSOCIATED')
        plan, data = timed_plan([adaptive('p1', P_, opening=Opening(prior_allowed=True))], cue_id='c1')
        adm, rt = admit_timing(plan, env(prior=p, verified=VERIFIED), Purpose.SIMULATION)
        self.assertIsNone(adm.prior_refusal)

    def test_missing_association_information_never_permits_a_cue_specific_prior(self):
        p = prior()
        pin_only = VERIFIED.verified                                                            # a verified pin, but no song-revision cue list
        self.assertEqual(self.refusal(p, pin_only), 'PRIOR_ASSOCIATION_UNVERIFIED')
        self.assertEqual(self.refusal(p, VERIFIED, cue=None), 'PRIOR_CUE_UNKNOWN')

    def test_contradictory_association_information_cannot_be_constructed(self):
        """F17 (supersedes the cardinality-only checks): the cue list is DERIVED from the authoritative song revision, never stored, and the
        invariant is re-checked on every construction, `dataclasses.replace` included."""
        with self.assertRaises(TypeError):
            dataclasses.replace(VERIFIED, cue_ids=tuple(reversed(VERIFIED.cue_ids)))           # reordered cue identities: not a field at all
        with self.assertRaises(TypeError):
            dataclasses.replace(VERIFIED, cue_ids=('c1',))
        with self.assertRaises(ValueError):
            dataclasses.replace(VERIFIED, song_id='beta')                                      # contradictory song identity
        unpublished = approved_context(self.LIB, 'alpha', 'r1', VERIFIED.meaning)
        with self.assertRaises(ValueError):
            dataclasses.replace(unpublished, song_id='beta')                                   # relabelled unpublished context
        with self.assertRaises(ValueError):
            dataclasses.replace(unpublished, song_revision_id='r2')                            # contradictory revision identity (another structure)
        with self.assertRaises(ValueError):
            dataclasses.replace(VERIFIED, song_revision_id='r2')
        with self.assertRaises(ValueError):
            dataclasses.replace(unpublished, song_revision_id='no-such-revision')
        with self.assertRaises(ValueError):
            approved_context(self.LIB, 'alpha', 'r1', object())                                # nothing verified
        self.assertEqual(VERIFIED.cue_ids, ('c1', 'c2'))                                       # the valid, unchanged context is intact
        self.assertEqual(dataclasses.replace(VERIFIED).cue_ids, ('c1', 'c2'))

    def test_a_same_length_substitution_of_a_cue_identity_is_derived_not_claimed(self):
        from cue.domain.model import Cue
        lib2 = TR.with_song_revision(self.LIB, 'alpha', 'r1', lambda r: dataclasses.replace(r, cues=(dataclasses.replace(r.cues[0], cue_id='z1'),) + r.cues[1:]))
        ctx = approved_context(lib2, 'alpha', 'r1', VERIFIED.meaning)                          # same portable structure: the same meaning verifies
        self.assertEqual(ctx.cue_ids, ('z1', 'c2'))
        p = prior_from_approved(ctx, 'p1')
        self.assertIsNone(self.refusal(p, ctx, mode=TimingMode.REHEARSAL, cue='z1'))           # the authoritative revision decides ...
        self.assertEqual(self.refusal(p, ctx, mode=TimingMode.REHEARSAL, cue='c1'), 'PRIOR_CUE_UNKNOWN')   # ... c1 is no cue of it
        self.assertEqual(self.refusal(prior(), VERIFIED, cue='z1'), 'PRIOR_CUE_UNKNOWN')

    def test_portable_identity_remapping_stays_valid_for_published_and_unpublished_contexts(self):
        remapped = TR.remapped()                                                                # every identity new, the same musical structure
        rsong, rrev = remapped.songs[0].song_id, remapped.songs[0].revisions[0].revision_id
        for source in (VERIFIED.verified, VERIFIED.meaning):
            if source is VERIFIED.verified:
                with self.assertRaises(ValueError):
                    approved_context(remapped, rsong, rrev, source)                             # a PIN names its own song: a restored copy has another
                continue
            ctx = approved_context(remapped, rsong, rrev, source)                               # the portable meaning verifies against the restored copy
            self.assertEqual(ctx.cue_ids, ('x-c1', 'x-c2'))
            self.assertIsNone(self.refusal(prior_from_approved(ctx, 'p1'), ctx, mode=TimingMode.REHEARSAL, song=rsong, cue='x-c1'))
            self.assertEqual(self.refusal(prior_from_approved(ctx, 'p1'), ctx, mode=TimingMode.REHEARSAL, song=rsong, cue='x-c2'), 'PRIOR_PASSAGE_UNASSOCIATED')
            self.assertEqual(self.refusal(prior_from_approved(ctx, 'p1'), ctx, mode=TimingMode.REHEARSAL, song='alpha', cue='c1'), 'PRIOR_WRONG_SONG')

    def test_integrated_go_the_unaltered_contexts_decide_and_forged_ones_never_reach_admission(self):
        """Before (5f1a480): a reordered cue list let the p1 prior start playing at cue c2; a relabelled unpublished context started a beta rehearsal."""
        items = [adaptive('p1', P_, opening=Opening(prior_allowed=True))]
        plan2, _ = timed_plan(items, cue_id='c2')                                                 # the second cue of the revision (admission is the authority)
        adm, rt = admit_timing(plan2, env(prior=prior(), verified=VERIFIED), Purpose.SIMULATION)
        self.assertEqual(adm.prior_refusal, 'PRIOR_PASSAGE_UNASSOCIATED')                         # the authoritative order refuses the cue
        pb, eng, plan = harness(items, environment=env(prior=prior(), verified=VERIFIED))         # cue c1: the same prior legitimately serves
        self.assertTrue(pb.go().started)
        self.assertEqual(pb.last_timing_admission.openings[0][1], 'start')
        unpublished = approved_context(self.LIB, 'alpha', 'r1', VERIFIED.meaning)
        plan, data = timed_plan([adaptive('p1', P_, opening=Opening(prior_allowed=True))], song='beta', cue_id='bc1')
        for forged in (lambda: dataclasses.replace(unpublished, song_id='beta'), lambda: dataclasses.replace(VERIFIED, cue_ids=('c2', 'c1'))):
            with self.assertRaises((ValueError, TypeError)):
                forged()
        adm, rt = admit_timing(plan, env(TimingMode.REHEARSAL, prior=prior_from_approved(unpublished, 'p1'), verified=unpublished), Purpose.SIMULATION)
        self.assertEqual(adm.prior_refusal, 'PRIOR_WRONG_SONG')

    def test_whole_song_knowledge_is_whole_song_only_and_never_a_fallback_for_a_cue(self):
        whole = verified(passage='p0')
        p0 = prior_from_approved(whole, 'p0')
        for cue in ('c1', 'c2'):                                                                 # whole-song knowledge applies to any cue of the song
            self.assertIsNone(self.refusal(p0, whole, passage='p0', cue=cue))
        self.assertEqual(self.refusal(p0, whole, passage='p1', cue='c1'), 'PRIOR_WRONG_PASSAGE')   # a cue's p1 is never served by the p0 prior
        self.assertIsNone(self.refusal(prior_from_approved(whole.verified, 'p0'), whole.verified, passage='p0'))      # the pin itself proves the song
        bare = whole.meaning
        self.assertEqual(self.refusal(prior_from_approved(bare, 'p0', song_id='alpha'), bare, mode=TimingMode.REHEARSAL, passage='p0'),
                         'PRIOR_SONG_UNVERIFIED')

    def test_mode_restrictions_are_preserved(self):
        unpublished = approved_context(self.LIB, 'alpha', 'r1', VERIFIED.meaning)
        p = prior_from_approved(unpublished, 'p1')
        self.assertEqual(self.refusal(p, unpublished, mode=TimingMode.PERFORMANCE), 'PRIOR_NOT_PINNED')       # unpublished never serves a performance
        self.assertIsNone(self.refusal(p, unpublished, mode=TimingMode.REHEARSAL))
        self.assertEqual(self.refusal(prior(), VERIFIED, mode=TimingMode.CREATIVE), 'PRIOR_MODE_FORBIDDEN')

    def test_candidate_content_verification_remains_in_force(self):
        from cue.schedule.clock import SelectedCandidate, prior_from_candidate
        sel = SelectedCandidate(SONG, TR.candidate())
        cand = prior_from_candidate(sel, PASSAGE)
        self.assertIsNone(self.refusal(cand, sel, mode=TimingMode.REHEARSAL))
        self.assertEqual(self.refusal(dataclasses.replace(cand, tempo_mbpm=190_000), sel, mode=TimingMode.REHEARSAL), 'PRIOR_CONTENT_MISMATCH')
        self.assertEqual(self.refusal(cand, sel, mode=TimingMode.PERFORMANCE), 'PRIOR_CANDIDATE_FORBIDDEN')

    def test_integrated_a_correct_published_prior_serves_the_performance(self):
        pb, eng, r = go([adaptive('p1', P_, opening=Opening(prior_allowed=True))], (), 1, prior=prior(), verified=VERIFIED)
        self.assertIsNone(pb.last_timing_admission.prior_refusal)
        self.assertEqual(pb.last_timing_admission.openings[0][1], 'start')


if __name__ == '__main__':
    unittest.main()
