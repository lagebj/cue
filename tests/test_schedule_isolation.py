"""V5: foundational scheduling is not a production playback path, a hardware dependency or a second daemon (ADR 0019, AGENTS.md)."""
import ast
import os
import unittest

from tests.test_v1_isolation import PKG, imports, modules

SCHED = os.path.join(PKG, 'schedule')
STDLIB = {'collections', 'dataclasses', 'enum', 'heapq', 'math'}
ALLOWED_CUE = ('cue.domain', 'cue.state', 'cue.status', 'cue.normalization', 'cue.schedule')


class SchedulingIsolationTests(unittest.TestCase):
    def test_no_runtime_module_imports_the_scheduling_package(self):
        offenders = [os.path.relpath(p, PKG) for p in modules(PKG)
                     if not p.startswith(SCHED) and any(n == 'cue.schedule' or n.startswith('cue.schedule.') for n in imports(p))]
        self.assertEqual(offenders, [])

    def test_the_package_uses_only_the_standard_library_and_pure_existing_contracts(self):
        for p in modules(SCHED):
            for n in imports(p):
                top = n.split('.')[0]
                if top == 'cue':
                    self.assertTrue(n == 'cue' or n.startswith(ALLOWED_CUE), (p, n))
                else:
                    self.assertIn(top, STDLIB, (p, n))

    def test_it_opens_no_file_device_socket_process_or_thread(self):
        for p in modules(SCHED):
            tree = ast.parse(open(p, encoding='utf-8').read())
            calls = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
            self.assertFalse(calls & {'open', 'exec', 'eval', '__import__', 'input', 'print'}, (p, calls))
            # the import allow-list above already excludes os, sys, subprocess, socket, threading, time and every audio library

    def test_the_deployed_modules_know_nothing_of_the_scheduler(self):
        for name in ('playback.py', 'setlist.py', 'state.py', 'hid.py', 'app.py', 'audio.py', 'config.py', 'cache.py', 'importer.py'):
            text = open(os.path.join(PKG, name), encoding='utf-8').read()
            for word in ('cue.schedule', 'CueScheduler', 'DeviceProfile', 'SimulatedPlayback'):
                self.assertNotIn(word, text, f'{name} mentions {word}')

    def test_composite_scheduling_is_still_not_a_playback_capability(self):
        from cue.domain.capabilities import PLAYBACK_CAPABILITIES, unsupported
        self.assertEqual(PLAYBACK_CAPABILITIES, frozenset(('legacy_cue',)))
        self.assertIn('composite_scheduling', unsupported(('composite_scheduling', 'bus_routing', 'sustained_layers')))

    def test_the_sample_rate_and_channel_numbers_are_not_in_the_yaml_configuration(self):
        text = open(os.path.join(PKG, 'config.py'), encoding='utf-8').read().lower()
        for word in ('bus_map', 'device_profile', 'logical_bus'):
            self.assertNotIn(word, text)


if __name__ == '__main__':
    unittest.main()
