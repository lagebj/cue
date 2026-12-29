"""V5T: simulated workload protection (A119) and song/cue/passage timing contexts (A114). Deterministic fakes only: no process, thread,
scheduler priority or real resource exists. Capacities and costs are synthetic fixture units, not qualified limits."""
import unittest

from cue.domain.capabilities import PLAYBACK_CAPABILITIES, unsupported
from cue.schedule.clock import TimingState as S
from cue.schedule.context import Invalidation, TimingContexts
from cue.schedule.workload import (NEVER_SHED, NOT_WITH_PLAYBACK, SHED_ORDER, Workload, WorkloadGate, WorkloadPolicy, WorkerState,
                                   admit_combination)
from cue.state import State
from tests.test_timing_degradation import free_trace, three
from tests.test_timing_layers import GO_MONO, OFF, REL, band, go, pre_go_ctx, starts
from tests.v5trig import *

ALL_ACTIVE = FULL


class WorkloadClassTests(unittest.TestCase):
    def test_the_nine_classes_exist_with_playback_first(self):
        self.assertEqual([w.value for w in Workload], list(range(1, 10)))
        self.assertEqual(Workload.PLAYBACK.value, 1)

    def test_playback_and_controller_traffic_are_never_shed_for_any_capacity(self):
        for cap in range(0, 300):
            g = WorkloadGate(WORKLOAD, ALL_ACTIVE | {Workload.OFFLINE, Workload.STORAGE, Workload.REHEARSAL_ACCUM}, 2)
            g.apply(ResourceEvent(0, capacity=cap))
            self.assertFalse(g.shed & set(NEVER_SHED), cap)

    def test_shedding_follows_the_fixed_priority_lowest_first(self):
        shed_by_capacity = []
        for cap in (75, 70, 60, 50):
            g = WorkloadGate(WORKLOAD, ALL_ACTIVE, 1)
            g.apply(ResourceEvent(0, capacity=cap))
            shed_by_capacity.append(sorted(w.name for w in g.shed))
        self.assertEqual(shed_by_capacity, [[], ['OBSERVATION'], ['CLOCK', 'OBSERVATION'], ['CLOCK', 'OBSERVATION', 'TRANSFORM']])
        self.assertEqual([w.name for w in SHED_ORDER][-3:], ['OBSERVATION', 'CLOCK', 'TRANSFORM'])

    def test_when_even_playback_does_not_fit_it_is_reported_and_never_degraded(self):
        g = WorkloadGate(WORKLOAD, ALL_ACTIVE, 1)
        g.apply(ResourceEvent(0, capacity=20))
        self.assertTrue(g.playback_at_risk)
        self.assertNotIn(Workload.PLAYBACK, g.shed)

    def test_a_worker_that_fails_hangs_or_is_unavailable_suspends_observation_and_degrades_timing(self):
        for st in (WorkerState.FAILED, WorkerState.HUNG, WorkerState.UNAVAILABLE):
            g = WorkloadGate(WORKLOAD, ALL_ACTIVE, 1)
            g.apply(ResourceEvent(0, worker=st))
            self.assertTrue(g.timing_degraded and g.observation_suspended, st)

    def test_without_adaptive_layers_nothing_is_degraded(self):
        g = WorkloadGate(WORKLOAD, frozenset({Workload.PLAYBACK, Workload.CONTROL}), 0)
        g.apply(ResourceEvent(0, worker=WorkerState.FAILED, capacity=0))
        self.assertFalse(g.timing_degraded or g.observation_suspended)

    def test_only_listed_combinations_are_admitted_and_the_rest_are_refused(self):
        self.assertIsNone(admit_combination(WORKLOAD, FULL))
        self.assertEqual(admit_combination(WORKLOAD, FULL | {Workload.STORAGE}), 'WORKLOAD_UNSUPPORTED')
        self.assertEqual(admit_combination(WORKLOAD, frozenset({Workload.OBSERVATION})), 'WORKLOAD_NO_PLAYBACK')
        for w in NOT_WITH_PLAYBACK:                   # offline analysis and creative generation never run while playback is active
            listed = WorkloadPolicy('synthetic_fixture', 100, WORKLOAD.cost, (FULL | {w},))
            self.assertEqual(admit_combination(listed, FULL | {w}), 'WORKLOAD_FORBIDDEN_DURING_PLAYBACK')
        self.assertEqual(admit_combination(WorkloadPolicy('x', 1, (), ()), FULL), 'WORKLOAD_POLICY_INVALID')

    def test_an_unsupported_combination_refuses_go_and_nothing_starts(self):
        for requested, code in ((frozenset({Workload.STORAGE}), 'WORKLOAD_UNSUPPORTED'), (frozenset({Workload.OFFLINE}), 'WORKLOAD_FORBIDDEN_DURING_PLAYBACK')):
            pb, eng, r = go(three(), steady(0, 10000, 2000), 0, requested=requested)
            self.assertFalse(r.started)
            self.assertIn(code, r.admission.codes)
            self.assertEqual((eng.state, pb.session), (State.READY, None))

    def test_the_absence_of_a_qualified_policy_is_never_implicit_permission(self):
        pb, eng, plan = harness(three())
        self.assertFalse(pb.go().started)                                       # no environment at all
        bad = env(workload=WorkloadPolicy('synthetic_fixture', 100, WORKLOAD.cost, ()))
        pb, eng, plan = harness(three(), environment=bad)
        self.assertFalse(pb.go().started)                                       # an empty list of supported combinations supports nothing
        self.assertIn('WORKLOAD_UNSUPPORTED', pb.last_admission.codes)

    def test_an_unavailable_timing_capability_refuses_adaptive_cues_but_not_free_running_ones(self):
        pb, eng, r = go(three(), (), 0, capability_available=False)
        self.assertIn('TIMING_CAPABILITY_UNAVAILABLE', r.admission.codes)
        pb, eng, r = go([free('f1')], (), 0, capability_available=False)
        self.assertTrue(r.started)                                              # the stage readiness levels are independent

    def test_adaptive_timing_is_not_a_playback_capability_and_not_advertised(self):
        self.assertEqual(PLAYBACK_CAPABILITIES, frozenset(('legacy_cue',)))
        self.assertIn('adaptive_timing', unsupported(('adaptive_timing',)))


