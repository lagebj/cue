"""PR 42 second review pass, F09 to F13: integrated regressions (real admission, clock, scheduler, engine and STOP boundaries). Each class
names the finding. SIMULATED evidence and synthetic fixture policies only; nothing here is hardware or production evidence."""
import dataclasses
import unittest
from unittest import mock

from cue.domain.model import Termination
from cue.schedule import plan as P
from cue.schedule.clock import ClockRelationship, EstimateReport, MusicalClock, TimingMode, TimingState as S, prior_from_approved, prior_from_candidate, prior_refusal
from cue.schedule.context import Invalidation
from cue.schedule.scheduler import Event
from cue.schedule.timed import TimingRuntime
from cue.state import State
from tests import timingrig as TR
from tests.test_timing_layers import GO_MONO, OFF, REL, VERIFIED, band, go, pre_go_ctx, prior, starts, states_of
from tests.v5trig import *
from tests.v5trig import verified

try:                                                   # the candidate-selection contract exists only after the F11 remediation
    from cue.schedule.clock import SelectedCandidate
except ImportError:                                    # pragma: no cover - the reviewed revision: a stand-in, so the same tests run (and fail) there
    class SelectedCandidate:
        def __init__(self, song_id, profile):
            self.song_id, self.profile = song_id, profile

OE = [Termination.OPERATOR_ENDED, Termination.FINITE]


def boom(*a, **k):
    raise RuntimeError('injected timing failure')


def cand_prior(profile=None, passage=PASSAGE, **kw):
    profile = profile or TR.candidate()
    sel = SelectedCandidate(SONG, profile)
    try:
        return prior_from_candidate(sel, passage, **kw), sel
    except TypeError:                                   # the reviewed revision's signature
        return prior_from_candidate(profile, passage, SONG, selected=True, **kw), sel


