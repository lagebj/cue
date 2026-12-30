"""R03 (second review): the effective cue origin is determined BEFORE coverage is judged, coverage is checked at both ends for stated and
estimated origins alike, the expectation and the channel map are validated, and unmatched markers are reported rather than dropped.

Digital and synthetic-capture evidence only: nothing here measures an interface. The I04 tolerance (within one block, at most 1 ms) is unchanged.
"""
import json
import os
import unittest
import wave
from array import array

from experiments.physical_playback import measure as M
from tests.test_physical_cli import Rig, run

RATE = 48000


def an(found, expected, cls='loopback', **kw):
    n = max(found)
    by = [found.get(c + 1, []) for c in range(n)]
    return M.analyse_onsets(by, RATE, 256, expected, cls, **kw)


class TheReviewersReproduction(unittest.TestCase):
    CALL = dict(found=[[1100, 1200], [1100, 1200]], expected={1: [100, 200], 2: [100, 200]})

    def call(self, **kw):
        return M.analyse_onsets(self.CALL['found'], RATE, 256, self.CALL['expected'], 'loopback', **kw)

    def test_an_estimated_origin_that_leaves_the_capture_too_short_is_not_conclusive(self):
        r = self.call(capture_frames=2000, expected_frames=2000)
        self.assertFalse(r['all_conclusive_and_within_tolerance'])                 # BEFORE: True
        self.assertEqual(r['cue_start_in_capture_frames'], 1000)
        self.assertEqual((r['coverage']['capture_frames'], r['coverage']['required_end'], r['coverage']['ok']), (2000, 3000, False))
        self.assertTrue(any('truncated' in p and '3000' in p for p in r['problems']))

    def test_with_enough_capture_it_is_conclusive_but_only_relatively(self):
        r = self.call(capture_frames=3000, expected_frames=2000)
        self.assertTrue(r['all_conclusive_and_within_tolerance'])
        self.assertFalse(r['absolute_assessed'])
        self.assertIsNone(r['absolute_ok'])
        self.assertIn('not assessed', r['verdict_scope'])
        self.assertIn('ESTIMATED', r['alignment_basis'])


