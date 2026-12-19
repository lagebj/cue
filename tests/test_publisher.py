"""Status publication: atomicity, bounded growth, failure isolation and recovery (SIMULATED player; real files)."""
import errno
import json
import os
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

from cue import publisher as pubmod
from cue.app import CueApp
from cue.publisher import StatusPublisher, is_volatile
from cue.state import State
from tests import status_scenarios as sc
from tests.helpers import FakePlayer, TempDirCase, needs_media, make_wav

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(path):
    with open(path, 'rb') as f:
        return json.loads(f.read())


def wait_for(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.005)
    return False


class PublisherTests(TempDirCase):
    def setUp(self):
        super().setUp()
        self.path = os.path.join(self.tmp, 'status.json')
        self.app = sc.make_app()
        self.pub = StatusPublisher(self.app, self.path, 'test', interval=0.01)
        self.addCleanup(self.pub._stop.set)

    def test_initial_snapshot_is_published_synchronously_as_initialising(self):
        self.pub.start()
        p = read(self.path)
        self.assertEqual((p['app']['lifecycle'], p['schema_version'], p['app']['instance']), ('initialising', 1, self.pub.instance))
        self.assertTrue(os.path.exists(self.path))

    def test_heartbeat_advances_without_any_state_change(self):
        self.pub.start()
        first = read(self.path)
        self.assertTrue(wait_for(lambda: read(self.path)['seq'] >= first['seq'] + 5))
        later = read(self.path)
        self.assertGreater(later['mono'], first['mono'])
        self.assertEqual(later['playback'], first['playback'])

    def test_progress_updates_without_state_transitions(self):
        app = sc.make_app()
        self.pub.app = app
        app.execute('go')
        app.on_playback_event('started', app.snapshot().session)
        self.pub.start()
        a = read(self.path)['playback']['elapsed']
        self.assertTrue(wait_for(lambda: read(self.path)['playback']['elapsed'] > a + 0.03))
        self.assertEqual(read(self.path)['playback']['state'], 'playing')

    def test_state_change_is_visible_within_a_few_heartbeats(self):
        self.pub.start()
        self.app.execute('next')
        self.assertTrue(wait_for(lambda: read(self.path)['playback']['position'] == 2))

    def test_lifecycle_change_is_immediate_and_stop_never_leaves_operational(self):
        self.pub.start()
        self.pub.set_lifecycle('operational')
        self.assertEqual(read(self.path)['app']['lifecycle'], 'operational')
        self.pub.stop()
        self.assertEqual(read(self.path)['app']['lifecycle'], 'shutting_down')
        seq = read(self.path)['seq']
        time.sleep(0.05)
        self.assertEqual(read(self.path)['seq'], seq, 'nothing is published after stop')

    def test_sequence_is_strictly_increasing_and_monotonic_clock_never_goes_back(self):
        seen = []
        for _ in range(50):
            self.pub.publish_once()
            p = read(self.path)
            seen.append((p['seq'], p['mono']))
        self.assertEqual([s for s, _ in seen], sorted(set(s for s, _ in seen)))
        self.assertEqual([m for _, m in seen], sorted(m for _, m in seen))

    def test_new_instance_identifier_on_every_start(self):
        self.assertNotEqual(StatusPublisher(self.app, self.path, 'v').instance, StatusPublisher(self.app, self.path, 'v').instance)

    def test_file_mode_is_readable_by_other_local_users_despite_service_umask(self):
        old = os.umask(0o077)
        try:
            self.pub.publish_once()
        finally:
            os.umask(old)
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o644)

    def test_concurrent_readers_never_observe_partial_json(self):
        app = sc.make_app(names=tuple('%02d_' % i + 'é' * 100 + '.wav' for i in range(1, 4)), warnings=['w' * 150] * 8)
        self.pub.app = app
        self.pub.interval = 0.001
        self.pub.start()
        bad, reads, stop = [], [0], threading.Event()

        def reader():
            while not stop.is_set():
                try:
                    with open(self.path, 'rb') as f:
                        data = f.read()
                except FileNotFoundError:
                    bad.append('missing')
                    continue
                try:
                    json.loads(data)
                    reads[0] += 1
                except ValueError:
                    bad.append(data[:60])
        ts = [threading.Thread(target=reader) for _ in range(4)]
        [t.start() for t in ts]
        time.sleep(1.0)
        stop.set()
        [t.join() for t in ts]
        self.pub.stop()
        self.assertEqual(bad, [])
        self.assertGreater(reads[0], 100)

    def test_a_slow_reader_holding_the_old_file_open_sees_a_complete_old_message(self):
        self.pub.publish_once()
        f = open(self.path, 'rb')
        self.addCleanup(f.close)
        for _ in range(5):
            self.pub.publish_once()
        self.assertEqual(json.loads(f.read())['seq'], 1)

    def test_a_consumer_that_hangs_or_is_killed_cannot_affect_publication(self):
        self.pub.start()
        code = f'import time\nf=open({self.path!r},"rb")\nprint("open",flush=True)\ntime.sleep(60)'
        p = subprocess.Popen([sys.executable, '-c', code], stdout=subprocess.PIPE, text=True)
        self.addCleanup(lambda: (p.poll() is None and p.kill(), p.wait(), p.stdout.close()))
        p.stdout.readline()
        seq = read(self.path)['seq']
        self.assertTrue(wait_for(lambda: read(self.path)['seq'] > seq + 3), 'hung consumer slowed publication')
        p.kill()
        p.wait()
        seq = read(self.path)['seq']
        self.assertTrue(wait_for(lambda: read(self.path)['seq'] > seq + 3), 'killed consumer broke publication')

    def test_publisher_never_holds_the_application_lock_while_writing(self):
        got = []
        real = os.replace

        def slow_replace(a, b):
            t = threading.Thread(target=lambda: got.append(self.app.try_snapshot(0.3)))
            t.start()
            t.join()
            real(a, b)
        with mock.patch.object(pubmod.os, 'replace', slow_replace):
            self.assertTrue(self.pub.publish_once())
        self.assertIsNotNone(got[0], 'application lock was held during the filesystem write')

    def test_playback_commands_are_not_delayed_by_publication_activity(self):
        self.pub.interval = 0.001
        self.pub.start()
        worst = 0.0
        for _ in range(200):
            t = time.monotonic()
            self.app.execute('next')
            self.app.execute('previous')
            worst = max(worst, time.monotonic() - t)
        self.pub.stop()
        self.assertLess(worst, 0.25)

    def test_cue_semantics_are_identical_with_and_without_a_busy_publisher(self):
        def drive(app):
            """GO plays one cue, completion arms next, STOP re-arms, errors do not advance, nothing wraps."""
            trace = []
            steps = [('c', 'previous'), ('c', 'go'), ('e', 'started'), ('e', 'ended'), ('c', 'next'), ('c', 'go'),
                     ('e', 'started'), ('c', 'next'), ('c', 'stop'), ('e', 'stopped'), ('c', 'go'), ('e', 'error'),
                     ('c', 'go'), ('c', 'stop'), ('c', 'next'), ('c', 'next'), ('c', 'next'), ('c', 'go'),
                     ('e', 'started'), ('e', 'ended'), ('c', 'go'), ('c', 'next'), ('c', 'previous'), ('c', 'reset')]
            for kind, what in steps:
                if kind == 'c':
                    app.execute(what)
                else:
                    app.on_playback_event(what, app.engine.generation, 'boom' if what == 'error' else None)
                s = app.snapshot()
                trace.append((s.state, s.position, s.error, len(app.player.plays)))
            return trace
        plain = drive(sc.make_app())
        app = sc.make_app()
        pub = StatusPublisher(app, self.path, 't', interval=0.001)
        pub.start()
        busy = drive(app)
        pub.stop()
        self.assertEqual(plain, busy)
        self.assertEqual(max(t[3] for t in busy), 4, 'only the four accepted GO commands may play (never automatic)')

    # -- failure isolation and recovery ---------------------------------------------------------------
    def test_missing_directory_fails_quietly_then_recovers_without_restart(self):
        pub = StatusPublisher(self.app, os.path.join(self.tmp, 'run', 'status.json'), 't', interval=0.01)
        with self.assertLogs('cue', 'WARNING') as logs:
            for _ in range(30):
                self.assertFalse(pub.publish_once())
        self.assertEqual(len(logs.records), 1, 'failures must be rate limited')
        os.mkdir(os.path.join(self.tmp, 'run'))
        with self.assertLogs('cue', 'INFO') as logs:
            self.assertTrue(pub.publish_once())
        self.assertTrue(any('status_publication_recovered' in l for l in logs.output))
        self.assertEqual(read(pub.path)['seq'], 1)
        self.assertEqual(pub.failures, 0)

    @unittest.skipIf(os.geteuid() == 0, 'root ignores directory permissions')
    def test_permission_failure_is_isolated_and_recoverable(self):
        d = os.path.join(self.tmp, 'ro')
        os.mkdir(d, 0o500)
        self.addCleanup(os.chmod, d, 0o700)
        pub = StatusPublisher(self.app, os.path.join(d, 'status.json'), 't')
        with self.assertLogs('cue', 'WARNING'):
            self.assertFalse(pub.publish_once())
        os.chmod(d, 0o700)
        self.assertTrue(pub.publish_once())

    def test_write_failure_leaves_no_temp_file_and_keeps_the_last_good_message(self):
        self.pub.publish_once()
        with mock.patch.object(pubmod.os, 'replace', side_effect=OSError(errno.ENOSPC, 'No space left')):
            with self.assertLogs('cue', 'WARNING'):
                self.assertFalse(self.pub.publish_once())
        self.assertEqual(sorted(os.listdir(self.tmp)), ['status.json'])
        self.assertEqual(read(self.path)['seq'], 1)
        self.assertTrue(self.pub.publish_once())
        self.assertEqual(read(self.path)['seq'], 2)

    def test_failed_publication_does_not_consume_a_sequence_number(self):
        self.pub.publish_once()
        with mock.patch.object(pubmod.os, 'write', side_effect=OSError(errno.EIO, 'io')):
            with self.assertLogs('cue', 'WARNING'):
                self.pub.publish_once()
        self.pub.publish_once()
        self.assertEqual(read(self.path)['seq'], 2)

    def test_the_heartbeat_thread_survives_unexpected_errors(self):
        self.pub.start()
        real = pubmod.contract.message
        calls = []

        def boom(*a, **k):
            calls.append(1)
            if len(calls) < 3:
                raise RuntimeError('serialization bug')
            return real(*a, **k)
        with mock.patch.object(pubmod.contract, 'message', boom), self.assertLogs('cue', 'WARNING'):
            seq = read(self.path)['seq']
            self.assertTrue(wait_for(lambda: read(self.path)['seq'] > seq))
        self.assertTrue(self.pub._thread.is_alive())

    def test_a_stalled_application_stops_the_heartbeat_instead_of_republishing_old_state(self):
        self.pub.LOCK_WAIT = 0.05
        self.pub.publish_once()
        held, release = threading.Event(), threading.Event()

        def hold():
            with self.app._lock:
                held.set()
                release.wait(5)
        t = threading.Thread(target=hold)
        t.start()
        held.wait()
        with self.assertLogs('cue', 'WARNING') as logs:
            for _ in range(5):
                self.assertFalse(self.pub.publish_once())
        self.assertIn('stalled', logs.records[0].fields['reason'])
        self.assertEqual(read(self.path)['seq'], 1, 'a stale snapshot must not be re-stamped as fresh')
        release.set()
        t.join()
        self.assertTrue(self.pub.publish_once())
        self.assertEqual(read(self.path)['seq'], 2)

    def test_publication_failure_never_changes_playback_or_cue_state(self):
        pub = StatusPublisher(self.app, '/nonexistent-dir/status.json', 't', interval=0.01)
        with self.assertLogs('cue', 'WARNING'):
            pub.start()
            self.assertTrue(self.app.execute('go').accepted)
            self.app.on_playback_event('started', self.app.snapshot().session)
            time.sleep(0.1)
        pub.stop()
        self.assertEqual(self.app.snapshot().state, State.PLAYING)

    def test_no_temp_files_or_growth_across_many_publications(self):
        sizes = set()
        for i in range(3000):
            if i % 7 == 0:
                self.app.execute('next' if i % 14 else 'reset')
            self.pub.publish_once()
            if i % 100 == 0:
                self.assertEqual(sorted(os.listdir(self.tmp)), ['status.json'])
                sizes.add(os.path.getsize(self.path))
        self.assertLess(max(sizes), 4096)
        self.assertEqual(read(self.path)['seq'], 3000)

    def test_publishing_never_writes_outside_the_status_file(self):
        state_dir = os.path.join(self.tmp, 'state')
        os.makedirs(os.path.join(state_dir, 'setlists'))
        with open(os.path.join(state_dir, 'setlists', 'x'), 'wb') as f:
            f.write(b'cache')
        before = sorted((r, sorted(f)) for r, _, f in os.walk(state_dir))
        run = os.path.join(self.tmp, 'run')
        os.mkdir(run)
        pub = StatusPublisher(self.app, os.path.join(run, 'status.json'), 't')
        for _ in range(500):
            pub.publish_once()
        self.assertEqual(before, sorted((r, sorted(f)) for r, _, f in os.walk(state_dir)))
        self.assertEqual(os.listdir(run), ['status.json'])

    def test_a_symlink_at_the_temporary_name_is_not_followed(self):
        target = os.path.join(self.tmp, 'victim')
        with open(target, 'w') as f:
            f.write('keep')
        os.symlink(target, self.path + '.tmp')
        with self.assertLogs('cue', 'WARNING'):
            self.assertFalse(self.pub.publish_once())
        with open(target) as f:
            self.assertEqual(f.read(), 'keep')


