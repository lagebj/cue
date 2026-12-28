"""V4T T4: the dependency closure, structural fingerprints and backup coverage of timing (ADR 0043 section 8).

Real temporary store (`CoverageRig`). Synthetic receipts are CONTROLLED TEST EVIDENCE: no production code can write a timing-aware
archive before T5, so these tests state what a verified receipt would have to bind and prove that anything less is not coverage. None of it
is hardware evidence and none of it shows that Cue can already create or restore a complete timing-aware backup."""
import unittest

from cue.domain import reconstruction as RC
from cue.domain import fingerprint as FP
from cue.storage import inventory as I
from tests.coveragerig import CoverageRig


class Base(unittest.TestCase):
    def setUp(self):
        self.r = CoverageRig()
        self.addCleanup(self.r.cleanup)


class DependencyInventoryTests(Base):
    def test_a_pinned_profile_and_revision_are_playback_material(self):
        rec = self.r.approved('alpha', 0)
        self.r.publish(self.r.pin(rec))
        e = self.r.entry()
        self.assertEqual(e.assets[self.r.key(rec.revision_digest)], I.PLAYBACK)
        self.assertEqual(e.assets[self.r.key(rec.profile_digest)], I.PLAYBACK)

    def test_unpinned_revisions_observations_and_candidates_are_editable_material(self):
        self.r.observe(0)
        pinned = self.r.approved('alpha', 1)
        loose = self.r.approved('alpha', 2)                       # approved, never pinned
        self.r.add_candidate(3)                                   # a working candidate
        self.r.publish(self.r.pin(pinned))
        e, tc = self.r.entry(), self.r.store.catalog.timing.song('alpha')
        for d in (loose.revision_digest, loose.profile_digest, tc.observations[0].digest, tc.candidates[-1].digest):
            self.assertEqual(e.assets[self.r.key(d)], I.EDITABLE, d)
        self.assertEqual(e.assets[self.r.key(pinned.revision_digest)], I.PLAYBACK)

    def test_a_pinned_revision_is_a_playback_obligation_and_not_an_extra_editable_one(self):
        rec = self.r.approved('alpha', 0)
        self.r.publish(self.r.pin(rec))
        e = self.r.entry()
        self.assertEqual(e.assets[self.r.key(rec.revision_digest)], I.PLAYBACK)
        self.assertIn(self.r.key(rec.revision_digest), e.playback_timing)
        self.assertNotIn(self.r.key(rec.revision_digest), e.editable_digests)               # PR 38 F03: only actual editable state is editable
        self.assertTrue(e.has_timing)
        # the complete reconstruction state (the full fingerprint) still covers it
        self.assertIsNotNone(RC.full_component('alpha', self.r.store.catalog.timing.song('alpha'), RC.scope_pins(
            [({'alpha': self.r.revision_id()}, self.r.pb(self.r.store.catalog.builds[-1].build_id).pins)], 'alpha', self.r.revision_id())))

    def test_shared_bytes_do_not_erase_distinct_logical_obligations(self):
        """Returning to an earlier revision creates a NEW logical revision over the SAME documents."""
        a = self.r.approved('alpha', 0)
        self.r.store.retire('alpha', a.revision_id, mode='rehearsal', authorised=True, idle=True, expected_generation=self.r.gen)
        self.r.store.return_to_revision('alpha', a.revision_id, song_revision_id='r1', mode='rehearsal', authorised=True, idle=True,
                                        expected_generation=self.r.gen)
        recs = self.r.store.catalog.timing.song('alpha').revisions
        self.assertEqual(len(recs), 2)
        self.assertNotEqual(recs[0].revision_id, recs[1].revision_id)
        self.assertEqual((recs[0].profile_digest, recs[0].revision_digest), (recs[1].profile_digest, recs[1].revision_digest))
        self.r.publish(self.r.pin(recs[1]))
        e = self.r.entry()
        self.assertEqual(e.assets[self.r.key(recs[1].profile_digest)], I.PLAYBACK)         # one physical object, one classification
        self.assertIn(self.r.key(recs[1].profile_digest), e.editable_digests)
        # the retired earlier logical revision is still an editable obligation: the full fingerprint tells the two states apart
        tc = self.r.store.catalog.timing.song('alpha')
        only_new = RC.full_component('alpha', type(tc)(revisions=(recs[1],)), ())
        self.assertNotEqual(only_new, RC.full_component('alpha', tc, ()))

    def test_multiple_retained_builds_contribute_their_pins(self):
        a, b = self.r.approved('alpha', 0), self.r.approved('alpha', 1)
        self.r.publish(self.r.pin(a))
        self.r.publish(self.r.pin(b))
        e = self.r.entry()
        for rec in (a, b):
            self.assertEqual(e.assets[self.r.key(rec.revision_digest)], I.PLAYBACK)
            self.assertEqual(e.assets[self.r.key(rec.profile_digest)], I.PLAYBACK)

    def test_a_build_of_an_older_song_revision_does_not_redefine_the_current_scope(self):
        rec = self.r.approved('alpha', 0)
        old = self.r.publish(self.r.pin(rec))
        before = self.r.entry()
        self.assertEqual(before.assets[self.r.key(rec.revision_digest)], I.PLAYBACK)
        play_with = before.playback_fp
        self.r.store.commit_library(edit=lambda lib, new: lib.begin_revision('alpha').publish_draft('alpha', 'r2'),
                                    expected_generation=self.r.gen)
        after = self.r.entry()
        self.assertEqual(self.r.lib().song('alpha').revisions[-1].revision_id, 'r2')
        self.assertNotEqual(after.playback_fp, play_with)                                   # a new song revision is a different song state
        self.assertEqual(after.assets[self.r.key(rec.revision_digest)], I.EDITABLE)         # no retained build of r2 pins it
        # ... while the historical build keeps protecting its own dependencies through its own retention roots
        self.assertIn('build:' + old, self.r.store.snapshot().roots[rec.revision_digest])
        self.assertIn(rec.revision_digest, self.r.store.catalog.build(old).digests)
        timing = FP.song_fingerprints(self.r.lib(), 'alpha', (RC.playback_component(()), None))
        self.assertEqual(timing[0], FP.song_fingerprints(self.r.lib(), 'alpha')[0])         # r2's scope is empty: no timing component at all


