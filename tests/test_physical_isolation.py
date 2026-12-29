"""V6: the experimental physical-playback tooling is not a runtime dependency, not packaged, not deployed and carries no device identity
(docs/PHYSICAL-PLAYBACK.md; AGENTS.md: no V6 experimental component may become a startup requirement for ordinary USB playback)."""
import ast
import os
import re
import unittest

import cue
from tests.test_v1_isolation import PKG, imports, modules

ROOT = os.path.dirname(PKG)
EXP = os.path.join(ROOT, 'experiments')
ALLOWED_STD = {'argparse', 'array', 'ctypes', 'dataclasses', 'errno', 'json', 'math', 'os', 're', 'sys', 'time', 'wave'}
ALLOWED_CUE = ('cue.domain', 'cue.schedule', 'cue.state', 'cue.status')


def read(p):
    with open(p, encoding='utf-8', errors='replace') as f:
        return f.read()


class Isolation(unittest.TestCase):
    def test_no_runtime_module_imports_the_experiments(self):
        offenders = [os.path.relpath(p, PKG) for p in modules(PKG) if any(n == 'experiments' or n.startswith('experiments.') for n in imports(p))]
        self.assertEqual(offenders, [])

    def test_the_experiments_use_only_the_standard_library_and_the_existing_pure_contracts(self):
        files = list(modules(EXP))
        self.assertGreater(len(files), 8)
        for p in files:
            for n in imports(p):
                top = n.split('.')[0]
                if top == 'cue':
                    self.assertTrue(n == 'cue' or n.startswith(ALLOWED_CUE), (p, n))
                elif top == 'experiments' or n.startswith('.'):
                    continue
                else:
                    self.assertIn(top, ALLOWED_STD | {'__future__'}, (p, n))

    def test_they_start_no_process_thread_socket_or_shell_and_install_nothing(self):
        banned = re.compile(r'\b(subprocess|socket|threading|multiprocessing|urllib|http|os\.system|os\.popen|shutil|pip|apt)\b')
        for p in modules(EXP):
            code = ast.parse(read(p))
            names = {n.id for n in ast.walk(code) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(code) if isinstance(n, ast.Attribute)}
            self.assertFalse(names & {'system', 'popen', 'Popen', 'fork', 'exec', 'eval'}, p)
            for n in imports(p):
                self.assertFalse(banned.fullmatch(n.split('.')[0]), (p, n))

    def test_nothing_is_deployed_or_packaged(self):
        for d, _, fs in os.walk(os.path.join(ROOT, 'deployment')):
            for f in fs:
                self.assertNotIn('experiments', read(os.path.join(d, f)), f)
        for f in ('opencode.json',):
            if os.path.exists(os.path.join(ROOT, f)):
                self.assertNotIn('experiments', read(os.path.join(ROOT, f)))
        self.assertIn('cp -R "$SRC/cue"', read(os.path.join(ROOT, 'deployment', 'install.sh')))      # only the cue package is copied

    def test_ordinary_usb_playback_is_unchanged_and_unaware(self):
        from cue.domain.capabilities import PLAYBACK_CAPABILITIES
        self.assertEqual(PLAYBACK_CAPABILITIES, frozenset(('legacy_cue',)))
        for name in ('playback.py', 'audio.py', 'app.py', 'config.py', 'hid.py', 'cache.py', 'importer.py', '__main__.py', 'setlist.py', 'state.py'):
            text = read(os.path.join(PKG, name))
            for word in ('experiments', 'AlsaOutput', 'PhysicalPlayback', 'physical_playback'):
                self.assertNotIn(word, text, f'{name} mentions {word}')

    def test_the_experimental_tooling_names_no_manufacturer_usb_id_or_card_index_as_a_contract(self):
        pat = re.compile(r'audient|behringer|umc\d|\bid4\b|\b[0-9a-f]{4}:[0-9a-f]{4}\b|card\s*=\s*\d', re.I)
        for p in modules(EXP):
            self.assertIsNone(pat.search(read(p)), p)

    def test_the_default_output_name_is_never_used_and_there_is_no_fallback_path(self):
        for p in modules(EXP):
            text = read(p)
            for word in ("'default'", '"default"', "'pulse'", 'sysdefault', 'fallback_device'):
                self.assertNotIn(word, text.replace("never a default or sound-server device", ''), (p, word))

    def test_the_boundary_adds_no_playback_capability_to_the_scheduler_package(self):
        for p in modules(os.path.join(PKG, 'schedule')):
            for n in imports(p):
                self.assertNotIn(n.split('.')[0], ('ctypes', 'time', 'subprocess', 'socket', 'threading'), (p, n))


if __name__ == '__main__':
    unittest.main()
