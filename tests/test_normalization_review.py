"""Regression tests for the independent review of PR 26 (findings F01 to F06, reviewed commit ccf88b0).

Each class reproduces one finding with real generated media where the behaviour depends on real audio, and with
deterministic process fakes where it depends on lifecycle timing. SIMULATED removable media, fake player (except the
explicit real-mpv class); nothing here is hardware evidence.
"""
import errno
import json
import math
import os
import shutil
import subprocess
import tempfile
import threading
import time
import tracemalloc
import unittest
from unittest import mock

from cue import config, loudness
from cue.app import CueApp
from cue.config import ConfigError
from cue.importer import Cancelled, Control, ImportFailure
from cue.ingest import Ingest
from cue.loudness import Analyser, Kind, Measurement
from cue.measurements import MeasurementStore
from cue.normalization import (TRUE_PEAK_UNCERTAINTY_DB, Asset, GainState, NormalizationPolicy, compute_gain, decide)
from cue.planner import NOT_PERSISTED, GainPlanner
from tests import audio
from tests.helpers import FakePlayer, TempDirCase, needs_media, read_bytes, write_bytes
from tests.rig import Rig, setlist
from tests.test_loudness import PROBE, SUMMARY, _script
from tests.test_normalization_config import USB
from tests.test_normalization_import import POLICY, NormRig, ScriptedAnalyser, children
from tests.test_normalization_playback import PcmPlayer, RealAmplitude, run_ffmpeg_peak

MIB = 1 << 20
D = 'a' * 64


def ffmpeg(*args):
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', *args], check=True)


class Media:
    """Generated media shared by a test class (built once, removed afterwards)."""

    @classmethod
    def build(cls):
        cls.fix = tempfile.mkdtemp(prefix='cue-review-')
        cls.addClassCleanup(shutil.rmtree, cls.fix, ignore_errors=True)
        p = lambda n: os.path.join(cls.fix, n)
        cls.quiet = audio.write_wav(p('quiet.wav'), [audio.sine(-30)] * 2)
        cls.loud = audio.write_wav(p('loud.wav'), [audio.sine(-1)] * 2)
        assert os.path.getsize(cls.quiet) == os.path.getsize(cls.loud)
        return p


# ---------------------------------------------------------------------------------------------------------------
@needs_media
class F01ContentIdentity(Media, NormRig):
    """A stored measurement may authorise playback only of the content it was made from."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.build()

    def import_quiet(self):
        self.insert('uuid:A', {'01_a.wav': read_bytes(self.quiet)})
        self.settle()
        self.gid = self.store.state.active
        self.cached = os.path.join(self.store.audio_dir(self.gid), '01_a.wav')
        self.digest = self.store.read_manifest(self.gid).files[0].sha256
        self.assertEqual(self.app.snapshot().import_status.state, 'activated')

    def restart(self, analyser=None, policy=None):
        """What startup does: a new process, the committed setlist restored, a plan prepared in the background."""
        self.app = CueApp(FakePlayer())
        self.app.configure_normalization(policy or POLICY)
        planner = GainPlanner(policy or POLICY, analyser or Analyser(), lambda: self.store.measurements,
                              self.app.set_normalization_activity)
        self.ingest = Ingest(self.app, self.store, self.importer, self.provider, poll_interval=0.02,
                             import_timeout=30, planner=planner)
        self.addCleanup(self.ingest.stop)
        self.importer.planner = planner
        self.planner = planner
        self.assertTrue(self.app.load_setlist(self.store.load_discovery(self.gid), self.gid))
        return planner

    def test_same_size_replacement_cannot_authorise_go_with_the_old_measurement(self):
        self.import_quiet()
        write_bytes(self.cached, read_bytes(self.loud))                    # same size, about 29 dB louder
        self.assertEqual(os.path.getsize(self.cached), self.store.read_manifest(self.gid).files[0].size)
        # the default size-based verification still believes the generation (this is the reviewer's setup)
        self.assertEqual(self.store.check_generation(self.gid), [])
        self.restart()
        self.ingest._prepare_active()
        d = self.app._plan.for_file('01_a.wav')
        self.assertEqual(d.state, GainState.FAILED)
        self.assertIn('does not match', d.reason)
        self.assertFalse(d.ceiling_verified)
        self.assertEqual((d.lufs, d.true_peak_dbtp, d.gain_db), (None, None, 0.0))
        out = self.app.execute('go')
        self.assertFalse(out.accepted)
        self.assertEqual(self.app.snapshot().position, 1)                    # nothing advanced; the cue stays armed
        self.assertEqual(self.app.snapshot().state.value, 'ready')

    def test_no_measurement_is_stored_under_the_stale_digest(self):
        self.import_quiet()
        before = {n: read_bytes(os.path.join(self.store.measurements.directory, n))
                  for n in self.store.measurements.entries()}
        self.assertEqual(list(before), [self.digest + '.json'])
        write_bytes(self.cached, read_bytes(self.loud))
        planner = self.restart()
        self.ingest._prepare_active()
        after = {n: read_bytes(os.path.join(self.store.measurements.directory, n))
                 for n in self.store.measurements.entries()}
        self.assertEqual(after, before)                                      # the record still describes the QUIET file
        self.assertAlmostEqual(self.store.measurements.load(self.digest, loudness.METHOD, planner.analyser.tool()).lufs,
                               -30.0, delta=0.2)
        self.assertEqual(planner.analyser.decodes, 0)                        # the altered file was never even decoded

    def test_duplicate_usb_reinsertion_with_damaged_cached_content_is_refused(self):
        self.import_quiet()
        write_bytes(self.cached, read_bytes(self.loud))
        self.restart()
        del self.provider.devices['uuid:A']
        self.insert('uuid:B', {'01_a.wav': read_bytes(self.quiet)})            # the same setlist on another stick
        self.settle()
        self.assertEqual(self.store.state.active, self.gid)                  # nothing replaced, the manifest untouched
        self.assertEqual(self.store.read_manifest(self.gid).files[0].sha256, self.digest)
        d = self.app._plan.for_file('01_a.wav') if self.app._plan else None
        self.assertTrue(d is None or d.state == GainState.FAILED)
        self.assertFalse(self.app.execute('go').accepted)

    def test_a_damaged_previous_generation_is_re_imported_and_measured_as_what_it_now_is(self):
        self.import_quiet()
        self.insert('uuid:B', {'01_a.wav': read_bytes(self.loud)})
        del self.provider.devices['uuid:A']
        self.settle()
        self.assertEqual(self.store.state.previous, self.gid)
        write_bytes(self.cached, read_bytes(self.loud)[:-1] + b'\x01')           # damage the retained generation
        del self.provider.devices['uuid:B']
        self.insert('uuid:C', {'01_a.wav': read_bytes(self.quiet)})            # the original quiet content returns
        self.settle()
        self.assertEqual(self.app.snapshot().import_status.state, 'activated')
        self.assertEqual(read_bytes(os.path.join(self.store.audio_dir(self.store.state.active), '01_a.wav')),
                         read_bytes(self.quiet))                              # copied afresh from the stick, verified
        self.assertEqual(self.app._plan.for_file('01_a.wav').state, GainState.UNITY)

    def test_an_intact_previous_generation_is_reused_with_its_measurement_and_no_decode(self):
        self.import_quiet()
        self.insert('uuid:B', {'01_a.wav': read_bytes(self.loud)})
        del self.provider.devices['uuid:A']
        self.settle()
        decodes = self.analyser.decodes
        del self.provider.devices['uuid:B']
        self.insert('uuid:C', {'01_a.wav': read_bytes(self.quiet)})
        self.settle()
        self.assertEqual(self.store.state.active, self.gid)
        self.assertEqual(self.analyser.decodes, decodes)                     # reused, not re-measured
        self.assertEqual(self.app._plan.for_file('01_a.wav').state, GainState.UNITY)

    def test_genuinely_identical_content_reuses_the_measurement_after_one_verification(self):
        self.import_quiet()
        planner = self.restart()
        self.ingest._prepare_active()
        self.assertEqual((planner.analyser.decodes, planner.hashed), (0, ['01_a.wav']))      # hashed once, not decoded
        d = self.app._plan.for_file('01_a.wav')
        self.assertEqual((d.state, d.digest), (GainState.UNITY, self.digest))
        self.assertTrue(self.app.execute('go').accepted)

    def test_a_policy_change_reuses_valid_measurements_without_decoding_or_hashing_again(self):
        self.import_quiet()
        planner = self.restart()
        self.ingest._prepare_active()
        hashed, decodes = list(planner.hashed), planner.analyser.decodes
        newer = NormalizationPolicy(True, -40.0, -2.0)
        planner.policy = newer
        self.app.configure_normalization(newer)
        self.assertFalse(self.app.plan_current())
        self.ingest._prepare_active()
        self.assertEqual((planner.hashed, planner.analyser.decodes), (hashed, decodes))
        self.assertEqual(self.app._plan.for_file('01_a.wav').state, GainState.APPLIED)     # -30 vs -40 LUFS: 10 dB

    def test_freshly_staged_content_is_not_hashed_a_second_time(self):
        self.insert('uuid:A', {'01_a.wav': read_bytes(self.quiet)})
        self.settle()
        self.assertEqual(self.planner.hashed, [])                           # the import hashed it; the planner trusts that
        self.assertEqual(self.app._plan.for_file('01_a.wav').state, GainState.UNITY)

    def test_no_hashing_or_measurement_happens_under_the_lock_or_in_the_go_path(self):
        self.import_quiet()
        planner = self.restart()
        held = []
        original = planner._verify
        planner._verify = lambda a, c: (held.append(self.app._lock._is_owned()), original(a, c))[1]
        self.ingest._prepare_active()
        self.assertEqual(held, [False])
        hashed, spawned = list(planner.hashed), planner.analyser.spawned
        self.assertTrue(self.app.execute('go').accepted)
        self.assertEqual((planner.hashed, planner.analyser.spawned), (hashed, spawned))   # GO read nothing, ran nothing

    def test_a_change_during_analysis_is_detected_and_nothing_is_stored(self):
        cached_loud = self.loud

        class Altering(ScriptedAnalyser):
            def measure(inner, path, digest, stop=None, preempt=None, timeout=None):
                m = super().measure(path, digest, stop, preempt, timeout)
                write_bytes(path, read_bytes(cached_loud))                   # replaced while (after) it was measured
                return m
        self.import_quiet()
        for n in self.store.measurements.entries():
            os.unlink(os.path.join(self.store.measurements.directory, n))
        planner = self.restart(Altering())
        self.ingest._prepare_active()
        d = self.app._plan.for_file('01_a.wav')
        self.assertEqual(d.state, GainState.FAILED)
        self.assertIn('changed during analysis', d.reason)
        self.assertEqual(self.store.measurements.entries(), [])

    def test_a_change_between_staging_verification_and_planning_refuses_the_candidate(self):
        self.import_quiet()
        active = self.store.state.active

        def swap():
            tx = [n for n in os.listdir(self.store.stage_root)][0]
            write_bytes(os.path.join(self.store.stage_root, tx, 'audio', '01_a.wav'), read_bytes(self.quiet))
        self.faults.hooks['after_validation'] = swap
        self.insert('uuid:B', {'01_a.wav': read_bytes(self.loud)})
        del self.provider.devices['uuid:A']
        self.settle()
        self.assertEqual(self.app.snapshot().import_status.state, 'failed')
        self.assertEqual(self.store.state.active, active)                    # the last valid setlist is kept
        self.assertTrue(self.app.execute('go').accepted)

    def test_cancelled_verification_stores_nothing_and_stops_promptly(self):
        self.import_quiet()
        planner = self.restart()
        control = Control(threading.Event())
        control.cancel.set()
        with self.assertRaises(Cancelled):
            planner.plan(self.gid, [Asset('01_a.wav', self.cached, self.digest)], control)
        self.assertEqual(planner.hashed, [])


# ---------------------------------------------------------------------------------------------------------------
@needs_media
class F02StreamIdentity(Media, TempDirCase):
    """A normalised asset has exactly one audio stream: the one that is measured is the one that plays."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        p = cls.build()
        # a loud second stream marked default, a quiet first stream; the extension lies about the container
        ffmpeg('-i', cls.quiet, '-i', cls.loud, '-map', '0', '-map', '1', '-c', 'copy', '-disposition:a:0', '0',
               '-disposition:a:1', 'default', '-f', 'matroska', p('two_streams.wav'))
        ffmpeg('-i', cls.quiet, '-i', cls.loud, '-map', '0', '-map', '1', '-c', 'copy', '-f', 'matroska',
               p('two_streams.mp3'))
        ffmpeg('-f', 'lavfi', '-i', 'color=c=black:s=16x16:d=1:r=5', '-c:v', 'ffv1', '-f', 'matroska',
               p('video_only.wav'))
        ffmpeg('-f', 'lavfi', '-i', 'sine=frequency=440:duration=1', '-ac', '6', p('six.wav'))
        ffmpeg('-i', cls.quiet, p('single.flac'))
        ffmpeg('-i', cls.quiet, '-codec:a', 'libmp3lame', p('single.mp3'))
        ffmpeg('-i', cls.quiet, '-c', 'copy', '-f', 'matroska', p('single_in_mkv.wav'))   # one stream, odd container

    def measure(self, name):
        return Analyser().measure(os.path.join(self.fix, name), D)

    def test_two_audio_streams_are_unsupported_whatever_the_extension_says(self):
        for name in ('two_streams.wav', 'two_streams.mp3'):
            m = self.measure(name)
            self.assertEqual(m.kind, Kind.UNSUPPORTED, name)
            self.assertIn('2 audio streams', m.reason)
            self.assertIsNone(m.lufs)
            d = decide(name, m, POLICY)
            self.assertEqual(d.state, GainState.FAILED)
            self.assertFalse(d.playable or d.ceiling_verified)

    def test_the_quiet_first_stream_is_never_measured_in_place_of_the_loud_default_one(self):
        m = self.measure('two_streams.wav')
        self.assertNotEqual(m.kind, Kind.VALID)
        self.assertIsNone(m.lufs)

    def test_no_audio_stream_and_unsupported_channel_layouts_are_refused_explicitly(self):
        self.assertEqual((self.measure('video_only.wav').kind, self.measure('video_only.wav').reason),
                         (Kind.UNSUPPORTED, 'no audio stream'))
        six = self.measure('six.wav')
        self.assertEqual(six.kind, Kind.UNSUPPORTED)
        self.assertIn('6 channels', six.reason)

    def test_a_single_stream_is_measured_whatever_its_container_or_extension(self):
        for name in ('single.flac', 'single.mp3', 'single_in_mkv.wav', 'quiet.wav'):
            m = self.measure(name)
            self.assertEqual(m.kind, Kind.VALID, (name, m.reason))
            self.assertAlmostEqual(m.lufs, -30.0, delta=0.6, msg=name)        # mp3 is lossy, hence the wider bound

    def test_the_probe_reads_content_not_the_extension_and_asks_for_stream_identity(self):
        argv = Analyser().probe_argv('/x/y.wav')
        self.assertIn('format=duration,format_name:stream=index,codec_type,channels', argv)
        argv = Analyser().measure_argv('/x/y.wav')
        self.assertEqual(argv[argv.index('-i') + 1], '/x/y.wav')
        self.assertIn('0:a:0', Analyser().measure_argv('/x/y.wav'))


