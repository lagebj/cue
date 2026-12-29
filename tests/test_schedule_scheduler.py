"""V5: the authoritative sample-frame scheduler (tests 1-10, 14-15, 17, 38, 40-41). Expected frames are computed by hand."""
import gc
import unittest
import weakref
from dataclasses import replace

from cue.schedule import plan as P
from cue.schedule.scheduler import CueScheduler, LateCommand
from tests.schedrig import DIGEST, ilo, loop, make, one_shot, ramp, run_blocks, trace


def play(plan, until, stops=(), aborts=(), start_gen=0):
    s = CueScheduler(plan, start_gen)
    out = []
    for f in stops:
        s.stop(f)
    for f in aborts:
        s.abort(f)
    out += s.run_until(until)
    return trace(out), s


class FiniteSchedulingTests(unittest.TestCase):
    def test_1_single_layer_finite_cue(self):
        plan, _ = make([one_shot('l1', 20)])
        ev, s = play(plan, 100)
        self.assertEqual(ev, [(0, 'layer_start', 'l1', None), (20, 'layer_end', 'l1', None), (20, 'cue_complete', None, None)])
        self.assertTrue(s.terminal)
        self.assertEqual(s.queued, 0)

    def test_2_simultaneous_layers_share_one_timeline_and_3_independent_buses(self):
        plan, _ = make([one_shot('l1', 20, bus='A', aid='a1'), loop('l2', repeat=P.Times(3), bus='B', aid='a2')])
        ev, _ = play(plan, 100)
        self.assertEqual(ev, [(0, 'layer_start', 'l1', None), (0, 'layer_start', 'l2', None), (10, 'seam', 'l2', 'loop:1'),
                              (20, 'layer_end', 'l1', None), (20, 'seam', 'l2', 'loop:2'), (30, 'layer_end', 'l2', None),
                              (30, 'cue_complete', None, None)])

    def test_the_bus_never_changes_the_timing(self):
        a, _ = make([one_shot('l1', 20, bus='A'), loop('l2', repeat=P.Times(3), bus='A')])
        b, _ = make([one_shot('l1', 20, bus='B'), loop('l2', repeat=P.Times(3), bus='A')])
        self.assertEqual(play(a, 100)[0], play(b, 100)[0])

    def test_4_fixed_offset_starts_and_5_silence_between_layers(self):
        plan, _ = make([one_shot('l1', 5, aid='a1'), one_shot('l2', 5, offset=12, aid='a2')])
        s = CueScheduler(plan)
        s.run_until(8)
        self.assertEqual(s.phase, 'silent')                  # nothing sounds, but a required start is pending: not complete
        self.assertFalse(s.terminal)
        ev = trace(s.run_until(100))
        self.assertEqual(ev, [(12, 'layer_start', 'l2', None), (17, 'layer_end', 'l2', None), (17, 'cue_complete', None, None)])

    def test_silence_before_the_first_layer(self):
        plan, _ = make([one_shot('l1', 5, offset=9)])
        s = CueScheduler(plan)
        self.assertEqual(s.run_until(9), ())
        self.assertEqual(s.phase, 'silent')
        self.assertEqual(trace(s.run_until(10)), [(9, 'layer_start', 'l1', None)])
        self.assertEqual(s.phase, 'sounding')

    def test_a_cue_without_layers_is_deliberate_silence_that_completes_at_once(self):
        from cue.domain.model import Cue, Termination
        plan, _ = make([one_shot('l1')])
        plan = replace(plan, cue=Cue('c1', 'x', Termination.FINITE, ()), layers=(), assets=())
        ev, s = play(plan, 5)
        self.assertEqual(ev, [(0, 'cue_complete', None, None)])


