"""PR 28 review finding F04: non-destructive library transitions.

`commit_library` validates the TRANSITION from the committed catalog to the proposed one, not only the internal
consistency of the result. An ordinary editing callback must never become a removal API: retained assets, songs and
published revisions cannot be removed or rewritten, drafts cannot be silently discarded, and no content identity loses
its last retention root. A rejected transition leaves the catalog, objects, manifests and selection byte-identical.
Explicit, authorised removal and archival are V4.3 and deliberately have no bypass flag here."""
import os
import unittest
from dataclasses import replace

from cue.domain.model import Asset, Cue, ContentDigest, Draft, Extent, Layer, Setlist, Song, SongRevision, Termination
from cue.store import errors as E
from cue.store import layout as L
from cue.store import schema as S
from cue.store.errors import StoreError
from cue.store.store import Store
from tests.storerig import Rig, add_songs_and_setlist, audio, baseline, one_cue_song, rd, sha


def tree(r):
    """Every file under the store with its bytes: the whole committed state at one instant."""
    out = {}
    for base, _, files in os.walk(r.root):
        for n in files:
            p = os.path.join(base, n)
            if os.path.relpath(p, r.root) != L.LOCK:
                out[os.path.relpath(p, r.root)] = rd(p)
    return out


class Base(unittest.TestCase):
    def setUp(self):
        self.r = Rig()
        self.addCleanup(self.r.cleanup)
        self.s = self.r.store
        self.b1 = baseline(self.r)
        # a retained song outside every setlist, with an asset only it uses
        self.s.commit_library(sources=[self.r.source(5, 'solo.wav')],
                              edit=lambda lib, new: lib.with_asset(new[0]) if False else
                              self.add_song(lib, 'solo', new[0].asset_id))

    @staticmethod
    def add_song(lib, sid, asset_id):
        return replace(lib, songs=lib.songs + (one_cue_song(sid, sid.title(), asset_id),))

    def refuse(self, edit, code=E.DESTRUCTIVE_TRANSITION, **kw):
        before = tree(self.r)
        snap = (self.s.catalog.generation, self.s.selection.seq)
        with self.assertRaises(StoreError) as cm:
            self.s.commit_library(edit=edit, **kw)
        self.assertEqual(cm.exception.code, code)
        self.assertEqual(tree(self.r), before)                            # byte-identical: nothing was written
        self.assertEqual((self.s.catalog.generation, self.s.selection.seq), snap)
        self.assertEqual(self.s.verify(), [])
        return cm.exception