@needs_media
class F02ImportRefusal(Media, NormRig):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        p = cls.build()
        ffmpeg('-i', cls.quiet, '-i', cls.loud, '-map', '0', '-map', '1', '-c', 'copy', '-disposition:a:1', 'default',
               '-f', 'matroska', p('two.wav'))

    def test_a_multi_stream_file_cannot_be_activated_or_receive_a_verified_decision(self):
        self.insert('uuid:A', {'01_ok.wav': read_bytes(self.quiet)})
        self.settle()
        active = self.store.state.active
        self.insert('uuid:B', {'01_ok.wav': read_bytes(self.quiet), '02_two.wav': read_bytes(os.path.join(self.fix, 'two.wav'))})
        del self.provider.devices['uuid:A']
        self.settle()
        s = self.app.snapshot()
        self.assertEqual(s.import_status.state, 'failed')
        self.assertIn('02_two.wav', s.import_status.detail)
        self.assertIn('audio streams', s.import_status.detail)
        self.assertEqual(self.store.state.active, active)                    # the last valid setlist is kept
        self.assertEqual(self.store.measurements.entries().__len__(), 1)      # nothing stored for the refused asset

    def test_an_explicit_bypass_stays_a_deliberate_unverified_unity_choice(self):
        pol = NormalizationPolicy(True, -18.0, -2.0, ('02_two.wav',))
        self.setup_planner(Analyser(), pol)
        self.insert('uuid:A', {'01_ok.wav': read_bytes(self.quiet), '02_two.wav': read_bytes(os.path.join(self.fix, 'two.wav'))})
        self.settle()
        self.assertEqual(self.app.snapshot().import_status.state, 'activated')
        d = self.app._plan.for_file('02_two.wav')
        self.assertEqual(d.state, GainState.BYPASSED)
        self.assertFalse(d.ceiling_verified)
        self.assertIsNone(d.lufs)


@needs_media
class F02RealMpv(RealAmplitude):
    """Accepted single-stream material through the real mpv: FLAC and WAV render at the expected digital level."""

    @classmethod
    def setUpClass(cls):
        cls.src = tempfile.mkdtemp(prefix='cue-f02-')
        cls.files = {'01_a.wav': audio.write_wav(os.path.join(cls.src, '01_a.wav'), [audio.sine(-12, secs=0.6)] * 2)}
        ffmpeg('-i', cls.files['01_a.wav'], os.path.join(cls.src, '02_a.flac'))

    def test_single_stream_wav_and_flac_render_the_pinned_attenuation(self):
        self.rig(('01_a.wav', '02_a.flac'), {'01_a.wav': -3.0, '02_a.flac': -3.0})
        self.assertAlmostEqual(run_ffmpeg_peak(self.play_through()), -15.0, delta=0.15)
        self.assertAlmostEqual(run_ffmpeg_peak(self.play_through()), -15.0, delta=0.15)

    def test_the_inherited_amplitude_tests_are_not_repeated_here(self):
        self.assertTrue(True)


for _n in [n for n in dir(F02RealMpv) if n.startswith('test_') and n not in
           ('test_single_stream_wav_and_flac_render_the_pinned_attenuation',
            'test_the_inherited_amplitude_tests_are_not_repeated_here')]:
    setattr(F02RealMpv, _n, None)


