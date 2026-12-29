"""V5T: the shared musical clock (A108, A110, A127). SIMULATED evidence only: no estimator exists. Policy values are synthetic fixtures."""
import dataclasses
import unittest
from cue.domain import timing as TD

from cue.schedule.clock import (PULSE_HISTORY, Ambiguity, ClockRelationship, EstimateReport, MusicalClock, PulseObservation, Signal,
                                SignalReport, TimingMode, TimingPrior, TimingState, prior_from_approved, prior_from_candidate, prior_refusal, SelectedCandidate, approved_context)
from tests import timingrig as T
from tests.v5trig import *

S = TimingState


def clock(rel=SINGLE_CLOCK, required=True, policy=POLICY):
    return MusicalClock(policy, RATE, rel, required)


def at(f):
    return f * 1000 // RATE


def feed_all(c, items, upto):
    """Deliver every (frame, obs) with frame <= upto in order, evaluating after each; returns the final view."""
    v = None
    for f, o in items:
        if f > upto:
            break
        r = c.observe(o, c.scope, f, at(f))
        assert r == 'accepted', r
        v = c.evaluate(f, at(f))
    return v


class NineConceptsAreDistinctTests(unittest.TestCase):
    def test_1_sample_clock_and_monotonic_time_are_separate_inputs_and_neither_places_events(self):
        c = clock()
        c.observe(est(8000, beat=8000, tick=960), c.scope, 20000, 500)       # arrives at frame 20000, mono 500, captured at 8000
        v = c.evaluate(20000, 2500)
        # the beat was placed by its CAPTURE counter, not by when it arrived or by monotonic time
        self.assertEqual(v.map.frame_of(960), 8000)

    def test_2_a_regression_of_monotonic_time_is_refused_and_reported(self):
        c = clock()
        c.observe(est(8000), c.scope, 8000, 1000)
        c.evaluate(8000, 2000)
        v = c.evaluate(9000, 1500)                                    # time stepped back
        self.assertEqual(v.age_ms, 1000)                             # clamped: it never steps backwards
        self.assertIn('MONO_REGRESSION', [f[0] for f in c.findings])

    def test_3_tempo_comes_from_live_evidence_or_a_prior_and_says_where(self):
        c = clock()
        c.install_prior(TimingPrior('approved', SONG, PASSAGE, 100_000, 800, 'r', 'd', True, profile_digest='p'), 0)
        self.assertEqual((c.evaluate(0, 0).tempo_mbpm, c.evaluate(0, 0).tempo_source), (100_000, 'prior'))
        c.observe(est(8, 104_000), c.scope, 8, 1)
        v = c.evaluate(0, 1)
        self.assertEqual((v.tempo_mbpm, v.tempo_source), (102_000, 'live'))           # slewed towards the evidence by one bounded step

    def test_4_observed_pulses_are_kept_apart_from_tempo_and_bounded(self):
        c = clock(ClockRelationship('single_clock', offset_frames=100, capture_latency_frames=10, output_latency_frames=5))
        for i in range(PULSE_HISTORY * 3):
            c.observe(PulseObservation(1000 + i * 100), c.scope, 900 + i * 100, 0)    # arrives at the capture instant (the offset is 100)
        self.assertEqual(len(c.pulses), PULSE_HISTORY)
        self.assertEqual(c.pulses[-1], 1000 + (PULSE_HISTORY * 3 - 1) * 100 - 115)    # mapped by the declared relationship
        self.assertIsNone(c.evaluate(0, 0).tempo_mbpm)                                # pulses alone establish no tempo

    def test_5_a_prior_supplies_tempo_and_never_phase(self):
        c = clock()
        c.install_prior(TimingPrior('approved', SONG, PASSAGE, 120_000, 900, 'r', 'd', True, profile_digest='p'), 0)
        v = c.evaluate(0, 0)
        self.assertEqual((v.tempo_mbpm, v.phase, v.map), (120_000, 'none', None))

    def test_6_a_provisional_anchor_is_position_only_and_has_no_tempo_or_phase_confidence(self):
        c = clock()
        c.declare_anchor(0, 0)
        v = c.evaluate(0, 0)
        self.assertEqual((v.tempo_mbpm, v.phase_conf_ppt, v.tempo_conf_ppt, v.map), (None, 0, 0, None))
        self.assertTrue(v.anchor_declared)

    def test_7_a_provisional_anchor_never_becomes_measured_by_waiting(self):
        c = clock()
        c.install_prior(TimingPrior('approved', SONG, PASSAGE, 120_000, 900, 'r', 'd', True, profile_digest='p'), 0)
        c.declare_anchor(0, 0)
        for t in range(0, 3000, 500):
            v = c.evaluate(t * 8, t)
        self.assertEqual(v.phase, 'provisional')

    def test_8_tempo_and_phase_confidence_are_reported_separately(self):
        c = clock()
        c.observe(est(0, conf=900, beat=0, tick=0, pconf=100), c.scope, 0, 0)         # strong tempo, weak phase
        v = c.evaluate(0, 0)
        self.assertEqual((v.tempo_conf_ppt, v.phase_conf_ppt, v.phase), (900, 100, 'none'))

    def test_9_freshness_is_the_age_of_the_latest_usable_report(self):
        c = clock()
        c.observe(est(8000), c.scope, 8000, 1000)
        self.assertEqual((c.evaluate(0, 1000).age_ms, c.evaluate(0, 1000).fresh), (0, True))
        v = c.evaluate(0, 3500)
        self.assertEqual((v.age_ms, v.fresh), (2500, False))

    def test_the_kinds_of_evidence_are_different_types_that_cannot_stand_in_for_each_other(self):
        c = clock()
        prior = TimingPrior('approved', SONG, PASSAGE, 120_000, 900, 'r', 'd', True, profile_digest='p')
        self.assertEqual(c.observe(prior, c.scope, 0, 0), 'MALFORMED')                  # a prior is not an observation
        with self.assertRaises(AttributeError):
            c.install_prior(est(0), 0)                                                  # an observation is not a prior


