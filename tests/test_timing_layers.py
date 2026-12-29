"""V5T: per-layer timing behaviour on the ONE scheduler (A108, A110, A111, A114, A127): the shared clock, the three classes, the three
opening situations, tempo-only and anchor-only refusal, provisional anchors, late events and coupled layers. SIMULATED evidence only."""
import dataclasses
import unittest

from cue.schedule.clock import ClockRelationship, TimingState as S, prior_from_approved, prior_from_candidate, SelectedCandidate
from cue.schedule.scheduler import CueScheduler
from cue.state import State
from tests import timingrig as TR
from tests.v5trig import *

OFF = 40000
REL = ClockRelationship('single_clock', offset_frames=OFF)
GO_MONO = OFF * 1000 // RATE


def timing_events(pb, *kinds):
    return [(e.frame, e.layer_id, e.detail) for e in pb.log if e.kind in kinds]


def states_of(pb, lid):
    return [(f, d) for f, l, d in timing_events(pb, 'layer_timing') if l == lid]


def starts(pb):
    return {e.layer_id: e.frame for e in pb.log if e.kind == 'layer_start'}


def go(items, ev=(), total=0, *, mode=TimingMode.PERFORMANCE, expect_fault=False, kinds=None, **kw):
    pb, eng, plan = harness(items, kinds=kinds, environment=env(mode, ev, **kw))
    r = pb.go()
    if total and r.started:
        pb.advance(total)
    if not expect_fault:        # a contained fault would otherwise masquerade as an authored fallback
        assert not [e for e in pb.log if e.kind == 'timing_worker_failed'], 'the timing path faulted'
    return pb, eng, r


def pre_go_ctx(*, pre_until=0, rel=REL, phase=True, mbpm=BPM120, song=SONG):
    """Situation A: the band has been playing and an armed song has been listened to for 20000 frames before GO."""
    pre = [(f + OFF, o) for f, o in steady(-20000, pre_until, 2000, mbpm, cap=OFF, origin=OFF, phase=phase)]
    return armed_contexts(relationship=rel, pre=pre, cap=OFF, song=song)


VERIFIED = verified()                 # a real verified published pin of the timing fixtures' approved profile; passage p1 opens at 120 BPM


def band(start, stop, every, mbpm=BPM120, **kw):
    """Evidence of the band playing on the same capture counter and beat numbering as `pre_go_ctx` (frame 0 = capture frame OFF = tick 0)."""
    return steady(start, stop, every, mbpm, cap=OFF, origin=OFF, **kw)


def prior(tempo=120_000, ver=None, **kw):
    """The approved prior DERIVED from a verified revision (never hand-labelled); `kw` replaces fields to model a bad claim."""
    v = ver or (VERIFIED if tempo == 120_000 else verified(tempo))
    return dataclasses.replace(prior_from_approved(v, PASSAGE), **kw)


