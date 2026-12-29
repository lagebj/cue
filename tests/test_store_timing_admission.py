"""V4T T2: storage admission and backup viability of timing transactions on the REAL store, the staged-delivery defensive guards
(a timing-dependent scope is never reported or exported as a complete format 1 backup), and independence from the creative SSD.
Real temporary store; the filesystem readings of the domain tests are simulated and are NOT appliance evidence."""
import os
import unittest
from dataclasses import replace
from unittest import mock

from cue.archive import viability as V
from cue.storage import domains as D
from cue.storage import inventory as I
from cue.storage import policy as P
from cue.storage.policy import GiB
from cue.store import errors as E
from cue.store import view as SV
from cue.store.errors import StoreError
from cue.store.shared import SharedStorage
from tests.storerig import Rig, rd, shared_for
from tests.timingstorerig import MODE, SONG, TimingRig


class Base(unittest.TestCase):
    def setUp(self):
        self.r = TimingRig(enable=True)
        self.addCleanup(self.r.cleanup)

    def ts(self):
        return self.r.store.catalog.timing.song(SONG)

    def refuses(self, code, fn, **detail):
        gen, cat = self.r.gen, rd(os.path.join(self.r.root, 'catalog.json'))
        with self.assertRaises(StoreError) as c:
            fn()
        self.assertEqual(c.exception.code, code, c.exception.detail)
        for k, v in detail.items():
            self.assertEqual(c.exception.detail.get(k), v)
        self.assertEqual((self.r.gen, rd(os.path.join(self.r.root, 'catalog.json'))), (gen, cat))
        self.assertEqual((os.listdir(os.path.join(self.r.root, 'pending')), os.listdir(os.path.join(self.r.root, 'staging'))), ([], []))
        self.assertEqual(self.r.store.shared.ledger.pending()[0], 0)               # nothing stays reserved
        return c.exception


class AdmissionTests(Base):
    def test_a_refused_reservation_changes_nothing_and_evicts_nothing(self):
        r = TimingRig(enable=True)
        self.addCleanup(r.cleanup)
        r.reopen(reserve=1 << 60)                             # a reserve no filesystem can satisfy
        before = set(r.store.catalog.objects)
        with self.assertRaises(StoreError) as c:
            r.observe(0)
        self.assertEqual(c.exception.code, E.STORAGE_REFUSED)
        self.assertEqual((r.store.catalog.timing.song(SONG).empty, set(r.store.catalog.objects)), (True, before))
        self.assertEqual(r.store.shared.ledger.pending()[0], 0)

    def test_a_category_ceiling_is_a_ceiling_not_a_reservation_and_is_enforced(self):
        pol = P.Policy.build(0)
        pol = pol.with_category(replace(pol.categories['timing'], ceiling=1))
        r = TimingRig(enable=True, policy=pol)
        self.addCleanup(r.cleanup)
        self.refuses_on(r)
        free = TimingRig(enable=True)
        self.addCleanup(free.cleanup)
        self.assertEqual(free.store.shared.ledger.pending()[0], 0)                      # the default 1 GiB reserves nothing

    def refuses_on(self, r):
        with self.assertRaises(StoreError) as c:
            r.observe(0)
        self.assertEqual(c.exception.code, E.STORAGE_REFUSED)
        self.assertEqual(c.exception.detail['reasons'], ['CATEGORY_CEILING_EXCEEDED'])
        self.assertEqual(c.exception.detail['category'], 'timing')
        self.assertTrue(r.store.catalog.timing.song(SONG).empty)

    def test_the_ledger_is_settled_with_the_actual_bytes_after_each_operation(self):
        self.r.observe(0)
        self.r.add_candidate(0)
        self.r.approve()
        self.assertEqual(self.r.store.shared.ledger.pending()[0], 0)
        usage = self.r.store.usage_by_category()
        self.assertGreater(usage['timing'], 0)
        self.assertEqual(self.r.store.shared.ledger.usage().get('timing', 0), usage['timing'])

    def test_reuse_of_an_existing_document_writes_no_object_and_still_commits_the_catalog(self):
        self.r.add_candidate(0)
        self.r.approve()
        rv = self.ts().revisions[0]
        before = os.listdir(os.path.join(self.r.root, 'objects'))
        self.r.store.return_to_revision(SONG, rv.revision_id, song_revision_id='r1', **MODE, idle=True, expected_generation=self.r.gen)
        self.assertEqual(os.listdir(os.path.join(self.r.root, 'objects')), before)


