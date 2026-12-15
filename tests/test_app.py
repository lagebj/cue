"""Application-layer behaviour with a SIMULATED player (no mpv)."""
import threading
import unittest

from cue.app import CueApp
from cue.setlist import Cue, Discovery
from cue.state import State
from tests.helpers import FakePlayer


def setlist(*names, durations=None):
    cues = tuple(Cue(n, '/src/' + n, None, (durations or {}).get(n)) for n in names)
    return Discovery('/src', cues, ('dup warning',))


class AppTests(unittest.TestCase):
    def make(self, *names, **kw):
        self.player = FakePlayer(**kw)
        self.app = CueApp(self.player)
        if names:
            self.assertTrue(self.app.load_setlist(setlist(*names)))
        return self.app

    def go_playing(self):
        self.assertTrue(self.app.execute('go').accepted)
        self.app.on_playback_event('started', self.app.snapshot().session)
        return self.app.snapshot().session

    def test_loading_never_plays(self):
        self.make('a.wav', 'b.wav')
        self.assertEqual(self.player.plays, [])
        self.assertEqual(self.app.snapshot().state, State.READY)

    def test_empty_app_snapshot(self):
        s = self.make().snapshot()
        self.assertEqual((s.state, s.position, s.total, s.filename), (State.EMPTY, None, 0, None))
        self.assertFalse(self.app.execute('go').accepted)
        self.assertEqual(self.player.plays, [])

    def test_go_plays_only_armed_cue_once(self):
        self.make('a.wav', 'b.wav')
        self.assertTrue(self.app.execute('go').accepted)
        self.assertFalse(self.app.execute('go').accepted)
        self.assertEqual(len(self.player.plays), 1)
        self.assertEqual(self.player.plays[0][1], '/src/a.wav')

    def test_snapshot_fields(self):
        self.make('a.wav', 'b.wav')
        self.app.load_setlist(setlist('a.wav', 'b.wav', durations={'a.wav': 2.0}))
        s = self.app.snapshot()
        self.assertEqual((s.position, s.total, s.filename, s.next_filename, s.duration, s.source, s.warnings),
                         (1, 2, 'a.wav', 'b.wav', 2.0, '/src', ('dup warning',)))
        sess = self.go_playing()
        s = self.app.snapshot()
        self.assertEqual((s.state, s.session), (State.PLAYING, sess))
        self.assertIsNotNone(s.progress)

    def test_natural_completion_arms_next_then_complete(self):
        self.make('a.wav', 'b.wav')
        self.app.on_playback_event('ended', self.go_playing())
        s = self.app.snapshot()
        self.assertEqual((s.state, s.filename), (State.READY, 'b.wav'))
        self.assertEqual(len(self.player.plays), 1)  # arming never plays
        self.app.on_playback_event('ended', self.go_playing())
        self.assertEqual(self.app.snapshot().state, State.COMPLETE)

    def test_stop_calls_player_and_rearms_after_confirmation(self):
        self.make('a.wav', 'b.wav')
        sess = self.go_playing()
        self.assertTrue(self.app.execute('stop').accepted)
        self.assertEqual(self.player.stops, [sess])
        self.assertEqual(self.app.snapshot().state, State.STOPPING)
        self.app.on_playback_event('stopped', sess)
        s = self.app.snapshot()
        self.assertEqual((s.state, s.filename), (State.READY, 'a.wav'))

    def test_commands_ignored_while_active(self):
        self.make('a.wav', 'b.wav')
        self.go_playing()
        for c in ('go', 'next', 'previous', 'reset'):
            self.assertFalse(self.app.execute(c).accepted)
        self.assertEqual(self.app.snapshot().filename, 'a.wav')

    def test_unknown_command(self):
        self.assertFalse(self.make('a.wav').execute('explode').accepted)

    def test_player_start_failure_is_error_without_advance(self):
        self.make('a.wav', 'b.wav', fail_play=RuntimeError('no mpv'))
        self.app.execute('go')
        s = self.app.snapshot()
        self.assertEqual((s.state, s.filename), (State.ERROR, 'a.wav'))
        self.assertIn('no mpv', s.error)
        self.assertFalse(self.app.execute('go').accepted)
        self.assertEqual(self.player.plays, [])

    def test_playback_failure_and_recovery_requires_operator(self):
        self.make('a.wav', 'b.wav')
        self.app.on_playback_event('error', self.go_playing(), 'device lost')
        s = self.app.snapshot()
        self.assertEqual((s.state, s.filename, s.error), (State.ERROR, 'a.wav', 'device lost'))
        self.assertEqual(len(self.player.plays), 1)  # no automatic retry
        self.app.execute('stop')
        self.assertEqual(self.app.snapshot().state, State.READY)

    def test_stale_and_duplicate_events_cannot_touch_newer_session(self):
        self.make('a.wav', 'b.wav', 'c.wav')
        first = self.go_playing()
        self.app.execute('stop')
        self.app.on_playback_event('stopped', first)
        second = self.go_playing()
        self.assertNotEqual(first, second)
        for ev in ('ended', 'stopped', 'error', 'started'):
            self.app.on_playback_event(ev, first, 'late')
        s = self.app.snapshot()
        self.assertEqual((s.state, s.session, s.filename), (State.PLAYING, second, 'a.wav'))
        self.app.on_playback_event('ended', second)
        self.app.on_playback_event('ended', second)  # duplicate
        self.assertEqual(self.app.snapshot().filename, 'b.wav')

    def test_reload_refused_during_playback_and_empty_never_activates(self):
        self.make('a.wav', 'b.wav')
        self.assertFalse(self.app.load_setlist(setlist()))
        self.go_playing()
        self.assertFalse(self.app.load_setlist(setlist('z.wav')))
        self.assertEqual(self.app.snapshot().total, 2)

    def test_listener_receives_changes_and_failure_is_contained(self):
        self.make('a.wav', 'b.wav')
        seen = []
        self.app.subscribe(lambda s: 1 / 0)
        self.app.subscribe(lambda s: seen.append(s.state))
        self.app.execute('next')
        self.assertEqual(seen, [State.READY])

    def test_shutdown_closes_player_and_is_idempotent(self):
        self.make('a.wav')
        self.go_playing()
        self.app.shutdown()
        self.app.shutdown()
        self.assertTrue(self.player.closed)
        self.assertFalse(self.app.execute('go').accepted)

    def test_concurrent_commands_and_events_keep_state_consistent(self):
        self.make(*[f'{i:02}.wav' for i in range(20)])
        errors = []

        def operator():
            for _ in range(300):
                for c in ('go', 'next', 'previous', 'stop', 'reset'):
                    self.app.execute(c)

        def adapter():
            for _ in range(300):
                s = self.app.snapshot()
                for ev in ('started', 'ended', 'stopped'):
                    self.app.on_playback_event(ev, s.session or 0)

        threads = [threading.Thread(target=f) for f in (operator, operator, adapter, adapter)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        s = self.app.snapshot()
        self.assertIn(s.state, set(State))
        self.assertTrue(1 <= s.position <= 20)
        # never more than one concurrent session: every play used a distinct, increasing session
        sessions = [p[0] for p in self.player.plays]
        self.assertEqual(sessions, sorted(set(sessions)))


if __name__ == '__main__':
    unittest.main()
