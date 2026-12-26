"""Attenuation applied by the existing mpv backend, and the GO gate (ADR 0022, ADR 0003 default, A13, SP-22).

Amplitude tests use the REAL mpv argv builder and REAL mpv decoding, with only the output swapped from the null
sink to a PCM file, so the digital level that would reach the interface is measured, not a parameter or a mock.
"""
import math
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest

from cue.app import CueApp
from cue.config import AudioConfig
from cue.normalization import GainDecision, GainPlan, GainState, NormalizationPolicy, decide
from cue.loudness import Kind, Measurement
from cue.playback import MpvPlayer, PlaybackError
from cue.setlist import Cue, Discovery
from cue.state import State
from tests import audio
from tests.helpers import FakePlayer, TempDirCase, needs_media, read_bytes

POLICY = NormalizationPolicy(True, -18.0, -2.0)
D = 'c' * 64


def meas(lufs, tp):
    return Measurement(Kind.VALID, D, lufs, tp, 1.0, tool='ffmpeg t')


def discovery(directory, names):
    return Discovery(directory, tuple(Cue(n, os.path.join(directory, n), None, 1.0) for n in names))


def plan_of(setlist_id, policy, **decisions):
    return GainPlan(setlist_id, policy.revision, tuple(
        d if isinstance(d, GainDecision) else decide(n, d, policy) for n, d in decisions.items()))


class Argv(unittest.TestCase):
    def player(self):
        p = MpvPlayer(AudioConfig('null_sink'), lambda *a: None)
        self.addCleanup(p.close)
        return p

    def test_unity_is_byte_identical_to_the_legacy_command_line(self):
        p = self.player()
        self.assertEqual(p._argv('/x.sock'), p._argv('/x.sock', None, 0.0))
        self.assertFalse([a for a in p._argv('/x.sock') if a.startswith(('--volume-gain', '--af'))])

    def test_attenuation_adds_exactly_one_flag_and_nothing_else(self):
        p = self.player()
        base, quiet = p._argv('/x.sock'), p._argv('/x.sock', None, -6.0)
        self.assertEqual([a for a in quiet if a not in base], ['--volume-gain=-6.00'])
        self.assertEqual([a for a in base if a not in quiet], [])
        for flag in ('--volume=100', '--volume-max=100', '--mute=no', '--replaygain=no', '--audio-normalize-downmix=no'):
            self.assertIn(flag, quiet)
        self.assertFalse([a for a in quiet if a.startswith(('--af', '--replaygain-preamp', '--volume-gain-max'))])

    def test_only_attenuation_between_zero_and_sixty_db_is_accepted(self):
        p = self.player()
        for bad in (0.1, 6.0, math.nan, math.inf, -math.inf, -61.0, True, None, '-6'):
            with self.assertRaises(PlaybackError, msg=repr(bad)):
                p.play(1, '/nonexistent.wav', gain_db=bad)
        self.assertIsNone(p._active)               # nothing was started