class ViabilityAdmissionTests(Base):
    def limits(self, **kw):
        return mock.patch.dict(V.LIMITS, kw)

    def test_a_change_that_would_make_a_recoverable_scope_unrecoverable_is_refused_before_commit(self):
        with self.limits(digests=3):                  # the song holds two audio digests
            self.r.observe(0)                                   # 3 digests: at the limit
            self.refuses(E.BACKUP_NOT_VIABLE, lambda: self.r.add_candidate(0), scope='song')
        self.assertEqual(len(self.ts().observations), 1)

    def test_the_refusal_names_the_dimension_and_why(self):
        with self.limits(digests=2):
            e = self.refuses(E.BACKUP_NOT_VIABLE, lambda: self.r.observe(0))
            self.assertEqual({tuple(x) for x in e.detail['reasons']}, {('digests', 'NEWLY_UNRECOVERABLE')})

    def test_an_already_oversized_scope_may_not_worsen_but_an_improving_change_is_allowed(self):
        self.r.observe(0)
        self.r.add_candidate(0)
        with self.limits(digests=2):                  # now the scope (3 digests + candidate) is oversized
            self.refuses(E.BACKUP_NOT_VIABLE, lambda: self.r.observe(1), reasons=[['digests', 'WORSENED']])
            self.refuses(E.BACKUP_NOT_VIABLE, lambda: self.r.approve())                 # +2 documents
            cur = self.ts().current_candidate
            self.r.store.discard(SONG, candidate_id=cur.candidate_id, **MODE, idle=True, expected_generation=self.r.gen)      # improving
            self.r.store.discard(SONG, observation=self.ts().observations[0].digest, **MODE, idle=True, expected_generation=self.r.gen)
        self.assertTrue(self.ts().empty)

    def test_a_state_change_that_adds_no_document_is_not_a_worsening(self):
        self.r.add_candidate(0)
        self.r.approve()
        rv = self.ts().revisions[0]
        with self.limits(digests=2):
            self.r.store.retire(SONG, rv.revision_id, **MODE, idle=True, expected_generation=self.r.gen)

    def test_an_oversized_scope_of_another_song_never_blocks_this_one(self):
        r = TimingRig(enable=True, songs=('alpha', 'beta'))
        self.addCleanup(r.cleanup)
        r.observe(0, song='beta')
        r.add_candidate(0, song='beta')
        with mock.patch.dict(V.LIMITS, {'digests': 4}):        # beta (2 + 2 documents) is at the limit; alpha has room
            r.observe(0, song='alpha')
            with self.assertRaises(StoreError) as c:
                r.observe(1, song='beta')
            self.assertEqual(c.exception.code, E.BACKUP_NOT_VIABLE)

    def test_a_setlist_larger_than_one_archive_never_blocks_a_song_that_is_recoverable_on_its_own(self):
        """F03 (decision D5): an editable setlist is not an indivisible admission scope; a Full setlist is backed up in independently
        complete groups of songs, so only the affected song's own complete Full closure is judged."""
        from cue.domain.model import Setlist
        r = TimingRig(enable=True, songs=('alpha', 'beta'))
        self.addCleanup(r.cleanup)
        r.store.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('show', 'Show', ('alpha', 'beta'))), expected_generation=r.gen)
        with self.limits(digests=3):                    # each song: 2 audio digests (+1 document fits); the setlist: 4 + documents does not
            r.observe(0, song='alpha')                  # succeeds although the setlist closure now exceeds the archive limit
            self.assertEqual(len(r.store.catalog.timing.song('alpha').observations), 1)
            r.observe(0, song='beta')                   # and so does the other song of the same setlist
            with self.assertRaises(StoreError) as c:    # but a change that makes ONE song newly unrecoverable is refused
                r.add_candidate(0, song='alpha')
            self.assertEqual((c.exception.code, c.exception.detail['scope']), (E.BACKUP_NOT_VIABLE, 'song'))
            self.assertEqual(len(r.store.catalog.timing.song('alpha').observations), 1)
            self.assertEqual(len(r.store.catalog.timing.song('alpha').candidates), 0)

    def test_an_unevaluable_scope_fails_closed(self):
        with mock.patch.object(V, 'measure', side_effect=V.NotEvaluable('size unknown')):
            self.refuses(E.BACKUP_NOT_VIABLE, lambda: self.r.observe(0))

    def test_enabling_timing_and_operations_without_timing_keep_v43_behaviour(self):
        r = TimingRig()
        self.addCleanup(r.cleanup)
        with mock.patch.object(V, 'measure', side_effect=AssertionError('the evaluator must not run')):
            r.enable()                                          # no timing records: nothing to evaluate
            r.store.commit_library(sources=[r.source(77)], expected_generation=r.gen)


