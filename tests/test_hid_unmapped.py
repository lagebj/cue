"""An unmapped key press is visible in the journal at INFO, so "no events" differs from "wrong key" (SIMULATED)."""
import unittest

from tests.hidrig import GO, wait_for
from tests.test_hid import Base

UNMAPPED = 57  # KEY_SPACE: present on the fake device, not mapped


class UnmappedKey(Base):
    def test_unmapped_press_is_logged_once_and_issues_nothing(self):
        h = self.source.plug()
        self.start_controller(self.app, self.source)
        self.wait_state('ready')
        with self.assertLogs('cue', 'INFO') as cm:
            h.key(UNMAPPED, 1)
            h.key(UNMAPPED, 2)   # auto-repeat is not logged again
            h.key(UNMAPPED, 0)   # releases are not logged
            h.tap(GO)            # barrier: processed after the unmapped events
            self.assertTrue(wait_for(lambda: self.commands_seen() == 1))
        lines = [r.getMessage() for r in cm.records]
        unmapped = [m for m in lines if m == 'controller_key_unmapped']
        self.assertEqual(len(unmapped), 1, lines)
        rec = next(r for r in cm.records if r.getMessage() == 'controller_key_unmapped')
        self.assertEqual(rec.fields['code'], UNMAPPED)
        self.assertEqual(self.commands_seen(), 1)

    def test_mapped_press_is_not_logged_as_unmapped(self):
        h = self.source.plug()
        self.start_controller(self.app, self.source)
        self.wait_state('ready')
        with self.assertLogs('cue', 'INFO') as cm:
            h.tap(GO)
            self.assertTrue(wait_for(lambda: self.commands_seen() == 1))
        self.assertNotIn('controller_key_unmapped', [r.getMessage() for r in cm.records])


if __name__ == '__main__':
    unittest.main()
