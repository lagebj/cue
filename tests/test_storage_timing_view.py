"""V4T T6: the per-song timing retention view of `inspect.library` (`cue.store.timing_retention`), over a real temporary store and the real
retention graph. Software evidence only: no appliance, no medium, no hardware."""
import copy
import unittest

from cue.domain import timing as T
from cue.store import view as V
from tests.pinrig import PinRig
from tests.timingarchiverig import ArchRig


def timing(r):
    return V.library_view(r.store.snapshot())['timing']


def row(r, song='alpha'):
    return next((x for x in timing(r)['songs'] if x['song_id'] == song), None)


class Base(unittest.TestCase):
    def setUp(self):
        self.r = PinRig()
        self.addCleanup(self.r.cleanup)


class StatesAreDistinct(Base):
    def test_unavailable_empty_and_absent_are_three_different_answers(self):
        plain = PinRig(enable=False)
        self.addCleanup(plain.cleanup)
        t = V.library_view(plain.store.snapshot())
        self.assertEqual(t['timing']['capability'], 'unavailable')
        self.assertEqual(t['timing']['unavailable_because'], ['TIMING_NOT_ENABLED'])
        self.assertEqual({s['timing'] for s in t['songs']}, {'unavailable'})           # no statement about knowledge either way
        t = V.library_view(self.r.store.snapshot())                                       # enabled, nothing retained
        self.assertEqual(t['timing']['capability'], 'available')
        self.assertEqual((t['timing']['songs'], t['timing']['total_songs']), ([], 0))
        self.assertEqual({s['timing'] for s in t['songs']}, {'none'})
        self.r.observe(1, song='alpha')
        t = V.library_view(self.r.store.snapshot())
        self.assertEqual({s['id']: s['timing'] for s in t['songs']}, {'alpha': 'knowledge', 'beta': 'none'})
        self.assertEqual([x['song_id'] for x in t['timing']['songs']], ['alpha'])

    def test_a_song_without_timing_knowledge_has_no_row(self):
        self.r.observe(1, song='alpha')
        self.assertIsNone(row(self.r, 'beta'))


class WorkingKnowledge(Base):
    def test_observations_and_candidates_are_counted_with_their_bounds(self):
        for n in range(3):
            self.r.observe(n, song='alpha')
        self.r.add_candidate(1, song='alpha')
        self.r.add_candidate(2, song='alpha')
        w = row(self.r)['working']
        self.assertEqual((w['rehearsal_observations']['count'], w['rehearsal_observations']['limit']), (3, T.MAX_OBSERVATIONS_PER_SONG))
        self.assertEqual((w['working_profiles']['count'], w['working_profiles']['limit']), (2, T.MAX_CANDIDATES_PER_SONG))
        self.assertEqual([v['current'] for v in w['working_profiles']['versions']], [False, True])
        self.assertEqual(w['working_profiles']['current_version'], 2)
        self.assertEqual(w['association']['state'], 'current')
        self.assertFalse(w['association']['active'])
        self.assertTrue(w['removal']['eligible'])
        self.assertEqual(w['removal']['reasons'], [])
        self.assertFalse(w['removal']['preselected'])
        self.assertFalse(w['removal']['removes_approved_knowledge'])

    def test_stored_bytes_are_the_recorded_object_sizes(self):
        self.r.observe(1, song='alpha')
        snap = self.r.store.snapshot()
        o = snap.timing.song('alpha').observations[0]
        self.assertEqual(row(self.r)['working']['rehearsal_observations']['stored_bytes'], snap.objects[o.digest].size)

    def test_a_limit_reached_is_stated_before_it_becomes_a_refusal(self):
        for n in range(T.MAX_OBSERVATIONS_PER_SONG):
            self.r.observe(n, song='alpha')
        self.assertEqual(row(self.r)['at_limit'], ['rehearsal_observations'])

    def test_the_handles_are_opaque_and_carry_no_digest_or_path(self):
        self.r.observe(1, song='alpha')
        h = row(self.r)['working']['rehearsal_observations']['items'][0]['handle']
        d = self.r.store.snapshot().timing.song('alpha').observations[0].digest
        self.assertTrue(h.startswith('tw-'))
        self.assertNotIn(d[:8], h)


