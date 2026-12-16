import unittest
from cue.state import CueEngine, State


class StateTests(unittest.TestCase):
    def setUp(self):
        self.e = CueEngine()
        self.e.load(('01.wav', '02.wav'))

    def play(self):
        self.assertEqual(self.e.command('go'), 'play')
        self.e.event('started', self.e.generation)

    def test_initial_state_is_empty_and_ignores_everything(self):
        e = CueEngine()
        self.assertEqual(e.state, State.EMPTY)
        for c in ('go', 'stop', 'next', 'previous', 'reset'):
            self.assertIsNone(e.command(c))
        self.assertEqual(e.state, State.EMPTY)

    def test_load_arms_without_playing(self):
        self.assertEqual(self.e.state, State.READY)
        self.assertIsNone(self.e.session)

    def test_boot_and_completion(self):
        self.play()
        self.e.event('ended', self.e.generation)
        self.assertEqual((self.e.state, self.e.index), (State.READY, 1))
        self.play()
        self.e.event('ended', self.e.generation)
        self.assertEqual(self.e.state, State.COMPLETE)
        self.assertIsNone(self.e.command('go'))
        self.assertEqual(self.e.index, 1)  # no wrap

    def test_stop_does_not_advance(self):
        self.play()
        self.assertEqual(self.e.command('stop'), 'stop')
        self.e.event('ended', self.e.generation)
        self.e.event('stopped', self.e.generation)
        self.assertEqual((self.e.state, self.e.index), (State.READY, 0))

    def test_stop_during_starting_rearms_once_confirmed(self):
        self.assertEqual(self.e.command('go'), 'play')
        self.assertEqual(self.e.command('stop'), 'stop')
        self.assertEqual(self.e.state, State.STOPPING)
        self.e.event('started', self.e.generation)  # late start is ignored
        self.assertEqual(self.e.state, State.STOPPING)
        self.e.event('stopped', self.e.generation)
        self.assertEqual((self.e.state, self.e.index), (State.READY, 0))

    def test_ignored_in_every_transitional_state(self):
        self.assertEqual(self.e.command('go'), 'play')
        for phase in ('starting', 'playing', 'stopping'):
            if phase == 'playing':
                self.e.event('started', self.e.generation)
            if phase == 'stopping':
                self.e.command('stop')
            self.assertEqual(self.e.state.value, phase)
            for c in ('go', 'next', 'previous', 'reset'):
                self.assertIsNone(self.e.command(c))
                self.assertEqual((self.e.state.value, self.e.index), (phase, 0))
            if phase == 'stopping':
                self.assertIsNone(self.e.command('stop'))  # repeated STOP: no second intent

    def test_load_refused_during_playback(self):
        self.play()
        self.assertFalse(self.e.load(('new.wav',)))
        self.assertEqual((self.e.cues, self.e.index), (('01.wav', '02.wav'), 0))

    def test_error_no_advance_and_no_implicit_retry(self):
        self.play()
        self.e.event('error', self.e.generation, 'boom')
        self.assertEqual((self.e.state, self.e.index, self.e.error), (State.ERROR, 0, 'boom'))
        self.assertIsNone(self.e.command('go'))
        self.assertEqual(self.e.state, State.ERROR)

    def test_error_during_starting_and_stopping(self):
        self.e.command('go')
        self.e.event('error', self.e.generation, 'x')
        self.assertEqual(self.e.state, State.ERROR)
        self.e.command('stop')
        self.e.command('go')
        self.e.command('stop')
        self.e.event('error', self.e.generation, 'y')
        self.assertEqual((self.e.state, self.e.index), (State.ERROR, 0))

    def test_recovery_from_error(self):
        for recover, index in (('stop', 0), ('reset', 0), ('next', 1)):
            e = CueEngine()
            e.load(('a', 'b'))
            e.command('go')
            e.event('error', e.generation, 'x')
            e.command(recover)
            self.assertEqual((e.state, e.index, e.error), (State.READY, index, None), recover)

    def test_reset_from_complete_and_idle(self):
        self.e.command('next')
        self.assertIsNone(self.e.command('reset'))
        self.assertEqual((self.e.state, self.e.index), (State.READY, 0))
        self.e.command('next')
        self.play()
        self.e.event('ended', self.e.generation)
        self.assertEqual(self.e.state, State.COMPLETE)
        for c in ('go', 'next', 'stop'):
            self.assertIsNone(self.e.command(c))
            self.assertEqual(self.e.state, State.COMPLETE)
        self.e.command('reset')
        self.assertEqual((self.e.state, self.e.index), (State.READY, 0))

    def test_unexpected_termination_is_not_completion(self):
        self.play()
        self.e.event('error', self.e.generation, 'mpv died')
        self.assertEqual((self.e.state, self.e.index), (State.ERROR, 0))

    def test_duplicate_events_ignored(self):
        self.play()
        self.assertFalse(self.e.event('started', self.e.generation))
        self.assertTrue(self.e.event('ended', self.e.generation))
        self.assertFalse(self.e.event('ended', self.e.generation))
        self.assertEqual((self.e.state, self.e.index), (State.READY, 1))

    def test_stale_event(self):
        self.play()
        old = self.e.generation
        self.e.command('stop')
        self.e.event('stopped', old)
        self.play()
        self.e.event('ended', old)
        self.assertEqual(self.e.state, State.PLAYING)

    def test_bounds_and_invalid_load(self):
        self.e.command('previous')
        self.assertEqual(self.e.index, 0)
        self.e.command('next')
        self.e.command('next')
        self.assertEqual(self.e.index, 1)
        self.assertFalse(self.e.load(()))
        self.assertEqual(self.e.index, 1)

    def test_single_cue_set_completes(self):
        e = CueEngine()
        e.load(('only.wav',))
        e.command('go')
        e.event('started', e.generation)
        e.event('ended', e.generation)
        self.assertEqual(e.state, State.COMPLETE)



