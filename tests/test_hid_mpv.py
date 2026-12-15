"""Controller -> CueApp -> REAL mpv with null audio output (simulated input device, no audio hardware)."""
import os
import unittest

from cue.app import CueApp
from cue.config import AudioConfig
from cue.playback import MpvPlayer
from cue.setlist import Cue, Discovery
from cue.state import State
from tests.helpers import TempDirCase, make_wav, needs_media
from tests.hidrig import GO, NEXT, STOP, ControllerHarness, FakeSource, wait_for


@needs_media
class HidWithRealMpvTests(ControllerHarness, TempDirCase):
    def setUp(self):
        super().setUp()
        self.app = CueApp()
        self.player = MpvPlayer(AudioConfig('null_sink'), self.app.on_playback_event)
        self.app.attach_player(self.player)
        self.addCleanup(self.app.shutdown)
        cues = []
        for name, secs in (('01_long.wav', 2.0), ('02_next.wav', 0.5)):
            p = make_wav(os.path.join(self.tmp, name), secs)
            cues.append(Cue(name, p, None, secs))
        self.assertTrue(self.app.load_setlist(Discovery(self.tmp, tuple(cues), ())))
        self.source = FakeSource()
        self.h = self.source.plug('/dev/input/event3')
        self.start_controller(self.app, self.source)
        self.wait_state('ready')

    def until(self, state, timeout=15):
        self.assertTrue(wait_for(lambda: self.app.snapshot().state == state, timeout),
                        f'wanted {state}, got {self.app.snapshot()}')

    def test_connect_never_plays_then_go_plays_and_repeated_go_is_one_session(self):
        self.assertEqual(self.app.snapshot().state, State.READY)
        self.h.tap(GO)
        self.until(State.PLAYING)
        session = self.app.snapshot().session
        for _ in range(4):
            self.h.tap(GO)
            self.h.key(GO, 2)
        self.assertEqual(self.app.snapshot().session, session)

    def test_disconnect_mid_playback_keeps_playing_reconnect_does_not_trigger_and_set_continues(self):
        self.h.tap(GO)
        self.until(State.PLAYING)
        self.source.unplug('/dev/input/event3')
        self.wait_state('disconnected')
        self.assertEqual(self.app.snapshot().state, State.PLAYING)
        h2 = self.source.plug('/dev/input/event8')
        h2.held.add(GO)                                  # pedal still down while it reconnects
        self.wait_state('ready')
        self.until(State.READY)                          # natural completion arms the next cue...
        self.assertEqual(self.app.snapshot().position, 2)
        h2.key(GO, 2)                                    # ...held button after reconnect never starts it
        self.assertTrue(wait_for(lambda: h2.q.empty()))
        self.assertEqual(self.app.snapshot().state, State.READY)
        h2.key(GO, 0)
        h2.tap(GO)
        self.until(State.PLAYING)
        self.until(State.COMPLETE)                       # last cue completes the set, no wrap

    def test_stop_rearms_the_same_cue_and_it_can_replay(self):
        self.h.tap(GO)
        self.until(State.PLAYING)
        self.h.tap(STOP)
        self.until(State.READY)
        self.assertEqual(self.app.snapshot().position, 1)
        self.h.tap(NEXT)
        self.assertTrue(wait_for(lambda: self.app.snapshot().position == 2))
        self.h.tap(GO)
        self.until(State.PLAYING)


if __name__ == '__main__':
    unittest.main()