class VolatileTests(TempDirCase):
    def test_tmpfs_is_volatile_and_disk_is_not(self):
        mounts = os.path.join(self.tmp, 'mounts')
        with open(mounts, 'w') as f:
            f.write('tmpfs /run tmpfs rw 0 0\n/dev/sda1 / ext4 rw 0 0\ntmpfs /run/user/1000 tmpfs rw 0 0\n')
        self.assertTrue(is_volatile('/run/cue/status.json', mounts))
        self.assertFalse(is_volatile('/var/lib/cue/status.json', mounts))
        self.assertIsNone(is_volatile('/x/status.json', os.path.join(self.tmp, 'nope')))


@needs_media
class RealPlaybackUnaffectedTests(TempDirCase):
    def test_real_mpv_null_playback_completes_while_publication_fails(self):
        from cue.config import AudioConfig
        from cue.playback import MpvPlayer
        from cue.setlist import Cue, Discovery
        wav = make_wav(os.path.join(self.tmp, '01_a.wav'), 0.6)
        app = CueApp()
        app.attach_player(MpvPlayer(AudioConfig('null_sink'), app.on_playback_event, 5, 3))
        self.addCleanup(app.shutdown)
        app.load_setlist(Discovery(self.tmp, (Cue('01_a.wav', wav, 1, 0.6),
                                              Cue('02_b.wav', wav, 2, 0.6))))
        pub = StatusPublisher(app, '/nonexistent-dir/status.json', 't', interval=0.01)
        with self.assertLogs('cue', 'WARNING'):
            pub.start()
            app.execute('go')
            self.assertTrue(wait_for(lambda: app.snapshot().position == 2 and app.snapshot().state == State.READY, 10))
        pub.stop()
        self.assertEqual(app.snapshot().state, State.READY)
        self.assertEqual(app.snapshot().position, 2)     # one GO played exactly one cue and armed the next


if __name__ == '__main__':
    unittest.main()