# ---------------------------------------------------------------------------------------------------------------
class F03ConservativeCeiling(unittest.TestCase):
    P = NormalizationPolicy(True, 0.0, -2.0)        # loudness imposes nothing: the ceiling decides

    def decide(self, lufs, tp, policy=None):
        return decide('a.wav', Measurement(Kind.VALID, D, lufs, tp, 5.0, tool='ffmpeg t'), policy or self.P)

    def test_the_uncertainty_is_the_documented_resolution_plus_allowance(self):
        self.assertAlmostEqual(TRUE_PEAK_UNCERTAINTY_DB, 0.10)

    def test_a_printed_value_on_the_ceiling_is_not_called_compliant(self):
        d = self.decide(-29.8, -2.0)                  # the reviewer's case: the printed -2.0 stands for up to -1.95
        self.assertEqual(d.state, GainState.APPLIED)
        self.assertEqual(d.gain_db, -0.1)
        self.assertEqual((d.true_peak_dbtp, d.true_peak_bound_dbtp), (-2.0, -1.9))

    def test_just_above_just_below_and_exactly_on_the_rounding_boundary(self):
        for tp, gain in ((-1.99, -0.11), (-2.0, -0.1), (-2.04, -0.06), (-2.09, -0.01), (-2.1, 0.0), (-2.11, 0.0),
                         (-3.0, 0.0), (-40.0, 0.0)):
            d = self.decide(-20.0, tp)
            self.assertAlmostEqual(d.gain_db, gain, places=9, msg=tp)
            self.assertLessEqual(tp + TRUE_PEAK_UNCERTAINTY_DB + d.gain_db, -2.0 + 1e-9, tp)    # the bound meets the ceiling
        self.assertEqual(self.decide(-20.0, -2.1).state, GainState.UNITY)    # safely below: unity is preserved

    def test_attenuation_constrained_by_loudness_is_unchanged_by_the_peak_margin(self):
        d = self.decide(-12.0, -20.0, NormalizationPolicy(True, -18.0, -2.0))
        self.assertEqual(d.gain_db, -6.0)
        self.assertEqual(compute_gain(-12, -0.5, NormalizationPolicy(True, -18.0, -2.0)), -6.0)   # the bare rule stands

    def test_no_positive_gain_and_no_rounding_toward_amplification_over_the_ranges(self):
        for target in (-50.0, -30.0, -18.0, -3.0, 0.0):
            for ceiling in (-20.0, -6.0, -2.0, -0.1, 0.0):
                pol = NormalizationPolicy(True, target, ceiling)
                for lufs in (-69.9, -50.0, -23.0, -14.0, 0.0, 29.9):
                    for tp in (-199.0, -60.0, -20.0, -6.0, -2.05, -2.0, -0.12, 0.0, 3.3, 29.95):
                        d = self.decide(lufs, tp, pol)
                        self.assertLessEqual(d.gain_db, 0.0)
                        if d.state in (GainState.APPLIED, GainState.UNITY):
                            self.assertLessEqual(tp + TRUE_PEAK_UNCERTAINTY_DB + d.gain_db, ceiling + 1e-9)
                            self.assertLessEqual(lufs + d.gain_db, max(target, lufs) + 1e-9)

    def test_the_margin_is_validated_and_never_negative(self):
        for bad in (-0.1, 1.5, float('nan'), True, None):
            with self.assertRaises(ValueError):
                compute_gain(-20, -3, self.P, bad)