# ---- F09 ------------------------------------------------------------------------------------------------------------------------
class F09TimingWorkerFailureIsContainedTests(unittest.TestCase):
    """A dead timing worker never leaves an adaptive layer following a frozen map: every layer resolves by its ADMITTED fallback (or the
    controlled failure), with no dependence on the failed worker, and STOP is never obstructed."""

    def run_(self, items, how, *, evidence=None, total=2000, after=10000, kinds=OE, **kw):
        ctx = pre_go_ctx()
        ev = band(0, 200000, 2000) if evidence is None else evidence
        pb, eng, r = go(items, ev, total, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO, kinds=kinds, **kw)
        self.assertTrue(r.started)
        rt = pb.session.timing
        self.assertIn('following', rt.layer_states().values())            # live evidence: the layers really are following
        self.inject(rt, how)
        pb.advance(after)                                                   # ten simulated seconds: must not raise and must not stay frozen
        return pb, eng, rt

    def inject(self, rt, how):
        if how == 'wake':
            rt.next_wake = boom
        elif how == 'at':
            rt.at = boom
        elif how == 'both':
            rt.at = boom
            rt.fault = boom
        elif how == 'wake+fault':
            rt.next_wake = boom
            rt.fault = boom
        elif how == 'evaluate':
            rt.clock.evaluate = boom

    HOWS = ('wake', 'at', 'both', 'wake+fault', 'evaluate')

    def test_an_essential_layer_with_no_authorised_fallback_ends_in_the_controlled_failure_whatever_failed(self):
        """Before: engine PLAYING and the layer 'following' after ten seconds (reproduced with next_wake, and with at+fault, raising)."""
        for how in self.HOWS:
            with self.subTest(how):
                items = [free('f1', repeat=P.UntilStop(), bus='A'), adaptive('b1', B_, entries=EntryGrid(0, 1920, 100), kind=FallbackKind.NONE)]
                pb, eng, rt = self.run_(items, how)
                self.assertTrue(rt.dead)
                self.assertNotIn('following', rt.layer_states().values())
                self.assertEqual(eng.state, State.ERROR)                                      # the established controlled failure ...
                self.assertEqual([e.cause for e in pb.log if e.kind == 'cue_failed'], ['timing_loss'])
                self.assertEqual(eng.index, 0)                                                 # ... nothing advanced
                self.assertTrue(pb.silence_confirmed)                                          # the authored release ran: silence is established
                self.assertIsNone(pb.stop())                                                   # the operator acknowledges: the SAME cue is re-armed
                self.assertEqual((eng.state, eng.index), (State.READY, 0))

    def test_an_authorised_fallback_is_applied_without_the_failed_worker_and_free_layers_continue(self):
        for how in self.HOWS:
            with self.subTest(how):
                items = [free('f1', repeat=P.UntilStop(), bus='A'), adaptive('p1', P_), adaptive('b1', B_, entries=EntryGrid(0, 1920, 100), bus='A')]
                pb, eng, rt = self.run_(items, how)
                self.assertEqual(rt.layer_states(), {'p1': 'fallback', 'b1': 'fallback'})
                self.assertEqual(eng.state, State.PLAYING)                                      # authorised degradation is not a failure
                self.assertEqual(pb.session.sched.layer_state('f1'), 'sounding')                # the unrelated free-running layer is untouched
                self.assertEqual(pb.session.sched.layer_state('p1'), 'sounding')               # and the pulse layer continues at its AUTHORED rate
                self.assertEqual(len([e for e in pb.log if e.kind == 'timing_worker_failed']), 1)
                pb.stop()
                pb.advance(pb.plans['c1'].release_bound_frames + 5)
                self.assertEqual((eng.state, eng.index), (State.READY, 1))                      # STOP after the failure: released, silence confirmed
                self.assertTrue(pb.silence_confirmed)

    def test_an_optional_layer_is_omitted_by_its_own_authored_strategy_not_failed(self):
        for how in self.HOWS:
            with self.subTest(how):
                opt = adaptive('p1', P_, importance=Importance.OPTIONAL, kind=FallbackKind.OMIT)
                pb, eng, rt = self.run_([free('f1', repeat=P.UntilStop(), bus='A'), opt], how)
                self.assertEqual(rt.layer_states(), {'p1': 'omitted'})
                self.assertNotEqual(pb.session.sched.layer_state('p1'), 'sounding')              # omitted means silent
                self.assertEqual((eng.state, pb.session.sched.layer_state('f1')), (State.PLAYING, 'sounding'))

    def test_a_pending_start_and_an_already_sounding_layer_are_both_resolved(self):
        waiting = adaptive('b2', B_, entries=EntryGrid(0, 1920, 100), opening=Opening(wait_frames=60000), offset=60000, bus='B',
                           importance=Importance.OPTIONAL, kind=FallbackKind.OMIT)
        waiting2 = adaptive('p2', P_, opening=Opening(wait_frames=60000), offset=60000, bus='A')
        items = [free('f1', repeat=P.UntilStop(), bus='A'), adaptive('p1', P_), waiting, waiting2]
        for how in ('wake', 'both'):
            with self.subTest(how):
                pb, eng, rt = self.run_(items, how, evidence=band(0, 4000, 2000), after=5000)
                st = rt.layer_states()
                self.assertEqual(st['p1'], 'fallback')                  # sounding, followed live: now at its authored rate
                self.assertEqual(st['b2'], 'omitted')                    # pending, optional: omitted by its own strategy
                self.assertEqual(st['p2'], 'fallback')                  # pending, essential, authored rate: it starts at its AUTHORED offset
                self.assertIn(pb.session.sched.layer_state('b2'), ('cancelled', 'ended'))        # omitted: it never sounds
                pb.advance(60000)
                self.assertEqual(pb.session.sched.layer_state('p2'), 'sounding')
                self.assertEqual(starts(pb)['p2'], 60000)                # exactly at the authored offset, never earlier and never retrospectively

    def test_a_seam_that_fails_during_containment_escalates_to_the_controlled_failure(self):
        items = [free('f1', repeat=P.UntilStop(), bus='A'), adaptive('p1', P_)]
        ctx = pre_go_ctx()
        pb, eng, r = go(items, band(0, 200000, 2000), 2000, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO, kinds=OE)
        rt = pb.session.timing
        rt.at = boom
        with mock.patch.object(pb.session.sched, 'switch_to_authored_rate', side_effect=RuntimeError('seam failed')):
            pb.advance(5000)
        self.assertEqual(eng.state, State.ERROR)
        self.assertEqual([e.cause for e in pb.log if e.kind == 'cue_failed'], ['timing_loss'])
        self.assertIsNone(pb.stop())
        self.assertEqual((eng.state, eng.index), (State.READY, 0))

    def test_there_is_no_retry_and_no_exception_loop(self):
        items = [free('f1', repeat=P.UntilStop(), bus='A'), adaptive('p1', P_)]
        ctx = pre_go_ctx()
        pb, eng, r = go(items, band(0, 400000, 2000), 2000, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO, kinds=OE)
        rt = pb.session.timing
        calls = {'at': 0, 'wake': 0, 'fault': 0}

        def count(name):
            def f(*a, **k):
                calls[name] += 1
                raise RuntimeError('persistent')
            return f
        rt.at, rt.next_wake, rt.fault = count('at'), count('wake'), count('fault')
        pb.advance(120000)                                                                  # fifteen simulated seconds in many steps
        self.assertLessEqual(calls['at'] + calls['wake'], 1)                                # the first failure is the only consultation
        self.assertLessEqual(calls['fault'], 1)
        self.assertEqual(len([e for e in pb.log if e.kind == 'timing_worker_failed']), 1)   # one record, bounded diagnostics

    def test_stop_after_each_failure_settles_within_the_authored_bound(self):
        for how in self.HOWS:
            for stop_at in (0, 700, 4999):
                with self.subTest(how=how, stop_at=stop_at):
                    items = [free('f1', repeat=P.UntilStop(), bus='A'), adaptive('p1', P_, stop=P.StopAt.NEXT_BOUNDARY, fade=1500)]
                    pb, eng, rt = self.run_(items, how, after=stop_at)
                    n = len(pb.log)
                    self.assertIn(pb.stop(), ('release', 'stop'))
                    pb.advance(pb.plans['c1'].release_bound_frames + 5)
                    self.assertEqual(pb.session.sched.state, 'settled')
                    self.assertTrue(pb.silence_confirmed)
                    self.assertEqual((eng.state, eng.index), (State.READY, 1))

    def test_an_unconfirmed_termination_after_a_worker_failure_is_never_presumed_silent(self):
        items = [free('f1', repeat=P.UntilStop(), bus='A'), adaptive('p1', P_, kind=FallbackKind.NONE)]
        ctx = pre_go_ctx()
        pb, eng, r = go(items, band(0, 200000, 2000), 2000, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO, kinds=OE)
        pb.session.faults.stop_all_fails = True                   # the executor cannot confirm the stop the failure releases through
        pb.session.timing.at = boom
        pb.session.timing.fault = boom
        pb.advance(10000)
        self.assertEqual(eng.state, State.ERROR)
        self.assertTrue(pb.session.sched.terminal)

    def test_the_dead_worker_is_reported_in_the_bounded_diagnostics_only(self):
        items = [free('f1', repeat=P.UntilStop(), bus='A'), adaptive('p1', P_)]
        pb, eng, rt = self.run_(items, 'both')
        self.assertEqual([e.detail for e in pb.log if e.kind == 'timing_worker_failed'], ['RuntimeError'])
        self.assertLessEqual(len(pb.log), 400)


