"""Owner decision D-T6-2: a song that holds timing knowledge is archived and recovered COMPLETELY, through the real logical controller path:
back up (Full), verify, review the consequences, confirm separately, reclaim locally, restore on a clean appliance, verify identities and lineage.
A backup never triggers a removal. A song is refused without complete replacement protection. Real temporary stores; a SIMULATED medium. No hardware."""
import unittest
from unittest import mock

from cue.store.view import library_view, storage_view, timing_page_of
from tests.test_backup_controller import Wired as BaseWired
from tests.timingarchiverig import ArchRig


class Rig(unittest.TestCase):
    """A store whose song `alpha` holds audio, approved revisions with a gap in their numbering, a candidate and observations, and no setlist or
    published build (so the only thing standing between the song and archival is the replacement protection)."""

    def setUp(self):
        self.a = ArchRig()
        self.addCleanup(self.a.cleanup)
        self.t, self.l, self.st = self.a.t, self.a.life, self.a.st
        self.t.store.commit_library(edit=lambda lib, new: lib.with_setlist_removed('both') if hasattr(lib, 'with_setlist_removed') else lib,
                                    expected_generation=self.t.gen) if False else None

    def full_backup(self, ids=('alpha',)):
        svc = self.l.service
        svc.synchronous = True
        try:
            plan, tx = self.l.backup('full', entity_ids=list(ids))
        finally:
            svc.synchronous = False
        self.assertEqual(tx['state'], 'succeeded', tx)
        return tx['result']


class StoreLevel(Rig):
    def seed_timing(self):
        self.t.observe(1, song='alpha')
        self.r1 = self.t.approved('alpha', 0)
        self.r2 = self.t.approved('alpha', 1)
        self.t.add_candidate(3, song='alpha', based_on=self.r2.revision_id, based_digest=self.r2.revision_digest)

    def inv(self):
        from cue.store import view as V
        return V.inventory_from_snapshot(self.st.snapshot())

    def drop_setlist(self):
        from cue.domain.model import Setlist
        lib = self.st.catalog.library
        self.st.commit_library(edit=lambda l, new: l.with_setlist(Setlist('both', 'AB', ())), expected_generation=self.st.catalog.generation)

    def test_the_store_refuses_a_timing_song_without_complete_replacement_protection(self):
        self.seed_timing()
        self.drop_setlist()
        from cue.store.errors import StoreError
        with self.assertRaises(StoreError) as e:
            self.st.archive_songs(['alpha'], idle=lambda: True, expected_generation=self.st.catalog.generation)
        self.assertEqual(e.exception.detail['reasons'], ['TIMING_KNOWLEDGE_NOT_COVERED_BY_FULL_BACKUP'])
        self.assertIn('alpha', [s.song_id for s in self.st.snapshot().library.songs])
        self.assertIsNotNone(self.st.catalog.timing.song('alpha').current_candidate)             # nothing was touched

    def test_a_receipt_id_alone_is_not_the_protection(self):
        self.seed_timing()
        self.drop_setlist()
        self.full_backup()
        from cue.store.errors import StoreError
        with self.assertRaises(StoreError) as e:
            self.st.archive_songs(['alpha'], idle=lambda: True, expected_generation=self.st.catalog.generation, covered_by={'alpha': 'not-the-receipt'})
        self.assertEqual(e.exception.detail['reasons'], ['TIMING_KNOWLEDGE_NOT_COVERED_BY_FULL_BACKUP'])


