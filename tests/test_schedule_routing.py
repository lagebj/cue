"""V5: logical buses, device-profile admission and the simulated engine's rendered evidence (tests 3, 25-35).
All profiles are SIMULATED: nothing here is physical channel-to-jack qualification."""
import math
import unittest
from dataclasses import replace

from cue.schedule import plan as P
from cue.schedule.devices import DeviceProfile, Purpose, Verification, admit, bound_interface_lost, profile_refusals
from cue.schedule.sim import SimulatedSession
from cue.status import AudioStatus
from tests.schedrig import (AMBIGUOUS, INDETERMINATE, PROFILES, STEREO, TWO_BUS, UNAVAILABLE, ilo, loop, make, one_shot, ramp, ready)


def sim_admit(plan, status, profiles=PROFILES, purpose=Purpose.SIMULATION):
    return admit(plan, status, profiles, purpose)


class AdmissionTests(unittest.TestCase):
    def a_only(self):
        return make([one_shot('l1', bus='A', aid='a1')])[0]

    def b_only(self):
        return make([one_shot('l1', bus='B', aid='a1')])[0]

    def both(self):
        return make([one_shot('l1', bus='A', aid='a1'), one_shot('l2', bus='B', aid='a2')])[0]

    def test_25_26_27_each_bus_alone_and_both_buses_on_a_two_bus_profile(self):
        for plan in (self.a_only(), self.b_only(), self.both()):
            adm = sim_admit(plan, ready('card4'))
            self.assertTrue(adm.ok, adm.refusals)
            self.assertEqual(adm.interface, 'card4')

    def test_28_unsupported_routing_refuses_the_whole_cue_before_any_audio(self):
        adm = sim_admit(self.both(), ready('card1'))
        self.assertFalse(adm.ok)
        self.assertEqual(adm.codes, ('BUS_UNAVAILABLE',))
        self.assertIn('no downmix', adm.refusals[0].detail)
        self.assertFalse(sim_admit(self.b_only(), ready('card1')).ok)
        self.assertTrue(sim_admit(self.a_only(), ready('card1')).ok)          # a stereo-only device stays valid for Bus A

    def test_29_ambiguous_and_30_indeterminate_and_unavailable_devices_refuse(self):
        for status, code in ((AMBIGUOUS, 'AMBIGUOUS_DEVICE'), (INDETERMINATE, 'INDETERMINATE_INSPECTION'), (UNAVAILABLE, 'NO_DEVICE')):
            self.assertEqual(sim_admit(self.a_only(), status).codes, (code,))

    def test_a_null_or_nameless_output_names_no_verifiable_device(self):
        self.assertEqual(sim_admit(self.a_only(), AudioStatus('null', 'null_sink', 'dev')).codes, ('NO_VERIFIABLE_DEVICE',))

    def test_an_unknown_device_gets_no_assumed_routing(self):
        self.assertEqual(sim_admit(self.a_only(), ready('mystery')).codes, ('PROFILE_UNKNOWN',))

    def test_conflicting_or_invalid_channel_mappings_are_refused(self):
        bad = {
            'overlap': (('A', (1, 2)), ('B', (2, 3))), 'outside': (('A', (1, 2)), ('B', (3, 5))), 'same channel': (('A', (1, 1)),),
            'twice': (('A', (1, 2)), ('A', (3, 4))), 'unknown bus': (('C', (1, 2)),), 'not int': (('A', (1.0, 2)),),
        }
        for name, m in bad.items():
            prof = DeviceProfile('card4', (48000,), 4, m, Verification.SIMULATED)
            adm = sim_admit(self.a_only(), ready('card4'), {'card4': prof})
            self.assertIn('MAPPING_CONFLICT', adm.codes, name)

    def test_malformed_profiles_are_refused_not_crashed_on(self):
        for prof in (DeviceProfile('', (48000,), 4, (), Verification.SIMULATED), DeviceProfile('card4', (), 4, (), Verification.SIMULATED),
                     DeviceProfile('card4', (48000,), 1, (), Verification.SIMULATED), DeviceProfile('card4', (48000,), 4, (), 'yes'),
                     DeviceProfile('card4', (48000,), 4, 'oops', Verification.SIMULATED)):
            self.assertTrue(profile_refusals(prof) or not sim_admit(self.a_only(), ready('card4'), {'card4': prof}).ok, prof)

    def test_the_sample_rate_must_be_supported_and_is_never_silently_converted(self):
        prof = replace(TWO_BUS, rates=(44100,))
        self.assertEqual(sim_admit(self.a_only(), ready('card4'), {'card4': prof}).codes, ('RATE_UNSUPPORTED',))

    def test_simulated_verification_is_never_physical_qualification(self):
        plan = self.a_only()
        self.assertTrue(sim_admit(plan, ready('card4'), purpose=Purpose.SIMULATION).ok)
        adm = sim_admit(plan, ready('card4'), purpose=Purpose.PERFORMANCE)
        self.assertEqual(adm.codes, ('MAPPING_UNVERIFIED',))
        unverified = replace(TWO_BUS, verification=Verification.UNVERIFIED)
        self.assertEqual(sim_admit(plan, ready('card4'), {'card4': unverified}).codes, ('MAPPING_UNVERIFIED',))
        physical = replace(TWO_BUS, verification=Verification.PHYSICAL)
        self.assertTrue(sim_admit(plan, ready('card4'), {'card4': physical}, Purpose.PERFORMANCE).ok)

    def test_every_refusal_is_reported_together(self):
        prof = DeviceProfile('card1', (44100,), 2, (('A', (1, 2)),), Verification.UNVERIFIED)
        adm = sim_admit(self.both(), ready('card1'), {'card1': prof})
        self.assertEqual(set(adm.codes), {'RATE_UNSUPPORTED', 'BUS_UNAVAILABLE', 'MAPPING_UNVERIFIED'})

    def test_an_invalid_plan_is_refused_before_the_device_is_considered(self):
        plan = replace(self.a_only(), rate=5)
        self.assertEqual(sim_admit(plan, ready('card4')).codes, ('PLAN_BAD_RATE',))

    def test_the_profile_carries_no_connector_or_vendor_knowledge(self):
        self.assertEqual({f for f in DeviceProfile.__dataclass_fields__}, {'stable_id', 'rates', 'channels', 'bus_map', 'verification'})


