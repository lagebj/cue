"""M2 configuration validation, terminal status/ACTIVATE, and the real CLI in simulated-USB mode."""
import io
import os
import subprocess
import sys
import unittest

from cue import config
from cue.app import CueApp
from cue.config import ConfigError
from cue.status import ImportStatus, StorageStatus
from cue.terminal import Terminal, format_status
from tests.helpers import FakePlayer, TempDirCase, make_wav, needs_media

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class M2ConfigTests(TempDirCase):
    def load(self, extra='', mode='simulated_usb', src=True, cache='cache'):
        os.makedirs(os.path.join(self.tmp, 'usb'), exist_ok=True)
        text = f'setlist:\n  source_mode: {mode}\n' + ('  source_directory: usb\n' if src else '')
        text += 'audio:\n  backend: null_sink\n'
        if cache:
            text += f'cache:\n  directory: {self.tmp}/{cache}\n'
        text += extra
        p = os.path.join(self.tmp, 'c.yaml')
        with open(p, 'w') as f:
            f.write(text)
        return config.load(p)

    def problems(self, **kw):
        with self.assertRaises(ConfigError) as cm:
            self.load(**kw)
        return ' | '.join(cm.exception.problems)

    def test_defaults_match_the_proposed_128gb_policy(self):
        c = self.load()
        self.assertEqual((c.cache.max_total_bytes, c.cache.max_setlist_bytes, c.cache.min_free_bytes, c.cache.retain_previous),
                         (21474836480, 8589934592, 16106127360, 1))
        self.assertEqual(c.usb.filesystems, ('vfat', 'exfat'))

    def test_m1_style_directory_mode_is_the_default_and_needs_no_cache(self):
        os.makedirs(os.path.join(self.tmp, 'd'))
        p = os.path.join(self.tmp, 'c.yaml')
        with open(p, 'w') as f:
            f.write(f'setlist:\n  source_directory: {self.tmp}/d\naudio:\n  backend: null_sink\n')
        c = config.load(p)
        self.assertEqual((c.source_mode, c.cache), ('directory', None))

    def test_usb_mode_has_no_source_directory(self):
        c = self.load(mode='usb', src=False)
        self.assertIsNone(c.source_directory)
        self.assertIn('not valid with source_mode "usb"', self.problems(mode='usb', src=True))

    def test_rejects_unsafe_and_inconsistent_storage_settings(self):
        self.assertIn('retain_previous', self.problems(extra='  retain_previous: 2\n'))
        self.assertIn('retain_previous', self.problems(extra='  retain_previous: -1\n'))
        self.assertIn('twice', self.problems(extra='  max_total_bytes: 1000\n  max_setlist_bytes: 900\n'))
        self.assertIn('max_total_bytes', self.problems(extra='  max_total_bytes: 0\n'))
        self.assertIn('verify_on_start', self.problems(extra='  verify_on_start: never\n'))
        self.assertIn('unknown property "cache.delete_source"', self.problems(extra='  delete_source: true\n'))
        self.assertIn('required', self.problems(cache=None))

    def test_rejects_system_directories_and_overlap_with_source(self):
        for bad in ('/', '/var', '/home', '/tmp', '/var/lib'):
            with self.assertRaises(ConfigError, msg=bad):
                config.parse({'setlist': {'source_mode': 'usb'}, 'audio': {'backend': 'null_sink'},
                              'cache': {'directory': bad}})
        self.assertIn('overlap', self.problems(cache='usb/cache'))

    def test_usb_section_validation(self):
        self.assertIn('usb.filesystems', self.problems(extra='usb:\n  filesystems: [ext4]\n'))
        c = self.load(extra='usb:\n  filesystems: [vfat, exfat, ntfs]\n  poll_interval_seconds: 1\n')
        self.assertEqual((c.usb.filesystems, c.usb.poll_interval), (('vfat', 'exfat', 'ntfs'), 1.0))
        self.assertIn('only valid', self.problems(mode='directory', cache=None, extra='usb:\n  poll_interval_seconds: 1\n'))

    def test_examples_parse(self):
        for name in ('config.dev-null.yaml', 'config.dev-usb-sim.yaml', 'config.alsa-usb.yaml'):
            with self.subTest(name):
                os.makedirs(os.path.join(ROOT, '.cue-work', 'setlist'), exist_ok=True)
                os.makedirs(os.path.join(ROOT, '.cue-work', 'usb-sim'), exist_ok=True)
                config.load(os.path.join(ROOT, 'examples', name))