class OriginAndCoverage(unittest.TestCase):
    EXP = {1: [100, 200], 2: [100, 200]}

    def test_valid_leading_silence_with_a_calibrated_offset(self):
        r = an({1: [1100, 1200], 2: [1100, 1200]}, self.EXP, offset_frames=1000, capture_frames=3000, expected_frames=2000)
        self.assertTrue(r['all_conclusive_and_within_tolerance'])
        self.assertTrue(r['absolute_assessed'])
        self.assertIn('absolute alignment', r['verdict_scope'])
        self.assertIn('calibrated', r['alignment_basis'])

    def test_a_calibrated_offset_needs_the_same_coverage_as_an_estimated_one(self):
        r = an({1: [1100, 1200], 2: [1100, 1200]}, self.EXP, offset_frames=1000, capture_frames=2999, expected_frames=2000)
        self.assertFalse(r['all_conclusive_and_within_tolerance'])
        self.assertTrue(any('truncated' in p for p in r['problems']))

    def test_a_wrong_calibrated_offset_fails_the_absolute_test_even_with_agreeing_channels(self):
        r = an({1: [1100, 1200], 2: [1100, 1200]}, self.EXP, offset_frames=900, capture_frames=3000, expected_frames=2000)
        self.assertTrue(r['relative_ok'])
        self.assertFalse(r['absolute_ok'])
        self.assertFalse(r['all_conclusive_and_within_tolerance'])

    def test_impossible_offsets_are_refused(self):
        for bad in (-1, 1.5, True, '1000'):
            with self.assertRaises(M.MeasurementRefused, msg=repr(bad)):
                an({1: [1100, 1200], 2: [1100, 1200]}, self.EXP, offset_frames=bad, capture_frames=3000, expected_frames=2000)
        with self.assertRaises(M.MeasurementRefused):                               # at or beyond the end of the capture
            an({1: [1100, 1200], 2: [1100, 1200]}, self.EXP, offset_frames=3000, capture_frames=3000, expected_frames=2000)

    def test_an_estimated_origin_before_the_start_of_the_capture_is_inconclusive(self):
        # the markers appear 50 frames BEFORE the authored time: the cue would have to start before the capture did
        r = an({1: [50, 150], 2: [50, 150]}, self.EXP, capture_frames=5000, expected_frames=2000)
        self.assertEqual(r['cue_start_in_capture_frames'], -50)
        self.assertFalse(r['all_conclusive_and_within_tolerance'])
        self.assertTrue(any('before the capture began' in p for p in r['problems']))

    def test_the_end_of_the_span_is_checked_not_only_the_start(self):
        for cap, ok in ((2000, True), (1999, False)):
            r = an({1: [100, 200], 2: [100, 200]}, self.EXP, cls='digital', capture_frames=cap, expected_frames=2000)
            self.assertEqual(r['all_conclusive_and_within_tolerance'], ok, cap)

    def test_a_digital_buffer_origin_is_zero_and_calibrated_by_construction(self):
        r = an({1: [100, 200], 2: [100, 200]}, self.EXP, cls='digital', capture_frames=2000, expected_frames=2000)
        self.assertTrue(r['cue_start_stated'] and r['absolute_assessed'] and r['all_conclusive_and_within_tolerance'])

    def test_without_the_capture_length_and_intended_duration_there_is_no_verdict(self):
        for kw in ({}, {'capture_frames': 3000}, {'expected_frames': 2000}):
            r = an({1: [1100, 1200], 2: [1100, 1200]}, self.EXP, **kw)
            self.assertFalse(r['all_conclusive_and_within_tolerance'], kw)
            self.assertFalse(r['coverage']['assessed'], kw)

    def test_expected_markers_outside_the_intended_span_are_refused(self):
        with self.assertRaises(M.MeasurementRefused):
            an({1: [1100, 1200], 2: [1100, 1200]}, {1: [100, 2500], 2: [100, 200]}, capture_frames=9000, expected_frames=2000)

    def test_markers_that_are_not_strictly_ordered_are_refused(self):
        with self.assertRaises(M.MeasurementRefused):
            an({1: [1100, 1200], 2: [1100, 1200]}, {1: [200, 100], 2: [100, 200]}, capture_frames=9000, expected_frames=2000)


