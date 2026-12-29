"""V5: the scheduler input contract (CuePlan): validation, units, gain, headroom and refusals (tests 8-9, 34-35, 41-42)."""
import math
import unittest
from dataclasses import replace

from cue.domain.model import ContentDigest, DomainError, Extent, Termination
from cue.schedule import plan as P
from cue.schedule.scheduler import CueScheduler
from tests.schedrig import DIGEST, ilo, loop, make, one_shot, ramp


def codes(plan):
    return sorted({v.code for v in P.validate_plan(plan)})


class ValidPlanTests(unittest.TestCase):
    def test_a_composite_plan_over_the_domain_cue_is_valid(self):
        plan, _ = make([one_shot('l1', 20, bus='A', aid='a1'), loop('l2', repeat=P.Times(3), bus='B', offset=5)])
        self.assertEqual(P.validate_plan(plan), [])
        self.assertEqual(plan.buses, ('A', 'B'))

    def test_layer_identity_bus_and_extent_come_from_the_domain_layer(self):
        plan, _ = make([loop('l2')])
        self.assertEqual(plan.domain_layer('l2').bus, 'B')
        self.assertEqual(plan.cue.termination, Termination.OPERATOR_ENDED)

    def test_milliseconds_exist_only_at_the_explicit_exact_boundary(self):
        self.assertEqual(P.ms_to_frames(250, 48000), 12000)
        for ms, rate in ((1, 44100), (-1, 48000), (True, 48000), (1.5, 48000), (1, 0)):
            with self.assertRaises(DomainError, msg=(ms, rate)):
                P.ms_to_frames(ms, rate)


