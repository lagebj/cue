"""V4.2 A. Durable library: retained songs, setlists, identities, validation and unsupported formats."""
import hashlib
import json
import os
import unittest
from dataclasses import replace

from cue.domain.model import Cue, Draft, Extent, Layer, Setlist, Song, SongRevision, Termination
from cue.store import errors as E
from cue.store import layout as L
from cue.store.errors import StoreError
from cue.store.store import Store, AssetSource
from tests.storerig import Rig, add_songs_and_setlist, audio, one_cue_song, shared_for, sha


def tree_hash(root):
    h = hashlib.sha256()
    for d, dirs, files in sorted(os.walk(root)):
        dirs.sort()
        for f in sorted(files):
            p = os.path.join(d, f)
            h.update(os.path.relpath(p, root).encode())
            with open(p, 'rb') as fh:
                h.update(fh.read())
    return h.hexdigest()


class DurableLibraryTests(unittest.TestCase):
    def setUp(self):
        self.r = Rig()
        self.addCleanup(self.r.cleanup)

    def make(self):
        return self.r.store.commit_library(
            sources=[self.r.source(1), self.r.source(2), self.r.source(3)],
            edit=add_songs_and_setlist([('alpha', 'Alpha', 0), ('beta', 'Beta', 1), ('alpha', 'Alpha', 0)]))

    def test_songs_setlists_order_and_repeated_references_survive_restart(self):
        self.make()
        before = self.r.store.snapshot()
        st = self.r.reopen()
        after = st.snapshot()
        self.assertEqual(after.library, before.library)
        self.assertEqual(after.library.setlist('show').songs, ('alpha', 'beta', 'alpha'))
        self.assertEqual(after.revision, before.revision)
        self.assertEqual(after.state, 'ready')

    def test_a_retained_song_outside_every_setlist_survives_restart(self):
        self.make()

        def edit(lib, new):
            from tests.storerig import _with_song
            return _with_song(lib, one_cue_song('loose', 'Loose', new[0].asset_id))
        self.r.store.commit_library(sources=[self.r.source(9)], edit=edit)
        st = self.r.reopen()
        self.assertIn('loose', {s.song_id for s in st.snapshot().library.songs})
        self.assertNotIn('loose', st.snapshot().library.setlist('show').songs)

    def test_renaming_and_reordering_change_no_identity_and_no_content(self):
        self.make()
        cat = self.r.store.catalog
        objects = set(cat.objects)
        renamed = self.r.store.commit_library(edit=lambda lib, new: lib.rename_song('alpha', 'Alpha (live)'))
        self.assertEqual(renamed.library.song('alpha').song_id, 'alpha')
        self.assertEqual(renamed.library.song('alpha').label, 'Alpha (live)')
        self.assertEqual(set(renamed.objects), objects)
        reordered = self.r.store.commit_library(
            edit=lambda lib, new: lib.with_setlist(Setlist('show', 'Show', ('beta', 'alpha', 'alpha'))))
        self.assertEqual(reordered.library.setlist('show').songs, ('beta', 'alpha', 'alpha'))
        self.assertEqual(set(reordered.objects), objects)
        self.assertEqual(reordered.generation, cat.generation + 2)

    def test_published_revision_publication_keeps_earlier_revisions(self):
        self.make()

        def revise(lib, new):
            lib = lib.begin_revision('alpha')
            cue = Cue('alpha-c1', 'Alpha', Termination.LEGACY, (Layer('alpha-l1', new[0].asset_id, 'A', Extent.FINITE),))
            return lib.edit_draft('alpha', (cue,)).publish_draft('alpha', 'r2')
        cat = self.r.store.commit_library(sources=[self.r.source(20)], edit=revise)
        self.assertEqual([r.revision_id for r in cat.library.song('alpha').revisions], ['r1', 'r2'])
        # both revisions' assets are retained roots
        self.assertEqual(len(cat.objects), 4)

    def test_a_draft_is_persisted_and_retained(self):
        self.make()

        def draft(lib, new):
            return lib.create_draft('idea', None, ())
        cat = self.r.store.commit_library(edit=draft)
        st = self.r.reopen()
        self.assertIsNone(st.snapshot().library.song('idea').label)
        self.assertEqual(st.snapshot().library.song('idea').revisions, ())

    def test_a_draft_with_cues_persists_across_restart_and_stays_editable_without_being_published(self):
        self.make()
        aid = self.r.store.snapshot().library.assets[0].asset_id

        def cue(n):
            return Cue(f'idea-c{n}', f'Take {n}', Termination.LEGACY, (Layer(f'idea-l{n}', aid, 'A', Extent.FINITE),))
        self.r.store.commit_library(edit=lambda lib, new: lib.create_draft('idea', 'Idea', (cue(1),)))
        st = self.r.reopen()
        song = st.snapshot().library.song('idea')
        self.assertEqual((song.revisions, [c.cue_id for c in song.draft.cues]), ((), ['idea-c1']))
        st.commit_library(edit=lambda lib, new: lib.edit_draft('idea', (cue(1), cue(2))))
        st = self.r.reopen()
        self.assertEqual([c.cue_id for c in st.snapshot().library.song('idea').draft.cues], ['idea-c1', 'idea-c2'])
        self.assertNotIn('idea', st.snapshot().library.setlist('show').songs)       # outside every setlist and build
        b = st.publish_build('show')
        self.assertNotIn('idea', [e.song_id for e in st.published_build(b).build.entries])

    def test_invalid_domain_changes_are_rejected_and_nothing_is_committed(self):
        self.make()
        gen = self.r.store.snapshot().generation
        bads = [lambda lib, new: lib.with_setlist(Setlist('x', 'X', ('ghost',))),
                lambda lib, new: replace(lib, songs=lib.songs + (lib.songs[0],)),
                lambda lib, new: replace(lib, songs=(Song('bad id', 'x', ()),) + lib.songs),
                lambda lib, new: 'not a library']
        for bad in bads:
            with self.assertRaises(StoreError) as c:
                self.r.store.commit_library(edit=bad)
            self.assertEqual(c.exception.code, E.INVALID_LIBRARY)
        self.assertEqual(self.r.store.snapshot().generation, gen)
        self.assertEqual(os.listdir(os.path.join(self.r.root, 'pending')), [])
        self.assertEqual(os.listdir(os.path.join(self.r.root, 'staging')), [])

    def test_an_edit_may_not_name_content_that_is_not_stored(self):
        from cue.domain.model import Asset, ContentDigest
        with self.assertRaises(StoreError) as c:
            self.r.store.commit_library(edit=lambda lib, new: lib.with_asset(Asset('ghost', 'g.wav', ContentDigest('sha256', 'a' * 64))))
        self.assertEqual(c.exception.code, E.ASSET_UNKNOWN)

    def test_expected_generation_prevents_a_stale_writer(self):
        cat = self.make()
        with self.assertRaises(StoreError) as c:
            self.r.store.commit_library(edit=lambda lib, new: lib.rename_song('alpha', 'X'), expected_generation=cat.generation - 1)
        self.assertEqual(c.exception.code, E.REVISION_CONFLICT)
        self.r.store.commit_library(edit=lambda lib, new: lib.rename_song('alpha', 'X'), expected_generation=cat.generation)

    def test_the_snapshot_is_deeply_immutable(self):
        self.make()
        snap = self.r.store.snapshot()
        with self.assertRaises(TypeError):
            snap.objects['x'] = 1
        with self.assertRaises(AttributeError):
            snap.generation = 9
        with self.assertRaises((TypeError, AttributeError)):
            snap.library.songs[0].revisions[0].cues[0].layers[0].asset_id = 'x'
        with self.assertRaises(TypeError):
            snap.roots['x'] = ()

    def test_identities_are_opaque_uuids_for_new_assets_and_preserved_for_fixture_ids(self):
        src = self.r.source(1, asset_id='fixture-asset-1')
        cat = self.r.store.commit_library(sources=[src, self.r.source(2)])
        ids = [a.asset_id for a in cat.library.assets]
        self.assertIn('fixture-asset-1', ids)
        self.assertTrue(any(L.is_uuid(i) for i in ids))
        with self.assertRaises(StoreError):                                       # a duplicate identity is refused
            self.r.store.commit_library(sources=[self.r.source(5, asset_id='fixture-asset-1')])

    def test_reserved_future_retention_roots_are_protected_without_any_behaviour(self):
        self.make()
        cat = self.r.store.commit_library(sources=[self.r.source(30)])
        d = next(iter(set(cat.objects) - {sha(audio(i)) for i in (1, 2, 3)}))
        self.assertIn(d, cat.objects)
        cat2 = self.r.store.commit_library(extensions={('capture', 'take-1'): [d]})
        self.assertEqual(dict(cat2.extensions['capture']), {'take-1': (d,)})
        with self.assertRaises(StoreError):
            self.r.store.commit_library(extensions={('instrument', 'x'): [d]})    # not a reserved kind: not invented


class StoreOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.r = Rig()
        self.addCleanup(self.r.cleanup)

    def test_an_unrelated_directory_is_never_adopted(self):
        other = os.path.join(self.r.tmp, 'other')
        os.mkdir(other)
        with open(os.path.join(other, 'precious.txt'), 'w') as f:
            f.write('mine')
        before = tree_hash(other)
        for create in (False, True):
            with self.assertRaises(StoreError) as c:
                Store.open(other, shared_for(self.r.tmp), create=create)
            self.assertEqual(c.exception.code, E.NOT_A_STORE)
        self.assertEqual(tree_hash(other), before)

    def test_a_missing_store_is_not_created_unless_asked(self):
        with self.assertRaises(StoreError) as c:
            Store.open(os.path.join(self.r.tmp, 'nope'), shared_for(self.r.tmp))
        self.assertEqual(c.exception.code, E.NOT_A_STORE)
        self.assertFalse(os.path.exists(os.path.join(self.r.tmp, 'nope')))

    def test_a_second_owner_is_refused(self):
        with self.assertRaises(StoreError) as c:
            Store.open(self.r.root, shared_for(self.r.tmp))
        self.assertEqual(c.exception.code, E.STORE_BUSY)

    def test_initialisation_is_idempotent_and_keeps_identity(self):
        sid = self.r.store.store_id
        st = self.r.reopen()
        self.assertEqual(st.store_id, sid)
        self.assertEqual(st.state, 'ready')

    def test_an_empty_directory_is_initialised_and_a_symlink_root_is_refused(self):
        empty = os.path.join(self.r.tmp, 'empty')
        os.mkdir(empty)
        st = Store.open(empty, shared_for(self.r.tmp), create=True)
        self.assertEqual(st.state, 'ready')
        st.close()
        link = os.path.join(self.r.tmp, 'link')
        os.symlink(empty, link)
        with self.assertRaises(StoreError):
            Store.open(link, shared_for(self.r.tmp), create=True)

    def test_the_store_and_the_cache_roots_may_not_overlap(self):
        shared = shared_for(self.r.tmp)
        shared.claim('cache', os.path.join(self.r.tmp, 'cache'))
        os.makedirs(os.path.join(self.r.tmp, 'cache', 'inside'))
        with self.assertRaises(StoreError):
            Store.open(os.path.join(self.r.tmp, 'cache', 'inside'), shared, create=True)