class DifferentMarkerCounts(unittest.TestCase):
    """Channels with different authored offsets can legitimately hold different numbers of markers."""
    A = [100, 4900, 9700]
    B = [2700, 7500]

    def test_unmatched_markers_are_reported_not_discarded(self):
        r = an({1: self.A, 3: self.B}, {1: self.A, 3: self.B}, cls='digital', capture_frames=12000, expected_frames=12000)
        self.assertTrue(r['all_conclusive_and_within_tolerance'], r['problems'])
        self.assertEqual(r['relative_pairs_compared'], 2)
        self.assertEqual(r['unpaired_marker_count'], 1)
        self.assertEqual(r['unpaired_markers'], [{'channel': 1, 'marker_index': 2, 'expected_frame': 9700}])

    def test_an_unpaired_marker_is_still_held_to_the_stability_and_absolute_tests(self):
        late = self.A[:2] + [self.A[2] + 400]
        r = an({1: late, 3: self.B}, {1: self.A, 3: self.B}, cls='digital', capture_frames=12000, expected_frames=12000)
        self.assertFalse(r['all_conclusive_and_within_tolerance'])                  # the third marker of channel 1 has no partner, and is 400 frames late
        self.assertFalse(r['stable_ok'])

    def test_a_misalignment_at_a_paired_marker_is_found(self):
        r = an({1: self.A, 3: [self.B[0] + 100, self.B[1]]}, {1: self.A, 3: self.B}, cls='digital', capture_frames=12000, expected_frames=12000)
        self.assertFalse(r['relative_ok'])
        self.assertEqual(r['max_relative_divergence_frames'], 100)

    def test_relative_alignment_is_not_claimed_when_nothing_could_be_paired(self):
        r = an({1: [100, 4900], 3: [2700, 7500]}, {1: [100, 4900], 3: [2700, 7500]}, cls='digital', capture_frames=12000, expected_frames=12000)
        self.assertTrue(r['relative_ok'])                                           # indices 0 and 1 pair up
        r = an({1: [100, 4900], 2: [2700]}, {1: [100, 4900], 2: [2700]}, cls='digital', capture_frames=12000, expected_frames=12000)
        self.assertFalse(r['relative_ok'])                                          # one marker on channel 2: nothing to express a drift with
        self.assertFalse(r['all_conclusive_and_within_tolerance'])

    def test_the_real_two_bus_cue_in_a_span_that_gives_unequal_counts(self):
        from experiments.physical_playback import scenario as S
        _, _, mk = S.two_bus_cue(RATE)
        total = 4800 * 3 + 1700                                                     # bus B's third marker has not started yet
        exp = S.expected_onsets(mk, {'A': (1, 2), 'B': (3, 4)}, total)
        self.assertNotEqual(len(exp[1]), len(exp[3]))
        r = an(exp, exp, cls='digital', capture_frames=total, expected_frames=total)
        self.assertTrue(r['all_conclusive_and_within_tolerance'], r['problems'])
        self.assertEqual(r['relative_pairs_compared'], len(exp[1]))               # the 4th marker is compared between A left and A right
        self.assertEqual(r['unpaired_marker_count'], 0)                           # ... so nothing is silently dropped


class ExpectationSpecification(unittest.TestCase):
    GOOD = {'schema': M.EXPECTED_SCHEMA, 'rate': 48000, 'frames': 20000, 'stream_channels': 4, 'block_frames': 256,
            'expected': {'1': [100, 4900], '2': [1100, 5900], '3': [2700, 7500], '4': [3700, 8500]}}

    def edit(self, **kw):
        s = json.loads(json.dumps(self.GOOD))
        s.update(kw)
        return s

    def test_a_valid_specification_is_normalised(self):
        v = M.validate_expected(self.GOOD)
        self.assertEqual((v['rate'], v['frames'], v['stream_channels'], v['block_frames']), (48000, 20000, 4, 256))
        self.assertEqual(v['expected'][3], [2700, 7500])

    def test_every_required_field_is_required(self):
        for f in ('schema', 'rate', 'frames', 'stream_channels', 'block_frames', 'expected'):
            s = json.loads(json.dumps(self.GOOD))
            del s[f]
            with self.assertRaises(M.MeasurementRefused, msg=f):
                M.validate_expected(s)

    def test_invalid_values_are_refused_and_all_listed(self):
        bad = self.edit(schema='x', rate=7, frames=0, stream_channels=1, block_frames=3)
        with self.assertRaises(M.MeasurementRefused) as cm:
            M.validate_expected(bad)
        msg = str(cm.exception)
        for w in ('schema', 'rate', 'frames', 'stream_channels', 'block_frames'):
            self.assertIn(w, msg)

    def test_channel_identities_and_markers_are_validated(self):
        cases = {
            'channel 0': {'0': [1, 2]}, 'beyond layout': {'5': [1, 2]}, 'not a number': {'x': [1, 2]},
            'non canonical': {'01': [1, 2]}, 'negative marker': {'1': [-1, 2]}, 'non integer marker': {'1': [1.5, 2]},
            'bool marker': {'1': [True, 2]}, 'not increasing': {'1': [5, 5]}, 'decreasing': {'1': [9, 3]},
            'outside the span': {'1': [100, 20000]}, 'not a list': {'1': 'abc'},
        }
        for name, exp in cases.items():
            with self.assertRaises(M.MeasurementRefused, msg=name):
                M.validate_expected(self.edit(expected=exp))
        for notdict in (None, [], 'x', 5):
            with self.assertRaises(M.MeasurementRefused):
                M.validate_expected(self.edit(expected=notdict))
        with self.assertRaises(M.MeasurementRefused):
            M.validate_expected([1, 2])

    def test_a_marker_count_beyond_the_bound_is_refused(self):
        with self.assertRaises(M.MeasurementRefused):
            M.validate_expected(self.edit(frames=M.MAX_MARKERS * 2, expected={'1': list(range(M.MAX_MARKERS)), '2': [0, 1]}))

    def test_booleans_are_not_integers(self):
        with self.assertRaises(M.MeasurementRefused):
            M.validate_expected(self.edit(rate=True))


