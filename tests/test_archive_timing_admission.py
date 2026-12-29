"""V4T T5: admission, capacity and failure behaviour of timing-aware archives. Planning and the writer agree on size (the plan never promises
less than the archive needs); an insufficient medium is refused before anything is written; ENOSPC, cancellation, medium removal and a sync
failure never create evidence; and a timing restore is ONE atomic commit (the songs, their timing, the retained documents and the optional
restored build) at every store fault boundary, with a retry that succeeds. Real stores and files, a simulated medium and injected errors: no
hardware evidence (physical ENOSPC, FAT32/exFAT allocation and power loss are NOT RUN)."""
import errno
import os
import unittest

from cue.archive import viability as VB
from cue.backup import service as S
from cue.storage import inventory as I
from tests.backuprig import Lifecycle
from tests.storerig import Hook
from tests.timingarchiverig import ArchRig


class Base(unittest.TestCase):
    def setUp(self):
        self.hook = Hook()
        self.a = ArchRig()
        self.addCleanup(self.a.cleanup)
        self.t, self.st, self.l = self.a.t, self.a.st, self.a.life
        self.t.observe(1)
        self.rec = self.t.approved('alpha', 0)
        self.pinned = self.t.publish(self.t.pin(self.rec))

    def nothing_written(self):
        self.assertEqual(self.l.archives(), [])
        self.assertEqual(self.l.r.store.snapshot().receipts, ())
        self.assertEqual(os.listdir(os.path.join(self.t.root, 'pending')), [])


class SizeAgreementTests(Base):
    def test_the_plan_never_promises_less_than_the_archive_needs_for_full_and_performance(self):
        for profile, sel in (('full', {'entity_ids': ['alpha', 'beta']}), ('performance', {'setlist_id': 'both', 'build_id': self.pinned})):
            with self.subTest(profile=profile):
                plan = self.l.service.plan_backup(profile, self.l.media_id, **sel)
                self.assertTrue(plan['executable'], plan['refusals'])
                _, tx = self.l.backup(profile, **sel)
                self.assertGreaterEqual(plan['required_bytes'], tx['result']['exported_bytes'])
                self.assertEqual(plan['format'], tx['result']['format'])

    def test_the_viability_measurement_never_under_estimates_the_real_manifest_assets_or_chunks(self):
        name, res = self.a.export('full', entity_ids=['alpha', 'beta'])
        cat = self.st.catalog
        sizes = {d: o.size for d, o in cat.objects.items()}
        m = VB.measure(cat.library, ['alpha', 'beta'], sizes, cat.timing, chunk_size=1000)
        self.assertGreaterEqual(m.manifest, os.path.getsize(self.a.path(name, 'manifest.json')))      # an upper bound, never optimistic
        self.assertEqual((m.digests, m.chunks), (res['assets'], res['chunks']))                          # and exact where it can be

    def test_a_timing_free_export_is_measured_exactly_as_before(self):
        plan = self.l.service.plan_backup('full', self.l.media_id, entity_ids=['beta'])
        self.assertEqual((plan['format'], plan['timing']), (1, None))


class CapacityTests(Base):
    def test_an_insufficient_medium_is_refused_before_anything_is_written(self):
        l = Lifecycle(store_rig=self.t, media_dir=self.l.media_dir, free=2000)
        self.addCleanup(l.cleanup)
        p = l.service.plan_backup('full', l.media_id, entity_ids=['alpha'])
        self.assertEqual((p['executable'], p['refusals']), (False, ['TARGET_INSUFFICIENT']))
        with self.assertRaises(S.ServiceError) as c:
            l.service.start_backup(p['plan'], 'full', l.media_id, entity_ids=['alpha'])
        self.assertEqual(c.exception.code, S.TARGET_INSUFFICIENT)
        self.assertEqual(l.archives(), [])

    def test_a_timing_song_over_the_accepted_limit_is_named_and_not_exported(self):
        from unittest import mock
        with mock.patch.dict(VB.LIMITS, {'chunks': 1}):
            p = self.l.service.plan_backup('full', self.l.media_id, entity_ids=['alpha'])
        self.assertEqual((p['executable'], p['structural_violations']), (False, ['chunks']))
        self.nothing_written()

    def test_the_accepted_limits_are_the_documented_values(self):
        self.assertEqual((VB.SONGS_PER_PLAN, VB.LIMITS['chunks'] > 0), (64, True))