class LibraryMutationGuardTests(Base):
    def setUp(self):
        super().setUp()
        self.r.add_candidate(0)
        self.r.approve()

    def test_a_song_that_holds_timing_cannot_be_removed_by_a_library_edit(self):
        from dataclasses import replace as rep
        with self.assertRaises(StoreError) as c:
            self.r.store.commit_library(edit=lambda lib, new: rep(lib, songs=()), expected_generation=self.r.gen)
        self.assertEqual(c.exception.code, E.DESTRUCTIVE_TRANSITION)
        self.assertIn(SONG, str(c.exception.detail))

    def test_editing_a_timing_song_into_an_unviable_backup_is_refused(self):
        from dataclasses import replace as rep
        from cue.domain.model import Cue, Extent, Layer, Termination

        def edit(lib, new):
            lib = lib.begin_revision(SONG)
            s = lib.song(SONG)
            cue = Cue('alpha-new', 'new', Termination.LEGACY, (Layer('alpha-nl', new[0].asset_id, 'A', Extent.FINITE),))
            return rep(lib, songs=tuple(rep(x, draft=rep(x.draft, cues=x.draft.cues + (cue,))) if x.song_id == SONG else x for x in lib.songs))
        gen = self.r.gen
        with mock.patch.dict(V.LIMITS, {'digests': 4}):            # 2 audio + 2 timing documents: at the limit
            with self.assertRaises(StoreError) as c:
                self.r.store.commit_library(sources=[self.r.source(99)], edit=edit, expected_generation=gen)
        self.assertEqual(c.exception.code, E.BACKUP_NOT_VIABLE)
        self.assertEqual(self.r.gen, gen)
        self.assertEqual(os.listdir(os.path.join(self.r.root, 'staging')), [])

    def test_a_song_without_timing_is_edited_exactly_as_before(self):
        r = TimingRig(enable=True, songs=('alpha', 'beta'))
        self.addCleanup(r.cleanup)
        r.observe(0, song='alpha')
        with mock.patch.dict(V.LIMITS, {'digests': 1, 'assets': 1}):               # beta's own scope is "oversized", and unrelated to alpha's timing
            r.store.commit_library(edit=lambda lib, new: lib.begin_revision('beta'), expected_generation=r.gen)