class LoopTests(unittest.TestCase):
    def test_6_finite_loop_by_count_ends_exactly_after_the_last_cycle(self):
        plan, _ = make([loop('l2', 0, 10, P.Times(3))])
        self.assertEqual(play(plan, 99)[0], [(0, 'layer_start', 'l2', None), (10, 'seam', 'l2', 'loop:1'), (20, 'seam', 'l2', 'loop:2'),
                                             (30, 'layer_end', 'l2', None), (30, 'cue_complete', None, None)])

    def test_finite_loop_by_duration_cuts_the_last_cycle_at_the_duration(self):
        plan, _ = make([loop('l2', 0, 10, P.ForFrames(25))])
        self.assertEqual([e for e in play(plan, 99)[0] if e[1] != 'layer_start'],
                         [(10, 'seam', 'l2', 'loop:1'), (20, 'seam', 'l2', 'loop:2'), (25, 'layer_end', 'l2', None), (25, 'cue_complete', None, None)])

    def test_a_duration_that_is_an_exact_multiple_has_no_seam_at_its_end(self):
        plan, _ = make([loop('l2', 0, 10, P.ForFrames(20))])
        self.assertEqual([e for e in play(plan, 99)[0] if e[1] == 'seam'], [(10, 'seam', 'l2', 'loop:1')])

    def test_the_source_position_wraps_at_the_loop_region(self):
        plan, _ = make([loop('l2', 3, 8, P.Times(3))])
        spec = plan.layers[0]
        self.assertEqual([P.source_frame(spec, t) for t in (0, 4, 5, 6, 9, 10, 14, 15)], [3, 7, 3, 4, 7, 3, 7, None])

    def test_7_indefinite_loop_keeps_the_cue_active_without_a_timeline(self):
        plan, _ = make([loop('l2', 0, 10)])
        s = CueScheduler(plan)
        n = 0
        for block in range(1, 200):
            n += len(s.run_until(block * 1000))
            self.assertEqual(s.queued, 1)                    # one live event, however long the cue runs
        self.assertFalse(s.terminal)
        self.assertEqual(n, 1 + 19899)                       # a start and one seam per cycle, none retained by the scheduler
        self.assertEqual(s.phase, 'sounding')

    def test_an_indefinite_layer_outlives_a_finished_finite_layer(self):
        plan, _ = make([one_shot('l1', 5, aid='a1'), loop('l2', aid='a2')])
        ev, s = play(plan, 200)
        self.assertIn((5, 'layer_end', 'l1', None), ev)
        self.assertNotIn('cue_complete', [e[1] for e in ev])
        self.assertFalse(s.terminal)

    def test_8_intro_loop_outro_boundaries(self):
        plan, _ = make([ilo(intro=(0, 4), loop_=(4, 10), fade=3)])
        ev, _ = play(plan, 40)
        self.assertEqual([e for e in ev if e[1] == 'seam'], [(4, 'seam', 'l3', 'intro_end'), (10, 'seam', 'l3', 'loop:1'),
                                                             (16, 'seam', 'l3', 'loop:2'), (22, 'seam', 'l3', 'loop:3'),
                                                             (28, 'seam', 'l3', 'loop:4'), (34, 'seam', 'l3', 'loop:5')])
        spec = plan.layers[0]
        self.assertEqual([P.source_frame(spec, t) for t in (0, 3, 4, 9, 10, 15, 16)], [0, 3, 4, 9, 4, 9, 4])

    def test_an_intro_loop_outro_without_an_intro_starts_in_the_loop(self):
        plan, _ = make([ilo(intro=None, loop_=(2, 8), repeat=P.Times(2))])
        ev, _ = play(plan, 99)
        self.assertEqual([(e[0], e[1]) for e in ev], [(0, 'layer_start'), (6, 'seam'), (12, 'layer_end'), (12, 'cue_complete')])