class OpeningSituationTests(unittest.TestCase):
    def setUp(self):
        self.pulse = adaptive('p1', P_, opening=Opening(prior_allowed=True), offset=0)
        self.beat = adaptive('b1', B_, entries=EntryGrid(0, 1920, 50), offset=0)

    def test_A_the_band_is_already_playing_acquired_before_go(self):
        ctx = pre_go_ctx()
        pb, eng, r = go([free('f1', repeat=P.UntilStop()), self.pulse, self.beat], total=1, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO)
        self.assertTrue(r.started, r.reason)
        self.assertEqual(starts(pb), {'f1': 0, 'p1': 0, 'b1': 0})
        self.assertEqual(pb.session.timing.layer_states(), {'p1': 'following', 'b1': 'following'})
        self.assertEqual(pb.last_timing_admission.openings, (('p1', 'start', None), ('b1', 'start', None)))

    def test_B_the_cue_starts_with_the_band_on_an_eligible_approved_prior(self):
        pb, eng, r = go([self.pulse], total=1, prior=prior(), verified=VERIFIED)
        self.assertTrue(r.started)
        self.assertEqual(pb.last_timing_admission.openings, (('p1', 'start', None),))
        self.assertEqual(pb.session.timing.cue_state, S.USING_PRIOR)
        self.assertEqual(starts(pb), {'p1': 0})

    def test_C_the_cue_starts_before_the_band_free_runs_and_the_adaptive_layer_waits_then_follows(self):
        wait = adaptive('p1', P_, opening=Opening(wait_frames=12000), offset=12000)
        ev = steady(8000, 100000, 2000)
        pb, eng, r = go([free('f1', repeat=P.UntilStop()), wait], ev, 20000)
        self.assertTrue(r.started)
        self.assertEqual(starts(pb)['f1'], 0)
        self.assertEqual(starts(pb)['p1'], 12000)                    # waited for evidence, then began at its authored offset
        self.assertEqual(states_of(pb, 'p1')[0], (8000, 'ready'))     # evidence at 8000 made it ready; not before

    def test_C_without_evidence_the_wait_ends_in_the_authored_fallback_never_an_invented_tempo(self):
        wait = adaptive('p1', P_, opening=Opening(wait_frames=12000), offset=12000)
        pb, eng, r = go([free('f1', repeat=P.UntilStop()), wait], (), 20000)
        self.assertEqual(starts(pb)['p1'], 12000)                    # the authored fallback: the original timeline at its offset
        self.assertEqual(states_of(pb, 'p1'), [(12000, 'fallback:missing_at_start'), (12001, 'following')][:1])
        self.assertIsNone(pb.session.timing.clock.evaluate(20000, 4000).tempo_mbpm)        # no tempo was ever manufactured

    def test_no_evidence_no_prior_no_wait_and_no_fallback_for_an_essential_layer_is_not_ready(self):
        nofb = adaptive('p1', P_, kind=FallbackKind.NONE)
        pb, eng, r = go([free('f1', repeat=P.UntilStop()), nofb])
        self.assertFalse(r.started)
        self.assertIn('NOT_READY', r.admission.codes)
        self.assertEqual(eng.state, State.READY)                       # GO refused: nothing started, nothing changed
        self.assertIsNone(pb.session)

    def test_an_ineligible_prior_is_not_used_and_says_why(self):
        for bad, ver, code in ((dataclasses.replace(prior(), song_id='other'), VERIFIED, 'PRIOR_WRONG_SONG'),
                               (prior(ver=verified(conf=100)), verified(conf=100), 'PRIOR_LOW_CONFIDENCE'),
                               (dataclasses.replace(prior(), revision_digest=TR.sha(11)), VERIFIED, 'PRIOR_REVISION_MISMATCH'),
                               (dataclasses.replace(prior(), tempo_mbpm=140_000), VERIFIED, 'PRIOR_CONTENT_MISMATCH')):
            pb, eng, r = go([self.pulse], prior=bad, verified=ver)
            self.assertEqual(pb.last_timing_admission.prior_refusal, code)
            self.assertEqual(pb.last_timing_admission.openings[0][1], 'authored_rate')      # fell back; the prior did not serve

    def test_an_unapproved_candidate_never_influences_performance_but_may_in_rehearsal(self):
        cand = prior_from_candidate(TR.candidate(), PASSAGE, SONG, selected=True)
        pb, eng, r = go([self.pulse], prior=cand, verified=SelectedCandidate(SONG, TR.candidate()))
        self.assertEqual(pb.last_timing_admission.prior_refusal, 'PRIOR_CANDIDATE_FORBIDDEN')
        pb, eng, r = go([self.pulse], total=1, mode=TimingMode.REHEARSAL, prior=cand, verified=SelectedCandidate(SONG, TR.candidate()))
        self.assertIsNone(pb.last_timing_admission.prior_refusal)
        self.assertEqual(pb.session.timing.clock.prior.source, 'candidate')          # identified as candidate timing, not approved
        self.assertEqual(pb.last_timing_admission.openings[0][1], 'start')

    def test_a_prior_is_used_only_where_the_opening_authorises_it(self):
        no_prior = adaptive('p1', P_, opening=Opening(prior_allowed=False))
        pb, eng, r = go([no_prior], prior=prior(), verified=VERIFIED)
        self.assertEqual(pb.last_timing_admission.openings[0][1], 'authored_rate')

    def test_an_environment_is_required_and_nothing_is_assumed(self):
        pb, eng, plan = harness([self.pulse])
        self.assertFalse(pb.go().started)
        self.assertEqual(pb.last_admission.codes, ('NO_TIMING_ENVIRONMENT',))

    def test_creative_mode_has_no_adaptive_timing(self):
        pb, eng, r = go([self.pulse], mode=TimingMode.CREATIVE)
        self.assertIn('MODE_NOT_PERMITTED', r.admission.codes)

    def test_a_synthetic_policy_can_never_serve_a_performance_purpose(self):
        from cue.schedule.devices import Purpose
        from cue.schedule.timed import admit_timing
        plan, _ = timed_plan([self.pulse])
        adm, rt = admit_timing(plan, env(), Purpose.PERFORMANCE)
        self.assertIn('TIMING_POLICY_UNQUALIFIED', adm.codes)
        self.assertIsNone(rt)

    def test_a_cue_without_adaptive_layers_needs_nothing_and_is_unchanged(self):
        pb, eng, r = go([free('f1')], total=4000)
        self.assertTrue(r.started)
        self.assertIsNone(pb.session.timing)
        self.assertEqual(eng.state, State.COMPLETE)                    # completed naturally; nothing was started after it


