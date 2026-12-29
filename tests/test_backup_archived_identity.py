"""PR 40 second remediation, F13: after a complete local archival, an OLDER archive of the same song identity must not silently restore the revisions
that were deliberately removed. Real archival (tombstones), real archives on a simulated medium, real restore planning and execution. No hardware."""
import json
import unittest
from unittest import mock

from cue.domain.model import Setlist
from cue.store import evidence as EV
from tests.removalrig import clean_dest, current_receipt
from tests.test_store_timing_lineage import approve, kw, song
from tests.timingarchiverig import ArchRig


class Base(unittest.TestCase):
    def setUp(self):
        self.a = ArchRig()
        self.addCleanup(self.a.cleanup)
        self.t, self.st = self.a.t, self.a.t.store
        self.r1, self.r2 = approve(self.t, 0), approve(self.t, 1)
        self.A, _ = self.a.export('full', entity_ids=['alpha'])                                 # Backup A: revisions 1 and 2
        self.rid_a = current_receipt(self.t)
        self.st.remove_revision('alpha', self.r1.revision_id, reviewed=[self.r1.revision_digest, self.r1.profile_digest], covered_by=self.rid_a, **kw(self.t))
        self.B, _ = self.a.export('full', entity_ids=['alpha'])                                 # Backup B: the lineage after the removal
        self.rid_b = current_receipt(self.t)
        self.st.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('both', 'AB', ())), expected_generation=self.st.catalog.generation)

    def archive(self, rid=None):
        self.st.archive_songs(['alpha'], idle=lambda: True, expected_generation=self.st.catalog.generation, covered_by={'alpha': rid or current_receipt(self.t)})

    def live(self):
        return [s.song_id for s in self.st.snapshot().library.songs]

    def row(self, name, **kw_):
        plan = self.a.plan(self.a.life, name, **kw_)
        return plan, next(r for r in plan['songs'] if r['song'] == 'alpha')

    def revisions(self, sid='alpha'):
        return [x.index for x in self.st.catalog.timing.song(sid).revisions]