class UnsupportedFormatTests(unittest.TestCase):
    def setUp(self):
        self.r = Rig()
        self.addCleanup(self.r.cleanup)
        self.r.store.commit_library(sources=[self.r.source(1)],
                                    edit=add_songs_and_setlist([('alpha', 'Alpha', 0)]))
        self.r.store.close()

    def newer(self, name, mutate):
        p = os.path.join(self.r.root, name)
        with open(p) as f:
            doc = json.load(f)
        mutate(doc)
        with open(p, 'w') as f:
            json.dump(doc, f)

    def test_a_newer_catalog_is_preserved_byte_for_byte_and_refused_safely(self):
        self.newer('catalog.json', lambda d: d.update(format=4))     # format 2 is the timing catalog (V4T T2), format 3 the lineage catalog (ADR 0046): 4 is the first unknown
        before = tree_hash(self.r.root)
        st = Store.open(self.r.root, shared_for(self.r.tmp))
        self.assertEqual(st.state, 'unavailable')
        self.assertIn(E.CATALOG_UNSUPPORTED, {p.code for p in st.snapshot().problems})
        for op in (lambda: st.commit_library(sources=[self.r.source(2)]), lambda: st.publish_build('show'),
                   lambda: st.activate(L.new_id(), idle=True)):
            with self.assertRaises(StoreError) as c:
                op()
            self.assertEqual(c.exception.code, E.STORE_UNAVAILABLE)
        self.assertEqual(st.collect().objects_removed, 0)
        st.close()
        self.assertEqual(tree_hash(self.r.root), before)                          # nothing deleted or rewritten

    def test_a_newer_marker_is_refused_and_untouched(self):
        self.newer('CUE-STORE', lambda d: d.update(format=7))
        before = tree_hash(self.r.root)
        st = Store.open(self.r.root, shared_for(self.r.tmp))
        self.assertEqual(st.state, 'unavailable')
        self.assertEqual(tree_hash(self.r.root), before)

    def test_an_unknown_retention_root_kind_is_unsupported_not_ignored(self):
        self.newer('catalog.json', lambda d: d['extensions'].update({'hologram': {'x': {'assets': []}}}))
        st = Store.open(self.r.root, shared_for(self.r.tmp))
        self.assertEqual(st.state, 'unavailable')
        self.assertEqual(st.collect().objects_removed, 0)

    def test_malformed_metadata_is_corrupt_and_never_recreated(self):
        p = os.path.join(self.r.root, 'catalog.json')
        with open(p) as f:
            good = f.read()
        for bad in ('{', '[]', '{"format":1}', good.replace('"generation":1', '"generation":-5'),
                    good.replace('"objects":{', '"objects":{"' + 'a' * 64 + '":{"size":1,"category":"created"},')):
            with open(p, 'w') as f:
                f.write(bad)
            before = tree_hash(self.r.root)
            st = Store.open(self.r.root, shared_for(self.r.tmp))
            self.assertEqual(st.state, 'unavailable', bad[:40])
            self.assertIn(E.CATALOG_CORRUPT, {x.code for x in st.snapshot().problems})
            st.close()
            self.assertEqual(tree_hash(self.r.root), before)                      # fail closed: no delete, no recreate


if __name__ == '__main__':
    unittest.main()
