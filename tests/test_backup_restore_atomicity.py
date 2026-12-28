"""R04 (PR 30 round 2): restoring a setlist restores the complete approved performance in ONE commit: the songs, the setlist
and the published build (pinned gains, revision selection, order, required and reserved capability metadata) become visible
together or not at all, at every failure and crash boundary. An unknown required capability can never be lost indirectly
(republishing, editing, copying, restarting, exporting again). Simulation only: real store files, forked child processes
killed at the store's own fault boundaries, a directory standing in for the medium."""
import dataclasses
import os
import unittest

from cue import normalization as N
from cue.archive import reader as R
from cue.backup import service as S
from cue.store.store import Store
from tests.backuprig import Lifecycle
from tests.storerig import Hook, die_at, run_child, shared_for
from tests.test_backup_published_build import decisions


class RestoreFixture(unittest.TestCase):
    def setUp(self):
        self.src = Lifecycle()
        self.addCleanup(self.src.cleanup)
        self.src.seed(2, setlist=True)
        self.store = self.src.r.store
        self.pol = N.NormalizationPolicy(True, -18.0, -2.0)
        self.bid = self.store.publish_build('show', policy=self.pol, decisions=decisions(self.store, self.pol))
        self.pb = self.store.published_build(self.bid)
        self.cap_bid = self.store.restore_build(
            'show', [(e.song_id, e.revision.revision_id) for e in self.pb.build.entries],
            {a: {k: getattr(g, k) for k in S._GAIN_FIELDS} for a, g in self.pb.gains.items()},
            dataclasses.asdict(self.pb.policy), required=('future_capability', 'legacy_cue'),
            reserved={'adaptive_timing': {'profile_ref': 'fixture'}})
        _, tx = self.src.backup('performance', setlist_id='show', build_id=self.cap_bid)
        self.archive = tx['result']['archive']

    def target(self, fault=None):
        other = Lifecycle(media_dir=self.src.media_dir)
        self.addCleanup(other.cleanup)
        if fault is not None:
            other.service.store = other.r.reopen(fault=fault)
        return other

    def restore(self, other, **kw):
        plan = other.service.plan_restore(other.media_id, self.archive, **kw)
        other.service.start_restore(plan['plan'], other.media_id, self.archive)
        return plan, other.service.status()['transaction']

    @staticmethod
    def complete(store):
        """The invariant: the restored setlist exists iff its approved performance exists, with everything it pinned."""
        snap = store.snapshot()
        have_setlist = bool(snap.library.setlists)
        if not have_setlist:
            return (not snap.builds) and not snap.library.songs
        if len(snap.builds) != 1:
            return False
        bid = snap.builds[0].build_id
        pb = store.published_build(bid)
        return (len(snap.library.songs) == 2 and 'future_capability' in pb.required
                and dict(pb.reserved) == {'adaptive_timing': {'profile_ref': 'fixture'}}
                and len(pb.gains) == len(pb.build.assets) and snap.active is None
                and [e.song_id for e in pb.build.entries] == list(snap.library.setlists[0].songs)
                and not snap.playback[bid][0])


