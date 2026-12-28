"""F03 (PR 30 remediation): a performance backup is of the IMMUTABLE PUBLISHED BUILD, and a restore re-creates that build
faithfully (pinned gains, policy, setlist order, exact revisions and capability metadata), through the PRODUCTION service
and store interfaces only: nothing here hand-builds an archive fixture a production service never writes.
Simulation only (no removable media)."""
import dataclasses
import unittest

from cue import normalization as N
from cue.archive import reader as R
from cue.backup import service as S
from cue.backup.service import ServiceError
from cue.store import errors as E
from tests.backuprig import Lifecycle
from tests.storerig import Rig
from tests.test_store_publication import meas


def decisions(store, pol, lufs=(-12.0, -30.0), tp=(-1.0, -10.0)):
    out = {}
    for a, seed, l, t in zip(store.catalog.library.assets, (1, 2, 3), lufs + (-14.0,), tp + (-2.0,)):
        out[a.asset_id] = N.decide(a.label, meas(seed, l, t), pol)
    return out


class PublishedBuildFidelityTests(unittest.TestCase):
    def setUp(self):
        self.src = Lifecycle()
        self.addCleanup(self.src.cleanup)
        self.src.seed(2, setlist=True)                          # songs s1, s2 in setlist 'show'
        self.store = self.src.r.store
        self.pol = N.NormalizationPolicy(True, -18.0, -2.0)
        self.dec = decisions(self.store, self.pol)
        self.bid = self.store.publish_build('show', policy=self.pol, decisions=self.dec)
        self.pb = self.store.published_build(self.bid)

    def export(self, **kw):
        _, tx = self.src.backup(kw.pop('profile', 'performance'), setlist_id='show', **kw)
        return tx['result']

    def isolated(self):
        other = Lifecycle(media_dir=self.src.media_dir)
        self.addCleanup(other.cleanup)
        return other

    def restore(self, other, archive):
        plan = other.service.plan_restore(other.media_id, archive)
        other.service.start_restore(plan['plan'], other.media_id, archive)
        return plan, other.service.status()['transaction']['result']

    def mutate_everything_after_publication(self):
        self.store.commit_library(edit=lambda lib, new: lib.begin_revision('s1').publish_draft('s1', 'r2').rename_song('s2', 'Renamed'))
        self.store.commit_library(edit=lambda lib, new: lib.with_setlist(dataclasses.replace(lib.setlist('show'), songs=('s2',))))

    # -- the published build, not the mutable library, is exported ---------------------------------------------------------
    def test_the_export_is_the_published_build_even_after_the_library_and_setlist_changed(self):
        self.mutate_everything_after_publication()
        r = self.export()
        m = R.open_archive(self.src.media_dir, r['archive']).manifest
        self.assertEqual(m.build.build_id, self.bid)
        self.assertEqual([x.song_id for x in m.songs], ['s1', 's2'])                      # the setlist as published
        self.assertEqual([s.revisions[-1].revision_id for s in m.library.songs],
                         [e.revision.revision_id for e in self.pb.build.entries])            # NOT revision r2
        self.assertEqual(m.library.song('s2').label, self.pb.snapshot.song('s2').label)   # NOT 'Renamed'
        self.assertEqual(m.library.setlists[0].songs, ('s1', 's2'))

    def test_pinned_gains_policy_and_capabilities_are_the_builds_own(self):
        r = self.export()
        m = R.open_archive(self.src.media_dir, r['archive']).manifest
        self.assertEqual(set(m.gains), set(self.pb.gains))
        for aid, g in m.gains.items():
            self.assertEqual(g['gain_db'], self.pb.gains[aid].gain_db)
            self.assertEqual(g['policy_revision'], self.pol.revision)
        self.assertLess(min(g['gain_db'] for g in m.gains.values()), 0)                      # non-default pinned gain
        self.assertEqual(m.build.policy['target_lufs'], -18.0)
        self.assertEqual(tuple(m.required), tuple(self.pb.required))

    def test_a_setlist_without_a_published_build_cannot_be_exported_as_a_performance(self):
        other = Lifecycle()
        self.addCleanup(other.cleanup)
        other.seed(2, setlist=True, publish=False)              # retained and arranged, never published
        with self.assertRaises(ServiceError) as cm:
            other.service.plan_backup('performance', other.media_id, setlist_id='show')
        self.assertEqual(cm.exception.code, S.BUILD_REQUIRED)
        other.service.plan_backup('full', other.media_id, setlist_id='show')              # a project export needs no build

    def test_a_build_published_between_plan_and_execution_voids_the_plan(self):
        plan = self.src.service.plan_backup('performance', self.src.media_id, setlist_id='show')
        self.store.publish_build('show', policy=self.pol, decisions=self.dec)             # a newer immutable build exists
        with self.assertRaises(ServiceError) as cm:
            self.src.service.start_backup(plan['plan'], 'performance', self.src.media_id, setlist_id='show')
        self.assertEqual(cm.exception.code, S.PLAN_STALE)
        self.assertEqual(self.src.archives(), [])

    def test_a_named_older_build_is_exported_not_the_newest(self):
        second = self.store.publish_build('show', policy=self.pol, decisions=self.dec)
        _, tx = self.src.backup('performance', setlist_id='show', build_id=self.bid)
        m = R.open_archive(self.src.media_dir, tx['result']['archive']).manifest
        self.assertEqual(m.build.build_id, self.bid)
        self.assertNotEqual(m.build.build_id, second)

    # -- end to end: export, restore, restart, verify, export again ---------------------------------------------------------
    def test_a_complete_cycle_preserves_the_approved_performance_across_restore_restart_and_a_second_export(self):
        self.mutate_everything_after_publication()
        first = self.export()
        other = self.isolated()
        plan, res = self.restore(other, first['archive'])
        self.assertTrue(res['ok'])
        self.assertEqual(plan['build']['identity'], 'kept')
        self.assertFalse(res['activated'])
        self.assertIsNone(other.r.store.snapshot().active)                          # restore never activates
        other.restart()                                                           # restart the store
        st = other.r.store
        snap = st.snapshot()
        rec = next(b for b in snap.builds)
        self.assertEqual(rec.build_id, self.bid)                                    # the build identity is preserved
        got = st.published_build(rec.build_id)
        self.assertEqual({a: g.gain_db for a, g in got.gains.items()}, {a: g.gain_db for a, g in self.pb.gains.items()})
        self.assertEqual(got.policy, self.pb.policy)
        self.assertEqual([(e.song_id, e.revision.revision_id) for e in got.build.entries],
                         [(e.song_id, e.revision.revision_id) for e in self.pb.build.entries])
        self.assertEqual(got.required, self.pb.required)
        # exported again from the restored machine: same pinned content and metadata
        _, tx = other.backup('performance', setlist_id=snap.library.setlists[0].setlist_id)
        m2 = R.open_archive(other.media_dir, tx['result']['archive']).manifest
        m1 = R.open_archive(self.src.media_dir, first['archive']).manifest
        self.assertEqual(m2.build.build_id, m1.build.build_id)
        self.assertEqual({a: g['gain_db'] for a, g in m2.gains.items()}, {a: g['gain_db'] for a, g in m1.gains.items()})
        self.assertEqual(m2.closure, m1.closure)

    def test_restore_into_a_library_that_already_holds_the_build_makes_a_new_build_and_keeps_the_old(self):
        first = self.export()
        plan, res = self.restore(self.src, first['archive'])
        before = 2                                                                  # the seeded build and the one under test
        ids = [b.build_id for b in self.store.snapshot().builds]
        self.assertEqual(len(ids), before + 1)                                      # the original is untouched, a copy exists
        self.assertEqual(ids.count(self.bid), 1)
        self.assertEqual(plan['build']['identity'], 'new')
        self.assertEqual(self.store.published_build(self.bid).manifest_sha256, self.pb.manifest_sha256)

    def test_restore_does_not_replace_the_currently_selected_performance(self):
        self.store.activate(self.bid, idle=True)
        first = self.export()
        self.restore(self.src, first['archive'])
        self.assertEqual(self.store.snapshot().active, self.bid)

    # -- required and reserved capabilities ----------------------------------------------------------------------------------
    def _publish_with_unknown_capability(self):
        bid = self.store.restore_build('show', [(e.song_id, e.revision.revision_id) for e in self.pb.build.entries],
                                       {a: {k: getattr(g, k) for k in S._GAIN_FIELDS} for a, g in self.pb.gains.items()},
                                       dataclasses.asdict(self.pb.policy), required=('future_capability', 'legacy_cue'),
                                       reserved={'adaptive_timing': {'profile_ref': 'fixture'}})
        return bid

    def test_an_unknown_required_capability_restricts_readiness_and_is_never_dropped(self):
        bid = self._publish_with_unknown_capability()
        self.assertFalse(self.store.snapshot().playback[bid][0])
        self.assertIn('CAPABILITY_UNSUPPORTED', self.store.snapshot().playback[bid][1])
        self.src.restart()                                                        # persists across restart
        self.assertFalse(self.src.r.store.snapshot().playback[bid][0])
        _, tx = self.src.backup('performance', setlist_id='show', build_id=bid)
        m = R.open_archive(self.src.media_dir, tx['result']['archive']).manifest
        self.assertIn('future_capability', m.required)
        self.assertEqual(dict(m.reserved), {'adaptive_timing': {'profile_ref': 'fixture'}})

    def test_capability_metadata_survives_restore_restart_and_a_later_backup_and_readiness_stays_restricted(self):
        bid = self._publish_with_unknown_capability()
        _, tx = self.src.backup('performance', setlist_id='show', build_id=bid)
        other = self.isolated()
        plan, res = self.restore(other, tx['result']['archive'])
        self.assertTrue(res['ok'], res)
        other.restart()
        snap = other.r.store.snapshot()
        got = next(b for b in snap.builds)
        self.assertFalse(snap.playback[got.build_id][0])
        self.assertIn('CAPABILITY_UNSUPPORTED', snap.playback[got.build_id][1])
        pb = other.r.store.published_build(got.build_id)
        self.assertEqual(dict(pb.reserved), {'adaptive_timing': {'profile_ref': 'fixture'}})
        self.assertIn('future_capability', pb.required)
        _, tx2 = other.backup('performance', setlist_id=snap.library.setlists[0].setlist_id, build_id=got.build_id)
        m = R.open_archive(other.media_dir, tx2['result']['archive']).manifest
        self.assertEqual(dict(m.reserved), {'adaptive_timing': {'profile_ref': 'fixture'}})
        self.assertIn('future_capability', m.required)

    def test_a_partial_restore_that_would_drop_capability_metadata_is_refused_before_any_change(self):
        bid = self._publish_with_unknown_capability()
        _, tx = self.src.backup('performance', setlist_id='show', build_id=bid)
        other = self.isolated()
        before = other.r.store.snapshot().revision
        plan = other.service.plan_restore(other.media_id, tx['result']['archive'], entity_ids=['s1'])
        self.assertFalse(plan['executable'])
        with self.assertRaises(ServiceError):
            other.service.start_restore(plan['plan'], other.media_id, tx['result']['archive'], entity_ids=['s1'])
        self.assertEqual(other.r.store.snapshot().revision, before)

    def test_the_unknown_required_capability_never_becomes_supported_by_a_republish(self):
        bid = self._publish_with_unknown_capability()
        self.assertEqual(self.store.snapshot().playback[bid][0], False)
        self.assertTrue(self.store.snapshot().playback[self.bid][0])                      # the original is unaffected


if __name__ == '__main__':
    unittest.main()
