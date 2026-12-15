"""Terminal controller (simulated player) and the real CLI end to end (real mpv, null audio)."""
import io
import os
import subprocess
import sys
import unittest

from cue.app import CueApp
from cue.setlist import Cue, Discovery
from cue.terminal import Terminal
from tests.helpers import FakePlayer, TempDirCase, make_wav, needs_media

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run_terminal(lines, app=None):
    out = io.StringIO()
    t = Terminal(app or CueApp(FakePlayer()), stdin=io.StringIO(lines), stdout=out)
    t.run()
    return out.getvalue(), t.app


class TerminalTests(unittest.TestCase):
    def loaded_app(self):
        app = CueApp(FakePlayer())
        app.load_setlist(Discovery('/s', tuple(Cue(n, '/s/' + n, None) for n in ('a.wav', 'b.wav'))))
        return app

    def test_help_status_and_case_insensitivity(self):
        out, _ = run_terminal('HELP\nStAtUs\n')
        self.assertIn('Commands:', out)
        self.assertIn('[EMPTY]', out)

    def test_commands_drive_app_without_own_rules(self):
        app = self.loaded_app()
        out, app = run_terminal('NEXT\nnext\nprevious\n', app)
        self.assertEqual(app.snapshot().filename, 'a.wav')
        self.assertIn('cue 2/2 b.wav', out)

    def test_ignored_commands_reported(self):
        out, app = run_terminal('go\ngo\nnext\n', self.loaded_app())
        self.assertIn('GO ignored in state STARTING', out)
        self.assertIn('NEXT ignored in state STARTING', out)
        self.assertEqual(len(app.player.plays), 1)

    def test_quit_stops_reading(self):
        out, app = run_terminal('quit\ngo\n', self.loaded_app())
        self.assertEqual(app.player.plays, [])

    def test_unknown_command_reported(self):
        out, _ = run_terminal('dance\n', self.loaded_app())
        self.assertIn('unknown command', out)

    def test_error_state_is_displayed(self):
        app = self.loaded_app()
        app.player.fail_play = RuntimeError('no device')
        out, _ = run_terminal('go\n', app)
        self.assertIn('[ERROR]', out)
        self.assertIn('no device', out)


@needs_media
class CliEndToEndTests(TempDirCase):
    def config(self, extra_audio='backend: null_sink'):
        self.src = os.path.join(self.tmp, 'usb')
        os.mkdir(self.src)
        make_wav(os.path.join(self.src, '02_b.wav'), 0.4)
        make_wav(os.path.join(self.src, '01_a.wav'), 0.4)
        p = os.path.join(self.tmp, 'c.yaml')
        with open(p, 'w') as f:
            f.write(f'setlist:\n  source_directory: {self.src}\naudio:\n  {extra_audio}\n')
        return p

    def start(self, cfg):
        proc = self._popen(cfg)
        self.addCleanup(self._cleanup, proc)
        return proc

    @staticmethod
    def _cleanup(proc):
        proc.kill()
        proc.wait()
        for f in (proc.stdin, proc.stdout, proc.stderr):
            if f and not f.closed:
                f.close()

    def _popen(self, cfg):
        return subprocess.Popen([sys.executable, '-m', 'cue', '--config', cfg], cwd=ROOT, text=True,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def read_until(self, proc, needle):
        seen = []
        for line in proc.stdout:
            seen.append(line)
            if needle in line:
                return ''.join(seen)
        self.fail(f'{needle!r} not seen; got {seen}')

    def test_full_set_playthrough_from_terminal(self):
        proc = self.start(self.config())
        out = self.read_until(proc, 'cue 1/2 01_a.wav')
        self.assertNotIn('STARTING', out)  # startup never plays
        proc.stdin.write('go\n'); proc.stdin.flush()
        self.read_until(proc, '[READY] cue 2/2 02_b.wav')  # natural completion armed the next cue
        proc.stdin.write('go\n'); proc.stdin.flush()
        self.read_until(proc, '[COMPLETE]')
        proc.stdin.write('quit\n'); proc.stdin.flush()
        self.assertEqual(proc.wait(20), 0)
        self.assertEqual(sorted(os.listdir(self.src)), ['01_a.wav', '02_b.wav'])

    def test_stdin_eof_shuts_down_during_playback(self):
        cfg = self.config()
        make_wav(os.path.join(self.src, '01_a.wav'), 30)
        proc = self.start(cfg)
        self.read_until(proc, 'cue 1/2')
        proc.stdin.write('go\n'); proc.stdin.flush()
        self.read_until(proc, '[PLAYING]')
        proc.stdin.close()
        self.assertEqual(proc.wait(20), 0)

    def test_sigterm_shuts_down_cleanly(self):
        import signal
        cfg = self.config()
        make_wav(os.path.join(self.src, '01_a.wav'), 30)
        proc = self.start(cfg)
        self.read_until(proc, 'cue 1/2')
        proc.stdin.write('go\n'); proc.stdin.flush()
        self.read_until(proc, '[PLAYING]')
        proc.send_signal(signal.SIGTERM)
        self.assertEqual(proc.wait(20), 0)

    def test_invalid_configuration_exits_before_anything_plays(self):
        cfg = self.config('backend: alsa')  # missing device
        r = subprocess.run([sys.executable, '-m', 'cue', '--config', cfg], cwd=ROOT, text=True,
                           capture_output=True, input='go\n', timeout=30)
        self.assertEqual(r.returncode, 2)
        self.assertIn('audio.device', r.stderr)

    def test_invalid_audio_blocks_activation_and_go_is_ignored(self):
        cfg = self.config()
        with open(os.path.join(self.src, '02_b.wav'), 'wb') as f:
            f.write(b'junk')
        r = subprocess.run([sys.executable, '-m', 'cue', '--config', cfg], cwd=ROOT, text=True,
                           capture_output=True, input='go\nstatus\n', timeout=60)
        self.assertEqual(r.returncode, 0)
        self.assertIn('INVALID', r.stdout)
        self.assertIn('02_b.wav', r.stdout)
        self.assertIn('[EMPTY]', r.stdout)
        self.assertNotIn('STARTING', r.stdout)


class OfflineTests(unittest.TestCase):
    def test_runtime_imports_no_network_modules(self):
        code = ('import sys, cue.__main__\n'
                'bad = [m for m in ("urllib.request", "http.client", "ssl", "requests", "ftplib", "smtplib") if m in sys.modules]\n'
                'print(bad)\n')
        r = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), '[]', r.stderr)


if __name__ == '__main__':
    unittest.main()
