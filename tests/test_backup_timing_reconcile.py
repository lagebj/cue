"""V4T T5: reconciliation of an interrupted TIMING-AWARE backup. Matching audio alone is never enough: the archive must reproduce the whole
reconstruction identity the interrupted attempt promised (revisions, pins, associations, coverage scope, capability provenance), and ANY
difference refuses to authorise reclamation. Evidence authorises only what was verified; a kill at every durability boundary leaves the library
correct and the attempt retryable. Real temp stores and archive files, a simulated medium and injected failures: no hardware evidence."""
import unittest

from cue.storage import inventory as I
from tests.timingarchiverig import ArchRig


class Crash(BaseException):
    """The process dying: nothing in the service may catch it."""


POINTS = ('archive.begin', 'archive.partial.created', 'archive.manifest.written', 'archive.synced', 'archive.verified',
          'archive.complete.written', 'archive.rename', 'archive.renamed', 'archive.parent.synced', 'archive.volume.syncing')


class Base(unittest.TestCase):
    def setUp(self):
        self.a = ArchRig()
        self.addCleanup(self.a.cleanup)
        self.t, self.st, self.l = self.a.t, self.a.st, self.a.life
        self.t.observe(1)
        self.rec = self.t.approved('alpha', 0)
        self.pinned = self.t.publish(self.t.pin(self.rec))

    def crash_at(self, point, profile='full', **sel):
        sel = sel or {'entity_ids': ['alpha']}

        def die(n):
            if n == point:
                raise Crash(n)
        self.l.service.fault = die
        plan = self.l.service.plan_backup(profile, self.l.media_id, **sel)
        with self.assertRaises(Crash):
            self.l.service.start_backup(plan['plan'], profile, self.l.media_id, **sel)
        self.l.service.fault = lambda n: None
        self.l.restart()
        (rc,) = self.l.r.store.snapshot().receipts
        self.assertEqual((rc.status, rc.archive), ('interrupted', None))
        return rc

    def reconcile(self):
        self.l.service.reconcile_evidence(self.l.media_id)
        return self.l.service.status()['transaction']

    def states(self):
        return [r.status for r in self.l.r.store.snapshot().receipts]

    def refused(self, reason=None):
        """The reconciliation settled nothing: the attempt stays interrupted and no reclamation authority exists."""
        r = self.reconcile()['result']
        self.assertEqual((r['settled'], r['outcome']), ([], 'nothing_to_reconcile'), r)
        if reason:
            self.assertEqual([u['reason'] for u in r['unmatched']], [reason], r)
        self.untouched()
        return r

    def untouched(self):
        self.assertEqual(self.states(), ['interrupted'])
        self.assertNotEqual(self.a.coverage('alpha', self.l)['state'], I.BACKED_UP)


class MatchingTests(Base):
    def finished(self):
        """The interrupted attempt AFTER the archive was finalised: the exact case reconciliation exists for."""
        self.crash_at('archive.volume.syncing')
        (name,) = self.l.archives()
        return name

    def test_an_interrupted_timing_backup_is_reconciled_and_covers_exactly_the_song(self):
        self.finished()
        r = self.reconcile()['result']
        self.assertEqual((r['ok'], r['outcome']), (True, 'reconciled'))
        self.assertEqual(self.states(), ['verified'])
        cov = self.a.coverage('alpha', self.l)
        self.assertEqual(cov['state'], I.BACKED_UP)

    def test_matching_audio_alone_is_never_enough_a_dropped_timing_record_refuses(self):
        name = self.finished()
        self.a.forge(name, lambda m: m['timing']['observations'].clear())
        self.refused('archive_not_on_medium')                                       # no longer even a structurally valid archive

    def test_a_changed_working_association_refuses(self):
        name = self.finished()
        self.a.forge(name, lambda m: m['timing']['working']['alpha']['cues'].update(p1=m['timing']['working']['alpha']['cues']['p2'], p2=m['timing']['working']['alpha']['cues']['p1']))
        self.refused('archive_differs_from_attempt')

    def test_a_changed_coverage_scope_refuses(self):
        name = self.finished()
        self.a.forge(name, lambda m: m['coverage']['scope'].clear())
        self.refused('archive_differs_from_attempt')

    def test_a_changed_capability_provenance_refuses(self):
        name = self.finished()
        self.a.forge(name, lambda m: m['capabilities'].update(stated=['spatial'], required=sorted(set(m['capabilities']['required']) | {'spatial'})))
        self.refused()

    def test_a_format_1_archive_of_a_timing_dependent_attempt_refuses(self):
        name = self.finished()
        def downgrade(m):
            for k in ('timing', 'coverage'):
                m.pop(k)
            m['capabilities'].pop('stated')
            m['format'] = 1
        self.a.forge(name, downgrade)
        self.refused()

    def test_the_documents_of_the_archive_are_read_back_not_just_listed(self):
        name = self.finished()
        cand = self.st.catalog.timing.song('alpha').current_candidate
        if cand is None:
            self.skipTest('no candidate')
        self.a.replace_document(name, cand.digest, b'{not json')
        self.refused('archive_timing_documents_invalid')


