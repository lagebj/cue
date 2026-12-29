"""V4.1: the storage policy is not a dependency of ordinary playback and does no filesystem work of its own on a
request path (ADR 0016, ADR 0020; spec 11.5; A104). Structural checks over the source, like the V1 and controller
isolation tests."""
import ast
import os
import unittest

import cue
from tests.test_v1_isolation import imports, modules

PKG = os.path.dirname(cue.__file__)
STORAGE = os.path.join(PKG, 'storage')
STDLIB = {'dataclasses', 'hashlib', 'itertools', 'json', 'os', 'threading', 'time', 'types', 'typing'}


def read(p):
    with open(p, encoding='utf-8') as f:
        return f.read()


class StorageIsolationTests(unittest.TestCase):
    def test_the_storage_package_uses_only_the_standard_library_and_itself(self):
        for p in modules(STORAGE):
            for n in imports(p):
                top = n.split('.')[0]
                if top == 'cue':
                    self.assertTrue(n == 'cue' or n.startswith('cue.storage'), (os.path.basename(p), n))
                else:
                    self.assertIn(top, STDLIB, (os.path.basename(p), n))

    def test_the_only_runtime_user_of_the_storage_package_is_the_cache_and_the_controller_capability(self):
        users = set()
        for p in modules(PKG):
            if p.startswith(STORAGE):
                continue
            if any(n == 'cue.storage' or n.startswith('cue.storage.') for n in imports(p)):
                users.add(os.path.relpath(p, PKG))
        # V4.2 adds the durable store (not imported by any runtime module: tests/test_store_compat.py)
        # V4.3: the backup lifecycle packages (cue/archive, cue/backup, cue/media) and the creative resource package (cue/resources, ADR 0045 D-CR-10: admission through the creative authority) are management-only like the store and are
        # imported by no V1 runtime module (tests/test_backup_isolation.py)
        self.assertEqual({u for u in users if not u.startswith(tuple(d + os.sep for d in ('store', 'archive', 'backup', 'media', 'resources')))},
                         {'cache.py', os.path.join('controller', 'storage_capability.py')})

    def test_the_cache_uses_only_the_pure_limit_rule(self):
        used = {n for n in imports(os.path.join(PKG, 'cache.py')) if n.startswith('cue.storage')}
        self.assertEqual(used, {'cue.storage.policy', 'cue.storage.policy.limit_shortfalls'})

    def test_the_playback_hid_and_state_paths_do_not_mention_storage_policy(self):
        for name in ('app.py', 'playback.py', 'hid.py', 'terminal.py', 'state.py', 'status.py', 'modes.py',
                     'ingest.py', 'importer.py', '__main__.py', 'setlist.py', 'audio.py'):
            text = read(os.path.join(PKG, name))
            for word in ('cue.storage', 'Ledger', 'StorageProvider', 'StorageView', 'Sampler'):
                self.assertNotIn(word, text, (name, word))

    def test_the_storage_package_walks_no_directory_opens_no_file_and_starts_no_thread(self):
        for p in modules(STORAGE):
            tree = ast.parse(read(p))
            os_calls = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)
                        and isinstance(n.value, ast.Name) and n.value.id == 'os'}
            bare = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | \
                   {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
            self.assertEqual(os_calls - {'statvfs'}, set(), os.path.basename(p))      # statvfs is the only os call
            for banned in ('open', 'Thread', 'Timer', 'Popen', 'rmtree', 'scandir'):
                self.assertNotIn(banned, bare, (os.path.basename(p), banned))
        self.assertIn('statvfs', read(os.path.join(STORAGE, 'policy.py')))      # the one cheap measurement

    def test_the_deployed_configuration_and_entry_point_gain_no_storage_setting(self):
        import yaml
        from cue import config
        self.assertNotIn('storage', config.__dict__.get('KNOWN_SECTIONS', ()))
        text = read(os.path.join(PKG, 'config.py'))
        self.assertNotIn("'storage'", text)


if __name__ == '__main__':
    unittest.main()
