"""I15 corrected model (V4.1 remediation F04): retained library, published revisions, active/previous selection and
pending transactions are separate; references are derived from every retention root. ARCHITECTURAL PROTOTYPE tests
over tests/prototypes/i15_library.py in isolated temporary directories: they are not the V4.2 implementation, prove
nothing about power loss or the OptiPlex SSD (A21, A22 NOT RUN), and fix no schema (ADR 0036 is Accepted; the schema and implementation are V4.2)."""
import json
import os
import shutil
import tempfile
import unittest

from tests.prototypes import i15_library as L

A, B, C = b'AAAA' * 50, b'BBBB' * 50, b'CCCC' * 50
SHARED = b'SHARED' * 50


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='i15lib-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.join(self.tmp, 'store')
        self.lib = L.Library(self.root)

    def obj(self, data):
        return L.digest(data)

    def exists(self, data):
        return os.path.exists(os.path.join(self.root, 'objects', self.obj(data)))

    def snapshot(self):
        out = {}
        for d, _, fs in os.walk(self.root):
            for f in fs:
                with open(os.path.join(d, f), 'rb') as h:
                    out[os.path.relpath(os.path.join(d, f), self.root)] = h.read()
        return out

    def songs(self, **extra):
        self.lib.retain('songs', 'alpha', {'label': 'Alpha'}, {'play': A, 'shared': SHARED})
        self.lib.retain('songs', 'bravo', {'label': 'Bravo'}, {'play': B, 'shared': SHARED})
        self.lib.retain('songs', 'charlie', {'label': 'Charlie'}, {'play': C, 'source': b'EDITABLE' * 100})


class RetentionModelTests(Base):
    def test_publishing_a_revision_does_not_activate_it(self):
        self.songs()
        self.lib.publish('r1', ['alpha'])
        self.assertIsNone(self.lib.selection()['active'])
        self.assertIn('r1', self.lib.catalog()['revisions'])
        self.lib.activate('r1')
        self.assertEqual(self.lib.selection()['active'], 'r1')

    def test_an_inactive_published_revision_stays_available_after_later_publications(self):
        self.songs()
        self.lib.publish('r1', ['alpha'])
        self.lib.activate('r1')
        self.lib.publish('r2', ['bravo'])
        self.lib.activate('r2')
        self.lib.publish('r3', ['charlie'])           # r1 is neither active nor previous any more
        self.assertEqual(self.lib.selection(), {'format': 1, 'active': 'r2', 'previous': 'r1'})
        self.lib.activate('r3')
        sel = self.lib.selection()
        self.assertEqual((sel['active'], sel['previous']), ('r3', 'r2'))
        self.assertEqual(self.lib.revision('r1')['songs']['alpha']['play'], self.obj(A))     # r1 still readable
        self.assertEqual(self.lib.collect_garbage(), [])
        self.assertTrue(self.exists(A))
        self.assertEqual(self.lib.verify(), [])

    def test_a_published_revision_is_immutable_and_only_published_revisions_activate(self):
        self.songs()
        self.lib.publish('r1', ['alpha'], gains={'play': -3.2})
        with self.assertRaises(ValueError):
            self.lib.publish('r1', ['alpha'], gains={'play': 0})
        self.assertEqual(self.lib.revision('r1')['gains'], {'play': -3.2})
        with self.assertRaises(ValueError):
            self.lib.activate('nope')

    def test_changing_the_active_build_reclaims_no_unrelated_retained_song(self):
        self.songs()
        self.lib.publish('r1', ['alpha'])
        self.lib.activate('r1')
        self.lib.publish('r2', ['bravo'])
        self.lib.activate('r2')
        self.lib.publish('r3', ['bravo'])
        self.lib.activate('r3')                       # alpha's revision is now unreferenced by active/previous
        self.assertEqual(self.lib.collect_garbage(), [])
        for blob in (A, B, C, SHARED):
            self.assertTrue(self.exists(blob))

    def test_a_retained_song_outside_every_setlist_and_revision_is_protected_from_automatic_deletion(self):
        self.songs()
        self.lib.publish('r1', ['alpha'])
        self.lib.activate('r1')
        roots = self.lib.roots()
        self.assertEqual(roots[self.obj(C)], ['songs:charlie'])
        self.assertEqual(self.lib.collect_garbage(), [])
        self.assertTrue(self.exists(C))

    def test_retained_editable_material_survives_selection_changes(self):
        self.songs()
        self.lib.publish('r1', ['charlie'])
        self.lib.activate('r1')
        self.lib.publish('r2', ['alpha'])
        self.lib.activate('r2')
        self.lib.publish('r3', ['bravo'])
        self.lib.activate('r3')
        self.lib.collect_garbage()
        self.assertTrue(self.exists(b'EDITABLE' * 100))
        self.assertEqual(self.lib.verify(), [])

    def test_a_shared_asset_stays_while_any_retained_entity_references_it(self):
        self.songs()
        self.assertEqual(self.lib.roots()[self.obj(SHARED)], ['songs:alpha', 'songs:bravo'])
        cat = self.lib.catalog()
        del cat['songs']['alpha']                     # an explicit operator removal (a catalog commit), then GC
        self.lib._put(os.path.join(self.root, 'library.json'), cat)
        self.assertEqual(self.lib.collect_garbage(), [self.obj(A)])
        self.assertTrue(self.exists(SHARED))          # bravo still needs it
        del cat['songs']['bravo']
        self.lib._put(os.path.join(self.root, 'library.json'), cat)
        self.assertIn(self.obj(SHARED), self.lib.collect_garbage())

    def test_captures_and_pins_are_retention_roots(self):
        self.lib.retain('captures', 'take1', {'label': 'Take 1'}, {'take': b'TAKE' * 50})
        cat = self.lib.catalog()
        cat['pins'] = [self.lib.put_object(b'PIN' * 50)]
        self.lib._put(os.path.join(self.root, 'library.json'), cat)
        self.assertEqual(self.lib.collect_garbage(), [])

    def test_pending_transactions_protect_their_objects_until_abandoned_by_recovery(self):
        d = self.lib.put_object(b'STAGED' * 50)
        self.lib.intent('txn1', [d])
        self.assertEqual(self.lib.collect_garbage(), [])
        self.assertEqual(self.lib.abandon_pending(), 1)       # recovery of the abandoned work, not GC
        self.assertEqual(self.lib.collect_garbage(), [d])     # now an ordinary unreferenced object