class StateMachineTests(unittest.TestCase):
    def test_a_cue_without_timing_is_not_required(self):
        self.assertEqual(clock(required=False).evaluate(0, 0).state, S.NOT_REQUIRED)

    def test_acquiring_until_reliable_evidence_then_tracking(self):
        c = clock()
        self.assertEqual(c.evaluate(0, 0).state, S.ACQUIRING)
        c.observe(est(0), c.scope, 0, 0)
        self.assertEqual(c.evaluate(0, 0).state, S.TRACKING)

    def test_low_confidence_evidence_does_not_establish_tracking(self):
        c = clock()
        c.observe(est(0, conf=300), c.scope, 0, 0)
        self.assertEqual(c.evaluate(0, 0).state, S.ACQUIRING)

    def test_using_timing_prior_then_tracking_when_live_evidence_is_reliable(self):
        c = clock()
        c.install_prior(TimingPrior('approved', SONG, PASSAGE, 120_000, 900, 'r', 'd', True, profile_digest='p'), 0)
        self.assertEqual(c.evaluate(0, 0).state, S.USING_PRIOR)
        c.observe(est(800), c.scope, 800, 100)
        self.assertEqual(c.evaluate(0, 100).state, S.TRACKING)

    def test_a_prior_alone_cannot_serve_beyond_its_bounded_hold(self):
        c = clock()
        c.install_prior(TimingPrior('approved', SONG, PASSAGE, 120_000, 900, 'r', 'd', True, profile_digest='p'), 0)
        self.assertEqual(c.evaluate(0, 4000).state, S.USING_PRIOR)
        self.assertEqual(c.evaluate(0, 4001).state, S.REFERENCE_LOST)        # never an indefinite fixed tempo

    def test_tracking_goes_low_confidence_when_stale_then_lost_then_recovers_gradually(self):
        c = clock()
        c.observe(est(0), c.scope, 0, 0)
        self.assertEqual(c.evaluate(0, 2000).state, S.TRACKING)
        self.assertEqual(c.evaluate(0, 2001).state, S.LOW_CONFIDENCE)         # stale: not tracking evidence
        self.assertEqual(c.evaluate(0, 6001).state, S.REFERENCE_LOST)
        c.observe(est(56000), c.scope, 56000, 7000)
        self.assertEqual(c.evaluate(0, 7000).state, S.RECOVERING)             # evidence returned: gradual, not an instant return
        c.observe(est(56800), c.scope, 56800, 7100)
        self.assertEqual(c.evaluate(0, 7100).state, S.RECOVERING)
        c.observe(est(57600), c.scope, 57600, 7200)
        self.assertEqual(c.evaluate(0, 7200).state, S.TRACKING)               # after recover_updates (3) reliable reports

    def test_low_confidence_is_held_only_for_the_bounded_time(self):
        c = clock()
        c.observe(est(0), c.scope, 0, 0)
        c.observe(est(4000, sig=Signal.CLIPPING), c.scope, 4000, 500)
        self.assertEqual(c.evaluate(0, 500).state, S.LOW_CONFIDENCE)
        self.assertEqual(c.evaluate(0, 3499).state, S.LOW_CONFIDENCE)
        self.assertEqual(c.evaluate(0, 3500).state, S.REFERENCE_LOST)

    def test_recovery_that_degrades_again_returns_to_low_confidence_not_tracking(self):
        c = clock()
        c.observe(est(0), c.scope, 0, 0)
        c.observe(est(800, sig=Signal.CLIPPING), c.scope, 800, 100)
        c.observe(est(1600), c.scope, 1600, 200)
        self.assertEqual(c.evaluate(0, 200).state, S.RECOVERING)
        c.observe(est(2400, sig=Signal.CLIPPING), c.scope, 2400, 300)
        self.assertEqual(c.evaluate(0, 300).state, S.LOW_CONFIDENCE)

    def test_the_deadline_is_exact_so_a_driver_needs_no_polling(self):
        c = clock()
        c.observe(est(0), c.scope, 0, 0)
        self.assertEqual(c.next_deadline(0), 2001)
        c.evaluate(0, 2001)
        self.assertEqual(c.next_deadline(2001), 5001)                          # hold_ms after entering LOW_CONFIDENCE
        self.assertEqual(c.evaluate(0, 5001).state, S.REFERENCE_LOST)

    def test_the_clock_never_reports_fallback_or_not_ready_itself(self):
        c = clock()
        seen = set()
        for t, o in ((0, est(0)), (1000, est(0, sig=Signal.CLIPPING)), (5000, None), (9000, est(0))):
            if o is not None:
                c.observe(o, c.scope, 0, t)
            seen.add(c.evaluate(0, t).state)
        self.assertFalse(seen & {S.FALLBACK_ACTIVE, S.NOT_READY})


