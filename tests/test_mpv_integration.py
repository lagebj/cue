"""REAL mpv integration with null audio output (no physical audio, no ALSA hardware)."""
import os
import signal
import tempfile
import unittest

from cue.config import AudioConfig
from cue.playback import MpvPlayer, PlaybackError
from tests.helpers import EventSink, TempDirCase, make_wav, needs_media


@needs_media
class MpvIntegrationTests(TempDirCase):
    def setUp(self):
        super().setUp()
        self.short = make_wav(os.path.join(self.tmp, 'short.wav'), 0.4)
        self.long = make_wav(os.path.join(self.tmp, 'long.wav'), 60)
        self.sink = EventSink()
        self.player = self.make_player()

    def make_player(self, audio=None, **kw):
        p = MpvPlayer(audio or AudioConfig('null_sink'), self.sink, **kw)
        self.addCleanup(p.close)
        return p

    def active_proc(self):
        return self.player._active.proc

    def test_natural_completion_emits_started_then_ended(self):
        self.player.play(1, self.short)
        self.assertEqual(self.sink.wait('started', 'ended', 'error')[0], 'started')
        self.assertEqual(self.sink.wait('ended', 'error', 'stopped'), ('ended', 1, None))
        self.assertIsNone(self.player._active)

    def test_manual_stop_is_stopped_not_ended(self):
        self.player.play(2, self.long)
        self.sink.wait('started')
        proc = self.active_proc()
        self.player.stop(2)
        self.assertEqual(self.sink.wait('ended', 'stopped', 'error'), ('stopped', 2, None))
        self.assertIsNotNone(proc.poll())

    def test_stop_during_startup(self):
        self.player.play(3, self.long)
        self.player.stop(3)
        ev = self.sink.wait('stopped', 'ended', 'error')
        self.assertEqual(ev, ('stopped', 3, None))
        self.assertEqual([e for e, _, _ in self.sink.log].count('stopped'), 1)

    def test_stop_for_other_session_is_ignored(self):
        self.player.play(4, self.long)
        self.sink.wait('started')
        self.player.stop(999)
        self.assertIsNone(self.active_proc().poll())
        self.player.stop(4)
        self.sink.wait('stopped')

    def test_unreadable_file_fails_startup(self):
        self.player.play(5, os.path.join(self.tmp, 'missing.wav'))
        ev = self.sink.wait('started', 'ended', 'error')
        self.assertEqual(ev[0], 'error')
        self.assertNotIn('started', [e for e, _, _ in self.sink.log])

    def test_missing_mpv_binary_raises_synchronously(self):
        p = self.make_player(mpv='/nonexistent/mpv')
        with self.assertRaises(PlaybackError):
            p.play(6, self.short)
        self.assertIsNone(p._active)

    def test_unavailable_audio_device_fails_without_fallback(self):
        p = self.make_player(AudioConfig('alsa', 'definitely-not-a-device'), start_timeout=10)
        p.play(7, self.short)
        ev = self.sink.wait('started', 'ended', 'error')
        self.assertEqual(ev[0], 'error', self.sink.log)
        self.assertNotIn('started', [e for e, _, _ in self.sink.log])

    def test_unexpected_process_death_is_error(self):
        self.player.play(8, self.long)
        self.sink.wait('started')
        proc = self.active_proc()
        os.kill(proc.pid, signal.SIGKILL)
        ev = self.sink.wait('ended', 'stopped', 'error')
        self.assertEqual(ev[0], 'error')
        self.assertIn('unexpectedly', ev[2])
        self.assertIsNotNone(proc.poll())

    def test_ipc_disconnection_is_error_and_process_cleaned(self):
        self.player.play(9, self.long)
        self.sink.wait('started')
        s = self.player._active
        proc = s.proc
        s.sock.shutdown(2)
        ev = self.sink.wait('ended', 'stopped', 'error')
        self.assertEqual(ev[0], 'error')
        self.assertIsNotNone(proc.poll())

    def test_ipc_never_appearing_times_out(self):
        # a stand-in "mpv" that runs but never opens the IPC socket
        fake = os.path.join(self.tmp, 'fakempv.sh')
        with open(fake, 'w') as f:
            f.write('#!/bin/sh\nexec sleep 30\n')
        os.chmod(fake, 0o755)
        p = self.make_player(mpv=fake, start_timeout=0.5, stop_timeout=1)
        p.play(10, self.short)
        ev = self.sink.wait('started', 'ended', 'error', 'stopped')
        self.assertEqual(ev[0], 'error')
        self.assertIn('IPC', ev[2])

    def test_repeated_play_request_is_rejected_while_active(self):
        self.player.play(11, self.long)
        with self.assertRaises(PlaybackError):
            self.player.play(12, self.short)
        self.player.stop(11)
        self.sink.wait('stopped')

    def test_consecutive_cues_use_separate_processes(self):
        self.player.play(13, self.short)
        first = self.player._active.proc
        self.sink.wait('ended')
        self.player.play(14, self.short)
        second = self.player._active.proc
        self.assertEqual(self.sink.wait('ended', 'error'), ('ended', 14, None))
        self.assertNotEqual(first.pid, second.pid)
        self.assertIsNotNone(first.poll())

    def test_ipc_files_removed_after_each_session(self):
        self.player.play(15, self.short)
        self.sink.wait('ended')
        self.assertEqual(os.listdir(self.player._dir), [])

    def test_close_during_playback_terminates_and_removes_runtime_dir(self):
        self.player.play(16, self.long)
        self.sink.wait('started')
        proc, rdir = self.active_proc(), self.player._dir
        self.player.close()
        self.assertIsNotNone(proc.poll())
        self.assertFalse(os.path.exists(rdir))
        with self.assertRaises(PlaybackError):
            self.player.play(17, self.short)

    def test_hung_mpv_is_killed_after_stop_timeout(self):
        self.player = self.make_player(stop_timeout=0.5)
        self.player.play(18, self.long)
        self.sink.wait('started')
        proc = self.active_proc()
        os.kill(proc.pid, signal.SIGSTOP)  # unresponsive process ignores IPC quit
        self.player.stop(18)
        self.assertEqual(self.sink.wait('stopped', 'error', 'ended')[0], 'stopped')
        self.assertIsNotNone(proc.poll())

    def test_level_is_pinned_at_unity_gain(self):
        argv = self.player._argv('/x.sock')
        for flag in ('--volume=100', '--volume-max=100', '--mute=no', '--replaygain=no'):
            self.assertIn(flag, argv)
        self.assertFalse([a for a in argv if a.startswith(('--af', '--volume-gain', '--replaygain-preamp'))])

    def test_runtime_dir_is_private(self):
        self.assertEqual(os.stat(self.player._dir).st_mode & 0o777, 0o700)


if __name__ == '__main__':
    unittest.main()
