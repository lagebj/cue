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


def flip(path, at=10):
    os.chmod(path, 0o600)
    data = bytearray(rd(path))
    data[at] ^= 0xFF
    with open(path, 'wb') as f:
        f.write(data)
    os.chmod(path, 0o444)


class SharedContentTests(Base):
    """PR 28 second review F06a: integrity is a property of a content identity, so damage found while inspecting one build
    invalidates every build that depends on the same content, and only those."""

    def setUp(self):
        super().setUp()
        st = self.r.store
        self.b2 = second_build(self.r)                         # same assets as b1: every digest is shared
        self.other = None
        st.commit_library(sources=[self.r.source(8, 'x.wav')],
                          edit=lambda lib, new: _with(lib, one_cue_song('solo', 'Solo', new[0].asset_id)).with_setlist(
                              Setlist('other', 'Other', ('solo',))))
        self.b3 = st.publish_build('other')                    # an unrelated healthy build
        for b in (self.b1, self.b2, self.b3):
            st.prepare(b)

    def ready(self, *builds):
        for b in builds:
            self.assertEqual(len(self.r.store.playback_plan(b)) > 0, True)

    def test_same_size_corruption_found_through_one_build_invalidates_every_dependent_build(self):
        st = self.r.store
        flip(self.obj(1))
        with self.assertRaises(StoreError):
            st.prepare(self.b2)                                 # damage detected while preparing the SECOND build
        for b in (self.b1, self.b2):
            self.refused(st, 'damaged', b)                       # the first one is no longer playable either
            self.assertEqual(row(st, b)['playback_ready'], False)
            self.assertIn(E.OBJECT_CORRUPT, row(st, b)['not_ready_because'])
        self.ready(self.b3)                                      # the unrelated healthy build is untouched

    def test_shared_missing_audio_invalidates_all_dependents_after_verify(self):
        st = self.r.store
        os.chmod(self.obj(2), 0o600)
        os.unlink(self.obj(2))
        self.assertIn(E.OBJECT_MISSING, {p.code for p in st.verify()})
        for b in (self.b1, self.b2):
            self.refused(st, 'damaged', b)
        self.ready(self.b3)

    def test_damage_found_during_activation_invalidates_the_other_prepared_builds(self):
        st = self.r.store
        flip(self.obj(1))
        with self.assertRaises(StoreError):
            st.activate(self.b2, idle=True)
        self.refused(st, 'damaged', self.b1)
        self.refused(st, 'damaged', self.b2)
        self.ready(self.b3)

    def test_damage_found_during_rollback_verification_invalidates_dependents(self):
        st = self.r.store
        st.activate(self.b2, idle=True)                          # previous = b1
        flip(self.obj(1))
        with self.assertRaises(StoreError):
            st.rollback(idle=True)
        for b in (self.b1, self.b2):
            self.refused(st, 'damaged', b)

    def test_damage_found_by_explicit_verify_invalidates_every_dependent(self):
        st = self.r.store
        flip(self.obj(1))
        self.assertIn(E.OBJECT_CORRUPT, {p.code for p in st.verify()})
        for b in (self.b1, self.b2):
            self.refused(st, 'damaged', b)
        self.ready(self.b3)

    def test_damage_to_one_of_several_shared_dependencies_is_enough(self):
        st = self.r.store
        flip(self.obj(2))
        st.verify()
        for b in (self.b1, self.b2):
            self.assertEqual(row(st, b)['playback_ready'], False)
        self.assertEqual(row(st, self.b3)['playback_ready'], True)

    def test_a_damaged_manifest_unique_to_one_build_does_not_touch_the_others(self):
        st = self.r.store
        p = os.path.join(self.r.root, L.BUILDS, self.b2 + '.json')
        os.chmod(p, 0o600)
        with open(p, 'wb') as f:
            f.write(b'{}')
        st.verify()
        self.refused(st, 'damaged', self.b2)
        self.ready(self.b1, self.b3)

    def test_a_repair_does_not_restore_historical_preparation(self):
        st = self.r.store
        os.chmod(self.obj(1), 0o600)
        good = rd(self.obj(1))
        flip(self.obj(1))
        st.verify()
        for b in (self.b1, self.b2):
            self.refused(st, 'damaged', b)
        os.chmod(self.obj(1), 0o600)
        with open(self.obj(1), 'wb') as f:                        # the operator repairs the bytes
            f.write(good)
        os.chmod(self.obj(1), 0o444)
        st.verify()                                               # a clean verification is not a preparation
        for b in (self.b1, self.b2):
            self.refused(st, 'unverified', b)
        st.prepare(self.b1)
        self.ready(self.b1)
        self.refused(st, 'unverified', self.b2)                    # b2 needs its OWN fresh preparation
        st.prepare(self.b2)
        self.ready(self.b2, self.b3)

    def test_after_a_restart_nothing_is_ready_and_known_damage_is_found_again(self):
        flip(self.obj(1))
        st = self.r.reopen()
        for b in (self.b1, self.b2, self.b3):
            self.refused(st, 'unverified', b)                      # same-size damage is unknown until hashed
        st.prepare(self.b3)
        self.ready(self.b3)
        with self.assertRaises(StoreError):
            st.prepare(self.b1)
        self.refused(st, 'damaged', self.b2)                       # propagated from b1's preparation