class ApprovedKnowledge(Base):
    def test_current_retired_and_pinned_revisions_are_distinct_facts(self):
        r1 = self.r.approved('alpha', 0)
        r2 = self.r.approved('alpha', 1)
        self.r.store.retire('alpha', r1.revision_id, mode='rehearsal', authorised=True, idle=True, expected_generation=self.r.gen)
        bid = self.r.publish(self.r.pin(r2))
        a = row(self.r)['approved']
        by = {x['revision']: x for x in a['revisions']}
        self.assertEqual([x['revision'] for x in a['revisions']], [2, 1])                 # newest first
        self.assertEqual(a['current_revision'], 2)
        self.assertTrue(by[2]['current'] and not by[2]['retired'])
        self.assertTrue(by[1]['retired'] and not by[1]['current'])
        self.assertEqual(by[1]['state'], 'retired')                                         # retired is not deleted: it is still listed
        self.assertEqual(by[2]['supersedes_revision'], 1)
        self.assertEqual(by[2]['used_by_published_performances'], 1)
        self.assertEqual(by[1]['used_by_published_performances'], 0)
        self.assertIn('USED_BY_PUBLISHED_PERFORMANCE', by[2]['protected_because'])
        self.assertNotIn('USED_BY_PUBLISHED_PERFORMANCE', by[1]['protected_because'])
        self.assertFalse(row(self.r)['published_performances']['active'])
        del bid

    def test_active_and_previous_and_other_retained_builds_each_protect(self):
        r1 = self.r.approved('alpha', 0)
        r2 = self.r.approved('alpha', 1)
        r3 = self.r.approved('alpha', 2)
        b1, b2, b3 = self.r.publish(self.r.pin(r1)), self.r.publish(self.r.pin(r2)), self.r.publish(self.r.pin(r3))
        from tests.pinrig import timing_supported
        with timing_supported():
            self.r.store.activate(b1, idle=True)
            self.r.store.activate(b2, idle=True)
        a = {x['revision']: x for x in row(self.r)['approved']['revisions']}
        self.assertTrue(a[2]['in_active_performance'])
        self.assertTrue(a[1]['in_previous_performance'])
        self.assertIn('IN_PREVIOUS_PERFORMANCE', a[1]['protected_because'])
        self.assertFalse(a[3]['in_active_performance'] or a[3]['in_previous_performance'])
        self.assertEqual(a[3]['used_by_published_performances'], 1)                         # another retained build still pins it
        self.assertEqual(row(self.r)['published_performances']['pinned_revisions'], 3)

    def test_an_approved_revision_is_never_preselected_and_removal_eligibility_follows_the_accepted_rules(self):
        """D-T6-1 (supersedes the earlier 'always protected' contract): nothing is removed automatically or preselected; the current revision, a
        pinned one and one without a verified Full backup are not eligible, with stable reasons that no acknowledgement can change."""
        self.r.approved('alpha', 0)
        pinned = self.r.approved('alpha', 1)
        self.r.approved('alpha', 2)
        self.r.publish(self.r.pin(pinned))
        t = timing(self.r)
        by = {x['revision']: x for x in row(self.r)['approved']['revisions']}
        for x in by.values():
            self.assertTrue(x['protected'])                                                    # approved knowledge is protected by default
            self.assertFalse(x['removal']['preselected'])
            self.assertEqual(x['removal']['decision'], 'D-T6-1')
        self.assertFalse(by[3]['removal']['eligible'])
        self.assertIn('CURRENT_APPROVED_REVISION', by[3]['removal']['reasons'])
        self.assertFalse(by[2]['removal']['eligible'])
        self.assertIn('USED_BY_PUBLISHED_PERFORMANCE', by[2]['removal']['reasons'])
        self.assertFalse(by[1]['removal']['eligible'])                                          # superseded and unpinned, but no verified Full backup yet
        self.assertEqual(by[1]['removal']['reasons'], ['FULL_BACKUP_REQUIRED'])
        self.assertEqual(t['removal_of_approved_revisions']['lineage'], 'explicit_gaps')
        self.assertFalse(t['removal_of_approved_revisions']['automatic'])
        self.assertFalse(t['automatic_removal'])

    def test_a_revision_sharing_documents_with_a_pinned_one_says_so(self):
        r1 = self.r.approved('alpha', 0)
        self.r.publish(self.r.pin(r1))
        sid = self.r.store.snapshot().library.songs[0].revisions[-1].revision_id
        self.r.store.return_to_revision('alpha', r1.revision_id, song_revision_id=sid, mode='rehearsal', authorised=True, idle=True,
                                        expected_generation=self.r.gen)
        by = {x['revision']: x for x in row(self.r)['approved']['revisions']}
        self.assertIn('SHARES_DOCUMENTS_WITH_PINNED_REVISION', by[2]['protected_because'])
        self.assertEqual(by[2]['used_by_published_performances'], 0)                        # logical identity is not byte identity

    def test_a_timing_revision_is_not_a_rendered_cue(self):
        self.r.approved('alpha', 0)
        s = row(self.r)
        self.assertNotIn('cues', s['approved'])
        self.assertEqual(V.library_view(self.r.store.snapshot())['songs'][0]['published_revisions'], 1)


