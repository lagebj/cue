"""PR 39 remediation F05: restore PLANNING evaluates the projected destination state with the store's own admission validators (`project_restore`),
read-only, so a plan never confirms what execution would refuse for a reason that is already knowable. Execution still revalidates against the
real destination and keeps its generation, identity, media and transaction fences. Reduced limits are patched on the authoritative constants for
the duration of one test; simulated destinations only."""
import unittest
from unittest import mock

from cue.archive import viability as V
from cue.backup import service as S
from cue.domain import timing as T
from cue.store.store import Store
from tests.pinrig import tree
from tests.timingarchiverig import ArchRig


class Base(unittest.TestCase):
    def setUp(self):
        self.a = ArchRig()
        self.addCleanup(self.a.cleanup)
        self.t = self.a.t
        self.t.observe(1)
        self.rec = self.t.approved('alpha', 0)
        self.t.add_candidate(5, song='alpha')

    def full(self, *ids):
        return self.a.export('full', entity_ids=list(ids or ['alpha', 'beta']))[0]

    def rows(self, plan):
        return {r['song']: r for r in plan['songs']}

    def snapshot_of(self, d):
        st = d.r.store
        return (st.catalog.generation, tree(d.r.root), dict(st.shared.ledger._pending))


class ReducedLimitTests(Base):
    def test_the_review_reproduction_the_song_limit_is_known_at_planning(self):
        name = self.full('alpha')
        d, _ = self.a.dest_with_timing()                                        # the destination already holds timing knowledge for one song
        with mock.patch.object(T, 'MAX_TIMING_SONGS_PER_STORE', 1):
            plan = self.a.plan(d, name)
            self.assertFalse(plan['executable'])                                 # planning no longer confirms what execution refuses
            (r,) = plan['admission']['refused']
            self.assertEqual((r['song'], r['reason']), ('alpha', 'TIMING_BOUND_EXCEEDED'))
            self.assertIn('limit', r['explanation'])
            self.assertEqual(r['constraint'], 'SONGS_PER_STORE')                 # the actual binding constraint
            before = self.snapshot_of(d)
            with self.assertRaises(S.ServiceError):
                d.service.start_restore(plan['plan'], d.media_id, name)
            self.assertEqual(self.snapshot_of(d), before)                        # nothing was written, staged or changed

    def test_at_the_limit_refuses_and_one_below_the_limit_is_restored_and_planning_agrees_with_execution(self):
        name = self.full('alpha')
        for limit, ok in ((1, False), (2, True)):
            with self.subTest(limit=limit):
                d, _ = self.a.dest_with_timing()
                with mock.patch.object(T, 'MAX_TIMING_SONGS_PER_STORE', limit):
                    plan = self.a.plan(d, name)
                    self.assertEqual(plan['executable'], ok)
                    if ok:
                        res = self.a.restore(d, name)
                        self.assertEqual(len(res['restored']), 1)                # a conflict COPY: new logical records, the existing ones untouched
                        self.assertEqual(len(d.r.store.catalog.timing.songs), 2)

    def test_logical_reference_limit(self):
        name = self.full('alpha')
        d, _ = self.a.dest_with_timing()
        held = d.r.store.catalog.timing.logical_references()
        own = self.a.st.catalog.timing.song('alpha')
        archive_refs = len(own.observations) + len(own.candidates) + 2 * len(own.revisions)
        with mock.patch.object(T, 'MAX_LOGICAL_DOCUMENT_REFERENCES', max(held, archive_refs)):
            plan = self.a.plan(d, name)
            self.assertFalse(plan['executable'])
            self.assertEqual(plan['admission']['refused'][0]['constraint'], 'REFERENCES_PER_STORE')

    def test_catalog_admission_ceiling(self):
        name = self.full('alpha')
        d, _ = self.a.dest_with_timing()
        from cue.store import schema as SS
        now = len(SS.encode_catalog(d.r.store.catalog))
        with mock.patch.object(T, 'CATALOG_ADMISSION_CEILING_BYTES', now + 16):
            plan = self.a.plan(d, name)
            self.assertFalse(plan['executable'])
            self.assertEqual(plan['admission']['refused'][0]['reason'], 'TIMING_BOUND_EXCEEDED')
            self.assertIn('CEILING', plan['admission']['refused'][0]['constraint'].upper())

    def test_physically_retained_content_is_not_counted_again(self):
        name = self.full('beta')
        self.a.restore(self.a.dest(), name)                                      # content now retained somewhere else
        d = self.a.life                                                          # the source already holds every byte of the archive
        plan = self.a.plan(d, name)
        self.assertEqual(plan['bytes_to_copy'], 0)
        self.assertTrue(plan['admission']['ok'])


