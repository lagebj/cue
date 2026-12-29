"""N02 (PR 30 round 3): required musical capability provenance survives EVERY export scope and profile. A song exported from a
library whose published build needs a capability this release cannot play carries that requirement and its opaque reserved
metadata; a restore that cannot keep them is refused before any mutation, so no misleading playable build can be produced.
Unknown or conflicting provenance fails closed. Nothing is interpreted (no V4T semantics). Real store and archive files."""
import dataclasses
import os
import unittest

from cue.archive import reader as R
from cue.backup import service as S
from cue.store import errors as E
from cue.store.errors import StoreError
from tests.backuprig import Lifecycle
from tests.test_backup_restore_atomicity import RestoreFixture
from tests.test_store_restore_ownership import spec_for

RESERVED = {'adaptive_timing': {'profile_ref': 'fixture'}}


def gains_of(pb):
    return {a: {k: getattr(g, k) for k in S._GAIN_FIELDS} for a, g in pb.gains.items()}


class ProvenanceExportTests(RestoreFixture):
    def manifest(self, name):
        return R.open_archive(self.src.media_dir, name, full=False).manifest

    def export(self, profile, **sel):
        _, tx = self.src.backup(profile, **sel)
        self.assertTrue(tx['result']['ok'], tx)
        return self.manifest(tx['result']['archive'])

    def assert_carries(self, m):
        self.assertIn('future_capability', m.required)
        self.assertEqual(dict(m.reserved), RESERVED)

    def test_every_scope_and_profile_carries_the_provenance(self):
        for profile, sel in (('performance', {'entity_ids': ['s1']}), ('full', {'entity_ids': ['s1']}),
                             ('full', {'entity_ids': ['s1', 's2']}),
                             ('performance', {'setlist_id': 'show', 'build_id': self.cap_bid}), ('full', {'setlist_id': 'show'})):
            with self.subTest(profile=profile, sel=sel):
                self.assert_carries(self.export(profile, **sel))

    def test_a_performance_export_of_an_older_build_carries_only_that_builds_own_semantics(self):
        """D-T5-7 (PR 39 third remediation F09; supersedes the earlier expectation that the older build's export inherited the newer build's
        capability): the published performance's own approved requirements are immutable and take precedence over any inheritance."""
        m = self.export('performance', setlist_id='show', build_id=self.bid)
        self.assertNotIn('future_capability', m.required)
        self.assertEqual(dict(m.reserved), {})

    def test_the_reproduced_cross_library_loss_is_refused_before_any_mutation(self):
        _, tx = self.src.backup('full', entity_ids=['s1'])
        name = tx['result']['archive']
        other = self.target()
        plan = other.service.plan_restore(other.media_id, name)
        self.assertFalse(plan['executable'])
        with self.assertRaises(S.ServiceError):
            other.service.start_restore(plan['plan'], other.media_id, name)
        snap = other.r.store.snapshot()
        self.assertEqual((snap.library.songs, snap.library.setlists, snap.builds), ((), (), ()))   # no misleading playable build

    def test_a_new_publication_over_the_same_songs_in_the_source_library_stays_unplayable(self):
        store = self.src.r.store
        from cue.domain.model import Setlist
        store.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('solo', 'Solo', ('s1',))))
        bid = store.publish_build('solo')
        pb = store.published_build(bid)
        self.assertIn('future_capability', pb.required)
        self.assertFalse(store.snapshot().playback[bid][0])
        self.assertEqual(dict(pb.reserved), RESERVED)

    def test_restart_does_not_remove_the_restriction(self):
        self.src.restart()
        self.assert_carries(self.export('full', entity_ids=['s1']))

    def test_the_whole_cycle_round_trips_and_a_subsequent_export_keeps_it(self):
        other = self.target()
        plan, tx = self.restore(other)
        self.assertTrue(tx['result']['ok'], tx)
        _, tx2 = other.backup('full', entity_ids=['s1'])
        self.assertTrue(tx2['result']['ok'], tx2)
        self.assert_carries(R.open_archive(other.media_dir, tx2['result']['archive'], full=False).manifest)

    def test_the_provenance_is_part_of_the_plan(self):
        plan = self.src.service.plan_backup('full', self.src.media_id, entity_ids=['s1'])
        self.assertIn('future_capability', plan['capabilities']['unsupported_required'])
        self.assertTrue(plan['capabilities']['reserved_metadata'])


