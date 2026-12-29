"""V4T T3 staged delivery, delivered by T5: a performance that pins timing is exported only as a format 2 archive that carries its pinned
documents, never half-exported as a format 1 archive and never reported as a complete backup without them. Production service interfaces on a
real temporary store; the medium is a directory behind a fake media system, so this is no hardware evidence."""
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
    def test_a_performance_export_of_the_pinned_build_is_a_format_2_archive_whether_named_active_or_newest(self):
        for kw in ({'build_id': self.pinned}, {}):                                   # named, and the newest published build is the pinned one
            plan = self.plan('performance', setlist_id='both', **kw)
            self.assertEqual((plan['executable'], plan['format'], plan['timing']['published_pins']), (True, 2, 1))
        with timing_supported():
            self.st.activate(self.pinned, idle=True)
        self.assertEqual(self.plan('performance', setlist_id='both')['format'], 2)         # the active one is the pinned one
        self.nothing_produced()

    def test_a_full_export_of_the_pinned_build_is_format_2_and_carries_the_pins_and_the_scope_separately(self):
        plan = self.plan('full', setlist_id='both', build_id=self.pinned)
        self.assertEqual((plan['executable'], plan['format'], plan['timing']['published_pins'], plan['timing']['coverage_scope']), (True, 2, 1, 1))
        self.nothing_produced()

    def test_no_plan_omits_the_pins_of_the_build_it_names(self):
        for profile in ('performance', 'full'):
            plan = self.life.service.plan_backup(profile, self.life.media_id, setlist_id='both', build_id=self.pinned)
            self.assertEqual(plan['timing']['published_pins'], 1)

    def test_the_worker_refuses_a_confirmation_reviewed_for_another_build(self):
        plan = self.plan('performance', setlist_id='both', build_id=self.plain)                  # reviewed for the plain build
        self.assertTrue(plan['executable'])
        with self.assertRaises(ServiceError) as c:                                                # the same identity cannot be re-aimed
            self.life.service.start_backup(plan['plan'], 'performance', self.life.media_id, setlist_id='both', build_id=self.pinned)
        self.assertIn(c.exception.code, (PLAN_STALE, SELECTION_INVALID))
        self.nothing_produced()

    def test_the_store_refuses_an_attempt_for_a_pinned_build_whose_closure_lacks_the_pinned_documents(self):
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

    def test_the_pinned_backup_writes_a_verified_format_2_archive_and_a_receipt_that_covers_the_pins(self):
        plan, tx = self.life.backup('performance', setlist_id='both', build_id=self.pinned)
        self.assertEqual((tx['result']['outcome'], tx['result']['format'], tx['result']['evidence']), ('verified', 2, 'recorded'))
        self.assertEqual(len(self.life.archives()), 1)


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