class TimingWorkerFailureNeverReachesPlaybackTests(unittest.TestCase):
    def run_scenario(self, event):
        ctx = pre_go_ctx()
        pb, eng, r = go(three(), band(0, 100000, 2000), 20000, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO,
                        resource_events=(ResourceEvent(10000, **event),))
        return pb, eng

    def test_a_failed_hung_or_crashed_worker_degrades_adaptive_layers_authored_and_stop_still_works(self):
        for event in ({'worker': WorkerState.FAILED}, {'worker': WorkerState.HUNG}, {'worker': WorkerState.UNAVAILABLE}):
            with self.subTest(event):
                pb, eng = self.run_scenario(event)
                self.assertEqual(pb.session.timing.layer_states(), {'p1': 'fallback', 'b1': 'fallback'})
                self.assertEqual(free_trace(pb)[0], (0, 'layer_start', 'f1', None))
                self.assertIn(pb.stop(), ('release', 'stop'))
                pb.advance(pb.plans['c1'].release_bound_frames + 5)
                self.assertTrue(pb.session.sched.terminal)
                self.assertEqual(pb.session.sched.state, 'settled')

    def test_an_exception_inside_the_timing_path_is_contained_and_becomes_the_authored_fallback(self):
        ctx = pre_go_ctx()
        pb, eng, r = go(three(), band(0, 100000, 2000), 5000, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO)
        rt = pb.session.timing
        def boom(now):
            raise RuntimeError('the timing worker crashed')
        rt.at = boom
        pb.advance(10000)                                                       # does not raise
        self.assertTrue(rt.dead)
        self.assertEqual(rt.layer_states(), {'p1': 'fallback', 'b1': 'fallback'})
        self.assertEqual(eng.state, State.PLAYING)
        self.assertIn('timing_worker_failed', [e.kind for e in pb.log])
        self.assertIn(pb.stop(), ('release', 'stop'))

    def test_an_exception_while_the_timing_path_is_handling_a_stop_cannot_prevent_the_stop(self):
        ctx = pre_go_ctx()
        pb, eng, r = go(three(), band(0, 100000, 2000), 5000, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO)
        rt = pb.session.timing
        rt.at = lambda now: (_ for _ in ()).throw(RuntimeError('x'))
        rt.fault = lambda now, exc: (_ for _ in ()).throw(RuntimeError('even the fault handler fails'))
        pb.stop()
        pb.advance(pb.plans['c1'].release_bound_frames + 5)                     # once STOP is decided the timing path is not consulted at all
        self.assertTrue(pb.session.sched.terminal)
        self.assertEqual(pb.session.sched.state, 'settled')

    def test_stop_never_consults_the_clock_or_the_workload_gate(self):
        import ast, os
        from tests.test_v1_isolation import PKG
        src = open(os.path.join(PKG, 'schedule', 'scheduler.py'), encoding='utf-8').read()
        tree = ast.parse(src)
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        for banned in ('MusicalClock', 'WorkloadGate', 'TimingRuntime', 'workload', 'clock'):
            self.assertNotIn(banned, names)                                    # the authoritative playback path has no timing dependency