class AtomicRestoreTests(RestoreFixture):
    def test_the_baseline_restores_everything_together_and_never_activates(self):
        other = self.target()
        _, tx = self.restore(other)
        self.assertEqual((tx['state'], tx['result']['outcome']), ('succeeded', 'restored'))
        self.assertTrue(self.complete(other.r.store))
        self.assertEqual(len(other.r.store.snapshot().builds), 1)

    def test_a_failure_before_the_commit_point_leaves_nothing_and_a_retry_succeeds(self):
        hook = Hook()
        other = self.target(fault=hook)
        hook.arm('catalog.before')
        _, tx = self.restore(other)
        self.assertEqual(tx['state'], 'failed')
        self.assertTrue(hook.fired)
        snap = other.r.store.snapshot()
        self.assertEqual((snap.library.songs, snap.library.setlists, snap.builds), ((), (), ()))
        self.assertEqual(os.listdir(os.path.join(other.r.root, 'builds')), [])        # no orphan manifest
        hook.disarm()
        _, tx = self.restore(other)
        self.assertEqual(tx['state'], 'succeeded')
        self.assertTrue(self.complete(other.r.store))

    def test_every_crash_boundary_of_the_commit_is_all_or_nothing_after_restart(self):
        probe = Hook()
        other = self.target(fault=probe)
        self.restore(other)
        boundaries = []
        for n in probe.log:                                      # every announced boundary of a real restoration, in order
            if n not in boundaries:
                boundaries.append(n)
        self.assertIn('catalog.before', boundaries)
        checked = 0
        for b in boundaries:
            with self.subTest(boundary=b):
                victim = self.target()
                plan = victim.service.plan_restore(victim.media_id, self.archive)
                victim.r.store.close()
                root, tmp = victim.r.root, victim.r.tmp

                def child():
                    victim.service.store = Store.open(root, shared_for(tmp), fault=die_at(b))
                    victim.service.start_restore(plan['plan'], victim.media_id, self.archive)
                code = run_child(child)
                st = Store.open(root, shared_for(tmp))
                victim.service.store = st
                self.addCleanup(st.close)
                self.assertTrue(self.complete(st), (b, code))
                self.assertIn(code, (0, 9), b)
                if os.path.isdir(os.path.join(root, 'builds')):
                    named = {x.build_id + '.json' for x in st.snapshot().builds}
                    self.assertLessEqual({n for n in os.listdir(os.path.join(root, 'builds'))}, named, b)   # no orphan
                checked += 1
        self.assertGreater(checked, 5)

    def test_a_partial_restore_that_would_drop_the_capability_metadata_is_refused_before_any_change(self):
        other = self.target()
        plan = other.service.plan_restore(other.media_id, self.archive, entity_ids=['s1'])
        with self.assertRaises(S.ServiceError):
            other.service.start_restore(plan['plan'], other.media_id, self.archive, entity_ids=['s1'])
        self.assertEqual(other.r.store.snapshot().library.songs, ())

    def test_a_partial_restore_of_an_ordinary_performance_says_it_did_not_restore_the_performance(self):
        ordinary = Lifecycle()                      # a library whose songs were never in a build with unsupported requirements
        self.addCleanup(ordinary.cleanup)
        ordinary.seed(2, setlist=True)
        _, tx = ordinary.backup('performance', setlist_id='show')
        plain = tx['result']['archive']
        other = Lifecycle(media_dir=ordinary.media_dir)
        self.addCleanup(other.cleanup)
        plan = other.service.plan_restore(other.media_id, plain, entity_ids=['s1'])
        other.service.start_restore(plan['plan'], other.media_id, plain, entity_ids=['s1'])
        res = other.service.status()['transaction']['result']
        self.assertEqual((res['outcome'], res['build'], res['build_omitted']), ('restored_without_build', None, 'partial_selection'))
        self.assertIn('NOT re-created', res['build_note'])
        self.assertEqual(other.r.store.snapshot().builds, ())


class CapabilityPreservationTests(RestoreFixture):
    def restored(self):
        other = self.target()
        self.restore(other)
        return other, other.r.store

    def required_of(self, store, bid):
        return store.published_build(bid).required

    def test_republishing_the_restored_setlist_keeps_the_unknown_requirement(self):
        other, st = self.restored()
        new = st.publish_build(st.snapshot().library.setlists[0].setlist_id)
        self.assertIn('future_capability', self.required_of(st, new))
        self.assertEqual(dict(st.published_build(new).reserved), {'adaptive_timing': {'profile_ref': 'fixture'}})
        self.assertFalse(st.snapshot().playback[new][0])
        self.assertIn('CAPABILITY_UNSUPPORTED', st.snapshot().playback[new][1])

    def test_editing_a_restored_song_and_republishing_cannot_clear_it(self):
        other, st = self.restored()
        sl = st.snapshot().library.setlists[0]
        sid = sl.songs[0]
        st.commit_library(edit=lambda lib, new: lib.begin_revision(sid).publish_draft(sid, 'edited-1'))
        sl = st.snapshot().library.setlists[0]
        new = st.publish_build(sl.setlist_id)
        self.assertIn('future_capability', self.required_of(st, new))
        self.assertFalse(st.snapshot().playback[new][0])

    def test_restarting_does_not_clear_it(self):
        other, st = self.restored()
        new = st.publish_build(st.snapshot().library.setlists[0].setlist_id)
        other.restart()
        st = other.r.store
        self.assertIn('future_capability', self.required_of(st, new))
        self.assertTrue(all(not v[0] for v in st.snapshot().playback.values()))

    def test_exporting_the_restored_material_again_carries_it(self):
        other, st = self.restored()
        sl = st.snapshot().library.setlists[0]
        new = st.publish_build(sl.setlist_id)
        _, tx = other.backup('performance', setlist_id=sl.setlist_id, build_id=new)
        m = R.open_archive(other.media_dir, tx['result']['archive']).manifest
        self.assertIn('future_capability', m.required)
        self.assertEqual(dict(m.reserved), {'adaptive_timing': {'profile_ref': 'fixture'}})

    def test_restoring_it_again_as_a_copy_into_the_same_library_keeps_it(self):
        other, st = self.restored()
        self.restore(other)                                       # conflicts: restored as copies
        for b in st.snapshot().builds:
            self.assertIn('future_capability', self.required_of(st, b.build_id))


if __name__ == '__main__':
    unittest.main()
