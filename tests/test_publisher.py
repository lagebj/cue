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

from cue import presentation as pr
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
        self.assertTrue(wait_for(lambda: read(self.path)['app']['lifecycle'] == 'operational'))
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


class StalledWrite:
    """Makes the publisher's filesystem write block until released; deterministic (events, no sleeps)."""
    def __init__(self, test):
        self.entered, self.release = threading.Event(), threading.Event()
        self.writes = []
        patcher = mock.patch.object(StatusPublisher, '_write', lambda publisher, data: self._write(publisher, data))
        patcher.start()
        test.addCleanup(patcher.stop)
        test.addCleanup(self.release.set)

    def _write(self, publisher, data):
        self.writes.append(json.loads(data)['app']['lifecycle'])
        self.entered.set()
        self.release.wait(10)


class LifecycleIsolationTests(TempDirCase):
    """P1 (PR #8 review): lifecycle operations never wait for publisher I/O; the appliance never waits for status."""

    def setUp(self):
        super().setUp()
        self.path = os.path.join(self.tmp, 'status.json')
        self.app = sc.make_app()
        self.pub = StatusPublisher(self.app, self.path, 'test', interval=0.01)
        self.addCleanup(self.pub._stop.set)
        self.addCleanup(lambda: self.pub._thread and self.pub._thread.join(3))

    def timed(self, fn, *a, **k):
        t = time.monotonic()
        fn(*a, **k)
        return time.monotonic() - t

    def test_startup_proceeds_when_the_first_write_never_completes(self):
        stall = StalledWrite(self)
        self.pub.START_WAIT = 0.2
        self.assertLess(self.timed(self.pub.start), 1.5)
        self.assertTrue(stall.entered.wait(2))
        self.assertTrue(self.app.execute('next').accepted, 'the application keeps working')
        self.assertLess(self.timed(self.pub.set_lifecycle, 'operational'), 0.2)

    def test_lifecycle_changes_return_immediately_while_a_write_is_stalled(self):
        self.pub.start()
        stall = StalledWrite(self)
        self.assertTrue(stall.entered.wait(2))
        for lc in ('operational', 'shutting_down'):
            self.assertLess(self.timed(self.pub.set_lifecycle, lc), 0.2, lc)

    def test_stop_is_bounded_when_the_write_is_stalled_and_the_final_snapshot_follows_on_release(self):
        self.pub.start()
        stall = StalledWrite(self)
        self.assertTrue(stall.entered.wait(2))
        took = self.timed(self.pub.stop, 0.3)
        self.assertTrue(0.25 <= took < 1.5, took)
        self.assertTrue(self.pub._thread.is_alive(), 'the stalled worker is abandoned, not waited for')
        stall.release.set()
        self.pub._thread.join(3)
        self.assertFalse(self.pub._thread.is_alive())
        self.assertEqual(stall.writes[-1], 'shutting_down')

    def test_application_shutdown_reaches_playback_cleanup_with_a_stalled_publisher(self):
        self.pub.start()
        stall = StalledWrite(self)
        self.assertTrue(stall.entered.wait(2))
        took = self.timed(lambda: (self.pub.set_lifecycle('shutting_down'), self.app.shutdown(), self.pub.stop(0.2)))
        self.assertLess(took, 1.5)
        self.assertTrue(self.app.player.closed)

    def test_a_failed_final_publication_leaves_the_last_file_to_go_stale(self):
        self.pub.start()
        self.pub.set_lifecycle('operational')
        self.assertTrue(wait_for(lambda: read(self.path)['app']['lifecycle'] == 'operational'))
        last = read(self.path)
        with mock.patch.object(StatusPublisher, '_write', side_effect=OSError(errno.EIO, 'io')), self.assertLogs('cue', 'WARNING'):
            self.pub.stop(1.0)
            self.pub._thread.join(3)
        with open(self.path, 'rb') as f:
            raw = f.read()
        link = pr.StatusLink(same_host=False)
        self.assertEqual(link.update(raw, 0.0).link, pr.LIVE)
        self.assertEqual(link.update(raw, 2.5).link, pr.STALE, 'the consumer must fall back on stale-state detection')
        self.assertLessEqual(json.loads(raw)['seq'], last['seq'] + 3)

    def test_an_operational_state_is_never_published_after_a_shutting_down_state(self):
        seen = []
        real = StatusPublisher._write

        def spy(publisher, data):
            seen.append(json.loads(data)['app']['lifecycle'])
            real(publisher, data)
        with mock.patch.object(StatusPublisher, '_write', spy):
            self.pub.start()
            self.pub.set_lifecycle('operational')
            self.pub.set_lifecycle('shutting_down')
            self.pub.set_lifecycle('operational')            # a late, racing caller
            self.assertTrue(wait_for(lambda: seen and seen[-1] == 'shutting_down'))
            self.pub.stop(1.0)
        first = seen.index('shutting_down')
        self.assertNotIn('operational', seen[first:])
        self.assertEqual(read(self.path)['app']['lifecycle'], 'shutting_down')

    def test_normal_startup_and_shutdown_publication_is_unchanged(self):
        self.pub.start()
        self.assertEqual(read(self.path)['app']['lifecycle'], 'initialising')     # present when start() returns
        self.pub.set_lifecycle('operational')
        self.assertTrue(wait_for(lambda: read(self.path)['app']['lifecycle'] == 'operational'))
        self.pub.stop(1.0)
        self.assertFalse(self.pub._thread.is_alive())
        self.assertEqual(read(self.path)['app']['lifecycle'], 'shutting_down')
        seq = read(self.path)['seq']
        time.sleep(0.05)
        self.assertEqual(read(self.path)['seq'], seq)

    def test_stop_without_start_and_repeated_stop_are_harmless(self):
        self.pub.stop(0.1)
        self.pub.stop(0.1)

    def test_main_stops_the_publisher_after_playback_cleanup_and_with_a_bound(self):
        with open(os.path.join(ROOT, 'cue', '__main__.py'), encoding='utf-8') as f:
            src = f.read()
        self.assertLess(src.index('app.shutdown()'), src.index('publisher.stop('))
        self.assertIn("publisher.set_lifecycle('shutting_down')", src.split('finally:')[1].split('audio.stop()')[0])


