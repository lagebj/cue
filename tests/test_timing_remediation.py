"""PR 42 review remediation F01 to F08: integrated regressions of the contract defects an independent review reproduced. Each class names
the finding; every test drives the REAL admission, clock, runtime, scheduler and lifecycle (never only a decision table). SIMULATED
evidence and synthetic fixture policies only."""
import dataclasses
import math
import unittest
from unittest import mock

from cue.domain.model import DomainError, Termination
from cue.schedule import plan as P
from cue.schedule.beatmap import BeatMap
from cue.schedule.clock import ClockRelationship, TimingState as S, prior_from_approved, prior_from_candidate, SelectedCandidate
from cue.schedule.context import Invalidation, TimingContexts
from cue.schedule.devices import Purpose
from cue.schedule.sim import AuthoredPreview, Faults, SimulatedSession
from cue.schedule.timed import admit_timing
from cue.state import State
from tests import timingrig as TR
from tests.schedrig import domain_assets, ready
from tests.test_timing_layers import GO_MONO, OFF, REL, VERIFIED, band, go, pre_go_ctx, prior, starts, states_of
from tests.v5trig import *
from tests.v5trig import verified


def preview(items, environment=None, **kw):
    plan, data = timed_plan(items, **kw)
    return AuthoredPreview(plan, data, PROFILE8K['card4'], ready('card4'), domain_assets(plan), timing_env=environment), plan


def snapshot(ctx):
    c = ctx.clock
    return (ctx.song_id, ctx.armed, ctx.cue_id, ctx.armed_cue, ctx.passage_key, ctx.generation, frozenset(ctx.executed), ctx.invalidations,
            ctx.last_reason, ctx.mode, c.scope, c.tempo, c.tempo_source, c.prior, c.anchor, c.phase, c.map, tuple(c.pulses),
            tuple(c.findings), tuple(c.revisions), tuple(sorted((k.__name__, v) for k, v in c.last_capture.items())), c.phase_good)


# ---- F01 ------------------------------------------------------------------------------------------------------------------------
class F01AuthoritativeTimingAdmissionTests(unittest.TestCase):
    def essential_beat(self, **kw):
        return adaptive('b1', B_, entries=EntryGrid(0, 1920, 50), kind=FallbackKind.NONE, **kw)

    def test_a_preview_of_an_essential_beat_layer_without_a_timing_environment_is_refused_before_any_sound(self):
        """Before: admitted and started as free-running (no environment, no evidence, no fallback). After: a controlled refusal."""
        pv, plan = preview([self.essential_beat()])
        adm = pv.play()
        self.assertFalse(adm.ok)
        self.assertEqual(adm.codes, ('NO_TIMING_ENVIRONMENT',))
        self.assertIsNone(pv.session)
        self.assertEqual(pv.log, [])

    def test_a_preview_applies_the_same_prerequisites_as_a_performance(self):
        for environment, code in ((env(capability_available=False), 'TIMING_CAPABILITY_UNAVAILABLE'),
                                  (env(mode=TimingMode.CREATIVE), 'MODE_NOT_PERMITTED'),
                                  (env(requested=frozenset({Workload.STORAGE})), 'WORKLOAD_UNSUPPORTED'),
                                  (env(), 'NOT_READY')):             # an essential beat layer with no evidence, no wait and no strategy
            pv, plan = preview([self.essential_beat()], environment)
            adm = pv.play()
            self.assertFalse(adm.ok, code)
            self.assertIn(code, adm.codes)
            self.assertIsNone(pv.session)

    def test_an_explicitly_authored_fallback_is_distinguishable_from_bypassing_timing(self):
        authored = adaptive('b1', B_, entries=EntryGrid(0, 1920, 50), kind=FallbackKind.AUTHORED_RATE)
        pv, plan = preview([authored], env())
        self.assertTrue(pv.play().ok)
        self.assertEqual(pv.timing_admission.openings, (('b1', 'authored_rate', 'tempo_without_phase'),))      # the contract's decision, on the record
        self.assertIsNotNone(pv.session.timing)
        self.assertEqual(pv.session.timing.layer_states(), {'b1': 'fallback'})
        self.assertIn('layer_timing', [e.kind for e in pv.log])

    def test_a_preview_never_uses_or_changes_a_caller_owned_timing_context(self):
        ctx = pre_go_ctx()
        before = snapshot(ctx)
        pv, plan = preview([adaptive('p1', P_)], env(relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO))
        adm = pv.play()
        self.assertEqual(adm.codes, ('PREVIEW_CONTEXT_FORBIDDEN',))
        self.assertEqual(snapshot(ctx), before)

    def test_ordinary_free_running_previews_are_unchanged(self):
        pv, plan = preview([free('f1', repeat=P.UntilStop())])
        self.assertTrue(pv.play().ok)
        self.assertIsNone(pv.session.timing)
        self.assertEqual([e.kind for e in pv.log], ['layer_start'])
        pv, plan = preview([free('f1', repeat=P.UntilStop())], env())             # an unneeded environment is not applied to a free cue
        self.assertTrue(pv.play().ok)
        self.assertIsNone(pv.session.timing)

    def test_standalone_session_construction_cannot_run_adaptive_material_as_free_running(self):
        plan, data = timed_plan([adaptive('p1', P_)])
        route = {'A': (1, 2), 'B': (3, 4)}
        adm_session = lambda **kw: SimulatedSession(plan, data, route, 0, None, None, domain_assets=domain_assets(plan), **kw)
        with self.assertRaises(DomainError) as e:
            adm_session()
        self.assertIn('TIMING_NOT_ADMITTED', [v.code for v in e.exception.violations] if hasattr(e.exception, 'violations') else [str(e.exception)])
        other_plan, _ = timed_plan([adaptive('p1', P_)], cue_id='c9')          # a runtime admitted for ANOTHER plan is not an admission
        _, rt = admit_timing(other_plan, env(), Purpose.SIMULATION)
        with self.assertRaises(DomainError):
            adm_session(timing=rt)
        free_plan, fdata = timed_plan([free('f1')])
        with self.assertRaises(DomainError):                                     # and a free cue has no timing runtime to attach
            SimulatedSession(free_plan, fdata, route, 0, None, None, domain_assets=domain_assets(free_plan), timing=rt)

    def test_an_admitted_runtime_serves_exactly_one_session(self):
        plan, data = timed_plan([adaptive('p1', P_)])
        _, rt = admit_timing(plan, env(), Purpose.SIMULATION)
        route = {'A': (1, 2), 'B': (3, 4)}
        SimulatedSession(plan, data, route, 0, None, None, domain_assets=domain_assets(plan), timing=rt)
        with self.assertRaises(DomainError):
            SimulatedSession(plan, data, route, 0, None, None, domain_assets=domain_assets(plan), timing=rt)