class RefusedTransitionTests(Base):
    def test_an_editing_callback_cannot_remove_a_retained_asset(self):
        solo_asset = next(s for s in self.s.catalog.library.songs if s.song_id == 'solo').revisions[0].cues[0].layers[0].asset_id
        e = self.refuse(lambda lib, new: replace(
            lib, songs=tuple(s for s in lib.songs if s.song_id != 'solo'),
            assets=tuple(a for a in lib.assets if a.asset_id != solo_asset)))
        self.assertTrue(any(v.startswith('ASSET_REMOVED') for v in e.detail['violations']))
        rep = self.s.collect()                                            # and collection afterwards removes nothing
        self.assertEqual(rep.objects_removed, 0)
        self.assertTrue(os.path.isfile(self.s.objects.path(sha(audio(5)))))

    def test_a_song_that_is_in_no_setlist_cannot_be_removed(self):
        e = self.refuse(lambda lib, new: replace(lib, songs=tuple(s for s in lib.songs if s.song_id != 'solo')))
        self.assertTrue(any(v.startswith('SONG_REMOVED') for v in e.detail['violations']))

    def test_removing_a_song_from_a_setlist_never_authorises_deleting_it_or_its_audio(self):
        self.s.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('show', 'Show', ('alpha',))))   # allowed
        lib = self.s.catalog.library
        self.assertEqual(sorted(s.song_id for s in lib.songs), ['alpha', 'beta', 'solo'])
        self.assertEqual(self.s.collect().objects_removed, 0)
        self.assertEqual(self.s.verify(), [])

    def test_a_published_revision_cannot_be_removed(self):
        self.s.commit_library(edit=lambda lib, new: lib.begin_revision('alpha').publish_draft('alpha', 'r2'))
        e = self.refuse(lambda lib, new: replace(lib, songs=tuple(
            replace(s, revisions=s.revisions[1:]) if s.song_id == 'alpha' else s for s in lib.songs)))
        self.assertTrue(any(v.startswith('REVISION_CHANGED') for v in e.detail['violations']))

    def test_a_published_revision_cannot_be_rewritten(self):
        def rewrite(lib, new):
            def go(s):
                if s.song_id != 'alpha':
                    return s
                rev = s.revisions[0]
                cue = replace(rev.cues[0], label='Silently changed')
                return replace(s, revisions=(replace(rev, cues=(cue,)),) + s.revisions[1:])
            return replace(lib, songs=tuple(go(s) for s in lib.songs))
        e = self.refuse(rewrite)
        self.assertTrue(any(v.startswith('REVISION_CHANGED') for v in e.detail['violations']))

    def test_content_cannot_be_replaced_under_an_existing_asset_identity(self):
        a = self.s.catalog.library.assets[0]
        other = sha(audio(6))
        self.s.commit_library(sources=[self.r.source(6, 'other.wav')])
        other = self.s.catalog.library.assets[-1].digest

        def swap(lib, new):
            return replace(lib, assets=tuple(replace(x, digest=other) if x.asset_id == a.asset_id else x for x in lib.assets))
        e = self.refuse(swap)
        self.assertTrue(any(v.startswith('ASSET_CONTENT_CHANGED') for v in e.detail['violations']))

    def test_a_draft_cannot_be_silently_discarded_but_may_become_a_published_revision(self):
        aid = self.s.catalog.library.assets[0].asset_id
        cue = Cue('idea-c1', 'Take', Termination.LEGACY, (Layer('idea-l1', aid, 'A', Extent.FINITE),))
        self.s.commit_library(edit=lambda lib, new: lib.create_draft('idea', 'Idea', (cue,)))
        e = self.refuse(lambda lib, new: replace(lib, songs=tuple(
            replace(s, draft=None) if s.song_id == 'idea' else s for s in lib.songs)))
        self.assertTrue(any(v.startswith('DRAFT_DISCARDED') for v in e.detail['violations']))
        self.s.commit_library(edit=lambda lib, new: lib.publish_draft('idea', 'r1'))     # legitimate: it is retained
        self.assertEqual(len(self.s.catalog.library.song('idea').revisions), 1)

    def test_a_destructive_change_hidden_inside_an_otherwise_valid_edit_rejects_the_whole_edit(self):
        def mixed(lib, new):
            lib = lib.rename_song('alpha', 'Alpha renamed')
            return replace(lib, songs=tuple(s for s in lib.songs if s.song_id != 'solo'))
        self.refuse(mixed)
        self.assertEqual(self.s.catalog.library.song('alpha').label, 'Alpha')       # the valid part was not committed either

    def test_a_setlist_a_published_build_was_made_from_cannot_vanish(self):
        self.refuse(lambda lib, new: replace(lib, setlists=tuple(x for x in lib.setlists if x.setlist_id != 'show')))

    def test_a_pin_cannot_be_released_unless_something_else_still_retains_the_content(self):
        d = sha(audio(5))
        self.s.commit_library(pins_add=[d])
        self.s.commit_library(pins_remove=[d])                            # the asset root still retains it: allowed
        self.assertTrue(os.path.isfile(self.s.objects.path(d)))

    def test_published_builds_are_untouched_by_any_library_edit(self):
        before = rd(os.path.join(self.r.root, L.BUILDS, self.b1 + '.json'))
        self.s.commit_library(edit=lambda lib, new: lib.rename_song('alpha', 'Renamed after publication'))
        self.assertEqual(rd(os.path.join(self.r.root, L.BUILDS, self.b1 + '.json')), before)
        self.assertEqual(self.s.catalog.build(self.b1).manifest_sha256, sha(before))