class TempoAndPhaseAreDifferentClaimsTests(unittest.TestCase):
    def beat(self, **kw):
        return adaptive('b1', B_, entries=EntryGrid(0, 1920, 50), **kw)

    def test_a_beat_layer_is_never_started_on_tempo_alone_live(self):
        ev = steady(0, 60000, 2000, phase=False)                           # reliable tempo, no phase at all
        pb, eng, r = go([self.beat(), free('f1', repeat=P.UntilStop())], ev, 30000)
        self.assertEqual(pb.session.timing.layer_states()['b1'], 'fallback')   # its authored fallback, on the original timeline
        self.assertNotIn((0, 'following'), [(f, d) for f, d in states_of(pb, 'b1')])
        self.assertIsNone(pb.session.timing.layers[0].lmap)                 # it never followed the clock
        omit = adaptive('b1', B_, entries=EntryGrid(0, 1920, 50), kind=FallbackKind.OMIT, importance=Importance.OPTIONAL)
        pb, eng, r = go([omit, free('f1', repeat=P.UntilStop())], ev, 30000)
        self.assertNotIn('b1', starts(pb))                                  # an authored omission: it was not started on tempo alone

    def test_a_beat_layer_is_never_started_on_a_prior_alone(self):
        pb, eng, r = go([self.beat()], total=1, prior=prior(), verified=VERIFIED)
        self.assertTrue(r.started)
        self.assertEqual(pb.last_timing_admission.openings[0][:2], ('b1', 'authored_rate'))
        self.assertEqual(pb.session.timing.clock.evaluate(0, 0).phase, 'none')           # a prior never supplies phase

    def test_a_candidate_prior_does_not_establish_beat_phase_either(self):
        cand = prior_from_candidate(TR.candidate(), PASSAGE, SONG, selected=True)
        pb, eng, r = go([self.beat()], mode=TimingMode.REHEARSAL, prior=cand, verified=SelectedCandidate(SONG, TR.candidate()))
        self.assertEqual(pb.last_timing_admission.openings[0][1], 'authored_rate')

    def test_a_go_anchor_alone_never_starts_a_beat_layer_and_creates_no_tempo(self):
        anch = self.beat(anchor=ProvisionalAnchor(0, 8000, 500))
        pb, eng, r = go([anch], total=1)
        self.assertEqual(pb.last_timing_admission.openings[0][1], 'authored_rate')
        v = pb.session.timing.clock.evaluate(1, GO_MONO)
        self.assertEqual((v.tempo_mbpm, v.map), (None, None))

    def test_an_authorised_anchor_plus_an_eligible_tempo_source_starts_the_beat_layer_shown_as_provisional(self):
        anch = self.beat(anchor=ProvisionalAnchor(0, 8000, 500), opening=Opening(prior_allowed=True))
        pb, eng, r = go([anch], total=1, prior=prior(), verified=VERIFIED)
        self.assertEqual(pb.last_timing_admission.openings[0][:2], ('b1', 'start'))
        v = pb.session.timing.clock.evaluate(1, GO_MONO)
        self.assertEqual((v.phase, v.tempo_source), ('provisional', 'prior'))             # provisional, never "tracking"
        self.assertNotEqual(v.state, S.TRACKING)
        self.assertEqual(starts(pb)['b1'], 0)

    def test_a_beat_layer_starts_on_tempo_plus_measured_phase(self):
        ev = steady(0, 60000, 2000)
        pb, eng, r = go([self.beat()], ev, 1, relationship=SINGLE_CLOCK)
        self.assertEqual(starts(pb), {'b1': 0})

    def test_a_pulse_layer_needs_no_phase(self):
        ev = steady(0, 60000, 2000, phase=False)
        pb, eng, r = go([adaptive('p1', P_)], ev, 10)
        self.assertEqual(pb.session.timing.layer_states(), {'p1': 'following'})
        self.assertEqual(pb.session.timing.clock.evaluate(10, GO_MONO).phase, 'none')

    def test_an_unknown_clock_relationship_refuses_phase_dependent_operation_but_not_tempo_only(self):
        rel = ClockRelationship('unknown')
        ev = steady(0, 60000, 2000)
        pb, eng, r = go([self.beat(), adaptive('p1', P_), free('f1', repeat=P.UntilStop())], ev, 20000, relationship=rel)
        st = pb.session.timing.layer_states()
        self.assertEqual((st['b1'], st['p1']), ('fallback', 'following'))
        self.assertIn('PHASE_MAPPING_UNTRUSTED', [f[0] for f in pb.session.timing.clock.findings])
        self.assertEqual(starts(pb)['f1'], 0)

    def test_an_essential_beat_layer_on_an_unknown_relationship_without_fallback_is_not_ready(self):
        nofb = self.beat(kind=FallbackKind.NONE)
        pb, eng, r = go([nofb], (), 0, relationship=ClockRelationship('unknown'))
        self.assertFalse(r.started)
        self.assertIn('NOT_READY', r.admission.codes)


