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


def A(chs, rate, block, exp, cls, **kw):
    """`analyse` with a realistic intended span unless the test states one: the markers' own extent plus a margin (coverage is part of the verdict)."""
    last = max((max(v) for v in exp.values() if v), default=0)
    kw.setdefault('expected_frames', last + 1000)
    return M.analyse(chs, rate, block, exp, cls, **kw)


class Alignment(unittest.TestCase):
    def test_the_tolerance_is_the_i04_target_not_a_new_threshold(self):
        self.assertEqual(M.tolerance_frames(48000, 256), 48)         # 1 ms at 48 kHz is smaller than one 256-frame block
        self.assertEqual(M.tolerance_frames(48000, 16), 16)          # a block smaller than 1 ms
        self.assertEqual(M.tolerance_frames(8000, 1024), 8)

    def test_perfect_alignment_is_conclusive_and_within_tolerance(self):
        at = [100, 4900, 9700]
        r = A([pulses(12000, at), pulses(12000, at)], RATE, 256, {1: at, 2: at}, 'digital')
        self.assertTrue(r['all_conclusive_and_within_tolerance'])
        self.assertEqual(r['channels'][1]['max_abs_deviation_frames'], 0)

    def test_an_offset_beyond_tolerance_fails_and_one_within_passes(self):
        at = [100, 4900, 9700]
        ok = A([pulses(12000, [a + 40 for a in at])] * 2, RATE, 256, {1: at, 2: at}, 'digital')
        bad = A([pulses(12000, [a + 49 for a in at])] * 2, RATE, 256, {1: at, 2: at}, 'digital')
        self.assertTrue(ok['all_conclusive_and_within_tolerance'])
        self.assertFalse(bad['all_conclusive_and_within_tolerance'])

    def test_drift_is_measured_in_ppm(self):
        exp = [1000 + i * 4800 for i in range(20)]
        drifting = [e + round(e * 100e-6) for e in exp]               # +100 ppm
        r = A([pulses(100000, drifting)] * 2, RATE, 256, {1: exp, 2: exp}, 'loopback')
        self.assertAlmostEqual(r['channels'][1]['drift_ppm'], 100, delta=8)

    def test_relative_start_between_channels_is_reported_in_ms(self):
        a, b = pulses(8000, [100, 4900]), pulses(8000, [148, 4948])   # 48 frames = 1 ms later
        r = A([a, b], RATE, 256, {1: [100, 4900], 2: [100, 4900]}, 'digital')
        self.assertAlmostEqual(r['relative_start_ms'][2], 1.0, places=6)
        self.assertEqual(r['relative_start_frames'][1], 0)

    def test_a_missing_or_extra_onset_is_inconclusive_never_ignored(self):
        r = A([pulses(12000, [100, 4900]), pulses(12000, [100, 4900, 9700])], RATE, 256, {1: [100, 4900, 9700], 2: [100, 4900, 9700]}, 'digital')
        self.assertFalse(r['channels'][1]['conclusive'])
        self.assertFalse(r['all_conclusive_and_within_tolerance'])
        r = A([pulses(12000, [100])], RATE, 256, {2: [100]}, 'digital')
        self.assertFalse(r['all_conclusive_and_within_tolerance'])

    def test_a_silent_capture_is_inconclusive(self):
        self.assertFalse(A([[0.0] * 9000] * 2, RATE, 256, {1: [100, 4900], 2: [100, 4900]}, 'digital')['all_conclusive_and_within_tolerance'])

    def test_the_evidence_class_is_declared_by_the_caller_and_explained(self):
        for k in M.EVIDENCE_CLASSES:
            self.assertIn(k, A([pulses(900, [10])], RATE, 256, {1: [10]}, k)['evidence_class'])
        self.assertIn('says nothing about the interface', A([pulses(900, [10])], RATE, 256, {1: [10]}, 'digital')['meaning'])
        with self.assertRaises(M.MeasurementRefused):
            A([pulses(900, [10])], RATE, 256, {1: [10]}, 'physical')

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
                r = A(ch, rate, 256, {1: [200, 4200], 2: [200, 4200]}, 'loopback')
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


# ---- F04: relative alignment, latency, drift, coverage, compatibility ---------------------------------------------------------------
def det(found, expected, **kw):
    """Deterministic analysis from already-found onsets (no samples): {channel: onsets} against {channel: expected}."""
    n = max(found)
    by = [found.get(c + 1, []) for c in range(n)]
    kw.setdefault('expected_frames', 20000)
    kw.setdefault('capture_frames', 60000)                  # ample: a test about coverage states its own figures
    return M.analyse_onsets(by, kw.pop('rate', RATE), kw.pop('block', 256), expected, kw.pop('cls', 'digital'), **kw)


EXP = [100, 4900, 9700, 14500]


