import unittest
from cue.state import CueEngine, State

class StateTests(unittest.TestCase):
    def setUp(self):
        self.e = CueEngine()
        self.e.load(('01.wav', '02.wav'))

    def play(self):
        self.assertEqual(self.e.command('go'), 'play')
        self.e.event('started', self.e.generation)

    def test_boot_and_completion(self):
        self.assertEqual(self.e.state, State.READY)
        self.play()
        self.e.event('ended', self.e.generation)
        self.assertEqual((self.e.state, self.e.index), (State.READY, 1))
        self.play()
        self.e.event('ended', self.e.generation)
        self.assertEqual(self.e.state, State.COMPLETE)
        self.assertIsNone(self.e.command('go'))

    def test_stop_does_not_advance(self):
        self.play()
        self.assertEqual(self.e.command('stop'), 'stop')
        self.e.event('ended', self.e.generation)
        self.e.event('stopped', self.e.generation)
        self.assertEqual((self.e.state, self.e.index), (State.READY, 0))

    def test_ignore_while_playing(self):
        self.play()
        for command in ('go', 'next', 'previous'):
            self.assertIsNone(self.e.command(command))
        self.assertFalse(self.e.load(('new.wav',)))
        self.assertEqual(self.e.index, 0)

    def test_error_no_advance(self):
        self.play()
        self.e.event('error', self.e.generation)
        self.assertEqual((self.e.state, self.e.index), (State.ERROR, 0))
        self.assertIsNone(self.e.command('go'))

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

if __name__ == '__main__':
    unittest.main()