class StopBehaviourTests(unittest.TestCase):
    """#14 stop during intro, #15 stop near a loop seam, plus the boundary rules."""

    def settle(self, plan, stop_at, until=200):
        s = CueScheduler(plan)
        s.stop(stop_at)
        return trace(s.run_until(until)), s

    def test_stop_before_the_intro_has_completed_waits_for_the_intro_end(self):
        plan, _ = make([ilo(fade=3)])
        ev, s = self.settle(plan, 2)
        self.assertEqual(ev, [(0, 'layer_start', 'l3', None), (2, 'stop_requested', None, None), (4, 'release_begin', 'l3', 'boundary'),
                              (7, 'layer_released', 'l3', None), (7, 'cue_settled', None, 'released')])
        self.assertEqual(s.state, 'settled')

    def test_stop_exactly_at_the_intro_to_loop_boundary_releases_there_without_a_seam(self):
        plan, _ = make([ilo(fade=3)])
        ev, _ = self.settle(plan, 4)
        self.assertEqual(ev[1:], [(4, 'stop_requested', None, None), (4, 'release_begin', 'l3', 'boundary'),
                                  (7, 'layer_released', 'l3', None), (7, 'cue_settled', None, 'released')])

    def test_stop_during_the_loop_waits_for_the_next_seam(self):
        plan, _ = make([ilo(fade=3)])
        ev, _ = self.settle(plan, 7)
        self.assertEqual(ev[2:], [(7, 'stop_requested', None, None), (10, 'release_begin', 'l3', 'boundary'),
                                  (13, 'layer_released', 'l3', None), (13, 'cue_settled', None, 'released')])

    def test_stop_exactly_on_a_loop_seam_belongs_to_the_release_not_to_a_new_cycle(self):
        plan, _ = make([ilo(fade=3)])
        ev, _ = self.settle(plan, 10)
        self.assertNotIn((10, 'seam', 'l3', 'loop:1'), ev)
        self.assertIn((10, 'release_begin', 'l3', 'boundary'), ev)

    def test_stop_one_frame_either_side_of_a_seam(self):
        plan, _ = make([ilo(fade=3)])
        before, _ = self.settle(plan, 9)
        after, _ = self.settle(plan, 11)
        self.assertIn((10, 'release_begin', 'l3', 'boundary'), before)
        self.assertIn((16, 'release_begin', 'l3', 'boundary'), after)

    def test_immediate_release_starts_at_the_stop_frame_and_supersedes_the_seam(self):
        plan, _ = make([ilo(stop=P.StopAt.IMMEDIATE, fade=3)])
        ev, _ = self.settle(plan, 7)
        self.assertEqual(ev[2:], [(7, 'stop_requested', None, None), (7, 'release_begin', 'l3', 'immediate'),
                                  (10, 'layer_released', 'l3', None), (10, 'cue_settled', None, 'released')])
        self.assertNotIn('seam', [e[1] for e in ev if e[0] >= 7])

    def test_an_authored_outro_is_the_release_and_has_its_own_length(self):
        plan, _ = make([ilo(outro=(10, 14))])
        ev, _ = self.settle(plan, 7)
        self.assertEqual(ev[-3:], [(10, 'release_begin', 'l3', 'boundary'), (14, 'layer_released', 'l3', None), (14, 'cue_settled', None, 'released')])

    def test_a_finite_loop_whose_next_boundary_is_its_natural_end_ends_naturally(self):
        plan, _ = make([ilo(repeat=P.Times(2), fade=3)])          # intro 4 + 2 * 6 = 16
        ev, _ = self.settle(plan, 12)
        self.assertEqual(ev[-3:], [(12, 'stop_requested', None, None), (16, 'layer_end', 'l3', None), (16, 'cue_settled', None, 'stopped')])

    def test_early_stop_of_a_finite_one_shot_releases_within_the_content(self):
        plan, _ = make([one_shot('l1', 20, fade=10)])
        ev, _ = self.settle(plan, 15)
        self.assertEqual(ev[-3:], [(15, 'release_begin', 'l1', 'immediate'), (20, 'layer_end', 'l1', None), (20, 'cue_settled', None, 'stopped')])

    def test_a_second_stop_during_release_changes_nothing(self):
        plan, _ = make([ilo(fade=3)])
        once = CueScheduler(plan)
        once.stop(7)
        want = trace(once.run_until(60))
        twice = CueScheduler(plan)
        twice.stop(7)
        got = trace(twice.run_until(11))
        twice.stop(11)
        got += trace(twice.run_until(60))
        self.assertEqual(got, want)

    def test_the_release_never_exceeds_the_authored_bound(self):
        plan, _ = make([ilo(fade=3), loop('l2', stop=P.StopAt.IMMEDIATE, fade=9)], bound=400)
        worst = max(P.worst_release_frames(l) for l in plan.layers)
        for stop in range(0, 60):
            ev, s = self.settle(plan, stop)
            settled = [e for e in ev if e[1] == 'cue_settled'][0][0]
            self.assertLessEqual(settled - stop, worst, stop)
            self.assertLessEqual(settled, s.release_deadline)


