"""Loudness and true-peak measurement (ADR 0022, investigation I11): reference signals, outcomes, lifecycle.

Real ffmpeg on deterministic generated fixtures for accuracy; small fake `ffmpeg`/`ffprobe` scripts for the
failure, timeout, cancellation and malformed-output paths, so those never depend on timing luck of real decoding.
"""
import os
import shutil
import stat
import subprocess
import tempfile
import threading
import time
import unittest

from cue import loudness
from cue.loudness import Analyser, Kind, Malformed, parse_summary
from tests import audio
from tests.helpers import needs_media, read_bytes, write_bytes

D = 'b' * 64

SUMMARY = """[Parsed_ebur128_0 @ 0x1] Summary:

  Integrated loudness:
    I:         {i} LUFS
    Threshold: -30.0 LUFS

  Loudness range:
    LRA:         0.0 LU
    LRA low:   -20.0 LUFS
    LRA high:  -20.0 LUFS

  True peak:
    Peak:      {p} dBFS
"""


class Parsing(unittest.TestCase):
    def test_the_summary_is_parsed_strictly(self):
        self.assertEqual(parse_summary(SUMMARY.format(i='-23.0', p='-3.1')), (-23.0, -3.1))
        self.assertEqual(parse_summary(SUMMARY.format(i='-70.0', p='-inf')), (-70.0, float('-inf')))
        self.assertEqual(parse_summary(SUMMARY.format(i='2.3', p='-0.4')), (2.3, -0.4))

    def test_malformed_output_is_never_guessed_at(self):
        good = SUMMARY.format(i='-23.0', p='-3.1')
        for bad in ('', 'nothing here', good + good, good.replace('LUFS', 'LU', 1), good.replace('Peak:', 'Pk:'),
                    SUMMARY.format(i='nan', p='-3'), SUMMARY.format(i='-23.0', p='abc'),
                    SUMMARY.format(i='-23.0', p='1e3'), good.replace('True peak:', ''), None, 5):
            with self.assertRaises(Malformed, msg=repr(bad)[:40]):
                parse_summary(bad)


