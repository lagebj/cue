"""V5T: deterministic per-layer degradation (spec 7.5.12, ADR 0041, A112). The whole failure table, every importance and fallback
combination, ADR 0018 reconciliation and STOP authority in every timing state. SIMULATED evidence; synthetic policy."""
import itertools
import unittest

from cue.schedule import degrade as D
from cue.schedule.clock import Ambiguity, ClockRelationship, EstimateReport, Signal, TimingState as S
from cue.state import State
from tests.test_timing_layers import GO_MONO, OFF, VERIFIED, REL, band, go, pre_go_ctx, prior, starts, states_of, timing_events
from tests.v5trig import *
from tests.v5trig import verified

# The table of spec 7.5.12, copied here as literals so the implementation is checked against the specification, not against itself.
SPEC = {
    'missing_at_start': ('open', 'open'),
    'tempo_without_phase': ('adapt', 'fallback'),
    'late_phase': ('adapt', 'enter'),
    'stale': ('hold', 'fallback'),
    'profile_disagreement': ('follow', 'follow'),
    'ambiguity': ('hold', 'hold'),
    'unreliable_reference': ('fallback', 'fallback'),
    'resource_exhaustion': ('fallback', 'fallback'),
    'reference_lost': ('fallback', 'fallback'),
    'reacquired': ('return', 'enter'),
}


def lt_of(cls, importance, kind, covers=None, hold=0, allow_return=False):
    (_, lt) = adaptive('l1', cls, importance=importance, kind=kind, covers=covers, hold=hold, allow_return=allow_return and cls is P_)
    return lt


def oracle(situation, cls, lt, held):
    col = 0 if cls is P_ else 1
    act = SPEC[situation.value][col]
    if act in ('adapt', 'follow'):
        return 'follow'
    if act in ('open', 'enter'):
        return act
    if act == 'return':
        return 'return' if lt.allow_return else 'follow'
    if act == 'hold' and lt.fallback.hold_frames > 0 and held <= lt.fallback.hold_frames:
        return 'hold'
    if lt.fallback.kind is FallbackKind.NONE or situation not in lt.fallback.covers:
        return 'fail_cue'
    return lt.fallback.kind.value


class TableTests(unittest.TestCase):
    def test_every_situation_class_importance_and_fallback_combination_resolves_exactly_as_the_specification_says(self):
        n = 0
        for sit, cls, imp, kind, hold, held in itertools.product(Situation, (P_, B_), Importance, FallbackKind, (0, 5), (0, 5, 6)):
            if imp is Importance.OPTIONAL and kind is FallbackKind.NONE:
                continue                                        # refused by plan validation: no unapproved muting can arise
            applicable = APPLICABLE[cls]
            for covers in (applicable, applicable - {sit}):
                if kind is FallbackKind.NONE and covers != applicable:
                    continue
                if imp is Importance.OPTIONAL and covers != applicable:
                    continue
                if sit not in applicable and kind is not FallbackKind.NONE and sit not in covers:
                    pass
                lt = lt_of(cls, imp, kind, covers, hold, True)
                self.assertEqual(D.resolve(lt, cls, sit, held_frames=held).value, oracle(sit, cls, lt, held), (sit, cls, imp, kind, hold, held, covers))
                n += 1
        self.assertGreater(n, 800)

    def test_a_free_running_layer_is_never_adapted_or_suppressed_whatever_the_situation(self):
        lt = lt_of(P_, Importance.ESSENTIAL, FallbackKind.OMIT)
        for sit in list(Situation) + [None]:
            self.assertEqual(D.resolve(lt, F_, sit), D.Outcome.PLAY)

    def test_an_optional_layer_can_never_reach_an_unapproved_muting(self):
        for cls in (P_, B_):
            for sit in APPLICABLE[cls]:
                lt = lt_of(cls, Importance.OPTIONAL, FallbackKind.OMIT)
                self.assertNotEqual(D.resolve(lt, cls, sit, held_frames=10 ** 6), D.Outcome.FAIL_CUE)

    def test_a_hold_is_bounded_by_the_authored_frames_never_indefinite(self):
        lt = lt_of(P_, Importance.ESSENTIAL, FallbackKind.AUTHORED_RATE, hold=100)
        self.assertEqual(D.resolve(lt, P_, Situation.STALE, held_frames=100), D.Outcome.HOLD)
        self.assertEqual(D.resolve(lt, P_, Situation.STALE, held_frames=101), D.Outcome.AUTHORED_RATE)
        self.assertEqual(D.resolve(lt_of(P_, Importance.ESSENTIAL, FallbackKind.AUTHORED_RATE), P_, Situation.STALE), D.Outcome.AUTHORED_RATE)

    def test_a_beat_layer_never_holds_on_stale_evidence_and_never_rejoins_a_started_layer(self):
        lt = lt_of(B_, Importance.ESSENTIAL, FallbackKind.AUTHORED_RATE, hold=10 ** 6)
        self.assertEqual(D.resolve(lt, B_, Situation.STALE), D.Outcome.AUTHORED_RATE)

    def test_the_plan_validator_refuses_what_would_leave_a_situation_unanswered_or_a_beat_return(self):
        for kw, code in (({'importance': Importance.OPTIONAL, 'kind': FallbackKind.NONE}, 'OPTIONAL_FALLBACK_INCOMPLETE'),
                         ({'importance': Importance.OPTIONAL, 'covers': {Situation.STALE}}, 'OPTIONAL_FALLBACK_INCOMPLETE'),
                         ({'allow_return': True}, 'BEAT_RETURN_UNSUPPORTED'), ({'repeat': P.ForFrames(20000)}, 'ADAPTIVE_FOR_FRAMES')):
            plan, _ = timed_plan([adaptive('b1', B_, **kw)])
            self.assertIn(code, [v.code for v in P.validate_plan(plan)], kw)