class Gate(TempDirCase):
    """Policy off is the legacy path; policy on needs a playable, pinned decision for the armed cue."""

    def app(self, enabled=True, names=('01_a.wav', '02_b.wav'), player=None):
        self.player = player or FakePlayer()
        app = CueApp(self.player)
        app.configure_normalization(POLICY if enabled else NormalizationPolicy())
        self.assertTrue(app.load_setlist(discovery(self.tmp, names), 'sid'))
        return app

    def go(self, app):
        out = app.execute('go')
        if out.accepted:
            app.on_playback_event('started', app.snapshot().session)
        return out

    def test_disabled_policy_uses_the_legacy_two_argument_play_call(self):
        class Legacy:
            def __init__(self):
                self.plays = []

            def play(self, session, path):          # the signature of every existing player and fake
                self.plays.append((session, path))

            def stop(self, session):
                pass

            def close(self):
                pass
        legacy = Legacy()
        app = self.app(enabled=False, player=legacy)
        self.assertTrue(self.go(app).accepted)
        self.assertEqual(len(legacy.plays), 1)
        self.assertFalse(app.normalization_enabled)

    def test_enabled_without_a_plan_refuses_go_and_changes_nothing(self):
        app = self.app()
        before = app.snapshot()
        out = app.execute('go')
        self.assertFalse(out.accepted)
        self.assertIn('no analysed gain', out.message)
        self.assertEqual((app.snapshot(), self.player.plays), (before, []))
        self.assertEqual(app.snapshot().state, State.READY)

    def test_each_refusing_state_blocks_go_and_names_the_reason_and_the_cue_stays_armed(self):
        for state, why in ((Measurement(Kind.UNMEASURABLE, D, reason='silent', tool='t'), 'unmeasurable'),
                           (Measurement(Kind.INVALID, D, reason='corrupt', tool='t'), 'failed'),
                           (Measurement(Kind.TIMEOUT, D, reason='slow', tool='t'), 'failed'), (None, 'missing')):
            app = self.app()
            app.set_gain_plan(plan_of('sid', POLICY, **{'01_a.wav': state, '02_b.wav': meas(-20, -5)}))
            out = app.execute('go')
            self.assertFalse(out.accepted, why)
            self.assertIn(why, out.message)
            self.assertEqual((app.snapshot().state, app.snapshot().position, self.player.plays), (State.READY, 1, []))

    def test_a_plan_for_another_setlist_or_policy_revision_is_ignored(self):
        app = self.app()
        good = plan_of('sid', POLICY, **{'01_a.wav': meas(-20, -5), '02_b.wav': meas(-20, -5)})
        self.assertFalse(app.set_gain_plan(GainPlan('other', good.policy_revision, good.decisions)))
        self.assertFalse(app.set_gain_plan(GainPlan('sid', 'n1-stale', good.decisions)))
        self.assertFalse(app.execute('go').accepted)
        self.assertTrue(app.set_gain_plan(good))
        self.assertTrue(app.execute('go').accepted)

    def test_a_measured_gain_is_pinned_to_the_session_and_passed_to_the_backend(self):
        app = self.app()
        app.set_gain_plan(plan_of('sid', POLICY, **{'01_a.wav': meas(-12, -0.5), '02_b.wav': meas(-23, -5)}))
        self.assertTrue(self.go(app).accepted)
        self.assertEqual(self.player.gains, [-6.0])
        self.assertEqual(app.normalization_view()['playing_gain_db'], -6.0)

    def test_a_policy_change_never_alters_a_running_cue_and_applies_at_the_next_idle(self):
        app = self.app()
        app.set_gain_plan(plan_of('sid', POLICY, **{'01_a.wav': meas(-12, -0.5), '02_b.wav': meas(-12, -0.5)}))
        self.assertTrue(self.go(app).accepted)
        new = NormalizationPolicy(True, -14.0, -2.0)
        # a different policy revision cannot even be offered to a running appliance, and the same revision's
        # plan is refused while playing: the pinned gain of the session cannot move
        self.assertFalse(app.set_gain_plan(plan_of('sid', POLICY, **{'01_a.wav': meas(-12, -0.5), '02_b.wav': meas(-30, -9)})))
        self.assertFalse(app.set_gain_plan(plan_of('sid', new, **{'01_a.wav': meas(-12, -0.5)})))
        self.assertEqual((self.player.gains, app.normalization_view()['playing_gain_db']), ([-6.0], -6.0))
        app.execute('stop')
        app.on_playback_event('stopped', app.snapshot().session)
        self.assertTrue(app.set_gain_plan(plan_of('sid', POLICY, **{'01_a.wav': meas(-12, -0.5), '02_b.wav': meas(-30, -9)})))

    def test_repeated_go_of_the_same_cue_keeps_a_stable_gain(self):
        app = self.app()
        app.set_gain_plan(plan_of('sid', POLICY, **{'01_a.wav': meas(-12, -0.5), '02_b.wav': meas(-23, -5)}))
        for _ in range(3):
            self.assertTrue(self.go(app).accepted)
            app.execute('stop')
            app.on_playback_event('stopped', app.snapshot().session)
            self.assertEqual(app.snapshot().position, 1)             # STOP re-arms the same cue
        self.assertEqual(self.player.gains, [-6.0, -6.0, -6.0])

    def test_alternating_attenuated_and_unity_cues_never_inherit_each_others_gain(self):
        names = ('01_a.wav', '02_b.wav', '03_c.wav', '04_d.wav')
        app = self.app(names=names)
        app.set_gain_plan(plan_of('sid', POLICY, **{'01_a.wav': meas(-12, -0.5), '02_b.wav': meas(-23, -5),
                                                      '03_c.wav': meas(-10, -1.0), '04_d.wav': meas(-30, -8)}))
        for _ in names:
            self.assertTrue(self.go(app).accepted)
            app.on_playback_event('ended', app.snapshot().session)    # natural completion arms the next cue
        self.assertEqual(self.player.gains, [-6.0, 0.0, -8.0, 0.0])

    def test_navigation_stop_and_completion_semantics_are_unchanged_with_the_policy_on(self):
        app = self.app()
        app.set_gain_plan(plan_of('sid', POLICY, **{'01_a.wav': meas(-12, -0.5), '02_b.wav': meas(-12, -0.5)}))
        self.assertTrue(self.go(app).accepted)
        for cmd in ('next', 'previous', 'reset', 'go'):
            self.assertFalse(app.execute(cmd).accepted, cmd)          # ignored during playback
        self.assertEqual((app.snapshot().position, len(self.player.plays)), (1, 1))
        app.execute('stop')
        app.on_playback_event('stopped', app.snapshot().session)
        self.assertEqual((app.snapshot().state, app.snapshot().position), (State.READY, 1))
        self.assertTrue(self.go(app).accepted)
        app.on_playback_event('ended', app.snapshot().session)
        self.assertEqual((app.snapshot().state, app.snapshot().position), (State.READY, 2))
        self.assertTrue(app.execute('previous').accepted)

    def test_a_new_setlist_never_keeps_the_old_setlists_gains(self):
        app = self.app()
        app.set_gain_plan(plan_of('sid', POLICY, **{'01_a.wav': meas(-12, -0.5), '02_b.wav': meas(-12, -0.5)}))
        self.assertTrue(app.load_setlist(discovery(self.tmp, ('01_a.wav',)), 'sid2'))     # no plan travels with it
        self.assertFalse(app.execute('go').accepted)
        newer = plan_of('sid3', POLICY, **{'01_a.wav': meas(-20, -5)})
        self.assertTrue(app.activate_setlist(lambda: discovery(self.tmp, ('01_a.wav',)), 'sid3', newer))
        self.assertTrue(app.execute('go').accepted)

    def test_refusal_does_not_touch_the_audio_gate_or_start_anything_on_boot_or_reconnect(self):
        app = self.app()
        self.assertEqual(self.player.plays, [])                       # loading and planning never play
        app.set_gain_plan(plan_of('sid', POLICY, **{'01_a.wav': meas(-12, -0.5), '02_b.wav': meas(-12, -0.5)}))
        self.assertEqual((self.player.plays, app.snapshot().state), ([], State.READY))