class TargetSafetyTests(TempDirCase):
    """P2 (PR #8 review): status goes to volatile storage only and never replaces an unrelated file."""

    def mounts(self, text):
        path = os.path.join(self.tmp, 'mounts')
        with open(path, 'w') as f:
            f.write(text)
        return path

    def test_persistent_storage_is_refused_with_a_clear_reason(self):
        m = self.mounts('overlay / overlay rw 0 0\ntmpfs /run tmpfs rw 0 0\n/dev/sda2 /var/lib ext4 rw 0 0\n')
        why = pubmod.target_problem('/var/lib/cue/status.json', mounts=m)
        self.assertIn('volatile', why)
        self.assertIsNone(pubmod.target_problem('/run/cue/status.json', mounts=m))

    def test_ramfs_and_dev_shm_are_volatile(self):
        m = self.mounts('tmpfs /dev/shm tmpfs rw 0 0\nramfs /mnt/r ramfs rw 0 0\n/dev/sda1 / ext4 rw 0 0\n')
        for path in ('/dev/shm/cue/status.json', '/mnt/r/status.json'):
            self.assertIsNone(pubmod.target_problem(path, mounts=m), path)

    def test_the_development_override_allows_non_volatile_storage(self):
        m = self.mounts('/dev/sda1 / ext4 rw 0 0\n')
        self.assertIsNotNone(pubmod.target_problem('/tmp/x/status.json', mounts=m))
        self.assertIsNone(pubmod.target_problem(os.path.join(self.tmp, 'status.json'), True, mounts=m))

    def test_an_undeterminable_filesystem_does_not_disable_publication(self):
        self.assertIsNone(pubmod.target_problem('/run/cue/status.json', mounts=os.path.join(self.tmp, 'absent')))
        self.assertIsNone(pubmod.is_volatile('/run/cue/status.json', os.path.join(self.tmp, 'absent')))

    def test_an_unrelated_file_is_never_overwritten(self):
        victim = os.path.join(self.tmp, 'status.json')
        with open(victim, 'w') as f:
            f.write('precious configuration')
        self.assertIn('not a Cue status file', pubmod.target_problem(victim, True))
        os.unlink(victim)
        with open(victim + '.tmp', 'w') as f:
            f.write('something else entirely')
        self.assertIn('status.json.tmp', pubmod.target_problem(victim, True))

    def test_directories_and_symlinks_are_refused_but_our_own_files_are_fine(self):
        d = os.path.join(self.tmp, 'status.json')
        os.mkdir(d)
        self.assertIn('not a regular file', pubmod.target_problem(d, True))
        os.rmdir(d)
        os.symlink('/etc/passwd', d)
        self.assertIn('not a regular file', pubmod.target_problem(d, True))
        os.unlink(d)
        pub = StatusPublisher(sc.make_app(), d, 't')
        pub.publish_once()
        self.assertIsNone(pubmod.target_problem(d, True), 'a previous Cue status file may be replaced')
        with open(d + '.tmp', 'wb') as f:
            f.write(b'{"schema":"cue.st')                 # a partial leftover of ours from a crash
        self.assertIsNone(pubmod.target_problem(d, True))
        with open(d, 'wb') as f:
            pass
        self.assertIsNone(pubmod.target_problem(d, True), 'an empty file is harmless')


