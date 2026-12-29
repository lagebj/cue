"""I33 evidence (software, synthetic traces): one deterministic scheduler serving free-running and musically relative layers.

This is an INVESTIGATION of the V5T seam. Nothing here implements adaptive playback, tempo estimation, phase tracking or
time stretching, no V5T scenario is promoted by it, and the production scheduler still refuses every non-free-running layer
(tests.test_schedule_plan.RequiredLayerTests). Findings and limits: docs/INVESTIGATIONS-I33.md."""
import unittest
from dataclasses import replace

from cue.schedule import plan as P
from cue.schedule.scheduler import LateCommand
from tests.prototypes.i33_timing_seam import LOST, SPEEDING, STEADY, BeatDriver
from tests.schedrig import DIGEST, loop, make, one_shot, trace


def cue_plan():
    """pad: free-running indefinite loop (Bus B); hit: free-running one-shot at 1.0 s (Bus A);
    bass and lead: beat-anchored one-shots whose placeholder offsets are the nominal (steady) beat frames."""
    layers = [loop('pad', 0, 10, aid='a1', bus='B', fade=3),
              one_shot('hit', 8, offset=48000, aid='a2', bus='A'),
              one_shot('bass', 8, offset=STEADY.beat_frame(3), aid='a3', bus='B', fade=2),
              one_shot('lead', 8, offset=STEADY.beat_frame(3) + 500, aid='a4', bus='B', fade=2)]
    plan, _ = make(layers, bound=400, assets=tuple(P.PreparedAsset(a, DIGEST, 20, 48000, 2, 0.05) for a in ('a1', 'a2', 'a3', 'a4')))
    return plan


ANCHORS = {'bass': 3}
FALLBACK = {'bass': 100000}


def free(ev):
    return [(e.frame, e.kind, e.layer_id, e.detail) for e in ev if e.layer_id in ('pad', 'hit') or e.layer_id is None and e.kind != 'cue_settled']