class RelativeAlignment(unittest.TestCase):
    def test_the_review_reproduction_two_channels_inside_the_absolute_tolerance_but_2_ms_apart_fails(self):
        # 52 and 148 against 100 are each 48 frames (= the tolerance) off, but 96 frames = 2 ms apart from each other
        found = {1: [e - 48 for e in EXP], 2: [e + 48 for e in EXP]}
        r = det(found, {1: EXP, 2: EXP})
        self.assertTrue(all(c['within_tolerance'] for c in r['channels'].values()))   # absolute alone would pass this
        self.assertFalse(r['relative_ok'])
        self.assertEqual(r['max_relative_divergence_frames'], 96)
        self.assertFalse(r['all_conclusive_and_within_tolerance'])

    def test_the_exact_tolerance_boundary_passes_and_one_frame_more_fails(self):
        ok = det({1: EXP, 2: [e + 48 for e in EXP]}, {1: EXP, 2: EXP})
        bad = det({1: EXP, 2: [e + 49 for e in EXP]}, {1: EXP, 2: EXP})
        self.assertTrue(ok['relative_ok']); self.assertTrue(ok['all_conclusive_and_within_tolerance'])
        self.assertFalse(bad['relative_ok']); self.assertFalse(bad['all_conclusive_and_within_tolerance'])

    def test_a_later_relative_misalignment_is_found_not_only_the_initial_marker(self):
        late = EXP[:3] + [EXP[3] + 80]
        r = det({1: EXP, 2: late}, {1: EXP, 2: EXP})
        self.assertEqual(r['relative_start_frames'], {1: 0, 2: 0})            # the first marker agrees...
        self.assertFalse(r['all_conclusive_and_within_tolerance'])            # ...the last one does not
        self.assertEqual(r['max_relative_divergence_frames'], 80)

    def test_accumulating_relative_drift_is_detected_and_reported_in_ppm(self):
        exp = [1000 + i * 4800 for i in range(40)]
        drifting = [e + round((e - 1000) * 600e-6) for e in exp]               # +600 ppm on channel 2 only
        r = det({1: exp, 2: drifting}, {1: exp, 2: exp}, expected_frames=250000, capture_frames=260000)
        self.assertFalse(r['all_conclusive_and_within_tolerance'])
        self.assertAlmostEqual(r['relative_drift_ppm_vs_reference'][2], 600, delta=20)

    def test_small_relative_drift_inside_the_tolerance_over_the_whole_capture_passes(self):
        exp = [1000 + i * 4800 for i in range(40)]
        slow = [e + round((e - 1000) * 100e-6) for e in exp]                   # 100 ppm: ends 19 frames off
        r = det({1: exp, 2: slow}, {1: exp, 2: exp}, expected_frames=250000, capture_frames=260000)
        self.assertTrue(r['all_conclusive_and_within_tolerance'])


class CommonLatency(unittest.TestCase):
    def test_a_calibrated_common_latency_is_removed_and_the_result_is_assessed_absolutely(self):
        lat = 7000                                                              # capture starts before playback, plus path latency
        r = det({1: [e + lat for e in EXP], 2: [e + lat for e in EXP]}, {1: EXP, 2: EXP}, cls='loopback', offset_frames=lat)
        self.assertTrue(r['all_conclusive_and_within_tolerance'])
        self.assertTrue(r['absolute_assessed']); self.assertTrue(r['cue_start_stated'])

    def test_a_wrong_stated_offset_fails_the_absolute_test_though_the_channels_agree(self):
        r = det({1: [e + 7000 for e in EXP], 2: [e + 7000 for e in EXP]}, {1: EXP, 2: EXP}, cls='loopback', offset_frames=6000)
        self.assertTrue(r['relative_ok'])
        self.assertFalse(r['absolute_ok'])
        self.assertFalse(r['all_conclusive_and_within_tolerance'])

    def test_without_a_stated_offset_it_is_estimated_and_the_absolute_test_is_not_assessed(self):
        r = det({1: [e + 7000 for e in EXP], 2: [e + 7000 for e in EXP]}, {1: EXP, 2: EXP}, cls='loopback')
        self.assertTrue(r['common_offset_estimated_from_data'])
        self.assertFalse(r['absolute_assessed'])
        self.assertIsNone(r['absolute_ok'])
        self.assertEqual(r['cue_start_in_capture_frames'], 7000)
        self.assertTrue(r['all_conclusive_and_within_tolerance'])              # relative alignment and stability only

    def test_an_estimated_offset_does_not_hide_a_cross_channel_divergence(self):
        r = det({1: [e + 7000 for e in EXP], 2: [e + 7200 for e in EXP]}, {1: EXP, 2: EXP}, cls='loopback')
        self.assertFalse(r['all_conclusive_and_within_tolerance'])

    def test_capture_frame_zero_is_not_assumed_to_be_cue_frame_zero_for_a_loopback(self):
        r = det({1: [e + 7000 for e in EXP], 2: [e + 7000 for e in EXP]}, {1: EXP, 2: EXP}, cls='digital', offset_frames=0)
        self.assertFalse(r['all_conclusive_and_within_tolerance'])             # for a digital buffer it IS zero, so 7000 frames late is wrong