@needs_media
class ReferenceSignals(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(prefix='cue-loud-')
        cls.files = audio.build_fixtures(cls.dir)
        cls.analyser = Analyser()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, ignore_errors=True)

    def measure(self, name):
        return self.analyser.measure(self.files[name], D)

    def test_known_waveforms_match_their_documented_references_within_tolerance(self):
        for name, (lufs, peak) in audio.REFERENCE.items():
            m = self.measure(name)
            self.assertEqual(m.kind, Kind.VALID, (name, m))
            self.assertAlmostEqual(m.lufs, lufs, delta=audio.LUFS_TOLERANCE, msg=name)
            self.assertAlmostEqual(m.true_peak_dbtp, peak, delta=audio.PEAK_TOLERANCE, msg=name)
            self.assertEqual((m.method, m.digest), (loudness.METHOD, D))
            self.assertTrue(m.tool.startswith('ffmpeg '), m.tool)

    def test_loud_and_quiet_references_differ_by_exactly_their_level_difference(self):
        loud, quiet = self.measure('stereo_m12'), self.measure('stereo_m33')
        self.assertAlmostEqual(loud.lufs - quiet.lufs, 21.0, delta=0.2)

    def test_mono_is_a_single_channel_three_db_below_the_same_stereo_level(self):
        mono, stereo = self.measure('mono_m23'), self.measure('stereo_m23')
        self.assertAlmostEqual(stereo.lufs - mono.lufs, 3.0, delta=0.15)
        self.assertAlmostEqual(mono.true_peak_dbtp, stereo.true_peak_dbtp, delta=0.1)

    def test_asymmetric_stereo_reports_the_louder_channel_peak_and_the_power_sum(self):
        m = self.measure('asym')
        self.assertAlmostEqual(m.true_peak_dbtp, -20.0, delta=0.15)       # the louder channel
        self.assertAlmostEqual(m.lufs, -22.6, delta=0.15)                  # 10log10(10^-2.0 + 10^-3.0) - 3.01 + ...

    def test_true_peak_exceeds_sample_peak_for_intersample_overshoot(self):
        m = self.measure('isp_fade')
        self.assertEqual(m.kind, Kind.VALID)
        sample_peak_db = -1.0 + 20 * __import__('math').log10(0.7071)       # -4.0 dBFS by construction
        self.assertGreater(m.true_peak_dbtp - sample_peak_db, 2.5)          # the overshoot is seen, ~3 dB
        self.assertAlmostEqual(m.true_peak_dbtp, -1.0, delta=0.15)

    def test_sample_rates_are_handled_without_resampling_the_content_to_a_wrong_level(self):
        self.assertAlmostEqual(self.measure('stereo_m20_44k').lufs, -20.0, delta=0.15)

    def test_silence_near_silence_and_too_short_are_unmeasurable_with_no_numbers(self):
        for name, why in audio.UNMEASURABLE.items():
            m = self.measure(name)
            self.assertEqual(m.kind, Kind.UNMEASURABLE, name)
            self.assertEqual(m.reason, why, name)
            self.assertIsNone(m.lufs)
            self.assertIsNone(m.true_peak_dbtp)

    def test_just_long_enough_is_measured(self):
        self.assertEqual(self.measure('short_500ms').kind, Kind.VALID)

    def test_a_file_that_is_not_audio_is_invalid_not_unmeasurable(self):
        p = os.path.join(self.dir, 'junk.wav')
        write_bytes(p, b'RIFF' + b'\x00' * 200)
        m = self.analyser.measure(p, D)
        self.assertEqual(m.kind, Kind.INVALID)
        self.assertIsNone(m.lufs)

    def test_a_truncated_file_is_invalid(self):
        p = os.path.join(self.dir, 'trunc.flac')
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-i', self.files['stereo_m23'], p], check=True)
        data = read_bytes(p)
        write_bytes(p, data[:len(data) // 2])
        self.assertEqual(self.analyser.measure(p, D).kind, Kind.INVALID)

    def test_a_missing_file_is_a_failure_not_invalid_audio(self):
        self.assertEqual(self.analyser.measure(os.path.join(self.dir, 'nope.wav'), D).kind, Kind.FAILED)

    def test_multichannel_is_unsupported_not_measured_as_if_it_were_stereo(self):
        p = os.path.join(self.dir, 'six.wav')
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'sine=duration=1',
                        '-af', 'pan=5.1|c0=c0|c1=c0|c2=c0|c3=c0|c4=c0|c5=c0', p], check=True)
        m = self.analyser.measure(p, D)
        self.assertEqual(m.kind, Kind.UNSUPPORTED)
        self.assertIn('6 channels', m.reason)

    def test_a_file_without_an_audio_stream_is_unsupported(self):
        p = os.path.join(self.dir, 'video.mkv')
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=black:s=16x16:d=1',
                        '-an', p], check=True)
        self.assertEqual(self.analyser.measure(p, D).kind, Kind.UNSUPPORTED)

    def test_flac_and_mp3_inputs_are_measured_like_wav(self):
        for ext, delta in (('flac', 0.15), ('mp3', 0.8)):       # a lossy codec shifts the level a little
            p = os.path.join(self.dir, f'ref.{ext}')
            subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-i', self.files['stereo_m23'], p], check=True)
            m = self.analyser.measure(p, D)
            self.assertEqual(m.kind, Kind.VALID, ext)
            self.assertAlmostEqual(m.lufs, -23.0, delta=delta, msg=ext)

    def test_analysis_never_writes_audio_and_never_changes_the_source(self):
        before = {n: read_bytes(p) for n, p in self.files.items()}
        listing = sorted(os.listdir(self.dir))
        for name in ('stereo_m23', 'silence', 'asym'):
            self.measure(name)
        self.assertEqual(sorted(os.listdir(self.dir)), listing)         # no extra file anywhere in the directory
        for n, p in self.files.items():
            self.assertEqual(read_bytes(p), before[n], n)

    def test_the_command_line_decodes_to_a_null_sink_with_priority_and_limits(self):
        argv = self.analyser.measure_argv('/x.wav')
        self.assertEqual(argv[-2:], ['null', '-'])
        self.assertIn('-xerror', argv)
        self.assertIn('-threads', argv)
        for tool in ('nice', 'ionice', 'prlimit'):
            if shutil.which(tool):
                self.assertIn(tool, argv)
        if shutil.which('nice'):
            self.assertLess(argv.index('nice'), argv.index('ffmpeg'))