class FingerprintTests(Base):
    def test_a_song_without_timing_keeps_its_fingerprints_byte_for_byte(self):
        self.r.observe(0)                                                       # timing exists elsewhere in the store
        self.r.publish(self.r.pin(self.r.approved('alpha', 1)))
        e = self.r.entry('beta')
        self.assertEqual((e.playback_fp, e.editable_fp), FP.song_fingerprints(self.r.lib(), 'beta'))
        self.assertEqual(FP.song_fingerprints(self.r.lib(), 'beta', (None, None)), FP.song_fingerprints(self.r.lib(), 'beta'))
        self.assertFalse(e.has_timing)
        self.assertEqual(e.editable_digests, frozenset())

    def test_an_enabled_but_unused_timing_store_changes_nothing(self):
        e = self.r.entry('alpha')
        self.assertEqual((e.playback_fp, e.editable_fp), FP.song_fingerprints(self.r.lib(), 'alpha'))

    def test_an_observation_changes_editable_state_but_not_playback(self):
        before = self.r.entry()
        self.r.observe(0)
        after = self.r.entry()
        self.assertEqual(after.playback_fp, before.playback_fp)
        self.assertNotEqual(after.editable_fp, before.editable_fp)

    def test_a_candidate_changes_editable_state_but_not_playback(self):
        before = self.r.entry()
        self.r.add_candidate(0)
        after = self.r.entry()
        self.assertEqual(after.playback_fp, before.playback_fp)
        self.assertNotEqual(after.editable_fp, before.editable_fp)

    def test_observations_and_candidates_do_not_disturb_an_existing_pinned_playback_fingerprint(self):
        self.r.publish(self.r.pin(self.r.approved('alpha', 0)))
        before = self.r.entry()
        self.r.observe(1)
        self.r.add_candidate(2)
        self.assertEqual(self.r.entry().playback_fp, before.playback_fp)

    def test_pinning_a_timing_revision_changes_the_playback_fingerprint(self):
        rec = self.r.approved('alpha', 0)
        before = self.r.entry()
        self.r.publish(self.r.pin(rec))
        after = self.r.entry()
        self.assertNotEqual(after.playback_fp, before.playback_fp)
        self.assertNotEqual(after.editable_fp, before.editable_fp)

    def test_approving_without_pinning_does_not_change_playback(self):
        before = self.r.entry()
        self.r.approved('alpha', 0)
        after = self.r.entry()
        self.assertEqual(after.playback_fp, before.playback_fp)
        self.assertNotEqual(after.editable_fp, before.editable_fp)

    def test_two_logical_revisions_with_identical_documents_are_distinguishable(self):
        a = self.r.approved('alpha', 0)
        self.r.store.retire('alpha', a.revision_id, mode='rehearsal', authorised=True, idle=True, expected_generation=self.r.gen)
        self.r.store.return_to_revision('alpha', a.revision_id, song_revision_id='r1', mode='rehearsal', authorised=True, idle=True,
                                        expected_generation=self.r.gen)
        recs = self.r.store.catalog.timing.song('alpha').revisions
        self.assertEqual(recs[0].revision_digest, recs[1].revision_digest)
        first, second = (RC.playback_component([RC.Pin('alpha', r.revision_id, r.revision_digest, r.profile_digest)]) for r in recs)
        self.assertNotEqual(first, second)
        self.assertNotEqual(FP.song_fingerprints(self.r.lib(), 'alpha', (first, None))[0],
                            FP.song_fingerprints(self.r.lib(), 'alpha', (second, None))[0])

    def test_returning_to_an_earlier_revision_is_a_distinct_logical_identity(self):
        a = self.r.approved('alpha', 0)
        self.r.publish(self.r.pin(a))
        pinned = self.r.entry().playback_fp
        self.r.store.retire('alpha', a.revision_id, mode='rehearsal', authorised=True, idle=True, expected_generation=self.r.gen)
        self.assertEqual(self.r.entry().playback_fp, pinned)                      # retirement alone does not touch the immutable pin
        self.r.store.return_to_revision('alpha', a.revision_id, song_revision_id='r1', mode='rehearsal', authorised=True, idle=True,
                                        expected_generation=self.r.gen)
        new = self.r.store.catalog.timing.song('alpha').revisions[-1]
        self.assertNotEqual(new.revision_id, a.revision_id)
        self.r.publish(self.r.pin(new))
        self.assertNotEqual(self.r.entry().playback_fp, pinned)                   # the scope now holds a second logical pin

    def test_retiring_a_pinned_revision_keeps_the_playback_fingerprint_and_changes_the_editable_one(self):
        a = self.r.approved('alpha', 0)
        self.r.publish(self.r.pin(a))
        before = self.r.entry()
        self.r.store.retire('alpha', a.revision_id, mode='rehearsal', authorised=True, idle=True, expected_generation=self.r.gen)
        after = self.r.entry()
        self.assertEqual(after.playback_fp, before.playback_fp)
        self.assertNotEqual(after.editable_fp, before.editable_fp)

    def test_an_unrelated_song_is_unaffected_by_every_timing_change(self):
        before = self.r.entry('beta')
        self.r.observe(0)
        self.r.publish(self.r.pin(self.r.approved('alpha', 1)))
        after = self.r.entry('beta')
        self.assertEqual((after.playback_fp, after.editable_fp), (before.playback_fp, before.editable_fp))

    def test_the_components_are_deterministic_and_independent_of_input_order(self):
        a, b = self.r.approved('alpha', 0), self.r.approved('alpha', 1)
        pa, pb = (RC.Pin('alpha', r.revision_id, r.revision_digest, r.profile_digest) for r in (a, b))
        self.assertEqual(RC.playback_component([pa, pb]), RC.playback_component([pb, pa, pa]))
        builds = [({'alpha': 'r1'}, [pa]), ({'alpha': 'r1'}, [pb])]
        self.assertEqual(RC.scope_pins(builds, 'alpha', 'r1'), RC.scope_pins(list(reversed(builds)), 'alpha', 'r1'))
        tc = self.r.store.catalog.timing.song('alpha')
        self.assertEqual(RC.full_component('alpha', tc, [pa, pb]), RC.full_component('alpha', tc, [pb, pa]))
        self.assertEqual(self.r.entry().editable_fp, self.r.entry().editable_fp)

    def test_the_catalog_sequence_numbers_are_not_part_of_the_identity(self):
        self.r.observe(0)
        tc = self.r.store.catalog.timing.song('alpha')
        from dataclasses import replace
        shifted = type(tc)(tuple(replace(o, seq=o.seq + 100) for o in tc.observations), tc.candidates, tc.revisions, tc.working, tc.current)
        self.assertEqual(RC.full_component('alpha', tc, ()), RC.full_component('alpha', shifted, ()))


