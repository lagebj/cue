"""R04 (second review): I05 STOP / release evidence is measurable.

A separate continuous tone (the marker cue is sparse and its silences look like a release), a STOP timeline recorded on the scheduler /
stream timeline, and `release-analyse` against a loopback or external capture. Everything here is SIMULATED evidence: the captures are
synthetic, built from the run's own timeline; nothing measures an interface. I05 stays NOT RUN on hardware.
"""
import json
import math
import os
import unittest
import wave
from array import array

from experiments.physical_playback import measure as M
from experiments.physical_playback import output as O
from experiments.physical_playback import pcm
from experiments.physical_playback import scenario as S
from experiments.physical_playback.runner import build_rig
from tests.test_physical_cli import Rig, run

RATE = 48000
BLOCK = 256


def tone_run(queue=768, stop_after_blocks=100, abort=False, **dev_kw):
    dev = O.FakeOutput(queue_frames=queue, drain_per_wait=256, capture_limit_frames=1 << 22, **dev_kw)
    ph, info = build_rig(dev, rate=RATE, block=BLOCK, signal='tone')
    ph.open()
    assert ph.go().started
    ph.pump(stop_after_blocks)
    ph.stop()
    if abort:
        ph.stop()
    while ph.running:
        ph.pump(4)
    return ph, dev


def report_of(ph, scenario='start-stop', **kw):
    return {'signal': 'tone', 'scenario': scenario, 'rate': RATE, 'unexpected_failure': None, 'final': {'output_failed': ph.output_failed},
            'cycles': [{'stop_timeline': ph.stop_timeline()}], **kw}


def synth_capture(path, tl, lead=1000, channels=4, tail=3000, hz=1000, peak=0.05, end_override=None, chans=None):
    """A capture the run's own timeline predicts: silence, the tone from cue frame 0, a linear release from `release_initiated` to
    `release_end`, silence. `end_override` lets a test make the device hold the sound LONGER (or cut it earlier) than the model says."""
    sch = tl['scheduler']
    begin, end = sch['release_initiated_cue_frame'], sch['release_end_cue_frame'] if end_override is None else end_override
    n = lead + end + tail
    x = [0.0] * n
    for i in range(end):
        env = 1.0 if i < begin else max(0.0, 1.0 - (i - begin) / max(1, end - begin))
        x[lead + i] = peak * env * math.sin(2 * math.pi * hz * i / RATE)
    write_wav(path, chans or [x] * channels)
    return n


def write_wav(path, chans):
    with wave.open(path, 'wb') as w:
        w.setnchannels(len(chans)); w.setsampwidth(4); w.setframerate(RATE)
        a = array('i', [0] * (len(chans) * len(chans[0])))
        for c, x in enumerate(chans):
            a[c::len(chans)] = array('i', [int(v * 2147483647) for v in x])
        w.writeframes(a.tobytes())


