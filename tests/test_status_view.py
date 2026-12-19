"""The terminal reference consumer, against fixtures, an in-process publisher and the REAL headless process."""
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from cue import presentation as pr
from cue import status_view as sv
from cue.publisher import StatusPublisher, is_volatile
from tests import status_scenarios as sc
from tests.helpers import TempDirCase, needs_media, make_wav

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV = dict(os.environ, PYTHONPATH=ROOT)


def view_of(name, **kw):
    snap, lifecycle = sc.scenarios()[name]
    raw = json.dumps(sc.payload(snap, lifecycle)).encode()
    return pr.StatusLink(same_host=False).update(raw, 0.0)


def run_view(*args, timeout=15):
    return subprocess.run([sys.executable, '-m', 'cue.status_view', *args], env=ENV, capture_output=True, text=True, timeout=timeout)


class Follower:
    """A long-running `status_view` process (non-TTY: prints a block whenever the picture changes)."""
    def __init__(self, test, path):
        self.p = subprocess.Popen([sys.executable, '-m', 'cue.status_view', '--file', path, '--interval', '0.05'], env=ENV,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.out = []
        self.t = threading.Thread(target=lambda: [self.out.append(l) for l in self.p.stdout], daemon=True)
        self.t.start()
        test.addCleanup(self.close)

    def text(self):
        return ''.join(self.out)

    def wait_for(self, needle, timeout=8.0, after=0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if needle in self.text()[after:]:
                return True
            time.sleep(0.02)
        return False

    def close(self):
        if self.p.poll() is None:
            self.p.kill()
        self.p.wait()
        self.p.stdout.close()
        self.p.stderr.close()


class RenderTests(unittest.TestCase):
    def test_every_scenario_renders_with_its_headline(self):
        for name in sc.scenarios():
            lines = sv.render(view_of(name))
            self.assertIn(view_of(name).assessment.headline, lines[0], name)
            self.assertTrue(all(isinstance(l, str) for l in lines))

    def test_playing_shows_progress_remaining_and_that_it_is_an_estimate(self):
        text = '\n'.join(sv.render(view_of('state_playing')))
        self.assertIn('40%', text)
        self.assertIn('remaining 0:18', text)
        self.assertIn('estimate', text)
        self.assertIn('01_Intro.wav', text)
        self.assertIn('next: 02_Song.flac', text)

    def test_failed_import_with_retained_cache_is_unmistakable_after_removal(self):
        text = '\n'.join(sv.render(view_of('failed_import_retained')))
        self.assertIn('last import: FAILED - previous setlist STILL ACTIVE', text)
        self.assertIn('Import: idle', text)
        self.assertIn('Attention:', text)

    def test_missing_audio_and_controller_are_shown(self):
        self.assertIn('NOT READY', sv.render(view_of('audio_missing'))[0])
        self.assertIn('no USB audio interface connected', '\n'.join(sv.render(view_of('audio_missing'))))
        self.assertIn('Controller: disconnected', '\n'.join(sv.render(view_of('controller_missing'))))

    def test_indeterminate_audio_is_shown_as_uncertain(self):
        text = '\n'.join(sv.render(view_of('audio_indeterminate')))
        self.assertIn('cannot inspect USB audio interfaces', text)
        self.assertNotIn('no USB audio interface connected', text)
        playing = '\n'.join(sv.render(view_of('audio_indeterminate_playing')))
        self.assertIn('PLAYING', playing)

    def test_complete_is_not_shown_as_armed(self):
        text = '\n'.join(sv.render(view_of('state_complete')))
        self.assertIn('last played; set complete', text)
        self.assertNotIn('(armed)', text)

    def test_stale_state_is_labelled_as_not_current(self):
        snap, lifecycle = sc.scenarios()['state_playing']
        raw = json.dumps(sc.payload(snap, lifecycle)).encode()
        link = pr.StatusLink(same_host=False)
        link.update(raw, 0.0)
        text = '\n'.join(sv.render(link.update(raw, 5.0)))
        self.assertIn('CONNECTION LOST', text.splitlines()[0])
        self.assertIn('NOT current', text)

    def test_terminal_control_sequences_in_filenames_cannot_reach_the_terminal(self):
        text = '\n'.join(sv.render(view_of('unicode_filenames')))
        self.assertNotIn('\x1b', text)
        self.assertNotIn(' ', text)
        self.assertIn('Café', text)
        self.assertIn('\U0001F3B5', text)    # ordinary non-ASCII text is kept
        self.assertEqual(sv.clean('a\x1b[31m\x00\x9b‮b\n'), 'a?[31m???b?')

    def test_colour_is_optional(self):
        self.assertNotIn('\x1b[', '\n'.join(sv.render(view_of('state_ready'), color=False)))
        self.assertIn('\x1b[', sv.render(view_of('state_ready'), color=True)[0])

    def test_non_live_links_without_payload(self):
        for data, headline in ((None, 'WAITING FOR CUE'), (b'{x', 'INVALID STATUS')):
            v = pr.StatusLink().update(data, 0.0)
            self.assertIn(headline, sv.render(v)[0])


class ReadOnlyBoundaryTests(unittest.TestCase):
    def test_the_dashboard_imports_nothing_that_can_touch_playback_hardware_or_storage(self):
        code = ('import sys; sys.path.insert(0, %r); import cue.status_view; '
                'bad = [m for m in sys.modules if m.startswith("cue.") and m not in ("cue.status_view", "cue.presentation")]; '
                'print(bad); sys.exit(1 if bad else 0)' % ROOT)
        r = subprocess.run([sys.executable, '-I', '-c', code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_the_dashboard_has_no_command_input(self):
        with open(os.path.join(ROOT, 'cue', 'status_view.py'), encoding='utf-8') as f:
            src = f.read()
        for word in ('stdin', 'input(', 'execute(', 'socket', 'subprocess', 'os.write', "open(path, 'w", "'wb'"):
            self.assertNotIn(word, src)

    def test_the_view_never_modifies_the_status_file(self):
        with self.subTest():
            d = TempDirCase()
            d.setUp()
            try:
                path = os.path.join(d.tmp, 'status.json')
                with open(path, 'wb') as f:
                    f.write(b'{"junk"')
                before = os.stat(path)
                run_view('--once', '--file', path)
                after = os.stat(path)
                self.assertEqual((before.st_mtime_ns, before.st_ino, before.st_size), (after.st_mtime_ns, after.st_ino, after.st_size))
            finally:
                d.doCleanups()


class OnceModeTests(TempDirCase):
    def setUp(self):
        super().setUp()
        self.path = os.path.join(self.tmp, 'status.json')

    def test_missing_file_is_waiting_with_exit_3(self):
        r = run_view('--once', '--file', self.path)
        self.assertEqual(r.returncode, 3)
        self.assertIn('WAITING FOR CUE', r.stdout)

    def test_invalid_oversized_and_unreadable_are_reported_not_crashed(self):
        for data, needle in ((b'not json', 'INVALID STATUS'), (b'x' * 70000, 'larger than')):
            with open(self.path, 'wb') as f:
                f.write(data)
            r = run_view('--once', '--file', self.path)
            self.assertEqual(r.returncode, 3)
            self.assertIn(needle, r.stdout)
            self.assertNotIn('Traceback', r.stderr)
        r = run_view('--once', '--file', self.tmp)   # a directory
        self.assertEqual(r.returncode, 3)
        self.assertIn('INVALID STATUS', r.stdout)

    def test_unsupported_schema(self):
        with open(self.path, 'w') as f:
            json.dump({'schema': 'cue.status', 'schema_version': 9}, f)
        r = run_view('--once', '--file', self.path)
        self.assertEqual(r.returncode, 3)
        self.assertIn('INCOMPATIBLE STATUS VERSION', r.stdout)

    def test_fresh_status_exits_0_and_a_fixture_from_another_clock_is_stale(self):
        pub = StatusPublisher(sc.make_app(), self.path, 'test')
        pub.start()
        pub.set_lifecycle('operational')
        r = run_view('--once', '--file', self.path)
        self.assertEqual((r.returncode, 'READY' in r.stdout.splitlines()[0]), (0, True), r.stdout)
        pub.stop()
        r = run_view('--once', '--file', os.path.join(sc.FIXTURES, 'state_playing.json'))
        self.assertEqual(r.returncode, 3)
        self.assertIn('CONNECTION LOST', r.stdout)


class FollowerTests(TempDirCase):
    def setUp(self):
        super().setUp()
        self.path = os.path.join(self.tmp, 'status.json')

    def seq(self):
        with open(self.path) as f:
            return json.load(f)['seq']

    def start_pub(self, app=None):
        pub = StatusPublisher(app or sc.make_app(), self.path, 'test', interval=0.05)
        pub.start()
        pub.set_lifecycle('operational')
        self.addCleanup(lambda: pub._stop.set())
        return pub

    def test_consumer_starts_before_cue_then_follows_it_and_survives_restarts_and_a_crash(self):
        f = Follower(self, self.path)
        self.assertTrue(f.wait_for('WAITING FOR CUE'))
        app = sc.make_app()
        pub = self.start_pub(app)
        self.assertTrue(f.wait_for('CUE  |  READY'), f.text())
        # a cue plays: the picture follows the state without restarting
        app.execute('go')
        app.on_playback_event('started', app.snapshot().session)
        self.assertTrue(f.wait_for('CUE  |  PLAYING'))
        # graceful shutdown: never READY afterwards
        mark = len(f.text())
        pub.stop()
        self.assertTrue(f.wait_for('CUE SHUTTING DOWN', after=mark))
        # service restart: a new application instance is picked up without restarting the consumer
        old_instance = pub.instance[:8]
        pub2 = self.start_pub()
        mark = len(f.text())
        self.assertTrue(f.wait_for('CUE  |  READY', after=mark), f.text()[mark:])
        self.assertIn(pub2.instance[:8], f.text()[mark:])
        self.assertNotEqual(old_instance, pub2.instance[:8])
        # crash: the heartbeat just stops and the last file stays
        mark = len(f.text())
        pub2._stop.set()
        pub2._thread.join()
        self.assertTrue(f.wait_for('CONNECTION LOST', timeout=6, after=mark))
        self.assertNotIn('CUE  |  READY', f.text()[mark:], 'a stale state must never be shown as ready')
        # and it reconnects by itself when Cue comes back
        mark = len(f.text())
        self.start_pub()
        self.assertTrue(f.wait_for('CUE  |  READY', after=mark))
        self.assertIsNone(f.p.poll())

    def test_several_simultaneous_consumers_and_a_killed_consumer(self):
        pub = self.start_pub()
        fs = [Follower(self, self.path) for _ in range(4)]
        for f in fs:
            self.assertTrue(f.wait_for('CUE  |  READY'))
        fs[0].p.kill()
        seq = self.seq()
        time.sleep(0.4)
        self.assertGreater(self.seq(), seq + 2)
        for f in fs[1:]:
            self.assertIsNone(f.p.poll())
        r = run_view('--once', '--file', self.path)
        self.assertEqual(r.returncode, 0, r.stdout)


class HeadlessProcessTests(TempDirCase):
    """The real `python3 -m cue --headless` process with null audio (SIMULATED hardware)."""

    def start(self, wavs=0, extra_cfg=None, status=('allow_non_volatile: true',)):
        src = os.path.join(self.tmp, 'src')
        os.makedirs(src, exist_ok=True)
        for i in range(wavs):
            make_wav(os.path.join(src, f'0{i + 1}_cue.wav'), 30)
        self.run_dir = os.path.join(self.tmp, 'run')
        os.makedirs(self.run_dir, exist_ok=True)
        self.status = os.path.join(self.run_dir, 'status.json')
        cfg = os.path.join(self.tmp, 'c.yaml')
        with open(cfg, 'w') as f:
            f.write(f'setlist:\n  source_directory: {src}\n  supported_formats: [wav]\n'
                    f'audio:\n  backend: null_sink\n' + (extra_cfg if extra_cfg is not None else
                                                          'status:\n' + ''.join(f'  {l}\n' for l in status)))
        env = dict(ENV, XDG_RUNTIME_DIR=self.run_dir)
        p = subprocess.Popen([sys.executable, '-m', 'cue', '--headless', '--config', cfg], cwd=self.tmp, env=env,
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: (p.poll() is None and p.kill(), p.wait(), p.stdout.close(), p.stderr.close()))
        return p

    def files(self):
        """The run directory minus mpv's own (pre-existing) cue-* IPC directory."""
        return sorted(n for n in os.listdir(self.run_dir) if not n.startswith('cue-'))

    def read(self):
        with open(self.status) as f:
            return json.load(f)

    def wait_state(self, cond, timeout=10):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                p = self.read()
                if cond(p):
                    return p
            except (OSError, ValueError):
                pass
            time.sleep(0.05)
        self.fail('status condition not reached')

    def test_default_location_is_the_runtime_directory_and_sigterm_ends_with_shutting_down(self):
        p = self.start()
        first = self.wait_state(lambda s: s['app']['lifecycle'] == 'operational')
        self.assertEqual((first['playback']['state'], first['schema_version']), ('empty', 1))
        self.assertEqual(self.files(), ['status.json'])
        p.send_signal(signal.SIGTERM)
        p.communicate(timeout=10)
        self.assertEqual(p.returncode, 0)
        last = self.read()
        self.assertEqual((last['app']['lifecycle'], last['app']['instance']), ('shutting_down', first['app']['instance']))
        r = run_view('--once', '--file', self.status)
        self.assertIn('SHUTTING DOWN', r.stdout)
        self.assertEqual(r.returncode, 3)

    def test_sigkill_leaves_the_file_but_the_consumer_detects_staleness_within_the_threshold(self):
        p = self.start()
        self.wait_state(lambda s: s['app']['lifecycle'] == 'operational')
        self.assertEqual(run_view('--once', '--file', self.status).returncode, 0)
        p.kill()
        p.wait()
        killed = time.monotonic()
        self.assertTrue(os.path.exists(self.status), 'the last file remains after SIGKILL')
        while run_view('--once', '--file', self.status).returncode == 0:
            self.assertLess(time.monotonic() - killed, pr.STALE_AFTER + 1.5, 'staleness not detected in time')
        self.assertIn('CONNECTION LOST', run_view('--once', '--file', self.status).stdout)

    @needs_media
    def test_restart_publishes_a_new_instance_and_never_starts_playback(self):
        p = self.start(wavs=2)
        a = self.wait_state(lambda s: s['app']['lifecycle'] == 'operational')
        self.assertEqual((a['playback']['state'], a['playback']['position'], a['setlist']['origin']), ('ready', 1, 'development_source'))
        p.send_signal(signal.SIGTERM)
        p.communicate(timeout=10)
        p2 = self.start(wavs=2)
        b = self.wait_state(lambda s: s['app']['lifecycle'] == 'operational' and s['app']['instance'] != a['app']['instance'])
        time.sleep(1.0)
        b = self.read()
        self.assertEqual((b['playback']['state'], b['playback']['session']), ('ready', None))
        self.assertIsNone(p2.poll())

    def test_a_publication_failure_is_logged_once_and_does_not_stop_cue(self):
        p = self.start(extra_cfg=f'status:\n  allow_non_volatile: true\n  file: {self.tmp}/missing-dir/status.json\n')
        time.sleep(2.0)
        self.assertIsNone(p.poll(), 'Cue must keep running')
        p.send_signal(signal.SIGTERM)
        _, err = p.communicate(timeout=10)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(err.count('status_publication_failed'), 1, err)

    @unittest.skipUnless(is_volatile(tempfile.gettempdir()) is False, 'the temporary directory is itself volatile here')
    def test_a_status_file_on_persistent_storage_is_refused_and_cue_still_runs_and_stops(self):
        p = self.start(status=())
        time.sleep(1.5)
        self.assertIsNone(p.poll(), 'an invalid status location must never stop Cue')
        self.assertFalse(os.path.exists(self.status), 'nothing may be written to persistent storage')
        p.send_signal(signal.SIGTERM)
        _, err = p.communicate(timeout=10)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(err.count('status_publication_disabled'), 1, err)
        self.assertIn('volatile', err)

    def test_publication_can_be_disabled(self):
        p = self.start(status=('enabled: false',))
        time.sleep(1.0)
        self.assertFalse(os.path.exists(self.status))
        p.send_signal(signal.SIGTERM)
        p.communicate(timeout=10)

    def test_extended_run_does_not_grow_the_status_file_or_leave_files(self):
        p = self.start(status=('allow_non_volatile: true', 'interval_seconds: 0.1'))
        self.wait_state(lambda s: s['app']['lifecycle'] == 'operational')
        sizes, names = set(), set()
        seq0 = self.read()['seq']
        end = time.monotonic() + 8
        while time.monotonic() < end:
            sizes.add(os.path.getsize(self.status))
            names.add(tuple(self.files()))
            time.sleep(0.05)
        self.assertGreater(self.read()['seq'] - seq0, 50)
        allowed = {'status.json', 'status.json.tmp'}     # the fixed-name temporary exists only between write and rename
        self.assertTrue(all(set(n) <= allowed and 'status.json' in n for n in names), names)
        self.assertLess(max(sizes), 4096)
        self.assertLess(max(sizes) - min(sizes), 64)
        p.send_signal(signal.SIGTERM)
        p.communicate(timeout=10)


if __name__ == '__main__':
    unittest.main()


class SafeRenderTests(unittest.TestCase):
    def test_a_drawing_failure_becomes_invalid_status_and_a_non_success_exit(self):
        from unittest import mock
        view = view_of('state_ready')
        with mock.patch.object(sv, 'render', side_effect=TypeError('boom')):
            lines = sv.safe_render(view)
        self.assertIn('INVALID STATUS', lines[0])
        self.assertNotIn('READY', lines[0])

    def test_once_exits_3_for_every_kind_of_invalid_file(self):
        d = TempDirCase()
        d.setUp()
        try:
            path = os.path.join(d.tmp, 's.json')
            snap, lifecycle = sc.scenarios()['state_playing']
            p = sc.payload(snap, lifecycle, mono=1.0)
            p['playback']['progress'] = 'x'
            for data in (json.dumps(p), '{"schema":"cue.status","schema_version":1,"mono":NaN}', '[' * 20000):
                with open(path, 'w') as f:
                    f.write(data)
                r = run_view('--once', '--file', path)
                self.assertEqual(r.returncode, 3, data[:40])
                self.assertIn('INVALID STATUS', r.stdout)
                self.assertNotIn('Traceback', r.stderr)
        finally:
            d.doCleanups()