def _script(path, body):
    with open(path, 'w') as f:
        f.write('#!/bin/sh\n' + body)
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
    return path


PROBE = ('echo \'{"streams":[{"codec_type":"audio","channels":2}],"format":{"duration":"%s"}}\'\n')


class FakeTools(unittest.TestCase):
    """Failure, timeout, cancellation and cleanup, with scripted tools."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='cue-fake-')
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.pids = os.path.join(self.dir, 'pids')
        self.probe = _script(os.path.join(self.dir, 'ffprobe'), PROBE % '10.0')
        self.audio = os.path.join(self.dir, 'a.wav')
        write_bytes(self.audio, b'x')

    def analyser(self, body, probe=None, **kw):
        ff = _script(os.path.join(self.dir, 'ffmpeg'),
                     'if [ "$1" = "-version" ]; then echo "ffmpeg version fake-1.0 Copyright"; exit 0; fi\n' + body)
        return Analyser(ffmpeg=ff, ffprobe=probe or self.probe, **kw)

    def summary(self, i, p):
        return f"cat >&2 <<'EOF'\n{SUMMARY.format(i=i, p=p)}EOF\n"

    def alive(self, pid):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        try:
            with open(f'/proc/{pid}/stat') as f:
                return f.read().split(')')[-1].split()[0] != 'Z'
        except OSError:
            return False

    def sleeper(self):
        return (f'sleep 60 &\necho "$$ $!" > {self.pids}\nwait\n')

    def read_pids(self):
        for _ in range(100):
            if os.path.exists(self.pids):
                a = read_bytes(self.pids).decode().split()
                if len(a) == 2:
                    return [int(x) for x in a]
            time.sleep(0.02)
        self.fail('the scripted decoder never started')

    def test_a_good_scripted_run_parses_and_records_the_tool_identity(self):
        m = self.analyser(self.summary('-20.0', '-4.0')).measure(self.audio, D)
        self.assertEqual((m.kind, m.lufs, m.true_peak_dbtp, m.tool), (Kind.VALID, -20.0, -4.0, 'ffmpeg fake-1.0'))
        self.assertEqual(m.duration, 10.0)

    def test_malformed_and_duplicate_summaries_fail_without_numbers(self):
        for body in ('echo garbage >&2\n', self.summary('-20.0', '-4.0') * 2, self.summary('nan', '-4.0'),
                     'echo "Summary: none" >&2\n', 'exit 0\n'):
            m = self.analyser(body).measure(self.audio, D)
            self.assertEqual(m.kind, Kind.FAILED, body[:30])
            self.assertIn('malformed', m.reason)
            self.assertIsNone(m.lufs)

    def test_decoder_error_text_classifies_corrupt_and_unsupported_input(self):
        m = self.analyser('echo "x: Invalid data found when processing input" >&2\nexit 1\n').measure(self.audio, D)
        self.assertEqual(m.kind, Kind.INVALID)
        m = self.analyser('echo "Stream map \'0:a:0\' matches no streams." >&2\nexit 1\n').measure(self.audio, D)
        self.assertEqual(m.kind, Kind.UNSUPPORTED)
        m = self.analyser('echo "something odd" >&2\nexit 3\n').measure(self.audio, D)
        self.assertEqual(m.kind, Kind.FAILED)

    def test_an_unavailable_tool_is_a_failure_not_a_pass(self):
        m = Analyser(ffmpeg=os.path.join(self.dir, 'missing'), ffprobe=self.probe).measure(self.audio, D)
        self.assertEqual((m.kind, m.lufs), (Kind.FAILED, None))

    def test_a_decoder_killed_by_a_signal_is_a_failure_and_a_cpu_limit_is_a_timeout(self):
        self.assertEqual(self.analyser('kill -9 $$\n').measure(self.audio, D).kind, Kind.FAILED)
        m = self.analyser('kill -XCPU $$\n').measure(self.audio, D)
        self.assertEqual(m.kind, Kind.TIMEOUT)

    def test_timeout_kills_the_whole_process_group_and_stores_nothing(self):
        an = self.analyser(self.sleeper(), timeout=0.6)
        t = time.monotonic()
        m = an.measure(self.audio, D)
        self.assertEqual(m.kind, Kind.TIMEOUT)
        self.assertLess(time.monotonic() - t, 5)
        for pid in self.read_pids():
            self.assertFalse(self.alive(pid), pid)           # neither the shell nor its child survives

    def test_cancellation_is_prompt_and_leaves_no_process(self):
        flag = threading.Event()
        out = []
        an = self.analyser(self.sleeper())
        th = threading.Thread(target=lambda: out.append(an.measure(self.audio, D, stop=lambda: 'cancelled by test' if flag.is_set() else None)))
        th.start()
        pids = self.read_pids()
        t = time.monotonic()
        flag.set()
        th.join(5)
        self.assertFalse(th.is_alive())
        self.assertLess(time.monotonic() - t, 2)
        self.assertEqual(out[0].kind, Kind.CANCELLED)
        self.assertIsNone(out[0].lufs)
        for pid in pids:
            self.assertFalse(self.alive(pid), pid)

    def test_playback_priority_defers_a_running_measurement_and_leaves_no_process(self):
        playing = threading.Event()
        out = []
        an = self.analyser(self.sleeper())
        th = threading.Thread(target=lambda: out.append(an.measure(self.audio, D, preempt=playing.is_set)))
        th.start()
        pids = self.read_pids()
        t = time.monotonic()
        playing.set()                                         # a cue starts
        th.join(5)
        self.assertLess(time.monotonic() - t, 2)
        self.assertEqual(out[0].kind, Kind.DEFERRED)
        self.assertIsNone(out[0].lufs)
        for pid in pids:
            self.assertFalse(self.alive(pid), pid)

    def test_only_one_measurement_runs_at_a_time_in_this_process(self):
        flag = threading.Event()
        an = self.analyser(self.sleeper())
        out = []
        th = threading.Thread(target=lambda: out.append(an.measure(self.audio, D, stop=lambda: 'x' if flag.is_set() else None)))
        th.start()
        self.read_pids()
        second = self.analyser(self.summary('-20.0', '-4.0')).measure(self.audio, D)
        self.assertEqual(second.kind, Kind.FAILED)
        self.assertIn('already running', second.reason)
        flag.set()
        th.join(5)

    def test_short_and_silent_classification_uses_duration_and_peak(self):
        probe = _script(os.path.join(self.dir, 'p2'), PROBE % '0.2')
        m = self.analyser(self.summary('-70.0', '-12.0'), probe=probe).measure(self.audio, D)
        self.assertEqual((m.kind, m.reason), (Kind.UNMEASURABLE, 'too short'))
        m = self.analyser(self.summary('-70.0', '-inf')).measure(self.audio, D)
        self.assertEqual((m.kind, m.reason), (Kind.UNMEASURABLE, 'silent'))
        m = self.analyser(self.summary('-inf', '-inf')).measure(self.audio, D)
        self.assertEqual(m.kind, Kind.UNMEASURABLE)

    def test_probe_garbage_and_unprobeable_files_are_classified(self):
        bad = _script(os.path.join(self.dir, 'p3'), 'echo not-json\n')
        self.assertEqual(self.analyser(self.summary('-20.0', '-4.0'), probe=bad).measure(self.audio, D).kind, Kind.FAILED)
        none = _script(os.path.join(self.dir, 'p4'), 'echo \'{"streams":[],"format":{}}\'\n')
        self.assertEqual(self.analyser('exit 0\n', probe=none).measure(self.audio, D).kind, Kind.UNSUPPORTED)
        err = _script(os.path.join(self.dir, 'p5'), 'echo "x: Invalid data found" >&2\nexit 1\n')
        self.assertEqual(self.analyser('exit 0\n', probe=err).measure(self.audio, D).kind, Kind.INVALID)


if __name__ == '__main__':
    unittest.main()