class CaptureChannelMap(unittest.TestCase):
    def test_a_one_to_one_complete_map(self):
        self.assertEqual(M.parse_channel_map('1:2,2:1,3:4,4:3', {1, 2, 3, 4}, 4), {1: 2, 2: 1, 3: 4, 4: 3})

    def test_every_malformed_or_ambiguous_map_is_refused(self):
        for text, why in (('1:1,1:2,2:3,3:4', 'more than once'), ('1:1,2:1,3:3,4:4', 'one-to-one'), ('1:1,2:2,3:3', 'covers channels'),
                          ('1:1,2:2,3:3,4:9', 'outside'), ('1:1,2:2,3:3,4:4,5:5', 'covers channels'), ('1-1,2:2', 'is not'),
                          ('a:b', 'is not'), ('1:1,,2:2', 'is not'), ('', 'is not'), ('1:0,2:2,3:3,4:4', 'outside')):
            with self.assertRaises(M.MeasurementRefused, msg=text) as cm:
                M.parse_channel_map(text, {1, 2, 3, 4}, 4)
            self.assertIn(why, str(cm.exception), text)


class BoundedAnalysis(unittest.TestCase):
    def test_a_capture_full_of_noise_is_refused_not_stored(self):
        det = M.StreamingOnsets(1, 0.01, 2, max_onsets=10)
        with self.assertRaises(M.MeasurementRefused):
            det.feed([[0.5, 0.0] * 500])
        self.assertLessEqual(det.count, 11)


def write_wav(path, chans, rate=RATE):
    with wave.open(path, 'wb') as w:
        w.setnchannels(len(chans)); w.setsampwidth(2); w.setframerate(rate)
        a = array('h', [0] * (len(chans) * len(chans[0])))
        for c, x in enumerate(chans):
            a[c::len(chans)] = array('h', [int(v * 32767) for v in x])
        w.writeframes(a.tobytes())


def pulses(n, at, width=24, amp=0.5):
    x = [0.0] * n
    for a in at:
        for i in range(a, min(n, a + width)):
            x[i] = amp
    return x