class GroupingTests(Base):
    """ADR 0043 11.4: closure-aware first-fit grouping of a Full setlist backup; an individually oversized song is named and in no group."""

    def groups(self):
        return self.l.service.plan_backup_groups(self.l.media_id, 'both')

    def test_a_setlist_that_fits_is_one_group_and_complete(self):
        g = self.groups()
        self.assertEqual(([x['songs'] for x in g['groups']], g['oversized'], g['complete']), ([['alpha', 'beta']], [], True))
        self.assertEqual((g['splits_published_performance'], g['starts_audio'], g['deletes_anything']), (False, False, False))

    def test_a_setlist_over_the_plan_limit_is_split_in_its_own_order_and_every_song_is_in_exactly_one_group(self):
        from unittest import mock
        with mock.patch.object(S, 'MAX_SONGS_PER_EXPORT', 1):
            g = self.groups()
        self.assertEqual(([x['songs'] for x in g['groups']], g['complete']), ([['alpha'], ['beta']], True))
        self.assertTrue(all(x['fits_medium'] for x in g['groups']))

    def test_an_individually_oversized_song_is_named_and_never_offered_as_a_group_of_one(self):
        from unittest import mock
        real = VB.measure_source

        def only_alpha_is_too_big(src, **kw):
            m = real(src, **kw)
            return m if 'alpha' not in {x.song_id for x in src.songs} else _Big(m)
        with mock.patch.object(VB, 'measure_source', only_alpha_is_too_big):
            g = self.groups()
        self.assertEqual(([x['songs'] for x in g['groups']], [x['song'] for x in g['oversized']], g['complete']), ([['beta']], ['alpha'], False))
        self.assertEqual(g['oversized'][0]['violations'], ['chunks'])
        self.nothing_written()

    def test_the_planned_groups_are_valid_archives_by_construction(self):
        from unittest import mock
        with mock.patch.object(S, 'MAX_SONGS_PER_EXPORT', 1):
            g = self.groups()
        for grp in g['groups']:
            plan, tx = self.l.backup('full', entity_ids=grp['songs'])
            self.assertEqual(tx['result']['outcome'], 'verified')
            self.assertEqual(plan['required_bytes'], grp['required_bytes'])                      # planning and grouping agree


class _Big:
    def __init__(self, m):
        self._m = m

    def violations(self, songs_limit=64):
        return ('chunks',)

    def excesses(self, songs_limit=64):
        return ({'dimension': 'chunks', 'measured': 9, 'limit': 8, 'excess': 1},)


class WriteFailureTests(unittest.TestCase):
    def setUp(self):
        self.hook = Hook()
        self.a = ArchRig()
        self.addCleanup(self.a.cleanup)
        self.a.life.service.fault = self.hook
        self.a.t.observe(1)
        self.a.t.approved('alpha', 0)

    def evidence(self):
        return [r.status for r in self.a.life.r.store.snapshot().receipts]

    def test_enospc_is_a_failed_attempt_and_never_evidence_for_the_timing_song(self):
        self.hook.arm('write:archive.chunk', errno.ENOSPC, nth=3)
        _, tx = self.a.life.backup('full', entity_ids=['alpha'])
        self.assertEqual((tx['state'], tx['result']['code']), ('failed', 'TARGET_FULL'))
        self.assertEqual(self.evidence(), ['failed'])
        self.assertNotEqual(self.a.coverage('alpha')['state'], I.BACKED_UP)

    def test_a_sync_failure_is_not_evidence(self):
        self.a.life.system.sync_fails = True
        _, tx = self.a.life.backup('full', entity_ids=['alpha'])
        self.assertEqual(tx['state'], 'failed')
        self.assertNotIn('verified', self.evidence())
        self.assertNotEqual(self.a.coverage('alpha')['state'], I.BACKED_UP)

    def test_removal_of_the_medium_is_an_interrupted_attempt(self):
        self.a.life.service.fault = lambda n: self.a.life.system.remove('sdb') if n == 'archive.chunk.done' else None
        _, tx = self.a.life.backup('full', entity_ids=['alpha'])
        self.assertEqual((tx['result']['code'], self.evidence()), ('TARGET_REMOVED', ['interrupted']))
        self.assertNotEqual(self.a.coverage('alpha')['state'], I.BACKED_UP)

    def test_a_failure_while_reading_back_the_timing_documents_is_not_evidence(self):
        self.hook.arm('archive.verify.begin', errno.EIO)
        _, tx = self.a.life.backup('full', entity_ids=['alpha'])
        self.assertEqual(tx['state'], 'failed')
        self.assertNotIn('verified', self.evidence())