class EvidenceBehaviourTests(unittest.TestCase):
    def test_gradual_acceleration_is_followed_in_bounded_steps_without_snapping(self):
        c = clock()
        tempos = []
        for i in range(60):
            c.observe(est(i * 1000, 120_000 + i * 500), c.scope, i * 1000, i * 125)
            tempos.append(c.evaluate(i * 1000, i * 125).tempo_mbpm)
        steps = [b - a for a, b in zip(tempos, tempos[1:])]
        self.assertTrue(all(0 <= s <= POLICY.max_tempo_step_mbpm for s in steps))
        self.assertGreater(tempos[-1], tempos[0])

    def test_a_sudden_large_change_of_opinion_is_slewed_never_snapped(self):
        c = clock()
        c.observe(est(0, 100_000), c.scope, 0, 0)
        c.observe(est(800, 180_000), c.scope, 800, 100)
        self.assertEqual(c.evaluate(0, 100).tempo_mbpm, 102_000)

    def test_gradual_deceleration_is_followed(self):
        c = clock()
        c.observe(est(0, 160_000), c.scope, 0, 0)
        last = 160_000
        for i in range(1, 80):
            c.observe(est(i, 160_000 - i * 1000), c.scope, i, i * 10)
            t = c.evaluate(i, i * 10).tempo_mbpm
            self.assertLessEqual(last - t, POLICY.max_tempo_step_mbpm)
            last = t
        self.assertLess(last, 160_000)

    def test_a_slow_tempo_inside_the_policy_range_is_tracked_and_one_below_it_is_not_evidence(self):
        c = clock()
        c.observe(est(0, 62_000), c.scope, 0, 0)
        self.assertEqual(c.evaluate(0, 0).state, S.TRACKING)
        c2 = clock()
        c2.observe(est(0, 40_000), c2.scope, 0, 0)
        self.assertEqual(c2.evaluate(0, 0).state, S.ACQUIRING)

    def test_half_time_and_double_time_are_ambiguity_never_silently_resolved(self):
        c = clock()
        c.observe(est(0, 120_000), c.scope, 0, 0)
        for amb, t in ((Ambiguity.HALF_TIME, 100), (Ambiguity.DOUBLE_TIME, 200)):
            c.observe(est((t) * 8, 60_000 if amb is Ambiguity.HALF_TIME else 240_000, amb=amb), c.scope, (t) * 8, t)
            v = c.evaluate(0, t)
            self.assertEqual((v.state, v.tempo_mbpm, v.ambiguity, v.reason), (S.LOW_CONFIDENCE, 120_000, amb, 'ambiguity'))

    def test_ambiguity_resolved_by_unambiguous_evidence_recovers_gradually(self):
        c = clock()
        c.observe(est(0, 120_000), c.scope, 0, 0)
        c.observe(est(800, 60_000, amb=Ambiguity.HALF_TIME), c.scope, 800, 100)
        for t in (200, 300, 400):
            c.observe(est((t) * 8, 120_000), c.scope, (t) * 8, t)
        self.assertEqual(c.evaluate(0, 400).state, S.TRACKING)

    def test_sparse_evidence_reduces_confidence_it_does_not_invent_a_pulse(self):
        c = clock()
        c.observe(est(0), c.scope, 0, 0)
        v = c.evaluate(0, 4000)                                     # one report 4 s ago, nothing since
        self.assertEqual((v.state, v.tempo_mbpm, v.fresh), (S.LOW_CONFIDENCE, 120_000, False))
        self.assertEqual(len(c.pulses), 0)

    def test_silence_and_pauses_are_not_beats_and_degrade_then_recover(self):
        c = clock()
        c.observe(est(0), c.scope, 0, 0)
        c.observe(SignalReport(4000, Signal.ABSENT), c.scope, 4000, 500)
        v = c.evaluate(0, 500)
        self.assertEqual((v.state, v.reason), (S.LOW_CONFIDENCE, 'silence'))
        for t in (700, 800, 900):
            c.observe(est((t) * 8), c.scope, (t) * 8, t)
        self.assertEqual(c.evaluate(0, 900).state, S.TRACKING)

    def test_clipping_and_insufficient_level_are_unreliable_reference(self):
        for sig in (Signal.CLIPPING, Signal.INSUFFICIENT_LEVEL):
            c = clock()
            c.observe(est(0), c.scope, 0, 0)
            c.observe(est(800, sig=sig), c.scope, 800, 100)
            self.assertEqual(c.evaluate(0, 100).reason, 'unreliable')

    def test_irregular_out_of_order_observations_are_refused_and_the_findings_are_bounded(self):
        c = clock()
        c.observe(est(5000), c.scope, 5000, 600)
        for i in range(500):
            self.assertEqual(c.observe(est(4000), c.scope, 5000 + i, 700), 'OUT_OF_ORDER')
        self.assertLessEqual(len(c.findings), 32)

    def test_malformed_evidence_is_refused_not_coerced(self):
        c = clock()
        for bad in (est(-1), est(0, 10), EstimateReport(0, 120_000, 5000), EstimateReport(True, 120_000, 900), object(),
                    EstimateReport(0, 120_000, 900, beat_capture_frame=500, beat_tick=0, phase_conf_ppt=900)):      # a beat is never heard AFTER its report
            self.assertEqual(clock().observe(bad, 0, 0, 0), 'MALFORMED')

    def test_prior_disagreement_is_flagged_live_leads_and_the_prior_is_never_rewritten(self):
        prior = TimingPrior('approved', SONG, PASSAGE, 100_000, 900, 'r', 'd', True, profile_digest='p')
        c = clock()
        c.install_prior(prior, 0)
        before = dataclasses.asdict(prior)
        for i in range(40):
            c.observe(est(i, 140_000), c.scope, i, i * 10)
        v = c.evaluate(40, 400)
        self.assertTrue(v.profile_disagreement)
        self.assertGreater(v.tempo_mbpm, 100_000)                      # live evidence leads, in bounded steps
        self.assertEqual(dataclasses.asdict(prior), before)             # the knowledge is frozen: it cannot be rewritten
        with self.assertRaises(dataclasses.FrozenInstanceError):
            prior.tempo_mbpm = 1