# ---- F02 ------------------------------------------------------------------------------------------------------------------------
class F02IndependentPhaseReliabilityTests(unittest.TestCase):
    def clock(self):
        return MusicalClock(POLICY, RATE, SINGLE_CLOCK)

    def feed(self, c, items):
        for f, o in items:
            r = c.observe(o, c.scope, f, f * 1000 // RATE)
            self.assertEqual(r, 'accepted', (f, r))

    def test_a_tempo_only_report_never_refreshes_phase_evidence(self):
        """Before: one valid phase observation followed by tempo-only reports left phase_usable() true for ever."""
        c = self.clock()
        self.feed(c, steady(0, 2000, 2000))                                   # one report WITH measured phase
        self.assertEqual(c.evaluate(0, 0).phase, 'measured')
        self.feed(c, [(f, est(f, BPM120)) for f in range(2000, 60000, 2000)])   # tempo-only reports, zero phase confidence, for 7 seconds
        v = c.evaluate(58000, 58000 * 1000 // RATE)
        self.assertTrue(v.fresh and v.state is S.TRACKING)                       # the TEMPO is current ...
        self.assertEqual(v.phase, 'historical')                                  # ... the phase is history, not proof of the present
        self.assertGreater(v.phase_age_ms, POLICY.stale_ms)
        self.assertFalse(D.phase_usable(v, True))
        self.assertIsNotNone(v.map)                                              # the geometry is retained as information only

    def test_phase_goes_historical_exactly_when_its_own_freshness_ends(self):
        c = self.clock()
        self.feed(c, steady(0, 2000, 2000))
        self.assertEqual(c.evaluate(0, POLICY.stale_ms).phase, 'measured')
        self.assertEqual(c.evaluate(0, POLICY.stale_ms + 1).phase, 'historical')
        self.assertEqual(c.next_deadline(0), POLICY.stale_ms + 1)                # a driver is woken at the instant it changes

    def test_a_phase_confidence_reduction_is_unreliable_phase_at_once(self):
        c = self.clock()
        self.feed(c, steady(0, 2000, 2000))
        self.feed(c, [(2000, est(2000, BPM120, 900, beat=2000, tick=0, pconf=100))])        # the tracker says: the phase is NOT reliable
        v = c.evaluate(2000, 250)
        self.assertEqual(v.phase, 'historical')
        self.assertEqual((v.state, v.tempo_source), (S.TRACKING, 'live'))
        self.feed(c, [(4000, est(4000, BPM120, 900, beat=4000, tick=960, pconf=900))])      # reliable again: current again (re-established)
        self.assertEqual(c.evaluate(4000, 500).phase, 'measured')

    def test_phase_reacquisition_after_loss_builds_a_new_map_not_a_chase_of_the_old_one(self):
        c = self.clock()
        self.feed(c, steady(0, 2000, 2000))
        self.feed(c, [(f, est(f, BPM120)) for f in range(2000, 40000, 2000)])
        self.assertEqual(c.evaluate(38000, 4750).phase, 'historical')
        cf = 40000 + 1700                                                         # the band's beats are now 1700 frames off the stale map
        self.feed(c, [(cf, est(cf, BPM120, 900, beat=cf, tick=17 * 960, pconf=900))])
        v = c.evaluate(cf, cf * 1000 // RATE)
        self.assertEqual((v.phase, v.phase_disagreement), ('measured', False))
        self.assertEqual(v.map.frame_of(17 * 960), cf)
        self.assertTrue(any(r.reanchor for r in c.take_revisions()))

    def test_integrated_a_started_beat_layer_leaves_beat_synchronisation_when_phase_stops_being_current_while_tempo_stays_reliable(self):
        ctx = pre_go_ctx()
        ev = band(0, 4000, 2000) + [(f, est(f + OFF, BPM120)) for f in range(4000, 80000, 2000)]       # phase ends at 2000; tempo continues
        items = [free('f1', repeat=P.UntilStop(), bus='A'), adaptive('p1', P_), adaptive('b1', B_, entries=EntryGrid(0, 1920, 50))]
        pb, eng, r = go(items, ev, 40000, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO)
        st = pb.session.timing.layer_states()
        self.assertEqual((st['p1'], st['b1']), ('following', 'fallback'))        # the pulse layer needs tempo only; the beat layer needs phase
        fb = next(f for f, d in states_of(pb, 'b1') if d.startswith('fallback'))
        self.assertEqual(states_of(pb, 'b1')[-1][1], 'fallback:tempo_without_phase')
        last_phase_mono = GO_MONO                                                  # the last NEW beat arrived with the report at frame 0; the repeat at 2000 is not new evidence
        self.assertEqual(fb, -(-(last_phase_mono + POLICY.stale_ms + 1 - GO_MONO) * RATE // 1000))
        self.assertEqual(eng.state, State.PLAYING)

    def test_recovery_never_starts_previously_omitted_material(self):
        ctx = pre_go_ctx()
        lost = band(0, 4000, 2000) + [(f, est(f + OFF, BPM120)) for f in range(4000, 40000, 2000)] + band(60000, 120000, 2000)
        omit = adaptive('b1', B_, importance=Importance.OPTIONAL, kind=FallbackKind.OMIT, entries=EntryGrid(0, 1920, 200))
        pb, eng, r = go([free('f1', repeat=P.UntilStop(), bus='A'), omit], lost, 110000, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO)
        self.assertEqual(pb.session.timing.layer_states()['b1'], 'omitted')
        self.assertEqual([e.frame for e in pb.log if e.kind == 'layer_start' and e.layer_id == 'b1'], [0])      # it started once, never again
        self.assertEqual([e for e in pb.log if e.kind == 'layer_start' and e.frame > 0], [])

    def test_an_unknown_phase_relationship_refuses_phase_but_not_tempo(self):
        c = MusicalClock(POLICY, RATE, ClockRelationship('unknown'))
        self.feed(c, steady(0, 20000, 2000))
        v = c.evaluate(18000, 2250)
        self.assertEqual((v.tempo_mbpm, v.state, v.phase, v.phase_trusted), (BPM120, S.TRACKING, 'untrusted', False))
        self.assertFalse(D.phase_usable(v, True))

    # -- observation validation, same boundary ---------------------------------------------------------------------------------
    def test_a_duplicate_report_manufactures_no_freshness_and_no_second_correction(self):
        c = self.clock()
        self.feed(c, [(2000, est(2000, BPM120))])
        age = c.evaluate(2000, 250 + 2000).age_ms
        self.assertEqual(c.observe(est(2000, BPM120), c.scope, 2000 + 16000, 250 + 2000), 'DUPLICATE')       # the same capture, re-delivered later
        self.assertEqual(c.evaluate(18000, 250 + 2000).age_ms, age)
        self.assertEqual(c.evaluate(18000, 250 + 2000).state, S.TRACKING if age <= POLICY.stale_ms else S.LOW_CONFIDENCE)

    def test_a_delayed_report_is_never_fresh(self):
        c = self.clock()
        self.assertEqual(c.observe(est(0, BPM120), c.scope, 40000, 5000), 'DELAYED')       # captured 5 s before it arrived
        self.assertIsNone(c.evaluate(40000, 5000).tempo_mbpm)
        self.assertEqual(c.evaluate(40000, 5000).state, S.ACQUIRING)

    def test_a_report_from_the_future_is_refused(self):
        c = self.clock()
        self.assertEqual(c.observe(est(9000, BPM120), c.scope, 1000, 125), 'FUTURE_CAPTURE')
        self.assertIsNone(c.evaluate(1000, 125).tempo_mbpm)

    def test_a_flood_of_reports_cannot_correct_faster_than_the_authorised_rate(self):
        c = self.clock()
        self.feed(c, steady(0, 2000, 2000))
        revisions = 0
        for i in range(1, 400):                                                   # a report every 10 capture frames, each 900 frames late
            f = 2000 + i * 10
            self.assertEqual(c.observe(est(f, BPM120 + 40_000, 900, beat=f - 900 + 0, tick=0), c.scope, f, f * 1000 // RATE), 'accepted')
            revisions += len(c.take_revisions())
        span = 400 * 10
        self.assertLessEqual(revisions, span // POLICY.min_correction_interval_frames + 1)
        self.assertGreater(len([1 for code, _ in c.findings if code == 'CORRECTION_RATE_LIMITED']), 0)

    def test_the_declared_drift_is_honoured_by_the_mapping_not_ignored(self):
        rel = ClockRelationship('unsynchronised', offset_frames=1000, drift_ppm=40)
        self.assertEqual(rel.to_playback(1000), 0)
        self.assertEqual(rel.to_playback(1000 + 8_000_000), 8_000_000 * 1_000_000 // 1_000_040)
        self.assertNotEqual(rel.to_playback(1000 + 8_000_000), 8_000_000)
        self.assertEqual(rel.capture_at(1_000_000), 1000 + 1_000_000 * 1_000_040 // 1_000_000)
        self.assertTrue(rel.phase_trusted(POLICY))
        self.assertFalse(ClockRelationship('unsynchronised', drift_ppm=51).phase_trusted(POLICY))


from cue.schedule import degrade as D  # noqa: E402
from cue.schedule.clock import MusicalClock  # noqa: E402


# ---- F03 ------------------------------------------------------------------------------------------------------------------------
class F03PerLayerAnchorAuthorisationTests(unittest.TestCase):
    def layers(self, **bkw):
        a = adaptive('b1', B_, entries=EntryGrid(0, 1920, 100), anchor=ProvisionalAnchor(0, 24000, 600), opening=Opening(prior_allowed=True), bus='A')
        b = adaptive('b2', B_, importance=Importance.OPTIONAL, kind=FallbackKind.OMIT, entries=EntryGrid(0, 1920, 100),
                     opening=Opening(prior_allowed=True), bus='B', **bkw)
        return [a, b, free('f1', repeat=P.UntilStop(), bus='A')]

    def run_(self, ev=(), total=3000, **kw):
        return go(self.layers(**kw), ev, total, prior=prior(), verified=VERIFIED)

    def test_only_the_layer_that_authorised_the_anchor_starts_from_it_and_admission_agrees_with_execution(self):
        """Before: admission reported START for the authorising layer and OMIT for the other; execution started BOTH."""
        pb, eng, r = self.run_()
        self.assertEqual(pb.last_timing_admission.openings, (('b1', 'start', None), ('b2', 'omit', 'tempo_without_phase')))
        self.assertEqual(starts(pb), {'b1': 0, 'f1': 0})
        self.assertEqual(pb.session.timing.layer_states(), {'b1': 'following', 'b2': 'omitted'})
        self.assertEqual(eng.state, State.PLAYING)

    def test_a_layer_without_an_anchor_does_not_borrow_it_later_either(self):
        pb, eng, r = self.run_(total=40000)
        self.assertNotIn('b2', starts(pb))
        self.assertEqual(pb.session.timing.layer_states()['b2'], 'omitted')

    def test_an_essential_layer_that_did_not_authorise_the_anchor_follows_its_own_authored_fallback(self):
        a = adaptive('b1', B_, entries=EntryGrid(0, 1920, 100), anchor=ProvisionalAnchor(0, 24000, 600), opening=Opening(prior_allowed=True), bus='A')
        b = adaptive('b2', B_, entries=EntryGrid(0, 1920, 100), opening=Opening(prior_allowed=True), bus='B', kind=FallbackKind.AUTHORED_RATE)
        pb, eng, r = go([a, b], (), 3000, prior=prior(), verified=VERIFIED)
        self.assertEqual(pb.last_timing_admission.openings, (('b1', 'start', None), ('b2', 'authored_rate', 'tempo_without_phase')))
        self.assertEqual(pb.session.timing.layer_states(), {'b1': 'following', 'b2': 'fallback'})

    def test_a_shared_timing_group_does_not_share_the_authorisation(self):
        a = adaptive('b1', B_, group='g', entries=EntryGrid(0, 1920, 100), anchor=ProvisionalAnchor(0, 24000, 600), opening=Opening(prior_allowed=True), bus='A')
        b = adaptive('b2', B_, group='g', importance=Importance.OPTIONAL, kind=FallbackKind.OMIT, entries=EntryGrid(0, 1920, 100),
                     opening=Opening(prior_allowed=True), bus='B')
        pb, eng, r = go([a, b], (), 3000, prior=prior(), verified=VERIFIED)
        self.assertEqual(pb.session.timing.layer_states(), {'b1': 'following', 'b2': 'omitted'})

    def test_reliable_measured_phase_satisfies_every_independently_eligible_layer(self):
        plain = adaptive('b2', B_, importance=Importance.OPTIONAL, kind=FallbackKind.OMIT, entries=EntryGrid(0, 1920, 100),
                         opening=Opening(wait_frames=30000), offset=30000, bus='B')
        anchored = adaptive('b1', B_, entries=EntryGrid(0, 1920, 100), anchor=ProvisionalAnchor(0, 24000, 600),
                            opening=Opening(wait_frames=30000), offset=30000, bus='A')
        pb, eng, r = go([anchored, plain], steady(6000, 100000, 2000), 20000)
        self.assertEqual(pb.session.timing.layer_states(), {'b1': 'following', 'b2': 'following'})
        self.assertGreaterEqual(starts(pb)['b2'], 6000)                           # entered at an authored future entry, after phase was measured
        self.assertGreaterEqual(starts(pb)['b1'], 6000)

    def test_each_layers_anchor_expires_and_disagrees_on_its_own_terms(self):
        short = adaptive('b1', B_, entries=EntryGrid(0, 1920, 100), anchor=ProvisionalAnchor(0, 8000, 600), opening=Opening(prior_allowed=True), bus='A')
        long_ = adaptive('b2', B_, entries=EntryGrid(0, 1920, 100), anchor=ProvisionalAnchor(0, 32000, 600), opening=Opening(prior_allowed=True), bus='B')
        pb, eng, r = go([short, long_], (), 20000, prior=prior(), verified=VERIFIED)
        st = pb.session.timing.layer_states()
        self.assertEqual((st['b1'], st['b2']), ('fallback', 'following'))
        self.assertEqual(next(f for f, d in states_of(pb, 'b1') if d.startswith('fallback')), 8000)


# ---- F04 ------------------------------------------------------------------------------------------------------------------------
class F04ContextAndProvenanceBindingTests(unittest.TestCase):
    def run_(self, ctx, **kw):
        kw.setdefault('relationship', REL)
        kw.setdefault('mono_at_go_ms', GO_MONO)
        items = [adaptive('p1', P_), free('f1', repeat=P.UntilStop(), bus='A')]
        return go(items, band(0, 20000, 2000), 0, contexts=ctx, **kw)

    def test_a_context_armed_for_another_song_with_a_trusted_relationship_is_not_accepted(self):
        """Before: accepted for a different song even when the environment declared an UNKNOWN relationship."""
        ctx = pre_go_ctx(song='beta')
        before = snapshot(ctx)
        pb, eng, r = self.run_(ctx)
        self.assertFalse(r.started)
        self.assertIn('CONTEXT_SONG_MISMATCH', r.admission.codes)
        self.assertEqual((eng.state, pb.session), (State.READY, None))
        self.assertEqual(snapshot(ctx), before)
        ctx = pre_go_ctx()
        pb, eng, r = self.run_(ctx, relationship=ClockRelationship('unknown'))
        self.assertIn('CONTEXT_RELATIONSHIP_MISMATCH', r.admission.codes)

    def test_every_binding_is_checked_before_the_context_is_used(self):
        cases = {
            'CONTEXT_PASSAGE_MISMATCH': lambda c: c.arm_cue('c1', 'p9'),
            'CONTEXT_CUE_MISMATCH': lambda c: c.arm_cue('c7', 'p1'),
            'CONTEXT_EXECUTION_ACTIVE': lambda c: c.begin_execution('c0', 3),
            'CONTEXT_MODE_MISMATCH': lambda c: setattr(c, 'mode', TimingMode.REHEARSAL),
            'CONTEXT_SONG_MISMATCH': lambda c: setattr(c, 'armed', False),
        }
        for code, tweak in cases.items():
            ctx = pre_go_ctx()
            tweak(ctx)
            before = snapshot(ctx)
            pb, eng, r = self.run_(ctx)
            self.assertIn(code, r.admission.codes, code)
            self.assertEqual(snapshot(ctx), before, code)

    def test_a_context_at_another_sample_rate_or_under_another_policy_is_refused(self):
        ctx = pre_go_ctx()
        ctx.clock = MusicalClock(POLICY, 44100, REL)
        ctx.select_song(SONG, True)
        pb, eng, r = self.run_(ctx)
        self.assertIn('CONTEXT_RATE_MISMATCH', r.admission.codes)
        ctx = pre_go_ctx()
        ctx.clock.policy = dataclasses.replace(POLICY, stale_ms=1999)
        pb, eng, r = self.run_(ctx)
        self.assertIn('CLOCK_POLICY_MISMATCH', r.admission.codes)

    def test_a_substituted_profile_with_the_same_pin_label_is_not_accepted_as_an_approved_prior(self):
        """Before: two profile objects with different tempo values, both labelled with the same pin, both passed `prior_refusal`."""
        forged = dataclasses.replace(prior_from_approved(VERIFIED, PASSAGE), tempo_mbpm=150_000)
        pb, eng, r = go([adaptive('p1', P_, opening=Opening(prior_allowed=True))], (), 1, prior=forged, verified=VERIFIED)
        self.assertEqual(pb.last_timing_admission.prior_refusal, 'PRIOR_CONTENT_MISMATCH')
        self.assertIsNone(pb.session.timing.clock.prior)
        self.assertIsNone(pb.session.timing.clock.evaluate(1, GO_MONO).tempo_mbpm)
        other = verified(tempo=130_000)                                            # a genuine other revision under the same label
        pb, eng, r = go([adaptive('p1', P_, opening=Opening(prior_allowed=True))], (), 1, prior=prior_from_approved(other, PASSAGE), verified=VERIFIED)
        self.assertEqual(pb.last_timing_admission.prior_refusal, 'PRIOR_REVISION_MISMATCH')

    def test_candidate_timing_never_leaks_across_runs_modes_or_contexts(self):
        cand = prior_from_candidate(TR.candidate(), PASSAGE, SONG, selected=True)
        ctx = armed_contexts(mode=TimingMode.REHEARSAL)
        pb, eng, r = go([adaptive('p1', P_, opening=Opening(prior_allowed=True))], (), 1, mode=TimingMode.REHEARSAL, prior=cand, verified=SelectedCandidate(SONG, TR.candidate()), contexts=ctx)
        self.assertEqual(ctx.clock.prior.source, 'candidate')                      # in the rehearsal run: yes
        pb.stop()
        pb.advance(2)
        self.assertIsNone(ctx.clock.prior)                                         # the run ended: it did not outlive it
        self.assertIsNone(ctx.clock.evaluate(2, 5).tempo_mbpm)
        ctx2 = armed_contexts(mode=TimingMode.PERFORMANCE)                         # a context that (somehow) still holds a candidate
        ctx2.clock.install_prior(cand, 0)
        pb2, eng2, r2 = go([adaptive('p1', P_)], (), 0, contexts=ctx2)
        self.assertIn('CONTEXT_CANDIDATE_LEAK', r2.admission.codes)
        ctx3 = armed_contexts(mode=TimingMode.REHEARSAL)                           # a mode transition ends the tracking context
        ctx3.clock.install_prior(cand, 0)
        ctx3.set_mode(TimingMode.PERFORMANCE)
        self.assertIsNone(ctx3.clock.prior)
        self.assertEqual(ctx3.last_reason, Invalidation.MODE_TRANSITION)

    def test_a_repetition_invalidates_the_stale_context_before_readiness_relies_on_it(self):
        """Before: readiness used the stale clock and the invalidation came after the lifecycle commitment (evidence then relabelled)."""
        ctx = pre_go_ctx()
        op = adaptive('p1', P_, kind=FallbackKind.AUTHORED_RATE, stop=P.StopAt.NEXT_BOUNDARY, fade=1500)
        pb, eng, plan = harness([free('f1', repeat=P.UntilStop(), bus='A'), op], kinds=[Termination.OPERATOR_ENDED, Termination.FINITE],
                                environment=env(items=band(0, 8000, 2000), relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO))
        self.assertTrue(pb.go().started)
        self.assertEqual(pb.last_timing_admission.openings, (('p1', 'start', None),))      # first run: evidence was there
        pb.advance(2000)
        pb.stop()
        self.assertEqual(pb.stop(), 'abort')                                                  # a hard abort re-arms the SAME cue
        pb.advance(plan.release_bound_frames + 5)
        self.assertEqual((eng.state, eng.index), (State.READY, 0))
        self.assertTrue(ctx.would_repeat('c1'))
        scope = ctx.scope
        r = pb.go()
        self.assertTrue(r.started)
        # readiness was decided on a FRESH context (the earlier evidence is a different scope), so no 'start' on stale tracking
        self.assertEqual(pb.last_timing_admission.openings, (('p1', 'authored_rate', 'missing_at_start'),))
        self.assertEqual(ctx.last_reason, Invalidation.REPETITION)
        self.assertGreater(ctx.scope, scope)

    def test_evidence_is_never_relabelled_with_a_later_scope(self):
        ctx = pre_go_ctx()
        feed_items = band(0, 40000, 2000)
        pb, eng, r = go([adaptive('p1', P_), free('f1', repeat=P.UntilStop(), bus='A')], feed_items, 4000, relationship=REL, contexts=ctx,
                        mono_at_go_ms=GO_MONO)
        rt = pb.session.timing
        accepted = len(rt.clock.pulses) + 0
        ctx.invalidate(Invalidation.NAVIGATION)                                    # tracking restarts mid-run (a new scope)
        pb.advance(20000)
        self.assertGreater(rt.refused, 0)                                          # the old scope's later evidence is FENCED ...
        self.assertIsNone(ctx.clock.evaluate(24000, GO_MONO + 3000).tempo_mbpm)    # ... not adopted into the new scope

    def test_a_failure_after_admission_leaves_the_caller_context_and_the_engine_untouched(self):
        ctx = pre_go_ctx()
        before = snapshot(ctx)
        pb, eng, plan = harness([adaptive('p1', P_, opening=Opening(prior_allowed=True)), free('f1', repeat=P.UntilStop(), bus='A')],
                                environment=env(items=band(0, 8000, 2000), relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO,
                                                prior=prior(), verified=VERIFIED))
        gen = eng.generation
        with mock.patch('cue.schedule.sim.SimulatedSession', side_effect=RuntimeError('cannot prepare')):
            r = pb.go()
        self.assertFalse(r.started)
        self.assertIn('EXECUTION_PREPARATION_FAILED', r.admission.codes)
        self.assertEqual(snapshot(ctx), before)                                    # no prior installed, no anchor, no invalidation, no begin
        self.assertEqual((eng.state, eng.generation, pb.session), (State.READY, gen, None))
        self.assertTrue(pb.go().started)                                           # and a later GO is unaffected


# ---- F05 ------------------------------------------------------------------------------------------------------------------------
class F05TerminationSemanticsAfterOmissionTests(unittest.TestCase):
    OE = [Termination.OPERATOR_ENDED, Termination.FINITE]
    def mixed(self, *, omit_at_start=True, finite_frames=4000, repeat=None):
        opt = adaptive('p1', P_, importance=Importance.OPTIONAL, kind=FallbackKind.OMIT, repeat=repeat)
        return [free('f1', frames=finite_frames, bus='A'), opt]

    def test_an_operator_ended_cue_stays_operator_ended_when_its_only_indefinite_layer_is_omitted(self):
        """Before: the scheduler emitted cue_complete while the engine stayed PLAYING; STOP then ended in an unrecoverable error."""
        pb, eng, r = go(self.mixed(), (), 20000, kinds=self.OE)
        self.assertEqual(eng.cues[0].termination, Termination.OPERATOR_ENDED)
        self.assertEqual(pb.session.timing.layer_states(), {'p1': 'omitted'})
        kinds = [e.kind for e in pb.log]
        self.assertIn('layer_end', kinds)                                            # the finite layer ended ...
        self.assertNotIn('cue_complete', kinds)                                      # ... the cue did not
        self.assertEqual((eng.state, pb.session.sched.state), (State.PLAYING, 'running'))
        self.assertEqual(pb.stop(), 'release')                                       # STOP is available with nothing sounding
        pb.advance(1)
        self.assertEqual((eng.state, eng.index), (State.READY, 1))                   # released by the operator: the next cue is armed, and not started
        self.assertTrue(pb.silence_confirmed)
        self.assertIn('cue_settled', [e.kind for e in pb.log])
        self.assertIsNone(pb.stop())                                                 # repeated STOP: ignored, not an error
        self.assertEqual(eng.state, State.READY)

    def test_every_layer_omitted_is_deliberate_silence_not_completion(self):
        only = [adaptive('p1', P_, importance=Importance.OPTIONAL, kind=FallbackKind.OMIT),
                adaptive('p2', P_, importance=Importance.OPTIONAL, kind=FallbackKind.OMIT, bus='A')]
        pb, eng, r = go(only, (), 20000, kinds=self.OE)
        self.assertEqual(pb.session.timing.layer_states(), {'p1': 'omitted', 'p2': 'omitted'})
        self.assertEqual((eng.state, pb.session.sched.state), (State.PLAYING, 'running'))
        self.assertEqual(pb.stop(), 'release')
        pb.advance(1)
        self.assertEqual((eng.state, eng.index), (State.READY, 1))

    def test_omission_during_playback_keeps_the_cue_running_after_the_finite_layer_ends(self):
        ctx = pre_go_ctx()
        opt = adaptive('p1', P_, importance=Importance.OPTIONAL, kind=FallbackKind.OMIT)
        items = [free('f1', frames=12000, bus='A'), opt]
        pb, eng, r = go(items, band(0, 4000, 2000), 60000, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO, kinds=self.OE)   # evidence is then lost: OMIT at stale
        self.assertEqual(pb.session.timing.layer_states(), {'p1': 'omitted'})
        self.assertNotIn('cue_complete', [e.kind for e in pb.log])
        self.assertEqual(eng.state, State.PLAYING)
        pb.stop()
        pb.advance(1)
        self.assertEqual((eng.state, eng.index), (State.READY, 1))

    def test_a_finite_cue_still_completes_by_its_termination_policy_after_an_omission(self):
        opt = adaptive('p1', P_, importance=Importance.OPTIONAL, kind=FallbackKind.OMIT, repeat=P.Times(2))
        pb, eng, r = go([free('f1', frames=4000, bus='A'), opt], (), 20000)
        self.assertEqual(eng.cues[0].termination, Termination.FINITE)
        self.assertEqual(pb.session.timing.layer_states(), {'p1': 'omitted'})
        self.assertIn('cue_complete', [e.kind for e in pb.log])
        self.assertEqual(eng.state, State.COMPLETE)                                  # a one-cue setlist: complete, never advanced past

    def test_a_cue_without_layers_is_still_deliberate_silence_that_completes_at_once(self):
        from tests.schedrig import make
        plan, data = make([])
        from cue.schedule.scheduler import CueScheduler
        events = CueScheduler(plan).run_until(5)
        self.assertEqual([e.kind for e in events], ['cue_complete'])

    def test_exceptional_termination_remains_recoverable(self):
        ctx = pre_go_ctx()
        items = [free('f1', repeat=P.UntilStop(), bus='A'), adaptive('p1', P_, kind=FallbackKind.NONE)]
        pb, eng, r = go(items, band(0, 4000, 2000), 60000, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO, kinds=self.OE)
        self.assertEqual(eng.state, State.ERROR)                                     # an essential timing loss with no strategy: a failure ...
        self.assertEqual([e.cause for e in pb.log if e.kind == 'cue_failed'], ['timing_loss'])
        self.assertIsNone(pb.stop())                                                 # ... acknowledged by STOP, which re-arms the SAME cue
        self.assertEqual((eng.state, eng.index), (State.READY, 0))


# ---- F06 ------------------------------------------------------------------------------------------------------------------------
class F06TimingFailuresNeverPreventStopTests(unittest.TestCase):
    def boom(self, rt, *which):
        def raiser(*a, **k):
            raise RuntimeError('timing path failed')
        for name in which:
            setattr(rt, name, raiser)

    def running(self, stop=P.StopAt.NEXT_BOUNDARY, fade=1500, scenario='tracking', **kw):
        ctx = pre_go_ctx()
        p = adaptive('p1', P_, stop=stop, fade=fade, hold=20000, allow_return=True)
        b = adaptive('b1', B_, stop=stop, fade=fade, entries=EntryGrid(0, 1920, 100), bus='A')
        good = band(0, 4000, 2000)
        ev = {'tracking': band(0, 100000, 2000), 'fallback': good, 'recovering': good + band(60000, 120000, 2000), 'acquiring': ()}[scenario]
        at = {'tracking': 20000, 'fallback': 60000, 'recovering': 60800, 'acquiring': 2000}[scenario]
        pb, eng, r = go([p, b], ev, at, relationship=REL, contexts=None if scenario == 'acquiring' else ctx, mono_at_go_ms=GO_MONO,
                        kinds=[Termination.OPERATOR_ENDED, Termination.FINITE], **kw)
        self.assertTrue(r.started)
        return pb, eng

    def check_stopped(self, pb, eng, at):
        bound = pb.plans['c1'].release_bound_frames
        self.assertIn(pb.stop(), ('release', 'stop'))
        pb.advance(bound + 5)                                                        # must not raise
        self.assertEqual(pb.session.sched.state, 'settled')
        settled = next(e.frame for e in pb.log if e.kind == 'cue_settled')
        self.assertLessEqual(settled, at + 1 + bound)
        self.assertEqual((eng.state, eng.index), (State.READY, 1))                   # released: the next cue is armed (and not started)
        self.assertTrue(pb.silence_confirmed)

    def test_stop_succeeds_when_the_timing_driver_and_its_fault_handler_both_fail(self):
        """Before: STOP raised and left the engine STOPPING (NEXT_BOUNDARY release with a nonzero fade)."""
        for stop, fade in ((P.StopAt.NEXT_BOUNDARY, 1500), (P.StopAt.IMMEDIATE, 1500), (P.StopAt.IMMEDIATE, 0), (P.StopAt.NEXT_BOUNDARY, 0)):
            with self.subTest(stop=stop, fade=fade):
                pb, eng = self.running(stop, fade)
                self.boom(pb.session.timing, 'at', 'fault', 'next_wake')
                self.check_stopped(pb, eng, pb.session.now)

    def test_a_failing_wake_calculation_alone_is_contained_and_stop_works(self):
        pb, eng = self.running()
        self.boom(pb.session.timing, 'next_wake')
        pb.advance(3000)                                                             # a contained failure while running
        self.assertTrue(pb.session.timing.dead)
        self.check_stopped(pb, eng, pb.session.now)

    def test_a_failing_fault_handler_is_contained_and_every_layer_is_resolved_never_left_following_a_frozen_map(self):
        """Before (PR 42 first pass): the layers kept their last geometry, following a map nothing would ever revise again. After: the admitted
        fallback is applied without the failed worker (see F09 tests for the full matrix)."""
        pb, eng = self.running()
        self.assertEqual(set(pb.session.timing.layer_states().values()), {'following'})
        self.boom(pb.session.timing, 'at', 'fault')
        pb.advance(30000)                                                            # does not raise
        self.assertTrue(pb.session.timing.dead)
        self.assertNotIn('following', pb.session.timing.layer_states().values())
        self.assertIn('timing_worker_failed', [e.kind for e in pb.log])
        self.check_stopped(pb, eng, pb.session.now)

    def test_stop_during_every_timing_state_does_not_depend_on_the_timing_path(self):
        for name in ('acquiring', 'tracking', 'fallback', 'recovering'):
            with self.subTest(name):
                pb, eng = self.running(scenario=name)
                self.boom(pb.session.timing, 'at', 'fault', 'next_wake', 'activate')
                self.check_stopped(pb, eng, pb.session.now)

    def test_the_timing_path_is_not_consulted_at_all_once_stop_owns_the_cue(self):
        pb, eng = self.running()
        calls = []
        rt = pb.session.timing
        for name in ('at', 'fault', 'next_wake'):
            orig = getattr(rt, name)
            setattr(rt, name, lambda *a, _o=orig, _n=name, **k: (calls.append(_n), _o(*a, **k))[1])
        pb.stop()
        pb.advance(pb.plans['c1'].release_bound_frames + 5)
        self.assertEqual(calls, [])

    def test_abort_during_a_timing_failure_is_acknowledged_by_the_backend_only(self):
        pb, eng = self.running()
        self.boom(pb.session.timing, 'at', 'fault', 'next_wake')
        pb.stop()
        self.assertEqual(pb.stop(), 'abort')
        pb.advance(pb.plans['c1'].release_bound_frames)
        self.assertTrue(pb.session.sched.terminal)
        self.assertEqual(eng.state, State.READY)

    def test_unconfirmed_termination_after_a_timing_failure_uses_the_established_recovery_and_is_never_presumed(self):
        pb, eng = self.running()
        self.boom(pb.session.timing, 'at', 'fault', 'next_wake')
        pb.session.faults.abort_ack_delay = None                                    # the backend never confirms the abort
        pb.stop()
        pb.stop()
        pb.advance(pb.plans['c1'].release_bound_frames + 10)
        self.assertEqual(pb.session.sched.state, 'failed')
        self.assertFalse(pb.silence_confirmed)                                       # silence is not manufactured
        self.assertEqual(eng.state, State.ERROR)
        self.assertTrue(pb.late_silence_ack())                                       # only the backend's late confirmation recovers
        self.assertTrue(pb.silence_confirmed)


# ---- F07 ------------------------------------------------------------------------------------------------------------------------
class F07BlockSizeIndependentTimingTests(unittest.TestCase):
    BLOCKS = (1, 7, 441, 1000, 4096, 10000, 40000)

    def run_blocks(self, block, total, build):
        pb, eng = build()
        done = 0
        while done < total:
            step = min(block, total - done)
            pb.advance(step)
            done += step
        trace = [(e.frame, e.kind, e.layer_id, e.detail) for e in pb.log]
        return trace, (eng.state, eng.index, eng.generation), pb

    def same_everywhere(self, total, build, key=None):
        base, life, pb = self.run_blocks(total, total, build)
        for block in self.BLOCKS:
            trace, l2, _ = self.run_blocks(block, total, build)
            self.assertEqual(trace, base, f'block {block}')
            self.assertEqual(l2, life, f'block {block}')
        return base, pb

    def test_the_reported_reproduction_fallback_frame_is_the_same_for_every_block_size(self):
        """Before: block 1 -> 14008, block 1000 -> 15001, block 10000 -> 16001 (the absolute monotonic deadline ignored mono_at_go_ms)."""
        def build():
            ctx = pre_go_ctx()
            pb, eng, plan = harness([free('f1', repeat=P.UntilStop(), bus='A'), adaptive('p1', P_, hold=3000), adaptive('b1', B_, entries=EntryGrid(0, 1920, 100))],
                                    environment=env(items=band(0, 6000, 2000), relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO))
            self.assertTrue(pb.go().started)
            return pb, eng
        trace, pb = self.same_everywhere(60000, build)
        stale = -(-(GO_MONO + 250 + POLICY.stale_ms + 1 - GO_MONO) * RATE // 1000)        # last evidence arrived at frame 4000 (mono0 + 500ms - 250)
        by = {(f, k, l, d) for f, k, l, d in trace}
        self.assertTrue(any(k == 'layer_timing' and l == 'b1' and d.startswith('fallback') for f, k, l, d in trace))
        first = min(f for f, k, l, d in trace if k == 'layer_timing' and l == 'b1' and d.startswith('fallback'))
        self.assertEqual(first, 20008)                                                       # the independently derived decision frame
        self.assertEqual(first, -(-(GO_MONO + 500 + POLICY.stale_ms + 1 - GO_MONO) * RATE // 1000))

    def test_every_time_driven_decision_lands_on_its_own_frame_whatever_the_blocks(self):
        def build():
            ctx = pre_go_ctx()
            anchor = adaptive('b2', B_, entries=EntryGrid(0, 1920, 100), anchor=ProvisionalAnchor(0, 9000, 600), opening=Opening(prior_allowed=True), bus='A')
            hold = adaptive('p1', P_, hold=4000)
            wait = adaptive('p2', P_, opening=Opening(wait_frames=30000), offset=30000, bus='A')
            items = [free('f1', repeat=P.UntilStop(), bus='A'), anchor, hold, wait]
            ev = band(0, 12000, 2000) + band(60000, 90000, 2000)
            pb, eng, plan = harness(items, environment=env(items=ev, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO, prior=prior(), verified=VERIFIED,
                                                          resource_events=(ResourceEvent(70001, capacity=70), ResourceEvent(70001, capacity=100))))
            self.assertTrue(pb.go().started)
            return pb, eng
        trace, pb = self.same_everywhere(100000, build)
        kinds = {d.split(':')[0] for f, k, l, d in trace if k == 'layer_timing'}
        self.assertTrue({'ready', 'following', 'holding', 'fallback'} <= kinds)             # the scenario really exercised the deadlines

    def test_prior_expiry_hold_expiry_and_anchor_expiry_are_exact(self):
        def build():
            anchor = adaptive('b1', B_, entries=EntryGrid(0, 1920, 100), anchor=ProvisionalAnchor(0, 8000, 600), opening=Opening(prior_allowed=True))
            pb, eng, plan = harness([anchor, adaptive('p1', P_, opening=Opening(prior_allowed=True), hold=5000, bus='A')],
                                    environment=env(prior=prior(), verified=VERIFIED))
            self.assertTrue(pb.go().started)
            return pb, eng
        trace, pb = self.same_everywhere(60000, build)
        b = [(f, d) for f, k, l, d in trace if k == 'layer_timing' and l == 'b1']
        self.assertEqual(b[-1], (8000, 'fallback:tempo_without_phase'))                       # the anchor's own authored expiry
        p = [(f, d) for f, k, l, d in trace if k == 'layer_timing' and l == 'p1']
        prior_hold_end = -(-(POLICY.prior_hold_ms + 1) * RATE // 1000)                         # the prior alone may serve for prior_hold_ms
        self.assertEqual(p[-1][0], prior_hold_end)

    def test_resource_events_and_scheduler_boundaries_at_the_same_frame_are_order_independent_of_blocks(self):
        def build():
            ctx = pre_go_ctx()
            loop = adaptive('p1', P_, loop_ticks=1920)                                         # seams every 8000 frames
            pb, eng, plan = harness([loop, free('f1', repeat=P.UntilStop(), bus='A')],
                                    environment=env(items=band(0, 100000, 2000), relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO,
                                                    resource_events=(ResourceEvent(16000, capacity=70),)))
            self.assertTrue(pb.go().started)
            return pb, eng
        trace, pb = self.same_everywhere(40000, build)
        self.assertIn((16000, 'layer_timing', 'p1', 'fallback:resource_exhaustion'), trace)
        self.assertIn((16000, 'seam', 'p1', 'loop:2'), trace)                                  # the scheduler's own boundary at that frame

    def test_repeated_invocations_and_duplicate_wakes_change_nothing(self):
        ctx = pre_go_ctx()
        pb, eng, plan = harness([adaptive('p1', P_), free('f1', repeat=P.UntilStop(), bus='A')],
                                environment=env(items=band(0, 20000, 2000), relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO))
        pb.go()
        pb.advance(5000)
        rt = pb.session.timing
        n = len(pb.log)
        self.assertEqual(rt.at(5000), ())                                                      # a second evaluation of the same frame decides nothing new
        self.assertEqual(rt.at(5000), ())
        pb.advance(0)
        self.assertEqual(len(pb.log), n)
        w = rt.next_wake(5000)
        self.assertEqual(w, rt.next_wake(5000))
        self.assertGreater(w, 5000)

    def test_nonzero_monotonic_origin_is_not_confused_with_frames(self):
        for origin_ms in (0, 1, 5000, 123_456):
            def build(o=origin_ms):
                pb, eng, plan = harness([adaptive('p1', P_, opening=Opening(prior_allowed=True), hold=0), free('f1', repeat=P.UntilStop(), bus='A')],
                                        environment=env(prior=prior(), verified=VERIFIED, mono_at_go_ms=o))
                self.assertTrue(pb.go().started)
                return pb, eng
            trace, pb = self.same_everywhere(40000, build)
            fb = [f for f, k, l, d in trace if k == 'layer_timing' and d.startswith('fallback')]
            self.assertEqual(fb, [-(-(POLICY.prior_hold_ms + 1) * RATE // 1000)], origin_ms)   # the prior's hold is relative to ITS install, not to the origin


# ---- F08 ------------------------------------------------------------------------------------------------------------------------
class F08ConservativeHeadroomAndReleaseBoundsTests(unittest.TestCase):
    def items(self, entries=None):
        """The review's scenario: no entry grid, a finite two-loop beat layer (declared peak 0.7) and a free layer (0.2) at frame 48000."""
        beat = adaptive('b1', B_, repeat=P.Times(2), entries=entries, peak=0.7, bus='A')
        return [beat, free('f1', frames=4000, bus='A', offset=48000)]

    def test_the_reported_combination_is_refused_not_admitted(self):
        """Before: the adaptive window ended at frame 32000 although both layers actually started at 48000: 0.7 + 0.2 = 0.9 > -2 dB."""
        plan, data = timed_plan(self.items(), peaks={'f1': 0.2}, ceiling=-2.0)
        codes = [v.code for v in plan.timing.admission_violations(plan, POLICY)]
        self.assertIn('TIMING_HEADROOM_EXCEEDED', codes)
        pb, eng, plan = harness(self.items(), environment=env(items=()), peaks={'f1': 0.2})
        res = pb.go()
        self.assertFalse(res.started)
        self.assertIn('TIMING_HEADROOM_EXCEEDED', res.admission.codes)
        self.assertEqual((eng.state, pb.session), (State.READY, None))
        plan, data = timed_plan(self.items(EntryGrid(0, 1920, 50)), peaks={'f1': 0.2})            # with authorised future entries too
        self.assertIn('TIMING_HEADROOM_EXCEEDED', [v.code for v in plan.timing.admission_violations(plan, POLICY)])

    def test_the_executed_trace_is_inside_the_admitted_windows_so_the_contract_is_not_contradicted(self):
        """The same layers under a ceiling that admits them: tick 0 is at frame 48000 and both start there; the declared windows cover it."""
        items = self.items()
        plan, data = timed_plan(items, peaks={'f1': 0.2}, ceiling=0.0)
        windows = plan.timing.windows(plan, POLICY)
        self.assertEqual(plan.timing.admission_violations(plan, POLICY), [])
        ctx = armed_contexts(relationship=REL, cap=OFF, pre=[(f + OFF, o) for f, o in steady(-20000, 0, 2000, cap=OFF, origin=OFF + 48000)])
        ev = steady(0, 120000, 2000, cap=OFF, origin=OFF + 48000)
        pb, eng, plan2 = harness(items, environment=env(items=ev, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO), peaks={'f1': 0.2}, ceiling=0.0)
        self.assertTrue(pb.go().started)
        pb.advance(120000)
        self.assertEqual(starts(pb), {'b1': 48000, 'f1': 48000})                              # the review's scenario, executed
        executed = {e.layer_id: [e.frame, None] for e in pb.log if e.kind == 'layer_start'}
        for e in pb.log:
            if e.kind in ('layer_end', 'layer_released') and e.layer_id in executed and executed[e.layer_id][1] is None:
                executed[e.layer_id][1] = e.frame
        real = {lid: (s, math.inf if t is None else t, 0.7 if lid == 'b1' else 0.2) for lid, (s, t) in executed.items()}
        self.assertAlmostEqual(P.headroom_db(plan2, {k: v for k, v in real.items()})['A'], 20 * math.log10(0.9), places=9)
        lo, hi, amp = windows['b1']
        s, t, _ = real['b1']
        self.assertTrue(lo <= s and t <= hi)                                                   # executed window ⊆ admitted window

    def test_the_overlap_bound_is_never_solved_by_gain(self):
        plan, data = timed_plan(self.items(), peaks={'f1': 0.2}, ceiling=-2.0)
        self.assertEqual([plan.effective_gain(s.layer_id) for s in plan.layers], [1.0, 1.0])        # nothing amplified, nothing attenuated
        self.assertEqual(plan.timing.admission_violations(plan, POLICY)[0].code, 'TIMING_HEADROOM_EXCEEDED')

    def test_an_adaptive_layer_on_its_own_bus_is_admitted_and_its_window_covers_every_executed_start(self):
        beat = adaptive('b1', B_, repeat=P.Times(2), entries=EntryGrid(0, 1920, 50), peak=0.7, bus='A')
        other = adaptive('p1', P_, repeat=P.Times(3), peak=0.7, bus='B', offset=0)
        for origin in (0, 8000, 48000):
            ctx = armed_contexts(relationship=REL, cap=OFF, pre=[(f + OFF, o) for f, o in steady(-20000, 0, 2000, cap=OFF, origin=OFF + origin)])
            ev = steady(0, 140000, 2000, cap=OFF, origin=OFF + origin)
            pb, eng, plan = harness([beat, other], environment=env(items=ev, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO))
            self.assertTrue(pb.go().started)
            pb.advance(140000)
            windows = plan.timing.windows(plan, POLICY)
            for e in pb.log:
                if e.kind == 'layer_start' and e.layer_id in windows:
                    lo, hi, _ = windows[e.layer_id]
                    self.assertTrue(lo <= e.frame <= hi, (origin, e.layer_id, e.frame, lo, hi))
                if e.kind in ('layer_end', 'layer_released') and e.layer_id in windows:
                    lo, hi, _ = windows[e.layer_id]
                    self.assertTrue(e.frame <= hi, (origin, e.layer_id, e.frame, hi))

    def test_a_pulse_layer_window_covers_its_executed_trace_under_slowest_tempo_and_fallback(self):
        pulse = adaptive('p1', P_, repeat=P.Times(3), peak=0.5, bus='A', offset=4000, opening=Opening(wait_frames=4000))
        for mbpm in (60_000, BPM120, 200_000):
            ev = steady(0, 200000, 2000, mbpm)
            pb, eng, plan = harness([pulse], environment=env(items=ev))
            self.assertTrue(pb.go().started)
            pb.advance(120000)
            lo, hi, _ = plan.timing.windows(plan, POLICY)['p1']
            ends = [e.frame for e in pb.log if e.kind in ('layer_end', 'layer_released')]
            self.assertTrue(ends and all(lo <= f <= hi for f in ends), (mbpm, ends, lo, hi))
            self.assertEqual(starts(pb)['p1'], 4000)

    def test_the_release_bound_holds_for_a_stop_at_every_point_across_revisions_and_fallback(self):
        ctx_args = dict(relationship=REL, mono_at_go_ms=GO_MONO)
        for stop_at in range(1000, 60000, 3331):
            ctx = pre_go_ctx()
            ev = (band(0, 6000, 2000, 120_000) + [(f, est(f + OFF, BPM120 + 30_000)) for f in range(6000, 24000, 2000)])
            items = [adaptive('p1', P_, loop_ticks=1920, stop=P.StopAt.NEXT_BOUNDARY, fade=1500, hold=5000),
                     adaptive('b1', B_, loop_ticks=1920, stop=P.StopAt.NEXT_BOUNDARY, fade=1500, entries=EntryGrid(0, 1920, 100), bus='A')]
            pb, eng, plan = harness(items, environment=env(items=ev, contexts=ctx, **ctx_args))
            self.assertTrue(pb.go().started)
            pb.advance(stop_at)
            pb.stop()
            pb.advance(plan.release_bound_frames + 5)
            settled = next((e.frame for e in pb.log if e.kind == 'cue_settled'), None)
            self.assertIsNotNone(settled, stop_at)
            self.assertLessEqual(settled - stop_at, plan.release_bound_frames, stop_at)

    def test_the_admitted_release_bound_includes_the_authorised_phase_correction(self):
        beat = adaptive('b1', B_, loop_ticks=1920, stop=P.StopAt.NEXT_BOUNDARY, fade=1000, entries=EntryGrid(0, 1920, 10))
        plan, data = timed_plan([beat], bound=1)
        tight = [v.code for v in plan.timing.admission_violations(plan, POLICY)]
        self.assertIn('RELEASE_BOUND_EXCEEDED', tight)
        w = plan.timing.worst_frames(plan, plan.timing.layers[0], POLICY)
        self.assertGreaterEqual(w['release_wait'], 16000 + 1000 + POLICY.max_phase_error_frames)     # slowest-tempo loop + fade + correction


# ---- owner-decision review ---------------------------------------------------------------------------------------------------------
class AuthoredRateFallbackIsExplicitlyApprovedTests(unittest.TestCase):
    """ADR 0041 / spec 7.5.12: an indefinite rhythmic layer never continues for ever at a wrong fixed tempo through a generic fallback."""

    def test_an_indefinite_adaptive_layer_needs_an_explicit_sustained_authored_rate(self):
        plan, _ = timed_plan([adaptive('p1', P_, sustained=False)])
        self.assertIn('INDEFINITE_FALLBACK_UNAPPROVED', [v.code for v in P.validate_plan(plan)])
        plan, _ = timed_plan([adaptive('p1', P_, sustained=True)])
        self.assertEqual(P.validate_plan(plan), [])
        plan, _ = timed_plan([adaptive('p1', P_, sustained=False, repeat=P.Times(2))])      # a finite layer ends by itself
        self.assertEqual(P.validate_plan(plan), [])
        plan, _ = timed_plan([adaptive('p1', P_, sustained=False, kind=FallbackKind.OMIT, importance=Importance.OPTIONAL)])
        self.assertEqual(P.validate_plan(plan), [])                                         # omission is always an approved degradation

    def test_an_unsupported_return_strategy_is_refused_not_silently_ignored(self):
        plan, _ = timed_plan([adaptive('p1', P_, kind=FallbackKind.OMIT, importance=Importance.OPTIONAL, allow_return=True)])
        self.assertIn('RETURN_UNSUPPORTED', [v.code for v in P.validate_plan(plan)])
        plan, _ = timed_plan([adaptive('b1', B_, allow_return=True)])
        self.assertIn('BEAT_RETURN_UNSUPPORTED', [v.code for v in P.validate_plan(plan)])


if __name__ == '__main__':
    unittest.main()
