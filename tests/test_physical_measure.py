"""I04 (software part): alignment, relative offset and drift measurement on synthetic captures, with honest evidence classes."""
import os
import tempfile
import unittest
import wave
from array import array

from experiments.physical_playback import measure as M
from experiments.physical_playback import scenario as S

RATE = 48000


def pulses(n, at, width=24, amp=0.5):
    x = [0.0] * n
    for a in at:
        for i in range(a, min(n, a + width)):
            x[i] = amp
    return x


class Alignment(unittest.TestCase):
    def test_the_tolerance_is_the_i04_target_not_a_new_threshold(self):
        self.assertEqual(M.tolerance_frames(48000, 256), 48)         # 1 ms at 48 kHz is smaller than one 256-frame block
        self.assertEqual(M.tolerance_frames(48000, 16), 16)          # a block smaller than 1 ms
        self.assertEqual(M.tolerance_frames(8000, 1024), 8)

    def test_perfect_alignment_is_conclusive_and_within_tolerance(self):
        at = [100, 4900, 9700]
        r = M.analyse([pulses(12000, at)], RATE, 256, {1: at}, 'digital')
        self.assertTrue(r['all_conclusive_and_within_tolerance'])
        self.assertEqual(r['channels'][1]['max_abs_deviation_frames'], 0)

    def test_an_offset_beyond_tolerance_fails_and_one_within_passes(self):
        at = [100, 4900, 9700]
        ok = M.analyse([pulses(12000, [a + 40 for a in at])], RATE, 256, {1: at}, 'digital')
        bad = M.analyse([pulses(12000, [a + 49 for a in at])], RATE, 256, {1: at}, 'digital')
        self.assertTrue(ok['all_conclusive_and_within_tolerance'])
        self.assertFalse(bad['all_conclusive_and_within_tolerance'])

    def test_drift_is_measured_in_ppm(self):
        exp = [1000 + i * 4800 for i in range(20)]
        drifting = [e + round(e * 100e-6) for e in exp]               # +100 ppm
        r = M.analyse([pulses(100000, drifting)], RATE, 256, {1: exp}, 'loopback')
        self.assertAlmostEqual(r['channels'][1]['drift_ppm'], 100, delta=8)

    def test_relative_start_between_channels_is_reported_in_ms(self):
        a, b = pulses(8000, [100]), pulses(8000, [148])               # 48 frames = 1 ms later
        r = M.analyse([a, b], RATE, 256, {1: [100], 2: [100]}, 'digital')
        self.assertAlmostEqual(r['relative_start_ms'][2], 1.0, places=6)
        self.assertEqual(r['relative_start_frames'][1], 0)

    def test_a_missing_or_extra_onset_is_inconclusive_never_ignored(self):
        r = M.analyse([pulses(12000, [100, 4900])], RATE, 256, {1: [100, 4900, 9700]}, 'digital')
        self.assertFalse(r['channels'][1]['conclusive'])
        self.assertFalse(r['all_conclusive_and_within_tolerance'])
        r = M.analyse([pulses(12000, [100])], RATE, 256, {2: [100]}, 'digital')
        self.assertFalse(r['all_conclusive_and_within_tolerance'])

    def test_a_silent_capture_is_inconclusive(self):
        self.assertFalse(M.analyse([[0.0] * 9000], RATE, 256, {1: [100]}, 'digital')['all_conclusive_and_within_tolerance'])

    def test_the_evidence_class_is_declared_by_the_caller_and_explained(self):
        for k in M.EVIDENCE_CLASSES:
            self.assertIn(k, M.analyse([pulses(900, [10])], RATE, 256, {1: [10]}, k)['evidence_class'])
        self.assertIn('says nothing about the interface', M.analyse([pulses(900, [10])], RATE, 256, {1: [10]}, 'digital')['meaning'])
        with self.assertRaises(ValueError):
            M.analyse([pulses(900, [10])], RATE, 256, {1: [10]}, 'physical')

    def test_a_burst_with_zero_crossings_is_one_onset(self):
        import math
        x = [0.0] * 4000
        for i in range(1000, 1500):
            x[i] = 0.3 * math.sin(2 * math.pi * 880 * i / RATE)
        self.assertEqual(M.onsets(x, 0.01, 2400), [1000 + next(i for i in range(500) if abs(0.3 * math.sin(2 * math.pi * 880 * (1000 + i) / RATE)) >= 0.01)])