class DeviceEventSemanticsTests(unittest.TestCase):
    """#31, #32: the deployed semantics, unchanged."""

    def test_32_an_unrelated_additional_device_is_not_a_loss(self):
        self.assertFalse(bound_interface_lost('card4', ready('card4', others=('card9',))))
        self.assertFalse(bound_interface_lost('card4', AudioStatus('ambiguous', 'auto_usb', 'two', interfaces=('card4', 'card9'))))

    def test_31_a_reading_that_no_longer_lists_the_bound_device_is_a_loss(self):
        self.assertTrue(bound_interface_lost('card4', UNAVAILABLE))
        self.assertTrue(bound_interface_lost('card4', ready('card9')))

    def test_an_indeterminate_reading_is_not_evidence_of_loss(self):
        self.assertFalse(bound_interface_lost('card4', INDETERMINATE))

    def test_nothing_bound_nothing_lost(self):
        self.assertFalse(bound_interface_lost(None, UNAVAILABLE))


class RenderedEvidenceTests(unittest.TestCase):
    """The simulated backend renders from the scheduler's events; expected samples are computed by hand."""

    def session(self, layers, profile=TWO_BUS, data=None, **kw):
        plan, data = make(layers, data=data, **kw)
        return plan, SimulatedSession(plan, data, dict(profile.bus_map)), data

    def test_33_left_and_right_stay_distinct_and_the_gain_is_exact(self):
        plan, s, _ = self.session([one_shot('l1', 6, bus='A', aid='a1', gain=-6.0)])
        out = s.render(6)
        g = 10 ** (-6 / 20)
        self.assertEqual(sorted(out), [1, 2, 3, 4])
        for i in range(6):
            self.assertAlmostEqual(out[1][i], 0.01 * (i + 1) * g)             # left channel of the stem
            self.assertAlmostEqual(out[2][i], 0.005 * (i + 1) * g)            # right channel: half the left, not a copy
        self.assertEqual(out[3], [0.0] * 6)
        self.assertEqual(out[4], [0.0] * 6)

    def test_26_bus_b_alone_uses_only_its_own_channels(self):
        plan, s, _ = self.session([one_shot('l1', 4, bus='B', aid='a1')])
        out = s.render(4)
        self.assertEqual((out[1], out[2]), ([0.0] * 4, [0.0] * 4))
        self.assertAlmostEqual(out[3][3], 0.04)
        self.assertAlmostEqual(out[4][3], 0.02)

    def test_27_simultaneous_buses_are_independent_with_no_hidden_mixing(self):
        plan, s, _ = self.session([one_shot('l1', 8, bus='A', aid='a1'), one_shot('l2', 8, bus='B', aid='a2', gain=-12.0)],
                                  data={'a1': ramp(20, 0.01), 'a2': ramp(20, 0.02, sign=-1)})
        out = s.render(8)
        g = 10 ** (-12 / 20)
        for i in range(8):
            self.assertAlmostEqual(out[1][i], 0.01 * (i + 1))
            self.assertAlmostEqual(out[2][i], 0.005 * (i + 1))
            self.assertAlmostEqual(out[3][i], 0.02 * (i + 1) * g)
            self.assertAlmostEqual(out[4][i], -0.01 * (i + 1) * g)

    def test_different_gains_on_simultaneous_layers_of_one_bus_sum_per_layer(self):
        plan, s, _ = self.session([one_shot('l1', 5, bus='A', aid='a1', gain=0.0), one_shot('l2', 5, bus='A', aid='a2', gain=-6.0)],
                                  data={'a1': ramp(20, 0.01), 'a2': ramp(20, 0.02)})
        out = s.render(5)
        for i in range(5):
            self.assertAlmostEqual(out[1][i], 0.01 * (i + 1) + 0.02 * (i + 1) * 10 ** (-6 / 20))

    def test_overlapping_source_material_plays_independently_at_each_layers_own_position(self):
        plan, s, _ = self.session([one_shot('l1', 10, bus='A', aid='a1'), one_shot('l2', 10, bus='A', aid='a1', offset=4)],
                                  data={'a1': ramp(20, 0.01)})
        out = s.render(14)
        self.assertAlmostEqual(out[1][3], 0.04)                                 # only the first layer
        self.assertAlmostEqual(out[1][4], 0.05 + 0.01)                          # second layer's first frame joins at frame 4
        self.assertAlmostEqual(out[1][9], 0.10 + 0.06)
        self.assertAlmostEqual(out[1][10], 0.07)                                # the first layer ended at frame 10: only the second sounds
        self.assertAlmostEqual(out[1][12], 0.09)

    def test_34_authored_and_pinned_gain_apply_exactly_once(self):
        plan, data = make([one_shot('l1', 4, bus='A', aid='a1', gain=-6.0)], data={'a1': ramp(20, 0.01)})
        plan = replace(plan, assets=(replace(plan.assets[0], pinned_gain_db=-4.0),))
        s = SimulatedSession(plan, data, dict(TWO_BUS.bus_map))
        out = s.render(4)
        want = 10 ** (-10 / 20)
        self.assertAlmostEqual(out[1][3], 0.04 * want)
        self.assertNotAlmostEqual(out[1][3], 0.04 * want * want, places=3)      # not applied twice
        self.assertEqual(s.backend.gain['l1'], plan.effective_gain('l1'))
        self.assertLessEqual(s.backend.gain['l1'], 1.0)                          # never amplified

    def test_gain_and_routing_are_identical_on_both_sides_of_a_loop_seam(self):
        plan, s, _ = self.session([loop('l2', 2, 8, P.Times(3), bus='B', aid='a2', gain=-6.0)], data={'a2': ramp(20, 0.01)})
        out = s.render(18)
        g = 10 ** (-6 / 20)
        for cycle in range(3):
            for k in range(6):
                self.assertAlmostEqual(out[3][cycle * 6 + k], 0.01 * (2 + k + 1) * g)
                self.assertAlmostEqual(out[4][cycle * 6 + k], 0.005 * (2 + k + 1) * g)
        self.assertEqual(out[1], [0.0] * 18)

    def test_35_the_combined_bus_peak_never_exceeds_the_validated_worst_case(self):
        plan, s, _ = self.session([one_shot('l1', 20, bus='A', aid='a1', gain=-3.0), one_shot('l2', 20, bus='A', aid='a2', gain=-6.0, offset=5),
                                   loop('l3', 0, 10, P.Times(3), bus='B', aid='a3')], data={'a1': ramp(20, 0.02), 'a2': ramp(20, 0.02), 'a3': ramp(20, 0.01)})
        worst = P.headroom_db(plan)
        out = s.render(30)
        for bus, (l, r) in {'A': (1, 2), 'B': (3, 4)}.items():
            peak = max(max(abs(x) for x in out[l]), max(abs(x) for x in out[r]))
            self.assertLessEqual(20 * math.log10(peak), worst[bus] + 1e-9, bus)
        self.assertEqual(P.validate_plan(plan), [])

    def test_release_fade_is_a_linear_reference_ramp_from_the_release_frame(self):
        plan, s, _ = self.session([loop('l2', 0, 10, bus='B', aid='a2', fade=4)])
        s.advance(6)
        s.stop()
        out = s.backend.render(6, 12)
        for k in range(4):
            base = 0.01 * (((6 + k) % 10) + 1)                                   # the loop keeps sounding during the fade
            self.assertAlmostEqual(out[3][k], base * (1 - k / 4), msg=k)
        self.assertEqual(out[3][4:], [0.0, 0.0])

    def test_an_authored_outro_replaces_the_loop_from_the_release_frame(self):
        plan, s, _ = self.session([ilo('l3', intro=None, loop_=(0, 6), outro=(12, 16), bus='B', aid='a3', stop=P.StopAt.IMMEDIATE)])
        s.advance(8)
        s.stop()
        out = s.backend.render(8, 16)
        self.assertAlmostEqual(out[3][0], 0.13)                                  # first outro frame is source frame 12
        self.assertAlmostEqual(out[3][3], 0.16)
        self.assertEqual(out[3][4:], [0.0] * 4)

    def test_nothing_sounds_after_the_cue_has_completed(self):
        plan, s, _ = self.session([one_shot('l1', 4, bus='A', aid='a1')])
        out = s.render(10)
        self.assertEqual(out[1][4:], [0.0] * 6)
        self.assertTrue(s.sched.terminal)

    def test_a_stereo_only_session_has_no_channels_beyond_the_profile(self):
        plan, s, _ = self.session([one_shot('l1', 4, bus='A', aid='a1')], profile=STEREO)
        self.assertEqual(sorted(s.render(4)), [1, 2])


if __name__ == '__main__':
    unittest.main()