class AtomicRestoreTests(unittest.TestCase):
    def setUp(self):
        self.a = ArchRig()
        self.addCleanup(self.a.cleanup)
        self.a.t.observe(1)
        self.rec = self.a.t.approved('alpha', 0)
        self.pinned = self.a.t.publish(self.a.t.pin(self.rec))
        self.name, _ = self.a.export('performance', setlist_id='both', build_id=self.pinned)

    def dest(self, hook):
        d = Lifecycle(media_dir=self.a.media)
        self.a.dests.append(d)
        d.r.store.enable_timing(mode='management', authorised=True, idle=True, expected_generation=d.r.store.catalog.generation)
        d.service.store = d.r.reopen(fault=hook)
        return d

    @staticmethod
    def complete(store) -> bool:
        """Songs, their timing documents and the restored build exist together, or none of them does."""
        snap = store.snapshot()
        tc = store.catalog.timing
        have = (bool(snap.library.songs), bool(snap.builds), any(not ts.empty for ts in tc.songs.values()))
        return have in ((False, False, False), (True, True, True)) and snap.active is None

    def restore(self, d):
        p = d.service.plan_restore(d.media_id, self.name)
        d.service.start_restore(p['plan'], d.media_id, self.name)
        return d.service.status()['transaction']

    def test_the_restore_is_all_or_nothing_at_every_store_boundary_and_a_retry_succeeds(self):
        probe = Hook()
        d = self.dest(probe)
        self.assertEqual(self.restore(d)['state'], 'succeeded')
        boundaries = [n for n in dict.fromkeys(probe.log) if n.startswith(('catalog.', 'object.', 'obj.', 'objects.', 'commit', 'write:'))]
        self.assertTrue(boundaries)
        for b in boundaries:
            with self.subTest(boundary=b):
                hook = Hook()
                x = self.dest(hook)
                hook.arm(b, errno.EIO)
                tx = self.restore(x)
                self.assertTrue(self.complete(x.r.store), (b, tx['state']))                 # never half a song, its timing or its build
                hook.disarm()
                again = Lifecycle(media_dir=self.a.media, store_rig=x.r)
                self.a.dests.append(again)
                if tx['state'] == 'succeeded':
                    continue
                committed = bool(x.r.store.snapshot().builds)
                if committed:                                                                  # an uncertain commit that did land: reported as such,
                    self.assertEqual(tx['error']['code'], 'STORAGE_RECOVERY_REQUIRED')          # never as a clean failure, and never applied twice
                    self.assertEqual(len(again.r.store.snapshot().builds), 1)
                else:                                                                          # a clean failure: a retry succeeds
                    self.assertEqual(self.restore(again)['state'], 'succeeded')
                    self.assertTrue(self.complete(again.r.store))

    def test_a_restore_that_fails_leaves_no_staged_object_behind_and_changes_no_selection(self):
        hook = Hook()
        x = self.dest(hook)
        hook.arm('catalog.before')
        tx = self.restore(x)
        self.assertEqual(tx['state'], 'failed')
        self.assertEqual((x.r.store.snapshot().active, x.r.store.snapshot().previous, x.r.store.snapshot().builds), (None, None, ()))
        self.assertEqual(os.listdir(os.path.join(x.r.root, 'pending')), [])
        self.assertFalse(any(not ts.empty for ts in x.r.store.catalog.timing.songs.values()))


if __name__ == '__main__':
    unittest.main()
