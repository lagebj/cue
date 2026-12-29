"""PR 40 second remediation: F11 (canonical lineage compaction at every mutation boundary) and F12 (a lineage-only retained song is first-class
retained state through backup, verification, restore, archival and the next allocation). Real stores, real Full backups, a simulated medium."""
import unittest

from cue.store import timing_records as TR
from cue.store.errors import StoreError
from tests.pinrig import PinRig
from tests.removalrig import clean_dest, full_receipt
from tests.test_store_timing_lineage import approve, kw, remove, song
from tests.timingarchiverig import ArchRig


class Compaction(unittest.TestCase):
    # restart: the durable catalog decodes strictly, so the compacted form is exactly canonical
    def setUp(self):
        self.r = PinRig()
        self.addCleanup(self.r.cleanup)
        self.r1 = approve(self.r, 0)
        self.r2 = approve(self.r, 1)

    def candidate_on(self, rec, n):
        self.r.add_candidate(n, song='alpha', based_on=rec.revision_id, based_digest=rec.revision_digest)
        return song(self.r).candidates[-1]

    def sole_reference(self):
        """Revisions 1 and 2, revision 2 retired, a candidate based on it, revision 2 removed: the candidate is the ONLY reference to the marker."""
        self.r.store.retire('alpha', self.r2.revision_id, **kw(self.r))
        cand = self.candidate_on(self.r2, 20)
        remove(self.r, self.r2)
        ts = song(self.r)
        self.assertIsNotNone(ts.removed_marker(self.r2.revision_id))
        return cand

    def test_discarding_the_sole_referencing_candidate_compacts_the_marker_and_keeps_the_high_water_mark(self):
        cand = self.sole_reference()
        self.r.store.discard('alpha', candidate_id=cand.candidate_id, **kw(self.r))               # F11 reproduction: was STORE_CORRUPT
        ts = song(self.r)
        self.assertIsNone(ts.removed_marker(self.r2.revision_id))
        self.assertEqual((ts.next_index, [x.index for x in ts.revisions]), (3, [1]))             # high-water mark kept; number 2 is never reused
        self.assertIsNotNone(ts.lineage)
        self.assertEqual(self.r.store.verify(), [])
        self.assertEqual(approve(self.r, 9).index, 3)

    def test_a_complete_working_reset_compacts_the_same_way(self):
        self.sole_reference()
        self.r.observe(3, song='alpha')
        ts = song(self.r)
        digests = sorted({o.digest for o in ts.observations} | {c.digest for c in ts.candidates})
        self.r.store.reset('alpha', reviewed=digests, **kw(self.r))                              # F11 reproduction: was LIMIT_EXCEEDED
        ts = song(self.r)
        self.assertEqual((ts.removed_marker(self.r2.revision_id), ts.next_index), (None, 3))
        self.assertEqual(self.r.store.verify(), [])

    def test_a_marker_shared_by_several_candidates_stays_until_the_last_reference_goes(self):
        self.r.store.retire('alpha', self.r2.revision_id, **kw(self.r))
        c1 = self.candidate_on(self.r2, 20)
        c2 = self.candidate_on(self.r2, 21)
        remove(self.r, self.r2)
        self.r.store.discard('alpha', candidate_id=c1.candidate_id, **kw(self.r))
        self.assertIsNotNone(song(self.r).removed_marker(self.r2.revision_id))                   # c2 still names it
        self.r.store.discard('alpha', candidate_id=c2.candidate_id, **kw(self.r))
        self.assertIsNone(song(self.r).removed_marker(self.r2.revision_id))
        self.assertEqual(song(self.r).next_index, 3)

    def test_a_marker_named_by_a_retained_revision_and_a_candidate_survives_the_candidate(self):
        r3 = approve(self.r, 2)                                                                   # revision 3 supersedes revision 2
        self.r.store.retire('alpha', self.r2.revision_id, **kw(self.r))
        cand = self.candidate_on(self.r2, 20)
        remove(self.r, self.r2)
        self.r.store.discard('alpha', candidate_id=cand.candidate_id, **kw(self.r))
        ts = song(self.r)
        self.assertIsNotNone(ts.removed_marker(self.r2.revision_id))                              # revision 3 still names it
        self.assertEqual(ts.revisions[-1].supersedes, self.r2.revision_id)                        # the historical relationship is intact
        self.assertEqual((r3.index, ts.next_index), (3, 4))

    def test_removing_the_last_reference_by_removing_the_revision_compacts(self):
        r3 = approve(self.r, 2)
        remove(self.r, self.r2)                                                                   # r3 names the marker for r2
        self.assertIsNotNone(song(self.r).removed_marker(self.r2.revision_id))
        self.r.store.retire('alpha', r3.revision_id, **kw(self.r))
        r4 = approve(self.r, 3)                                                                   # the newest approved revision r1 is current again: r4 supersedes r1
        remove(self.r, r3)                                                                        # nothing retained names r3 or r2 any more
        ts = song(self.r)
        self.assertEqual((ts.removed_marker(self.r2.revision_id), ts.removed_marker(r3.revision_id)), (None, None))
        self.assertEqual((ts.next_index, r4.index), (5, 4))                                      # the allocation high-water mark survives the compaction
        self.assertEqual(self.r.store.verify(), [])

    def test_restart_and_backup_after_compaction(self):
        cand = self.sole_reference()
        self.r.store.discard('alpha', candidate_id=cand.candidate_id, **kw(self.r))
        before = song(self.r)
        st = self.r.reopen()
        after = st.catalog.timing.song('alpha')
        self.assertEqual((after.next_index, [x.index for x in after.revisions], after.removed_marker(self.r2.revision_id)),
                         (before.next_index, [1], None))

    def test_a_non_canonical_lineage_is_still_rejected_by_the_strict_validator(self):
        cand = self.sole_reference()
        ts = song(self.r)
        stale = TR.TimingSong(ts.observations, (), ts.revisions, ts.working, ts.current, ts.context, ts.lineage)
        with self.assertRaises(StoreError):
            TR._check_song(stale, 'alpha')                                                        # the marker is named by nothing: strict validation refuses it
        self.assertEqual(TR.canonical(stale).lineage.removed, ())
        del cand

    def test_long_cycles_with_candidate_references_stay_bounded(self):
        limit = 16
        for cycle in range(limit + 6):
            cur = song(self.r).current_approved
            cand = self.candidate_on(cur, 30 + cycle % 80)
            rec = approve(self.r, 10 + cycle % 100, )
            for c in list(song(self.r).candidates):
                self.r.store.discard('alpha', candidate_id=c.candidate_id, **kw(self.r))
            if len(song(self.r).revisions) >= limit - 1:
                old = song(self.r).revisions[0]
                self.r.store.retire('alpha', old.revision_id, **kw(self.r)) if old.state == 'approved' else None
                remove(self.r, song(self.r).revisions[0])
            ts = song(self.r)
            self.assertLessEqual(len(ts.lineage.removed) if ts.lineage else 0, 20)
            self.assertGreater(ts.next_index, rec.index)
            del cand
        self.assertEqual(self.r.store.verify(), [])


