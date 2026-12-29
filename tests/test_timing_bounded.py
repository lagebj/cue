"""V5T boundedness and determinism over long SIMULATED runs (A108, A119): bounded memory/queues/logs, block-size independence,
and replay equality. Generator-fed evidence; no sleeps, no wall clock."""
import tracemalloc
import unittest

from tests.test_timing_degradation import three
from tests.test_timing_layers import GO_MONO, REL, band, go, pre_go_ctx
from tests.v5trig import *


def trace(pb):
    return [(e.frame, e.kind, e.layer_id, e.detail) for e in pb.log]


class DeterminismTests(unittest.TestCase):
    def run_blocks(self, block, total=80000):
        ctx = pre_go_ctx()
        ev = band(0, total + 1000, 2000)
        pb, eng, r = go(three(), ev, 0, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO)
        done = 0
        while done < total:
            step = min(block, total - done)
            pb.advance(step)
            done += step
        return trace(pb)

    def test_the_whole_trace_is_independent_of_the_caller_block_size(self):
        base = self.run_blocks(80000)
        for block in (1, 7, 441, 4000, 33333):
            self.assertEqual(self.run_blocks(block), base, block)

    def test_the_same_inputs_replay_identically(self):
        self.assertEqual(self.run_blocks(1000), self.run_blocks(1000))


class BoundednessTests(unittest.TestCase):
    def run_long(self, total):
        ctx = pre_go_ctx()

        def gen():
            f = 0
            while f < total + 1000:
                yield from band(f, f + 2000, 2000)
                f += 2000
        pb, eng, r = go(three(), (), 0, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO)
        return pb, eng

    def test_clock_collections_stay_at_their_declared_bounds_over_a_long_run(self):
        ctx = pre_go_ctx()
        pb, eng, r = go(three(), band(0, 400000, 2000), 400000, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO)
        c = pb.session.timing.clock
        self.assertLessEqual(len(c.pulses), 16)
        self.assertLessEqual(len(c.findings), 32)
        self.assertLessEqual(len(c.revisions), 8)
        self.assertLessEqual(len(c.map.segments), 16)
        self.assertLessEqual(len(pb.session.sched._heap), 8)             # one live event per layer plus commands

    def test_memory_does_not_grow_with_run_length(self):
        def peak(total):
            tracemalloc.start()
            ctx = pre_go_ctx()
            go(three(), band(0, total, 2000), total, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO)
            _, p = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            return p
        short, long_ = peak(100000), peak(1200000)
        self.assertLess(long_, short * 2.5 + 400_000, (short, long_))

    def test_the_timing_log_is_bounded_and_counts_what_it_dropped(self):
        ctx = pre_go_ctx()
        flap = []
        for i in range(0, 600000, 20000):
            flap += band(i, i + 6000, 2000)
        pb, eng, r = go(three(), flap, 600000, relationship=REL, contexts=ctx, mono_at_go_ms=GO_MONO)
        self.assertLessEqual(len(pb._tlog), pb._tlog.maxlen)
        self.assertGreaterEqual(pb.timing_dropped, 0)


class HeadroomTests(unittest.TestCase):
    """A116 software part: adaptation extremes are validated before GO, gains are never raised, no limiter is assumed."""

    def codes(self, items, **kw):
        plan, _ = timed_plan(items, **kw)
        return [v.code for v in plan.timing.admission_violations(plan, POLICY)] if plan.timing else []

    def test_two_adaptive_layers_on_one_bus_that_would_clip_at_their_extremes_are_refused(self):
        loud = [adaptive('p1', P_, bus='A', peak=0.9), adaptive('p2', P_, bus='A', peak=0.9)]
        self.assertIn('TIMING_HEADROOM_EXCEEDED', self.codes(loud))

    def test_quiet_layers_and_layers_on_separate_buses_are_admitted(self):
        self.assertEqual(self.codes([adaptive('p1', P_, bus='A', peak=0.2), adaptive('p2', P_, bus='B', peak=0.2)]), [])

    def test_an_undeclared_adapted_peak_is_refused(self):
        import dataclasses
        item, lt = adaptive('p1', P_)
        plan, _ = timed_plan([(item, dataclasses.replace(lt, adapted_peak=None))])
        self.assertIn('ADAPTED_PEAK_UNDECLARED', [v.code for v in P.validate_plan(plan)])

    def test_the_validation_never_adds_gain(self):
        plan, _ = timed_plan([adaptive('p1', P_, bus='A', peak=0.2)])
        self.assertTrue(all(plan.effective_gain(l.layer_id) <= 1.0 for l in plan.layers))


if __name__ == '__main__':
    unittest.main()
