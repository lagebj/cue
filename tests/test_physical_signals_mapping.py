"""I03 (software part): bounded test signals, PCM interleaving, the mapping plan and the operator-observation evaluation. SIMULATED."""
import math
import unittest

from cue.schedule.devices import Purpose, Verification, admit
from experiments.physical_playback import mapping as M
from experiments.physical_playback import pcm, signals as S
from tests import schedrig as R

RATE = 48000


class Pcm(unittest.TestCase):
    def test_interleaving_places_each_channel_in_its_slot_and_the_rest_is_exact_silence(self):
        data = pcm.interleave({2: [0.5, -0.5], 4: [0.25, 0.25]}, 4, 2, 'S32_LE')
        ch = pcm.deinterleave(data, 4, 'S32_LE')
        self.assertEqual([c[0] == 0.0 and c[1] == 0.0 for c in ch], [True, False, True, False])
        self.assertAlmostEqual(ch[1][0], 0.5, places=6)
        self.assertAlmostEqual(ch[1][1], -0.5, places=6)
        self.assertEqual(len(data), 2 * 4 * 4)

    def test_every_format_round_trips_within_one_least_significant_bit(self):
        for fmt, tol in (('S16_LE', 1 / 32767), ('S32_LE', 1e-9), ('FLOAT_LE', 1e-7)):
            vals = [0.0, 0.1, -0.7, 1.0, -1.0]
            out = pcm.deinterleave(pcm.interleave({1: vals}, 2, 5, fmt), 2, fmt)[0]
            for a, b in zip(vals, out):
                self.assertLessEqual(abs(a - b), tol, fmt)

    def test_a_sample_beyond_full_scale_is_refused_not_clipped(self):
        for bad in (1.0001, -2.0, float('nan'), float('inf')):
            with self.assertRaises(pcm.PcmRangeError):
                pcm.interleave({1: [bad]}, 2, 1, 'S32_LE')

    def test_bad_geometry_is_refused(self):
        for args in (({3: [0.0]}, 2, 1), ({1: [0.0, 0.0]}, 2, 1), ({1: [0.0]}, 0, 1), ({1: [0.0]}, 2, pcm.MAX_BLOCK_FRAMES + 1)):
            with self.assertRaises(ValueError):
                pcm.interleave(*args, 'S32_LE')
        with self.assertRaises(ValueError):
            pcm.interleave({}, 2, 1, 'S24_3LE')

    def test_a_whole_number_of_frames_is_required_to_deinterleave(self):
        with self.assertRaises(ValueError):
            pcm.deinterleave(b'\x00' * 7, 2, 'S16_LE')