class ProvisionalAnchorLifecycleTests(unittest.TestCase):
    def beat(self, **kw):
        return adaptive('b1', B_, entries=EntryGrid(0, 1920, 100), anchor=ProvisionalAnchor(0, 24000, 600), opening=Opening(prior_allowed=True), **kw)

    def run_(self, ev, total, **kw):
        return go([self.beat(), free('f1', repeat=P.UntilStop())], ev, total, prior=prior(), verified=VERIFIED, **kw)

    def test_measured_phase_replaces_the_anchor_by_bounded_smooth_correction(self):
        ev = steady(2000, 60000, 2000, phase=True, origin=400)            # the band is 400 frames behind the GO-derived position
        pb, eng, r = self.run_(ev, 40000)
        shifts = [rv.shift_frames for rv in []]
        v = pb.session.timing.clock.evaluate(40000, GO_MONO)
        self.assertEqual(v.phase, 'measured')                           # converged only by measured evidence
        self.assertEqual(starts(pb)['b1'], 0)                           # it began from the provisional anchor
        self.assertEqual(states_of(pb, 'b1')[-1][1], 'following')

    def test_the_correction_steps_are_each_bounded_and_the_phase_does_not_jump(self):
        ev = steady(2000, 60000, 2000, phase=True, origin=400)
        pb, eng, r = self.run_(ev, 1)
        clock = pb.session.timing.clock
        steps = []
        orig = clock._emit
        def spy(frame, mbpm, shift):
            steps.append(shift)
            return orig(frame, mbpm, shift)
        clock._emit = spy
        pb.advance(40000)
        self.assertTrue(steps)
        self.assertTrue(all(abs(s) <= POLICY.max_phase_step_frames for s in steps), steps)
        self.assertGreater(len([s for s in steps if s]), 3)             # several small steps, not one jump

    def test_substantial_disagreement_follows_the_authored_fallback_and_does_not_chase(self):
        ev = steady(2000, 60000, 2000, phase=True, origin=2000)           # 2000 frames out: beyond the layer's authored bound of 600
        pb, eng, r = self.run_(ev, 12000)
        self.assertEqual(pb.session.timing.layer_states()['b1'], 'fallback')
        self.assertEqual(pb.session.timing.layer_states().get('f1'), None)
        self.assertEqual(starts(pb)['f1'], 0)                           # other layers are decided on their own: the free layer plays on
        self.assertTrue(all(e.kind != 'cue_failed' for e in pb.log))

    def test_the_anchor_expires_when_no_reliable_observation_arrives(self):
        pb, eng, r = self.run_((), 30000)
        st = states_of(pb, 'b1')
        self.assertEqual(st[0], (0, 'ready'))
        self.assertEqual(pb.session.timing.layer_states()['b1'], 'fallback')
        fb = [f for f, d in st if d.startswith('fallback')]
        self.assertTrue(fb and fb[0] <= 24000 + 2)                       # expired at its authored frame bound, never held for ever
        self.assertNotEqual(pb.session.timing.clock.evaluate(30000, GO_MONO + 3750).phase, 'measured')

    def test_an_anchor_does_not_become_measured_by_waiting(self):
        pb, eng, r = self.run_((), 8000)
        self.assertEqual(pb.session.timing.clock.evaluate(8000, GO_MONO + 1000).phase, 'provisional')


