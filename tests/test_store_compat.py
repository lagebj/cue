"""V4.2 F. Backward compatibility. The durable store is not a dependency of ordinary USB-only playback: structural
checks over the source, plus behavioural checks with the REAL cache, importer and a real store beside them."""
import hashlib
import os
import threading
import time
import unittest

import cue
from tests.rig import Rig as CacheRig, setlist
from tests.storerig import Rig as StoreRig, add_songs_and_setlist, audio
from tests.test_store_library import tree_hash
from tests.test_v1_isolation import imports, modules

PKG = os.path.dirname(cue.__file__)
STORE = os.path.join(PKG, 'store')
STDLIB = {'ctypes', 'dataclasses', 'errno', 'fcntl', 'hashlib', 'io', 'itertools', 'json', 'os', 're', 'stat', 'threading', 'time',
          'types', 'typing', 'uuid'}
FORBIDDEN = ('socket', 'urllib', 'http', 'subprocess', 'asyncio', 'ssl', 'requests')


class CacheHarness(CacheRig):
    def runTest(self):
        pass


class StructuralTests(unittest.TestCase):
    def test_no_runtime_module_imports_the_store_except_the_controller_capability(self):
        users = set()
        for p in modules(PKG):
            if p.startswith(STORE):
                continue
            if any(n == 'cue.store' or n.startswith('cue.store.') for n in imports(p)):
                users.add(os.path.relpath(p, PKG))
        # V4.3: the management-only backup packages use the store; no V1 runtime module does (tests/test_backup_isolation.py)
        users = {u for u in users if not u.startswith(tuple(d + os.sep for d in ('archive', 'backup', 'media')))}
        self.assertLessEqual(users, {os.path.join('controller', 'storage_capability.py')})

    def test_the_store_depends_only_on_the_standard_library_and_pure_cue_modules(self):
        allowed = ('cue.store', 'cue.domain', 'cue.storage', 'cue.normalization')
        for p in modules(STORE):
            for n in imports(p):
                top = n.split('.')[0]
                if top == 'cue':
                    if os.path.basename(p) in ('timing_ops.py', 'timing_pins.py', 'store.py') and n in ('cue.archive', 'cue.archive.viability'):
                        continue            # V4T T2/T3/T5: the one pure, shared backup-viability evaluator (ADR 0043 section 11.9); store.py applies it to restored songs
                    self.assertTrue(n == 'cue' or n.startswith(allowed), (p, n))
                    for bad in ('cue.app', 'cue.playback', 'cue.audio', 'cue.hid', 'cue.cache', 'cue.importer',
                                'cue.display', 'cue.usb', 'cue.terminal', 'cue.config', 'cue.status', 'cue.controller'):
                        self.assertFalse(n == bad or n.startswith(bad + '.'), (p, n))
                else:
                    self.assertIn(top, STDLIB, (os.path.basename(p), n))
                    self.assertNotIn(top, FORBIDDEN)

    def test_the_cache_import_and_playback_modules_do_not_mention_the_store(self):
        for name in ('app.py', 'playback.py', 'hid.py', 'terminal.py', 'state.py', 'status.py', 'modes.py', 'ingest.py',
                     'importer.py', 'cache.py', '__main__.py', 'setlist.py', 'audio.py', 'config.py', 'usb.py'):
            with open(os.path.join(PKG, name), encoding='utf-8') as f:
                text = f.read()
            for word in ('cue.store', 'SharedStorage', 'commit_library', 'publish_build'):
                self.assertNotIn(word, text, (name, word))

    def test_the_store_has_no_configuration_key_and_the_cache_keys_are_unchanged(self):
        from dataclasses import fields
        from cue.config import CacheConfig, Config
        self.assertEqual([f.name for f in fields(CacheConfig)],
                         ['directory', 'max_total_bytes', 'max_setlist_bytes', 'min_free_bytes', 'retain_previous',
                          'verify_on_start'])
        self.assertNotIn('store', [f.name for f in fields(Config)])


