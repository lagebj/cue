"""V4T T2 (F05), delivered by T5: an export is bound to the ACTUAL resolved source (the immutable published build or the song list), not to the
mutable editable setlist. The T2 staged-delivery refusal (a format 1 archive cannot carry timing) is removed by T5, together with the writer
that carries it; what remains is the binding, the plan fence and the store's own attempt admission. Production service interfaces on a real
temporary store; the medium is a directory behind a fake media system, so this is no hardware evidence."""
import os
import unittest
from dataclasses import replace

from cue.backup.service import PLAN_STALE, SELECTION_INVALID, ServiceError
from cue.domain.model import Setlist
from cue.store import errors as E
from cue.store.errors import StoreError
from tests.backuprig import Lifecycle
from tests.timingstorerig import TimingRig


class Base(unittest.TestCase):
    def setUp(self):
        self.t = TimingRig(enable=True, songs=('alpha', 'beta'))
        self.life = Lifecycle(store_rig=self.t)
        self.addCleanup(self.life.cleanup)
        self.t.store.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('show', 'Show', ('alpha', 'beta'))),
                                    expected_generation=self.t.gen)
        self.old_build = self.t.store.publish_build('show')

    def edit_setlist(self, songs):
        self.t.store.commit_library(edit=lambda lib, new: replace(lib, setlists=tuple(
            replace(s, songs=tuple(songs)) if s.setlist_id == 'show' else s for s in lib.setlists)), expected_generation=self.t.gen)

    def refused(self, fn):
        with self.assertRaises(ServiceError) as c:
            fn()
        self.assertEqual(c.exception.code, SELECTION_INVALID)
        self.assertEqual(c.exception.detail['reason'], E.TIMING_BACKUP_UNSUPPORTED)
        return c.exception

    def nothing_produced(self):
        self.assertEqual(self.life.archives(), [])
        self.assertEqual(self.life.r.store.snapshot().receipts, ())
        self.assertEqual(os.listdir(os.path.join(self.t.root, 'pending')), [])

    def plan(self, profile, **sel):
        return self.life.service.plan_backup(profile, self.life.media_id, **sel)


class ResolvedSourceTests(Base):
    """The export is bound to the ACTUAL resolved source (the immutable published build, the song list), never to the mutable editable setlist.
    Since T5 a source that holds timing is exported as a format 2 archive carrying that timing (it is never silently exported without it)."""

    def formats(self, plan):
        return plan['format'], (plan['timing'] or {}).get('songs_with_timing')

    def test_the_review_reproduction_a_published_build_whose_timing_song_left_the_editable_setlist_carries_that_song_timing(self):
        self.t.observe(0, song='alpha')                       # alpha retains timing knowledge
        self.edit_setlist(['beta'])                           # and alpha is no longer in the editable setlist
        plan = self.plan('full', setlist_id='show', build_id=self.old_build)
        self.assertEqual((plan['executable'],) + self.formats(plan), (True, 2, ['alpha']))         # the OLD build's song, not the current setlist
        plan, tx = self.life.backup('full', setlist_id='show', build_id=self.old_build)
        self.assertEqual((tx['result']['outcome'], tx['result']['format']), ('verified', 2))

    def test_the_latest_published_build_selected_implicitly_is_resolved_from_the_build_not_the_setlist(self):
        self.t.observe(0, song='alpha')
        self.edit_setlist(['beta'])
        self.assertEqual(self.formats(self.plan('full', setlist_id='show')), (2, ['alpha']))        # no build named: the latest published one

    def test_a_song_selection_naming_a_timing_song_is_format_2_and_one_that_does_not_is_format_1(self):
        self.t.observe(0, song='alpha')
        self.assertEqual(self.formats(self.plan('full', entity_ids=['alpha'])), (2, ['alpha']))
        self.assertEqual(self.formats(self.plan('full', entity_ids=['alpha', 'beta'])), (2, ['alpha']))
        self.assertEqual(self.formats(self.plan('full', entity_ids=['beta'])), (1, None))

    def test_a_stale_plan_cannot_bypass_the_fence(self):
        plan = self.plan('full', setlist_id='show', build_id=self.old_build)               # reviewed BEFORE alpha retained timing
        self.assertTrue(plan['executable'])
        self.t.observe(0, song='alpha')
        with self.assertRaises(ServiceError) as c:
            self.life.service.start_backup(plan['plan'], 'full', self.life.media_id, setlist_id='show', build_id=self.old_build)
        self.assertIn(c.exception.code, (PLAN_STALE, SELECTION_INVALID))
        self.nothing_produced()

    def test_the_confirmation_that_reached_the_worker_is_rederived_and_refused_before_the_first_write(self):
        plan = self.plan('full', setlist_id='show', build_id=self.old_build)
        self.t.observe(0, song='alpha')
        self.life.service.launch_backup(plan['plan'], 'full', self.life.media_id, setlist_id='show', build_id=self.old_build)
        tx = self.life.service.status()['transaction']
        self.assertEqual(tx['state'], 'failed', tx)
        self.assertIn(tx['error']['code'], (PLAN_STALE, SELECTION_INVALID))
        self.nothing_produced()

    def test_removal_still_needs_a_receipt_that_covers_the_timing_knowledge(self):
        self.t.observe(0, song='alpha')
        with self.assertRaises(StoreError):                              # no backup exists: nothing is eligible
            self.t.store.archive_songs(['alpha'], idle=True, expected_generation=self.t.gen)