class SelectionTests(Base):
    def test_independent_songs_stay_restorable_and_the_refused_song_is_explicit_in_the_confirmed_plan(self):
        name = self.full('alpha', 'beta')
        d, _ = self.a.dest_with_timing()
        with mock.patch.object(T, 'MAX_TIMING_SONGS_PER_STORE', 1):
            plan = self.a.plan(d, name)
            rows = self.rows(plan)
            self.assertEqual((rows['alpha']['action'], rows['alpha']['reason'], rows['beta']['action']), ('skip', 'TIMING_BOUND_EXCEEDED', 'copy'))
            self.assertTrue(plan['executable'])
            self.assertTrue(plan['admission']['reduced_selection'])              # reduced, and said so: the operator confirms THIS plan
            self.assertEqual(plan['admission']['independent_songs_restorable'], ['beta'])
            res = self.a.restore(d, name)
            self.assertEqual([x['archived'] for x in res['restored']], ['beta'])
            self.assertEqual(res['skipped'], ['alpha'])

    def test_an_indivisible_performance_that_cannot_be_admitted_is_never_presented_as_recovered(self):
        pinned = self.t.publish(self.t.pin(self.rec))
        name, _ = self.a.export('full', setlist_id='both', build_id=pinned)
        d = self.a.dest()
        with mock.patch.object(V, 'SONGS_PER_PLAN', 1):
            plan = self.a.plan(d, name)
            self.assertFalse(plan['executable'])
            self.assertFalse(plan['build']['performance_recoverable'])
            self.assertIn('backed up', plan['build']['not_recoverable_because'])
            self.assertEqual(plan['admission']['performance']['code'], 'BACKUP_NOT_VIABLE')
            part = self.a.plan(d, name, entity_ids=['alpha'])                    # an explicit, partial selection is a different, visible choice
            self.assertTrue(part['executable'])
            self.assertFalse(part['build']['will_be_restored'])
            res = self.a.restore(d, name, entity_ids=['alpha'])
            self.assertEqual((res['outcome'], res['build']), ('restored_without_build', None))


class FenceTests(Base):
    def test_planning_writes_stages_and_changes_nothing(self):
        name = self.full('alpha')
        d, _ = self.a.dest_with_timing()
        before = self.snapshot_of(d)
        for _ in range(3):
            self.a.plan(d, name)
        self.assertEqual(self.snapshot_of(d), before)

    def test_a_destination_that_changes_after_planning_is_stale_and_nothing_is_written(self):
        name = self.full('alpha')
        d, _ = self.a.dest_with_timing()
        plan = self.a.plan(d, name)
        self.assertTrue(plan['executable'])
        with mock.patch.object(T, 'MAX_TIMING_SONGS_PER_STORE', 1):             # the destination's facts changed after confirmation
            before = self.snapshot_of(d)
            with self.assertRaises(S.ServiceError) as cm:
                d.service.start_restore(plan['plan'], d.media_id, name)
            self.assertEqual(cm.exception.code, S.PLAN_STALE)
            self.assertEqual(self.snapshot_of(d), before)

    def test_execution_still_protects_the_destination_when_the_projection_was_overtaken(self):
        name = self.full('alpha')
        d, _ = self.a.dest_with_timing()
        plan = self.a.plan(d, name)
        before = self.snapshot_of(d)
        with mock.patch.object(T, 'MAX_TIMING_SONGS_PER_STORE', 1), mock.patch.object(Store, 'project_restore', return_value={}):
            d.service.launch_restore(plan['plan'], d.media_id, name)
            tx = d.service.status()['transaction']
        self.assertEqual(tx['state'], 'failed')
        self.assertEqual(tx['error']['code'], S.ADMISSION_REFUSED)               # the commit's own admission, as before
        self.assertEqual(self.snapshot_of(d)[0], before[0])