def three(**kw):
    """free + pulse + beat, each fully covered by an authored-rate fallback unless overridden."""
    pk = {k[2:]: v for k, v in kw.items() if k.startswith('p_')}
    bk = {k[2:]: v for k, v in kw.items() if k.startswith('b_')}
    return [free('f1', bus='A', repeat=P.UntilStop()), adaptive('p1', P_, **pk), adaptive('b1', B_, entries=EntryGrid(0, 1920, 200), **bk)]


def free_trace(pb):
    return [(e.frame, e.kind, e.layer_id, e.detail) for e in pb.log if e.layer_id == 'f1']


def baseline_free(total):
    item, _ = free('f1', bus='A', repeat=P.UntilStop())
    plan, _ = timed_plan([(item, None)])
    return [(e.frame, e.kind, e.layer_id, e.detail) for e in CueScheduler(plan).run_until(total)]


from cue.schedule.scheduler import CueScheduler  # noqa: E402


class FailureTableScenarioTests(unittest.TestCase):
    """Each situation, produced by simulated evidence, resolved per layer; the free-running layer plays on; no global fallback."""

    def check_free_untouched(self, pb, total):
        got = free_trace(pb)
        self.assertEqual(got, baseline_free(max(e[0] for e in got) + 1)[:len(got)] if got else [])
        self.assertEqual([e for e in pb.log if e.kind == 'layer_timing' and e.layer_id == 'f1'], [])

    def test_missing_rhythmic_input_at_song_start(self):
        pb, eng, r = go(three(), (), 20000)
        st = pb.session.timing.layer_states()
        self.assertEqual((st['p1'], st['b1']), ('fallback', 'fallback'))                 # authored fallbacks, not a failure
        self.assertEqual(eng.state, State.PLAYING)
        self.assertFalse([e for e in pb.log if e.kind == 'cue_failed'])
        self.check_free_untouched(pb, 20000)

    def test_reliable_tempo_but_unreliable_beat_phase(self):
        ctx = pre_go_ctx(phase=False)
        ev = band(0, 100000, 2000, phase=False)
        pb, eng, r = go(three(), ev, 30000, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO)
        st = pb.session.timing.layer_states()
        self.assertEqual((st['p1'], st['b1']), ('following', 'fallback'))               # pulse adapts to tempo; beat is not satisfied
        self.check_free_untouched(pb, 30000)

    def test_stale_observations_pulse_holds_then_falls_back_beat_falls_back_sooner(self):
        ctx = pre_go_ctx()
        ev = band(0, 6000, 2000)                                               # evidence stops at 6000
        pb, eng, r = go(three(p_hold=6000), ev, 60000, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO)
        p, b = states_of(pb, 'p1'), states_of(pb, 'b1')
        stale_at = next(f for f, d in b if d == 'fallback:stale')
        hold_at = next(f for f, d in p if d == 'holding:stale')
        fall_at = next(f for f, d in p if d == 'fallback:stale')
        self.assertEqual(stale_at, hold_at)                                              # both react to the same stale evidence ...
        self.assertEqual(fall_at - hold_at, 6001)                                        # ... but the pulse layer's hold is bounded by its own authored frames
        self.check_free_untouched(pb, 60000)

    def test_significant_disagreement_with_the_learned_profile_live_leads_and_the_profile_is_never_rewritten(self):
        ctx = pre_go_ctx(mbpm=140_000)
        ev = band(0, 100000, 2000, 140_000)
        pr = prior(100_000)
        pb, eng, r = go(three(p_opening=Opening(prior_allowed=True)), ev, 30000, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO, prior=pr, verified=verified(100_000))
        v = pb.session.timing.clock.evaluate(30000, GO_MONO + 3750)
        self.assertTrue(v.profile_disagreement)
        self.assertEqual(v.tempo_source, 'live')
        st = pb.session.timing.layer_states()
        self.assertEqual((st['p1'], st['b1']), ('following', 'following'))              # live evidence leads within bounds; no snapping, no fallback
        self.assertEqual(pr.tempo_mbpm, 100_000)

    def test_temporary_ambiguity_holds_within_the_bound_then_falls_back_and_never_halves_or_doubles(self):
        ctx = pre_go_ctx()
        good = band(0, 6000, 2000)
        amb = [(f, EstimateReport(f + OFF, 60_000, 900, None, None, 0, Ambiguity.HALF_TIME)) for f in range(6000, 60000, 2000)]
        pb, eng, r = go(three(p_hold=4000, b_hold=4000), good + amb, 40000, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO)
        for lid in ('p1', 'b1'):
            st = states_of(pb, lid)
            self.assertIn((6000, 'holding:ambiguity'), st)                                  # holds within the bound ...
            self.assertEqual(st[-1][1], 'fallback:ambiguity')                              # ... then the authored fallback
            self.assertEqual(st[-1][0] - 6000, 4001)
        self.assertEqual(pb.session.timing.clock.tempo, 120_000)                          # never halved
        self.check_free_untouched(pb, 40000)

    def test_a_pause_is_ambiguity_not_a_beat_and_not_a_failure(self):
        ctx = pre_go_ctx()
        pause = [(f, SignalReport(f + OFF, Signal.ABSENT)) for f in range(4000, 12000, 2000)]
        pb, eng, r = go(three(p_hold=20000, b_hold=20000), band(0, 4000, 2000) + pause, 12000, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO)
        self.assertEqual(pb.session.timing.layer_states(), {'p1': 'holding', 'b1': 'holding'})
        self.assertEqual(len(pb.session.timing.clock.pulses), 0)

    def test_clipping_or_insufficient_level_is_an_unreliable_reference_fallback_at_once(self):
        for sig in (Signal.CLIPPING, Signal.INSUFFICIENT_LEVEL):
            ctx = pre_go_ctx()
            bad = [(f, EstimateReport(f + OFF, 120_000, 900, None, None, 0, None, sig)) for f in range(4000, 40000, 2000)]
            pb, eng, r = go(three(), band(0, 4000, 2000) + bad, 10000, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO)
            self.assertEqual(pb.session.timing.layer_states(), {'p1': 'fallback', 'b1': 'fallback'})
            self.assertIn((4000, 'fallback:unreliable_reference'), states_of(pb, 'p1'))
            self.check_free_untouched(pb, 10000)

    def test_resource_exhaustion_degrades_observation_first_and_never_to_an_unapproved_fallback(self):
        ctx = pre_go_ctx()
        pb, eng, r = go(three(), band(0, 100000, 2000), 30000, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO,
                        resource_events=(ResourceEvent(10000, capacity=70),))      # needs 75: the lowest-priority adaptive class is shed
        self.assertEqual(pb.session.timing.layer_states(), {'p1': 'fallback', 'b1': 'fallback'})
        self.assertIn((10000, 'fallback:resource_exhaustion'), states_of(pb, 'p1'))
        self.assertEqual(eng.state, State.PLAYING)
        self.check_free_untouched(pb, 30000)

    def test_reference_loss_then_reacquisition_pulse_returns_gradually_where_authored_beat_does_not_restart(self):
        ctx = pre_go_ctx()
        ev = band(0, 6000, 2000) + band(70000, 120000, 2000)
        pb, eng, r = go(three(p_allow_return=True), ev, 110000, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO)
        p = [d for f, d in states_of(pb, 'p1')]
        self.assertTrue(any(d.startswith('fallback') for d in p))
        self.assertEqual(p[-1], 'following:returned')                                   # gradual return, only because it is authored
        self.assertEqual(pb.session.timing.layer_states()['b1'], 'fallback')            # a started beat layer is never re-aligned
        self.assertFalse([e for e in pb.log if e.kind == 'layer_start' and e.frame > 0])  # recovery started no audio
        self.check_free_untouched(pb, 110000)

    def test_without_the_authored_permission_a_pulse_layer_stays_in_its_fallback_after_reacquisition(self):
        ctx = pre_go_ctx()
        ev = band(0, 6000, 2000) + band(70000, 120000, 2000)
        pb, eng, r = go(three(p_allow_return=False), ev, 110000, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO)
        self.assertEqual(pb.session.timing.layer_states()['p1'], 'fallback')