class SchedulerSeamTests(unittest.TestCase):
    def test_free_running_frames_are_independent_of_timing_adaptation(self):
        steady = BeatDriver(cue_plan(), ANCHORS, FALLBACK, STEADY).run(200000)
        speeding = BeatDriver(cue_plan(), ANCHORS, FALLBACK, SPEEDING).run(200000, [(30000, STEADY), (31000, SPEEDING)])
        self.assertEqual(free(steady), free(speeding))
        self.assertTrue(free(steady))

    def test_a_musically_relative_start_follows_the_clock_on_the_same_timeline(self):
        a = BeatDriver(cue_plan(), ANCHORS, FALLBACK, STEADY).run(200000)
        b = BeatDriver(cue_plan(), ANCHORS, FALLBACK, SPEEDING).run(200000)
        start = lambda ev: [e.frame for e in ev if e.kind == 'layer_start' and e.layer_id == 'bass']
        self.assertEqual(start(a), [72000])
        self.assertEqual(start(b), [70000])                     # 24000 + 24000 + 22000: earlier, as the band sped up

    def test_a_revision_while_the_start_is_pending_moves_only_that_start(self):
        ev = BeatDriver(cue_plan(), ANCHORS, FALLBACK, STEADY).run(200000, [(30000, SPEEDING)])
        self.assertEqual([e.frame for e in ev if e.kind == 'layer_start' and e.layer_id == 'bass'], [70000])
        self.assertEqual([e.frame for e in ev if e.kind == 'layer_start' and e.layer_id == 'hit'], [48000])

    def test_replay_from_the_same_recorded_trace_is_identical_for_any_block_size(self):
        revisions = [(30000, SPEEDING), (60000, STEADY)]
        def once(block):
            d, out, t = BeatDriver(cue_plan(), ANCHORS, FALLBACK, STEADY), [], 0
            pending = sorted(revisions)
            while t < 200000:
                end = min(t + block, 200000)
                while pending and pending[0][0] < end:
                    f, tr = pending.pop(0)
                    out += d.sched.run_until(f)
                    d.update(tr)
                out += d.sched.run_until(end)
                t = end
            return trace(out)
        want = once(200000)
        for block in (1000, 7777, 48000):
            self.assertEqual(once(block), want, block)

    def test_a_revision_after_the_start_cannot_move_a_started_layer(self):
        d = BeatDriver(cue_plan(), ANCHORS, FALLBACK, STEADY)
        d.run(80000)
        before = d.sched.layer_start('bass')
        d.update(SPEEDING)
        self.assertEqual(d.sched.layer_start('bass'), before)

    def test_a_start_that_the_revised_clock_has_already_passed_is_refused_not_invented(self):
        d = BeatDriver(cue_plan(), ANCHORS, FALLBACK, STEADY)
        d.sched.run_until(71000)
        with self.assertRaises(LateCommand):                    # beat 3 is now at 70000 < position: the policy is V5T's to decide
            d.update(SPEEDING)

    def test_coupled_layers_keep_their_relative_offset_when_the_group_moves(self):
        def starts(tr):
            p = cue_plan()
            d = BeatDriver(p, {'bass': 3}, FALLBACK, tr)
            d.sched.retime_pending_start('lead', d.resolved['bass'] + 500)       # coupled: group anchor plus the authored delta
            ev = d.sched.run_until(200000)
            return {e.layer_id: e.frame for e in ev if e.kind == 'layer_start'}
        for tr in (STEADY, SPEEDING):
            s = starts(tr)
            self.assertEqual(s['lead'] - s['bass'], 500)
        self.assertNotEqual(starts(STEADY)['bass'], starts(SPEEDING)['bass'])

    def test_authored_fallback_is_a_deterministic_frame_when_the_reference_is_lost(self):
        ev = BeatDriver(cue_plan(), ANCHORS, FALLBACK, STEADY).run(200000, [(30000, LOST)])
        self.assertEqual([e.frame for e in ev if e.kind == 'layer_start' and e.layer_id == 'bass'], [100000])
        again = BeatDriver(cue_plan(), ANCHORS, FALLBACK, STEADY).run(200000, [(30000, LOST)])
        self.assertEqual(trace(ev), trace(again))

    def test_stop_cancels_a_pending_adaptive_start_exactly_as_it_cancels_a_free_one(self):
        d = BeatDriver(cue_plan(), ANCHORS, FALLBACK, STEADY)
        d.sched.run_until(10000)
        d.sched.stop(10000)
        d.update(SPEEDING)                                      # a late timing revision after STOP changes nothing
        ev = trace(d.sched.run_until(300000))
        self.assertIn((10000, 'layer_cancelled', 'bass', None), ev)
        self.assertNotIn('bass', [e[2] for e in ev if e[1] == 'layer_start'])
        self.assertEqual(d.sched.state, 'settled')

    def test_release_of_an_adapted_layer_is_not_extended_by_the_clock(self):
        for tr in (STEADY, SPEEDING):
            d = BeatDriver(cue_plan(), ANCHORS, FALLBACK, tr)
            d.run(d.resolved['bass'] + 3)                      # the adapted layer is sounding
            d.sched.stop(d.sched.position)
            ev = d.sched.run_until(d.sched.position + 400)
            rel = {e.layer_id: e.frame for e in ev if e.kind == 'release_begin'}
            done = {e.layer_id: e.frame for e in ev if e.kind == 'layer_released'}
            self.assertEqual(done['bass'] - rel['bass'], 2)    # exactly its authored fade
            stop_frame = d.sched.stop_frame
            self.assertLessEqual(max(done.values()), stop_frame + d.sched.plan.release_bound_frames)

    def test_an_adaptive_start_and_a_free_end_on_one_frame_keep_the_documented_order(self):
        plan = cue_plan()
        d = BeatDriver(plan, ANCHORS, FALLBACK, STEADY)
        d.sched.retime_pending_start('bass', 48008)             # the free 'hit' layer ends at 48008
        ev = trace(d.sched.run_until(48100))
        at = [e[:3] for e in ev if e[0] == 48008]
        self.assertEqual(at, [(48008, 'layer_end', 'hit'), (48008, 'layer_start', 'bass')])

    def test_the_production_scheduler_still_refuses_every_adaptive_class(self):
        plan = cue_plan()
        for t in (P.Timing.PULSE_FOLLOWING, P.Timing.BEAT_SYNCHRONISED):
            bad = replace(plan, layers=tuple(replace(l, timing=t) if l.layer_id == 'bass' else l for l in plan.layers))
            self.assertEqual({v.code for v in P.validate_plan(bad)}, {'TIMING_UNSUPPORTED'})


if __name__ == '__main__':
    unittest.main()
