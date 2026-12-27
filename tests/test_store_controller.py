"""V4.2 controller integration: real persisted library information over the transport-independent protocol. The
controller and the transport are SIMULATED (no ZenPad, no wire); the store, its files and its accounting are real. The
management device is never the source of truth: it reads an immutable snapshot, and every revision it carries is the
store's own."""
import json
import os
import unittest

from cue.controller.storage_capability import StorageProvider
from cue.modes import Mode
from cue.store.view import inventory_from_snapshot, library_view, storage_view
from tests.controllerrig import SimulatedController, make_core
from tests.storerig import Rig, add_songs_and_setlist, audio, sha


class Wired:
    def __init__(self):
        self.r = Rig()
        self.s, self.shared = self.r.store, self.r.shared
        self.s.commit_library(sources=[self.r.source(1), self.r.source(2)],
                              edit=add_songs_and_setlist([('alpha', 'Alpha', 0), ('beta', 'Beta', 1), ('alpha', 'Alpha', 0)]))
        self.b = self.s.publish_build('show')
        self.s.activate(self.b, idle=True)
        self.shared.collect()
        self.provider = StorageProvider(storage_view(self.s, self.shared), None, lambda: library_view(self.s.snapshot()))
        self.core, self.app, self.player = make_core(modes=(Mode.PERFORMANCE, Mode.CREATIVE, Mode.MANAGEMENT),
                                                     creative=self.provider)
        self.c = SimulatedController(self.core)
        self.c.connect()


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.w = Wired()
        self.addCleanup(self.w.r.cleanup)

    def test_inspect_library_reports_the_persisted_library_selection_and_integrity(self):
        res = self.w.c.send('inspect.library')
        self.assertEqual(res.outcome, 'accepted')
        v = res.result
        self.assertEqual((v['state'], v['total']), ('ready', {'songs': 2, 'setlists': 1, 'builds': 1}))
        self.assertEqual(v['selection']['active']['build_id'], self.w.b)
        self.assertIsNone(v['selection']['previous'])
        self.assertFalse(v['selection']['starts_audio'])
        self.assertTrue(v['integrity']['ok'])
        self.assertEqual([s['label'] for s in v['songs']], ['Alpha', 'Beta'])
        self.assertEqual(v['setlists'][0]['songs'], 3)                            # a repeated reference is preserved
        self.assertEqual(v['library_generation'], self.w.s.snapshot().generation)

    def test_nothing_is_overstated_and_nothing_sensitive_is_exposed(self):
        v = self.w.c.send('inspect.library').result
        self.assertEqual({k: x for k, x in v['capabilities'].items() if k != 'inspect'},
                         {k: 'unavailable' for k in ('publish_build', 'activate', 'rollback', 'export', 'restore',
                                                     'archive', 'remove')})
        text = json.dumps(v, default=lambda o: dict(o) if hasattr(o, 'keys') else list(o))
        self.assertNotIn(self.w.r.root, text)
        for seed in (1, 2):
            self.assertNotIn(sha(audio(seed)), text)
        self.assertNotIn('objects', text)

    def test_storage_inspection_shows_real_usage_health_protection_and_capacity(self):
        v = self.w.c.send('inspect.storage').result
        self.assertEqual(v['indicator']['admission'], 'open')
        cats = {c['id']: c['bytes'] for c in v['categories']}
        self.assertGreater(cats['created'], 4000)
        self.assertGreater(cats['published'], 0)
        self.assertGreater(v['overview']['protected_material_bytes'], 0)
        ents = self.w.c.send('inspect.storage_entities').result
        by = {s['id']: s['states'] for s in ents['songs']}
        self.assertIn('in_current_performance', by['alpha'])
        self.assertIn('in_current_performance', by['beta'])

    def test_a_performance_pinned_by_the_selection_stays_protected_after_the_setlist_changes(self):
        from cue.domain.model import Setlist
        self.w.s.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('show', 'Show', ('beta',))))
        inv = inventory_from_snapshot(self.w.s.snapshot())
        from cue.storage import inventory as I
        self.assertIn(I.IN_CURRENT, I.protections(inv, inv.song('alpha')))        # the build still pins it
        self.assertIn(I.IN_CURRENT, I.protections(inv, inv.song('beta')))

    def test_one_domain_revision_serves_the_library_and_the_storage_provider(self):
        rev = self.w.provider.domain_revision()
        self.assertEqual(rev, self.w.s.snapshot().revision)
        before = rev
        self.w.s.commit_library(edit=lambda lib, new: lib.rename_song('alpha', 'Alpha 2'))
        self.assertEqual(self.w.provider.domain_revision(), before + 1)
        b2 = self.w.s.publish_build('show')
        self.w.s.activate(b2, idle=True)
        self.assertEqual(self.w.provider.domain_revision(), before + 3)           # publish +1, activate +1: strictly monotonic

    def test_reclamation_stays_unavailable_and_no_simulated_executor_becomes_deletion(self):
        self.w.c.refresh()
        res = self.w.c.send('storage.remove', {'entity_ids': ['alpha'], 'review_id': 'x'},
                            expect={'domain': self.w.provider.domain_revision()})
        self.assertNotEqual(res.outcome, 'accepted')
        self.assertEqual(self.w.s.verify(), [])
        self.assertEqual(len(os.listdir(os.path.join(self.w.r.root, 'objects'))), 2)

    def test_an_unavailable_store_is_reported_not_hidden(self):
        os.unlink(os.path.join(self.w.r.root, 'catalog.json'))
        st = self.w.r.reopen()
        v = library_view(st.snapshot())
        self.assertEqual((v['available'], v['state'], v['integrity']['recovery_required']), (False, 'unavailable', True))
        self.assertEqual(v['songs'], [])
        self.assertIsNone(inventory_from_snapshot(st.snapshot()))

    def test_inspection_in_performance_never_blocks_and_changes_nothing(self):
        self.assertTrue(self.w.app.execute('go').accepted)
        plays, files = len(self.w.player.plays), sorted(os.listdir(self.w.r.root))
        self.assertEqual(self.w.c.send('inspect.library').outcome, 'accepted')
        self.assertEqual(len(self.w.player.plays), plays)
        self.assertEqual(sorted(os.listdir(self.w.r.root)), files)


class WithoutLibraryTests(unittest.TestCase):
    def test_a_provider_without_a_library_still_reports_it_unavailable(self):
        from tests.storagerig import make_ledger, inventory
        from cue.storage.view import StorageView
        led, *_ = make_ledger()
        prov = StorageProvider(StorageView(led, lambda: inventory()))
        core, app, player = make_core(creative=prov)
        c = SimulatedController(core)
        c.connect()
        self.assertEqual(c.send('inspect.library').outcome, 'rejected')


if __name__ == '__main__':
    unittest.main()