class TheReleaseSignal(unittest.TestCase):
    def test_it_is_continuous_original_and_below_the_experimental_ceiling(self):
        ph, dev = tone_run(queue=0)
        chans = pcm.deinterleave(bytes(dev.captured), 4, 'S32_LE')
        sch = ph.stop_timeline()['scheduler']
        begin = sch['release_initiated_cue_frame']
        for ch in (0, 1, 2, 3):
            x = chans[ch]
            win = 48                                                   # no 1 ms window before the STOP is quiet: it is a tone, not pulses
            self.assertTrue(all(max(map(abs, x[a:a + win])) > 0.04 for a in range(0, begin - win, win)), ch)
        self.assertAlmostEqual(20 * math.log10(max(abs(v) for v in chans[0])), -26.0, delta=0.2)
        self.assertLess(20 * math.log10(max(abs(v) for v in chans[0])), -20.0)

    def test_the_loop_is_seamless(self):
        x = S.tone_asset(RATE // 10, 1000, RATE).left
        wrap = abs(x[0] - x[-1])
        self.assertLess(wrap, 0.1 * 2 * math.pi * 1000 / RATE * 1.1)    # the step across the seam is an ordinary sample step
        with self.assertRaises(ValueError):
            S.tone_asset(4801, 1000, RATE)                              # a loop that would click is refused at authoring

    def test_silence_after_the_authored_release_is_exact_zero(self):
        ph, dev = tone_run(queue=0)
        end = ph.stop_timeline()['scheduler']['release_end_cue_frame']
        x = pcm.deinterleave(bytes(dev.captured), 4, 'S32_LE')[0]
        self.assertTrue(all(v == 0.0 for v in x[end:]))

    def test_it_cannot_be_finite_or_used_with_an_unfit_rate(self):
        with self.assertRaises(ValueError):
            build_rig(O.FakeOutput(), signal='tone', cycles=3)
        with self.assertRaises(ValueError):
            S.release_cue(44105)
        with self.assertRaises(ValueError):
            build_rig(O.FakeOutput(), signal='noise')

    def test_the_marker_cue_is_unchanged_and_still_the_default(self):
        ph, mk = build_rig(O.FakeOutput())
        self.assertEqual(ph.signal, 'markers')
        self.assertIn(('A', 'left'), mk)


class StopTimeline(unittest.TestCase):
    def test_the_stop_is_placed_on_the_scheduler_software_and_device_timelines(self):
        ph, dev = tone_run(queue=768)
        tl = ph.stop_timeline()
        sch, sw, dv, md = tl['scheduler'], tl['software'], tl['device'], tl['model']
        self.assertEqual(sch['stop_command_cue_frame'], sch['release_initiated_cue_frame'])          # release starts at the command, on the scheduler timeline
        self.assertEqual(sch['release_frames'], RATE // 100)                                           # the authored ramp
        self.assertEqual(sch['release_end_cue_frame'], sch['release_initiated_cue_frame'] + RATE // 100)
        self.assertGreaterEqual(sch['final_submitted_frame'], sch['release_end_cue_frame'])            # the last submitted frame is block aligned, after the ramp
        self.assertEqual(sch['final_submitted_frame'] % BLOCK, 0)
        self.assertEqual(sch['submitted_frames_at_stop'], sch['stop_command_cue_frame'])
        self.assertEqual(dv['queue_frames_at_stop'], 768)
        self.assertTrue(dv['played_out'] and dv['termination_confirmed'])
        self.assertGreaterEqual(dv['termination_confirmed_s'], sw['first_release_block_written_s'])
        self.assertGreaterEqual(sw['command_to_first_release_block_s'], 0.0)
        self.assertEqual(md['audible_position_at_stop_frames'], sch['submitted_frames_at_stop'] - 768)
        self.assertEqual(md['predicted_stop_to_silence_frames'], 768 + RATE // 100)
        self.assertEqual(md['predicted_after_abort_frames'], 0)

    def test_the_four_latency_classes_are_distinct_fields_not_one_number(self):
        tl = tone_run()[0].stop_timeline()
        self.assertIn('command_to_first_release_block_s', tl['software'])           # software command processing
        self.assertIn('queue_frames_at_stop', tl['device'])                         # buffered output latency
        self.assertIn('termination_confirmed_s', tl['device'])                      # driver-confirmed termination
        self.assertIn('meaning', tl['model'])                                       # the physical latency is a MEASUREMENT (release-analyse), here only a model
        self.assertNotIn('measured_physical_stop_to_silence', json.dumps(tl))

    def test_an_abort_is_recorded_as_a_second_command_on_the_same_timeline(self):
        ph, _ = tone_run(abort=True)
        tl = ph.stop_timeline()
        self.assertIn('abort', tl)
        self.assertEqual(tl['abort']['command_cue_frame'] - tl['scheduler']['stop_command_cue_frame'] <= BLOCK, True)
        self.assertFalse(ph.output_failed)
        self.assertTrue(ph.silence_confirmed)                                       # the driver confirmed the drop

    def test_a_run_without_stop_has_no_timeline(self):
        ph, _ = build_rig(O.FakeOutput(), signal='tone')
        self.assertIsNone(ph.stop_timeline())

    def test_an_unreadable_queue_depth_leaves_the_prediction_unknown_not_zero(self):
        dev = O.FakeOutput(capture_limit_frames=1 << 22)
        ph, _ = build_rig(dev, rate=RATE, block=BLOCK, signal='tone')
        ph.open(); ph.go(); ph.pump(50)
        dev.delay_unknown = True
        ph.stop()
        while ph.running:
            ph.pump(4)
        md = ph.stop_timeline()['model']
        self.assertIsNone(md['predicted_stop_to_silence_frames'])
        self.assertIsNone(md['audible_position_at_stop_frames'])


class ReleaseAnalysis(Rig):
    def setUp(self):
        super().setUp()
        self.cap = os.path.join(self.scratch, 'cap.wav')
        self.rep = os.path.join(self.scratch, 'rep.json')

    def write_report(self, rep):
        with open(self.rep, 'w') as f:
            json.dump(rep, f)

    def analyse(self, *extra, cls='loopback'):
        return run(*self.base(), 'release-analyse', self.cap, self.rep, '--evidence-class', cls, *extra)

    def test_a_capture_that_matches_the_model_gives_zero_difference_at_the_end_of_the_ramp(self):
        ph, _ = tone_run(queue=768)
        rep = report_of(ph)
        synth_capture(self.cap, rep['cycles'][0]['stop_timeline'])
        self.write_report(rep)
        rc, out, err = self.analyse()
        d = json.loads(out)
        self.assertEqual(rc, 0, err)
        self.assertTrue(d['conclusive'])
        self.assertEqual(d['prediction']['frames'], 768 + 480)
        for ch in ('1', '2', '3', '4'):
            r = d['channels'][ch]
            self.assertAlmostEqual(r['stop_to_silence_frames']['-60'], 768 + 480, delta=30)       # the -60 dBFS crossing is the end of the ramp
            self.assertLessEqual(abs(r['minus_prediction_frames']['-60']), 30)
            lasts = [r['last_frame_above_dbfs'][k] for k in ('-30', '-40', '-50', '-60')]
            self.assertEqual(lasts, sorted(lasts))                                                 # a decay: lower levels end later
            self.assertAlmostEqual(r['stop_to_silence_ms']['-60'], r['stop_to_silence_frames']['-60'] * 1000 / RATE, places=6)

    def test_a_device_that_holds_the_sound_longer_than_it_claimed_shows_as_a_positive_difference(self):
        ph, _ = tone_run(queue=768)
        rep = report_of(ph)
        tl = rep['cycles'][0]['stop_timeline']
        synth_capture(self.cap, tl, end_override=tl['scheduler']['release_end_cue_frame'] + 480)    # 10 ms longer
        self.write_report(rep)
        rc, out, _ = self.analyse()
        r = json.loads(out)['channels']['1']
        self.assertGreater(r['minus_prediction_frames']['-60'], 400)

    def test_the_converter_and_path_latency_cancels_because_the_onset_anchors_the_timeline(self):
        ph, _ = tone_run(queue=768)
        rep = report_of(ph)
        results = []
        for lead in (500, 7000, 23000):
            cap = os.path.join(self.scratch, f'lead{lead}.wav')
            synth_capture(cap, rep['cycles'][0]['stop_timeline'], lead=lead)
            self.cap = cap
            self.write_report(rep) if not os.path.exists(self.rep) else None
            rc, out, _ = self.analyse()
            results.append(json.loads(out)['channels']['1']['stop_to_silence_frames']['-60'])
        self.assertEqual(len(set(results)), 1)

    def test_an_abort_is_predicted_to_stop_at_the_audible_position_of_the_stop(self):
        ph, _ = tone_run(queue=768, abort=True)
        rep = report_of(ph, 'abort')
        tl = rep['cycles'][0]['stop_timeline']
        cut = tl['model']['audible_position_at_stop_frames']
        synth_capture(self.cap, tl, end_override=cut + 1)                                         # the output ends where the queue was dropped
        self.write_report(rep)
        rc, out, err = self.analyse()
        d = json.loads(out)
        self.assertEqual(rc, 0, err)
        self.assertEqual(d['prediction']['frames'], 0)
        self.assertLessEqual(abs(d['channels']['1']['minus_prediction_frames']['-30']), 5)

    def test_it_applies_no_acceptance_threshold_and_says_what_it_does_not_establish(self):
        ph, _ = tone_run()
        rep = report_of(ph)
        synth_capture(self.cap, rep['cycles'][0]['stop_timeline'])
        self.write_report(rep)
        d = json.loads(self.analyse()[1])
        self.assertIn('NOT a qualification', d['qualification'])
        text = ' '.join(d['does_not_establish'])
        for w in ('key press', 'wall-clock', 'listening'):
            self.assertIn(w, text)
        self.assertTrue(d['establishes'])
        self.assertNotIn('pass', d)

    def test_inconclusive_results_exit_2_with_their_reason(self):
        ph, _ = tone_run(queue=768)
        rep = report_of(ph)
        tl = rep['cycles'][0]['stop_timeline']
        self.write_report(rep)
        write_wav(self.cap, [[0.0] * 20000] * 4)                                                   # no tone at all
        rc, out, _ = self.analyse()
        self.assertEqual(rc, 2)
        self.assertIn('no tone', json.loads(out)['channels']['1']['reason'])
        synth_capture(self.cap, tl, tail=0)                                                         # the tone never ends inside the capture: cut it at the STOP
        x = [0.05 * math.sin(2 * math.pi * 1000 * i / RATE) for i in range(5000)]
        write_wav(self.cap, [x] * 4)
        rc, out, _ = self.analyse()
        self.assertEqual(rc, 2)
        short = [0.0] * 1000 + [0.05 * math.sin(2 * math.pi * 1000 * i / RATE) for i in range(2000)]
        write_wav(self.cap, [short] * 4)                                                            # the capture ends before the STOP arrives
        rc, out, _ = self.analyse()
        self.assertEqual(rc, 2)
        self.assertIn('ends before the STOP', json.loads(out)['channels']['1']['reason'])

    def test_a_failed_run_does_not_describe_a_normal_stop(self):
        ph, _ = tone_run()
        rep = report_of(ph, unexpected_failure='cycle 0: the output failed')
        synth_capture(self.cap, rep['cycles'][0]['stop_timeline'])
        self.write_report(rep)
        rc, out, _ = self.analyse()
        self.assertEqual(rc, 2)
        self.assertTrue(json.loads(out)['problems'])

    def test_a_report_that_is_not_a_tone_stop_run_is_refused(self):
        ph, _ = tone_run()
        synth_capture(self.cap, ph.stop_timeline())
        for name, rep in (('markers', {**report_of(ph), 'signal': 'markers'}), ('natural', {**report_of(ph), 'scenario': 'natural'}),
                          ('rate', {**report_of(ph), 'rate': 44100}), ('no timeline', {**report_of(ph), 'cycles': [{}]}),
                          ('not a dict', [1]), ('cycle', {**report_of(ph), 'cycles': []})):
            os.path.exists(self.rep) and os.remove(self.rep)
            self.write_report(rep)
            rc, out, err = self.analyse()
            self.assertEqual(rc, 1, name)
            self.assertIn('refused', err, name)

    def test_inputs_must_live_in_the_scratch_root_and_a_long_capture_is_refused(self):
        ph, _ = tone_run()
        rep = report_of(ph)
        self.write_report(rep)
        rc, _, err = run(*self.base(), 'release-analyse', '/etc/hostname', self.rep, '--evidence-class', 'loopback')
        self.assertEqual(rc, 1)
        with wave.open(self.cap, 'wb') as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000); w.writeframes(b'\0\0' * 10)
        with open(self.cap, 'r+b') as f:
            f.seek(40); f.write((8000 * (M.MAX_RELEASE_CAPTURE_S + 1) * 2).to_bytes(4, 'little'))
        rc, _, err = self.analyse()
        self.assertEqual(rc, 1)

    def test_memory_is_levels_times_channels_not_samples(self):
        det = M.StreamingLevels(4, M.RELEASE_LEVELS_DBFS)
        for _ in range(50):
            det.feed([[0.05] * 4096] * 4)
        self.assertEqual((len(det.first), len(det.first[0]), len(det.last[0])), (4, 4, 4))
        self.assertEqual(det.pos, 50 * 4096)


class PlayTestSignalOption(Rig):
    def play(self, *extra):
        return run(*self.base(), 'play-test', '--device', 'null', '--fake', '--seconds', '1.0', '--out', os.path.join(self.scratch, f'r{len(os.listdir(self.scratch))}.json'), *extra)

    def test_the_tone_run_reports_its_stop_timeline_and_is_simulated_evidence(self):
        rc, out, err = self.play('--scenario', 'start-stop', '--signal', 'tone')
        self.assertEqual(rc, 0, err)
        path = out.split('written: ')[1].strip()
        with open(path) as f:
            d = json.load(f)
        self.assertEqual((d['signal'], d['rate']), ('tone', 48000))
        self.assertIn('stop_timeline', d['cycles'][0])
        self.assertIn('simulated', d['evidence'])
        self.assertNotIn('alignment_digital', d['cycles'][0])                  # the sparse-marker analysis is not applied to the tone

    def test_the_markers_remain_the_default_for_alignment(self):
        rc, out, err = self.play('--scenario', 'start-stop')
        path = out.split('written: ')[1].strip()
        with open(path) as f:
            d = json.load(f)
        self.assertEqual(d['signal'], 'markers')
        self.assertIn('alignment_digital', d['cycles'][0])

    def test_the_tone_is_only_for_stop_scenarios(self):
        for sc in ('natural', 'underrun', 'device-loss'):
            rc, out, err = self.play('--scenario', sc, '--signal', 'tone')
            self.assertEqual(rc, 1, sc)
            self.assertIn('--signal tone', err)

    def test_the_abort_scenario_with_the_tone_records_the_abort(self):
        rc, out, err = self.play('--scenario', 'abort', '--signal', 'tone')
        self.assertEqual(rc, 0, err)
        with open(out.split('written: ')[1].strip()) as f:
            self.assertIn('abort', json.load(f)['cycles'][0]['stop_timeline'])


if __name__ == '__main__':
    unittest.main()