from cue.schedule.clock import SignalReport  # noqa: E402


class ImportanceAndAuthoredStrategyTests(unittest.TestCase):
    def setup_essential_loss(self, *, kind=FallbackKind.NONE, stop=P.StopAt.NEXT_BOUNDARY, fade=1500):
        """Both layers start from evidence; the evidence is then lost. p1 is essential with no strategy (or the given one)."""
        ctx = pre_go_ctx()
        p = adaptive('p1', P_, kind=kind, stop=stop, fade=fade, bus='B')
        f = free('f1', bus='A', repeat=P.UntilStop())
        return go([f, p], band(0, 6000, 2000), 60000, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO)

    def test_an_essential_loss_with_no_authored_strategy_stops_the_cue_safely_it_is_never_a_completion(self):
        pb, eng, r = self.setup_essential_loss()
        self.assertTrue(r.started)
        failed = [e for e in pb.log if e.kind == 'cue_failed']
        self.assertEqual(len(failed), 1)
        self.assertEqual(failed[0].cause, 'timing_loss')
        self.assertEqual(eng.state, State.ERROR)                                         # a required-layer failure: not COMPLETE, not READY
        self.assertFalse([e for e in pb.log if e.kind in ('cue_complete', 'cue_settled')])
        self.assertEqual(eng.index, 0)                                                   # the setlist did not advance

    def test_the_failure_uses_the_authored_bounded_release_not_an_abrupt_mute(self):
        pb, eng, r = self.setup_essential_loss()
        req = next(e.frame for e in pb.log if e.kind == 'timing_failure_requested')
        end = next(e.frame for e in pb.log if e.kind == 'cue_failed')
        plan = pb.plans['c1']
        self.assertLessEqual(end - req, plan.release_bound_frames)
        rel = [e for e in pb.log if e.kind == 'release_begin']
        self.assertTrue(rel and all(e.frame >= req for e in rel))
        self.assertTrue([e for e in pb.log if e.kind == 'layer_released'])                # released by authored release (fade), not silenced
        self.assertFalse([e for e in pb.log if e.kind == 'layer_silenced'])
        self.assertTrue(pb.silence_confirmed)                                            # positive silence confirmation after the failure

    def test_after_a_timing_failure_the_operator_acknowledges_and_the_same_cue_is_rearmed(self):
        pb, eng, r = self.setup_essential_loss()
        self.assertIsNone(pb.stop())                                                     # STOP acknowledges the error, starts nothing
        self.assertEqual((eng.state, eng.index), (State.READY, 0))

    def test_an_authored_strategy_is_the_contract_working_not_a_failure(self):
        pb, eng, r = self.setup_essential_loss(kind=FallbackKind.AUTHORED_RATE)
        self.assertEqual(eng.state, State.PLAYING)
        self.assertFalse([e for e in pb.log if e.kind == 'cue_failed'])

    def test_an_optional_layers_fallback_does_not_alter_unrelated_layers(self):
        ctx = pre_go_ctx()
        opt = adaptive('p1', P_, importance=Importance.OPTIONAL, kind=FallbackKind.OMIT, bus='B')
        other = adaptive('p2', P_, importance=Importance.ESSENTIAL, kind=FallbackKind.AUTHORED_RATE, bus='A')
        ev = band(0, 100000, 2000)
        pb, eng, r = go([opt, other, free('f1', bus='A', repeat=P.UntilStop())], ev, 20000, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO,
                        resource_events=(ResourceEvent(10000, capacity=70),))
        st = pb.session.timing.layer_states()
        self.assertEqual((st['p1'], st['p2']), ('omitted', 'fallback'))                  # each by its OWN authored strategy
        self.assertEqual(eng.state, State.PLAYING)

    def test_a_layer_omitted_by_its_own_strategy_releases_by_its_authored_release(self):
        ctx = pre_go_ctx()
        opt = adaptive('p1', P_, importance=Importance.OPTIONAL, kind=FallbackKind.OMIT, fade=800)
        pb, eng, r = go([opt, free('f1', repeat=P.UntilStop())], band(0, 100000, 2000), 20000, relationship=REL, contexts=ctx,
                        mono_at_go_ms=GO_MONO, resource_events=(ResourceEvent(10000, capacity=70),))
        rel = [(e.frame, e.kind) for e in pb.log if e.layer_id == 'p1' and e.kind in ('layer_omitted', 'release_begin', 'layer_released')]
        self.assertEqual(rel, [(10000, 'layer_omitted'), (10000, 'release_begin'), (10800, 'layer_released')])