class Signals(unittest.TestCase):
    def count_bursts(self, x, rate=RATE):
        gap, last, n = int(0.05 * rate), None, 0
        for i, v in enumerate(x):
            if abs(v) > 1e-5:
                if last is None or i - last > gap:
                    n += 1
                last = i
        return n

    def test_channel_identity_is_the_burst_count(self):
        for ch in range(1, 9):
            self.assertEqual(self.count_bursts(S.identity_signal(ch, RATE)), ch)

    def test_the_level_never_exceeds_the_requested_level_and_the_default_is_quiet(self):
        peak = max(abs(v) for v in S.identity_signal(3, RATE))
        self.assertLessEqual(peak, pcm.dbfs_to_linear(S.DEFAULT_LEVEL_DBFS) + 1e-12)
        self.assertLessEqual(S.DEFAULT_LEVEL_DBFS, -30)

    def test_a_level_above_the_ceiling_is_refused_not_clamped(self):
        for lvl in (-19.9, 0.0, 6.0, float('nan'), float('inf')):
            with self.assertRaises(S.SignalRefused):
                S.identity_signal(1, RATE, lvl)
        S.identity_signal(1, RATE, S.MAX_LEVEL_DBFS)

    def test_duration_and_channel_are_bounded(self):
        for ch in range(1, S.MAX_CHANNEL + 1):
            self.assertLessEqual(S.duration_s(ch), S.MAX_SECONDS)
            self.assertAlmostEqual(len(S.identity_signal(ch, RATE)) / RATE, S.duration_s(ch), delta=0.02)
        for bad in (0, 9, True, 1.5):
            with self.assertRaises(S.SignalRefused):
                S.identity_signal(bad, RATE)

    def test_edges_are_shaped_so_the_signal_starts_and_ends_at_zero(self):
        x = S.identity_signal(2, RATE)
        self.assertEqual(x[0], 0.0)
        self.assertEqual(x[-1], 0.0)
        first = next(i for i, v in enumerate(x) if v != 0.0)
        self.assertLess(abs(x[first]), 0.05 * max(map(abs, x)))

    def test_a_step_sounds_exactly_one_channel_and_every_other_is_digital_zero(self):
        blocks = list(S.step_blocks(3, 4, RATE, 'S32_LE'))
        self.assertTrue(all(len(b) <= 1024 * 16 for b in blocks))          # bounded blocks, never one big buffer
        chans = pcm.deinterleave(b''.join(blocks), 4, 'S32_LE')
        self.assertTrue(any(v != 0.0 for v in chans[2]))
        for other in (0, 1, 3):
            self.assertTrue(all(v == 0.0 for v in chans[other]), other)

    def test_a_channel_beyond_the_stream_is_refused(self):
        with self.assertRaises(S.SignalRefused):
            list(S.step_blocks(5, 4, RATE, 'S32_LE'))

    def test_silence_steps_are_digital_silence_and_bounded(self):
        data = b''.join(S.silence_blocks(1.0, 4, RATE, 'S32_LE'))
        self.assertEqual(set(data), {0})
        with self.assertRaises(S.SignalRefused):
            list(S.silence_blocks(S.MAX_SECONDS + 1, 4, RATE, 'S32_LE'))

    def test_nothing_in_the_signal_module_opens_or_sounds_a_device(self):
        import experiments.physical_playback.signals as m
        with open(m.__file__, encoding='utf-8') as fh:
            src = fh.read()
        for word in ('import ctypes', 'AlsaOutput', 'subprocess', 'open('):
            self.assertNotIn(word, src)


BUSES = (('A', (1, 2)), ('B', (3, 4)))
EXPECT = {1: ('OUT 1',), 2: ('OUT 2',), 3: ('OUT 3',), 4: ('OUT 4',)}