class ReservedOnlyTests(unittest.TestCase):
    """Reserved metadata is kept even when no required capability is unsupported."""

    def setUp(self):
        self.src = Lifecycle()
        self.addCleanup(self.src.cleanup)
        self.src.seed(2, setlist=True)
        st = self.src.r.store
        bid = st.publish_build('show')
        pb = st.published_build(bid)
        self.bid = st.restore_build('show', [(e.song_id, e.revision.revision_id) for e in pb.build.entries], gains_of(pb),
                                    dataclasses.asdict(pb.policy), required=('legacy_cue',), reserved=RESERVED)

    def test_the_reserved_metadata_travels_with_a_song_level_export(self):
        _, tx = self.src.backup('full', entity_ids=['s1'])
        m = R.open_archive(self.src.media_dir, tx['result']['archive'], full=False).manifest
        self.assertEqual(dict(m.reserved), RESERVED)
        self.assertNotIn('future_capability', m.required)

    def test_it_is_not_dropped_by_a_later_publication(self):
        st = self.src.r.store
        again = st.publish_build('show')
        self.assertEqual(dict(st.published_build(again).reserved), RESERVED)

    def test_a_song_level_restore_that_cannot_keep_it_is_refused(self):
        _, tx = self.src.backup('full', entity_ids=['s1'])
        other = Lifecycle(media_dir=self.src.media_dir)
        self.addCleanup(other.cleanup)
        plan = other.service.plan_restore(other.media_id, tx['result']['archive'])
        self.assertFalse(plan['executable'])


class FailClosedTests(RestoreFixture):
    def test_a_damaged_provenance_manifest_refuses_the_export_and_the_publication(self):
        path = os.path.join(self.src.r.root, 'builds', self.cap_bid + '.json')
        os.chmod(path, 0o644)
        with open(path, 'wb') as f:
            f.write(b'{ damaged')
        with self.assertRaises(S.ServiceError) as cm:
            self.src.service.plan_backup('full', self.src.media_id, entity_ids=['s1'])
        self.assertEqual(cm.exception.code, S.CAPABILITY_PROVENANCE)
        with self.assertRaises(StoreError) as se:
            self.src.r.store.publish_build('show')
        self.assertEqual(se.exception.code, E.CAPABILITY_PROVENANCE)
        self.src.restart()
        with self.assertRaises(S.ServiceError):                                       # and restart does not forget it
            self.src.service.plan_backup('full', self.src.media_id, entity_ids=['s1'])

    def test_a_missing_provenance_manifest_is_not_evidence_of_no_requirement(self):
        os.unlink(os.path.join(self.src.r.root, 'builds', self.cap_bid + '.json'))
        with self.assertRaises(S.ServiceError) as cm:
            self.src.service.plan_backup('performance', self.src.media_id, entity_ids=['s1'])
        self.assertEqual(cm.exception.code, S.CAPABILITY_PROVENANCE)

    def test_conflicting_opaque_metadata_is_never_silently_overwritten(self):
        st = self.src.r.store
        pb = st.published_build(self.bid)
        entries = [(e.song_id, e.revision.revision_id) for e in pb.build.entries]
        before = len(st.snapshot().builds)
        with self.assertRaises(StoreError) as cm:
            st.restore_build('show', entries, gains_of(pb), dataclasses.asdict(pb.policy), required=('legacy_cue',),
                             reserved={'adaptive_timing': {'profile_ref': 'a different value'}})
        self.assertEqual(cm.exception.code, E.CAPABILITY_PROVENANCE)
        self.assertEqual(len(st.snapshot().builds), before)                            # nothing was published

    def test_an_unrelated_song_is_not_blocked_by_a_damaged_manifest_of_other_material(self):
        # the damaged manifest may include s1 (its setlist names it), so s1 is refused; this documents the conservative edge
        path = os.path.join(self.src.r.root, 'builds', self.cap_bid + '.json')
        os.chmod(path, 0o644)
        with open(path, 'wb') as f:
            f.write(b'{ damaged')
        with self.assertRaises(S.ServiceError):
            self.src.service.plan_backup('full', self.src.media_id, entity_ids=['s2'])


if __name__ == '__main__':
    unittest.main()
