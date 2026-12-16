"""M3 controller configuration, terminal status, and the real CLI with a controller configured but absent."""
import io
import os
import re
import subprocess
import sys
import unittest

from cue import config
from cue.app import CueApp
from cue.config import ConfigError
from cue.status import ControllerStatus
from cue.terminal import Terminal, format_status
from tests.helpers import FakePlayer, TempDirCase

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

BASE = 'setlist:\n  source_directory: d\naudio:\n  backend: null_sink\n'
GOOD = '''controller:
  enabled: true
  backend: evdev
  device:
    vendor_id: "04b3"
    product_id: "0x310A"
  mappings:
    KEY_A: GO
    KEY_B: stop
    46: PREVIOUS
    BTN_LEFT: NEXT
  reconnect_interval_seconds: 2
'''


class ControllerConfigTests(TempDirCase):
    def load(self, text):
        os.makedirs(os.path.join(self.tmp, 'd'), exist_ok=True)
        p = os.path.join(self.tmp, 'c.yaml')
        with open(p, 'w') as f:
            f.write(BASE + text)
        return config.load(p)

    def problems(self, text):
        with self.assertRaises(ConfigError) as cm:
            self.load(text)
        return ' | '.join(cm.exception.problems)

    def test_absent_section_keeps_m1_m2_configs_valid(self):
        self.assertIsNone(self.load('').controller)

    def test_valid_configuration_resolves_codes_and_commands(self):
        c = self.load(GOOD).controller
        self.assertEqual((c.enabled, c.exclusive, c.reconnect_interval), (True, True, 2.0))
        self.assertEqual((c.device.vendor_id, c.device.product_id), (0x04b3, 0x310a))
        self.assertEqual([(m.code, m.command) for m in c.mappings],
                         [(30, 'go'), (48, 'stop'), (46, 'previous'), (272, 'next')])

    def test_disabled_needs_no_device(self):
        c = self.load('controller:\n  enabled: false\n').controller
        self.assertFalse(c.enabled)

    def test_enabled_is_explicit(self):
        self.assertIn('"controller.enabled" is required', self.problems('controller: {}\n'))

    def test_enabled_requires_device_and_mappings(self):
        p = self.problems('controller:\n  enabled: true\n')
        self.assertIn('controller.device', p)
        self.assertIn('controller.mappings', p)

    def test_device_ids_must_be_quoted_hex(self):
        for bad in ('1234', '"zz"', '"12345"', '""', 'null'):
            p = self.problems(f'controller:\n  enabled: true\n  device: {{vendor_id: {bad}, product_id: "0001"}}\n'
                              '  mappings: {KEY_A: GO}\n')
            self.assertIn('vendor_id', p, bad)

    def test_commands_are_restricted_to_the_hid_allowlist(self):
        for cmd in ('QUIT', 'RELOAD', 'ACTIVATE', 'rm -rf /', 'GO; STOP', '1'):
            p = self.problems(GOOD.replace('KEY_A: GO', f'KEY_A: {cmd!r}'))
            self.assertIn('not allowed', p, cmd)

    def test_mapping_keys_are_validated_and_duplicates_rejected(self):
        self.assertIn('not a Linux key', self.problems(GOOD.replace('KEY_A', 'KEY_NOPE_X')))
        self.assertIn('not a Linux key', self.problems(GOOD.replace('KEY_A', 'go')))
        self.assertIn('outside', self.problems(GOOD.replace('46:', '5000:')))
        self.assertIn('duplicates', self.problems(GOOD.replace('46: PREVIOUS', '46: PREVIOUS\n    KEY_C: NEXT')))
        self.assertIn('duplicates', self.problems(GOOD.replace('BTN_LEFT', '48')))

    def test_unknown_properties_backend_and_bounds_rejected(self):
        self.assertIn('unknown property "controller.shell"', self.problems(GOOD + '  shell: x\n'))
        self.assertIn('unknown property "controller.device.path"', self.problems(GOOD.replace('"04b3"\n', '"04b3"\n    path: /dev/input/event3\n')))
        self.assertIn('backend', self.problems(GOOD.replace('evdev', 'hidraw')))
        for bad in ('0', '0.01', '31', '"1"'):
            self.assertIn('reconnect_interval', self.problems(GOOD.replace('seconds: 2', f'seconds: {bad}')))

    def test_reset_is_allowed_as_a_dedicated_button_and_as_a_long_press(self):
        c = self.load(GOOD.replace('BTN_LEFT: NEXT', 'BTN_LEFT: RESET')).controller
        self.assertEqual(c.mappings[-1][:2], (272, 'reset'))
        g = self.load(GOOD.replace('46: PREVIOUS', '46: {short: PREVIOUS, long: RESET}') + '  long_press_seconds: 1.5\n')
        m = [m for m in g.controller.mappings if m.code == 46][0]
        self.assertEqual((m.command, m.long_command, g.controller.long_press), ('previous', 'reset', 1.5))
        self.assertIsNone([m for m in g.controller.mappings if m.code == 30][0].long_command)

    def test_long_press_is_navigation_only_and_validated(self):
        def gest(body):
            return GOOD.replace('46: PREVIOUS', f'46: {body}')
        for bad in ('{short: GO, long: RESET}', '{short: PREVIOUS, long: STOP}', '{short: PREVIOUS, long: PREVIOUS}',
                    '{short: PREVIOUS}', '{short: PREVIOUS, long: RESET, extra: 1}', '{short: PREVIOUS, long: QUIT}'):
            self.assertTrue(self.problems(gest(bad)), bad)
        for bad in ('0.1', '11', '"2"', 'true'):
            self.assertIn('long_press_seconds', self.problems(GOOD + f'  long_press_seconds: {bad}\n'))

    def test_default_exclusive_and_interval(self):
        c = self.load(GOOD.replace('  reconnect_interval_seconds: 2\n', '')).controller
        self.assertEqual((c.exclusive, c.reconnect_interval), (True, 1.0))
        self.assertFalse(self.load(GOOD + '  exclusive: false\n').controller.exclusive)

    def test_example_configs_load(self):
        with open(os.path.join(ROOT, 'examples', 'controller.yaml')) as f:
            text = f.read()
        c = self.load(re.sub(r'(?m)^  # ', '  ', text).replace('enabled: false', 'enabled: true')).controller
        self.assertEqual(len(c.mappings), 4)
        self.assertFalse(self.load(text).controller.enabled)   # shipped example is safe: disabled


