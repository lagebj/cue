"""PR 28 review finding F06: playback SUPPORT is not playback READINESS.

Four independent facts are kept apart and each has a stable reason:
  A. format support  - can the existing engine represent this build (composite scheduling is V5);
  B. integrity       - are the manifest and the asset closure valid;
  C. preparation     - has the build passed closure verification IN THIS SESSION (history proves nothing);
  D. availability    - is the operation implemented and authorised in this milestone.
A damaged, unverified or unsupported build never yields a usable playback plan. Preparation hashes (management or
startup time); `playback_plan` itself reads memory only, so no hashing or scanning can reach a playback path. One damaged
build never invalidates an unrelated valid one. Real files on a real temporary filesystem."""
import os
import unittest
from dataclasses import replace

from cue.domain.model import Cue, Extent, Layer, Setlist, SongRevision, Termination
from cue.store import errors as E
from cue.store import layout as L
from cue.store.errors import StoreError
from cue.store.view import library_view
from tests.storerig import Rig, audio, baseline, one_cue_song, rd, second_build


def row(st, bid):
    return next(b for b in library_view(st.snapshot())['builds'] if b['build_id'] == bid)


class Base(unittest.TestCase):
    def setUp(self):
        self.r = Rig()
        self.addCleanup(self.r.cleanup)
        self.b1 = baseline(self.r)

    def obj(self, seed):
        from tests.storerig import sha
        return self.r.store.objects.path(sha(audio(seed)))

    def damaged_then_reopen(self, mutate):
        self.r.store.close()
        mutate()
        return self.r.reopen()

    def refused(self, st, state, bid=None):
        with self.assertRaises(StoreError) as cm:
            st.playback_plan(bid)
        self.assertEqual(cm.exception.code, E.PLAYBACK_NOT_READY)
        self.assertEqual(cm.exception.detail['state'], state)
        return cm.exception


class DamageAfterReopenTests(Base):
    def test_a_missing_asset_of_the_active_build_is_supported_in_format_but_never_ready(self):
        def go():
            os.chmod(self.obj(1), 0o600)
            os.unlink(self.obj(1))
        st = self.damaged_then_reopen(go)
        self.assertIn(E.OBJECT_MISSING, {p.code for p in st.snapshot().problems})
        r = row(st, self.b1)
        self.assertTrue(r['playback_supported'])                                 # A: the engine could represent it ...
        self.assertEqual((r['integrity'], r['prepared'], r['playback_ready']), ('damaged', False, False))   # ... B, C
        self.assertIn(E.OBJECT_MISSING, r['not_ready_because'])
        e = self.refused(st, 'damaged')
        self.assertNotIn('path', str(e.detail))                                    # no path to the missing file is handed out

    def test_a_resized_asset_is_damaged(self):
        def go():
            os.chmod(self.obj(1), 0o600)
            with open(self.obj(1), 'ab') as f:
                f.write(b'extra')
        st = self.damaged_then_reopen(go)
        self.assertEqual(row(st, self.b1)['integrity'], 'damaged')
        self.assertIn(E.OBJECT_SIZE, row(st, self.b1)['not_ready_because'])
        self.refused(st, 'damaged')

    def test_a_same_size_corrupted_asset_is_unverified_until_preparation_finds_it(self):
        def go():
            os.chmod(self.obj(1), 0o600)
            data = bytearray(rd(self.obj(1)))
            data[10] ^= 0xFF
            with open(self.obj(1), 'wb') as f:
                f.write(data)
        st = self.damaged_then_reopen(go)
        self.assertEqual(row(st, self.b1)['prepared'], False)                      # cheap checks cannot see it ...
        self.refused(st, 'unverified')                                              # ... and it is not trusted for that
        with self.assertRaises(StoreError) as cm:
            st.prepare()                                                            # preparation hashes the closure
        self.assertEqual(cm.exception.code, E.ACTIVATION_REFUSED)
        self.assertEqual(row(st, self.b1)['integrity'], 'damaged')
        self.refused(st, 'damaged')

    def test_a_corrupt_manifest_is_damaged(self):
        def go():
            p = os.path.join(self.r.root, L.BUILDS, self.b1 + '.json')
            os.chmod(p, 0o600)
            with open(p, 'wb') as f:
                f.write(b'{}')
        st = self.damaged_then_reopen(go)
        self.assertIn(E.BUILD_CORRUPT, row(st, self.b1)['not_ready_because'])
        self.refused(st, 'damaged')