class FailClosedTests(Base):
    def test_a_damaged_or_unknown_root_means_nothing_is_removed(self):
        self.songs()
        orphan = self.lib.put_object(b'ORPHAN' * 50)
        for damage in (b'{not json', json.dumps({'format': 99}).encode(), json.dumps(['x']).encode()):
            path = os.path.join(self.root, 'library.json')
            with open(path, 'rb') as h:
                good = h.read()
            with open(path, 'wb') as h:
                h.write(damage)
            with self.assertRaises(L.Unreadable):
                self.lib.collect_garbage()
            self.assertTrue(os.path.exists(os.path.join(self.root, 'objects', orphan)))
            for blob in (A, B, C):
                self.assertTrue(self.exists(blob))
            with open(path, 'wb') as h:
                h.write(good)

    def test_a_missing_revision_manifest_or_dangling_selection_aborts_collection(self):
        self.songs()
        self.lib.publish('r1', ['alpha'])
        self.lib.activate('r1')
        os.unlink(os.path.join(self.root, 'revisions', 'r1.json'))
        with self.assertRaises(L.Unreadable):
            self.lib.collect_garbage()
        self.assertTrue(self.exists(A))

    def test_a_setlist_naming_an_unknown_song_aborts_collection(self):
        self.songs()
        self.lib.retain('setlists', 'show', {'songs': ['alpha', 'ghost']})
        with self.assertRaises(L.Unreadable):
            self.lib.collect_garbage()