class LateEventTests(unittest.TestCase):
    def test_a_late_phase_enters_only_at_the_next_future_entry_never_retroactively(self):
        beat = adaptive('b1', B_, entries=EntryGrid(0, 1920, 100), opening=Opening(wait_frames=40000), start_tick=0, offset=40000)
        ev = steady(9000, 100000, 2000)                                   # phase becomes reliable at 9000, after the tick-0 entry
        pb, eng, r = go([beat, free('f1', repeat=P.UntilStop())], ev, 40000)
        s = starts(pb)['b1']
        self.assertGreaterEqual(s, 9000)                                   # never before the phase was known
        self.assertEqual(s, 16000)                                         # entries are ticks 0, 1920, 3840: 8000 had passed, 16000 is the next
        self.assertEqual(states_of(pb, 'b1')[0][1], 'ready')

    def test_no_event_is_ever_placed_before_the_frame_at_which_it_was_decided(self):
        beat = adaptive('b1', B_, entries=EntryGrid(0, 960, 200), opening=Opening(wait_frames=30000), start_tick=0, offset=30000)
        ev = steady(9500, 100000, 1000)
        pb, eng, r = go([beat], ev, 40000)
        decided = states_of(pb, 'b1')[0][0]
        self.assertGreaterEqual(starts(pb)['b1'], decided)
        frames = [e.frame for e in pb.log]
        self.assertEqual(frames, sorted(frames))                          # one monotone trace: nothing is replayed retrospectively

    def test_a_start_with_no_future_entry_follows_the_fallback_it_is_omitted_not_played_late(self):
        beat = adaptive('b1', B_, entries=EntryGrid(0, 1920, 2), opening=Opening(wait_frames=40000), importance=Importance.OPTIONAL, kind=FallbackKind.OMIT)
        ev = steady(30000, 100000, 2000)                                  # phase arrives after the last authored entry (tick 1920 = frame 8000)
        pb, eng, r = go([beat, free('f1', repeat=P.UntilStop())], ev, 40000)
        self.assertNotIn('b1', starts(pb))
        self.assertEqual(pb.session.timing.layer_states()['b1'], 'omitted')
        self.assertEqual(starts(pb)['f1'], 0)
        self.assertEqual(eng.state, State.PLAYING)

    def test_a_missed_authored_offset_is_omitted_for_an_optional_layer_and_fails_an_essential_one(self):
        """A beat layer is ready for an entry at frame 8000; resources collapse at 5000, after its authored offset (2000) has passed."""
        def run(imp):
            beat = adaptive('b1', B_, importance=imp, start_tick=1920, offset=2000, opening=Opening(wait_frames=2000),
                            entries=EntryGrid(1920, 1920, 50), kind=FallbackKind.AUTHORED_RATE)
            return go([beat, free('f1', repeat=P.UntilStop())], steady(1000, 100000, 2000), 20000,
                      resource_events=(ResourceEvent(5000, capacity=20),))
        pb, eng, r = run(Importance.OPTIONAL)
        self.assertEqual(pb.session.timing.layer_states()['b1'], 'omitted')   # the missed event is omitted, never played late
        self.assertNotIn('b1', starts(pb))
        self.assertEqual(eng.state, State.PLAYING)
        pb, eng, r = run(Importance.ESSENTIAL)
        self.assertIn('cue_failed', [e.kind for e in pb.log])                 # an essential layer that cannot be satisfied stops the cue safely
        self.assertEqual(eng.state, State.ERROR)

    def test_i33_a_still_pending_musically_relative_start_follows_a_revised_clock(self):
        def planned(segments):
            beat = adaptive('b1', B_, entries=EntryGrid(0, 1920, 100), start_tick=3840, opening=Opening(wait_frames=40000), offset=40000)
            pb, eng, r = go([beat], varying(segments, 0, 100000, 2000), 9000)
            self.assertNotIn('b1', starts(pb))                               # still pending: the start is a musically relative frame
            return pb.session.timing.layers[0].planned
        steady_ = planned(((0, 120_000),))
        faster = planned(((0, 120_000), (4000, 150_000)))
        self.assertEqual(steady_, 16000)                                    # tick 3840 at 120 BPM
        self.assertLess(faster, steady_)                                    # a faster clock moves the pending start earlier ...
        self.assertGreater(faster, 9000)                                    # ... but never into the past

    def test_coupled_layers_keep_their_authored_tick_delta_when_the_clock_moves(self):
        a = adaptive('b1', B_, group='g', start_tick=3840, entries=EntryGrid(0, 1920, 100), opening=Opening(wait_frames=40000), offset=40000, bus='A')
        b = adaptive('b2', B_, group='g', start_tick=3840 + 960, entries=EntryGrid(0, 1920, 100), opening=Opening(wait_frames=40000), offset=40000, bus='B')
        ev = varying(((0, 120_000), (4000, 150_000)), 0, 100000, 2000)
        pb, eng, r = go([a, b], ev, 40000)
        fa, fb = starts(pb)['b1'], starts(pb)['b2']
        bm = pb.session.timing.clock.evaluate(40000, GO_MONO + 5000).map
        self.assertEqual(fb - fa, bm.frame_of(3840 + 960) - bm.frame_of(3840))   # one map: the delta is the map's delta, to the frame


