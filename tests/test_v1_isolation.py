"""V1 milestone: the logical V2 foundations are not a dependency of ordinary appliance playback."""
import ast
import os
import unittest

import cue

PKG = os.path.dirname(cue.__file__)
DOMAIN = os.path.join(PKG, 'domain')


def imports(path: str):
    """Absolute dotted names a module imports, resolving relative imports against the cue package."""
    rel = os.path.relpath(path, os.path.dirname(PKG))[:-3].split(os.sep)
    pkg = rel[:-1]
    out = set()
    for node in ast.walk(ast.parse(open(path, encoding='utf-8').read())):
        if isinstance(node, ast.Import):
            out.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = pkg[:len(pkg) - (node.level - 1)] if node.level else []
            mod = '.'.join(base + ([node.module] if node.module else []))
            out.add(mod)
            out.update(f'{mod}.{a.name}' for a in node.names)
    return out


def modules(root):
    for d, _, files in os.walk(root):
        for f in files:
            if f.endswith('.py'):
                yield os.path.join(d, f)


class IsolationTests(unittest.TestCase):
    def test_no_runtime_module_imports_the_domain_package(self):
        offenders = []
        for p in modules(PKG):
            if p.startswith(DOMAIN):
                continue
            if any(n == 'cue.domain' or n.startswith('cue.domain.') for n in imports(p)):
                offenders.append(os.path.relpath(p, PKG))
        # V4.2: the durable store persists the domain model; it is itself imported by no runtime module (see
        # tests/test_store_compat.py), so ordinary playback still has no path to the domain package.
        # V5: the simulated scheduling package uses the domain model and is imported by no runtime module (tests/test_schedule_isolation.py)
        # V4.3: the management-only archive, backup and media packages use the domain model too (tests/test_backup_isolation.py)
        self.assertEqual([o for o in offenders
                          if not o.startswith(tuple(d + os.sep for d in ('store', 'archive', 'backup', 'media', 'schedule')))], [])

    def test_the_domain_package_uses_only_the_standard_library_and_the_pure_state_enum(self):
        allowed_cue = {'cue', 'cue.state'}
        stdlib = {'dataclasses', 'enum', 're', 'json', 'hashlib'}
        for p in modules(DOMAIN):
            for n in imports(p):
                top = n.split('.')[0]
                if top == 'cue':
                    self.assertTrue(n in allowed_cue or n.startswith(('cue.domain', 'cue.state.')), (p, n))
                else:
                    self.assertIn(top, stdlib, (p, n))

    def test_the_mode_mechanism_is_pure(self):
        self.assertEqual({n for n in imports(os.path.join(PKG, 'modes.py')) if not n.startswith(('dataclasses', 'enum'))}, set())

    def test_only_the_application_boundary_uses_the_mode_mechanism(self):
        users = {os.path.relpath(p, PKG) for p in modules(PKG)
                 if any(n == 'cue.modes' or n.startswith('cue.modes.') for n in imports(p))}
        self.assertEqual(users, {'app.py'})

    def test_the_deployed_playback_backend_and_ordering_do_not_know_the_new_concepts(self):
        for name in ('playback.py', 'setlist.py', 'state.py', 'hid.py', 'ingest.py', 'importer.py', 'cache.py', 'config.py'):
            text = open(os.path.join(PKG, name), encoding='utf-8').read()
            for word in ('domain', 'prepared', 'Termination', 'ModeState', 'ActivationProfile'):
                self.assertNotIn(word, text, f'{name} mentions {word}')

    def test_the_yaml_runtime_configuration_gains_no_v2_setting(self):
        text = open(os.path.join(PKG, 'config.py'), encoding='utf-8').read().lower()
        for word in ('profile', 'prepared', 'creative', 'management', 'epoch'):
            self.assertNotIn(word, text)


if __name__ == '__main__':
    unittest.main()
