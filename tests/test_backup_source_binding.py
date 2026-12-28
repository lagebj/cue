"""R03 (PR 30 round 2): the confirmed plan is bound to ONE immutable source selection. The library, the selection and the
published builds are changed AFTER the plan was validated and BEFORE the export attempt is admitted: the operation must
either export exactly what was confirmed or refuse with a stale-plan result. It never silently exports a newer selection.
Simulation only (real store and archive files, a directory standing in for the medium)."""
import unittest

from cue.backup import service as S
from tests.backuprig import Lifecycle


class SourceBindingTests(unittest.TestCase):
    def setUp(self):
        self.l = Lifecycle()
        self.addCleanup(self.l.cleanup)
        self.l.seed(2)                     # s1, s2 in setlist 'show', one published build
        self.store = self.l.r.store

    def run_with_change(self, profile, change, **sel):
        """Plan and confirm, then change the world exactly where the attempt is about to be admitted."""
        svc = self.l.service
        plan = svc.plan_backup(profile, self.l.media_id, **sel)
        fired = []

        def hook(name):
            if name == 'backup.before_attempt' and not fired:
                fired.append(1)
                change()
        svc.fault = hook
        svc.start_backup(plan['plan'], profile, self.l.media_id, **sel)
        self.assertTrue(fired, 'the change did not run inside the window')
        return plan, svc.status()['transaction']

    def assert_refused_and_nothing_exported(self, tx):
        self.assertEqual((tx['state'], tx['error']['code']), ('failed', S.PLAN_STALE))
        self.assertEqual(self.l.archives(), [])                             # not a byte reached the medium
        self.assertEqual(self.store.snapshot().receipts, ())                # no attempt, no receipt
        self.assertEqual(self.store._active_exports, {})                    # no protection left behind

    def test_a_song_backup_refuses_when_the_song_changes_after_validation(self):
        _, tx = self.run_with_change('full', lambda: self.store.commit_library(edit=lambda lib, new: lib.begin_revision('s1')),
                                     entity_ids=['s1'])
        self.assert_refused_and_nothing_exported(tx)

    def test_a_full_project_backup_refuses_when_any_song_changes(self):
        _, tx = self.run_with_change('full', lambda: self.store.commit_library(edit=lambda lib, new: lib.begin_revision('s2')),
                                     setlist_id='show')
        self.assert_refused_and_nothing_exported(tx)

    def test_a_published_performance_backup_refuses_when_a_newer_build_is_published(self):
        _, tx = self.run_with_change('performance', lambda: self.store.publish_build('show'), setlist_id='show')
        self.assert_refused_and_nothing_exported(tx)

    def test_a_full_backup_with_a_build_refuses_when_newer_editable_material_appears(self):
        def newer():
            self.store.commit_library(edit=lambda lib, new: lib.begin_revision('s1'))
        _, tx = self.run_with_change('full', newer, setlist_id='show')
        self.assert_refused_and_nothing_exported(tx)

    def test_a_selection_change_alone_is_also_refused(self):
        other = self.store.publish_build('show')
        plan = self.l.service.plan_backup('performance', self.l.media_id, setlist_id='show', build_id=self.l.build_id)
        self.l.service.fault = lambda n: self.store.activate(other, idle=lambda: True) if n == 'backup.before_attempt' else None
        self.l.service.start_backup(plan['plan'], 'performance', self.l.media_id, setlist_id='show', build_id=self.l.build_id)
        self.assert_refused_and_nothing_exported(self.l.service.status()['transaction'])

    def test_without_a_change_exactly_the_confirmed_selection_is_exported(self):
        plan, tx = self.run_with_change('full', lambda: None, entity_ids=['s1'])
        self.assertEqual(tx['state'], 'succeeded')
        (rc,) = self.store.snapshot().receipts
        self.assertEqual([(a, b, c) for a, b, c in rc.songs], [(s['id'], s['revision'], rc.songs[0][2]) for s in plan['songs']])
        self.assertEqual(tx['result']['songs'], [{'id': s['id'], 'revision': s['revision']} for s in plan['songs']])

    def test_the_attempt_admission_itself_is_fenced_in_the_store(self):
        from cue.store.errors import StoreError
        snap = self.store.snapshot()
        self.store.commit_library(edit=lambda lib, new: lib.begin_revision('s1'))
        with self.assertRaises(StoreError):
            self.store.begin_attempt(profile='full', scope='songs', setlist_id=None, songs=[], closure=[], export_id='x',
                                     media_id=None, media_label='L', clock='t', expected_generation=snap.generation)


class NotCoveredReportingTests(unittest.TestCase):
    """The performance plan names everything a performance backup would leave unprotected (R03, second part)."""

    def setUp(self):
        self.l = Lifecycle()
        self.addCleanup(self.l.cleanup)
        self.l.seed(2)

    def plan(self, **sel):
        return self.l.service.plan_backup('performance', self.l.media_id, **(sel or {'setlist_id': 'show'}))

    def test_a_song_with_only_one_published_revision_and_no_draft_reports_nothing_uncovered(self):
        self.assertEqual(self.plan()['not_covered'], {})

    def test_an_earlier_retained_revision_is_editable_material_a_performance_backup_does_not_cover(self):
        self.l.r.store.commit_library(edit=lambda lib, new: lib.begin_revision('s1'))
        self.l.r.store.commit_library(edit=lambda lib, new: lib.publish_draft('s1', 'rev-2'))
        self.assertIsNone(self.l.r.store.snapshot().library.song('s1').draft)
        self.assertEqual(self.plan()['not_covered'], {'editable_songs': ['s1']})

    def test_a_draft_is_reported_and_a_song_outside_the_selection_is_not(self):
        self.l.r.store.commit_library(edit=lambda lib, new: lib.begin_revision('s2'))
        self.assertEqual(self.plan()['not_covered'], {'editable_songs': ['s2']})


if __name__ == '__main__':
    unittest.main()