class StorageRepresentation(Base):
    def test_reclaimable_is_what_a_reset_really_frees_and_never_a_sum_of_references(self):
        for n in range(3):
            self.r.observe(n, song='alpha')
        rec = self.r.approved('alpha', 5)
        self.r.publish(self.r.pin(rec))
        s = row(self.r)['storage']
        snap = self.r.store.snapshot()
        ts = snap.timing.song('alpha')
        work = {o.digest for o in ts.observations} | {c.digest for c in ts.candidates}
        self.assertEqual(s['working_bytes'], sum(snap.objects[d].size for d in work))
        self.assertEqual(s['reclaimable_now_bytes'], s['working_bytes'])
        self.assertEqual(s['approved_bytes'], s['protected_bytes'])                        # approved + pinned content never counts as reclaimable
        self.assertEqual(s['logical_references'], len(ts.observations) + len(ts.candidates) + 2 * len(ts.revisions))
        self.assertGreater(s['shared_bytes'], 0)                                            # kept by a retained build as well

    def test_store_wide_figures_count_each_document_once(self):
        self.r.observe(1, song='alpha')
        self.r.observe(2, song='beta')
        t = timing(self.r)
        self.assertEqual(t['storage']['logical_references'], 2)
        self.assertEqual(t['storage']['unique_documents'], 2)
        self.assertEqual(t['storage']['reclaimable_now_bytes'], t['storage']['unique_bytes'])

    def test_an_uncertain_retention_graph_offers_no_figure_and_no_coverage_claim(self):
        self.r.observe(1, song='alpha')
        snap = self.r.store.snapshot()
        from dataclasses import replace
        from cue.store.errors import Problem
        bad = replace(snap, problems=(Problem('PENDING_UNREADABLE', 'x'),))
        t = V.library_view(bad)['timing']
        self.assertFalse(t['retention_understood'])
        self.assertIsNone(t['storage']['reclaimable_now_bytes'])
        w = t['songs'][0]
        self.assertFalse(w['working']['removal']['eligible'])
        self.assertIn('RETENTION_NOT_UNDERSTOOD', w['working']['removal']['reasons'])
        self.assertIsNone(w['backup'])


class Bounded(Base):
    def test_rows_are_bounded_and_say_so(self):
        snap = self.r.store.snapshot()
        self.r.observe(1, song='alpha')
        t = timing(self.r)
        self.assertEqual(t['bounded_by'], 64)
        self.assertFalse(t['truncated'])
        self.assertLessEqual(len(copy.deepcopy(t['songs'])), 64)
        self.assertIs(self.r.store.snapshot().timing is not None, True)
        del snap

    def test_the_view_reads_one_snapshot_and_changes_nothing(self):
        self.r.observe(1, song='alpha')
        snap = self.r.store.snapshot()
        before = self.r.state()
        a, b = V.library_view(snap)['timing'], V.library_view(snap)['timing']
        self.assertEqual(a, b)
        self.assertEqual(self.r.state(), before)