class CoverageTests(Base):
    def setUp(self):
        super().setUp()
        self.r.observe(0)                                                       # alpha holds editable timing
        self.rec = self.r.approved('alpha', 1)

    def full_fps(self, timing=None):
        return self.r.fps('alpha', 'full', timing if timing is not None else self.r.full_timing())

    def test_a_valid_legacy_playback_receipt_keeps_its_meaning_for_unchanged_playback_material(self):
        fresh = CoverageRig()
        self.addCleanup(fresh.cleanup)
        legacy = fresh.receipt('r1', 'alpha', 'performance', fresh.audio_keys(), fresh.fps('alpha', 'performance', None))
        self.assertEqual(fresh.coverage([legacy])['state'], I.BACKED_UP)
        fresh.observe(0)                                                        # creating editable timing state ...
        cov = fresh.coverage([legacy])
        self.assertEqual(cov['state'], I.PARTLY_BACKED_UP)                      # ... does not erase the evidence for unchanged playback
        self.assertEqual(cov['receipt'], 'r1')
        self.assertNotIn(I.PLAYBACK, cov['unbacked_roles'])
        self.assertEqual(set(cov['unbacked_roles']), {I.EDITABLE, I.TIMING})
        self.assertFalse(cov['covers_editing'])

    def test_a_legacy_full_receipt_never_becomes_full_timing_aware_coverage(self):
        fresh = CoverageRig()
        self.addCleanup(fresh.cleanup)
        legacy = fresh.receipt('r1', 'alpha', 'full', set(fresh.entry().assets), fresh.fps('alpha', 'full', None))
        self.assertEqual(fresh.coverage([legacy])['state'], I.BACKED_UP)
        fresh.observe(0)
        cov = fresh.coverage([legacy])
        self.assertNotEqual(cov['state'], I.BACKED_UP)
        self.assertIn(I.EDITABLE, cov['unbacked_roles'])
        self.assertIn(I.TIMING, cov['unbacked_roles'])
        self.assertFalse(cov['covers_editing'])

    def test_a_receipt_that_binds_the_timing_state_and_carries_every_document_is_complete_controlled_synthetic_evidence(self):
        closure = set(self.r.entry().assets) | set(self.r.entry().editable_digests)
        good = self.r.receipt('r1', 'alpha', 'full', closure, self.full_fps())
        cov = self.r.coverage([good])
        self.assertEqual((cov['state'], cov['unbacked_roles'], cov['covers_editing']), (I.BACKED_UP, (), True))

    def test_missing_timing_dependencies_prevent_complete_coverage(self):
        closure = set(self.r.entry().assets) | set(self.r.entry().editable_digests)
        for missing in sorted(self.r.timing_keys()):
            partial = self.r.receipt('r1', 'alpha', 'full', closure - {missing}, self.full_fps())
            cov = self.r.coverage([partial])
            self.assertNotEqual(cov['state'], I.BACKED_UP, missing)
            self.assertIn(I.EDITABLE, cov['unbacked_roles'], missing)

    def test_matching_objects_with_a_stale_structure_are_not_coverage(self):
        stale = self.full_fps()
        closure = set(self.r.entry().assets) | set(self.r.entry().editable_digests)
        self.r.observe(5)                                                       # the song's timing state moved on after the export
        now = set(self.r.entry().assets) | set(self.r.entry().editable_digests)
        cov = self.r.coverage([self.r.receipt('r1', 'alpha', 'full', now, stale)])
        self.assertNotEqual(cov['state'], I.BACKED_UP)
        self.assertIn(I.EDITABLE, cov['unbacked_roles'])
        self.assertTrue(closure <= now)

    def test_a_matching_structure_without_the_objects_is_not_coverage(self):
        closure = set(self.r.entry().assets) - self.r.timing_keys()
        cov = self.r.coverage([self.r.receipt('r1', 'alpha', 'full', closure, self.full_fps())])
        self.assertNotEqual(cov['state'], I.BACKED_UP)

    def test_a_performance_receipt_never_becomes_editable_coverage(self):
        self.r.publish(self.r.pin(self.rec))
        bid = self.r.store.catalog.builds[-1].build_id
        t = self.r.build_timing(bid)
        closure = self.r.audio_keys() | {self.r.key(self.rec.revision_digest), self.r.key(self.rec.profile_digest)}
        cov = self.r.coverage([self.r.receipt('r1', 'alpha', 'performance', closure, self.r.fps('alpha', 'performance', t))])
        self.assertNotIn(I.PLAYBACK, cov['unbacked_roles'])
        self.assertIn(I.EDITABLE, cov['unbacked_roles'])
        self.assertEqual(cov['state'], I.PARTLY_BACKED_UP)
        self.assertFalse(cov['covers_editing'])

    def test_unverified_failed_and_interrupted_evidence_covers_nothing(self):
        closure = set(self.r.entry().assets) | set(self.r.entry().editable_digests)
        for status in ('unverified', 'failed', 'interrupted', 'cancelled'):
            cov = self.r.coverage([self.r.receipt('r1', 'alpha', 'full', closure, self.full_fps(), status=status)])
            self.assertEqual(cov['state'], I.NOT_BACKED_UP, status)
            self.assertIsNone(cov['receipt'])

    def test_coverage_without_a_verified_receipt_authorises_no_reclamation(self):
        from cue.storage import review as RV
        closure = set(self.r.entry().assets) | set(self.r.entry().editable_digests)
        inv = self.r.inventory()
        for status in ('unverified', 'failed'):
            bad = self.r.receipt('r1', 'alpha', 'full', closure, self.full_fps(), status=status)
            from dataclasses import replace
            p = RV.plan(replace(inv, receipts=(bad,)), RV.ARCHIVE, ['alpha'])
            self.assertEqual(p.freed_bytes, 0, status)
            self.assertNotEqual(p.items[0].backup, I.BACKED_UP)


