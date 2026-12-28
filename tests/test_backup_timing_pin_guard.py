"""V4T T3 staged delivery: until archive format 2 is written, read and restored (T5), a performance that pins timing is never exported,
never half-exported as a format 1 archive and never reported as a complete backup. A structurally viable FUTURE export is not evidence
that this release implements it. Production service interfaces on a real temporary store; the medium is a directory behind a fake media
system, so this is no hardware evidence."""
import os
import unittest

from cue.backup.service import PLAN_STALE, SELECTION_INVALID, ServiceError
from cue.store import errors as E
from cue.store.errors import StoreError
from tests.backuprig import Lifecycle
from tests.pinrig import PinRig, timing_supported


class Base(unittest.TestCase):
    def setUp(self):
        self.t = PinRig()
        self.life = Lifecycle(store_rig=self.t)
        self.addCleanup(self.life.cleanup)
        self.plain = self.t.publish()                                   # a timing-independent build of the same setlist
        self.rec = self.t.approved('alpha', 0)
        self.pinned = self.t.publish(self.t.pin(self.rec))

    @property
    def st(self):
        return self.t.store

    def refused(self, fn):
        with self.assertRaises(ServiceError) as c:
            fn()
        self.assertEqual(c.exception.code, SELECTION_INVALID)
        self.assertEqual(c.exception.detail['reason'], E.TIMING_BACKUP_UNSUPPORTED)
        return c.exception

    def nothing_produced(self):
        self.assertEqual(self.life.archives(), [])
        self.assertEqual(self.st.snapshot().receipts, ())
        self.assertEqual(os.listdir(os.path.join(self.t.root, 'pending')), [])

    def plan(self, profile, **sel):
        return self.life.service.plan_backup(profile, self.life.media_id, **sel)


class PinnedPerformanceTests(Base):
    def test_a_performance_export_of_the_pinned_build_is_refused_whether_named_active_or_newest(self):
        e = self.refused(lambda: self.plan('performance', setlist_id='both', build_id=self.pinned))
        self.assertEqual(e.detail['build_id'], self.pinned)
        self.refused(lambda: self.plan('performance', setlist_id='both'))                        # the newest published build is the pinned one
        with timing_supported():
            self.st.activate(self.pinned, idle=True)
        self.refused(lambda: self.plan('performance', setlist_id='both'))                        # the active one is the pinned one
        self.nothing_produced()

    def test_a_full_export_of_the_pinned_build_is_refused_too(self):
        self.refused(lambda: self.plan('full', setlist_id='both', build_id=self.pinned))
        self.nothing_produced()

    def test_no_plan_ever_becomes_executable_by_omitting_the_pins(self):
        for profile in ('performance', 'full'):
            with self.assertRaises(ServiceError):
                self.life.service.plan_backup(profile, self.life.media_id, setlist_id='both', build_id=self.pinned)
        self.assertEqual(self.life.service._plans, {})

    def test_the_worker_refuses_a_confirmation_for_the_pinned_build_before_the_first_write(self):
        plan = self.plan('performance', setlist_id='both', build_id=self.plain)                  # reviewed for the plain build
        self.assertTrue(plan['executable'])
        with self.assertRaises(ServiceError) as c:                                                # the same identity cannot be re-aimed
            self.life.service.start_backup(plan['plan'], 'performance', self.life.media_id, setlist_id='both', build_id=self.pinned)
        self.assertIn(c.exception.code, (PLAN_STALE, SELECTION_INVALID))
        self.nothing_produced()

    def test_the_store_itself_refuses_an_attempt_for_a_build_that_pins_timing(self):
        song = self.st.catalog.library.songs[0]
        closure = sorted(a.digest.value for a in self.st.catalog.library.assets)[:1]
        with self.assertRaises(StoreError) as c:
            self.st.begin_attempt(profile='performance', scope='setlist', setlist_id='both', songs=[(song.song_id, 1, song.revisions[-1].revision_id)],
                                  closure=closure, export_id='e' * 8 + '-0000-4000-8000-000000000000', media_id='m', media_label='L',
                                  clock='reliable', build_id=self.pinned)
        self.assertEqual(c.exception.code, E.TIMING_BACKUP_UNSUPPORTED)
        self.nothing_produced()

    def test_the_store_accepts_an_attempt_for_a_timing_independent_build_and_for_none(self):
        song = self.st.catalog.library.songs[0]
        closure = sorted(a.digest.value for a in self.st.catalog.library.assets)[:1]
        for k, b in enumerate((self.plain, None)):
            att = self.st.begin_attempt(profile='performance', scope='songs', setlist_id=None, songs=[(song.song_id, 1, song.revisions[-1].revision_id)],
                                        closure=closure, export_id=f'{k:08x}-0000-4000-8000-000000000000', media_id='m', media_label='L',
                                        clock='reliable', build_id=b)
            self.st.end_attempt(att['attempt'], status='cancelled')

    def test_a_refusal_fabricates_no_receipt_and_creates_no_reclamation_authority(self):
        self.refused(lambda: self.life.backup('performance', setlist_id='both', build_id=self.pinned))
        self.nothing_produced()
        with self.assertRaises(StoreError):
            self.st.archive_songs(['alpha'], idle=True, expected_generation=self.t.gen)
        self.assertEqual(self.st.snapshot().receipts, ())


class TimingIndependentUnchangedTests(Base):
    def test_a_timing_independent_performance_backup_of_a_named_plain_build_is_the_v43_format_1_archive(self):
        plan, tx = self.life.backup('performance', setlist_id='both', build_id=self.plain)
        self.assertTrue(plan['executable'])
        self.assertEqual((tx['result']['outcome'], tx['result']['format']), ('verified', 1))

    def test_a_song_list_performance_export_carries_no_timing_requirement_and_is_not_refused(self):
        plan, tx = self.life.backup('performance', entity_ids=['beta'])
        self.assertEqual((tx['result']['outcome'], tx['result']['format']), ('verified', 1))
        self.assertEqual(plan['capabilities']['unsupported_required'], [])           # a pinned build's own requirement is not song provenance

    def test_a_store_that_never_enabled_timing_exports_exactly_as_before(self):
        t = PinRig(enable=False)
        life = Lifecycle(store_rig=t)
        self.addCleanup(life.cleanup)
        bid = t.publish()
        plan, tx = life.backup('performance', setlist_id='both', build_id=bid)
        self.assertEqual((tx['result']['outcome'], tx['result']['format']), ('verified', 1))


if __name__ == '__main__':
    unittest.main()
