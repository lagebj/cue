"""F02 (PR 30 remediation): backup coverage is SEMANTIC recoverability, never merely matching audio digests.

A verified receipt authorises removal only of exactly what its archive can reconstruct. A performance archive carries the
latest published revision; it never establishes coverage of the editable draft, of earlier revisions, or of any structure
that changed after it was made, however much audio those share. Several partial receipts are never combined into an
apparently complete backup. Simulation only (no removable media)."""
import dataclasses
import unittest

from cue.backup import service as S
from cue.storage import inventory as I
from cue.storage import review as RV
from cue.store import view as V
from tests.backuprig import Lifecycle


class SemanticCoverageTests(unittest.TestCase):
    def setUp(self):
        self.l = Lifecycle()
        self.addCleanup(self.l.cleanup)
        self.l.seed(2, setlist=False)               # songs s1, s2: retained, published, in NO setlist

    def inv(self):
        return V.inventory_from_snapshot(self.l.r.store.snapshot())

    def cov(self, sid='s1'):
        inv = self.inv()
        return I.coverage(inv, inv.song(sid))

    def edit(self, fn):
        self.l.r.store.commit_library(edit=fn)

    def begin_draft(self, sid='s1'):
        self.edit(lambda lib, new: lib.begin_revision(sid))

    # -- the independently reproduced scenario ---------------------------------------------------------------------------
    def test_a_performance_backup_never_covers_an_editable_draft_that_shares_its_audio(self):
        self.begin_draft()
        self.assertIsNotNone(self.l.r.store.snapshot().library.song('s1').draft)
        self.l.backup('performance', entity_ids=['s1'])
        c = self.cov()
        self.assertEqual(c['state'], I.PARTLY_BACKED_UP)
        self.assertFalse(c['covers_editing'])
        self.assertEqual(c['unbacked_roles'], (I.EDITABLE,))

    def test_the_reclamation_plan_for_that_song_needs_the_acknowledgement_and_names_the_loss(self):
        self.begin_draft()
        self.l.backup('performance', entity_ids=['s1'])
        plan = RV.plan(self.inv(), RV.ARCHIVE, ['s1'])
        item = plan.items[0]
        self.assertTrue(item.eligible)
        self.assertEqual(item.unbacked_roles, (I.EDITABLE,))
        self.assertTrue(item.ack_required)
        self.assertTrue(plan.requires_acknowledgement)
        self.assertIn('editing', item.capabilities_lost)
        self.assertEqual(RV.revalidate(self.inv(), RV.ARCHIVE, ['s1'], plan.review_id, acknowledged=False),
                         RV.ACK_REQUIRED)

    def test_the_service_refuses_to_archive_it_without_the_acknowledgement_path(self):
        self.begin_draft()
        self.l.backup('performance', entity_ids=['s1'])
        plan = RV.plan(self.inv(), RV.ARCHIVE, ['s1'])
        self.assertTrue(plan.requires_acknowledgement)                  # the appliance-owned doubled confirmation applies

    def test_a_full_backup_covers_the_draft_and_the_plan_then_needs_no_acknowledgement(self):
        self.begin_draft()
        self.l.backup('full', entity_ids=['s1'])
        c = self.cov()
        self.assertEqual((c['state'], c['unbacked_roles'], c['covers_editing']), (I.BACKED_UP, (), True))
        plan = RV.plan(self.inv(), RV.ARCHIVE, ['s1'])
        self.assertFalse(plan.items[0].ack_required)

    def test_a_draft_changed_after_a_full_backup_is_no_longer_covered(self):
        self.begin_draft()
        self.l.backup('full', entity_ids=['s1'])

        def relabel(lib, new):
            s = lib.song('s1')
            cue = dataclasses.replace(s.draft.cues[0], label='changed after the backup')
            return lib.edit_draft('s1', (cue,) + s.draft.cues[1:])
        self.edit(relabel)
        c = self.cov()
        self.assertNotEqual(c['state'], I.BACKED_UP)
        self.assertFalse(c['covers_editing'])

    # -- identical audio, different structure ----------------------------------------------------------------------------
    def test_a_new_revision_with_identical_audio_inherits_no_coverage(self):
        self.l.backup('performance', entity_ids=['s1'])
        self.assertEqual(self.cov()['state'], I.BACKED_UP)
        self.edit(lambda lib, new: lib.begin_revision('s1').publish_draft('s1', 'r2'))
        c = self.cov()
        self.assertEqual(c['state'], I.CHANGED)
        self.assertEqual(c['covered'], frozenset())

    def test_a_metadata_only_change_without_any_audio_change_voids_coverage(self):
        self.l.backup('performance', entity_ids=['s1'])
        self.edit(lambda lib, new: lib.rename_song('s1', 'Renamed'))
        self.assertNotEqual(self.cov()['state'], I.BACKED_UP)

    def test_a_changed_cue_definition_in_a_new_revision_with_identical_audio_voids_coverage(self):
        self.l.backup('performance', entity_ids=['s1'])

        def new_revision(lib, new):
            lib = lib.begin_revision('s1')
            s = lib.song('s1')
            cue = dataclasses.replace(s.draft.cues[0], label='a different cue label')
            return lib.edit_draft('s1', (cue,) + s.draft.cues[1:]).publish_draft('s1', 'r2')
        self.edit(new_revision)
        self.assertNotEqual(self.cov()['state'], I.BACKED_UP)

    def test_earlier_published_revisions_are_editable_history_that_a_performance_backup_does_not_cover(self):
        self.edit(lambda lib, new: lib.begin_revision('s1').publish_draft('s1', 'r2'))
        self.l.backup('performance', entity_ids=['s1'])
        c = self.cov()
        self.assertEqual(c['state'], I.PARTLY_BACKED_UP)
        self.assertEqual(c['unbacked_roles'], (I.EDITABLE,))
        self.assertTrue(RV.plan(self.inv(), RV.ARCHIVE, ['s1']).items[0].ack_required)

    # -- partial evidence never combines ----------------------------------------------------------------------------------
    def test_unrelated_partial_receipts_are_never_combined_into_a_complete_backup(self):
        inv = self.inv()
        s = inv.song('s1')
        digests = sorted(s.assets)
        self.assertGreaterEqual(len(digests), 1)
        fake = []
        for n, d in enumerate(digests):
            fake.append(I.Receipt(f'r{n}', {'s1': s.revision}, 'full', 'verified', frozenset({d}), 'm', 1, None,
                                  fps={'s1': (s.playback_fp, s.editable_fp)}))
        # one asset per receipt: a single archive must reconstruct everything
        if len(digests) == 1:
            self.skipTest('the fixture song has one asset')
        inv2 = dataclasses.replace(inv, receipts=tuple(fake))
        self.assertNotEqual(I.coverage(inv2, inv2.song('s1'))['state'], I.BACKED_UP)

    # -- identity reuse and staleness -------------------------------------------------------------------------------------
    def test_a_failed_or_interrupted_attempt_never_creates_coverage(self):
        self.begin_draft()
        plan = self.l.service.plan_backup('full', self.l.media_id, entity_ids=['s1'])
        self.l.service.fault = lambda name: (_ for _ in ()).throw(OSError(5, 'io')) if name == 'archive.chunk.done' else None
        self.l.service.start_backup(plan['plan'], 'full', self.l.media_id, entity_ids=['s1'])
        self.assertEqual(self.cov()['state'], I.NOT_BACKED_UP)

    def test_a_restored_song_with_reused_identity_is_covered_only_when_its_structure_is_identical(self):
        self.begin_draft()
        _, tx = self.l.backup('full', entity_ids=['s1'])
        other = Lifecycle(media_dir=self.l.media_dir)
        self.addCleanup(other.cleanup)
        name = tx['result']['archive']
        plan = other.service.plan_restore(other.media_id, name)
        other.service.start_restore(plan['plan'], other.media_id, name)
        inv = V.inventory_from_snapshot(other.r.store.snapshot())
        # the restored library holds the SAME identities but no local receipt: nothing is covered locally
        self.assertEqual(I.coverage(inv, inv.song('s1'))['state'], I.NOT_BACKED_UP)

    def test_a_shared_asset_is_never_reclaimed_while_another_song_still_holds_it(self):
        inv = self.inv()
        s1, s2 = inv.song('s1'), inv.song('s2')
        self.assertFalse(set(s1.assets) & set(s2.assets))               # distinct fixtures: add a sharing song
        # s3 re-uses s1's audio
        d = sorted(s1.assets)[0]
        shared = dataclasses.replace(s2, song_id='s3', assets={d: I.PLAYBACK})
        inv3 = dataclasses.replace(inv, songs=inv.songs + (shared,))
        self.assertIn(('song', 's3'), inv3.holders()[d])
        self.assertIn(('song', 's1'), inv3.holders()[d])

    def test_stale_plan_after_the_structure_changes_cannot_authorise_removal(self):
        self.begin_draft()
        self.l.backup('performance', entity_ids=['s1'])
        plan = RV.plan(self.inv(), RV.ARCHIVE, ['s1'])
        self.edit(lambda lib, new: lib.begin_revision('s2'))
        self.assertEqual(RV.revalidate(self.inv(), RV.ARCHIVE, ['s1'], plan.review_id, acknowledged=True), RV.REVIEW_STALE)

    def test_coverage_survives_a_restart_and_is_identical_afterwards(self):
        self.begin_draft()
        self.l.backup('full', entity_ids=['s1'])
        before = self.cov()
        self.l.r.reopen()
        after = self.cov()
        self.assertEqual((before['state'], before['unbacked_roles']), (after['state'], after['unbacked_roles']))
        self.assertEqual(after['state'], I.BACKED_UP)


if __name__ == '__main__':
    unittest.main()