class AnalyseCommand(Rig):
    SPEC = {'schema': M.EXPECTED_SCHEMA, 'rate': 48000, 'frames': 5000, 'stream_channels': 2, 'block_frames': 256,
            'expected': {'1': [100, 2700], '2': [100, 2700]}}      # markers further apart than the 50 ms onset gap (2400 frames)

    def files(self, capture_frames=6000, at=(1100, 3700), spec=None, chans=2):
        cap, exp = os.path.join(self.scratch, 'c.wav'), os.path.join(self.scratch, 'e.json')
        write_wav(cap, [pulses(capture_frames, list(at))] * chans)
        with open(exp, 'w') as f:
            json.dump(spec or self.SPEC, f)
        return cap, exp

    def analyse(self, cap, exp, *extra):
        return run(*self.base(), 'analyse', cap, exp, '--evidence-class', 'loopback', *extra)

    def test_the_reviewers_reproduction_through_the_cli_exits_2(self):
        cap, exp = self.files(capture_frames=5000)
        rc, out, err = self.analyse(cap, exp)
        self.assertEqual(rc, 2)                                                   # BEFORE: 0
        self.assertTrue(any('truncated' in p for p in json.loads(out)['problems']))

    def test_a_long_enough_capture_with_leading_silence_passes_relatively_only(self):
        cap, exp = self.files(capture_frames=6000)
        rc, out, _ = self.analyse(cap, exp)
        d = json.loads(out)
        self.assertEqual(rc, 0)
        self.assertFalse(d['absolute_assessed'])
        self.assertIn('not assessed', d['verdict_scope'])

    def test_a_calibrated_offset_through_the_cli(self):
        cap, exp = self.files(capture_frames=6000)
        rc, out, _ = self.analyse(cap, exp, '--offset-frames', '1000')
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(out)['absolute_assessed'])

    def test_impossible_offsets_are_refused(self):
        cap, exp = self.files(capture_frames=6000)
        for off in ('-5', '6000', '99999'):
            rc, out, err = self.analyse(cap, exp, '--offset-frames', off)
            self.assertEqual(rc, 1, off)
            self.assertIn('refused', err)

    def test_a_truncated_file_whose_header_claims_more_frames_is_inconclusive(self):
        cap, exp = self.files(capture_frames=6000)
        with open(cap, 'r+b') as f:
            f.truncate(44 + 2 * 2 * 4000)                                         # cut the data short; the header still says 6000
        rc, out, err = self.analyse(cap, exp)
        self.assertEqual(rc, 2)

    def test_missing_specification_fields_are_refused_and_listed(self):
        for f in ('schema', 'rate', 'frames', 'stream_channels', 'block_frames'):
            s = {k: v for k, v in self.SPEC.items() if k != f}
            cap, exp = os.path.join(self.scratch, f'c{f}.wav'), os.path.join(self.scratch, f'e{f}.json')
            write_wav(cap, [pulses(6000, [1100, 3700])] * 2)
            with open(exp, 'w') as fh:
                json.dump(s, fh)
            rc, out, err = self.analyse(cap, exp)
            self.assertEqual(rc, 1, f)
            self.assertIn('invalid expectation', err)
            self.assertIn(f, err)

    def test_a_rate_or_layout_mismatch_is_refused(self):
        cap, exp = self.files(capture_frames=6000)
        rc, _, err = self.analyse(cap, exp, '--capture-channel-map', '1:1,2:2')
        self.assertEqual(rc, 0)                                                   # an explicit one-to-one map is fine
        cap4, exp4 = os.path.join(self.scratch, 'c4.wav'), os.path.join(self.scratch, 'e4.json')
        write_wav(cap4, [pulses(6000, [1100, 3700])] * 4)
        with open(exp4, 'w') as f:
            json.dump(self.SPEC, f)
        rc, _, err = self.analyse(cap4, exp4)
        self.assertEqual(rc, 1)                                                   # a 2-channel expectation, a 4-channel capture, no map
        self.assertIn('not comparable', err)

    def test_invalid_capture_channel_maps_are_refused_through_the_cli(self):
        cap, exp = self.files(capture_frames=6000)
        for m, word in (('1:1,1:2', 'more than once'), ('1:1,2:1', 'one-to-one'), ('1:1', 'covers channels'), ('1:1,2:7', 'outside'), ('x', 'is not')):
            rc, out, err = self.analyse(cap, exp, '--capture-channel-map', m)
            self.assertEqual(rc, 1, m)
            self.assertIn(word, err, m)

    def test_a_threshold_of_zero_or_a_negative_one_is_refused(self):
        cap, exp = self.files(capture_frames=6000)
        for t in ('0', '-0.1', '2'):
            rc, out, err = self.analyse(cap, exp, '--threshold', t)
            self.assertEqual(rc, 1, t)

    def test_inputs_outside_the_scratch_root_are_still_refused(self):
        cap, exp = self.files(capture_frames=6000)
        rc, _, err = run('--proc', self.proc, '--sys', self.sys, '--scratch-root', self.scratch, 'analyse', '/etc/hostname', exp, '--evidence-class', 'loopback')
        self.assertEqual(rc, 1)


if __name__ == '__main__':
    unittest.main()