class Coverage(unittest.TestCase):
    def test_zero_expected_markers_are_never_conclusive(self):
        r = det({1: [], 2: []}, {1: [], 2: []})
        self.assertFalse(r['all_conclusive_and_within_tolerance'])
        self.assertFalse(M.analyse_onsets([], RATE, 256, {}, 'digital', capture_frames=10, expected_frames=10)['all_conclusive_and_within_tolerance'])

    def test_missing_and_extra_markers_are_inconclusive(self):
        self.assertFalse(det({1: EXP, 2: EXP[:-1]}, {1: EXP, 2: EXP})['all_conclusive_and_within_tolerance'])
        self.assertFalse(det({1: EXP, 2: EXP + [19000]}, {1: EXP, 2: EXP})['all_conclusive_and_within_tolerance'])

    def test_one_channel_or_one_marker_cannot_express_alignment_or_drift(self):
        self.assertFalse(det({1: EXP}, {1: EXP})['all_conclusive_and_within_tolerance'])
        self.assertFalse(det({1: EXP[:1], 2: EXP[:1]}, {1: EXP[:1], 2: EXP[:1]})['all_conclusive_and_within_tolerance'])

    def test_a_required_channel_absent_from_the_capture_is_inconclusive(self):
        r = det({1: EXP}, {1: EXP, 3: EXP})
        self.assertFalse(r['channels'][3]['conclusive'])
        self.assertFalse(r['all_conclusive_and_within_tolerance'])

    def test_a_truncated_capture_is_reported_as_such_even_if_the_found_markers_look_right(self):
        r = det({1: EXP, 2: EXP}, {1: EXP, 2: EXP}, capture_frames=9000, expected_frames=20000)
        self.assertFalse(r['all_conclusive_and_within_tolerance'])
        self.assertTrue(any('truncated' in p for p in r['problems']))
        ok = det({1: EXP, 2: EXP}, {1: EXP, 2: EXP}, capture_frames=20000, expected_frames=20000)
        self.assertTrue(ok['all_conclusive_and_within_tolerance'])

    def test_the_offset_counts_towards_the_needed_capture_length(self):
        r = det({1: [e + 5000 for e in EXP]*1, 2: [e + 5000 for e in EXP]}, {1: EXP, 2: EXP}, cls='loopback', offset_frames=5000,
                capture_frames=20000, expected_frames=20000)
        self.assertFalse(r['all_conclusive_and_within_tolerance'])


class Compatibility(unittest.TestCase):
    def test_a_sample_rate_mismatch_is_refused_not_compared(self):
        with self.assertRaises(M.MeasurementRefused):
            det({1: EXP, 2: EXP}, {1: EXP, 2: EXP}, rate=44100, expected_rate=48000)

    def test_a_different_stream_layout_is_refused(self):
        with self.assertRaises(M.MeasurementRefused):
            det({1: EXP, 2: EXP}, {1: EXP, 2: EXP}, stream_channels=4, capture_channels=2)

    def test_oversized_expectations_and_captures_are_refused(self):
        with self.assertRaises(M.MeasurementRefused):
            det({1: EXP, 2: EXP}, {1: list(range(M.MAX_MARKERS)), 2: [0, 1]})
        with self.assertRaises(M.MeasurementRefused):
            M.analyse_onsets([[]] * (M.MAX_CAPTURE_CHANNELS + 1), RATE, 256, {1: EXP, 2: EXP}, 'digital')

    def test_a_streamed_capture_longer_than_the_bound_is_refused_before_reading(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'c.wav')
            with wave.open(p, 'wb') as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000); w.writeframes(b'\0\0' * 10)
            self.assertEqual(M.stream_wav(p)[1], 10)
            with open(p, 'r+b') as f:       # a header that claims more frames than the bound allows
                f.seek(40); f.write((8000 * (M.MAX_CAPTURE_S + 1) * 2).to_bytes(4, 'little'))
            with self.assertRaises(M.MeasurementRefused):
                M.stream_wav(p)


class PositiveControls(unittest.TestCase):
    def test_the_authored_two_bus_cue_rendered_digitally_passes_with_every_check(self):
        from experiments.physical_playback import output as O
        from experiments.physical_playback import pcm
        from experiments.physical_playback.runner import ROUTE, build_rig
        dev = O.FakeOutput(capture_limit_frames=1 << 22)
        ph, mk = build_rig(dev, rate=RATE, block=256)
        ph.open(); assert ph.go().started
        ph.pump(1200)
        stop = ph.pb.session.now
        chans = pcm.deinterleave(bytes(dev.captured), 4, 'S32_LE')
        chans = [c[:stop] for c in chans]
        exp = S.expected_onsets(mk, ROUTE, stop)
        r = A(chans, RATE, 256, exp, 'digital', expected_frames=stop, expected_rate=RATE, stream_channels=4, capture_channels=4)
        self.assertTrue(r['all_conclusive_and_within_tolerance'], r['problems'])
        self.assertEqual(r['max_relative_divergence_frames'], 0)
        ph.shutdown()
