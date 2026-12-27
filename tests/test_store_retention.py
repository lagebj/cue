"""V4.2 D. Retention roots, derived reference accounting and conservative collection, on real files."""
import os
import threading
import unittest
from types import MappingProxyType

from cue.domain.model import Setlist
from cue.store import errors as E
from cue.store import layout as L
from cue.store import schema as S
from cue.store.errors import StoreError
from cue.store.store import Store, derive_roots
from tests.storerig import Rig, add_songs_and_setlist, audio, one_cue_song, rd, shared_for, sha, _with_song


def objs(r):
    return set(os.listdir(os.path.join(r.root, 'objects')))


class RetentionTests(unittest.TestCase):
    def setUp(self):
        self.r = Rig()
        self.addCleanup(self.r.cleanup)
        self.s = self.r.store
        self.s.commit_library(sources=[self.r.source(1), self.r.source(2)],
                              edit=add_songs_and_setlist([('alpha', 'Alpha', 0), ('beta', 'Beta', 1)]))

    def roots(self, seed):
        return self.s.references()[sha(audio(seed))]

    def test_the_roots_are_derived_not_stored_and_name_every_holder(self):
        self.assertEqual(self.roots(1)[0].split(':')[0], 'asset')
        self.assertEqual({x.split(':')[0] for x in self.roots(1)}, {'asset', 'song'})
        b = self.s.publish_build('show')
        self.s.activate(b, idle=True)
        self.assertEqual({x.split(':')[0] for x in self.roots(1)}, {'asset', 'song', 'build', 'active'})
        self.assertNotIn('refcount', rd(os.path.join(self.r.root, 'catalog.json')).decode())

    def test_a_song_outside_every_setlist_survives_housekeeping(self):
        self.s.commit_library(sources=[self.r.source(9)],
                              edit=lambda lib, new: _with_song(lib, one_cue_song('loose', 'Loose', new[0].asset_id)))
        d = sha(audio(9))
        rep = self.s.collect()
        self.assertEqual(rep.objects_removed, 0)
        self.assertIn(d, objs(self.r))
        self.assertIn(f'song:loose', self.s.references()[d])

    def test_an_inactive_revision_keeps_its_assets_after_the_song_moves_on(self):
        b1 = self.s.publish_build('show')
        from cue.domain.model import Cue, Extent, Layer, Termination
        def revise(lib, new):
            lib = lib.begin_revision('alpha')
            cue = Cue('alpha-c1', 'Alpha', Termination.LEGACY, (Layer('alpha-l1', new[0].asset_id, 'A', Extent.FINITE),))
            return lib.edit_draft('alpha', (cue,)).publish_draft('alpha', 'r2')
        self.s.commit_library(sources=[self.r.source(50)], edit=revise)
        self.s.collect()
        self.assertIn(sha(audio(1)), objs(self.r))                                # r1's asset: still a root
        self.assertTrue(any(x.startswith('build:') for x in self.roots(1)))

    def test_active_and_previous_builds_are_protected_roots(self):
        b1 = self.s.publish_build('show')
        self.s.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('solo', 'Solo', ('beta',))))
        b2 = self.s.publish_build('solo')
        self.s.activate(b1, idle=True)
        self.s.activate(b2, idle=True)
        self.assertIn('previous', self.roots(1))
        self.assertIn('active', self.roots(2))
        self.assertIn('previous', self.roots(2))

    def test_a_shared_object_stays_while_any_valid_root_references_it(self):
        """A later release's catalog may drop an asset and its songs; builds, pins and extension roots still hold the
        object. (Derived from committed metadata: no counter to drift.)"""
        b1 = self.s.publish_build('show')
        cat = self.s.catalog
        d1, d2 = sha(audio(1)), sha(audio(2))
        lib = cat.library
        from dataclasses import replace
        stripped = replace(lib, songs=(), assets=(), setlists=())
        roots = derive_roots(S.Catalog(cat.store_id, cat.generation + 1, stripped, cat.objects, cat.builds, (), cat.pins and MappingProxyType({}) or MappingProxyType({})), self.s.selection)
        self.assertEqual({d for d in roots}, {d1, d2})                            # held only by the build
        self.assertEqual(set(roots[d1]), {f'build:{b1}'})
        with_pin = S.Catalog(cat.store_id, cat.generation + 1, stripped, cat.objects, (), (d1,), MappingProxyType({}))
        self.assertEqual(roots_of(with_pin)[d1], ('pin',))
        with_ext = S.Catalog(cat.store_id, 5, stripped, cat.objects, (), (), MappingProxyType({'capture': MappingProxyType({'c1': (d2,)})}))
        self.assertEqual(roots_of(with_ext)[d2], ('capture:c1',))
        self.assertNotIn(d1, roots_of(with_ext))

    def test_pins_are_roots_and_may_be_released_without_deleting_content(self):
        d = sha(audio(1))
        self.s.commit_library(pins_add=[d])
        self.assertIn('pin', self.roots(1))
        self.s.commit_library(pins_remove=[d])
        self.assertNotIn('pin', self.roots(1))
        self.assertIn(d, objs(self.r))

    def test_a_pending_transaction_protects_its_dependencies_while_it_runs(self):
        seen = {}

        def hook(name):
            if name == 'objects.durable':
                refs = self.s.references()
                seen['new'] = {d: r for d, r in refs.items() if any(x.startswith('pending:') for x in r)}
        self.s.fault = hook
        self.s.objects.fault = hook
        self.s.commit_library(sources=[self.r.source(60)])
        self.assertEqual(list(seen['new']), [sha(audio(60))])
        self.assertEqual(self.s.snapshot().pending, ())

    def test_an_unreferenced_orphan_is_collected_only_when_every_root_is_understood(self):
        orphan = os.path.join(self.r.root, 'objects', sha(b'orphan'))
        with open(orphan, 'wb') as f:
            f.write(b'orphan')
        rep = self.s.collect()
        self.assertEqual(rep.objects_removed, 1)
        self.assertFalse(os.path.exists(orphan))
        self.assertEqual(self.s.verify(), [])

    def test_collection_stops_when_any_root_cannot_be_understood(self):
        b = self.s.publish_build('show')
        orphan = os.path.join(self.r.root, 'objects', sha(b'orphan'))
        with open(orphan, 'wb') as f:
            f.write(b'orphan')
        p = os.path.join(self.r.root, 'builds', b + '.json')
        os.chmod(p, 0o644)
        with open(p, 'ab') as f:
            f.write(b' ')
        st = self.r.reopen()
        rep = st.collect()
        self.assertEqual((rep.objects_removed, bool(rep.collection_refused)), (0, True))
        self.assertTrue(os.path.exists(orphan))                                   # potentially protected: preserved
        self.assertTrue(set(sha(audio(i)) for i in (1, 2)) <= objs(self.r))

    def test_retained_content_is_never_removed_by_age_inactivity_or_absence_from_a_setlist(self):
        for _ in range(3):
            self.s.collect()
        self.s.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('show', 'Show', ('alpha',))))   # beta leaves the setlist
        self.s.collect()
        self.assertEqual({sha(audio(1)), sha(audio(2))}, objs(self.r))
        self.assertIn('beta', {x.song_id for x in self.s.snapshot().library.songs})

    def test_concurrent_operations_never_lose_or_expose_partial_state(self):
        errors = []
        stop = threading.Barrier(5)

        def worker(k):
            try:
                stop.wait()
                for i in range(6):
                    if k == 0:
                        self.s.collect()
                    elif k == 1:
                        self.s.publish_build('show')
                    else:
                        self.s.commit_library(sources=[self.r.source(200 + k * 10 + i)])
            except StoreError as e:
                errors.append(e.code)
            except Exception as e:        # pragma: no cover - a failure of the test itself
                errors.append(repr(e))
        ts = [threading.Thread(target=worker, args=(k,)) for k in range(5)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(60)
        self.assertFalse(any(t.is_alive() for t in ts))
        self.assertEqual(errors, [])
        self.assertEqual(self.s.verify(), [])
        self.assertEqual(self.s.snapshot().pending, ())
        self.assertEqual(len(self.s.snapshot().builds), 6)
        self.assertEqual(len(objs(self.r)), 2 + 3 * 6)
        st = self.r.reopen()
        self.assertEqual((st.state, st.verify()), ('ready', []))


def roots_of(cat):
    return derive_roots(cat, None)


if __name__ == '__main__':
    unittest.main()