def run_ffmpeg_peak(path, pan=None):
    """Sample-peak level in dBFS of the rendered output (optionally of one channel), via volumedetect."""
    af = (pan + ',' if pan else '') + 'volumedetect'
    r = subprocess.run(['ffmpeg', '-nostdin', '-hide_banner', '-i', path, '-af', af, '-f', 'null', '-'],
                       capture_output=True, text=True)
    m = re.search(r'max_volume: (-?[\d.]+) dB', r.stderr)
    return float(m.group(1))


class PcmPlayer(MpvPlayer):
    """The real adapter and the real mpv; only the output sink is a PCM file, so the DIGITAL level is observable."""

    def __init__(self, *a, out_dir, **kw):
        # mpv's PCM output sometimes lingers up to stop_timeout after `quit`; a short bound keeps the test quick
        kw.setdefault('stop_timeout', 0.7)
        super().__init__(*a, **kw)
        self.out_dir, self.argvs = out_dir, []

    def _argv(self, sock_path, device=None, gain_db=0.0):
        a = super()._argv(sock_path, device, gain_db)
        n = re.search(r'mpv-(\d+)\.sock', sock_path).group(1)
        i = a.index('--ao=null')
        a[i:i + 1] = ['--ao=pcm', f'--ao-pcm-file={self.out_dir}/session{n}.wav', '--ao-pcm-waveheader=yes']
        self.argvs.append(a)
        return a