class CancellationAndOrderTests(unittest.TestCase):
    def test_17_stop_cancels_every_delayed_start_permanently(self):
        plan, _ = make([one_shot('l1', 20, aid='a1'), one_shot('l2', 5, offset=50, aid='a2'), one_shot('l3', 5, offset=70, aid='a3')])
        ev, s = play(plan, 5000, stops=(5,))
        self.assertEqual([e for e in ev if e[1] == 'layer_cancelled'], [(5, 'layer_cancelled', 'l2', None), (5, 'layer_cancelled', 'l3', None)])
        self.assertNotIn('layer_start', [e[1] for e in ev if e[2] in ('l2', 'l3')])
        self.assertEqual((s.state, s.queued), ('settled', 0))

    def test_abort_and_failure_cancel_delayed_starts_too(self):
        plan, _ = make([loop('l2', aid='a2'), one_shot('l1', 5, offset=50, aid='a1')])
        for how in ('abort', 'fail'):
            s = CueScheduler(plan)
            getattr(s, how)(*((5,) if how == 'abort' else (None, 5, 'x')))
            ev = trace(s.run_until(10000))
            self.assertIn((5, 'layer_cancelled', 'l1', None), ev, how)
            self.assertNotIn((50, 'layer_start', 'l1', None), ev)
            self.assertEqual(s.queued, 0)

    def test_a_stop_on_the_frame_a_start_is_due_cancels_that_start(self):
        plan, _ = make([one_shot('l1', 20, aid='a1'), one_shot('l2', 5, offset=10, aid='a2')])
        ev, _ = play(plan, 100, stops=(10,))
        self.assertNotIn((10, 'layer_start', 'l2', None), ev)
        self.assertIn((10, 'layer_cancelled', 'l2', None), ev)

    def test_a_layer_ending_on_the_stop_frame_ended_naturally_first(self):
        plan, _ = make([one_shot('l1', 20)])
        ev, s = play(plan, 100, stops=(20,))
        self.assertEqual(ev[-2:], [(20, 'layer_end', 'l1', None), (20, 'cue_complete', None, None)])
        self.assertEqual(s.state, 'complete')

    def test_an_end_precedes_a_start_on_the_same_frame_in_plan_order(self):
        plan, _ = make([one_shot('l1', 10, aid='a1'), one_shot('l2', 5, offset=10, aid='a2'), one_shot('l3', 5, offset=10, aid='a3')])
        ev, _ = play(plan, 100)
        self.assertEqual([e[:3] for e in ev if e[0] == 10], [(10, 'layer_end', 'l1'), (10, 'layer_start', 'l2'), (10, 'layer_start', 'l3')])

    def test_command_frames_must_not_precede_processed_frames(self):
        plan, _ = make([loop('l2')])
        s = CueScheduler(plan)
        s.run_until(10)
        with self.assertRaises(LateCommand):
            s.stop(9)
        self.assertTrue(s.stop(10))

    def test_41_invalid_or_overflowing_frame_values_are_refused(self):
        plan, _ = make([loop('l2')])
        s = CueScheduler(plan)
        for bad in (-1, 1.5, True, None, '3', P.MAX_FRAMES + 1):
            for call in (s.run_until, s.stop, s.abort):
                with self.assertRaises(ValueError, msg=(call.__name__, bad)):
                    call(bad)
        with self.assertRaises(KeyError):
            s.fail('ghost', 1, 'x')
        self.assertEqual(s.position, 0)

    def test_commands_after_a_terminal_state_do_nothing(self):
        plan, _ = make([one_shot('l1', 5)])
        s = CueScheduler(plan)
        s.run_until(10)
        self.assertEqual((s.stop(10), s.abort(10), s.fail(None, 10, 'x')), (False, False, False))