class Mapping(unittest.TestCase):
    def plan(self):
        return M.build_plan(4, BUSES, EXPECT)

    def good(self):
        return {0: ('OUT 1',), 1: ('OUT 2',), 2: ('OUT 3',), 3: ('OUT 4',), 4: ()}

    def test_the_plan_has_one_step_per_channel_and_a_silence_step(self):
        p = self.plan()
        self.assertEqual([(s.kind, s.channel) for s in p], [('channel', 1), ('channel', 2), ('channel', 3), ('channel', 4), ('silence', None)])
        self.assertIn('Bus B right', p[3].label)

    def test_a_correct_observation_is_complete_and_a_candidate_never_physical(self):
        ev = M.evaluate(self.plan(), self.good(), 'monitor mix off')
        self.assertTrue(ev['complete_and_consistent'])
        self.assertFalse(M.evaluate(self.plan(), self.good())['complete_and_consistent'])      # no mixer note: never a candidate
        self.assertEqual(ev['status'], M.STATUS_CANDIDATE)
        self.assertEqual(M.channel_jacks(self.plan(), ev), {1: 'OUT 1', 2: 'OUT 2', 3: 'OUT 3', 4: 'OUT 4'})

    def test_each_failure_mode_is_named(self):
        cases = {
            'MIRRORED': ({**self.good(), 0: ('OUT 1', 'OUT 3')}, 0),
            'NOT_HEARD': ({**self.good(), 1: ()}, 1),
            'WRONG_JACK': ({**self.good(), 2: ('OUT 4',)}, 2),
            'SILENCE_VIOLATED': ({**self.good(), 4: ('PHONES 1',)}, 4),
        }
        for want, (obs, idx) in cases.items():
            ev = M.evaluate(self.plan(), obs)
            self.assertEqual(ev['results'][idx]['result'], want)
            self.assertFalse(ev['complete_and_consistent'])
            self.assertEqual(ev['status'], 'not-verified')

    def test_a_missing_answer_is_incomplete_never_assumed_silent_or_ok(self):
        obs = self.good()
        del obs[2]
        ev = M.evaluate(self.plan(), obs)
        self.assertEqual(ev['results'][2]['result'], 'INCOMPLETE')
        self.assertFalse(ev['complete_and_consistent'])

    def test_two_channels_on_one_jack_is_mirroring_found_across_steps(self):
        obs = {**self.good(), 3: ('OUT 3',)}
        ev = M.evaluate(M.build_plan(4, BUSES), obs)              # no per-step expectation: the cross-step check still finds it
        self.assertEqual(ev['shared_jacks'], {'OUT 3': [3, 4]})
        self.assertFalse(ev['complete_and_consistent'])

    def test_a_stereo_only_plan_has_no_bus_b(self):
        p = M.build_plan(2, (('A', (1, 2)),))
        self.assertEqual(len(p), 3)
        with self.assertRaises(ValueError):
            M.build_plan(1)

    def test_the_mixer_note_is_recorded_not_interpreted(self):
        self.assertEqual(M.evaluate(self.plan(), self.good(), 'MIX knob fully left')['hardware_mixer_note'], 'MIX knob fully left')

    def test_a_complete_record_yields_an_experiment_profile_that_performance_still_refuses(self):
        ev = M.evaluate(self.plan(), self.good(), 'monitor mix off')
        prof = M.candidate_profile('card4', (48000,), 4, BUSES, ev)
        self.assertEqual(prof.verification, Verification.SIMULATED)
        plan, _ = R.make([R.one_shot(bus='A'), R.loop(bus='B')])
        self.assertTrue(admit(plan, R.ready('card4'), {'card4': prof}, Purpose.SIMULATION).ok)
        perf = admit(plan, R.ready('card4'), {'card4': prof}, Purpose.PERFORMANCE)
        self.assertFalse(perf.ok)
        self.assertIn('MAPPING_UNVERIFIED', perf.codes)

    def test_an_incomplete_record_yields_an_unverified_profile_that_is_refused_everywhere(self):
        ev = M.evaluate(self.plan(), {0: ('OUT 1',)})
        prof = M.candidate_profile('card4', (48000,), 4, BUSES, ev)
        self.assertEqual(prof.verification, Verification.UNVERIFIED)
        plan, _ = R.make([R.one_shot(bus='A')])
        self.assertIn('MAPPING_UNVERIFIED', admit(plan, R.ready('card4'), {'card4': prof}, Purpose.SIMULATION).codes)

    def test_no_code_path_in_the_tooling_produces_physical_verification(self):
        import glob
        import os
        import experiments.physical_playback as pkg
        for f in glob.glob(os.path.join(os.path.dirname(pkg.__file__), '*.py')):
            with open(f, encoding='utf-8') as fh:
                src = fh.read()
            self.assertNotIn('Verification.PHYSICAL', src.replace("never `Verification.PHYSICAL`", '').replace('`Verification.PHYSICAL`', ''), f)

    def test_a_stereo_only_profile_refuses_the_second_bus_without_mixing(self):
        ev = M.evaluate(M.build_plan(2, (('A', (1, 2)),), {1: ('L',), 2: ('R',)}), {0: ('L',), 1: ('R',), 2: ()})
        prof = M.candidate_profile('card1', (48000,), 2, (('A', (1, 2)),), ev)
        plan, _ = R.make([R.one_shot(bus='A'), R.loop(bus='B')])
        adm = admit(plan, R.ready('card1'), {'card1': prof}, Purpose.SIMULATION)
        self.assertFalse(adm.ok)
        self.assertIn('BUS_UNAVAILABLE', adm.codes)


if __name__ == '__main__':
    unittest.main()