class MultiplePinTests(Base):
    def setUp(self):
        super().setUp()
        self.a, self.b = self.r.approved('alpha', 0), self.r.approved('alpha', 1)
        self.ba = self.r.publish(self.r.pin(self.a))
        self.bb = self.r.publish(self.r.pin(self.b))

    def perf_receipt(self, rid, bid, *recs, extra=()):
        t = self.r.build_timing(bid)
        closure = self.r.audio_keys() | {self.r.key(d) for r in recs for d in (r.revision_digest, r.profile_digest)} | set(extra)
        return self.r.receipt(rid, 'alpha', 'performance', closure, self.r.fps('alpha', 'performance', t))

    def test_one_builds_export_does_not_cover_a_different_required_pin(self):
        cov = self.r.coverage([self.perf_receipt('ra', self.ba, self.a)])
        self.assertNotEqual(cov['state'], I.BACKED_UP)
        self.assertEqual(cov['state'], I.CHANGED)               # the scope holds a pin this export does not bind

    def test_multiple_incomplete_receipts_are_never_combined_into_complete_coverage(self):
        both = [self.perf_receipt('ra', self.ba, self.a), self.perf_receipt('rb', self.bb, self.b)]
        cov = self.r.coverage(both)
        self.assertNotEqual(cov['state'], I.BACKED_UP)
        self.assertIsNone(cov['receipt'])

    def test_a_single_receipt_that_binds_the_whole_scope_and_carries_its_documents_covers_playback(self):
        both = RC.ExportTiming({'alpha': self.r.store.catalog.timing.song('alpha')}, RC.pins_of(self.r.pb(self.ba).pins + self.r.pb(self.bb).pins), ())
        closure = set(self.r.entry().assets) | set(self.r.entry().editable_digests)
        full = self.r.receipt('rf', 'alpha', 'full', closure, self.r.fps('alpha', 'full', both))
        cov = self.r.coverage([full])
        self.assertEqual(cov['state'], I.BACKED_UP)

    def test_an_export_carrying_the_documents_of_one_pin_only_is_partial_even_with_the_right_structure_for_that_pin(self):
        r = self.perf_receipt('ra', self.ba, self.a)
        only_a = {k for k in r.closure}
        self.assertFalse({self.r.key(self.b.revision_digest)} <= only_a)
        self.assertNotEqual(self.r.coverage([r])['state'], I.BACKED_UP)


