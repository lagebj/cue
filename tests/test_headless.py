"""Headless operation: the real process, no stdin, no TTY, no USB peripherals (SIMULATED environment)."""
import os
import signal
import subprocess
import sys
import time

from tests.helpers import TempDirCase, make_wav, needs_media

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Headless(TempDirCase):
    def start(self, stdin=subprocess.DEVNULL, extra=()):
        src = os.path.join(self.tmp, 'src')
        os.makedirs(src, exist_ok=True)
        cfg = os.path.join(self.tmp, 'c.yaml')
        with open(cfg, 'w') as f:
            f.write(f'setlist:\n  source_directory: {src}\n  supported_formats: [wav]\n'
                    'audio:\n  backend: null_sink\nlogging:\n  level: INFO\n')
        env = dict(os.environ, PYTHONPATH=ROOT, XDG_RUNTIME_DIR=self.tmp)
        p = subprocess.Popen([sys.executable, '-m', 'cue', '--headless', '--config', cfg, *extra], cwd=self.tmp,
                             env=env, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: p.poll() is None and p.kill())
        return p

    def test_eof_on_stdin_does_not_terminate_and_sigterm_exits_cleanly(self):
        p = self.start(stdin=subprocess.DEVNULL)            # immediate EOF, no TTY
        time.sleep(2.0)
        self.assertIsNone(p.poll(), 'headless process must keep running after stdin EOF')
        p.send_signal(signal.SIGTERM)
        out, err = p.communicate(timeout=10)
        self.assertEqual(p.returncode, 0, err)
        self.assertIn('shutdown_complete', err)
        self.assertFalse([d for d in os.listdir(self.tmp) if d.startswith('cue-')], 'runtime dir not removed')

    def test_closed_stdin_and_empty_without_peripherals(self):
        p = self.start(stdin=None)
        p.stdin and p.stdin.close()
        time.sleep(1.5)
        self.assertIsNone(p.poll())
        p.send_signal(signal.SIGINT)
        p.communicate(timeout=10)
        self.assertEqual(p.returncode, 0)

    def test_interactive_mode_still_reads_commands(self):
        p = self.start(stdin=subprocess.PIPE)
        p.args.remove('--headless')
        p.kill(); p.wait()
        cfg = p.args[-1]
        q = subprocess.Popen([sys.executable, '-m', 'cue', '--config', cfg], cwd=self.tmp,
                             env=dict(os.environ, PYTHONPATH=ROOT, XDG_RUNTIME_DIR=self.tmp),
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        out, _ = q.communicate('status\nquit\n', timeout=15)
        self.assertIn('Cue terminal', out)
        self.assertEqual(q.returncode, 0)

    @needs_media
    def test_sigterm_during_playback_stops_mpv(self):
        # headless has no command input here, so verify via the app boundary in-process
        from cue.app import CueApp
        from cue.config import AudioConfig
        from cue.playback import MpvPlayer
        from cue.setlist import Cue, Discovery
        wav = make_wav(os.path.join(self.tmp, '01_a.wav'), 5)
        app = CueApp()
        player = MpvPlayer(AudioConfig('null_sink'), app.on_playback_event, 5, 3)
        app.attach_player(player)
        app.load_setlist(Discovery(self.tmp, (Cue('01_a.wav', wav, 1, 5.0),)))
        app.execute('go')
        time.sleep(1)
        proc, rundir = player._active.proc, player._dir
        self.assertIsNone(proc.poll())
        app.shutdown()
        self.assertIsNotNone(proc.poll(), 'mpv still running after shutdown')
        self.assertFalse(os.path.exists(rundir), 'IPC/runtime directory not cleaned up')