class TerminalM2Tests(unittest.TestCase):
    def test_status_shows_import_pending_storage_and_warnings(self):
        app = CueApp(FakePlayer())
        app.set_import_status(ImportStatus('pending', 'validated while playback was active', pending_id='ab' * 32))
        app.set_storage(StorageStatus('c' * 64, 'd' * 64, 3 << 20, 20 << 30, 80 << 30, ('recovery: dropped previous',)))
        text = format_status(app.snapshot())
        for needle in ('import: pending', 'PENDING setlist abababababab', 'previous: yes', '3.0 MiB of 20.0 GiB',
                       'free: 80.0 GiB', 'warning: recovery: dropped previous'):
            self.assertIn(needle, text)

    def test_activate_and_reload_route_through_injected_import_pipeline(self):
        out = io.StringIO()
        calls = []
        t = Terminal(CueApp(FakePlayer()), reload=lambda: calls.append('reload') or 'rescanning',
                     activate=lambda: calls.append('activate') or 'done', stdin=io.StringIO('activate\nreload\n'), stdout=out)
        t.run()
        self.assertEqual(calls, ['activate', 'reload'])

    def test_activate_without_cache_is_reported(self):
        out = io.StringIO()
        Terminal(CueApp(FakePlayer()), stdin=io.StringIO('activate\n'), stdout=out).run()
        self.assertIn('unavailable', out.getvalue())


@needs_media
class SimulatedUsbCliTests(TempDirCase):
    def config(self):
        self.src = os.path.join(self.tmp, 'usb')
        os.mkdir(self.src)
        make_wav(os.path.join(self.src, '02_b.wav'), 0.4)
        make_wav(os.path.join(self.src, '01_a.wav'), 0.4)
        self.cache = os.path.join(self.tmp, 'cache')
        p = os.path.join(self.tmp, 'c.yaml')
        with open(p, 'w') as f:
            f.write(f'setlist:\n  source_mode: simulated_usb\n  source_directory: {self.src}\n'
                    f'audio:\n  backend: null_sink\ncache:\n  directory: {self.cache}\n'
                    f'  max_total_bytes: 67108864\n  max_setlist_bytes: 16777216\n  min_free_bytes: 0\n'
                    f'usb:\n  poll_interval_seconds: 0.2\n')
        return p

    def run_cli(self, cfg, lines, wait_for):
        proc = subprocess.Popen([sys.executable, '-m', 'cue', '--config', cfg], cwd=ROOT, text=True,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(proc.kill)
        seen = []
        for line in proc.stdout:
            seen.append(line)
            if wait_for in line:
                break
        else:
            proc.kill()
            self.fail(f'{wait_for!r} not seen: {seen}')
        out, err = proc.communicate(lines, timeout=60)
        return ''.join(seen) + out, proc.returncode

    def test_import_activates_then_restarts_from_cache_without_source_and_never_plays(self):
        cfg = self.config()
        out, code = self.run_cli(cfg, 'status\nquit\n', 'import: activated')
        self.assertEqual(code, 0)
        self.assertIn('[READY] cue 1/2 01_a.wav', out)
        self.assertNotIn('STARTING', out)
        self.assertTrue(os.path.isfile(os.path.join(self.cache, 'state.json')))
        # second run: the "USB" is empty; the committed cache restores the setlist, silently
        for n in os.listdir(self.src):
            os.unlink(os.path.join(self.src, n))
        out, code = self.run_cli(cfg, 'status\nquit\n', 'Cached setlist')
        self.assertEqual(code, 0)
        self.assertIn('[READY] cue 1/2 01_a.wav', out)
        self.assertNotIn('PLAYING', out)
        self.assertNotIn('STARTING', out)

    def test_cache_directory_that_is_not_a_cue_cache_is_refused(self):
        cfg = self.config()
        os.makedirs(self.cache)
        with open(os.path.join(self.cache, 'precious.txt'), 'w') as f:
            f.write('x')
        r = subprocess.run([sys.executable, '-m', 'cue', '--config', cfg], cwd=ROOT, text=True,
                           capture_output=True, input='quit\n', timeout=30)
        self.assertEqual(r.returncode, 3)
        self.assertIn('not a Cue cache', r.stderr)
        self.assertTrue(os.path.exists(os.path.join(self.cache, 'precious.txt')))


if __name__ == '__main__':
    unittest.main()