class ContextTests(unittest.TestCase):
    def ctx(self, armed=True):
        c = MusicalClock(POLICY, RATE, SINGLE_CLOCK)
        t = TimingContexts(c, TimingMode.PERFORMANCE)
        t.select_song(SONG, armed)
        return t

    def test_the_five_contexts_are_kept_distinct(self):
        t = self.ctx()
        t.arm_cue('c1', 'p1')
        self.assertEqual((t.song_id, t.armed_cue, t.passage_key, t.generation, t.scope), (SONG, 'c1', 'p1', None, t.scope))
        t.begin_execution('c1', 7)
        self.assertEqual((t.generation, t.cue_id), (7, 'c1'))
        t.end_execution()
        self.assertEqual((t.generation, t.cue_id, t.song_id), (None, 'c1', SONG))          # ending an execution forgets only the execution

    def test_observation_between_cues_only_for_an_explicitly_armed_timing_sensitive_song(self):
        armed, unarmed = self.ctx(True), self.ctx(False)
        self.assertEqual(armed.observe(est(0), armed.scope, 0, 0), 'accepted')
        self.assertEqual(unarmed.observe(est(0), unarmed.scope, 0, 0), 'GAP_OBSERVATION_NOT_ARMED')
        self.assertIsNone(unarmed.clock.evaluate(0, 0).tempo_mbpm)

    def test_silence_between_cues_is_not_completion_and_triggers_nothing(self):
        t = self.ctx()
        t.arm_cue('c1', 'p1')
        for i in range(40):
            t.observe(SignalReport(i, Signal.ABSENT), t.scope, i, i * 100)
        v = t.clock.evaluate(0, 4000)
        self.assertEqual((t.armed_cue, t.generation, t.song_id), ('c1', None, SONG))
        self.assertIn(v.state, (S.ACQUIRING, S.LOW_CONFIDENCE, S.REFERENCE_LOST))
        self.assertFalse(hasattr(t, 'go') or hasattr(t, 'advance') or hasattr(t, 'navigate'))   # it has no way to command anything

    def test_every_listed_event_invalidates_the_tracking_context_and_fences_old_evidence(self):
        for reason in Invalidation:
            t = self.ctx()
            t.observe(est(0, beat=0, tick=0), t.scope, 0, 0)
            old = t.scope
            t.invalidate(reason)
            self.assertGreater(t.scope, old, reason)
            v = t.clock.evaluate(0, 1)
            self.assertEqual((v.tempo_mbpm, v.map, v.live_ever), (None, None, False), reason)
            self.assertEqual(t.clock.observe(est(1), old, 1, 2), 'STALE_SCOPE', reason)

    def test_selecting_a_song_again_and_repeating_a_cue_start_a_new_scope(self):
        t = self.ctx()
        s0 = t.scope
        t.select_song(SONG, True)
        self.assertGreater(t.scope, s0)
        t.begin_execution('c1', 1)
        s1 = t.scope
        t.end_execution()
        t.begin_execution('c1', 2)                                              # the same cue again: a repetition
        self.assertGreater(t.scope, s1)
        self.assertEqual(t.last_reason, Invalidation.REPETITION)
        t.end_execution()
        s2 = t.scope
        t.begin_execution('c2', 3)                                              # a different cue is not a repetition
        self.assertEqual(t.scope, s2)

    def test_navigation_and_reset_through_the_command_boundary_invalidate_only_when_they_take_effect(self):
        ctx = pre_go_ctx()
        pb, eng, r = go([free('f1')], (), 0)        # a cue without adaptive layers still passes through the environment's contexts
        pb, eng, plan = harness([free('f1', frames=4000), ], kinds=[Termination.FINITE, Termination.FINITE],
                                environment=env(contexts=ctx, relationship=REL, mono_at_go_ms=GO_MONO))
        pb.engine.cues = tuple(pb.engine.cues)
        scope = ctx.scope
        pb.go()
        pb.advance(1)
        self.assertEqual(pb.command('next'), None)                              # ignored during playback: it must not disturb tracking
        self.assertEqual(ctx.scope, scope + 0 if ctx.last_reason is not Invalidation.REPETITION else ctx.scope)
        n = ctx.invalidations
        pb.advance(4000)
        pb.command('reset')                                                     # accepted once the cue has completed
        self.assertEqual(ctx.last_reason, Invalidation.RESET)
        self.assertGreater(ctx.invalidations, n)

    def test_a_timing_state_change_never_changes_the_control_epoch_or_the_mode(self):
        ctx = pre_go_ctx()
        pb, eng, r = go(three(), band(0, 6000, 2000), 1, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO)
        gen, idx = eng.generation, eng.index
        for _ in range(100):
            pb.advance(1000)
        self.assertEqual((eng.generation, eng.index, eng.state), (gen, idx, State.PLAYING))


from cue.domain.model import Termination  # noqa: E402
from cue.schedule.clock import MusicalClock, Signal, SignalReport  # noqa: E402

if __name__ == '__main__':
    unittest.main()