class PerformanceReconcileTests(Base):
    def setUp(self):
        super().setUp()

    def test_a_pinned_performance_attempt_is_reconciled_and_a_pin_difference_refuses(self):
        self.crash_at('archive.volume.syncing', 'performance', setlist_id='both', build_id=self.pinned)
        (name,) = self.l.archives()
        self.a.forge(name, lambda m: m['timing']['pins'][0].update(revision_id=self.rec.revision_id[:-1] + ('0' if self.rec.revision_id[-1] != '0' else '1')))
        self.refused()

    def test_an_unchanged_pinned_performance_reconciles(self):
        self.crash_at('archive.volume.syncing', 'performance', setlist_id='both', build_id=self.pinned)
        self.assertTrue(self.reconcile()['result']['ok'])
        self.assertEqual(self.states(), ['verified'])


class BoundaryTests(Base):
    def test_a_kill_at_every_durability_boundary_leaves_the_library_unchanged_and_the_attempt_resolvable(self):
        for point in POINTS:
            with self.subTest(point=point):
                a = ArchRig()
                self.addCleanup(a.cleanup)
                a.t.observe(1)
                a.t.approved('alpha', 0)
                self.t, self.st, self.l, self.a = a.t, a.st, a.life, a
                gen = a.st.catalog.generation
                before = a.st.catalog.timing
                self.crash_at(point)
                self.assertEqual(self.l.r.store.catalog.timing, before)                             # a backup never changes timing knowledge
                self.assertEqual(self.l.r.store.catalog.generation, gen)
                self.assertEqual(self.l.r.store.snapshot().receipts[0].status, 'interrupted')       # recorded BEFORE the first write
                self.assertEqual(self.l.r.store.snapshot().active, None)                             # no audio, no selection change
                r = self.reconcile()
                self.assertEqual(r['state'], 'succeeded')
                if r['result']['settled']:                                                          # a finalised archive: evidence, once proved
                    self.assertEqual(self.states(), ['verified'])
                else:                                                                                # an unfinished one is never evidence
                    self.assertEqual(self.states(), ['interrupted'])

    def test_a_failed_backup_leaves_no_staging_receipt_or_intent_behind(self):
        import os
        self.l.system.sync_fails = True
        plan = self.l.service.plan_backup('full', self.l.media_id, entity_ids=['alpha'])
        self.l.service.launch_backup(plan['plan'], 'full', self.l.media_id, entity_ids=['alpha'])
        tx = self.l.service.status()['transaction']
        self.assertEqual(tx['state'], 'failed')
        self.assertEqual(os.listdir(os.path.join(self.t.root, 'pending')), [])
        self.assertTrue(all(r.status != 'verified' for r in self.l.r.store.snapshot().receipts))
        self.assertNotEqual(self.a.coverage('alpha', self.l)['state'], I.BACKED_UP)


if __name__ == '__main__':
    unittest.main()