class DefensiveBackupGuardTests(Base):
    def setUp(self):
        super().setUp()
        self.r.observe(0)

    def inventory(self, receipts=()):
        return SV.inventory_from_snapshot(self.r.store.snapshot())

    def test_a_timing_song_is_never_reported_fully_backed_up_by_a_legacy_receipt(self):
        snap = self.r.store.snapshot()
        inv = SV.inventory_from_snapshot(snap)
        song = next(s for s in inv.songs if s.song_id == SONG)
        self.assertTrue(song.has_timing)
        # A LEGACY receipt binds the fingerprints a format 1 export computes: no timing component (V4T T4 made the song's own fingerprints
        # carry one, so the song's current fingerprints are no longer what a legacy receipt holds). Its closure may even name every
        # object the song retains; it is still not coverage of timing state it never bound.
        from cue.domain import fingerprint as FP
        legacy_fps = FP.song_fingerprints(self.r.store.catalog.library, SONG)
        full = I.Receipt('r1', {SONG: song.revision}, 'full', 'verified', frozenset(song.assets) | song.editable_digests, 'USB', 1, None,
                         {SONG: legacy_fps})
        cov = I.coverage(replace(inv, receipts=(full,)), song)
        self.assertNotEqual(cov['state'], I.BACKED_UP)
        self.assertIn(I.TIMING, cov['unbacked_roles'])
        self.assertIn(I.EDITABLE, cov['unbacked_roles'])

    def test_a_song_without_timing_keeps_its_coverage_exactly(self):
        r = TimingRig(enable=True, songs=('alpha', 'beta'))
        self.addCleanup(r.cleanup)
        r.observe(0, song='alpha')
        inv = SV.inventory_from_snapshot(r.store.snapshot())
        beta = next(s for s in inv.songs if s.song_id == 'beta')
        self.assertFalse(beta.has_timing)
        full = I.Receipt('r1', {'beta': beta.revision}, 'full', 'verified', frozenset(beta.assets), 'USB', 1, None,
                         {'beta': (beta.playback_fp, beta.editable_fp)})
        self.assertEqual(I.coverage(replace(inv, receipts=(full,)), beta)['state'], I.BACKED_UP)

    def test_archive_and_delete_of_a_song_holding_timing_is_refused_by_the_store(self):
        with self.assertRaises(StoreError) as c:
            self.r.store.archive_songs([SONG], idle=True, expected_generation=self.r.gen)
        self.assertEqual(c.exception.code, E.ARCHIVAL_REFUSED)
        self.assertIn('TIMING_KNOWLEDGE_NOT_COVERED_BY_FULL_BACKUP', str(c.exception.detail))   # D-T6-2 (was HAS_TIMING_KNOWLEDGE): without a verified Full receipt the store still refuses
        self.assertIn(SONG, [s.song_id for s in self.r.store.catalog.library.songs])

    def test_the_blocker_is_the_stores_own_last_word(self):
        self.assertIn((SONG, 'TIMING_KNOWLEDGE_NOT_COVERED_BY_FULL_BACKUP'), self.r.store._archive_blockers([SONG]))

    def test_a_song_whose_timing_was_never_enabled_is_not_blocked(self):
        r = TimingRig()
        self.addCleanup(r.cleanup)
        self.assertEqual([b for _, b in r.store._archive_blockers([SONG]) if b.startswith('TIMING_KNOWLEDGE')], [])

    def test_no_timing_survives_silently_a_restore_or_library_edit_that_would_replace_the_song(self):
        before = self.ts()
        with self.assertRaises(StoreError):
            self.r.store.commit_library(edit=lambda lib, new: replace(lib, songs=tuple(s for s in lib.songs if s.song_id != SONG)),
                                        expected_generation=self.r.gen)
        self.assertEqual(self.ts(), before)


class StorageDomainIndependenceTests(Base):
    """The timing documents live only on performance storage and use the existing performance authority; the creative SSD is irrelevant."""

    def setUp(self):
        from tests.test_storage_domains import CRE, PERF, UUID, World
        self.w = World()
        self.perf, self.cre, self.uuid = PERF, CRE, UUID
        self.r = TimingRig(enable=True)
        self.addCleanup(self.r.cleanup)
        ss = self.r.store.shared
        self.d = D.StorageDomains(PERF, P.Policy.build(0), self.w.probes, D.CreativeSpec(CRE, UUID), self.w.measure, self.w.clock,
                                  performance=D.Authority.from_shared(ss))

    def test_timing_uses_the_one_performance_ledger_and_no_second_ledger_exists(self):
        self.assertIs(self.d.ledger(D.PERFORMANCE), self.r.store.shared.ledger)
        self.r.observe(0)
        self.assertEqual(self.d.ledger(D.PERFORMANCE).usage().get('timing', 0), self.r.store.usage_by_category()['timing'])
        self.assertNotIn('timing', self.d.authority(D.CREATIVE).policy.categories)

    def test_a_missing_or_full_creative_disk_does_not_affect_timing(self):
        self.d.refresh()                                          # the creative mount is absent
        self.r.observe(0)
        self.w.mount_creative()
        self.w.disks[2].set_used(990)                             # the creative filesystem is full
        self.d.refresh()
        self.r.add_candidate(0)
        self.r.approve()
        self.assertEqual(len(self.ts().revisions), 1)

    def test_the_timing_category_is_refused_on_the_creative_domain(self):
        self.w.mount_creative()
        self.d.refresh()
        from cue.storage.ledger import Request
        self.assertFalse(self.d.admit(D.CREATIVE, Request('timing', 1, 1)).ok)

    def test_a_single_filesystem_installation_works(self):
        d = D.StorageDomains(self.perf, P.Policy.build(0), self.w.probes, None, self.w.measure, self.w.clock,
                             performance=D.Authority.from_shared(self.r.store.shared))
        d.refresh()
        self.r.observe(0)
        self.assertIsNone(d.authority(D.CREATIVE))

    def ts(self):
        return self.r.store.catalog.timing.song(SONG)


if __name__ == '__main__':
    unittest.main()