class TimingIndependentTests(Base):
    def test_timing_independent_playback_stays_correctly_represented_when_editable_timing_exists(self):
        self.r.observe(0)
        e = self.r.entry('beta')
        self.assertEqual(e.assets, self.r.inventory().song('beta').assets)
        legacy = self.r.receipt('r1', 'beta', 'full', set(e.assets), (FP.song_fingerprints(self.r.lib(), 'beta')[0],
                                                                        FP.song_fingerprints(self.r.lib(), 'beta')[1]))
        cov = self.r.coverage([legacy], song='beta')
        self.assertEqual((cov['state'], cov['unbacked_roles']), (I.BACKED_UP, ()))

    def test_a_legacy_receipt_is_not_a_timing_aware_receipt_for_a_pinned_scope(self):
        fresh = CoverageRig()
        self.addCleanup(fresh.cleanup)
        legacy = fresh.receipt('r1', 'alpha', 'performance', fresh.audio_keys(), fresh.fps('alpha', 'performance', None))
        self.assertEqual(fresh.coverage([legacy])['state'], I.BACKED_UP)
        fresh.publish(fresh.pin(fresh.approved('alpha', 0)))
        cov = fresh.coverage([legacy])
        self.assertNotEqual(cov['state'], I.BACKED_UP)               # the playback scope now needs timing documents the receipt never held
        self.assertEqual(cov['state'], I.CHANGED)


if __name__ == '__main__':
    unittest.main()