class SharedClockTests(unittest.TestCase):
    def test_every_adaptive_layer_follows_the_same_tempo_at_the_same_frames(self):
        pulse = adaptive('p1', P_, loop_ticks=1920)
        beat = adaptive('b1', B_, loop_ticks=1920, entries=EntryGrid(0, 1920, 100))
        ev = varying(((0, 120_000), (50000, 150_000)), 0, 200000, 2000)
        pb, eng, r = go([pulse, beat, free('f1', repeat=P.UntilStop())], ev, 150000)
        seams = {lid: [e.frame for e in pb.log if e.kind == 'seam' and e.layer_id == lid] for lid in ('p1', 'b1')}
        gaps = {lid: [b - a for a, b in zip(s, s[1:])] for lid, s in seams.items()}
        self.assertEqual(gaps['p1'][-1], gaps['b1'][-1])                       # same final tempo
        self.assertLess(gaps['p1'][-1], gaps['p1'][0])                         # it did speed up
        self.assertTrue(all(abs(a - b) <= 1 for a, b in zip(gaps['p1'][-5:], gaps['b1'][-5:])))

    def test_mixed_classes_run_on_independent_buses_with_one_scheduler(self):
        items = [free('f1', bus='A', repeat=P.UntilStop()), adaptive('p1', P_, bus='B'), adaptive('b1', B_, bus='A', entries=EntryGrid(0, 1920, 100))]
        pb, eng, r = go(items, steady(0, 60000, 2000), 20000)
        self.assertEqual(sorted(pb.session.timing.layer_states()), ['b1', 'p1'])
        self.assertEqual(pb.session.sched.__class__, CueScheduler)

    def test_the_timing_class_is_immutable_for_the_admitted_execution(self):
        items = [adaptive('p1', P_)]
        plan, data = timed_plan(items)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            plan.layers[0].timing = F_
        with self.assertRaises(dataclasses.FrozenInstanceError):
            plan.timing.layers[0].fallback = None