class InterruptionTests(Base):
    def run_to(self, boundary, action):
        lib = L.Library(self.root, L.Faults(boundary))
        try:
            action(lib)
        except L.Crash:
            pass

    def test_interrupted_publication_recovers_a_valid_committed_state(self):
        self.songs()
        self.lib.publish('r1', ['alpha'])
        self.lib.activate('r1')
        for boundary in ('revision_written', 'catalog_written'):
            self.run_to(boundary, lambda lib: lib.publish('r2', ['bravo']))
            fresh = L.Library(self.root)
            fresh.abandon_pending()
            self.assertEqual(fresh.selection()['active'], 'r1')            # activation never moved
            self.assertEqual(fresh.verify(), [])
            if boundary == 'revision_written':                              # a revision file the catalog never named
                self.assertNotIn('r2', fresh.catalog().get('revisions', []))
                self.assertFalse(os.path.exists(os.path.join(self.root, 'revisions', 'r2.json')))   # recovery dropped it
        fresh = L.Library(self.root)
        self.assertIn('r2', fresh.catalog()['revisions'])                  # the second case committed fully

    def test_interrupted_activation_leaves_the_old_or_the_new_selection_never_a_blend(self):
        self.songs()
        for r in ('r1', 'r2'):
            self.lib.publish(r, ['alpha'] if r == 'r1' else ['bravo'])
        self.lib.activate('r1')
        self.run_to('selection_written', lambda lib: lib.activate('r2'))
        sel = L.Library(self.root).selection()
        self.assertIn((sel['active'], sel['previous']), (('r1', None), ('r2', 'r1')))
        self.assertEqual(L.Library(self.root).verify(), [])

    def test_an_interrupted_retention_commit_keeps_the_previous_catalog_and_its_objects_collectable_only_after_recovery(self):
        self.songs()
        before = self.lib.catalog()['generation']
        self.run_to('assets_written', lambda lib: lib.retain('songs', 'delta', {'label': 'Delta'}, {'play': b'D' * 99}))
        fresh = L.Library(self.root)
        self.assertEqual(fresh.catalog()['generation'], before)
        self.assertNotIn('delta', fresh.catalog()['songs'])
        self.assertEqual(fresh.collect_garbage(), [])                       # the intent still protects the staged object
        fresh.abandon_pending()
        self.assertEqual(fresh.collect_garbage(), [L.digest(b'D' * 99)])    # operator never had a committed song

    def test_a_crash_after_the_catalog_commit_but_before_the_intent_is_cleared_is_harmless(self):
        self.run_to('catalog_written', lambda lib: lib.retain('songs', 'delta', {'label': 'Delta'}, {'play': b'D' * 99}))
        fresh = L.Library(self.root)
        self.assertIn('delta', fresh.catalog()['songs'])
        fresh.abandon_pending()
        self.assertEqual(fresh.collect_garbage(), [])                       # committed material is a root


class SoftwareRollbackTests(Base):
    def test_a_release_that_does_not_understand_newer_metadata_neither_deletes_nor_rewrites_it(self):
        self.songs()
        self.lib.publish('r1', ['alpha'])
        newer = os.path.join(self.root, 'library.json')
        with open(newer) as h:
            doc = json.load(h)
        doc['format'] = 2
        with open(newer, 'w') as h:
            json.dump(doc, h)
        before = self.snapshot()
        old_release = L.Library(self.root)                  # a release that knows format 1 only
        with self.assertRaises(L.Unreadable):
            old_release.collect_garbage()
        with self.assertRaises(L.Unreadable):
            old_release.catalog()
        after = self.snapshot()
        for k, v in before.items():
            self.assertEqual(after[k], v, k)                # nothing was deleted or reinterpreted

    def test_restoring_an_earlier_performance_build_is_a_selection_change_not_a_deletion(self):
        self.songs()
        self.lib.publish('r1', ['alpha'])
        self.lib.publish('r2', ['bravo'])
        self.lib.activate('r1')
        self.lib.activate('r2')
        self.lib.activate('r1')                            # rollback to the earlier valid build
        self.assertEqual(self.lib.selection()['active'], 'r1')
        self.assertEqual(self.lib.verify(), [])
        self.assertEqual(self.lib.collect_garbage(), [])


if __name__ == '__main__':
    unittest.main()