class ReplayAndBlockTests(unittest.TestCase):
    def plan(self):
        return make([one_shot('l1', 20, aid='a1', fade=5), loop('l2', 0, 7, offset=3, stop=P.StopAt.NEXT_BOUNDARY, fade=4, aid='a2'),
                     ilo('l3', offset=11, fade=3, aid='a3'), one_shot('l4', 5, offset=200, bus='A', aid='a4')],
                    data={k: ramp(20) for k in ('a1', 'a2', 'a3', 'a4')})[0]

    def test_10_identical_inputs_and_command_traces_give_identical_events(self):
        a = run_blocks(self.plan(), 300, 300, [(37, 'stop')])[0]
        b = run_blocks(self.plan(), 300, 300, [(37, 'stop')])[0]
        self.assertEqual(a, b)
        self.assertTrue(a)

    def test_40_the_trace_is_independent_of_the_frame_block_size(self):
        cmds = [(37, 'stop')]
        want = run_blocks(self.plan(), 300, 300, cmds)[0]
        for block in (1, 2, 3, 7, 10, 64, 99, 1000):
            self.assertEqual(run_blocks(self.plan(), 300, block, cmds)[0], want, block)

    def test_40b_abort_and_failure_traces_are_block_size_independent(self):
        for cmd in ((20, 'abort'), (20, 'fail', 'l2', 'boom')):
            want = run_blocks(self.plan(), 300, 300, [cmd])[0]
            for block in (1, 5, 19, 20, 21, 300):
                self.assertEqual(run_blocks(self.plan(), 300, block, [cmd])[0], want, (cmd, block))

    def test_9_no_boundary_event_is_lost_or_duplicated_at_a_block_edge(self):
        plan, _ = make([loop('l2', 0, 10, P.Times(4))])
        s = CueScheduler(plan)
        self.assertEqual(trace(s.run_until(10)), [(0, 'layer_start', 'l2', None)])       # frame 10 excluded
        self.assertEqual(trace(s.run_until(11)), [(10, 'seam', 'l2', 'loop:1')])         # included exactly once
        self.assertEqual(s.run_until(11), ())
        self.assertEqual(s.run_until(5), ())                                               # time never goes backwards

    def test_a_different_command_frame_changes_the_trace(self):
        self.assertNotEqual(run_blocks(self.plan(), 300, 300, [(37, 'stop')])[0], run_blocks(self.plan(), 300, 300, [(38, 'stop')])[0])