class UncertainSelectionTests(Base):
    """PR 28 second review F06b: durability of the selection is a prerequisite of performance readiness. A prepared build
    is not an authorised active performance; neither a selected nor a named request may bypass an unresolved selection."""

    def uncertain_activation(self):
        from tests.storerig import Hook
        self.hook = Hook()
        self.r.cleanup()
        self.r = Rig(fault=self.hook)
        self.addCleanup(self.r.cleanup)
        self.b1 = baseline(self.r)
        self.b2 = second_build(self.r)
        st = self.r.store
        st.prepare(self.b2)
        self.hook.arm('selection.renamed')
        with self.assertRaises(StoreError) as cm:
            st.activate(self.b2, idle=True)
        self.assertEqual(cm.exception.code, E.COMMIT_UNCERTAIN)
        self.hook.disarm()
        return st

    def not_ready(self, st, build_id=None):
        with self.assertRaises(StoreError) as cm:
            st.playback_plan(build_id)
        self.assertEqual(cm.exception.code, E.PLAYBACK_NOT_READY)
        self.assertEqual(cm.exception.detail['state'], 'unreconciled')
        self.assertIn('SELECTION_UNRECONCILED', cm.exception.detail['reasons'])

    def test_an_uncertain_activation_is_not_performance_ready(self):
        st = self.uncertain_activation()
        self.assertEqual(st.selection.active, self.b2)                             # visible ...
        self.not_ready(st)                                                          # ... but not advertised or playable
        self.not_ready(st, self.b2)                                                 # a named request cannot bypass it
        r = row(st, self.b2)
        self.assertEqual((r['prepared'], r['playback_ready']), (False, False))
        self.assertIn('SELECTION_UNRECONCILED', r['not_ready_because'])
        self.assertTrue(library_view(st.snapshot())['unreconciled_commit'])
        self.assertEqual(st.selection.previous, self.b1)                            # no alternative performance was chosen

    def test_a_valid_prepared_candidate_that_is_not_the_confirmed_selection_stays_inspectable(self):
        st = self.uncertain_activation()
        self.assertEqual(len(st.playback_plan(self.b1)), 2)                         # a named, non-selected build: inspection

    def test_an_uncertain_rollback_is_not_performance_ready(self):
        from tests.storerig import Hook
        self.hook = Hook()
        self.r.cleanup()
        self.r = Rig(fault=self.hook)
        self.addCleanup(self.r.cleanup)
        self.b1 = baseline(self.r)
        self.b2 = second_build(self.r)
        st = self.r.store
        st.activate(self.b2, idle=True)
        self.hook.arm('selection.renamed')
        with self.assertRaises(StoreError):
            st.rollback(idle=True)
        self.hook.disarm()
        self.assertEqual(st.selection.active, self.b1)
        self.not_ready(st)
        self.not_ready(st, self.b1)

    def test_the_restriction_survives_a_restart_and_ends_only_with_reconciliation(self):
        from unittest import mock
        st = self.uncertain_activation()
        st.close()
        with mock.patch('cue.store.fsio.fsync_dir', side_effect=OSError(5, 'EIO')):
            st = self.r.reopen()
            st.prepare()                                                            # even a fresh preparation of the selection
            self.not_ready(st)
        st.reconcile()
        self.assertEqual(len(st.playback_plan()), 2)                                # confirmed and prepared: ready again
        self.assertTrue(row(st, self.b2)['playback_ready'])

    def test_a_healthy_durably_selected_build_is_ready_in_ordinary_conditions(self):
        self.assertEqual(len(self.r.store.playback_plan()), 2)
        self.assertTrue(row(self.r.store, self.b1)['playback_ready'])
        self.assertFalse(library_view(self.r.store.snapshot())['unreconciled_commit'])


class V1PlaybackUnaffectedTests(unittest.TestCase):
    def test_no_runtime_module_depends_on_the_store_or_its_readiness(self):
        import pathlib
        offenders = []
        for p in pathlib.Path('cue').rglob('*.py'):
            if {'store', 'archive', 'backup', 'media'} & set(p.parts) or p.name == 'storage_capability.py':
                continue
            with open(p, encoding='utf-8') as f:
                text = f.read()
            if 'cue.store' in text or 'from .store' in text or 'from ..store' in text:
                offenders.append(str(p))
        self.assertEqual(offenders, [])


if __name__ == '__main__':
    unittest.main()
