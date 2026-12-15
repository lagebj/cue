"""Controller alongside the M2 import pipeline (SIMULATED USB and controller): independence and regression."""
import threading
import unittest

from cue.state import State
from tests.hidrig import GO, NEXT, ControllerHarness, FakeSource, wait_for
from tests.rig import setlist
from tests.test_ingest import IngestRig


class ControllerWithImportTests(ControllerHarness, IngestRig):
    def setUp(self):
        super().setUp()
        self.source_dev = FakeSource()
        self.h = self.source_dev.plug()
        self.start_controller(self.app, self.source_dev)
        self.wait_state('ready')

    def test_import_activates_while_controller_connected_and_controller_then_plays_it(self):
        self.insert('uuid:A', setlist(1, 3))
        self.settle()
        self.assertEqual(self.app.snapshot().import_status.state, 'activated')
        self.assertEqual(self.player.plays, [])                  # neither controller nor import started audio
        self.h.tap(NEXT)
        self.assertTrue(wait_for(lambda: self.app.snapshot().position == 2))
        self.h.tap(GO)
        self.assertTrue(wait_for(lambda: len(self.player.plays) == 1))
        self.assertTrue(self.player.plays[0][1].startswith(self.cache_dir))   # plays from the local cache

    def test_failed_import_leaves_controller_and_active_setlist_working(self):
        self.insert('uuid:A', setlist(1, 3))
        self.settle()
        bad = setlist(2, 2)
        bad['01_track0.wav'] = b'BAD' + b'x' * 50
        self.provider.devices.pop('uuid:A')                      # the first stick is removed
        self.insert('uuid:B', bad)
        self.settle()
        self.assertEqual(self.app.snapshot().import_status.state, 'failed')
        self.assertEqual(self.ctl.status.state, 'ready')
        self.h.tap(NEXT)
        self.assertTrue(wait_for(lambda: self.app.snapshot().position == 2))

    def test_import_during_playback_stays_pending_and_hid_cannot_activate_it(self):
        self.insert('uuid:A', setlist(1, 3))
        self.settle()
        active = self.app.snapshot().setlist_id
        self.h.tap(GO)
        self.assertTrue(wait_for(lambda: self.app.snapshot().state == State.STARTING))
        self.app.on_playback_event('started', self.app.snapshot().session)
        self.provider.devices.pop('uuid:A')
        self.insert('uuid:C', setlist(3, 2))
        self.ingest.scan_once()
        t = threading.Thread(target=self.ingest.process)         # the import waits while playback is active
        t.start()
        self.assertTrue(wait_for(lambda: self.app.snapshot().import_status.state == 'waiting'))
        self.h.tap(NEXT)                                         # ignored: playback active
        self.app.on_playback_event('ended', self.app.snapshot().session)
        t.join(15)
        self.assertEqual(self.app.snapshot().import_status.state, 'pending')
        for _ in range(3):                                       # no button maps to ACTIVATE: stays pending
            self.h.tap(NEXT)
        self.assertTrue(wait_for(lambda: self.app.snapshot().position == 3))
        self.assertEqual(self.app.snapshot().setlist_id, active)   # ACTIVATE needs the terminal (known gap)
        self.assertEqual(self.app.snapshot().import_status.state, 'pending')


if __name__ == '__main__':
    unittest.main()