class BoundedWorkTests(unittest.TestCase):
    def test_38_ten_hours_of_looping_keep_one_live_event_per_layer(self):
        n = 480000                                               # a ten second loop at 48 kHz
        assets = tuple(P.PreparedAsset(a, DIGEST, n, 48000, 2, 0.1) for a in ('a1', 'a2', 'a3'))
        plan, _ = make([loop('l1', 0, n, aid='a1', bus='A'), loop('l2', 1000, n - 7, aid='a2', bus='B'),
                        ilo('l3', intro=(0, 777), loop_=(777, 99999), aid='a3', bus='B')], assets=assets, bound=480000)
        s = CueScheduler(plan)
        total, hour = 0, 48000 * 3600
        for step in range(1, 11):
            total += len(s.run_until(step * hour))
            self.assertLessEqual(s.queued, len(plan.layers))
        self.assertFalse(s.terminal)
        self.assertGreater(total, 3600 * 10 // 10 * 2)

    def test_long_loops_land_on_their_exact_frames_without_accumulating_drift(self):
        n = 480000
        assets = (P.PreparedAsset('a1', DIGEST, n, 48000, 2, 0.1),)
        plan, _ = make([loop('l1', 17, 17 + 33333, aid='a1', bus='A')], assets=assets)
        s = CueScheduler(plan)
        ev = [e for e in s.run_until(48000 * 36000) if e.kind == 'seam']
        self.assertEqual([e.frame for e in ev[:3]], [33333, 66666, 99999])
        self.assertTrue(all(e.frame == 33333 * (i + 1) for i, e in enumerate(ev)))
        self.assertEqual(ev[-1].detail, f'loop:{len(ev)}')

    def test_39_repeated_start_stop_cycles_retain_nothing(self):
        plan, _ = make([one_shot('l1', 20, aid='a1', fade=4), loop('l2', offset=9, stop=P.StopAt.NEXT_BOUNDARY, fade=3, aid='a2')])
        refs = []
        for i in range(2000):
            s = CueScheduler(plan, i)
            s.run_until(i % 17 + 1)
            s.stop(s.position)
            s.run_until(s.position + 400)
            self.assertTrue(s.terminal)
            self.assertEqual(s.queued, 0)
            if i % 400 == 0:
                refs.append(weakref.ref(s))
            del s
        gc.collect()
        self.assertTrue(all(r() is None for r in refs))

    def test_the_event_queue_never_exceeds_layers_plus_pending_commands(self):
        plan, _ = make([loop(f'l{i}', offset=i, aid='a2', bus='B') for i in range(1, 17)], bound=400,
                       assets=(P.PreparedAsset('a2', DIGEST, 20, 48000, 2, 0.01),))
        s = CueScheduler(plan)
        peak = 0
        for t in range(1, 2000, 7):
            s.run_until(t)
            peak = max(peak, s.queued)
        self.assertLessEqual(peak, 16)


class RetimeSeamTests(unittest.TestCase):
    """The only extension point V5T needs from the timeline: a pending start may be re-resolved; nothing else moves."""

    def test_a_pending_start_can_be_moved_and_only_the_last_move_counts(self):
        plan, _ = make([one_shot('l1', 5, aid='a1'), one_shot('l2', 5, offset=50, aid='a2')])
        s = CueScheduler(plan)
        s.run_until(10)
        s.retime_pending_start('l2', 30)
        s.retime_pending_start('l2', 40)
        ev = trace(s.run_until(100))
        self.assertEqual([e for e in ev if e[2] == 'l2'], [(40, 'layer_start', 'l2', None), (45, 'layer_end', 'l2', None)])

    def test_a_started_layer_or_a_past_frame_cannot_be_moved(self):
        plan, _ = make([one_shot('l1', 5, aid='a1'), one_shot('l2', 5, offset=50, aid='a2')])
        s = CueScheduler(plan)
        s.run_until(10)
        with self.assertRaises(LateCommand):
            s.retime_pending_start('l1', 20)
        with self.assertRaises(LateCommand):
            s.retime_pending_start('l2', 9)

    def test_stop_still_cancels_a_moved_start(self):
        plan, _ = make([loop('l1', aid='a2'), one_shot('l2', 5, offset=50, aid='a1')])
        s = CueScheduler(plan)
        s.retime_pending_start('l2', 80)
        s.stop(60)
        ev = trace(s.run_until(1000))
        self.assertNotIn((80, 'layer_start', 'l2', None), ev)
        self.assertIn((60, 'layer_cancelled', 'l2', None), ev)


if __name__ == '__main__':
    unittest.main()