@needs_media
class RealAmplitude(TempDirCase):
    @classmethod
    def setUpClass(cls):
        cls.src = tempfile.mkdtemp(prefix='cue-amp-')
        cls.files = {n: audio.write_wav(os.path.join(cls.src, n), ch) for n, ch in (
            ('01_loud.wav', [audio.sine(-12, secs=0.6)] * 2),
            ('02_unity.wav', [audio.sine(-12, secs=0.6)] * 2),
            ('03_loud.wav', [audio.sine(-12, secs=0.6)] * 2),
            ('04_asym.wav', [audio.sine(-10, secs=0.6), audio.sine(-20, secs=0.6)]))}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.src, ignore_errors=True)

    def rig(self, names, gains):
        self.rigs = getattr(self, 'rigs', 0) + 1
        out = os.path.join(self.tmp, f'out{self.rigs}')
        os.makedirs(out)
        self.app = CueApp()
        self.app.configure_normalization(POLICY)
        self.player = PcmPlayer(AudioConfig('null_sink'), self.app.on_playback_event, out_dir=out)
        self.addCleanup(self.player.close)
        self.app.attach_player(self.player)
        self.assertTrue(self.app.load_setlist(discovery(self.src, names), 'sid'))
        decisions = {}
        for n, g in gains.items():
            decisions[n] = (GainDecision(n, GainState.APPLIED, g, POLICY.revision, digest=D) if g < 0 else
                            GainDecision(n, GainState.BYPASSED, 0.0, POLICY.revision))
        self.assertTrue(self.app.set_gain_plan(GainPlan('sid', POLICY.revision, tuple(decisions.values()))))
        self.out = out

    def play_through(self, n=1):
        """GO the armed cue and wait for natural completion (which arms the next one). Returns the session."""
        out = self.app.execute('go')
        self.assertTrue(out.accepted, out.message)
        session = self.app.snapshot().session
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            s = self.app.snapshot()
            if s.state not in (State.STARTING, State.PLAYING, State.STOPPING):
                break
            time.sleep(0.05)
        self.assertEqual(self.app.snapshot().error, None)
        return os.path.join(self.out, f'session{session}.wav')

    def test_the_rendered_level_drops_by_the_pinned_gain_and_unity_is_untouched(self):
        self.rig(('01_loud.wav', '02_unity.wav'), {'01_loud.wav': -6.0, '02_unity.wav': 0.0})
        first = run_ffmpeg_peak(self.play_through())
        second = run_ffmpeg_peak(self.play_through())
        self.assertAlmostEqual(first, -18.0, delta=0.15)       # -12 dBFS source, -6 dB applied
        self.assertAlmostEqual(second, -12.0, delta=0.15)      # unity: exactly the source level
        self.assertIn('--volume-gain=-6.00', self.player.argvs[0])
        self.assertFalse([a for a in self.player.argvs[1] if a.startswith('--volume-gain')])

    def test_attenuated_then_unity_then_attenuated_and_the_reverse_never_inherit_the_previous_cue(self):
        names = ('01_loud.wav', '02_unity.wav', '03_loud.wav')
        gains = {'01_loud.wav': -6.0, '02_unity.wav': 0.0, '03_loud.wav': -4.5}
        self.rig(names, gains)
        got = [run_ffmpeg_peak(self.play_through()) for _ in names]
        for g, want in zip(got, (-18.0, -12.0, -16.5)):
            self.assertAlmostEqual(g, want, delta=0.15)
        # the reverse order, fresh appliance: unity first, then attenuated, then unity again
        self.app.shutdown()
        self.rig(('02_unity.wav', '01_loud.wav', '02_unity.wav'),
                 {'02_unity.wav': 0.0, '01_loud.wav': -6.0})
        got = [run_ffmpeg_peak(self.play_through()) for _ in range(3)]
        for g, want in zip(got, (-12.0, -18.0, -12.0)):
            self.assertAlmostEqual(g, want, delta=0.15)

    def test_repeating_one_cue_renders_the_same_level_every_time(self):
        self.rig(('01_loud.wav',), {'01_loud.wav': -6.0})
        levels = []
        for _ in range(3):
            levels.append(run_ffmpeg_peak(self.play_through()))
            self.app.execute('reset')
        self.assertEqual(len(set(levels)), 1, levels)
        self.assertAlmostEqual(levels[0], -18.0, delta=0.15)

    def test_one_gain_applies_to_both_channels_so_the_balance_is_preserved(self):
        self.rig(('04_asym.wav',), {'04_asym.wav': -7.5})
        path = self.play_through()
        left = run_ffmpeg_peak(path, 'pan=mono|c0=c0')
        right = run_ffmpeg_peak(path, 'pan=mono|c0=c1')
        self.assertAlmostEqual(left, -17.5, delta=0.15)         # -10 dBFS left - 7.5 dB
        self.assertAlmostEqual(right, -27.5, delta=0.15)        # -20 dBFS right - 7.5 dB
        self.assertAlmostEqual(left - right, 10.0, delta=0.2)   # the 10 dB left/right difference is untouched

    def test_the_source_file_is_not_modified_by_playback(self):
        before = {n: read_bytes(p) for n, p in self.files.items()}
        self.rig(('01_loud.wav',), {'01_loud.wav': -6.0})
        self.play_through()
        for n, p in self.files.items():
            self.assertEqual(read_bytes(p), before[n], n)

    def test_natural_completion_and_start_timing_are_not_changed_by_attenuation(self):
        self.rig(('01_loud.wav', '02_unity.wav'), {'01_loud.wav': -6.0, '02_unity.wav': 0.0})
        t = time.monotonic()
        self.play_through()
        quiet = time.monotonic() - t
        t = time.monotonic()
        self.play_through()
        unity = time.monotonic() - t
        self.assertLess(abs(quiet - unity), 1.0)                # same audio length: no fade, no extra delay
        self.assertGreater(quiet, 0.4)


if __name__ == '__main__':
    unittest.main()