class MalformedDefinitionTests(unittest.TestCase):
    """#42, #41"""

    def broken(self, spec_change=None, **kw):
        layers = [one_shot('l1')]
        plan, _ = make(layers, **kw)
        if spec_change:
            plan = replace(plan, layers=(replace(plan.layers[0], **spec_change),))
        return plan

    def test_overflowing_invalid_and_non_integer_frame_values_are_refused(self):
        for bad in (-1, 1 << 41, 1.5, True, None, 'x', math.nan):
            self.assertIn('BAD_OFFSET', codes(self.broken({'offset_frames': bad})), bad)
        self.assertIn('BAD_RELEASE', codes(self.broken({'fade_frames': -3})))
        self.assertIn('FRAME_OVERFLOW', codes(self.broken({'offset_frames': P.MAX_FRAMES})))

    def test_regions_must_be_non_empty_ordered_and_inside_the_asset(self):
        for region, code in ((P.Region(5, 5), 'BAD_REGION'), (P.Region(9, 3), 'BAD_REGION'), (P.Region(0, 21), 'REGION_OUTSIDE_ASSET'),
                             (P.Region(-1, 4), 'BAD_REGION'), (P.Region(0.5, 4), 'BAD_REGION')):
            plan = self.broken({'playback': P.OneShot(region)})
            self.assertIn(code, codes(plan), region)

    def test_contradictory_or_ambiguous_loops_are_refused(self):
        for repeat, code in ((P.Times(1), 'LOOP_COUNT_AMBIGUOUS'), (P.Times(0), 'BAD_LOOP'), (P.Times(True), 'BAD_LOOP'),
                             (P.ForFrames(10), 'LOOP_DURATION_CONTRADICTORY'), (P.ForFrames(4), 'LOOP_DURATION_CONTRADICTORY'),
                             (P.ForFrames(0), 'BAD_LOOP'), ('forever', 'BAD_LOOP')):
            plan, _ = make([loop('l2', 0, 10, repeat)])
            self.assertIn(code, codes(plan), repeat)

    def test_extent_must_agree_with_the_domain_layer(self):
        plan, _ = make([loop('l2', repeat=P.Times(2))])
        plan = replace(plan, cue=replace(plan.cue, layers=(replace(plan.cue.layers[0], extent=Extent.INDEFINITE),), termination=Termination.OPERATOR_ENDED))
        self.assertIn('EXTENT_MISMATCH', codes(plan))
        plan2, _ = make([loop('l2')])
        plan2 = replace(plan2, cue=replace(plan2.cue, layers=(replace(plan2.cue.layers[0], extent=Extent.FINITE),), termination=Termination.FINITE))
        self.assertIn('EXTENT_MISMATCH', codes(plan2))

    def test_an_outro_and_a_fade_are_a_contradictory_release(self):
        plan, _ = make([ilo(outro=(10, 14), fade=3)], data={'a3': ramp(20)})
        self.assertIn('RELEASE_AMBIGUOUS', codes(plan))

    def test_a_one_shot_has_no_boundary_to_wait_for(self):
        plan, _ = make([one_shot()])
        plan = replace(plan, layers=(replace(plan.layers[0], stop_at=P.StopAt.NEXT_BOUNDARY),))
        self.assertIn('BOUNDARY_NOT_APPLICABLE', codes(plan))

    def test_stop_behaviour_is_authored_never_defaulted(self):
        plan, _ = make([one_shot()])
        self.assertIn('BAD_STOP', codes(replace(plan, layers=(replace(plan.layers[0], stop_at=None),))))

    def test_every_layer_must_be_scheduled_and_known_and_unique(self):
        plan, _ = make([one_shot('l1'), loop('l2')])
        self.assertIn('UNSCHEDULED_LAYER', codes(replace(plan, layers=plan.layers[:1])))
        self.assertIn('UNKNOWN_LAYER', codes(replace(plan, layers=plan.layers + (replace(plan.layers[0], layer_id='ghost'),))))
        self.assertIn('DUPLICATE_ID', codes(replace(plan, layers=plan.layers + (plan.layers[0],))))

    def test_logical_buses_are_exactly_a_and_b_and_there_is_no_fallback(self):
        plan, _ = make([one_shot(bus='C')])
        self.assertIn('INVALID_BUS', codes(plan))

    def test_assets_must_be_present_stereo_at_the_plan_rate_and_the_domain_digest(self):
        plan, _ = make([one_shot()])
        self.assertIn('MISSING_ASSET', codes(replace(plan, assets=())))
        self.assertIn('NOT_STEREO', codes(replace(plan, assets=(replace(plan.assets[0], channels=1),))))
        self.assertIn('RATE_MISMATCH', codes(replace(plan, assets=(replace(plan.assets[0], rate=44100),))))
        other = ContentDigest('sha256', 'b' * 64)
        from cue.domain.model import Asset
        self.assertEqual(P.assets_match(plan, [Asset('a1', 'x.wav', DIGEST)]), [])
        self.assertEqual([v.code for v in P.assets_match(plan, [Asset('a1', 'x.wav', other)])], ['ASSET_MISMATCH'])

    def test_a_legacy_cue_is_never_scheduled_here(self):
        plan, _ = make([one_shot()], termination=Termination.LEGACY)
        self.assertIn('LEGACY_NOT_COMPOSITE', codes(plan))

    def test_the_layer_count_is_bounded(self):
        plan, _ = make([one_shot('l1')])
        many = tuple(replace(plan.layers[0], layer_id=f'x{i}') for i in range(P.MAX_LAYERS + 1))
        self.assertEqual(codes(replace(plan, layers=many)), ['TOO_MANY_LAYERS'])

    def test_the_scheduler_refuses_an_invalid_plan(self):
        plan, _ = make([one_shot()])
        with self.assertRaises(DomainError):
            CueScheduler(replace(plan, rate=3))
        with self.assertRaises(DomainError):
            CueScheduler('not a plan')

    def test_no_mutable_state_leaks_into_a_plan(self):
        plan, _ = make([one_shot()])
        self.assertIsInstance(plan.layers, tuple)
        listed = P.CuePlan(plan.cue, plan.rate, list(plan.layers), list(plan.assets), 10)
        self.assertIsInstance(listed.layers, tuple)


class RequiredLayerTests(unittest.TestCase):
    def test_optional_layers_and_degradation_are_not_available(self):
        plan, _ = make([one_shot()])
        self.assertIn('OPTIONAL_LAYER_UNSUPPORTED', codes(replace(plan, layers=(replace(plan.layers[0], required=False),))))

    def test_adaptive_timing_classes_are_refused_explicitly_not_degraded(self):
        plan, _ = make([one_shot()])
        for t in (P.Timing.PULSE_FOLLOWING, P.Timing.BEAT_SYNCHRONISED):
            self.assertIn('TIMING_UNSUPPORTED', codes(replace(plan, layers=(replace(plan.layers[0], timing=t),))))
        self.assertIn('MALFORMED', codes(replace(plan, layers=(replace(plan.layers[0], timing='warp'),))))


