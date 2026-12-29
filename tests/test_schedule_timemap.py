"""V5T: the logical time map. Exact integer arithmetic, no accumulated drift, nothing moved into the past, bounded, and the selected
internal representation documented (docs/MUSICAL-TIMING.md, 'Time mapping and rounding')."""
import unittest

from cue.schedule.beatmap import MAX_SEGMENTS, TICKS_PER_BEAT, BeatMap, LayerMap, Segment
from cue.schedule.scheduler import CueScheduler, LateCommand
from tests.v5trig import *

R = 48000


class ArithmeticTests(unittest.TestCase):
    def test_a_beat_at_120_bpm_is_exactly_half_a_second(self):
        m = BeatMap.anchored(R, 0, 0, 120_000)
        self.assertEqual([m.frame_of(k * TICKS_PER_BEAT) for k in range(5)], [0, 24000, 48000, 72000, 96000])

    def test_frames_are_the_floor_of_the_exact_position(self):
        m = BeatMap.anchored(R, 0, 0, 123_457)          # 24000*120000/123457 beats: not integral
        for t in (1, 7, 960, 12345, 10 ** 6):
            exact_num, exact_den = t * R * 60_000, 123_457 * TICKS_PER_BEAT
            self.assertEqual(m.frame_of(t), exact_num // exact_den)

    def test_tick_at_inverts_frame_of_from_below(self):
        m = BeatMap.anchored(R, 100, 5000, 97_321)
        for t in (100, 101, 777, 5000, 123456):
            f = m.frame_of(t)
            self.assertLessEqual(m.frame_of(m.tick_at(f)), f)
            self.assertGreaterEqual(m.tick_at(f), t - 1)

    def test_seam_k_has_the_same_rounding_error_for_any_k_so_nothing_drifts(self):
        """The selected representation: every seam is rounded ONCE from its exact tick. Summing a rounded per-seam interval drifts."""
        mbpm, loop = 123_457, 3 * TICKS_PER_BEAT + 480            # 3.5 beats: a non-integral seam length in frames
        m = BeatMap.anchored(R, 0, 0, mbpm)
        lm = LayerMap(m, 0, 0, loop, None, True)
        exact = lambda k: (k * loop * R * 60_000) // (mbpm * TICKS_PER_BEAT)
        per_seam = R * 60_000 * loop / (mbpm * TICKS_PER_BEAT)     # a non-integer
        self.assertNotEqual(per_seam, int(per_seam))
        for k in (1, 2, 3, 10, 1000, 10 ** 6, 10 ** 9):
            self.assertEqual(lm.boundary_frame(k), exact(k))
            self.assertLess(abs(lm.boundary_frame(k) - k * per_seam), 1)          # error under one frame for every k
        naive = round(per_seam) * 10 ** 6                               # the rejected approach: accumulate a rounded interval
        self.assertGreater(abs(naive - 10 ** 6 * per_seam), 1000)       # it drifts by thousands of frames

    def test_seam_spacing_differs_by_at_most_one_frame(self):
        lm = LayerMap(BeatMap.anchored(R, 0, 0, 123_457), 0, 0, 3 * TICKS_PER_BEAT + 480, None, True)
        gaps = {lm.boundary_frame(k + 1) - lm.boundary_frame(k) for k in range(1, 2000)}
        self.assertEqual(len(gaps), 2)
        self.assertEqual(max(gaps) - min(gaps), 1)

    def test_a_loop_of_one_third_of_a_beat_is_exact_in_ticks(self):
        lm = LayerMap(BeatMap.anchored(R, 0, 0, 120_000), 0, 0, 320, 6, True)       # six plays of a triplet figure
        self.assertEqual(lm.end_frame(), 6 * 320 * 24000 // 960)                    # two beats exactly

    def test_source_offset_is_the_logical_source_position(self):
        lm = LayerMap(BeatMap.anchored(R, 0, 1000, 240_000), 0, 0, 1920, None, True)  # played at twice the source tempo
        self.assertEqual(lm.source_offset(1000 + 12000, 120_000), 24000)              # 12000 frames = 1 beat = 24000 source frames


class RevisionTests(unittest.TestCase):
    def test_a_revision_never_changes_a_position_at_or_before_its_frame(self):
        m = BeatMap.anchored(R, 0, 0, 120_000)
        r = m.revise(30000, 130_000)
        for t in range(0, m.tick_at(30000) + 1):
            self.assertEqual(r.frame_of(t), m.frame_of(t))

    def test_a_revised_future_position_is_never_before_the_revision_frame(self):
        m = BeatMap.anchored(R, 0, 0, 120_000)
        for shift in (-10 ** 6, -500, 0, 500):
            r = m.revise(30000, 100_000, shift)
            self.assertGreater(r.frame_of(r.tick_at(30000) + 1), 30000)

    def test_a_segment_pinned_in_the_future_is_superseded_by_the_next_revision(self):
        m = BeatMap.anchored(R, 0, 0, 120_000).revise(100, 130_000)
        again = m.revise(101, 140_000)
        self.assertEqual(again.mbpm, 140_000)
        self.assertLessEqual(len(again.segments), 3)

    def test_history_is_bounded_whatever_the_number_of_revisions(self):
        m = BeatMap.anchored(R, 0, 0, 120_000)
        f = 0
        for i in range(10_000):
            f += 5000
            m = m.revise(f, 100_000 + (i % 7) * 1000, (i % 3) - 1)
        self.assertLessEqual(len(m.segments), MAX_SEGMENTS)

    def test_a_malformed_map_is_refused(self):
        for segs in ((), (Segment(0, 0, 10),), (Segment(5, 5, 120_000), Segment(4, 9, 120_000))):
            with self.assertRaises(ValueError):
                BeatMap(R, segs)
        with self.assertRaises(ValueError):
            BeatMap(0, (Segment(0, 0, 120_000),))


class SchedulerIntegrationTests(unittest.TestCase):
    """One scheduler, one timeline: a mapped layer's boundaries follow the map, the identity layer is untouched, and replay is exact."""

    def plan(self):
        item = adaptive('p1', P_, loop_ticks=1920, repeat=P.UntilStop())
        return timed_plan([item])[0], item

    def drive(self, block, revise_at=None):
        plan, _ = self.plan()
        s = CueScheduler(plan)
        s.hold_pending_start('p1')
        bm = BeatMap.anchored(RATE, 0, 0, 120_000)
        lm = LayerMap(bm, 0, 0, 1920, None, True)
        s.adopt_layer_map('p1', lm)
        s.retime_pending_start('p1', 0)
        out, t = [], 0
        while t < 60000:
            end = min(t + block, 60000)
            if revise_at is not None and t <= revise_at < end:
                out += s.run_until(revise_at)
                bm = bm.revise(revise_at, 150_000)
                s.set_layer_map('p1', lm.with_map(bm), revise_at)
            out += s.run_until(end)
            t = end
        return [(e.frame, e.kind, e.detail) for e in out]

    def test_boundaries_follow_the_map(self):
        ev = self.drive(1000)
        self.assertEqual([e[0] for e in ev if e[1] == 'seam'], [8000, 16000, 24000, 32000, 40000, 48000, 56000])

    def test_a_mid_run_revision_moves_only_future_boundaries(self):
        ev = self.drive(1000, revise_at=20000)
        seams = [e[0] for e in ev if e[1] == 'seam']
        self.assertEqual(seams[:2], [8000, 16000])
        self.assertTrue(all(b > 20000 for b in seams[2:]))
        self.assertEqual(seams[2] - 20000 < 8000, True)                  # faster tempo: the next seam comes sooner

    def test_replay_is_identical_at_every_block_size(self):
        base = self.drive(1, revise_at=20000)
        for block in (2, 7, 64, 999, 4096, 60000):
            self.assertEqual(self.drive(block, revise_at=20000), base, block)

    def test_a_revision_that_would_move_a_boundary_into_the_past_is_refused(self):
        plan, _ = self.plan()
        s = CueScheduler(plan)
        s.hold_pending_start('p1')
        lm = LayerMap(BeatMap.anchored(RATE, 0, 0, 120_000), 0, 0, 1920, None, True)
        s.adopt_layer_map('p1', lm)
        s.retime_pending_start('p1', 0)
        s.run_until(12000)
        late = LayerMap(BeatMap.anchored(RATE, 0, 0, 400_000), 0, 0, 1920, None, True)      # next seam would be at frame 4800 < 12000
        with self.assertRaises(LateCommand):
            s.set_layer_map('p1', late, 12000)

    def test_the_free_running_identity_layer_is_not_a_mapped_layer(self):
        item, _ = free('f1', repeat=P.UntilStop())
        plan, _ = timed_plan([(item, None)])
        s = CueScheduler(plan)
        self.assertFalse(s.set_layer_map('f1', LayerMap(BeatMap.anchored(RATE, 0, 0, 120_000), 0, 0, 960, None, True), 0))


if __name__ == '__main__':
    unittest.main()