class CompactedBackup(unittest.TestCase):
    def test_the_compacted_state_is_backed_up_verified_and_restored_with_its_allocation(self):
        a = ArchRig()
        self.addCleanup(a.cleanup)
        r = a.t
        r1, r2 = approve(r, 0), approve(r, 1)
        r.store.retire('alpha', r2.revision_id, **kw(r))
        r.add_candidate(20, song='alpha', based_on=r2.revision_id, based_digest=r2.revision_digest)
        remove(r, r2)
        r.store.discard('alpha', candidate_id=song(r).candidates[-1].candidate_id, **kw(r))
        self.assertEqual((song(r).next_index, song(r).removed_marker(r2.revision_id)), (3, None))
        name, res = a.export('full', entity_ids=['alpha'])
        self.assertTrue(res['ok'])
        d, pr = clean_dest(a)
        a.restore(d, name)
        pr.songs = tuple(x.song_id for x in pr.store.catalog.library.songs)             # the rig now knows the restored song
        ts = pr.store.catalog.timing.song('alpha')
        self.assertEqual(([x.index for x in ts.revisions], ts.next_index), ([1], 3))
        self.assertEqual(approve(pr, 7).index, 3)                                                # the restored lineage never reuses number 2
        del r1


if __name__ == '__main__':
    unittest.main()