# ---- F10 ------------------------------------------------------------------------------------------------------------------------
class F10ContextOwnershipAndRecoveryTests(unittest.TestCase):
    @staticmethod
    def rearm(pb):
        """After an operator STOP the engine arms the NEXT cue; the operator navigates back to repeat this one (as a performer would)."""
        if pb.engine.index != 0:
            pb.command('previous')

    def build(self, *, ctx=None, kinds=OE):
        ctx = ctx or pre_go_ctx()
        items = [free('f1', repeat=P.UntilStop(), bus='A'), adaptive('p1', P_)]
        pb, eng, plan = harness(items, kinds=kinds,
                                environment=env(items=band(0, 200000, 2000), relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO))
        return pb, eng, ctx

    def test_a_startup_failure_releases_ownership_only_when_silence_is_established_then_go_works(self):
        """Before: GO after the recovery was refused with CONTEXT_EXECUTION_ACTIVE (the failed generation still owned the context)."""
        pb, eng, ctx = self.build()
        with mock.patch.object(pb, '_deliver', side_effect=RuntimeError('startup delivery failed')):
            r = pb.go()
        self.assertTrue(r.started)
        self.assertEqual(eng.state, State.ERROR)
        self.assertFalse(pb.silence_confirmed)
        self.assertIsNotNone(ctx.generation)                                   # silence is still OWED: ownership is not discarded early
        self.assertFalse(pb.go().started)                                       # and nothing starts while it is
        self.assertTrue(pb.late_silence_ack())                                  # the backend positively establishes it
        self.assertIsNone(ctx.generation)                                       # ownership resolves exactly now
        self.assertIsNone(pb.stop())
        self.assertEqual((eng.state, eng.index), (State.READY, 0))
        r = pb.go()
        self.assertTrue(r.started, r.reason)                                    # no CONTEXT_EXECUTION_ACTIVE
        self.assertEqual(eng.state, State.PLAYING)

    def test_a_failure_while_taking_ownership_is_inside_the_startup_containment(self):
        pb, eng, ctx = self.build()
        with mock.patch.object(type(ctx), 'begin_execution', side_effect=RuntimeError('ownership failed')):
            r = pb.go()
        self.assertEqual(eng.state, State.ERROR)
        self.assertFalse(pb.silence_confirmed)
        self.assertTrue(pb.late_silence_ack())
        pb.stop()
        self.assertTrue(pb.go().started)

    def test_a_failure_during_context_activation_is_contained_as_a_worker_failure_and_ownership_still_resolves(self):
        for patched in ('activate', '_advance_feed'):
            with self.subTest(patched):
                pb, eng, ctx = self.build()
                with mock.patch.object(TimingRuntime, patched, side_effect=RuntimeError('activation failed')):
                    r = pb.go()
                    pb.advance(3000)
                self.assertTrue(r.started)
                self.assertTrue(pb.session.timing.dead)
                self.assertNotIn('following', pb.session.timing.layer_states().values())
                self.assertEqual(ctx.generation, pb.session.generation)         # still owned while the cue runs
                pb.stop()
                pb.advance(pb.plans['c1'].release_bound_frames + 5)
                self.assertIsNone(ctx.generation)                                # released at the positive end
                self.rearm(pb)
                self.assertTrue(pb.go().started)

    def test_recovery_through_stop_after_a_confirmed_failure_releases_and_go_works(self):
        pb, eng, ctx = self.build()
        self.assertTrue(pb.go().started)
        pb.advance(1000)
        pb._deliver(pb.session.fail('executor lost'), pb.session.generation)          # a confirmed required-layer style failure
        self.assertEqual(eng.state, State.ERROR)
        pb.stop()
        pb.advance(pb.plans['c1'].release_bound_frames + 5)
        self.assertIsNone(ctx.generation)
        self.rearm(pb)
        self.assertTrue(pb.go().started)

    def test_a_stale_or_duplicate_terminal_callback_never_affects_a_newer_generation(self):
        pb, eng, ctx = self.build()
        self.assertTrue(pb.go().started)
        old_rt, old_gen = pb.session.timing, pb.session.generation
        pb.stop()
        pb.advance(pb.plans['c1'].release_bound_frames + 5)
        self.assertIsNone(ctx.generation)
        self.rearm(pb)
        self.assertTrue(pb.go().started)                                         # a newer execution owns the context
        new_gen = pb.session.generation
        self.assertNotEqual(old_gen, new_gen)
        self.assertEqual(ctx.generation, new_gen)
        pb._deliver((Event(5, 'cue_settled', None, 'release'),), old_gen)         # a late terminal callback of the OLD generation
        pb._deliver((Event(6, 'cue_failed', None, 'x', 'failure'),), old_gen)
        self.assertEqual(ctx.generation, new_gen)
        self.assertFalse(old_rt.release(old_gen))                                 # nor through the old runtime itself
        self.assertEqual(ctx.generation, new_gen)
        self.assertEqual(eng.state, State.PLAYING)

    def test_replacing_the_environment_after_admission_never_redirects_ownership(self):
        pb, eng, ctx_a = self.build()
        self.assertTrue(pb.go().started)
        other = pre_go_ctx()
        pb.timing_env = dataclasses.replace(pb.timing_env, contexts=other)        # mutable replacement state after admission
        before_b = (other.generation, other.invalidations)
        self.assertEqual(ctx_a.generation, pb.session.generation)
        pb.stop()
        pb.advance(pb.plans['c1'].release_bound_frames + 5)
        self.assertIsNone(ctx_a.generation)                                       # the ADMITTED context was released ...
        self.assertEqual((other.generation, other.invalidations), before_b)       # ... and the replacement was not touched

    def test_free_running_execution_is_independent_of_any_context(self):
        plan_items = [free('f1', repeat=P.UntilStop(), bus='A')]
        pb, eng, plan = harness(plan_items, kinds=OE)
        with mock.patch.object(pb, '_deliver', side_effect=RuntimeError('startup delivery failed')):
            self.assertTrue(pb.go().started)
        self.assertTrue(pb.late_silence_ack())
        pb.stop()
        self.assertTrue(pb.go().started)

    def test_navigation_while_silence_is_owed_does_not_disturb_ownership(self):
        pb, eng, ctx = self.build()
        with mock.patch.object(pb, '_deliver', side_effect=RuntimeError('startup delivery failed')):
            pb.go()
        gen, n = ctx.generation, ctx.invalidations
        pb.command('next')
        pb.command('reset')
        self.assertEqual((ctx.generation, ctx.invalidations), (gen, n))
        self.assertTrue(pb.late_silence_ack())
        self.assertIsNone(ctx.generation)


