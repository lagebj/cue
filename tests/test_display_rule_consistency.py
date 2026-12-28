"""A hub or extension cable adds a hop to the display's port chain (observed 2026-12-28: `1.1` became `1.1.3` behind a 10 m hub-based
extension). The adapter config and the udev rule must both follow the port: the rule is generated from the configuration, and
`--check-rule` reports an installed rule that no longer matches it. Pure tests; the installed rule is a temporary file."""
import contextlib
import fnmatch
import io
import os
import tempfile
import unittest

from cue.display import __main__ as m
from tests.test_display_stable_port import PID, VID, cfg

OLD = 'pci-0000:00:1a.0-usb-0:1.1'
HUB = 'pci-0000:00:1a.0-usb-0:1.1.3'


class HubHopRule(unittest.TestCase):
    def lines(self, port):
        return [l for l in m.udev_rule(cfg(port)).splitlines() if l and not l.startswith('#')]

    def test_a_port_behind_a_hub_generates_the_deeper_chain_for_every_rule(self):
        lines = self.lines(HUB)
        self.assertEqual(len(lines), 3)
        for l in lines:
            self.assertIn('KERNEL=="[0-9]*-1.1.3"', l)
            self.assertIn('DEVPATH=="*/0000:00:1a.0/usb*"', l)

    def test_the_hub_rule_selects_the_deeper_port_and_not_the_hub_port_itself(self):
        kern = self.lines(HUB)[0].split('KERNEL=="')[1].split('"')[0]
        self.assertTrue(fnmatch.fnmatchcase('2-1.1.3', kern))
        self.assertFalse(fnmatch.fnmatchcase('2-1.1', kern))
        self.assertFalse(fnmatch.fnmatchcase('2-1.1.4', kern))


class CheckRule(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = os.path.join(self.dir.name, '71-cue-display.rules')

    def run_check(self, port):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = m._check_rule(cfg(port), self.path)
        return rc, out.getvalue()

    def install(self, port, extra=''):
        with open(self.path, 'w') as f:
            f.write(m.udev_rule(cfg(port)) + '\n' + extra)

    def test_the_rule_generated_for_the_configuration_matches(self):
        self.install(HUB)
        self.assertEqual(self.run_check(HUB)[0], m.RULE_OK)

    def test_the_review_reproduction_the_port_changed_but_the_rule_did_not(self):
        self.install(OLD)
        rc, text = self.run_check(HUB)
        self.assertEqual(rc, m.RULE_DIFFERS)
        self.assertIn('rerun the display installer', text)

    def test_comments_and_blank_lines_are_ignored(self):
        self.install(HUB, extra='\n# a note\n')
        self.assertEqual(self.run_check(HUB)[0], m.RULE_OK)

    def test_an_added_line_is_a_difference(self):
        self.install(HUB, extra='SUBSYSTEM=="usb", MODE="0666"\n')
        self.assertEqual(self.run_check(HUB)[0], m.RULE_DIFFERS)

    def test_a_missing_or_unreadable_rule_is_reported_not_raised(self):
        self.assertEqual(self.run_check(HUB)[0], m.RULE_UNREADABLE)
        with open(self.path, 'wb') as f:
            f.write(b'\xff\xfe')
        self.assertEqual(self.run_check(HUB)[0], m.RULE_UNREADABLE)

    def test_it_reads_only(self):
        self.install(OLD)
        before = open(self.path).read()
        self.run_check(HUB)
        self.assertEqual(open(self.path).read(), before)

    def test_the_command_line_mode_exists(self):
        cfgfile = os.path.join(self.dir.name, 'display.yaml')
        with open(cfgfile, 'w') as f:
            f.write(f'display:\n  vendor_id: "{VID:04x}"\n  product_id: "{PID:04x}"\n  usb_port: "{HUB}"\n')
        self.install(HUB)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(m.main(['--config', cfgfile, '--check-rule', '--rule-file', self.path]), 0)
            self.install(OLD)
            self.assertEqual(m.main(['--config', cfgfile, '--check-rule', '--rule-file', self.path]), 20)


if __name__ == '__main__':
    unittest.main()
