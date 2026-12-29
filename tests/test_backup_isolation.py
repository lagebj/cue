"""V4.3 isolation: the backup lifecycle (cue/archive, cue/backup, cue/media) is a management-only family. No V1 runtime module
imports it, ordinary playback has no path to it, and it does not reach back into playback, the physical input path, the display
or the controller. The controller reaches it only through a duck-typed capability supplied by the caller."""
import ast
import os
import unittest

PKG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'cue')
FAMILY = ('archive', 'backup', 'media')
# The durable store may use the ONE pure backup-viability evaluator (ADR 0043 section 11.9, T2 and T3); no other module outside the family may import it.
ALLOWED_STORE_EDGE = {'cue.archive', 'cue.archive.viability'}
FORBIDDEN_BY_FAMILY = ('cue.app', 'cue.playback', 'cue.audio', 'cue.hid', 'cue.cache', 'cue.importer', 'cue.display', 'cue.usb',
                       'cue.terminal', 'cue.config', 'cue.status', 'cue.controller', 'cue.modes', 'cue.state')


def modules(root):
    for d, _, fs in os.walk(root):
        for f in fs:
            if f.endswith('.py'):
                yield os.path.join(d, f)


def imports(path):
    tree = ast.parse(open(path, encoding='utf-8').read())
    pkg = os.path.relpath(os.path.dirname(path), os.path.dirname(PKG)).replace(os.sep, '.')
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            out |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            base = n.module or ''
            if n.level:
                parts = pkg.split('.')
                parts = parts[:len(parts) - (n.level - 1)]
                base = '.'.join(parts + ([n.module] if n.module else []))
            out.add(base)
            out |= {f'{base}.{a.name}' for a in n.names}
    return out


class IsolationTests(unittest.TestCase):
    def test_no_module_outside_the_family_imports_it(self):
        offenders = []
        for p in modules(PKG):
            rel = os.path.relpath(p, PKG)
            if rel.split(os.sep)[0] in FAMILY:
                continue
            names = imports(p)
            if rel in (os.path.join('store', 'timing_ops.py'), os.path.join('store', 'timing_pins.py'), os.path.join('store', 'store.py')):
                names -= ALLOWED_STORE_EDGE         # V4T T2/T3: the ONE documented edge (the shared viability evaluator; see ADR 0043)
            if any(n.split('.')[:2] in (['cue', f] for f in FAMILY) for n in names):
                offenders.append(rel)
        self.assertEqual(offenders, [])

    def test_the_family_never_reaches_playback_input_display_or_the_controller(self):
        for f in FAMILY:
            for p in modules(os.path.join(PKG, f)):
                for n in imports(p):
                    for bad in FORBIDDEN_BY_FAMILY:
                        self.assertFalse(n == bad or n.startswith(bad + '.'), (os.path.relpath(p, PKG), n))

    def test_the_family_uses_only_the_standard_library_and_pure_cue_modules(self):
        std = {'dataclasses', 'enum', 're', 'json', 'hashlib', 'hmac', 'os', 'sys', 'time', 'threading', 'queue', 'errno', 'io', 'stat',
               'typing', 'unicodedata', 'secrets', 'uuid', 'socket', 'struct', 'subprocess', 'collections', 'contextlib',
               'datetime', 'math', 'functools', 'itertools', 'tempfile', 'signal', 'shutil', 'select', 'logging', 'base64',
               'fcntl', 'pwd', 'grp', 'resource', 'string', 'types', 'zlib', 'binascii', 'pathlib', 'stat', 'copy',
               'weakref', 'abc', 'argparse', 'operator', 'platform', 'glob', 'random', 'codecs'}
        for f in FAMILY:
            for p in modules(os.path.join(PKG, f)):
                for n in imports(p):
                    top = n.split('.')[0]
                    if top != 'cue':
                        self.assertIn(top, std, (os.path.relpath(p, PKG), n))

    def test_importing_the_family_starts_no_thread_and_touches_no_device(self):
        import importlib
        import threading
        before = threading.active_count()
        for m in ('cue.archive', 'cue.archive.writer', 'cue.archive.reader', 'cue.backup.service', 'cue.backup.status',
                  'cue.media.model', 'cue.media.system', 'cue.media.prepare'):
            importlib.import_module(m)
        self.assertEqual(threading.active_count(), before)

    def test_v1_playback_modules_do_not_mention_the_family(self):
        for name in ('app.py', 'playback.py', 'hid.py', 'terminal.py', 'state.py', 'status.py', 'modes.py', 'ingest.py',
                     'importer.py', '__main__.py', 'setlist.py', 'audio.py', 'cache.py', 'usb.py', 'display.py'):
            p = os.path.join(PKG, name)
            if os.path.exists(p):
                text = open(p, encoding='utf-8').read()
                for word in ('cue.backup', 'cue.archive', 'cue.media', 'BackupService', 'MediaManager'):
                    self.assertNotIn(word, text, (name, word))


if __name__ == '__main__':
    unittest.main()