class BackupCoverage(unittest.TestCase):
    def setUp(self):
        self.a = ArchRig()
        self.addCleanup(self.a.cleanup)
        self.r = self.a.t

    def state(self, song='alpha'):
        return row(self.r, song)['backup']

    def test_no_backup_is_missing(self):
        self.r.observe(1, song='alpha')
        self.assertEqual(self.state()['state'], 'missing')

    def test_a_full_backup_covers_working_and_approved_knowledge(self):
        self.r.observe(1, song='alpha')
        self.r.approved('alpha', 2)
        self.a.export('full', entity_ids=['alpha'])
        b = self.state()
        self.assertEqual(b['state'], 'full')
        self.assertTrue(b['covers_editing'] and b['covers_playback'])
        self.assertTrue(row(self.r)['approved']['revisions'][0]['backup']['covered'])

    def test_a_performance_backup_is_never_presented_as_full(self):
        rec = self.r.approved('alpha', 2)
        self.r.publish(self.r.pin(rec))
        self.a.export('performance', entity_ids=['alpha'])
        b = self.state()
        self.assertNotEqual(b['state'], 'full')
        self.assertFalse(b['covers_editing'])

    def test_a_later_change_makes_older_coverage_stale_not_current(self):
        self.r.observe(1, song='alpha')
        self.a.export('full', entity_ids=['alpha'])
        self.assertEqual(self.state()['state'], 'full')
        self.r.observe(2, song='alpha')                                                     # the song's timing state changed after the backup
        b = self.state()
        self.assertNotEqual(b['state'], 'full')
        self.assertFalse(b['covers_editing'])
        self.assertIn(b['state'], ('stale', 'partial', 'missing'))

    def test_an_older_receipt_without_timing_does_not_cover_timing_knowledge(self):
        self.a.export('full', entity_ids=['alpha'])                                          # a backup taken BEFORE any timing knowledge existed
        self.r.observe(1, song='alpha')
        b = self.state()
        self.assertFalse(b['covers_editing'])
        self.assertNotEqual(b['state'], 'full')


class ObligationCoverage(unittest.TestCase):
    """PR 40 F01: obligations are judged independently, each on one verified receipt."""

    def setUp(self):
        self.a = ArchRig()
        self.addCleanup(self.a.cleanup)
        self.r = self.a.t

    def row(self):
        return row(self.r)

    def test_a_performance_backup_covers_the_pinned_revision_while_the_song_is_partial(self):
        rec = self.r.approved('alpha', 2)
        bid = self.r.publish(self.r.pin(rec))
        self.r.observe(7, song='alpha')                                                    # working knowledge the Performance backup cannot hold
        self.a.export('performance', setlist_id='both', build_id=bid)
        b = self.row()['backup']
        self.assertEqual(b['state'], 'partial')                                            # complete song recovery is NOT achieved
        self.assertTrue(b['covers_playback'])                                              # but playback is covered by a verified Performance backup
        self.assertFalse(b['covers_editing'])
        self.assertEqual(b['playback_covered_by_archive_profile'], {'performance': True, 'full': False})
        self.assertFalse(b['complete_song_recovery'])
        rev = self.row()['approved']['revisions'][0]
        self.assertEqual((rev['backup']['obligation'], rev['backup']['covered']), ('playback', True))

    def test_the_same_song_before_the_performance_backup_has_nothing_covered(self):
        rec = self.r.approved('alpha', 2)
        self.r.publish(self.r.pin(rec))
        b = self.row()['backup']
        self.assertEqual((b['covers_playback'], b['covers_editing'], b['playback_covered_by_archive_profile']['performance']), (False, False, False))
        self.assertFalse(self.row()['approved']['revisions'][0]['backup']['covered'])

    def test_different_receipts_cover_different_obligations_without_a_complete_claim(self):
        rec = self.r.approved('alpha', 2)
        bid = self.r.publish(self.r.pin(rec))
        self.a.export('performance', setlist_id='both', build_id=bid)
        self.a.export('full', entity_ids=['alpha'])
        b = self.row()['backup']
        self.assertEqual(b['playback_covered_by_archive_profile'], {'performance': True, 'full': True})
        self.assertTrue(b['complete_song_recovery'])
        self.r.observe(8, song='alpha')                                                    # the Full backup is now stale, the Performance one is not
        b = self.row()['backup']
        self.assertTrue(b['covers_playback'] and b['playback_covered_by_archive_profile']['performance'])
        self.assertFalse(b['covers_editing'] or b['complete_song_recovery'])

    def test_equal_bytes_under_another_logical_identity_are_not_covered_by_the_old_receipt(self):
        rec = self.r.approved('alpha', 2)
        bid = self.r.publish(self.r.pin(rec))
        self.a.export('performance', setlist_id='both', build_id=bid)
        sid = self.r.store.snapshot().library.songs[0].revisions[-1].revision_id
        self.r.store.return_to_revision('alpha', rec.revision_id, song_revision_id=sid, mode='rehearsal', authorised=True, idle=True,
                                        expected_generation=self.r.gen)                       # same documents, NEW logical revision
        self.r.publish(self.r.pin(self.r.store.catalog.timing.song('alpha').revisions[-1]))
        b = self.row()['backup']
        self.assertFalse(b['covers_playback'])                                             # the older receipt names another logical identity


if __name__ == '__main__':
    unittest.main()