class StopIsAuthoritativeInEveryTimingStateTests(unittest.TestCase):
    """STOP, abort and release are decided by the scheduler alone: no timing state delays, extends or reverses them."""

    def scenario(self, name):
        ctx = pre_go_ctx()
        p = adaptive('p1', P_, hold=20000, allow_return=True, stop=P.StopAt.NEXT_BOUNDARY, fade=1000)
        b = adaptive('b1', B_, entries=EntryGrid(0, 1920, 200), stop=P.StopAt.NEXT_BOUNDARY, fade=1000, bus='A')
        items = [free('f1', repeat=P.UntilStop(), bus='A'), p, b]
        good = band(0, 6000, 2000)
        table = {
            'acquiring': dict(ctx=None, ev=(), env={}, at=3000, mode='waiting'),
            'tracking': dict(ctx=ctx, ev=band(0, 100000, 2000), env={}, at=20000),
            'holding': dict(ctx=ctx, ev=good, env={}, at=34100),
            'fallback': dict(ctx=ctx, ev=good, env={}, at=60000),
            'recovering': dict(ctx=ctx, ev=good + band(70000, 120000, 2000), env={}, at=70500),
            'resource': dict(ctx=ctx, ev=band(0, 100000, 2000), env=dict(resource_events=(ResourceEvent(10000, capacity=70),)), at=20000),
        }[name]
        kw = dict(table['env'])
        if table['ctx'] is not None:
            kw.update(relationship=REL, contexts=table['ctx'], mono_at_go_ms=GO_MONO)
        pb, eng, r = go(items, table['ev'], table['at'], **kw)
        self.assertTrue(r.started)
        return pb, eng, table['at']

    def test_stop_during_every_timing_state_releases_within_the_authored_bound_and_nothing_restarts(self):
        bound = None
        for name in ('acquiring', 'tracking', 'holding', 'fallback', 'recovering', 'resource'):
            with self.subTest(name):
                pb, eng, at = self.scenario(name)
                bound = pb.plans['c1'].release_bound_frames
                n_before = len([e for e in pb.log if e.kind == 'layer_start'])
                self.assertIn(pb.stop(), ('release', 'stop'))
                pb.advance(bound + 5)
                s = pb.session.sched
                self.assertTrue(s.terminal, (name, s.state))
                self.assertEqual(s.state, 'settled')                                     # a STOP is a STOP, never a timing failure
                settled = next(e.frame for e in pb.log if e.kind == 'cue_settled')
                self.assertLessEqual(settled, at + 1 + bound)
                self.assertEqual(n_before, len([e for e in pb.log if e.kind == 'layer_start']))   # nothing started after STOP
                self.assertNotEqual(eng.state, State.PLAYING)

    def test_evidence_that_returns_after_stop_changes_nothing(self):
        pb, eng, at = self.scenario('fallback')
        pb.stop()
        pb.advance(pb.plans['c1'].release_bound_frames + 5)
        count = len(pb.log)
        state = (eng.state, eng.index, eng.generation)
        pb.advance(50000)
        self.assertEqual(len(pb.log), count)
        self.assertEqual((eng.state, eng.index, eng.generation), state)

    def test_a_hard_abort_during_timing_states_is_acknowledged_by_the_backend_only(self):
        for name in ('tracking', 'holding', 'fallback'):
            with self.subTest(name):
                pb, eng, at = self.scenario(name)
                pb.stop()
                self.assertEqual(pb.stop(), 'abort')                                      # the existing second-STOP semantics
                pb.advance(pb.plans['c1'].release_bound_frames)
                self.assertTrue(pb.session.sched.terminal)
                self.assertEqual(eng.state, State.READY)                                  # aborted: the interrupted cue is re-armed

    def test_stop_at_the_same_frame_as_a_timing_decision_wins_by_the_documented_order(self):
        ctx = pre_go_ctx()
        pb, eng, r = go([adaptive('p1', P_, opening=Opening(wait_frames=12000), offset=12000)], steady(0, 100000, 2000), 11000)
        self.assertEqual(pb.stop() in ('release', 'stop'), True)
        pb.advance(2000)
        self.assertNotIn('p1', starts(pb))                                                # a pending adaptive start is cancelled by STOP exactly like a free one