class Reproduction(Base):
    def test_an_older_archive_is_not_restored_under_the_archived_identity(self):
        self.archive(self.rid_b)
        self.assertNotIn('alpha', self.live())
        plan, row = self.row(self.A)
        self.assertEqual((row['action'], row['conflict'], row['reason']), ('copy', True, 'ARCHIVED_SONG_NEWER_STATE_EXISTS'))
        self.a.restore(self.a.life, self.A)
        self.assertNotIn('alpha', self.live())                                                  # the original identity was NOT recreated
        copies = [x for x in self.live() if x not in ('alpha', 'beta')]
        self.assertEqual(len(copies), 1)                                                         # an independent copy of the historical work exists
        self.assertEqual(self.revisions(copies[0]), [1, 2])                                      # operator can recover historical work as a distinct song

    def test_the_archive_that_recovered_the_archival_restores_the_exact_state(self):
        self.archive(self.rid_b)
        plan, row = self.row(self.B)
        self.assertEqual((row['action'], row['conflict'], row.get('reason')), ('restore', False, None))
        self.a.restore(self.a.life, self.B)
        ts = self.st.catalog.timing.song('alpha')
        self.assertEqual(([x.index for x in ts.revisions], ts.next_index), ([2], 3))
        self.assertIsNotNone(ts.removed_marker(self.r1.revision_id))                             # revision 2 still supersedes the removed revision 1
        self.t.songs = tuple(x for x in self.live())
        self.assertEqual(approve(self.t, 9).index, 3)                                            # the subsequent approval uses the correct number

    def test_skip_is_honoured_for_the_historical_archive(self):
        self.archive(self.rid_b)
        plan, row = self.row(self.A, conflict='skip')
        self.assertEqual(row['action'], 'skip')
        self.assertFalse(plan['executable'] and any(r['action'] != 'skip' for r in plan['songs']))

    def test_restart_between_archival_and_restore_keeps_the_protection(self):
        self.archive(self.rid_b)
        self.a.life.restart()
        self.st = self.a.life.service.store
        _plan, rowa = self.row(self.A)
        _plan, rowb = self.row(self.B)
        self.assertEqual((rowa['action'], rowb['action']), ('copy', 'restore'))

    def test_a_compacted_receipt_does_not_remove_the_protection(self):
        self.archive(self.rid_b)
        with self.st._mutex, self.st.shared.writers:
            for r in [d for d in self.st._evidence.values() if isinstance(d, EV.Receipt)]:
                self.st._drop_evidence(r.receipt_id)
            self.st._publish_snapshot()
        _plan, rowa = self.row(self.A)
        _plan, rowb = self.row(self.B)
        self.assertEqual((rowa['action'], rowb['action']), ('copy', 'restore'))                  # the tombstone itself names the recovering archive

    def test_compacted_archival_evidence_is_conservative_never_silently_unused(self):
        self.archive(self.rid_b)
        with mock.patch.object(EV, 'KEEP_TOMBSTONES', 1):
            self.st.commit_library(edit=lambda lib, new: lib, expected_generation=self.st.catalog.generation) if False else None
            with self.st._mutex, self.st.shared.writers:
                self.st._compact_evidence()                                                      # one tombstone: nothing dropped yet
            self.assertFalse(any(d.summary for d in self.st._evidence.values() if isinstance(d, EV.Tombstone)))
            # a second archival pushes the first over the bound: the bounded history is summarised, never silently forgotten
            self.a.restore(self.a.life, self.B)
            self.t.songs = tuple(self.live())
            self.st.commit_library(edit=lambda lib, new: lib, expected_generation=self.st.catalog.generation)
            self.archive()
        tombs = [d for d in self.st._evidence.values() if isinstance(d, EV.Tombstone)]
        self.assertEqual(len([d for d in tombs if d.summary]), 1)
        self.assertLessEqual(len([d for d in tombs if not d.summary]), 1)
        # an identity that was never archived HERE is now unprovable too: restoring it is a copy, while the identity still holds its own tombstone
        _plan, row = self.row(self.A)
        self.assertEqual(row['action'], 'copy')

    def test_missing_archival_evidence_after_history_was_summarised_forces_a_copy(self):
        """A store that PREDATES the archival ledger (F17): the evidence documents alone decide, conservatively. (With a ledger the catalog decides:
        see `test_backup_archival_ledger`.)"""
        self.archive(self.rid_b)
        from dataclasses import replace
        self.st.catalog = replace(self.st.catalog, timing=self.st.catalog.timing.with_archival(None))
        with self.st._mutex, self.st.shared.writers:
            for d in [d for d in self.st._evidence.values() if isinstance(d, EV.Tombstone)]:
                self.st._drop_evidence(d.tombstone_id)                                         # the individual tombstone is gone ...
            self.st._write_tombstone_summary(99)                                               # ... and only the bounded summary remains
            self.st._publish_snapshot()
        for name in (self.A, self.B):
            _plan, row = self.row(name)
            self.assertEqual((row['action'], row['reason']), ('copy', 'ARCHIVE_HISTORY_COMPACTED'))

    def test_repeated_archive_and_restore_cycles_keep_only_the_newest_state_exact(self):
        self.archive(self.rid_b)
        self.a.restore(self.a.life, self.B)
        self.t.songs = tuple(self.live())
        C, _ = self.a.export('full', entity_ids=['alpha'])
        self.archive()                                                                          # second tombstone for the same song
        tombs = [d for d in self.st._evidence.values() if isinstance(d, EV.Tombstone) and d.song_id == 'alpha']
        self.assertEqual(len(tombs), 2)
        self.assertEqual([self.row(n)[1]['action'] for n in (self.A, self.B, C)], ['copy', 'copy', 'restore'])

    def test_a_genuinely_clean_appliance_restores_the_historical_archive_under_its_own_identity(self):
        d, pr = clean_dest(self.a)
        self.a.restore(d, self.A)
        self.assertIn('alpha', [x.song_id for x in pr.store.snapshot().library.songs])
        self.assertEqual([x.index for x in pr.store.catalog.timing.song('alpha').revisions], [1, 2])

    def test_a_live_song_conflict_is_unchanged(self):
        plan, row = self.row(self.B)                                                             # alpha is retained locally here
        self.assertEqual((row['action'], row['conflict'], row.get('reason')), ('copy', True, None))

    def test_the_restore_plan_presentation_names_the_stable_reason(self):
        self.archive(self.rid_b)
        pr = self.a.plan(self.a.life, self.A)['presentation']
        row = next(r for r in pr['songs'] if r['song'] == 'alpha')
        self.assertEqual(row['outcome'], 'restored_as_a_copy')
        self.assertEqual(row['refusal']['code'], 'ARCHIVED_SONG_NEWER_STATE_EXISTS')


class Codec(unittest.TestCase):
    def test_legacy_tombstones_decode_unchanged_and_the_new_fields_round_trip(self):
        import uuid
        t = EV.Tombstone(str(uuid.uuid4()), 3, 'a', 'A', 1, 2, None, None, 'reliable')
        legacy = EV.encode_tombstone(t, 'sid')
        self.assertNotIn(b'archive_export_id', legacy)
        self.assertNotIn(b'summary', legacy)
        new = EV.Tombstone(str(uuid.uuid4()), 4, 'a', 'A', 1, 2, None, None, 'reliable', str(uuid.uuid4()), False)
        self.assertEqual(EV.decode(json.loads(EV.encode_tombstone(new, 'sid')), 'sid', new.tombstone_id).archive_export_id, new.archive_export_id)


class LegacyStoresKeepV43Evidence(unittest.TestCase):
    """A store that never crossed the timing transition writes exactly the V4.3 evidence (the frozen V4.3 reader must keep opening it), and its
    restore planning keeps the V4.3 behaviour."""

    def test_a_non_timing_archival_writes_a_legacy_tombstone(self):
        from tests.test_store_evidence import Rig, songs_only
        r = Rig()
        self.addCleanup(r.cleanup)
        songs_only(r)
        self.assertIsNone(r.store.catalog.timing)
        r.store.archive_songs(['s1'], idle=True)
        (t,) = r.store.snapshot().tombstones
        self.assertEqual((t.archive_export_id, t.summary), (None, False))
        self.assertNotIn(b'archive_export_id', EV.encode_tombstone(t, r.store.store_id))
        self.assertNotIn(b'summary', EV.encode_tombstone(t, r.store.store_id))
        from cue.backup.service import BackupService
        snap = r.store.snapshot()
        self.assertIsNone(BackupService._archived_identity(snap, None, 's1'))      # no timing: the V4.3 restore behaviour is untouched


if __name__ == '__main__':
    unittest.main()