class FreeRunningIsUntouchedTests(unittest.TestCase):
    """The free-running event trace equals foundational V5's, whatever the timing evidence does."""

    def baseline(self, total):
        item, _ = free('f1', repeat=P.Times(5), frames=4000)
        plan, data = timed_plan([(item, None)])
        s = CueScheduler(plan)
        return [(e.frame, e.kind, e.layer_id, e.detail) for e in s.run_until(total) if e.layer_id == 'f1']

    def traced(self, ev, total, **kw):
        items = [free('f1', repeat=P.Times(5), frames=4000), adaptive('p1', P_, kind=FallbackKind.OMIT), adaptive('b1', B_, kind=FallbackKind.OMIT, entries=EntryGrid(0, 1920, 9))]
        pb, eng, r = go(items, ev, total, **kw)
        return [(e.frame, e.kind, e.layer_id, e.detail) for e in pb.log if e.layer_id == 'f1']

    def test_steady_evidence(self):
        self.assertEqual(self.traced(steady(0, 40000, 2000), 20000), self.baseline(20001))

    def test_speeding_slowing_loss_and_reacquisition_never_move_a_free_layer(self):
        base = self.traced(steady(0, 40000, 2000), 30000)
        speeding = varying(((0, 120_000), (10000, 170_000)), 0, 40000, 2000)
        lost = steady(0, 6000, 2000)
        flapping = steady(0, 6000, 2000) + steady(16000, 40000, 2000)
        for ev in (speeding, lost, flapping, ()):
            self.assertEqual(self.traced(ev, 30000), base)
        self.assertEqual(base[0], (0, 'layer_start', 'f1', None))

    def test_resource_exhaustion_and_a_dead_timing_worker_never_move_a_free_layer(self):
        base = self.traced(steady(0, 40000, 2000), 30000)
        self.assertEqual(self.traced(steady(0, 40000, 2000), 30000, resource_events=(ResourceEvent(5000, capacity=10),)), base)
        self.assertEqual(self.traced(steady(0, 40000, 2000), 30000, resource_events=(ResourceEvent(5000, worker='failed'),)), base)


if __name__ == '__main__':
    unittest.main()