class PreparationBoundaryTests(Base):
    def test_a_successful_activation_is_not_proof_after_a_restart(self):
        st = self.r.store
        self.assertEqual(row(st, self.b1)['playback_ready'], True)                   # activated in THIS session
        st = self.r.reopen()
        self.assertEqual(st.selection.active, self.b1)                                # the selection is durable ...
        self.assertEqual(row(st, self.b1)['playback_ready'], False)                   # ... readiness is not
        self.refused(st, 'unverified')

    def test_preparation_restores_readiness_and_a_plan_reads_memory_only(self):
        st = self.r.reopen()
        res = st.prepare()
        self.assertTrue(res['prepared'])
        import unittest.mock as m
        with m.patch('os.listdir', side_effect=AssertionError('io')), m.patch('os.stat', side_effect=AssertionError('io')), \
                m.patch('builtins.open', side_effect=AssertionError('io')), \
                m.patch('cue.store.fsio.sha256_path', side_effect=AssertionError('hash')):
            plan = st.playback_plan()
        self.assertEqual([p.song_id for p in plan], ['alpha', 'beta'])

    def test_a_repaired_closure_is_ready_again_only_after_verification(self):
        self.r.store.close()
        os.chmod(self.obj(1), 0o600)
        good = rd(self.obj(1))
        os.unlink(self.obj(1))
        st = self.r.reopen()
        self.refused(st, 'damaged')
        with open(self.obj(1), 'wb') as f:                                            # the operator restores the bytes
            f.write(good)
        os.chmod(self.obj(1), 0o444)
        self.refused(st, 'damaged')                                                     # still not trusted by itself
        st.prepare()
        self.assertEqual(len(st.playback_plan()), 2)

    def test_later_detected_corruption_invalidates_readiness(self):
        st = self.r.store
        self.assertEqual(len(st.playback_plan()), 2)
        os.chmod(self.obj(2), 0o600)
        data = bytearray(rd(self.obj(2)))
        data[5] ^= 1
        with open(self.obj(2), 'wb') as f:
            f.write(data)
        self.assertIn(E.OBJECT_CORRUPT, {p.code for p in st.verify()})               # an explicit full verification finds it
        self.refused(st, 'damaged')

    def test_a_valid_but_unprepared_build_is_not_ready(self):
        b2 = second_build(self.r)
        self.assertEqual(row(self.r.store, b2)['prepared'], False)
        self.refused(self.r.store, 'unverified', b2)
        self.r.store.prepare(b2)
        self.assertEqual(len(self.r.store.playback_plan(b2)), 2)


class IsolationTests(Base):
    def test_one_damaged_build_does_not_invalidate_an_unrelated_valid_one(self):
        # b2 is built from a setlist that does not use alpha's audio
        self.r.store.commit_library(sources=[self.r.source(8, 'x.wav')],
                                    edit=lambda lib, new: _with(lib, one_cue_song('solo', 'Solo', new[0].asset_id)).with_setlist(
                                        Setlist('other', 'Other', ('solo',))))
        b2 = self.r.store.publish_build('other')
        self.r.store.activate(b2, idle=True)
        self.r.store.close()
        os.chmod(self.obj(1), 0o600)
        os.unlink(self.obj(1))
        st = self.r.reopen()
        self.assertEqual(row(st, self.b1)['integrity'], 'damaged')
        self.assertEqual(row(st, b2)['integrity'], 'intact_or_unverified')
        st.prepare(b2)
        self.assertEqual(len(st.playback_plan(b2)), 1)
        self.refused(st, 'damaged', self.b1)


class UnsupportedFormatTests(Base):
    def test_unsupported_cue_forms_stay_unsupported_even_when_prepared_and_intact(self):
        def comp(lib, new):
            cue = Cue('mix-c1', 'Mix', Termination.OPERATOR_ENDED,
                      (Layer('mix-l1', new[0].asset_id, 'A', Extent.FINITE), Layer('mix-l2', new[1].asset_id, 'B', Extent.INDEFINITE)))
            song = replace(one_cue_song('mix', 'Mix', new[0].asset_id), revisions=(SongRevision('r1', (cue,)),))
            return _with(lib, song).with_setlist(Setlist('composite', 'Composite', ('mix',)))
        self.r.store.commit_library(sources=[self.r.source(11), self.r.source(12)], edit=comp)
        bid = self.r.store.publish_build('composite')
        self.r.store.activate(bid, idle=True)
        r = row(self.r.store, bid)
        self.assertEqual((r['playback_supported'], r['prepared'], r['playback_ready']), (False, True, False))
        self.assertEqual(r['playback_unavailable_because'], ['COMPOSITE_SCHEDULING_UNAVAILABLE'])
        with self.assertRaises(StoreError) as cm:
            self.r.store.playback_plan()
        self.assertEqual(cm.exception.code, E.PLAYBACK_UNSUPPORTED)


def _with(lib, song):
    return replace(lib, songs=lib.songs + (song,))


class V1PlaybackUnaffectedTests(unittest.TestCase):
    def test_no_runtime_module_depends_on_the_store_or_its_readiness(self):
        import pathlib
        offenders = []
        for p in pathlib.Path('cue').rglob('*.py'):
            if 'store' in p.parts or p.name == 'storage_capability.py':
                continue
            with open(p, encoding='utf-8') as f:
                text = f.read()
            if 'cue.store' in text or 'from .store' in text or 'from ..store' in text:
                offenders.append(str(p))
        self.assertEqual(offenders, [])


if __name__ == '__main__':
    unittest.main()
