"""V2 controller milestone: the deployed runtime does not depend on, import or know the controller protocol.

Complements tests/test_v1_isolation.py (which stays untouched). Structural checks over the real source tree.
"""
import ast
import os
import unittest

import cue
from cue.app import CueApp
from cue.modes import Mode, ModeState
from tests.test_v1_isolation import PKG, imports, modules

CONTROLLER = os.path.join(PKG, 'controller')


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()

STDLIB = {'dataclasses', 'enum', 're', 'math', 'json', 'hashlib', 'hmac', 'secrets', 'threading', 'time', 'types',
          'typing', 'collections', 'os', 'logging', 'unicodedata', 'yaml', 'errno'}


class IsolationTests(unittest.TestCase):
    def test_no_runtime_module_imports_the_controller_package(self):
        offenders = []
        for p in modules(PKG):
            if p.startswith(CONTROLLER):
                continue
            if any(n == 'cue.controller' or n.startswith('cue.controller.') for n in imports(p)):
                offenders.append(os.path.relpath(p, PKG))
        self.assertEqual(offenders, [])

    def test_the_controller_package_uses_only_the_standard_library_yaml_and_the_application_contracts(self):
        allowed = {'cue.app', 'cue.state', 'cue.config', 'cue.logs', 'cue.presentation', 'cue.storage'}   # cue.storage: pure V4.1 policy
        for p in modules(CONTROLLER):
            for n in imports(p):
                top = n.split('.')[0]
                if top == 'cue':
                    self.assertTrue(n.startswith('cue.controller') or n == 'cue' or any(
                        n == a or n.startswith(a + '.') for a in allowed), (os.path.basename(p), n))
                else:
                    self.assertIn(top, STDLIB, (os.path.basename(p), n))

    def test_the_controller_package_never_imports_the_mode_mechanism(self):
        for p in modules(CONTROLLER):
            self.assertFalse(any(n == 'cue.modes' or n.startswith('cue.modes.') for n in imports(p)), p)

    def test_the_controller_package_opens_no_socket_process_device_or_network(self):
        banned = ('socket', 'subprocess', 'http', 'urllib', 'asyncio', 'multiprocessing', 'ctypes', 'evdev', 'usb',
                  'ssl', 'selectors', 'shutil', 'pathlib', 'tempfile')
        for p in modules(CONTROLLER):
            for n in imports(p):
                self.assertNotIn(n.split('.')[0], banned, (os.path.basename(p), n))
            tree = ast.parse(read(p))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                    self.assertNotIn(node.func.id, ('eval', 'exec', 'compile', '__import__'), os.path.basename(p))
                if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == 'os':
                    self.assertNotIn(node.attr, ('system', 'popen', 'execv', 'execvp', 'spawnl', 'fork', 'kill'),
                                     os.path.basename(p))

    def test_the_controller_package_names_no_installed_configuration_location_or_device(self):
        for p in modules(CONTROLLER):
            text = read(p)
            for needle in ('/etc/', '/var/lib', '/run/cue', 'systemctl', 'sudo', 'ssh ', 'adb ', '/dev/', 'OPTIPLEX'):
                self.assertFalse(needle in text, (os.path.basename(p), needle))

    def test_the_package_starts_no_thread_or_worker_of_its_own(self):
        for p in modules(CONTROLLER):
            text = read(p)
            self.assertFalse('Thread(' in text, os.path.basename(p))
            self.assertFalse('Timer(' in text, os.path.basename(p))

    def test_the_deployed_runtime_does_not_mention_the_protocol(self):
        for name in ('playback.py', 'setlist.py', 'state.py', 'hid.py', 'ingest.py', 'importer.py', 'cache.py',
                     'config.py', 'publisher.py', 'status.py', 'presentation.py', 'status_view.py', 'terminal.py',
                     'modes.py', '__main__.py'):
            text = read(os.path.join(PKG, name))
            for word in ('ControllerCore', 'ConfigService', 'cue.controller', 'CapabilityProvider'):
                self.assertFalse(word in text, (name, word))
        for sub in ('display',):
            for p in modules(os.path.join(PKG, sub)):
                text = read(p)
                self.assertFalse('cue.controller' in text, p)

    def test_the_two_additions_to_the_application_boundary_leave_the_deployed_defaults_unchanged(self):
        app = CueApp()
        self.assertEqual((app.mode, app._modes.enabled, app.control_epoch), (Mode.PERFORMANCE, (Mode.PERFORMANCE,), 0))
        self.assertFalse(app.request_mode(Mode.CREATIVE).accepted)
        self.assertEqual(app.request_mode(Mode.CREATIVE).message, 'MODE_NOT_ENABLED')
        injected = CueApp(modes=ModeState(enabled=(Mode.PERFORMANCE, Mode.MANAGEMENT)))
        self.assertTrue(injected.request_mode(Mode.MANAGEMENT).accepted)
        self.assertEqual(app.atomically(lambda: 41 + 1), 42)

    def test_the_deployed_entry_point_builds_the_application_without_a_controller_or_extra_modes(self):
        text = read(os.path.join(PKG, '__main__.py'))
        self.assertIn('CueApp(', text)
        self.assertFalse('modes=' in text)

    def test_the_hid_mapping_and_physical_vocabulary_are_untouched(self):
        from cue import config
        self.assertEqual(config.HID_COMMANDS, ('go', 'stop', 'next', 'previous', 'reset'))
        self.assertEqual(config.NAVIGATION, ('next', 'previous', 'reset'))

    def test_configuration_gains_no_v2_setting(self):
        text = read(os.path.join(PKG, 'config.py')).lower()
        for word in ('proposal', 'rollback', 'epoch', 'creative', 'management'):
            self.assertFalse(word in text, word)


if __name__ == '__main__':
    unittest.main()