class RehearsalNavigationTests(unittest.TestCase):
    """Rehearsal contract: free, non-wrapping, never-playing navigation (docs/REQUIREMENTS.md)."""

    def make(self, n=5):
        e = CueEngine()
        e.load(tuple(f'{i}.wav' for i in range(n)))
        return e

    def play_to_end(self, e):
        self.assertEqual(e.command('go'), 'play')
        e.event('started', e.generation)
        e.event('ended', e.generation)

    def test_navigation_moves_freely_one_step_and_never_plays_or_wraps(self):
        e = self.make()
        self.assertIsNone(e.command('previous'))
        self.assertEqual(e.index, 0)                                   # no wrap below the first cue
        path = ['next', 'next', 'next', 'previous', 'next', 'next', 'next', 'next', 'previous']
        seen = []
        for c in path:
            self.assertIsNone(e.command(c))                            # never an intent: nothing plays
            self.assertEqual(e.state, State.READY)
            seen.append(e.index)
        self.assertEqual(seen, [1, 2, 3, 2, 3, 4, 4, 4, 3])            # clamps at the last cue, no wrap

    def test_repeat_one_cue_with_stop_or_previous_then_go(self):
        e = self.make()
        e.command('next')
        for _ in range(3):                                             # rehearse cue 2 repeatedly
            self.assertEqual(e.command('go'), 'play')
            e.event('started', e.generation)
            self.assertEqual(e.command('stop'), 'stop')
            e.event('stopped', e.generation)
            self.assertEqual((e.state, e.index), (State.READY, 1))
        self.play_to_end(e)                                            # natural end arms the next cue
        self.assertEqual((e.state, e.index), (State.READY, 2))
        e.command('previous')
        self.assertEqual(e.index, 1)                                   # replay the cue that just ended

    def test_repeat_a_sequence_of_cues(self):
        e = self.make()
        for _ in range(3):
            e.command('reset')
            e.command('next')                                          # song = cues 2..4
            for expected_next in (2, 3):
                self.play_to_end(e)
                self.assertEqual((e.state, e.index), (State.READY, expected_next))
            e.command('previous'); e.command('previous')               # back to the song start
            self.assertEqual(e.index, 1)

    def test_reset_from_any_idle_cue_and_from_error(self):
        for pos in range(5):
            e = self.make()
            for _ in range(pos):
                e.command('next')
            self.assertIsNone(e.command('reset'))
            self.assertEqual((e.state, e.index), (State.READY, 0))
        e = self.make(); e.command('next'); e.command('go'); e.event('error', e.generation, 'x')
        e.command('reset')
        self.assertEqual((e.state, e.index, e.error), (State.READY, 0, None))

    def test_complete_state_navigation(self):
        e = self.make(2)
        e.command('next')
        self.play_to_end(e)
        self.assertEqual(e.state, State.COMPLETE)
        for c in ('go', 'next', 'stop'):
            self.assertIsNone(e.command(c))
            self.assertEqual((e.state, e.index), (State.COMPLETE, 1))  # no restart, no wrap
        self.assertIsNone(e.command('previous'))                       # PREVIOUS arms the FINAL cue
        self.assertEqual((e.state, e.index), (State.READY, 1))
        self.assertEqual(e.command('go'), 'play')                      # ...and it can be replayed
        e.event('started', e.generation); e.event('ended', e.generation)
        self.assertEqual(e.state, State.COMPLETE)
        e.command('reset')
        self.assertEqual((e.state, e.index), (State.READY, 0))

    def test_navigation_cannot_interrupt_active_or_transitional_playback(self):
        e = self.make()
        e.command('next')
        e.command('go')
        for stage in ('starting', 'playing', 'stopping'):
            if stage == 'playing':
                e.event('started', e.generation)
            if stage == 'stopping':
                self.assertEqual(e.command('stop'), 'stop')
            before = (e.state, e.index)
            for c in ('next', 'previous', 'reset', 'go'):
                self.assertIsNone(e.command(c))
            self.assertEqual((e.state, e.index), before)


if __name__ == '__main__':
    unittest.main()