class PhaseTests(unittest.TestCase):
    def test_measured_phase_pins_the_beat_map_and_places_future_beats(self):
        c = clock()
        c.observe(est(8000, beat=8000, tick=960), c.scope, 8000, 1000)
        v = c.evaluate(8000, 1000)
        self.assertEqual((v.phase, v.map.frame_of(1920), v.map.frame_of(0)), ('measured', 12000, 4000))

    def test_tempo_without_reliable_phase_leaves_no_map(self):
        c = clock()
        c.observe(est(0, beat=0, tick=0, pconf=100), c.scope, 0, 0)
        self.assertIsNone(c.evaluate(0, 0).map)

    def test_phase_is_corrected_in_small_bounded_steps(self):
        c = clock()
        c.observe(est(0, beat=0, tick=0), c.scope, 0, 0)
        shifts = []
        for i in range(1, 30):
            f = i * 4000 + 1200                                                         # the band is consistently 1200 frames late
            c.observe(est(f, beat=f, tick=i * 960), c.scope, f, f // 8)
            c.evaluate(f, f // 8)
            shifts.extend(r.shift_frames for r in c.take_revisions())
        self.assertTrue(shifts and all(abs(s) <= POLICY.max_phase_step_frames for s in shifts))
        self.assertAlmostEqual(c.evaluate(29 * 4000 + 1200, 29 * 500 + 150).map.frame_of(29 * 960 + 960) - (30 * 4000), 1200, delta=POLICY.max_phase_step_frames)

    def test_a_phase_far_from_the_map_is_not_chased_and_not_snapped(self):
        c = clock()
        c.observe(est(0, beat=0, tick=0), c.scope, 0, 0)
        m0 = c.evaluate(0, 0).map
        c.observe(est(7500, beat=7500, tick=960), c.scope, 7500, 937)
        v = c.evaluate(7500, 937)
        self.assertTrue(v.phase_disagreement)
        self.assertEqual(v.map.frame_of(960), m0.frame_of(960))
        self.assertEqual(v.phase_error_frames, 3500)

    def test_an_unknown_clock_relationship_never_establishes_phase_but_tempo_continues(self):
        c = clock(ClockRelationship('unknown'))
        c.observe(est(0, beat=0, tick=0), c.scope, 0, 0)
        v = c.evaluate(0, 0)
        self.assertEqual((v.phase, v.map, v.phase_trusted, v.tempo_mbpm, v.state), ('untrusted', None, False, 120_000, S.TRACKING))
        self.assertIn('PHASE_MAPPING_UNTRUSTED', [f[0] for f in c.findings])

    def test_variable_latency_is_a_finding_and_makes_the_mapping_untrusted(self):
        c = clock(ClockRelationship('single_clock', latency_variable=True))
        self.assertFalse(c.evaluate(0, 0).phase_trusted)
        self.assertIn('LATENCY_VARIABLE', [f[0] for f in c.findings])

    def test_two_unsynchronised_devices_are_trusted_only_with_measured_bounded_drift(self):
        self.assertTrue(ClockRelationship('unsynchronised', drift_ppm=30).phase_trusted(POLICY))
        self.assertFalse(ClockRelationship('unsynchronised', drift_ppm=51).phase_trusted(POLICY))
        self.assertFalse(ClockRelationship('unsynchronised').phase_trusted(POLICY))

    def test_observations_are_placed_through_the_declared_latencies_on_the_capture_counter(self):
        rel = ClockRelationship('single_clock', offset_frames=1000, capture_latency_frames=40, output_latency_frames=60)
        c = clock(rel)
        c.observe(est(9000, beat=9000, tick=960), c.scope, 8000, 1000)                  # arrives when the capture counter reads 9000 (offset 1000)
        self.assertEqual(c.evaluate(0, 1000).map.frame_of(960), 9000 - 1000 - 40 - 60)
        self.assertEqual(rel.to_playback(9000), 7900)


class FencingAndBoundsTests(unittest.TestCase):
    def test_invalidation_drops_all_volatile_state_and_fences_old_evidence(self):
        c = clock()
        c.observe(est(0, beat=0, tick=0), c.scope, 0, 0)
        old = c.scope
        c.declare_anchor(0, 0)
        c.invalidate(5)
        v = c.evaluate(0, 5)
        self.assertEqual((v.tempo_mbpm, v.map, v.state, v.anchor_declared, v.live_ever), (None, None, S.ACQUIRING, False, False))
        self.assertEqual(c.observe(est(48), old, 48, 6), 'STALE_SCOPE')

    def test_suspension_refuses_evidence_and_freshness_decays_on_its_own(self):
        c = clock()
        c.observe(est(0), c.scope, 0, 0)
        c.suspend(True)
        self.assertEqual(c.observe(est(1), c.scope, 0, 100), 'OBSERVATION_SUSPENDED')
        self.assertEqual(c.evaluate(0, 2500).state, S.LOW_CONFIDENCE)

    def test_memory_is_bounded_over_a_very_long_run(self):
        c = clock()
        for i in range(200_000):
            f = i * 4000
            c.observe(est(f, 120_000 + (i % 5) * 100, beat=f, tick=(i * 960) % 10 ** 9), c.scope, f, f // 8)
            c.observe(PulseObservation(f), c.scope, f, f // 8)
            c.evaluate(f, f // 8)
            c.take_revisions()
        self.assertLessEqual(len(c.pulses), PULSE_HISTORY)
        self.assertLessEqual(len(c.map.segments), 16)
        self.assertLessEqual(len(c.findings), 32)
        self.assertLessEqual(len(c.revisions), 8)

    def test_no_default_policy_exists(self):
        with self.assertRaises(ValueError):
            MusicalClock(None, RATE, SINGLE_CLOCK)
        with self.assertRaises(ValueError):
            MusicalClock(POLICY, RATE, None)
        with self.assertRaises(ValueError):
            MusicalClock(dataclasses.replace(POLICY, origin='default'), RATE, SINGLE_CLOCK)


class PriorEligibilityTests(unittest.TestCase):
    """A prior is derived from, and re-checked against, the EXISTING verification contracts: a matching label proves nothing."""
    V = verified()

    def approved(self, **kw):
        return dataclasses.replace(prior_from_approved(self.V, 'p1'), **kw)

    def refusal(self, prior, mode=TimingMode.PERFORMANCE, ver=V, song=SONG, passage='p1', policy=POLICY, cue='c1'):
        return prior_refusal(prior, mode=mode, song_id=song, passage_key=passage, verified=ver, policy=policy, cue_id=cue)

    def test_an_approved_prior_derived_from_a_verified_pin_is_eligible_in_performance(self):
        p = self.approved()
        self.assertEqual((p.tempo_mbpm, p.pulse_confidence_ppt), (120_000, 800))           # read from the verified approved profile
        self.assertEqual((p.revision_id, p.revision_digest, p.profile_digest),
                         (self.V.pin.revision_id, self.V.meaning.revision_digest, self.V.meaning.profile_digest))
        self.assertIsNone(self.refusal(p))

    def test_a_prior_cannot_be_made_from_anything_but_a_verification_result(self):
        for bad in (T.profile(), None, self.V.pin, object()):
            with self.assertRaises(ValueError):
                prior_from_approved(bad, 'p1')

    def test_in_performance_an_approved_prior_must_be_pinned_and_match_the_pin(self):
        self.assertEqual(self.refusal(self.approved(), ver=None), 'PRIOR_NOT_PINNED')
        self.assertEqual(self.refusal(self.approved(), ver=self.V.meaning), 'PRIOR_NOT_PINNED')       # approved but unpublished: never a performance
        self.assertEqual(self.refusal(self.approved(revision_id=T.OTHER_REVISION_ID)), 'PRIOR_REVISION_MISMATCH')
        self.assertEqual(self.refusal(self.approved(revision_digest=T.sha(10))), 'PRIOR_REVISION_MISMATCH')
        self.assertEqual(self.refusal(self.approved(profile_digest=T.sha(10))), 'PRIOR_REVISION_MISMATCH')

    def test_a_matching_label_with_different_profile_content_is_refused(self):
        """F04B: two distinct profile objects under ONE pin label. The prior's numbers must be those of the verified profile."""
        other = verified(tempo=140_000)                                   # same song, same revision label, different profile content
        self.assertEqual(other.pin.revision_id, self.V.pin.revision_id)
        self.assertNotEqual(other.meaning.profile_digest, self.V.meaning.profile_digest)
        forged = self.approved(tempo_mbpm=140_000)                       # the content of `other`, labelled with this pin
        self.assertEqual(self.refusal(forged), 'PRIOR_CONTENT_MISMATCH')
        self.assertEqual(self.refusal(self.approved(pulse_confidence_ppt=900)), 'PRIOR_CONTENT_MISMATCH')
        self.assertEqual(self.refusal(prior_from_approved(other, 'p1')), 'PRIOR_REVISION_MISMATCH')   # honest prior, wrong verification
        self.assertIsNone(self.refusal(prior_from_approved(other, 'p1'), ver=other))

    def test_a_prior_of_another_song_or_passage_is_never_used(self):
        self.assertEqual(self.refusal(self.approved(), song='other'), 'PRIOR_WRONG_SONG')
        self.assertEqual(self.refusal(self.approved(), passage='p2'), 'PRIOR_WRONG_PASSAGE')

    def test_an_unapproved_candidate_never_influences_performance(self):
        cand = prior_from_candidate(T.candidate(), 'p1', SONG, selected=True)
        self.assertEqual(self.refusal(cand, ver=SelectedCandidate(SONG, T.candidate())), 'PRIOR_CANDIDATE_FORBIDDEN')
        self.assertEqual(self.refusal(cand, mode=TimingMode.PERFORMANCE), 'PRIOR_CANDIDATE_FORBIDDEN')

    def test_a_selected_candidate_is_eligible_in_rehearsal_only_and_only_when_explicitly_selected(self):
        sel = prior_from_candidate(T.candidate(), 'p1', SONG, selected=True)
        unsel = prior_from_candidate(T.candidate(), 'p1', SONG, selected=False)
        chosen = SelectedCandidate(SONG, T.candidate())
        self.assertIsNone(self.refusal(sel, mode=TimingMode.REHEARSAL, ver=chosen))
        self.assertEqual(self.refusal(unsel, mode=TimingMode.REHEARSAL, ver=chosen), 'PRIOR_NOT_SELECTED')
        self.assertEqual(self.refusal(sel, mode=TimingMode.REHEARSAL, ver=None), 'PRIOR_NOT_SELECTED')     # a flag is a claim, not a selection

    def test_an_approved_unpublished_revision_may_serve_a_rehearsal_only_when_verified(self):
        p = prior_from_approved(self.V.meaning, 'p1', song_id=SONG)
        bound = approved_context(T.library(), 'alpha', 'r1', self.V.meaning)                      # the approved meaning bound to its actual song revision
        self.assertIsNone(self.refusal(p, mode=TimingMode.REHEARSAL, ver=bound))
        self.assertEqual(self.refusal(p, mode=TimingMode.REHEARSAL, ver=self.V.meaning), 'PRIOR_SONG_UNVERIFIED')   # a bare meaning names no song
        self.assertEqual(self.refusal(p, mode=TimingMode.REHEARSAL, ver=None), 'PRIOR_UNVERIFIED')

    def test_a_candidate_is_held_to_the_same_bounds_as_an_approved_prior(self):
        for field, value, code in (('pulse_confidence_ppt', 100, 'PRIOR_LOW_CONFIDENCE'), ('age_days', 9999, 'PRIOR_STALE'),
                                   ('provenance_known', False, 'PRIOR_PROVENANCE_UNKNOWN'), ('tempo_mbpm', None, 'PRIOR_ABSENT')):
            cand = dataclasses.replace(prior_from_candidate(T.candidate(), 'p1', SONG, selected=True), **{field: value})
            app = self.approved(**{field: value})
            want = 'PRIOR_CONTENT_MISMATCH' if field == 'pulse_confidence_ppt' else code
            self.assertEqual(self.refusal(cand, mode=TimingMode.REHEARSAL, ver=SelectedCandidate(SONG, T.candidate())), want, field)
            self.assertEqual(self.refusal(app), code if field != 'pulse_confidence_ppt' else 'PRIOR_CONTENT_MISMATCH', field)
        cand = dataclasses.replace(prior_from_candidate(T.candidate(), 'p1', SONG, selected=True), tempo_mbpm=30_000)
        self.assertEqual(self.refusal(cand, mode=TimingMode.REHEARSAL, ver=SelectedCandidate(SONG, T.candidate())), 'PRIOR_CONTENT_MISMATCH')
        slow = T.candidate(passages=tuple(T.passage(i, opening=TD.OpeningPrior(30_000, 800), tempo=TD.TempoRange(30_000, 30_000, 31_000)) if i == 1
                                          else T.passage(i) for i in range(3)))              # the SELECTED document itself holds the out-of-range tempo
        self.assertEqual(self.refusal(prior_from_candidate(slow, 'p1', SONG, selected=True), mode=TimingMode.REHEARSAL,
                                      ver=SelectedCandidate(SONG, slow)), 'PRIOR_OUT_OF_RANGE')

    def test_creative_mode_has_no_timing_prior_at_all(self):
        self.assertEqual(self.refusal(self.approved(), mode=TimingMode.CREATIVE), 'PRIOR_MODE_FORBIDDEN')

    def test_a_malformed_prior_is_refused(self):
        self.assertEqual(self.refusal(object()), 'PRIOR_MALFORMED')
        self.assertEqual(self.refusal(self.approved(source='invented')), 'PRIOR_MALFORMED')


if __name__ == '__main__':
    unittest.main()
