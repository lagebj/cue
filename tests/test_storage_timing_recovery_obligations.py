"""PR 40 second remediation, F14: song playback recovery, complete Full song recovery, working timing recovery, individual approved revision recovery
and published performance recovery are DIFFERENT obligations with different evidence. Verified at the authoritative evaluator (`inventory`) and in the
management-facing representation. Real stores, real archives on a simulated medium. No hardware."""
import unittest

from cue.storage import inventory as I
from cue.store import view as V
from tests.timingarchiverig import ArchRig


class Base(unittest.TestCase):
    def setUp(self):
        self.a = ArchRig()
        self.addCleanup(self.a.cleanup)
        self.r = self.a.t
        self.rec = self.r.approved('alpha', 2)

    def inv(self):
        return V.inventory_from_snapshot(self.r.store.snapshot())

    def row(self):
        return next(s for s in V.library_view(self.r.store.snapshot())['timing']['songs'] if s['song_id'] == 'alpha')

    def builds(self):
        return {b['build']: b for b in self.row()['published_performances']['builds']}

    def revision(self, number):
        return next(x for x in self.row()['approved']['revisions'] if x['revision'] == number)


class PublishedPerformanceRecovery(Base):
    def test_a_full_song_backup_without_any_published_build_is_not_performance_recovery(self):
        bid = self.r.publish(self.r.pin(self.rec))
        self.a.export('full', entity_ids=['alpha'])
        b = self.row()['backup']
        self.assertTrue(b['complete_song_recovery'])                                         # the SONG is completely recoverable ...
        build = self.builds()[bid]
        self.assertFalse(build['recoverable'])                                               # ... the published PERFORMANCE is not proven by it
        self.assertEqual(self.row()['backup']['obligations']['published_performances'], 'per_build')
        self.assertFalse(I.build_coverage(self.inv(), bid)['covered'])                       # the authoritative evaluator agrees

    def test_a_verified_performance_backup_of_the_actual_build_covers_that_build(self):
        bid = self.r.publish(self.r.pin(self.rec))
        self.a.export('performance', setlist_id='both', build_id=bid)
        build = self.builds()[bid]
        self.assertEqual((build['recoverable'], build['covered_by_archive_profile']), (True, 'performance'))
        self.assertTrue(I.build_coverage(self.inv(), bid)['covered'])
        self.assertFalse(self.row()['backup']['complete_song_recovery'])                    # a Performance archive is never complete song recovery

    def test_a_published_build_with_no_applicable_backup_is_not_recoverable(self):
        bid = self.r.publish(self.r.pin(self.rec))
        self.assertEqual((self.builds()[bid]['recoverable'], self.builds()[bid]['recovery_evidence']), (False, None))

    def test_a_backup_of_one_build_does_not_cover_another_build_using_the_same_song(self):
        rec2 = self.r.approved('alpha', 3)
        b1 = self.r.publish(self.r.pin(self.rec))
        b2 = self.r.publish(self.r.pin(rec2))
        self.a.export('performance', setlist_id='both', build_id=b1)
        builds = self.builds()
        self.assertEqual((builds[b1]['recoverable'], builds[b2]['recoverable']), (True, False))

    def test_unrelated_song_archives_never_combine_into_a_performance_claim(self):
        bid = self.r.publish(self.r.pin(self.rec))
        self.a.export('full', entity_ids=['alpha'])
        self.a.export('full', entity_ids=['beta'])
        self.assertFalse(self.builds()[bid]['recoverable'])
        self.assertFalse(I.build_coverage(self.inv(), bid)['covered'])


class SongAndRevisionRecovery(Base):
    def test_a_full_backup_stale_for_editing_still_covers_playback_but_is_not_complete(self):
        self.a.export('full', entity_ids=['alpha'])
        self.r.observe(8, song='alpha')                                                      # reproduction B: working knowledge after the backup
        b = self.row()['backup']
        self.assertEqual((b['complete_song_recovery'], b['covers_editing'], b['working_timing_recovery']), (False, False, False))
        self.assertTrue(b['covers_playback'])
        self.assertTrue(b['playback_covered_by_archive_profile']['full'])                    # explicitly NAMED playback coverage, not 'full_coverage'
        self.assertNotIn('full_coverage', b)
        self.assertNotIn('performance_coverage', b)

    def test_a_performance_backup_covers_the_pinned_revision_but_not_later_working_knowledge(self):
        bid = self.r.publish(self.r.pin(self.rec))
        self.r.observe(7, song='alpha')
        self.a.export('performance', setlist_id='both', build_id=bid)
        rev = self.revision(1)['backup']
        self.assertEqual((rev['covered_by_performance_archive'], rev['covered_by_full_archive']), (True, False))
        self.assertFalse(self.row()['backup']['covers_editing'])

    def test_each_revision_is_judged_by_its_own_logical_identity_and_profile(self):
        self.a.export('full', entity_ids=['alpha'])
        kw = dict(mode='management', authorised=True, idle=lambda: True, expected_generation=self.r.store.catalog.generation)
        self.r.store.return_to_revision('alpha', self.rec.revision_id, song_revision_id='r1', **kw)    # a NEW logical revision sharing the documents
        self.assertEqual(len(self.r.store.catalog.timing.song('alpha').revisions), 2)
        first, second = self.revision(1)['backup'], self.revision(2)['backup']
        self.assertFalse(second['covered_by_full_archive'])                                  # the song changed after the backup: nothing is inferred from bytes
        self.assertFalse(first['covered_by_full_archive'])                                   # a Full receipt covers the exact CURRENT song state only
        self.a.export('full', entity_ids=['alpha'])
        self.assertTrue(self.revision(1)['backup']['covered_by_full_archive'])
        self.assertTrue(self.revision(2)['backup']['covered_by_full_archive'])

    def test_a_retired_revision_is_covered_by_a_valid_full_archive(self):
        kw = dict(mode='management', authorised=True, idle=lambda: True, expected_generation=self.r.store.catalog.generation)
        self.r.store.retire('alpha', self.rec.revision_id, **kw)
        self.a.export('full', entity_ids=['alpha'])
        rev = self.revision(1)
        self.assertEqual(rev['state'], 'retired')
        self.assertTrue(rev['backup']['covered_by_full_archive'])

    def test_missing_evidence_covers_nothing(self):
        b = self.row()['backup']
        self.assertEqual((b['covers_playback'], b['covers_editing'], b['complete_song_recovery']), (False, False, False))
        self.assertEqual(self.revision(1)['backup']['covered_by_full_archive'], False)
        self.assertEqual(self.revision(1)['backup']['covered_by_performance_archive'], False)


if __name__ == '__main__':
    unittest.main()