class GainTests(unittest.TestCase):
    """#34"""

    def test_authored_gain_is_attenuation_only(self):
        plan, _ = make([one_shot()])
        for g in (0.5, math.inf, -math.inf, math.nan, -61.0, True, '3'):
            self.assertIn('BAD_GAIN', codes(replace(plan, layers=(replace(plan.layers[0], gain_db=g),))), g)
        for g in (0, 0.0, -6.0, -60.0):
            self.assertEqual(P.validate_plan(replace(plan, layers=(replace(plan.layers[0], gain_db=g),))), [])

    def test_the_pinned_normalisation_gain_cannot_amplify(self):
        plan, _ = make([one_shot()])
        self.assertIn('BAD_GAIN', codes(replace(plan, assets=(replace(plan.assets[0], pinned_gain_db=1.0),))))

    def test_effective_gain_is_the_authored_gain_plus_the_pinned_gain_once(self):
        plan, _ = make([one_shot(gain=-6.0)])
        plan = replace(plan, assets=(replace(plan.assets[0], pinned_gain_db=-4.0),))
        self.assertAlmostEqual(plan.effective_gain_db('l1'), -10.0)
        self.assertAlmostEqual(plan.effective_gain('l1'), 10 ** (-10 / 20))


class HeadroomTests(unittest.TestCase):
    """#35: combined peaks on one bus, never a hidden limiter."""

    def two_on_one_bus(self, peak, gain=0.0, offset=0, ceiling=-2.0):
        plan, data = make([one_shot('l1', bus='A', aid='a1'), one_shot('l2', bus='A', aid='a2', offset=offset, gain=gain)],
                          data={'a1': ramp(20, peak / 20), 'a2': ramp(20, peak / 20)}, ceiling=ceiling)
        return plan

    def test_overlapping_layers_on_one_bus_add_at_their_peaks(self):
        plan = self.two_on_one_bus(0.5)                      # 0.5 + 0.5 = 1.0 = 0 dBFS
        self.assertAlmostEqual(P.headroom_db(plan)['A'], 0.0, places=6)
        self.assertEqual(codes(plan), ['HEADROOM_EXCEEDED'])

    def test_authored_gain_restores_headroom_and_no_limiter_is_applied(self):
        plan = self.two_on_one_bus(0.5, gain=-6.0)           # 0.5 + 0.25
        self.assertEqual(P.validate_plan(plan), [])
        self.assertAlmostEqual(P.headroom_db(plan)['A'], 20 * math.log10(0.5 + 0.5 * 10 ** (-6 / 20)), places=6)

    def test_layers_that_never_overlap_do_not_add(self):
        plan = self.two_on_one_bus(0.5, offset=20)           # the second starts exactly when the first ends
        self.assertAlmostEqual(P.headroom_db(plan)['A'], 20 * math.log10(0.5), places=6)
        self.assertEqual(P.validate_plan(plan), [])
        self.assertEqual(codes(self.two_on_one_bus(0.5, offset=19)), ['HEADROOM_EXCEEDED'])

    def test_buses_are_independent_headroom_domains(self):
        plan, _ = make([one_shot('l1', bus='A', aid='a1'), one_shot('l2', bus='B', aid='a2')],
                       data={'a1': ramp(20, 0.5 / 20 * 1.2), 'a2': ramp(20, 0.5 / 20 * 1.2)})
        self.assertEqual(P.validate_plan(plan), [])
        self.assertAlmostEqual(P.headroom_db(plan)['A'], P.headroom_db(plan)['B'])

    def test_an_indefinite_layer_overlaps_everything_after_its_start(self):
        plan, _ = make([loop('l2', bus='A', offset=0, aid='a2'), one_shot('l1', bus='A', aid='a1', offset=500)],
                       data={'a1': ramp(20, 0.03), 'a2': ramp(20, 0.03)}, bound=400)
        self.assertGreater(P.headroom_db(plan)['A'], 20 * math.log10(0.6) - 1e-9)

    def test_an_unmeasured_peak_is_never_assumed_safe(self):
        plan = self.two_on_one_bus(0.1)
        plan = replace(plan, assets=tuple(replace(a, peak=None) for a in plan.assets))
        self.assertEqual(codes(plan), ['HEADROOM_UNVERIFIED'])


class ReleaseBoundTests(unittest.TestCase):
    def test_the_worst_case_release_must_fit_the_authored_bound(self):
        plan, _ = make([ilo(intro=(0, 4), loop_=(4, 14), fade=5)], data={'a3': ramp(20)}, bound=14)
        self.assertEqual(codes(plan), ['RELEASE_BOUND_EXCEEDED'])           # 10 (loop wait) + 5 > 14
        self.assertEqual(P.validate_plan(replace(plan, release_bound_frames=15)), [])

    def test_the_release_is_bounded_in_absolute_time(self):
        plan, _ = make([loop('l2', stop=P.StopAt.IMMEDIATE)], bound=48000 * 10)
        self.assertEqual(P.validate_plan(plan), [])
        self.assertEqual(codes(replace(plan, release_bound_frames=48000 * 10 + 1)), ['RELEASE_UNBOUNDED'])


if __name__ == '__main__':
    unittest.main()