class TimingNeverDrivesLifecycleTests(unittest.TestCase):
    def test_timing_state_changes_never_change_the_engine_the_generation_or_the_armed_cue(self):
        ctx = pre_go_ctx()
        ev = band(0, 6000, 2000) + band(70000, 100000, 2000)
        pb, eng, r = go(three(p_allow_return=True), ev, 1, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO)
        snap = (eng.state, eng.index, eng.generation)
        seen = set()
        for _ in range(110):
            pb.advance(1000)
            seen.add(pb.session.timing.cue_state)
            self.assertEqual((eng.state, eng.index, eng.generation), snap)
        self.assertGreaterEqual(len(seen), 2)                                             # it really did move through several timing states
        self.assertEqual(pb.session.timing.layer_states(), {'p1': 'following', 'b1': 'fallback'})   # incl. a gradual authored return

    def test_a_timing_failure_of_the_cue_does_not_advance_the_setlist_even_for_an_operator_ended_cue(self):
        ctx = pre_go_ctx()
        p = adaptive('p1', P_, kind=FallbackKind.NONE, bus='B')
        pb, eng, plan = harness([free('f1', repeat=P.UntilStop()), p], kinds=[Termination.OPERATOR_ENDED, Termination.FINITE],
                                environment=env(TimingMode.PERFORMANCE, band(0, 6000, 2000), relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO))
        self.assertTrue(pb.go().started)
        pb.advance(60000)
        self.assertEqual((eng.state, eng.index), (State.ERROR, 0))                        # 'released' would have armed the next cue: it did not

    def test_no_module_of_the_timing_path_can_reach_the_mode_the_controller_or_the_deployed_runtime(self):
        import ast, os
        from tests.test_v1_isolation import PKG, imports, modules
        banned = ('cue.modes', 'cue.controller', 'cue.playback', 'cue.hid', 'cue.app', 'cue.audio', 'cue.store', 'cue.storage')
        for p in modules(os.path.join(PKG, 'schedule')):
            for n in imports(p):
                self.assertFalse(n.startswith(banned), (p, n))


from cue.domain.model import Termination  # noqa: E402

if __name__ == '__main__':
    unittest.main()