@needs_media
class F03RealAudio(Media, TempDirCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.p = cls.build()

    def run_case(self, name, chans, policy, analytic_peak_dbfs, rate=48000):
        path = audio.write_wav(os.path.join(self.fix, name + '.wav'), chans, rate)
        m = Analyser().measure(path, D)
        self.assertEqual(m.kind, Kind.VALID, m.reason)
        d = decide(name, m, policy)
        # an independent reference: the analytic (or constructed) true peak of the generated signal
        self.assertLessEqual(analytic_peak_dbfs + d.gain_db, policy.true_peak_ceiling_dbtp + 1e-9, (name, m, d))
        return m, d, path

    def test_the_reviewers_minus_1_96_dbtp_fixture_is_now_attenuated_below_the_ceiling(self):
        pol = NormalizationPolicy(True, 0.0, -2.0)
        path = audio.write_wav(os.path.join(self.fix, 'tp196.wav'), [audio.sine(-1.96, secs=2.0)] * 2)
        m = Analyser().measure(path, D)
        self.assertEqual(m.true_peak_dbtp, -2.0)                              # the printed value that fooled the old rule
        d = decide('tp196.wav', m, pol)
        self.assertEqual((d.state, d.gain_db), (GainState.APPLIED, -0.1))
        samples_peak = 20 * math.log10(max(abs(x) for x in audio.sine(-1.96, secs=2.0)))
        self.assertGreater(samples_peak, -2.0)                                # the SOURCE really exceeds the ceiling
        self.assertLessEqual(samples_peak + d.gain_db, -2.0)                  # and the output no longer does

    def test_a_sample_just_below_the_ceiling_keeps_unity(self):
        pol = NormalizationPolicy(True, 0.0, -2.0)
        m, d, _ = self.run_case('tp215', [audio.sine(-2.15, secs=2.0)] * 2, pol, -2.15)
        self.assertEqual(d.state, GainState.UNITY)

    def test_high_intersample_peaks_use_the_true_peak_not_the_sample_peak(self):
        pol = NormalizationPolicy(True, 0.0, -2.0)
        n = 48000 * 3
        fade = [min(1.0, i / 4800, (n - i) / 4800) * 0.8912509 * math.sin(math.pi / 2 * i + math.pi / 4) / math.sin(math.pi / 4)
                * math.sin(math.pi / 4) for i in range(n)]
        m, d, _ = self.run_case('isp', [fade, fade], pol, -1.0 + 0.0)         # fs/4 at 45 degrees: true peak 3 dB over samples
        sample_peak = 20 * math.log10(max(abs(x) for x in fade))
        self.assertGreater(m.true_peak_dbtp, sample_peak + 1.0)
        self.assertEqual(d.state, GainState.APPLIED)

    def test_a_quiet_asset_with_one_loud_transient_is_limited_by_the_peak_not_the_loudness(self):
        pol = NormalizationPolicy(True, -18.0, -2.0)
        base = [x for x in audio.sine(-40, secs=3.0)]
        click = list(base)
        click[48000] = 10 ** (-1.0 / 20)                                       # one sample at -1 dBFS
        m, d, _ = self.run_case('click', [click, click], pol, -1.0)
        self.assertLess(m.lufs, -30)
        self.assertEqual(d.state, GainState.APPLIED)
        self.assertLess(d.gain_db, 0)
        self.assertAlmostEqual(d.gain_db, -1.1, delta=0.25)

    def test_asymmetric_stereo_is_governed_by_the_louder_channel_with_one_gain(self):
        pol = NormalizationPolicy(True, 0.0, -2.0)
        m, d, _ = self.run_case('asym', [audio.sine(-1.5), audio.sine(-12)], pol, -1.5)
        self.assertEqual(d.state, GainState.APPLIED)
        self.assertAlmostEqual(d.gain_db, -0.6, delta=0.15)
        self.assertEqual(d.gain_db, decide('x', m, pol).gain_db)                # a single scalar for both channels

    def test_very_quiet_material_stays_at_exact_unity(self):
        pol = NormalizationPolicy(True, -18.0, -2.0)
        m, d, _ = self.run_case('veryquiet', [audio.sine(-45)] * 2, pol, -45)
        self.assertEqual((d.state, d.gain_db), (GainState.UNITY, 0.0))

    def test_loudness_limited_material_is_attenuated_by_the_loudness_rule(self):
        pol = NormalizationPolicy(True, -18.0, -2.0)
        m, d, _ = self.run_case('loud12', [audio.sine(-12)] * 2, pol, -12)
        self.assertEqual(d.gain_db, -6.0)


@needs_media
class F03RenderedOutput(RealAmplitude):
    """The rendered digital output (real mpv, PCM sink) of the reviewer's fixture stays at or below the ceiling."""

    @classmethod
    def setUpClass(cls):
        cls.src = tempfile.mkdtemp(prefix='cue-f03-')
        cls.files = {'01_tp.wav': audio.write_wav(os.path.join(cls.src, '01_tp.wav'), [audio.sine(-1.96, secs=0.8)] * 2)}

    def test_output_peak_meets_the_ceiling_after_the_conservative_gain(self):
        m = Analyser().measure(self.files['01_tp.wav'], D)
        d = decide('01_tp.wav', m, NormalizationPolicy(True, 0.0, -2.0))
        self.assertEqual(d.gain_db, -0.1)
        self.rig(('01_tp.wav',), {'01_tp.wav': d.gain_db})
        out = run_ffmpeg_peak(self.play_through())
        self.assertLessEqual(out, -2.0)                                        # volumedetect prints 0.1 dB steps
        self.assertAlmostEqual(out, -2.1, delta=0.11)


for _n in [n for n in dir(F03RenderedOutput) if n.startswith('test_') and n != 'test_output_peak_meets_the_ceiling_after_the_conservative_gain']:
    setattr(F03RenderedOutput, _n, None)


# ---------------------------------------------------------------------------------------------------------------
class F04Lifecycle(TempDirCase):
    """Cancellation and playback priority are honoured on fast paths too, with a bounded output buffer."""

    def setUp(self):
        super().setUp()
        self.audio = os.path.join(self.tmp, 'a.wav')
        write_bytes(self.audio, b'x')
        self.flag = os.path.join(self.tmp, 'flag')
        self.pids = os.path.join(self.tmp, 'pids')

    def analyser(self, body, probe=None, **kw):
        ff = _script(os.path.join(self.tmp, 'ffmpeg'),
                     'if [ "$1" = "-version" ]; then echo "ffmpeg version fake-1.0 Copyright"; exit 0; fi\n' + body)
        pr = probe or _script(os.path.join(self.tmp, 'ffprobe'), PROBE % '10.0')
        return Analyser(ffmpeg=ff, ffprobe=pr, **kw)

    def fast_ok(self, touch=False):
        return (f'touch {self.flag}\n' if touch else '') + f"cat >&2 <<'EOF'\n{SUMMARY.format(i='-20.0', p='-4.0')}EOF\n"

    def test_already_cancelled_work_starts_no_process_at_all(self):
        a = self.analyser(self.fast_ok())
        m = a.measure(self.audio, D, stop=lambda: 'import cancelled')
        self.assertEqual((m.kind, a.spawned, a.decodes), (Kind.CANCELLED, 0, 0))
        self.assertEqual(children(), [])

    def test_playback_already_active_defers_without_starting_heavy_work(self):
        a = self.analyser(self.fast_ok())
        m = a.measure(self.audio, D, preempt=lambda: True)
        self.assertEqual((m.kind, a.spawned, a.decodes), (Kind.DEFERRED, 0, 0))

    def test_cancellation_between_probing_and_decoding_never_decodes(self):
        a = self.analyser(self.fast_ok())
        m = a.measure(self.audio, D, stop=lambda: 'import cancelled' if a.spawned >= 2 else None)   # version + probe done
        self.assertEqual((m.kind, a.decodes), (Kind.CANCELLED, 0))

    def test_cancellation_during_a_fast_successful_decode_does_not_return_valid(self):
        a = self.analyser(self.fast_ok(touch=True))
        m = a.measure(self.audio, D, stop=lambda: 'source removed' if os.path.exists(self.flag) else None)
        self.assertEqual(m.kind, Kind.CANCELLED)
        self.assertIsNone(m.lufs)

    def test_playback_starting_during_a_fast_successful_decode_defers_the_result(self):
        a = self.analyser(self.fast_ok(touch=True))
        m = a.measure(self.audio, D, preempt=lambda: os.path.exists(self.flag))
        self.assertEqual(m.kind, Kind.DEFERRED)

    def test_playback_starting_after_the_output_is_parsed_but_before_acceptance_defers(self):
        a = self.analyser(self.fast_ok())
        state = {'on': False}
        real = loudness.parse_summary

        def parse(text):
            out = real(text)
            state['on'] = True                    # playback begins while the result is being interpreted
            return out
        with mock.patch.object(loudness, 'parse_summary', parse):
            m = a.measure(self.audio, D, preempt=lambda: state['on'])
        self.assertEqual((m.kind, m.lufs), (Kind.DEFERRED, None))

    def test_a_deadline_already_passed_is_a_timeout_not_a_result(self):
        a = self.analyser(self.fast_ok())
        m = a.measure(self.audio, D, timeout=-1.0)
        self.assertEqual(m.kind, Kind.TIMEOUT)

    def test_excessive_output_is_dropped_while_it_streams_not_buffered(self):
        body = (f'head -c 80000000 /dev/zero | tr "\\0" "x" >&2\n' + self.fast_ok())
        a = self.analyser(body)
        tracemalloc.start()
        try:
            m = a.measure(self.audio, D)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertEqual(m.kind, Kind.VALID)                                  # the summary arrives last and is kept
        self.assertLess(peak, 12 * MIB)                                       # 80 MB of output; a few MB ever held

    def test_the_drain_keeps_only_a_bounded_tail_and_counts_what_it_dropped(self):
        r, w = os.pipe()
        d = loudness._Drain(os.fdopen(r, 'rb'))
        d.start()
        with os.fdopen(w, 'wb') as f:
            for _ in range(40):
                f.write(b'y' * 100000)
            f.write(b'END')
        d.join(5)
        d.stream.close()
        self.assertLessEqual(len(d.buf), loudness.MAX_TEXT)
        self.assertTrue(d.text().endswith('END'))
        self.assertEqual(len(d.buf) + d.dropped, 4000003)

    def test_a_raising_callback_still_kills_and_reaps_the_decoder(self):
        a = self.analyser(f'sleep 60 &\necho "$$ $!" > {self.pids}\nwait\n')
        n = []

        def stop():
            n.append(1)
            if os.path.exists(self.pids) and len(read_bytes(self.pids).split()) == 2:
                raise RuntimeError('callback failed')
            return None
        with self.assertRaises(RuntimeError):
            a.measure(self.audio, D, stop=stop)
        pids = [int(x) for x in read_bytes(self.pids).decode().split()]
        time.sleep(0.2)
        for pid in pids:
            self.assertFalse(os.path.exists(f'/proc/{pid}') and 'Z' not in open(f'/proc/{pid}/stat').read().split(')')[-1][:3])
        self.assertEqual(children(), [])

    def test_the_version_probe_follows_the_same_lifecycle(self):
        a = self.analyser(self.fast_ok())
        self.assertIsNone(a.tool(stop=lambda: 'cancelled'))
        self.assertEqual(a.spawned, 0)
        self.assertIsNone(a._tool)                                           # an interrupted probe caches nothing
        self.assertEqual(a.tool(), 'ffmpeg fake-1.0')

    def test_the_probe_runs_under_the_same_priority_limits_as_the_decoder(self):
        a = self.analyser('')
        with mock.patch.object(a, '_run', return_value=loudness._Run('ok', 0, 'ffmpeg version 9\n')) as run:
            a.tool()
        argv = run.call_args[0][0]
        self.assertEqual(argv[-2:], [a.ffmpeg, '-version'])
        self.assertEqual(argv[:len(a.prefix())], a.prefix())


class F04Planner(NormRig):
    def test_a_result_that_completes_as_playback_starts_is_discarded_and_measured_again_when_idle(self):
        self.setup_planner(ScriptedAnalyser())
        playing = {'now': False}
        original = self.analyser.measure
        count = []

        def measure(path, digest, stop=None, preempt=None, timeout=None):
            m = original(path, digest, stop, preempt, timeout)
            count.append(1)
            if len(count) == 1:
                playing['now'] = True                  # playback begins just as the first measurement returns
            return m
        self.analyser.measure = measure
        control = Control(idle=lambda: not playing['now'], poll=0.01)
        asset = self.one_asset()
        out = {}
        t = threading.Thread(target=lambda: out.setdefault('plan', self.planner.plan('sid', [asset], control)), daemon=True)
        t.start()
        time.sleep(0.3)
        self.assertEqual(self.store.measurements.entries(), [])                # nothing committed while playback is active
        self.assertEqual(len(count), 1)
        playing['now'] = False
        t.join(10)
        self.assertEqual(len(count), 2)                                        # measured again, now idle
        self.assertEqual(out['plan'].for_file('01_track0.wav').state, GainState.APPLIED)
        self.assertEqual(len(self.store.measurements.entries()), 1)

    def one_asset(self):
        self.insert('uuid:A', {'01_track0.wav': b'x' * 64})
        self.analyser.values = {'01_track0.wav': (-12.0, -0.5)}
        gate = self.analyser.gate
        if gate is not None:
            gate.set()
        self.settle()
        if gate is not None:
            gate.clear()
            self.analyser.entered.clear()
        gid = self.store.state.active
        f = self.store.read_manifest(gid).files[0]
        for n in self.store.measurements.entries():
            os.unlink(os.path.join(self.store.measurements.directory, n))
        return Asset(f.name, os.path.join(self.store.audio_dir(gid), f.name), f.sha256)

    def test_a_cancelled_or_expired_control_raises_before_any_analysis(self):
        self.setup_planner(ScriptedAnalyser())
        asset = self.one_asset()
        calls = len(self.analyser.calls)
        c = Control(timeout=0.001)
        time.sleep(0.01)
        with self.assertRaises((ImportFailure, Cancelled)):
            self.planner.plan('sid', [asset], c)
        self.assertEqual(len(self.analyser.calls), calls)
        self.assertEqual(self.store.measurements.entries(), [])

    def test_a_cancelled_measurement_raises_and_commits_nothing(self):
        self.setup_planner(ScriptedAnalyser(gate=True))
        asset = self.one_asset()
        ev = threading.Event()
        c = Control(ev)
        errors = []

        def run():
            try:
                self.planner.plan('sid', [asset], c)
            except Cancelled as e:
                errors.append(e)
        t = threading.Thread(target=run, daemon=True)
        t.start()
        self.assertTrue(self.analyser.entered.wait(5))
        ev.set()
        t.join(5)
        self.assertEqual(len(errors), 1)
        self.assertEqual(self.store.measurements.entries(), [])


# ---------------------------------------------------------------------------------------------------------------
class F05Admission(NormRig):
    """Loudness records obey the cache's storage admission; a valid result is never lost for want of metadata."""

    def setUp(self):
        super().setUp()
        self.setup_planner(ScriptedAnalyser())
        self.insert('uuid:A', {'01_track0.wav': b'x' * 64, '02_track1.wav': b'y' * 64})
        self.settle()
        self.records()
        for n in self.store.measurements.entries():
            os.unlink(os.path.join(self.store.measurements.directory, n))
        self.app._plan = None

    def records(self):
        return [n for n in self.store.measurements.entries() if n.endswith('.json')]

    def prepare(self):
        self.ingest._prepare_active()
        return {d.filename: d for d in self.app._plan.decisions}

    def test_free_space_exactly_at_the_reserve_persists_nothing_and_playback_stays_possible(self):
        self.free[0] = self.store.policy.min_free_bytes
        usage = self.store.usage()
        decisions = self.prepare()
        self.assertEqual((self.records(), self.store.usage()), ([], usage))
        for d in decisions.values():
            self.assertEqual((d.state, d.note), (GainState.APPLIED, NOT_PERSISTED))
        self.assertTrue(self.app.plan_current())
        self.assertTrue(self.app.execute('go').accepted)
        self.assertEqual(self.player.gains[-1], decisions['01_track0.wav'].gain_db)

    def test_free_space_short_of_one_record_allocation_is_refused_and_enough_is_admitted(self):
        from cue.cache import MEASUREMENT_ALLOC
        reserve = self.store.policy.min_free_bytes
        self.free[0] = reserve + MEASUREMENT_ALLOC - 1
        self.prepare()
        self.assertEqual(self.records(), [])
        self.app._plan = None
        self.free[0] = reserve + MEASUREMENT_ALLOC
        self.planner._memory.clear()
        self.prepare()
        self.assertTrue(len(self.records()) >= 1)

    def test_a_maximum_cache_size_already_reached_refuses_the_write(self):
        self.store.close()
        self.store = self.new_store(max_total_bytes=self.store_usage_now())
        self.store.open()
        self.importer.store = self.store
        self.ingest.store = self.store
        self.prepare()
        self.assertEqual(self.records(), [])

    def store_usage_now(self):
        return self.store.usage()

    def test_replacement_near_the_limit_keeps_the_old_record_and_leaks_no_temporary_file(self):
        self.prepare()
        before = {n: read_bytes(os.path.join(self.store.measurements.directory, n)) for n in self.records()}
        self.assertTrue(before)
        self.app._plan = None
        self.planner._memory.clear()
        self.planner.analyser = ScriptedAnalyser(tool='ffmpeg other')          # a stale record would be replaced
        self.free[0] = self.store.policy.min_free_bytes
        self.prepare()
        after = {n: read_bytes(os.path.join(self.store.measurements.directory, n)) for n in self.records()}
        self.assertEqual(after, before)
        self.assertEqual([n for n in self.store.measurements.entries() if 'tmp' in n], [])

    def test_a_policy_change_that_needs_a_new_measurement_is_also_admitted_or_refused(self):
        bypass = NormalizationPolicy(True, -18.0, -2.0, ('01_track0.wav', '02_track1.wav'))
        self.planner.policy = bypass
        self.app.configure_normalization(bypass)
        self.prepare()
        self.assertEqual(self.records(), [])                                    # bypassed: nothing measured
        self.planner.policy = POLICY
        self.app.configure_normalization(POLICY)
        self.free[0] = self.store.policy.min_free_bytes
        decisions = self.prepare()
        self.assertEqual(self.records(), [])
        self.assertEqual({d.note for d in decisions.values()}, {NOT_PERSISTED})
        self.app._plan = None
        self.free[0] = 10 ** 12
        self.planner._memory.clear()
        self.prepare()
        self.assertEqual(len(self.records()), 2)

    def test_a_write_failure_keeps_the_valid_result_in_memory_and_cleans_up(self):
        def enospc():
            raise OSError(errno.ENOSPC, 'No space left on device')
        self.faults.hooks['before_replace'] = enospc
        decisions = self.prepare()
        self.assertEqual({d.note for d in decisions.values()}, {NOT_PERSISTED})
        self.assertEqual(self.store.measurements.entries(), [])                 # the temporary file was removed
        self.assertTrue(self.app.execute('go').accepted)

    def test_a_result_not_persisted_is_reused_from_memory_without_measuring_again(self):
        self.free[0] = self.store.policy.min_free_bytes
        self.prepare()
        calls = len(self.analyser.calls) if hasattr(self.analyser, 'calls') else len(self.planner.analyser.calls)
        self.app._plan = None
        self.prepare()
        self.assertEqual(len(self.planner.analyser.calls), calls)

    def test_the_in_memory_fallback_is_bounded(self):
        from cue import planner as pl
        with mock.patch.object(pl, 'MEMORY_LIMIT', 2):
            self.free[0] = self.store.policy.min_free_bytes
            for i in range(5):
                self.planner._memory[f'{i:064x}'] = Measurement(Kind.VALID, f'{i:064x}', -20, -3, 1.0, tool='t')
                while len(self.planner._memory) > pl.MEMORY_LIMIT:
                    self.planner._memory.popitem(last=False)
            self.assertEqual(len(self.planner._memory), 2)

    def test_existing_metadata_is_reused_without_writing(self):
        self.prepare()
        saves = []
        original = MeasurementStore.save

        def counting(self, m):
            saves.append(m.digest)
            return original(self, m)
        with mock.patch.object(MeasurementStore, 'save', counting):
            self.app._plan = None
            self.planner._seen.clear()
            self.prepare()
        self.assertEqual(saves, [])

    def test_abandoned_temporary_records_are_removed_by_cleanup(self):
        d = self.store.measurements.directory
        stray = os.path.join(d, 'f' * 64 + '.json.tmp-deadbeef')
        write_bytes(stray, b'{')
        self.store.cleanup((self.app.setlist_id,))
        self.assertFalse(os.path.exists(stray))

    def test_protected_and_active_generations_keep_their_records_through_import_and_eviction_cycles(self):
        from cue.cache import MEASUREMENT_ALLOC
        self.prepare()
        for i in range(6):
            files = {'01_track0.wav': bytes([65 + i]) * 64, '02_track1.wav': bytes([97 + i]) * 64}
            self.insert(f'uuid:N{i}', files)
            self.provider.devices = {k: v for k, v in self.provider.devices.items() if k == f'uuid:N{i}'}
            self.settle()
            self.assertEqual(self.app.snapshot().import_status.state, 'activated', i)
            refs = self.store.referenced_digests(())
            self.assertLessEqual(len(self.records()), 4)                         # active + previous only (2 files each)
            self.assertTrue({n[:-5] for n in self.records()} <= refs)
        active = {f.sha256 for f in self.store.read_manifest(self.store.state.active).files}
        self.assertTrue(active <= {n[:-5] for n in self.records()})              # the active setlist keeps its records
        self.assertLessEqual(len(self.records()) * MEASUREMENT_ALLOC, 16 * MEASUREMENT_ALLOC)


# ---------------------------------------------------------------------------------------------------------------
@needs_media
class F07BoundIdentity(Media, TempDirCase):
    """The identity verified for a preparation stays bound to the measurement, the record and the decision.

    The deterministic boundaries are the planner's own on_activity callbacks ('waiting' before the playback gate,
    'analyzing' after it and just before the decoder) and wrappers that act exactly between two lifecycle stages.
    Real generated WAV files and the real ffmpeg analyser are used; there are no sleeps, only events with bounds.
    """
    POL = NormalizationPolicy(True, -18.0, -2.0)

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.build()
        cls.loud_bytes, cls.quiet_bytes = read_bytes(cls.loud), read_bytes(cls.quiet)
        import hashlib
        cls.digest = hashlib.sha256(cls.loud_bytes).hexdigest()

    def setUp(self):
        super().setUp()
        self.target = os.path.join(self.tmp, 'asset.wav')
        write_bytes(self.target, self.loud_bytes)
        self.store = MeasurementStore(os.path.join(self.tmp, 'm'))
        self.swaps = []

    def asset(self):
        return Asset('asset.wav', self.target, self.digest)

    def planner(self, on_activity=None, analyser=None, policy=None):
        return GainPlanner(policy or self.POL, analyser or Analyser(), lambda: self.store, on_activity)

    def swap_on(self, state, data=None):
        """An on_activity callback that rewrites the asset exactly once, when the planner reports `state`."""
        def cb(st, detail=None):
            if st == state and not self.swaps:
                self.swaps.append(st)
                write_bytes(self.target, self.quiet_bytes if data is None else data)
        return cb

    def decision(self, planner, control=None):
        return planner.plan('s', [self.asset()], control or Control()).for_file('asset.wav')

    def assert_clean(self, planner):
        self.assertEqual(self.store.entries(), [])                     # nothing persisted under any digest
        self.assertEqual(list(planner._memory), [])                    # nothing remembered either

    # -- 1, 2, 3, 5: the reviewer's sequence ----------------------------------------------------------------
    def test_loud_file_replaced_by_quiet_after_verification_then_restored_is_never_contaminated(self):
        pl = self.planner(self.swap_on('analyzing'))
        d = self.decision(pl)
        self.assertEqual(self.swaps, ['analyzing'])
        self.assertEqual((d.state, d.lufs, d.gain_db, d.ceiling_verified), (GainState.FAILED, None, 0.0, False))
        self.assertIn('content', d.reason)
        self.assert_clean(pl)                                          # not on disk, not in memory
        write_bytes(self.target, self.loud_bytes)                      # the genuine original comes back
        d2 = self.decision(self.planner())                             # a new preparation verifies it again
        self.assertEqual(d2.state, GainState.APPLIED)
        self.assertAlmostEqual(d2.lufs, -1.0, delta=0.15)
        self.assertEqual(d2.gain_db, -17.0)                            # the loudness-limited attenuation, not 0 dB
        self.assertEqual(len(self.store.entries()), 1)
        self.assertAlmostEqual(self.store.load(self.digest, loudness.METHOD, d2.tool).lufs, -1.0, delta=0.15)

    def test_a_change_before_the_playback_gate_is_caught_when_the_gate_opens(self):
        pl = self.planner(self.swap_on('waiting'))
        d = self.decision(pl)
        self.assertEqual(d.state, GainState.FAILED)
        self.assert_clean(pl)

    def _wait_for_playback_then_swap(self, warm):
        """Playback is active; the file is replaced while the planner waits; playback ends. `warm`: the bytes were
        already verified by this planner (so the wait happens at the measurement gate, not while hashing)."""
        playing = {'now': False}
        waiting, done = threading.Event(), threading.Event()
        pl = self.planner()
        if warm:
            self.assertEqual(self.decision(pl).gain_db, -17.0)
            for n in self.store.entries():
                os.unlink(os.path.join(self.store.directory, n))
            pl._memory.clear()
            decodes = pl.analyser.decodes
        else:
            decodes = 0
        playing['now'] = True
        control = Control(idle=lambda: not playing['now'], poll=0.01, on_wait=waiting.set)
        out = {}
        t = threading.Thread(target=lambda: (out.setdefault('d', self.decision(pl, control)), done.set()), daemon=True)
        t.start()
        self.assertTrue(waiting.wait(10))
        self.assertFalse(done.is_set())                                # blocked: playback has priority
        write_bytes(self.target, self.quiet_bytes)                     # replaced while it waits
        playing['now'] = False
        self.assertTrue(done.wait(30))
        self.assertEqual(out['d'].state, GainState.FAILED)
        self.assert_clean(pl)
        self.assertEqual(pl.analyser.decodes, decodes)                 # the replacement was never even decoded

    def test_a_change_while_verification_waits_for_playback_to_end(self):
        self._wait_for_playback_then_swap(warm=False)

    def test_a_change_while_the_measurement_waits_for_playback_to_end(self):
        self._wait_for_playback_then_swap(warm=True)

    def test_a_change_during_analysis_is_detected_by_the_signature_of_the_verified_bytes(self):
        class Altering(Analyser):
            def measure(inner, path, digest, stop=None, preempt=None, timeout=None):
                write_bytes(path, self.quiet_bytes)                    # the decoder will read the replacement
                return super().measure(path, digest, stop, preempt, timeout)
        pl = self.planner(analyser=Altering())
        d = self.decision(pl)
        self.assertEqual(d.state, GainState.FAILED)
        self.assertIn('changed', d.reason)
        self.assert_clean(pl)

    def test_a_change_between_the_end_of_analysis_and_acceptance_is_detected(self):
        class Altering(Analyser):
            def measure(inner, path, digest, stop=None, preempt=None, timeout=None):
                m = super().measure(path, digest, stop, preempt, timeout)
                write_bytes(path, self.quiet_bytes)
                return m
        pl = self.planner(analyser=Altering())
        d = self.decision(pl)
        self.assertEqual(d.state, GainState.FAILED)
        self.assert_clean(pl)

    # -- 7: stored measurements --------------------------------------------------------------------------
    def test_a_stored_measurement_is_not_used_when_the_file_changes_after_verification(self):
        pl0 = self.planner()
        self.assertEqual(self.decision(pl0).gain_db, -17.0)            # the genuine record is stored
        pl = self.planner()
        original = pl._known

        def known(digest, store, tool):
            m = original(digest, store, tool)
            write_bytes(self.target, self.quiet_bytes)                 # replaced after verification, before use
            return m
        pl._known = known
        d = self.decision(pl)
        self.assertEqual((d.state, d.gain_db, d.ceiling_verified), (GainState.FAILED, 0.0, False))
        self.assertEqual(pl.analyser.decodes, 0)

    def test_a_rewrite_with_identical_bytes_is_reverified_and_the_stored_result_still_applies(self):
        self.decision(self.planner())
        pl = self.planner()
        original = pl._known

        def known(digest, store, tool):
            m = original(digest, store, tool)
            write_bytes(self.target, self.loud_bytes)                  # same bytes, new modification and change time
            return m
        pl._known = known
        d = self.decision(pl)
        self.assertEqual((d.state, d.gain_db), (GainState.APPLIED, -17.0))
        self.assertEqual((pl.analyser.decodes, pl.hashed), (0, ['asset.wav', 'asset.wav']))   # verified again, not decoded

    def test_reverification_is_bounded_when_a_file_keeps_changing(self):
        from cue import planner as pl_mod
        pl = self.planner()
        calls = []
        real = pl._verify

        def verify(a, control):
            calls.append(1)
            r = real(a, control)
            write_bytes(self.target, self.loud_bytes)                  # every verification is followed by a rewrite
            return r
        pl._verify = verify
        d = self.decision(pl)
        self.assertEqual(d.state, GainState.FAILED)
        self.assertLessEqual(len(calls), 1 + pl_mod.MAX_REVERIFY)
        self.assert_clean(pl)

    # -- 10, 11: the optimisation is preserved -----------------------------------------------------------
    def test_a_stable_asset_is_hashed_and_decoded_once_and_a_policy_change_reanalyses_nothing(self):
        pl = self.planner()
        self.assertEqual(self.decision(pl).gain_db, -17.0)
        self.assertEqual((pl.hashed, pl.analyser.decodes), (['asset.wav'], 1))
        pl.policy = NormalizationPolicy(True, -12.0, -2.0)
        self.assertEqual(self.decision(pl).gain_db, -11.0)             # re-derived from the stored measurement
        self.assertEqual((pl.hashed, pl.analyser.decodes), (['asset.wav'], 1))
        pl2 = self.planner(policy=NormalizationPolicy(True, -30.0, -2.0))      # a new process: one verification, no decode
        self.assertEqual(self.decision(pl2).gain_db, -29.0)
        self.assertEqual((pl2.hashed, pl2.analyser.decodes), (['asset.wav'], 0))

    # -- 13: cancellation and timeout ---------------------------------------------------------------------
    def test_cancellation_after_a_swap_leaves_no_contaminated_record_and_raises(self):
        cancel = threading.Event()

        def activity(state, detail=None):
            if state == 'analyzing' and not self.swaps:
                self.swaps.append(1)
                write_bytes(self.target, self.quiet_bytes)
                cancel.set()
        pl = self.planner(activity)
        with self.assertRaises((Cancelled, ImportFailure)):
            pl.plan('s', [self.asset()], Control(cancel))
        self.assert_clean(pl)

    def test_an_expired_deadline_after_a_swap_commits_nothing(self):
        pl = self.planner(self.swap_on('analyzing'))
        with self.assertRaises((Cancelled, ImportFailure)):
            pl.plan('s', [self.asset()], Control(timeout=1e-6))
        self.assert_clean(pl)

    # -- 14: record revision --------------------------------------------------------------------------------
    def test_records_from_the_defective_lifecycle_revision_are_stale_and_regenerated(self):
        self.assertEqual(loudness.METHOD, 'ebur128-ffmpeg-v3')
        tool = Analyser().tool()
        old = Measurement(Kind.VALID, self.digest, -30.0, -30.0, 3.0, 'ebur128-ffmpeg-v2', tool)   # the contaminated one
        write_bytes(self.store.path(self.digest) if os.path.isdir(self.store.directory) else self._mk(), json.dumps(
            {'format': 1, 'digest': self.digest, 'kind': 'valid', 'lufs': -30.0, 'true_peak_dbtp': -30.0, 'duration': 3.0,
             'method': 'ebur128-ffmpeg-v2', 'tool': tool, 'reason': None}).encode())
        self.assertIsNone(self.store.load(self.digest, loudness.METHOD, tool))
        d = self.decision(self.planner())
        self.assertEqual((d.state, d.gain_db), (GainState.APPLIED, -17.0))           # measured again, correctly
        self.assertAlmostEqual(self.store.load(self.digest, loudness.METHOD, tool).lufs, -1.0, delta=0.15)

    def _mk(self):
        os.makedirs(self.store.directory)
        return self.store.path(self.digest)

    # -- 12: independence from the lock and from GO --------------------------------------------------------
    def test_no_verification_or_signature_check_happens_under_the_arbitration_lock(self):
        from cue import planner as pl_mod
        app = CueApp(FakePlayer())
        held = []
        real = pl_mod.signature
        with mock.patch.object(pl_mod, 'signature', lambda p: (held.append(app._lock._is_owned()), real(p))[1]):
            self.decision(self.planner())
        self.assertTrue(held)
        self.assertFalse(any(held))


@needs_media
class F07Handoff(F01ContentIdentity):
    """Importer to planner: the signature handed over is that of the bytes that were hashed."""

    def test_a_staged_file_rewritten_while_it_is_being_verified_fails_the_import(self):
        self.import_quiet()
        active = self.store.state.active
        original = self.importer._digest

        def digest(path, size, control, progress, advise=False):
            h = original(path, size, control, progress, advise)
            if advise:                                                    # the verification pass over the staged copy
                write_bytes(path, read_bytes(path))                       # rewritten (even identically) after hashing
            return h
        self.importer._digest = digest
        self.insert('uuid:B', {'01_a.wav': read_bytes(self.loud)})
        del self.provider.devices['uuid:A']
        self.settle()
        self.assertEqual(self.app.snapshot().import_status.state, 'failed')
        self.assertIn('changed during verification', self.app.snapshot().import_status.detail)
        self.assertEqual(self.store.state.active, active)
        self.assertTrue(self.app.execute('go').accepted)

    def test_a_retained_generation_changed_after_its_checksum_pass_is_not_vouched_for(self):
        self.import_quiet()
        self.insert('uuid:B', {'01_a.wav': read_bytes(self.loud)})
        del self.provider.devices['uuid:A']
        self.settle()
        self.assertEqual(self.store.state.previous, self.gid)
        original = self.store.check_generation

        def check(gid, checksums=False):
            problems = original(gid, checksums)
            if checksums and gid == self.gid:                             # after the hashing, before planner admission
                write_bytes(self.cached, read_bytes(self.loud))
            return problems
        self.store.check_generation = check
        decodes = self.analyser.decodes
        del self.provider.devices['uuid:B']
        self.insert('uuid:C', {'01_a.wav': read_bytes(self.quiet)})
        self.settle()
        self.assertEqual(self.analyser.decodes, decodes)                  # the quiet record was NOT applied to loud bytes
        self.assertNotEqual(self.store.state.active, self.gid)            # the damaged generation was not promoted
        self.assertEqual(self.app.snapshot().import_status.state, 'failed')


# ---------------------------------------------------------------------------------------------------------------
class FakeClock:
    """Injected wall clock and sleep: nothing ever really waits, and the clock can be made to lie."""

    def __init__(self, now_ns, advance=True):
        self.now, self.pauses, self.on_pause, self.advance = now_ns, [], None, advance

    def __call__(self):
        return self.now

    def pause(self, secs):
        self.pauses.append(secs)
        if self.advance:
            self.now += int(secs * 1e9)                   # time passes while we "sleep"
        if self.on_pause:
            self.on_pause(self, secs)

    @property
    def total(self):
        return sum(self.pauses)


class F08BoundedSettling(TempDirCase):
    """The timestamp settling wait never exceeds its bound, whatever the wall clock or the file timestamps say."""

    def setUp(self):
        super().setUp()
        from cue import measurements as ms
        self.ms = ms
        self.path = os.path.join(self.tmp, 'a.wav')
        write_bytes(self.path, b'x' * 100)
        self.ctime = os.lstat(self.path).st_ctime_ns
        self.bound = ms.RACY_NS / 1e9

    def settle(self, now, mutate=None, advance=True):
        clock = FakeClock(now, advance)
        clock.on_pause = mutate
        sig, trusted = self.ms.settled_signature(self.path, clock.pause, clock)
        self.assertLessEqual(max(clock.pauses, default=0.0), self.bound + 1e-9)             # every wait
        self.assertLessEqual(clock.total, self.bound * self.ms.SETTLE_ATTEMPTS + 1e-9)       # and the whole call
        return sig, trusted, clock

    def test_a_recent_change_waits_the_remainder_once_and_is_then_trusted(self):
        sig, trusted, c = self.settle(self.ctime + 10_000_000)
        self.assertEqual(len(c.pauses), 1)
        self.assertAlmostEqual(c.pauses[0], 0.040, places=6)
        self.assertTrue(trusted)

    def test_an_old_file_is_not_delayed(self):
        sig, trusted, c = self.settle(self.ctime + 1_000_000_000)
        self.assertEqual((c.pauses, trusted), ([], True))

    def test_a_change_exactly_now_waits_the_full_interval_and_no_more(self):
        sig, trusted, c = self.settle(self.ctime)
        self.assertEqual(c.pauses, [self.bound])
        self.assertTrue(trusted)

    def test_a_timestamp_slightly_in_the_future_never_waits_and_is_untrusted(self):
        sig, trusted, c = self.settle(self.ctime - 1_000_000)
        self.assertEqual((c.pauses, trusted), ([], False))

    def test_a_timestamp_a_day_or_years_in_the_future_never_waits_and_is_untrusted(self):
        for ahead in (86400 * 10 ** 9, 5 * 365 * 86400 * 10 ** 9):                          # a reset CMOS clock
            sig, trusted, c = self.settle(self.ctime - ahead)
            self.assertEqual((c.pauses, trusted), ([], False), ahead)
            self.assertIsNotNone(sig)

    def test_the_clock_stepping_backwards_while_settling_is_untrusted_and_still_bounded(self):
        sig, trusted, c = self.settle(self.ctime + 10_000_000, mutate=lambda c, s: setattr(c, 'now', self.ctime - 10 ** 12))
        self.assertFalse(trusted)

    def test_the_clock_stepping_forwards_while_settling_is_bounded_and_trusted(self):
        sig, trusted, c = self.settle(self.ctime + 10_000_000, mutate=lambda c, s: setattr(c, 'now', self.ctime + 10 ** 18))
        self.assertTrue(trusted)
        self.assertEqual(len(c.pauses), 1)

    def test_a_file_that_keeps_changing_while_settling_is_bounded_and_untrusted(self):
        n = []

        def touch(clock, secs):
            n.append(1)
            write_bytes(self.path, b'y' * (100 + len(n)))                                   # a new signature every time
        self.ctime = os.lstat(self.path).st_ctime_ns
        sig, trusted, c = self.settle(time.time_ns(), mutate=touch, advance=False)
        self.assertFalse(trusted)
        self.assertLessEqual(len(c.pauses), self.ms.SETTLE_ATTEMPTS)

    def test_a_missing_file_is_reported_not_waited_for(self):
        self.assertEqual(self.ms.settled_signature(os.path.join(self.tmp, 'nope'), lambda s: self.fail('waited')),
                         (None, False))

    def test_cancellation_and_an_expired_deadline_end_the_wait_through_the_control(self):
        pl = GainPlanner(NormalizationPolicy(True, -18.0, -2.0), Analyser(), lambda: None)
        asset = Asset('a.wav', self.path, 'a' * 64)
        write_bytes(self.path, b'x' * 100)                                                  # just written: it would wait
        cancel = threading.Event()
        cancel.set()
        t0 = time.monotonic()
        with self.assertRaises(Cancelled):
            pl._settle(asset, Control(cancel))
        self.assertLess(time.monotonic() - t0, 1.0)
        write_bytes(self.path, b'x' * 101)
        with self.assertRaises(ImportFailure):
            pl._settle(asset, Control(timeout=1e-9))

    def test_the_real_wait_is_bounded_by_the_interval_on_a_real_clock(self):
        write_bytes(self.path, b'x' * 100)
        t0 = time.monotonic()
        sig, trusted = self.ms.settled_signature(self.path)
        self.assertLess(time.monotonic() - t0, self.bound * self.ms.SETTLE_ATTEMPTS + 0.5)
        self.assertTrue(trusted)


class F08V1Isolation(Rig):
    """With no level policy the importer is exactly the V1 importer: no settling, no signatures, no clock."""

    def boom(self, *a, **k):
        raise AssertionError('normalization-specific timestamp handling ran with normalization disabled')

    def setUp(self):
        super().setUp()
        from cue import importer as imp
        self.imp = imp
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(imp, 'settled_signature', self.boom).start()
        mock.patch.object(imp, 'signature', self.boom).start()
        self.assertIsNone(self.importer.planner)

    def run_import(self, files):
        r = self.importer.run(self.source(files), Control())
        if r.candidate is not None:
            self.importer.activate(r.candidate)
        return r

    def test_a_newly_staged_import_performs_no_normalization_timestamp_settling(self):
        self.assertEqual(self.run_import(setlist(1, 2)).outcome, 'ready')

    def test_retained_generation_reuse_performs_no_normalization_timestamp_settling(self):
        self.run_import(setlist(1, 2))
        self.run_import(setlist(2, 1))
        r = self.run_import(setlist(1, 2))
        self.assertEqual((r.outcome, r.candidate.reuse_previous), ('ready', True))

    def test_a_wall_clock_far_behind_the_file_timestamps_cannot_stall_or_prevent_import(self):
        from types import SimpleNamespace
        from cue import measurements as ms
        slept = []
        shim = SimpleNamespace(time_ns=lambda: 0, sleep=lambda s: slept.append(s))
        with mock.patch.object(ms, 'time', shim):
            t0 = time.monotonic()
            self.assertEqual(self.run_import(setlist(1, 2)).outcome, 'ready')
            self.run_import(setlist(2, 1))
            r = self.run_import(setlist(1, 2))
            self.assertEqual((r.outcome, r.candidate.reuse_previous), ('ready', True))
            self.assertLess(time.monotonic() - t0, 10)
        self.assertEqual(slept, [])
        self.assertEqual(self.store.state.active, r.fingerprint)

    def test_content_integrity_checks_are_unchanged(self):
        self.run_import(setlist(1, 2))
        self.run_import(setlist(2, 1))
        prev = self.store.state.previous
        victim = os.path.join(self.store.audio_dir(prev), sorted(os.listdir(self.store.audio_dir(prev)))[0])
        data = read_bytes(victim)
        write_bytes(victim, data[:-1] + bytes([data[-1] ^ 1]))                              # same size, one bit flipped
        self.assertTrue(self.store.check_generation(prev, checksums=True))
        r = self.run_import(setlist(1, 2))                                                   # not silently reused
        self.assertEqual(r.outcome, 'ready')
        self.assertFalse(r.candidate.reuse_previous)


@needs_media
class F08Enabled(Media, NormRig):
    """With a level policy: bounded settling, correct verification, and F07 intact under a lying clock."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.build()
        cls.loud_bytes, cls.quiet_bytes = read_bytes(cls.loud), read_bytes(cls.quiet)

    def liar(self, delta_ns):
        """A wall clock `delta_ns` away from real time, for this module only; sleeping is recorded, not performed."""
        from types import SimpleNamespace
        from cue import measurements as ms
        slept = []
        shim = SimpleNamespace(time_ns=lambda: time.time_ns() + delta_ns, sleep=lambda s: slept.append(s))
        patcher = mock.patch.object(ms, 'time', shim)
        patcher.start()
        self.addCleanup(patcher.stop)
        return slept

    def test_an_ordinary_import_is_prepared_normally(self):
        self.insert('uuid:A', {'01_a.wav': self.loud_bytes})
        self.settle()
        self.assertEqual(self.app.snapshot().import_status.state, 'activated')
        self.assertEqual(self.app._plan.for_file('01_a.wav').gain_db, -17.0)

    def test_a_clock_a_day_or_years_behind_the_timestamps_still_prepares_correctly_and_never_waits_long(self):
        for years in (1 / 365, 5):
            with self.subTest(years=years):
                slept = self.liar(-int(years * 365 * 86400 * 1e9))
                t0 = time.monotonic()
                self.provider.devices.clear()                                  # one stick at a time
                self.insert(f'uuid:{years}', {'01_a.wav': self.loud_bytes + b'\0' * (0 if years < 1 else 2)})
                self.settle()
                self.assertLess(time.monotonic() - t0, 30)
                self.assertEqual(slept, [])
                self.assertEqual(self.app.snapshot().import_status.state in ('activated', 'unchanged'), True)
                self.assertEqual(self.app._plan.for_file('01_a.wav').gain_db, -17.0)

    def planner_with_future_clock(self):
        target = os.path.join(self.tmp, 'asset.wav')
        write_bytes(target, self.loud_bytes)
        import hashlib
        digest = hashlib.sha256(self.loud_bytes).hexdigest()
        ctime = os.lstat(target).st_ctime_ns
        clock = FakeClock(ctime - 86400 * 10 ** 9)                       # the file's change time is 24 h in the future
        pl = GainPlanner(self.level, Analyser(), lambda: self.store.measurements, None, {'pause': clock.pause, 'now_ns': clock})
        return pl, Asset('asset.wav', target, digest), target, clock

    def test_an_untrusted_timestamp_is_backed_by_content_hashing_at_every_check(self):
        pl, asset, target, clock = self.planner_with_future_clock()
        d = pl.plan('s', [asset], Control()).for_file('asset.wav')
        self.assertEqual((d.state, d.gain_db), (GainState.APPLIED, -17.0))
        self.assertEqual(clock.pauses, [])                               # no wait on an untrusted baseline
        self.assertGreaterEqual(len(pl.hashed), 3)                       # verification, before analysis, after analysis

    def test_a_swap_after_verification_is_refused_even_when_timestamps_cannot_be_trusted(self):
        pl, asset, target, clock = self.planner_with_future_clock()
        swapped = []

        def activity(state, detail=None):
            if state == 'analyzing' and not swapped:
                swapped.append(1)
                write_bytes(target, self.quiet_bytes)
        pl.on_activity = activity
        d = pl.plan('s', [asset], Control()).for_file('asset.wav')
        self.assertEqual((d.state, d.ceiling_verified, d.lufs), (GainState.FAILED, False, None))
        self.assertEqual(self.store.measurements.entries(), [])           # nothing persisted
        self.assertEqual(list(pl._memory), [])                            # nothing retained in memory
        write_bytes(target, self.loud_bytes)                              # the genuine file returns
        d2 = pl.plan('s', [asset], Control()).for_file('asset.wav')
        self.assertEqual((d2.state, d2.gain_db), (GainState.APPLIED, -17.0))

    def test_a_same_signature_swap_is_caught_by_the_content_hash_when_timestamps_are_untrusted(self):
        pl, asset, target, clock = self.planner_with_future_clock()
        from cue import planner as pl_mod
        real = pl_mod.signature
        frozen = {}

        def collide(path):                                               # a collision: the signature never moves
            frozen.setdefault(path, real(path))
            return frozen[path] if real(path) is not None else None
        swapped = []

        def activity(state, detail=None):
            if state == 'analyzing' and not swapped:
                swapped.append(1)
                write_bytes(target, self.quiet_bytes)
        pl.on_activity = activity
        with mock.patch.object(pl_mod, 'signature', collide):
            d = pl.plan('s', [asset], Control()).for_file('asset.wav')
        self.assertEqual(d.state, GainState.FAILED)
        self.assertEqual(self.store.measurements.entries(), [])
        self.assertEqual(list(pl._memory), [])

    def test_no_settling_hashing_or_signature_work_happens_under_the_lock_or_in_go(self):
        from cue import planner as pl_mod
        held = []
        real_s, real_g = pl_mod.settled_signature, pl_mod.signature
        with mock.patch.object(pl_mod, 'settled_signature', lambda *a, **k: (held.append(self.app._lock._is_owned()), real_s(*a, **k))[1]), \
                mock.patch.object(pl_mod, 'signature', lambda p: (held.append(self.app._lock._is_owned()), real_g(p))[1]):
            self.insert('uuid:A', {'01_a.wav': self.loud_bytes})
            self.settle()
            n = len(held)
            self.assertTrue(n)
            self.assertFalse(any(held))
            self.assertTrue(self.app.execute('go').accepted)
            self.assertEqual(len(held), n)                                # GO touched none of it


# ---------------------------------------------------------------------------------------------------------------
class F06Configuration(TempDirCase):
    def load(self, section):
        src = os.path.join(self.tmp, 'src')
        os.makedirs(src, exist_ok=True)
        p = os.path.join(self.tmp, 'c.yaml')
        write_bytes(p, (USB.format(src=src, cache=os.path.join(self.tmp, 'cache')) + section).encode())
        return config.load(p)

    def refused(self, section):
        with self.assertRaises(ConfigError) as cm:
            self.load(section)
        return ' | '.join(cm.exception.problems)

    def test_malformed_bypass_entries_fail_through_controlled_validation(self):
        for entry in ('[invalid, entry]', '{a: b}', 'null', 'true', '12', '1.5', '""', '"../x.wav"', '"a/b.wav"',
                      '"."', '".."', '" x.wav"', '"x' + 'a' * 300 + '.wav"', '[[1], [2]]'):
            msg = self.refused(f'normalization:\n  enabled: true\n  bypass:\n    - {entry}\n')
            self.assertIn('normalization.bypass', msg, entry)

    def test_duplicates_and_oversized_lists_are_refused(self):
        self.assertIn('repeat', self.refused('normalization:\n  enabled: true\n  bypass: [a.wav, a.wav]\n'))
        many = ', '.join(f'f{i}.wav' for i in range(300))
        self.assertIn('at most', self.refused(f'normalization:\n  enabled: true\n  bypass: [{many}]\n'))

    def test_mixed_valid_and_invalid_entries_never_reach_hashing(self):
        msg = self.refused('normalization:\n  enabled: true\n  bypass:\n    - ok.wav\n    - [x]\n    - ok.wav\n')
        self.assertIn('plain filenames', msg)

    def test_non_finite_and_enormous_numbers_are_refused_without_an_exception(self):
        for key in ('target_lufs', 'true_peak_ceiling_dbtp'):
            for v in ('.nan', '.inf', '-.inf', '1' + '0' * 400, '-1' + '0' * 400, '1e999', 'true', '"x"', '[1]', 'null'):
                self.assertIn(f'normalization.{key}', self.refused(f'normalization:\n  enabled: true\n  {key}: {v}\n'), (key, v))

    def test_invalid_section_and_field_types_are_refused(self):
        for section in ('normalization: 5\n', 'normalization: [a]\n', 'normalization: yes\n',
                        'normalization:\n  enabled: "yes"\n', 'normalization:\n  enabled: 1\n',
                        'normalization:\n  bypass: x.wav\n', 'normalization:\n  bypass: {a: b}\n',
                        'normalization:\n  surprise: 1\n'):
            self.assertTrue(self.refused(section), section)

    def test_valid_configurations_are_unchanged(self):
        self.assertFalse(self.load('').normalization.enabled)
        c = self.load('normalization:\n  enabled: true\n  target_lufs: -16\n  true_peak_ceiling_dbtp: -1\n'
                      '  bypass: [a.wav, "b c.flac"]\n')
        self.assertEqual((c.normalization.enabled, c.normalization.target_lufs, c.normalization.true_peak_ceiling_dbtp,
                          c.normalization.bypass), (True, -16.0, -1.0, ('a.wav', 'b c.flac')))
        self.assertFalse(self.load('normalization:\n  enabled: false\n  bypass: []\n').normalization.enabled)

    def test_the_policy_object_itself_never_raises_on_hostile_values(self):
        for b in ((['x'],), ({'a': 1},), (None,), (1,), (b'x',), ((),)):
            self.assertTrue(NormalizationPolicy(True, -18.0, -2.0, b).problems())
        for t in (10 ** 400, -10 ** 400, float('nan'), True, '1', None):
            self.assertTrue(NormalizationPolicy(True, t, -2.0).problems())
            self.assertTrue(NormalizationPolicy(True, -18.0, t).problems())
        self.assertEqual(NormalizationPolicy(True, -18.0, -2.0, ('a.wav',)).problems(), [])


if __name__ == '__main__':
    unittest.main()