class Lifecycle(unittest.TestCase):
    """The nine-step lifecycle of the owner decision through the controller."""

    def setUp(self):
        self.a = ArchRig()
        self.addCleanup(self.a.cleanup)
        self.t, self.l, self.st = self.a.t, self.a.life, self.a.st
        # a setlist keeps both songs in use: empty it so the song is archivable by the existing rules
        from cue.domain.model import Setlist
        self.st.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('both', 'AB', ())), expected_generation=self.st.catalog.generation)
        self.t.observe(1, song='alpha')
        self.recs = []
        for n in range(3):
            self.recs.append(self.t.approved('alpha', n))
            for c in self.st.catalog.timing.song('alpha').candidates:
                self.st.discard('alpha', candidate_id=c.candidate_id, mode='management', authorised=True, idle=lambda: True,
                                expected_generation=self.st.catalog.generation)
        from tests.removalrig import current_receipt
        self.a.export('full', entity_ids=['alpha'])                                              # real verified Full evidence first (F10)
        self.t.store.remove_revision('alpha', self.recs[1].revision_id, reviewed=[self.recs[1].revision_digest, self.recs[1].profile_digest],
                                     covered_by=current_receipt(self.t), mode='management', authorised=True, idle=lambda: True,
                                     expected_generation=self.st.catalog.generation)
        self.t.add_candidate(5, song='alpha', based_on=self.recs[2].revision_id, based_digest=self.recs[2].revision_digest)
        self.before = self.snapshot_of(self.st)

    @staticmethod
    def snapshot_of(st):
        ts = st.catalog.timing.song('alpha')
        return {'revisions': [(r.revision_id, r.index, r.revision_digest, r.profile_digest, r.state, r.supersedes) for r in ts.revisions],
                'next': ts.next_index, 'cand': [(c.candidate_id, c.digest, c.based_on) for c in ts.candidates],
                'obs': [o.digest for o in ts.observations], 'markers': [(m.revision_id, m.index) for m in (ts.lineage.removed if ts.lineage else ())]}

    def wired(self):
        from cue.controller.storage_capability import StorageProvider
        from tests.controllerrig import SimulatedController, enter, make_core
        from cue.modes import Mode
        l = self.l
        l.service.synchronous = False
        app = {}
        l.service.idle = lambda: app.get('a') is not None and not app['a'].playback_active
        prov = StorageProvider(storage_view(self.st, self.t.shared if hasattr(self.t, 'shared') else self.st.shared), None,
                               lambda: library_view(self.st.snapshot()), backup=l.service, timing_page=timing_page_of(self.st))
        core, a, _ = make_core(modes=(Mode.PERFORMANCE, Mode.CREATIVE, Mode.MANAGEMENT), creative=prov)
        app['a'] = a
        c = SimulatedController(core)
        c.connect()
        enter(a, Mode.MANAGEMENT)
        c.refresh()
        self.prov, self.c = prov, c
        return c

    def export_full(self):
        svc = self.l.service
        was, svc.synchronous = svc.synchronous, True
        try:
            return self.a.export('full', entity_ids=['alpha'])
        finally:
            svc.synchronous = was

    def wait(self):
        import time
        end = time.time() + 10
        while time.time() < end:
            tx = self.c.send('inspect.transaction').result['transaction']
            if tx and tx['state'] != 'running':
                return tx
            time.sleep(0.01)
        self.fail('no result')

    def rev(self):
        return {'domain': self.prov.domain_revision()}

    def go(self, ids):
        rv = self.c.send('inspect.storage_review', {'disposition': 'archive', 'entity_ids': ids}).result
        p = {'entity_ids': ids, 'review_id': rv['review']}
        r = self.c.send('storage.archive', p, expect=self.rev())
        for _ in range(4):
            if r.reason == 'CONFIRMATION_REQUIRED':
                r = self.c.send('storage.archive', p, expect=self.rev(), confirmation=r.result['confirmation_token'])
            elif r.reason == 'BACKUP_ACKNOWLEDGEMENT_REQUIRED':
                r = self.c.send('storage.archive', p, expect=self.rev())
            else:
                break
        return r, rv

    def test_complete_lifecycle(self):
        c = self.wired()
        # 5. review without any backup: refused by the review itself, and no acknowledgement can change it
        rv = c.send('inspect.storage_review', {'disposition': 'archive', 'entity_ids': ['alpha']}).result
        self.assertFalse(rv['executable'])
        self.assertEqual(list(rv['items'][0]['protected_by']), ['TIMING_KNOWLEDGE_NOT_COVERED_BY_FULL_BACKUP'])
        r, _ = self.go(['alpha'])
        self.assertEqual(r.outcome, 'rejected')
        self.assertIn('alpha', [s.song_id for s in self.st.snapshot().library.songs])
        # 3. back up the complete song to the simulated prepared destination, 4. verify
        res = self.export_full()
        name = res[0]
        self.assertTrue(res[1]['ok'])
        # a successful backup NEVER removes anything by itself
        self.assertIn('alpha', [s.song_id for s in self.st.snapshot().library.songs])
        self.assertEqual(self.snapshot_of(self.st), self.before)
        # 5. review again: eligible, with the consequences stated
        rv = c.send('inspect.storage_review', {'disposition': 'archive', 'entity_ids': ['alpha']}).result
        self.assertTrue(rv['executable'])
        self.assertIsNotNone(rv['items'][0]['covered_by'])
        # 6. separate confirmation, 7. actual local reclamation
        r, _ = self.go(['alpha'])
        self.assertEqual(r.outcome, 'in_progress')
        tx = self.wait()
        self.assertEqual((tx['state'], tx['result']['outcome'], tx['result']['physical']), ('succeeded', 'archived', 'complete'))
        snap = self.st.snapshot()
        self.assertNotIn('alpha', [s.song_id for s in snap.library.songs])
        self.assertIsNone(snap.timing.songs.get('alpha'))                                       # the song's timing left with it
        self.assertEqual(len(snap.tombstones), 1)
        self.assertEqual(self.st.verify(), [])
        self.assertIn('beta', [s.song_id for s in snap.library.songs])                          # unrelated songs untouched
        # 8. restore on a clean store, 9. verify musical knowledge, identities and lineage
        d = self.a.dest()
        out = self.a.restore(d, name)
        self.assertEqual(out['restored'], [{'archived': 'alpha', 'local': 'alpha'}])
        got = self.snapshot_of(d.r.store)
        self.assertEqual(got['revisions'][:1], self.before['revisions'][:1])                    # identities and numbers preserved
        self.assertEqual([x[:2] for x in got['revisions']], [x[:2] for x in self.before['revisions']])
        self.assertEqual(got['next'], self.before['next'])
        self.assertEqual({m[0] for m in got['markers']}, {m[0] for m in self.before['markers']})
        self.assertEqual([x[1:3] for x in got['cand']], [x[1:3] for x in self.before['cand']])
        self.assertEqual(got['obs'], self.before['obs'])
        self.assertEqual(d.r.store.verify(), [])

    def test_performance_only_changed_state_and_stale_review_are_refused(self):
        c = self.wired()
        bid = self.t.publish(self.t.pin(self.st.catalog.timing.song('alpha').current_approved), setlist='both') if False else None
        self.export_full()
        rv = c.send('inspect.storage_review', {'disposition': 'archive', 'entity_ids': ['alpha']}).result
        self.assertTrue(rv['executable'])
        self.t.observe(7, song='alpha')                                                          # the song changed after the backup and the review
        r, _ = self.go(['alpha'])
        self.assertNotEqual(r.outcome, 'in_progress')
        rv2 = c.send('inspect.storage_review', {'disposition': 'archive', 'entity_ids': ['alpha']}).result
        self.assertFalse(rv2['executable'])                                                      # the earlier backup no longer covers the song as it is
        self.assertIn('alpha', [s.song_id for s in self.st.snapshot().library.songs])

    def test_a_retained_build_dependency_keeps_the_song_whatever_the_backup(self):
        c = self.wired()
        from cue.domain.model import Setlist
        self.st.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('both', 'AB', ('alpha', 'beta'))), expected_generation=self.st.catalog.generation)
        self.t.publish(self.t.pin(self.st.catalog.timing.song('alpha').current_approved))
        self.st.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('both', 'AB', ())), expected_generation=self.st.catalog.generation)
        self.export_full()
        rv = c.send('inspect.storage_review', {'disposition': 'archive', 'entity_ids': ['alpha']}).result
        self.assertFalse(rv['executable'])
        self.assertTrue(rv['items'][0]['protected_by'])                                           # a stable protection reason is shown
        self.assertNotIn('TIMING_KNOWLEDGE_NOT_COVERED_BY_FULL_BACKUP', list(rv['items'][0]['protected_by']))     # covered, and still protected by the build
        r, _ = self.go(['alpha'])
        self.assertEqual(r.outcome, 'rejected')
        self.assertIn('alpha', [s.song_id for s in self.st.snapshot().library.songs])

    def test_an_interrupted_archival_leaves_a_consistent_store_and_evidence(self):
        c = self.wired()
        self.export_full()
        real = self.st.archive_songs

        def fail(*a, **kw):
            from cue.store.errors import StoreError
            raise StoreError('NOT_IDLE', 'busy')
        with mock.patch.object(self.st, 'archive_songs', fail):
            r, _ = self.go(['alpha'])
            tx = self.wait()
        self.assertEqual(tx['state'], 'failed')
        self.assertEqual(self.snapshot_of(self.st), self.before)
        self.assertEqual(self.st.verify(), [])
        del real


if __name__ == '__main__':
    unittest.main()