class TerminalControllerTests(unittest.TestCase):
    def test_status_shows_controller_independently_of_playback(self):
        app = CueApp(FakePlayer())
        self.assertNotIn('controller', format_status(app.snapshot()))   # not configured: nothing shown
        app.set_controller_status(ControllerStatus('permission_denied', 'no permission', '1234:5678'))
        text = format_status(app.snapshot())
        self.assertIn('[EMPTY]', text)
        self.assertIn('controller: permission_denied (configured 1234:5678): no permission', text)

    def test_terminal_announces_controller_changes(self):
        app, out = CueApp(FakePlayer()), io.StringIO()
        t = Terminal(app, stdin=io.StringIO(''), stdout=out)
        app.subscribe(t.on_change)
        app.set_controller_status(ControllerStatus('searching', identity='1234:5678'))
        app.set_controller_status(ControllerStatus('ready', device='"Pedal" 1234:5678', identity='1234:5678'))
        app.set_controller_status(ControllerStatus('ready', device='"Pedal" 1234:5678', identity='1234:5678',
                                                   last_command='GO', last_accepted=True))
        lines = [l for l in out.getvalue().splitlines() if 'controller:' in l]
        self.assertEqual(len(lines), 2)   # last-command updates are not announced


class CliControllerTests(TempDirCase):
    def test_enabled_but_absent_controller_does_not_block_startup_or_the_terminal(self):
        os.makedirs(os.path.join(self.tmp, 'd'))
        cfg = os.path.join(self.tmp, 'c.yaml')
        with open(cfg, 'w') as f:
            f.write(BASE + GOOD)
        r = subprocess.run([sys.executable, '-m', 'cue', '--config', cfg], input='status\nquit\n', cwd=ROOT,
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('controller: searching (configured 04b3:310a)', r.stdout)
        self.assertEqual(r.stderr.count('controller_searching'), 1)   # logged on change, not every poll
        self.assertIn('controller_stopped', r.stderr)
        self.assertNotIn('Traceback', r.stderr)

    def test_invalid_controller_configuration_exits_2(self):
        cfg = os.path.join(self.tmp, 'c.yaml')
        os.makedirs(os.path.join(self.tmp, 'd'))
        with open(cfg, 'w') as f:
            f.write(BASE + GOOD.replace('GO', 'QUIT'))
        r = subprocess.run([sys.executable, '-m', 'cue', '--config', cfg], input='quit\n', cwd=ROOT,
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 2)
        self.assertIn('not allowed', r.stderr)


if __name__ == '__main__':
    unittest.main()


class DiagnosticTests(unittest.TestCase):
    def test_list_prints_ids_and_never_needs_an_application(self):
        from cue import hid_diag
        from cue.hid import DeviceInfo

        class Src:
            def candidates(self):
                return [DeviceInfo('/dev/input/event5', 'Test Pedal', 0x04b3, 0x3108, 'usb-1/input0', 'S9')]
        out = io.StringIO()
        self.assertEqual(hid_diag.list_devices(out, Src()), 0)
        text = out.getvalue()
        self.assertIn('vendor_id: "04b3"', text)
        self.assertIn('product_id: "3108"', text)
        self.assertIn('/dev/input/event5', text)

    def test_watch_reports_unreadable_device_without_traceback(self):
        from cue import hid_diag

        def deny(path):
            raise PermissionError(13, 'Permission denied')
        self.assertEqual(hid_diag.watch('/dev/input/event5', False, io.StringIO(), factory=deny), 1)