class StoreAdmissionTests(Base):
    """Defence in depth: the store admits an attempt at a COMPLETE backup only if its closure protects every timing document of the songs it names."""

    def test_the_store_refuses_a_full_attempt_whose_closure_lacks_the_timing_knowledge(self):
        self.t.observe(0, song='alpha')
        songs = [('alpha', 1, 'r1')]
        closure = sorted(d for d in self.t.store.catalog.objects)[:1]
        with self.assertRaises(StoreError) as c:
            self.t.store.begin_attempt(profile='full', scope='songs', setlist_id=None, songs=songs, closure=closure, export_id='e' * 36,
                                       media_id='m', media_label='l', clock='reliable')
        self.assertEqual(c.exception.code, E.TIMING_BACKUP_UNSUPPORTED)
        self.assertEqual(os.listdir(os.path.join(self.t.root, 'pending')), [])
        self.assertEqual(self.t.store.snapshot().receipts, ())

    def test_the_store_admits_an_attempt_that_carries_every_timing_document(self):
        self.t.observe(0, song='alpha')
        songs = [('alpha', 1, 'r1')]
        closure = sorted(self.t.store.catalog.timing.song('alpha').digests())
        att = self.t.store.begin_attempt(profile='full', scope='songs', setlist_id=None, songs=songs, closure=closure,
                                         export_id='e' * 8 + '-0000-4000-8000-000000000000', media_id='m', media_label='l', clock='reliable')
        self.t.store.end_attempt(att['attempt'], status='cancelled')


class TimingIndependentTests(Base):
    def test_a_timing_independent_full_backup_succeeds_and_is_a_v43_format_1_archive(self):
        self.t.observe(0, song='alpha')
        plan, tx = self.life.backup('full', entity_ids=['beta'])
        self.assertTrue(plan['executable'])
        self.assertEqual((tx['result']['outcome'], tx['result']['format']), ('verified', 1))

    def test_a_timing_independent_performance_backup_of_a_published_build_succeeds(self):
        self.t.observe(0, song='alpha')                       # a playback-only backup carries no knowledge and never claims to
        plan, tx = self.life.backup('performance', setlist_id='show')
        self.assertEqual((tx['result']['outcome'], tx['result']['format']), ('verified', 1))

    def test_a_store_that_never_enabled_timing_is_exactly_as_before(self):
        t = TimingRig(songs=('alpha',))
        life = Lifecycle(store_rig=t)
        self.addCleanup(life.cleanup)
        plan, tx = life.backup('full', entity_ids=['alpha'])
        self.assertEqual((tx['result']['outcome'], tx['result']['format']), ('verified', 1))

    def test_an_older_build_without_the_timing_song_is_format_1_while_the_build_with_it_is_format_2(self):
        self.edit_setlist(['beta'])
        only_beta = self.t.store.publish_build('show')
        self.t.observe(0, song='alpha')
        only = self.plan('full', setlist_id='show', build_id=only_beta)
        self.assertEqual((only['executable'], only['format']), (True, 1))                       # lowest compatible format: nothing to carry
        self.assertEqual(self.plan('full', setlist_id='show', build_id=self.old_build)['format'], 2)


class PlanningStructuralContractTests(Base):
    def test_the_plan_states_its_structural_verdict_at_the_chunk_size_the_writer_will_use(self):
        p = self.plan('full', entity_ids=['beta'])
        self.assertEqual(p['structural_violations'], [])

    def test_a_selection_the_writer_could_not_represent_is_refused_at_planning_before_any_write(self):
        """Synthetic reduced limit (supplements the real-boundary cases of tests/test_timing_viability.py): the plan applies the same
        evaluator to the same source at the chunk size the writer will use, so planning and execution cannot disagree."""
        from unittest import mock
        from cue.archive import viability as VB
        with mock.patch.dict(VB.LIMITS, {'chunks': 1}):
            p = self.plan('full', entity_ids=['beta'])
        self.assertEqual((p['executable'], p['refusals'], p['structural_violations']), (False, ['BACKUP_NOT_VIABLE'], ['chunks']))
        self.assertEqual(self.life.archives(), [])

    def test_there_is_one_chunk_size_contract_for_admission_planning_and_the_writer(self):
        import inspect
        from cue.archive import schema as A
        from cue.archive import viability as VB
        from cue.backup.service import BackupService
        self.assertIs(inspect.signature(BackupService.__init__).parameters['chunk_size'].default, A.CHUNK_SIZE)
        self.assertEqual((VB.CHUNK_SIZE, A.CHUNK_SIZE), (A.CHUNK_MAX, A.CHUNK_MAX))
        self.assertFalse(hasattr(self.t.store, 'backup_chunk_size'))               # the store has no chunk size of its own


if __name__ == '__main__':
    unittest.main()