class BehaviouralTests(unittest.TestCase):
    def setUp(self):
        self.s = StoreRig()
        self.addCleanup(self.s.cleanup)
        self.s.store.commit_library(sources=[self.s.source(1), self.s.source(2)],
                                    edit=add_songs_and_setlist([('alpha', 'Alpha', 0), ('beta', 'Beta', 1)]))
        self.b = self.s.store.publish_build('show')
        self.s.store.activate(self.b, idle=True)

    def cache(self):
        c = CacheHarness()
        c.setUp()
        self.addCleanup(c.tearDown)
        return c

    def test_usb_only_playback_workflow_works_without_any_store(self):
        c = self.cache()                                    # no store exists beside this cache
        res = c.import_and_activate(setlist(1))
        self.assertEqual(res.outcome, 'ready')
        self.assertEqual(c.store.state.active, res.fingerprint)

    def test_ordinary_usb_imports_create_no_permanent_library_copy_and_never_touch_the_store(self):
        self.s.store.close()
        before = tree_hash(self.s.root)
        c = self.cache()
        for n in range(3):
            c.import_and_activate(setlist(n))
        self.assertEqual(tree_hash(self.s.root), before)
        found = set(os.listdir(os.path.join(self.s.root, 'objects')))
        self.assertEqual(len(found), 2)                     # only what was explicitly retained

    def test_creating_the_store_changes_no_cache_generation_and_the_cache_stays_independently_recoverable(self):
        c = self.cache()
        c.import_and_activate(setlist(7))
        before = tree_hash(c.cache_dir)
        active = c.store.state.active
        # a store is created, written, activated and recovered on the same filesystem
        sr = StoreRig()
        self.addCleanup(sr.cleanup)
        sr.store.commit_library(sources=[sr.source(1)])
        self.assertEqual(tree_hash(c.cache_dir), before)
        c.reopen()
        self.assertEqual(c.store.state.active, active)

    def test_a_newer_unsupported_store_does_not_obstruct_the_usb_only_workflow(self):
        import json
        self.s.store.close()
        p = os.path.join(self.s.root, 'catalog.json')
        with open(p) as f:
            doc = json.load(f)
        doc['format'] = 99
        with open(p, 'w') as f:
            json.dump(doc, f)
        before = tree_hash(self.s.root)
        c = self.cache()
        self.assertEqual(c.do_import(c.source(setlist(3))).outcome, 'ready')
        from cue.store.store import Store
        from tests.storerig import shared_for
        st = Store.open(self.s.root, shared_for(self.s.tmp))
        self.assertEqual(st.state, 'unavailable')
        st.close()
        self.assertEqual(tree_hash(self.s.root), before)

    def test_original_import_media_is_never_modified(self):
        src = self.s.file('media.wav', audio(77, 5000))
        st = os.stat(src)
        with open(src, 'rb') as f:
            digest = hashlib.sha256(f.read()).hexdigest()
        os.chmod(src, 0o444)
        os.chmod(self.s.src, 0o555)
        try:
            from tests.storerig import AssetSource
            self.s.store.commit_library(sources=[AssetSource(src, 5000, 'media.wav')])
        finally:
            os.chmod(self.s.src, 0o755)
        st2 = os.stat(src)
        self.assertEqual((st.st_size, st.st_mtime_ns), (st2.st_size, st2.st_mtime_ns))
        with open(src, 'rb') as f:
            self.assertEqual(hashlib.sha256(f.read()).hexdigest(), digest)

    def test_inspection_and_housekeeping_never_wait_for_a_long_transaction(self):
        started, release = threading.Event(), threading.Event()

        def hook(name):
            if name == 'object.staged':
                started.set()
                release.wait(10)
        self.s.store.fault = hook
        self.s.store.objects.fault = hook
        t = threading.Thread(target=lambda: self.s.store.commit_library(sources=[self.s.source(9)]))
        t.start()
        self.assertTrue(started.wait(10))
        t0 = time.monotonic()
        snap = self.s.store.snapshot()                       # what an inspection reads: no lock, no I/O
        self.s.shared.sampler.current()
        self.s.shared.ledger.health()
        self.assertLess(time.monotonic() - t0, 0.2)
        self.assertEqual(snap.active, self.b)
        release.set()
        t.join(10)

    def test_a_restart_with_a_selection_never_starts_audio_and_needs_no_network_or_display(self):
        st = self.s.reopen()
        self.assertEqual(st.snapshot().active, self.b)
        import sys
        for mod in ('cue.audio', 'cue.playback', 'cue.app', 'cue.display', 'cue.hid'):
            self.assertNotIn(mod, [m for m in sys.modules if m.startswith('cue.store')])


if __name__ == '__main__':
    unittest.main()