class RootReleaseTests(unittest.TestCase):
    """The generic invariant, exercised on constructed catalogs: no content identity loses its last retention root."""

    def test_releasing_the_last_root_of_a_content_identity_is_refused(self):
        r = Rig()
        self.addCleanup(r.cleanup)
        r.store.commit_library(sources=[r.source(1)])
        old = r.store.catalog
        d = next(iter(old.objects))
        held = replace(old, extensions={'capture': {'c1': (d,)}},
                       library=replace(old.library, assets=()))             # a capture is the ONLY root of the content
        released = replace(held, extensions={})
        with self.assertRaises(StoreError) as cm:
            Store._check_transition(held, released)
        self.assertEqual(cm.exception.code, E.DESTRUCTIVE_TRANSITION)
        self.assertTrue(any(v.startswith('RETENTION_ROOT_RELEASED') for v in cm.exception.detail['violations']))


class WriteReadConsistencyTests(Base):
    """What is committed must be what the store accepts on reopen: the bounds are enforced BEFORE the commit point."""

    def test_a_catalog_the_store_would_refuse_to_read_back_is_never_committed(self):
        from unittest import mock
        before = tree(self.r)
        with mock.patch('cue.store.layout.MAX_JSON_BYTES', 600):
            with self.assertRaises(StoreError) as cm:
                self.s.commit_library(edit=lambda lib, new: lib.rename_song('alpha', 'x' * 60 + 'a longer name'))
        self.assertEqual(cm.exception.code, E.LIMIT_EXCEEDED)
        self.assertEqual(tree(self.r), before)
        st = self.r.reopen()
        self.assertEqual((st.snapshot().state, st.verify()), ('ready', []))

    def test_a_build_manifest_the_store_would_refuse_is_never_published(self):
        from unittest import mock
        before = tree(self.r)
        with mock.patch('cue.store.layout.MAX_JSON_BYTES', 300):
            with self.assertRaises(StoreError) as cm:
                self.s.publish_build('show')
        self.assertEqual(cm.exception.code, E.LIMIT_EXCEEDED)
        self.assertEqual(tree(self.r), before)


class LegitimateEditTests(Base):
    def test_adding_creating_renaming_editing_and_reordering_all_work(self):
        aid = self.s.catalog.library.assets[0].asset_id
        cue = lambda n: Cue(f'idea-c{n}', f'Take {n}', Termination.LEGACY, (Layer(f'idea-l{n}', aid, 'A', Extent.FINITE),))
        steps = [
            dict(sources=[self.r.source(8, 'new.wav')]),                                          # add retained audio
            dict(edit=lambda lib, new: lib.create_draft('idea', 'Idea', (cue(1),))),               # create a draft
            dict(edit=lambda lib, new: lib.rename_song('idea', 'Idea (renamed)')),                 # rename
            dict(edit=lambda lib, new: lib.edit_draft('idea', (cue(1), cue(2)))),                  # edit the draft
            dict(edit=lambda lib, new: lib.publish_draft('idea', 'r1')),                           # append a revision
            dict(edit=lambda lib, new: lib.begin_revision('idea')),
            dict(edit=lambda lib, new: lib.with_setlist(Setlist('show', 'Show', ('beta', 'alpha', 'idea')))),   # reorder
            dict(extensions={('capture', 'c1'): [sha(audio(1))]}),                                 # a future-compatible root
            dict(pins_add=[sha(audio(2))]),
        ]
        for kw in steps:
            gen = self.s.catalog.generation
            self.s.commit_library(**kw)
            self.assertEqual(self.s.catalog.generation, gen + 1)
        self.assertEqual(self.s.verify(), [])
        st = self.r.reopen()
        self.assertEqual(st.snapshot().state, 'ready')
        self.assertEqual(st.catalog.library.song('idea').label, 'Idea (renamed)')


if __name__ == '__main__':
    unittest.main()