# ---- F11 ------------------------------------------------------------------------------------------------------------------------
class F11CandidatePriorBindingTests(unittest.TestCase):
    def rehearse(self, prior_, selected, **kw):
        pulse = adaptive('p1', P_, opening=Opening(prior_allowed=True))
        return go([pulse, free('f1', repeat=P.UntilStop(), bus='A')], (), 1, mode=TimingMode.REHEARSAL, prior=prior_, verified=selected, **kw)

    def test_a_valid_selected_candidate_serves_the_rehearsal_and_is_marked_as_candidate(self):
        p, sel = cand_prior()
        pb, eng, r = self.rehearse(p, sel)
        self.assertIsNone(pb.last_timing_admission.prior_refusal)
        self.assertEqual(pb.session.timing.clock.prior.source, 'candidate')
        self.assertEqual(pb.last_timing_admission.openings[0][1], 'start')

    def test_an_altered_tempo_with_the_retained_digest_is_refused_and_never_plays(self):
        """Before: admission succeeded and playback started using 190 BPM."""
        p, sel = cand_prior()
        forged = dataclasses.replace(p, tempo_mbpm=190_000)
        pb, eng, r = self.rehearse(forged, sel)
        self.assertEqual(pb.last_timing_admission.prior_refusal, 'PRIOR_CONTENT_MISMATCH')
        self.assertIsNone(pb.session.timing.clock.prior)
        self.assertIsNone(pb.session.timing.clock.evaluate(1, GO_MONO).tempo_mbpm)
        self.assertEqual(pb.last_timing_admission.openings[0][1], 'authored_rate')

    def test_altered_confidence_missing_digest_and_contradictory_provenance_are_refused(self):
        p, sel = cand_prior()
        cases = {
            'PRIOR_CONTENT_MISMATCH': dataclasses.replace(p, pulse_confidence_ppt=p.pulse_confidence_ppt - 1),
            'PRIOR_PROVENANCE_UNKNOWN': dataclasses.replace(p, profile_digest=None),
            'PRIOR_CANDIDATE_MISMATCH': dataclasses.replace(p, profile_digest='0' * 64),
        }
        cases['PRIOR_PROVENANCE_UNKNOWN'] = dataclasses.replace(p, provenance_known=False)
        for code, bad in cases.items():
            with self.subTest(code):
                pb, eng, r = self.rehearse(bad, sel)
                self.assertEqual(pb.last_timing_admission.prior_refusal, code)
                self.assertIsNone(pb.session.timing.clock.prior)
        manual = TimingPrior('candidate', SONG, PASSAGE, 120_001, 800, None, None, True, 0, True, None)      # flags, no digest
        pb, eng, r = self.rehearse(manual, sel)
        self.assertEqual(pb.last_timing_admission.prior_refusal, 'PRIOR_PROVENANCE_UNKNOWN')
        contradictory = dataclasses.replace(p, revision_digest='a' * 64)                                  # the lineage says it came from nothing
        pb, eng, r = self.rehearse(contradictory, sel)
        self.assertEqual(pb.last_timing_admission.prior_refusal, 'PRIOR_CANDIDATE_MISMATCH')

    def test_an_unselected_or_other_candidate_or_other_identity_is_refused(self):
        p, sel = cand_prior()
        pb, eng, r = self.rehearse(p, None)                                    # no selection by the operator: the flag is only a claim
        self.assertEqual(pb.last_timing_admission.prior_refusal, 'PRIOR_NOT_SELECTED')
        other = TR.candidate(passages=tuple(TR.passage(i, opening=TD.OpeningPrior(121_000 + i, 800)) for i in range(3)))
        pb, eng, r = self.rehearse(p, SelectedCandidate(SONG, other))          # a different document was selected
        self.assertEqual(pb.last_timing_admission.prior_refusal, 'PRIOR_CANDIDATE_MISMATCH')
        pb, eng, r = self.rehearse(p, SelectedCandidate('other', TR.candidate()))   # selected for another song
        self.assertIn(pb.last_timing_admission.prior_refusal, ('PRIOR_CANDIDATE_MISMATCH',))
        wrong_song = dataclasses.replace(p, song_id='other')
        pb, eng, r = self.rehearse(wrong_song, sel)
        self.assertEqual(pb.last_timing_admission.prior_refusal, 'PRIOR_WRONG_SONG')
        wrong_passage = dataclasses.replace(p, passage_key='p2')
        pb, eng, r = self.rehearse(wrong_passage, sel)
        self.assertEqual(pb.last_timing_admission.prior_refusal, 'PRIOR_WRONG_PASSAGE')

    def test_the_same_age_confidence_and_tempo_bounds_apply_to_candidates(self):
        p, sel = cand_prior()
        self.assertEqual(prior_refusal(dataclasses.replace(p, age_days=9999), mode=TimingMode.REHEARSAL, song_id=SONG, passage_key=PASSAGE,
                                       verified=sel, policy=POLICY), 'PRIOR_STALE')
        low = TR.candidate(passages=tuple(TR.passage(i, opening=TD.OpeningPrior(120_000, 100)) for i in range(3)))
        lp, ls = cand_prior(low)
        self.assertEqual(prior_refusal(lp, mode=TimingMode.REHEARSAL, song_id=SONG, passage_key=PASSAGE, verified=ls, policy=POLICY),
                         'PRIOR_LOW_CONFIDENCE')

    def test_a_candidate_never_serves_a_performance_even_when_selected(self):
        p, sel = cand_prior()
        pb, eng, r = go([adaptive('p1', P_, opening=Opening(prior_allowed=True))], (), 1, prior=p, verified=sel)
        self.assertEqual(pb.last_timing_admission.prior_refusal, 'PRIOR_CANDIDATE_FORBIDDEN')
        self.assertIsNone(pb.session.timing.clock.prior)

    def test_approved_priors_keep_their_verified_pin_requirement_and_passage_association(self):
        p = prior()
        self.assertIsNone(prior_refusal(p, mode=TimingMode.PERFORMANCE, song_id=SONG, passage_key=PASSAGE, verified=VERIFIED, policy=POLICY))
        self.assertEqual(prior_refusal(p, mode=TimingMode.PERFORMANCE, song_id=SONG, passage_key=PASSAGE, verified=VERIFIED.meaning, policy=POLICY),
                         'PRIOR_NOT_PINNED')
        # the revision associates p1 with cue ordinal 0 only: another cue's execution may not use it
        self.assertIsNone(prior_refusal(p, mode=TimingMode.PERFORMANCE, song_id=SONG, passage_key=PASSAGE, verified=VERIFIED, policy=POLICY, cue_ordinal=0))
        self.assertEqual(prior_refusal(p, mode=TimingMode.PERFORMANCE, song_id=SONG, passage_key=PASSAGE, verified=VERIFIED, policy=POLICY, cue_ordinal=1),
                         'PRIOR_PASSAGE_UNASSOCIATED')
        pb, eng, r = go([adaptive('p1', P_, opening=Opening(prior_allowed=True))], (), 1, prior=p, verified=VERIFIED, cue_ordinal=1)
        self.assertEqual(pb.last_timing_admission.prior_refusal, 'PRIOR_PASSAGE_UNASSOCIATED')