class StatusConfigOverrideTests(unittest.TestCase):
    def test_override_parses_and_defaults_to_off(self):
        from cue import config
        base = {'setlist': {'source_directory': '.'}, 'audio': {'backend': 'null_sink'}}
        self.assertFalse(config.parse(dict(base, status={'file': '/run/cue/status.json'})).status.allow_non_volatile)
        self.assertTrue(config.parse(dict(base, status={'file': '/x/s.json', 'allow_non_volatile': True})).status.allow_non_volatile)
        with self.assertRaises(config.ConfigError):
            config.parse(dict(base, status={'allow_non_volatile': 'yes'}))


class PreflightIsolationTests(TempDirCase):
    """P2 (PR #8 final review): the status-specific filesystem checks run on the publisher worker, never on the
    appliance's own startup path."""

    def setUp(self):
        super().setUp()
        self.path = os.path.join(self.tmp, 'status.json')
        self.app = sc.make_app()
        self.entered, self.release = threading.Event(), threading.Event()
        self.addCleanup(self.release.set)

    def make(self, preflight, **kw):
        pub = StatusPublisher(self.app, self.path, 'test', interval=0.01, preflight=preflight, **kw)
        pub.START_WAIT = 0.2
        self.addCleanup(pub._stop.set)
        self.addCleanup(lambda: pub._thread and pub._thread.join(3))
        return pub

    def stalled(self):
        def preflight():
            self.entered.set()
            self.release.wait(10)
            return None
        return preflight

    def test_a_stalled_preflight_does_not_delay_startup_commands_or_shutdown(self):
        pub = self.make(self.stalled())
        t = time.monotonic()
        pub.start()
        self.assertTrue(self.entered.wait(2))
        self.assertLess(time.monotonic() - t, 1.5)
        self.assertTrue(self.app.execute('next').accepted, 'the appliance keeps accepting commands')
        sc.go(self.app)
        self.app.on_playback_event('started', self.app.engine.generation)
        self.assertEqual(self.app.snapshot().state, State.PLAYING)
        t = time.monotonic()
        pub.set_lifecycle('operational')
        pub.set_lifecycle('shutting_down')
        self.app.shutdown()
        pub.stop(0.3)
        self.assertLess(time.monotonic() - t, 1.5)
        self.assertTrue(self.app.player.closed)
        self.assertFalse(os.path.exists(self.path), 'nothing is published while preflight has not succeeded')

    def test_each_filesystem_check_is_individually_isolated(self):
        stalls = {'is_volatile': lambda *a, **k: (self.entered.set(), self.release.wait(10), True)[2],
                  '_foreign': lambda *a, **k: (self.entered.set(), self.release.wait(10), None)[2]}
        for name, stall in stalls.items():
            self.entered.clear()
            self.release.clear()
            with mock.patch.object(pubmod, name, stall):
                pub = self.make(lambda: pubmod.preflight(self.path, name == '_foreign'))
                t = time.monotonic()
                pub.start()
                self.assertTrue(self.entered.wait(2), name)
                self.assertLess(time.monotonic() - t, 1.5, name)
                pub.stop(0.2)
                self.release.set()
                pub._thread.join(3)

    def test_after_the_stall_ends_normal_publication_begins(self):
        pub = self.make(self.stalled())
        pub.start()
        self.assertTrue(self.entered.wait(2))
        self.assertFalse(os.path.exists(self.path))
        self.release.set()
        self.assertTrue(wait_for(lambda: os.path.exists(self.path)))
        self.assertEqual(read(self.path)['schema_version'], 1)

    def test_a_preflight_exception_disables_publication_safely_and_is_logged_once(self):
        def boom():
            raise PermissionError('denied')
        pub = self.make(boom)
        with self.assertLogs('cue', 'ERROR') as logs:
            pub.start()
            time.sleep(0.15)
        self.assertEqual(len(logs.records), 1)
        self.assertIn('PermissionError', logs.records[0].fields['reason'])
        self.assertFalse(os.path.exists(self.path))
        self.assertTrue(pub._thread.is_alive())
        pub.set_lifecycle('operational')
        pub.stop(1.0)
        self.assertFalse(os.path.exists(self.path), 'a disabled publisher never writes, not even a final snapshot')
        self.assertFalse(pub._thread.is_alive())

    def test_an_unsafe_destination_never_begins_publication(self):
        with open(self.path, 'w') as f:
            f.write('precious')
        written = []
        with mock.patch.object(StatusPublisher, '_write', lambda p, d: written.append(d)):
            pub = self.make(lambda: pubmod.preflight(self.path, True))
            with self.assertLogs('cue', 'ERROR') as logs:
                pub.start()
                time.sleep(0.15)
            pub.stop(1.0)
        self.assertEqual(written, [])
        self.assertIn('not a Cue status file', logs.records[0].fields['reason'])
        with open(self.path) as f:
            self.assertEqual(f.read(), 'precious')

    def test_a_confirmed_non_volatile_destination_is_disabled_unless_overridden(self):
        with mock.patch.object(pubmod, 'is_volatile', return_value=False):
            pub = self.make(lambda: pubmod.preflight(self.path, False))
            with self.assertLogs('cue', 'ERROR') as logs:
                pub.start()
                time.sleep(0.15)
            pub.stop(1.0)
            self.assertIn('volatile', logs.records[0].fields['reason'])
            self.assertFalse(os.path.exists(self.path))
            ok = self.make(lambda: pubmod.preflight(self.path, True))
            ok.start()
            self.assertTrue(wait_for(lambda: os.path.exists(self.path)))

    def test_successful_preflight_publishes_normally_and_unknown_volatility_only_warns(self):
        with mock.patch.object(pubmod, 'is_volatile', return_value=None):
            pub = self.make(lambda: pubmod.preflight(self.path, False))
            with self.assertLogs('cue', 'WARNING') as logs:
                pub.start()
                self.assertTrue(wait_for(lambda: os.path.exists(self.path)))
            self.assertEqual(logs.records[0].getMessage(), 'status_path_volatility_unknown')
        pub.set_lifecycle('operational')
        self.assertTrue(wait_for(lambda: read(self.path)['app']['lifecycle'] == 'operational'))
        pub.stop(1.0)
        self.assertEqual(read(self.path)['app']['lifecycle'], 'shutting_down')

    def test_main_runs_no_status_filesystem_check_itself(self):
        with open(os.path.join(ROOT, 'cue', '__main__.py'), encoding='utf-8') as f:
            src = f.read()
        for call in ('target_problem(', 'is_volatile(', '_foreign(', 'os.path.exists', 'os.stat', 'os.lstat'):
            self.assertNotIn(call, src, f'__main__ must not run {call} on the startup path')
        self.assertIn('preflight=', src)