class Wav(unittest.TestCase):
    def write(self, path, chans, width):
        with wave.open(path, 'wb') as w:
            w.setnchannels(len(chans)); w.setsampwidth(width); w.setframerate(RATE)
            code, full = {2: ('h', 32767), 4: ('i', 2147483647)}[width]
            a = array(code, bytes(width * len(chans) * len(chans[0])))
            for c, x in enumerate(chans):
                a[c::len(chans)] = array(code, [int(v * full) for v in x])
            w.writeframes(a.tobytes())

    def test_a_wav_capture_round_trips_and_is_analysed_like_a_buffer(self):
        with tempfile.TemporaryDirectory() as d:
            for width in (2, 4):
                p = os.path.join(d, f'c{width}.wav')
                self.write(p, [pulses(9000, [200, 4200]), pulses(9000, [260, 4260])], width)
                rate, ch = M.read_wav(p)
                self.assertEqual((rate, len(ch)), (RATE, 2))
                r = M.analyse(ch, rate, 256, {1: [200, 4200], 2: [200, 4200]}, 'loopback')
                self.assertAlmostEqual(r['relative_start_ms'][2], 60 * 1000 / RATE, places=6)

    def test_a_non_pcm_or_missing_file_is_an_error(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'x.wav')
            with open(p, 'wb') as f:
                f.write(b'not a wav')
            with self.assertRaises(Exception):
                M.read_wav(p)


class ScenarioMarkers(unittest.TestCase):
    def test_expected_onsets_are_authored_arithmetic_with_the_bus_offset_and_cycle_limit(self):
        plan, data, mk = S.two_bus_cue(RATE, period=4800, offset_b=2400)
        route = {'A': (1, 2), 'B': (3, 4)}
        e = S.expected_onsets(mk, route, 20000)
        self.assertEqual(e[1][:3], [100, 4900, 9700])
        self.assertEqual(e[3][:2], [2400 + 300, 2400 + 300 + 4800])
        self.assertEqual(e[4][0] - e[3][0], 1000)
        self.assertEqual(len(S.expected_onsets(mk, route, 10 ** 6, cycles=3)[1]), 3)


if __name__ == '__main__':
    unittest.main()


class Streaming(unittest.TestCase):
    def test_streaming_equals_batch_for_any_block_boundaries(self):
        at = [100, 4900, 9700, 14500]
        x = pulses(20000, at)
        want = M.onsets(x, 0.01, 2400)
        for block in (1, 7, 100, 255, 256, 257, 4999, 20000):
            d = M.StreamingOnsets(1, 0.01, 2400)
            for a in range(0, len(x), block):
                d.feed([x[a:a + block]])
            self.assertEqual(d.found[0], want, block)

    def test_memory_is_the_onsets_only(self):
        d = M.StreamingOnsets(2, 0.01, 2400)
        for _ in range(200):
            d.feed([[0.0] * 4096, [0.0] * 4096])
        self.assertEqual((d.found, d.pos), ([[], []], 200 * 4096))

    def test_a_wav_is_analysed_in_chunks_with_the_same_result(self):
        with tempfile.TemporaryDirectory() as t:
            p = os.path.join(t, 'c.wav')
            Wav().write(p, [pulses(9000, [200, 4200]), pulses(9000, [260, 4260])], 2)
            rate, frames, det = M.stream_wav(p, chunk_frames=777)
            self.assertEqual((rate, frames, det.found), (RATE, 9000, [[200, 4200], [260, 4260]]))


class Soak(unittest.TestCase):
    def test_a_bounded_memory_digital_soak_is_exact_and_stops_cleanly(self):
        from experiments.physical_playback.runner import soak
        r = soak(30)
        self.assertTrue(r['alignment_digital']['all_conclusive_and_within_tolerance'])
        self.assertEqual(r['alignment_digital']['evidence_class'], 'digital')
        self.assertTrue(all(c['max_abs_deviation_frames'] == 0 for c in r['alignment_digital']['channels'].values()))
        self.assertEqual((r['engine_state'], r['silence_confirmed']), ('complete', True))
        self.assertGreaterEqual(min(r['pulses_per_channel'].values()), 290)
        with self.assertRaises(ValueError):
            soak(0)
        with self.assertRaises(ValueError):
            soak(10 ** 6)