from cue.domain import timing as TD  # noqa: E402
from cue.schedule.clock import TimingPrior  # noqa: E402


# ---- F12 ------------------------------------------------------------------------------------------------------------------------
def snap(c):
    return (c.last_usable, c.last_unusable, c.good_streak, c.phase_good, c.phase_low, c.tempo, c.tempo_conf, c.phase_conf, c.phase, c.map,
            dict(c.last_capture), getattr(c, 'last_beat', None), tuple(c.revisions), c.last_correction, c.state, c.phase_error)


class F12ObservationsAreValidatedBeforeTheyCountTests(unittest.TestCase):
    def clock(self, rel=SINGLE_CLOCK):
        return MusicalClock(POLICY, RATE, rel)

    def put(self, c, cf, *a, at=None, **k):
        return c.observe(est(cf, *a, **k), c.scope, cf if at is None else at, cf * 1000 // RATE if at is None else at * 1000 // RATE)

    def test_a_malformed_phase_report_refreshes_nothing(self):
        """Before: a report at capture frame 8000 claiming a beat at 9999 was rejected as malformed but had already refreshed last_usable."""
        c = self.clock()
        self.assertEqual(self.put(c, 2000, beat=2000, tick=0), 'accepted')
        before = snap(c)
        self.assertEqual(self.put(c, 8000, beat=9999, tick=960), 'MALFORMED')
        self.assertEqual(snap(c), before)                                           # no usable timestamp, confidence, streak, watermark, map
        v = c.evaluate(24000, 3000)
        self.assertFalse(v.fresh)                                                    # normal time passage kept ageing the earlier evidence
        self.assertEqual(self.put(c, 8000, beat=8000, tick=1920), 'accepted')        # the rejected report advanced no watermark

    def test_every_malformed_phase_field_is_rejected_whole_and_changes_nothing(self):
        bad = [dict(beat=4000, tick=None), dict(beat=None, tick=960), dict(beat=-1, tick=0), dict(beat=4000.0, tick=0), dict(beat=True, tick=0),
               dict(beat=4000, tick='x'), dict(beat=6001, tick=960), dict(pconf=1001, beat=4000, tick=960), dict(conf=-1)]
        for fields in bad:
            with self.subTest(fields):
                c = self.clock()
                self.put(c, 2000, beat=2000, tick=0)
                before = snap(c)
                self.assertEqual(self.put(c, 6000, **fields), 'MALFORMED')
                self.assertEqual(snap(c), before)

    def test_future_duplicate_and_out_of_order_reports_change_nothing(self):
        c = self.clock()
        self.put(c, 4000, beat=4000, tick=0)
        before = snap(c)
        self.assertEqual(self.put(c, 9000, beat=9000, tick=960, at=4100), 'FUTURE_CAPTURE')
        self.assertEqual(self.put(c, 4000, beat=4000, tick=0, at=6000), 'DUPLICATE')
        self.assertEqual(self.put(c, 3000, beat=3000, tick=0, at=6000), 'OUT_OF_ORDER')
        self.assertEqual(snap(c), before)
        self.assertEqual(self.put(c, 5000, beat=3999, tick=0), 'OUT_OF_ORDER')            # a beat older than an accepted beat: phase never goes backwards
        self.assertEqual(self.put(c, 5000, beat=4000, tick=960), 'MALFORMED')            # the same heard beat is not two musical positions
        self.assertEqual(snap(c), before)

    def test_a_repeated_historical_beat_never_maintains_measured_phase(self):
        """Before: reports with advancing timestamps and the SAME beat kept phase 'measured' with fresh evidence after ten seconds."""
        c = self.clock()
        self.put(c, 0, beat=0, tick=0)
        for cf in range(2000, 80000, 2000):
            self.assertEqual(self.put(c, cf, beat=0, tick=0), 'accepted')                 # tempo reports; the beat information is old
        v = c.evaluate(78000, 78000 * 1000 // RATE)
        self.assertTrue(v.fresh and v.state is S.TRACKING)                                # tempo is current
        self.assertEqual(v.phase, 'historical')                                           # phase is not
        self.assertFalse(D.phase_usable(v, True))
        self.assertGreater(v.phase_age_ms, POLICY.stale_ms)

    def test_a_stale_beat_with_fresh_tempo_reports_is_history_not_phase(self):
        c = self.clock()
        self.put(c, 20000, beat=0, tick=0)                                                # claims a beat heard 2.5 s ago (older than the bound)
        v = c.evaluate(20000, 2500)
        self.assertNotEqual(v.phase, 'measured')
        self.assertEqual(v.tempo_mbpm, BPM120)

    def test_legitimately_repeated_latest_beat_information_and_slow_tempo_are_allowed(self):
        """Reports every 250 ms naming the latest beat while beats are 1.5 s apart (40 BPM would be below the policy minimum: 60 BPM, 1 s)."""
        c = self.clock()
        mbpm = 60_000
        fpb = RATE * 60_000 // mbpm
        for f in range(0, 5 * fpb, 2000):
            k = f // fpb
            self.assertEqual(self.put(c, f, mbpm, beat=k * fpb, tick=k * 960), 'accepted')
            v = c.evaluate(f, f * 1000 // RATE)
            if f >= fpb:
                self.assertEqual(v.phase, 'measured', f)                                  # never required to carry a NEW beat in every report
        self.assertTrue(D.phase_usable(v, True))

    def test_tempo_and_phase_confidence_are_independent(self):
        c = self.clock()
        self.put(c, 2000, beat=2000, tick=0)
        self.assertEqual(c.evaluate(2000, 250).phase, 'measured')
        self.put(c, 4000, beat=4000, tick=960, pconf=100)                                 # phase confidence collapses; tempo confidence stays
        v = c.evaluate(4000, 500)
        self.assertEqual((v.state, v.tempo_source, v.phase), (S.TRACKING, 'live', 'historical'))
        self.assertEqual(self.put(c, 6000, beat=6000, tick=1920), 'accepted')
        self.assertEqual(c.evaluate(6000, 750).phase, 'measured')                         # genuinely fresh evidence recovers it

    def test_recovery_when_genuinely_fresh_phase_arrives_after_a_long_history(self):
        c = self.clock()
        self.put(c, 0, beat=0, tick=0)
        for cf in range(2000, 40000, 2000):
            self.put(c, cf, beat=0, tick=0)
        self.assertEqual(c.evaluate(38000, 4750).phase, 'historical')
        self.put(c, 40000, beat=40000, tick=10 * 960)
        v = c.evaluate(40000, 5000)
        self.assertEqual((v.phase, v.phase_disagreement), ('measured', False))

    def test_the_declared_relationship_and_the_evidence_scope_are_enforced(self):
        c = self.clock(ClockRelationship('unknown'))
        self.put(c, 2000, beat=2000, tick=0)
        self.assertEqual(c.evaluate(2000, 250).phase, 'untrusted')
        c = self.clock()
        before = snap(c)
        self.assertEqual(c.observe(est(2000, beat=2000, tick=0), c.scope + 1, 2000, 250), 'STALE_SCOPE')
        self.assertEqual(snap(c), before)

    def test_integrated_stale_beat_evidence_degrades_a_beat_layer_identically_at_every_block_size(self):
        def build():
            ctx = pre_go_ctx()
            ev = band(0, 4000, 2000) + [(f, est(f + OFF, BPM120, 900, beat=OFF, tick=0, pconf=900)) for f in range(4000, 90000, 2000)]
            pb, eng, plan = harness([free('f1', repeat=P.UntilStop(), bus='A'), adaptive('b1', B_, entries=EntryGrid(0, 1920, 100))],
                                    environment=env(items=ev, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO))
            self.assertTrue(pb.go().started)
            return pb
        traces = {}
        for block in (1, 997, 10000, 40000):
            pb = build()
            done = 0
            while done < 60000:
                step = min(block, 60000 - done)
                pb.advance(step)
                done += step
            traces[block] = [(e.frame, e.kind, e.layer_id, e.detail) for e in pb.log]
        self.assertEqual(len({tuple(t) for t in traces.values()}), 1)
        fb = [f for f, k, l, d in traces[1] if k == 'layer_timing' and l == 'b1' and d == 'fallback:tempo_without_phase']
        self.assertEqual(len(fb), 1)
        self.assertLessEqual(fb[0], 20008)                         # the repeated old beat bought no extra life: gone when its own freshness ended


# ---- F13 ------------------------------------------------------------------------------------------------------------------------
class F13PerLayerAnchorDisagreementTests(unittest.TestCase):
    def layers(self, limits=(50, 200), **kw):
        out = [free('f1', repeat=P.UntilStop(), bus='B')]
        for i, lim in enumerate(limits):
            out.append(adaptive(f'b{i + 1}', B_, entries=EntryGrid(0, 1920, 100), anchor=ProvisionalAnchor(0, 24000, lim),
                                opening=Opening(prior_allowed=True), bus='A', **kw))
        return out

    def run_(self, items, disagree, *, total=12000, step=None, **kw):
        ev = steady(4000, 200000, 2000, origin=disagree)
        return go(items, ev, total, prior=prior(), verified=VERIFIED, kinds=OE, **kw)

    def test_a_disagreement_below_the_global_limit_but_above_one_layers_limit_is_that_layers_fallback(self):
        """Before: the clock became measured and the layer limited to 50 frames stayed following with an 80-frame disagreement."""
        pb, eng, r = self.run_(self.layers((50, 200)), 80)
        st = pb.session.timing.layer_states()
        self.assertEqual(st, {'b1': 'fallback', 'b2': 'following'})
        self.assertEqual(pb.session.timing.clock.evaluate(12000, 1500).phase, 'measured')         # the shared transition itself still succeeded
        self.assertEqual(eng.state, State.PLAYING)
        self.assertEqual(pb.session.sched.layer_state('f1'), 'sounding')                           # free-running layers are independent

    def test_the_layer_that_exceeds_its_own_limit_falls_back_at_the_deterministic_frame(self):
        pb, eng, r = self.run_(self.layers((50, 200)), 80)
        fb = [f for f, d in states_of(pb, 'b1') if d.startswith('fallback')]
        self.assertEqual(len(fb), 1)
        self.assertEqual(fb[0], 4000)                      # at the arrival of the first measured phase, never later and never retrospectively
        self.assertEqual([d for f, d in states_of(pb, 'b2')][-1], 'following')

    def test_within_every_limit_all_layers_continue_on_measured_phase_immediate_convergence(self):
        pb, eng, r = self.run_(self.layers((100, 200)), 80)
        self.assertEqual(pb.session.timing.layer_states(), {'b1': 'following', 'b2': 'following'})

    def test_gradual_convergence_respects_each_layers_limit(self):
        pb, eng, r = self.run_(self.layers((200, 400)), 250)                                       # 250 > one bounded step: converges over several corrections
        self.assertEqual(pb.session.timing.layer_states(), {'b1': 'fallback', 'b2': 'following'})
        pb, eng, r = self.run_(self.layers((300, 400)), 250)
        self.assertEqual(pb.session.timing.layer_states(), {'b1': 'following', 'b2': 'following'})
        self.assertEqual(pb.session.timing.clock.evaluate(20000, 2500).phase_error_frames is not None, True)

    def test_an_optional_layer_is_omitted_by_its_own_strategy(self):
        opt = adaptive('b3', B_, importance=Importance.OPTIONAL, kind=FallbackKind.OMIT, entries=EntryGrid(0, 1920, 100),
                       anchor=ProvisionalAnchor(0, 24000, 50), opening=Opening(prior_allowed=True), bus='A')
        pb, eng, r = self.run_(self.layers((200,)) + [opt], 80)
        self.assertEqual(pb.session.timing.layer_states(), {'b1': 'following', 'b3': 'omitted'})

    def test_a_layer_without_an_anchor_enters_on_measured_phase_and_borrows_nothing(self):
        plain = adaptive('b9', B_, entries=EntryGrid(0, 1920, 100), opening=Opening(wait_frames=30000), offset=30000, bus='A')
        pb, eng, r = self.run_(self.layers((50, 200)) + [plain], 80, total=20000)
        st = pb.session.timing.layer_states()
        self.assertEqual((st['b1'], st['b2'], st['b9']), ('fallback', 'following', 'following'))
        self.assertGreaterEqual(starts(pb)['b9'], 4000)                                            # entered through reliable measured phase

    def test_anchor_expiry_is_preserved_per_layer(self):
        short = adaptive('b1', B_, entries=EntryGrid(0, 1920, 100), anchor=ProvisionalAnchor(0, 8000, 600), opening=Opening(prior_allowed=True), bus='A')
        long_ = adaptive('b2', B_, entries=EntryGrid(0, 1920, 100), anchor=ProvisionalAnchor(0, 32000, 600), opening=Opening(prior_allowed=True), bus='A')
        pb, eng, r = go([short, long_], (), 20000, prior=prior(), verified=VERIFIED, kinds=OE)
        self.assertEqual(pb.session.timing.layer_states(), {'b1': 'fallback', 'b2': 'following'})
        self.assertEqual(next(f for f, d in states_of(pb, 'b1') if d.startswith('fallback')), 8000)

    def test_the_outcome_is_identical_at_every_block_size_and_monotonic_origin(self):
        for origin in (0, 5000, 123_456):
            traces = []
            for block in (1, 7, 1000, 40000):
                pb, eng, plan = harness(self.layers((50, 200)), kinds=OE,
                                        environment=env(items=steady(4000, 200000, 2000, origin=80), prior=prior(), verified=VERIFIED, mono_at_go_ms=origin))
                self.assertTrue(pb.go().started)
                done = 0
                while done < 12000:
                    step = min(block, 12000 - done)
                    pb.advance(step)
                    done += step
                traces.append([(e.frame, e.kind, e.layer_id, e.detail) for e in pb.log])
            self.assertTrue(all(t == traces[0] for t in traces), origin)


from cue.schedule import degrade as D  # noqa: E402

if __name__ == '__main__':
    unittest.main()
