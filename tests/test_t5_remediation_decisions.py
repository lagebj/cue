"""PR 39 remediation: the owner decisions D-T5-1 to D-T5-4 recorded as ACCEPTED are demonstrated on the production path.

D-T5-1 a restore may consume catalog generations; strict record ordering stays; recovery, fences, validation, planning, evidence and selection are safe.
D-T5-2 a Performance restore numbers revisions locally (documents and digests unchanged); a Full restore keeps the whole retained history.
D-T5-3 projected admission uses a conservative upper bound; the actual export is measured on its authoritative scope.
D-T5-4 grouped planning stays a service capability with complete, trustworthy results (no UI)."""
import unittest

from cue.archive import viability as VB
from cue.store import errors as E
from cue.store.errors import StoreError
from tests.timingarchiverig import ArchRig


class Base(unittest.TestCase):
    def setUp(self):
        self.a = ArchRig()
        self.addCleanup(self.a.cleanup)
        self.t, self.st = self.a.t, self.a.st
        self.t.observe(1)
        self.r1 = self.t.approved('alpha', 0)
        self.r2 = self.t.approved('alpha', 1, rev='r1')                 # a second approved revision: index 2, supersedes the first


class GenerationTests(Base):
    def test_a_restore_advances_the_generation_keeps_strict_ordering_and_is_safe_everywhere(self):
        name = self.a.export('full', entity_ids=['alpha', 'beta'])[0]
        d = self.a.dest()
        st = d.r.store
        g0, sel0, active0 = st.catalog.generation, st.selection.seq if st.selection else 0, (st.snapshot().active, st.snapshot().previous)
        rev0 = st.snapshot().revision
        plan = self.a.plan(d, name)
        self.a.restore(d, name)
        self.assertGreater(st.catalog.generation, g0 + 1)                  # a generation is a durable state identifier, not a count of operator actions
        seqs = [r.seq for r in st.catalog.timing.song('alpha').revisions]
        self.assertEqual(seqs, sorted(set(seqs)))                          # the strictly ordered record contract is kept, not relaxed
        self.assertEqual((st.snapshot().active, st.snapshot().previous), active0)   # selection isolation
        self.assertEqual(st.selection.seq if st.selection else 0, sel0)
        with self.assertRaises(StoreError) as cm:                          # the existing generation fence: the pre-restore revision is stale
            st.commit_library(edit=lambda lib, new: lib, expected_generation=g0)
        self.assertEqual(cm.exception.code, E.REVISION_CONFLICT)
        d.restart()                                                        # transaction recovery and catalog validation accept the state
        self.assertEqual(d.r.store.catalog.generation, st.catalog.generation)
        self.assertNotEqual(self.a.plan(d, name)['plan'], plan['plan'])    # a plan made before the restore no longer matches (restore planning)
        self.assertGreater(d.r.store.snapshot().revision, rev0)            # evidence and revision stay monotonic


class RenumberingTests(Base):
    def pinned_performance(self):
        bid = self.t.publish(self.t.pin(self.r2))
        return self.a.export('performance', setlist_id='both', build_id=bid)[0]

    def test_performance_restore_numbers_locally_documents_unchanged_and_says_so(self):
        name = self.pinned_performance()
        d = self.a.dest()
        plan = self.a.plan(d, name)
        (n,) = plan['timing']['local_revision_numbering']
        self.assertEqual((n['archived_index'], n['local_index'], n['predecessor_not_in_archive'], n['documents_unchanged']), (2, 1, True, True))
        self.assertIn('not an exact reconstruction', n['note'])
        self.a.restore(d, name)
        got = d.r.store.catalog.timing.song('alpha').revisions
        (rec,) = got
        self.assertEqual((rec.index, rec.supersedes), (1, None))
        self.assertEqual((rec.revision_digest, rec.profile_digest), (self.r2.revision_digest, self.r2.profile_digest))   # immutable documents untouched

    def test_the_re_exported_logical_record_differs_and_is_never_presented_as_the_original(self):
        name = self.pinned_performance()
        original = self.a.manifest(name)['timing']['profiles'][0]
        d = self.a.dest()
        self.a.restore(d, name)
        (b,) = d.r.store.snapshot().builds
        sid = d.r.store.catalog.library.setlists[0].setlist_id
        before = set(d.archives())
        _, tx = d.backup('performance', setlist_id=sid, build_id=b.build_id)
        self.assertTrue(tx['result']['ok'], tx)
        (again,) = set(d.archives()) - before
        redone = self.a.jload(f'{d.media_dir}/{again}/manifest.json')['timing']['profiles'][0]
        self.assertEqual((original['index'], redone['index'], redone['supersedes']), (2, 1, None))     # the logical record differs...
        for k in ('revision_digest', 'profile_digest', 'revision_id', 'state'):
            self.assertEqual(original[k], redone[k])                                                    # ...the immutable meaning does not
        self.assertNotEqual(original, redone)                                                           # so the two are never the same evidence

    def test_a_full_restore_keeps_the_whole_retained_history_and_never_applies_the_relaxation(self):
        name = self.a.export('full', entity_ids=['alpha'])[0]
        d = self.a.dest()
        self.assertEqual(self.a.plan(d, name)['timing']['local_revision_numbering'], [])
        self.a.restore(d, name)
        got = d.r.store.catalog.timing.song('alpha').revisions
        self.assertEqual([r.index for r in got], [1, 2])
        self.assertEqual(got[1].supersedes, got[0].revision_id)


class BoundTests(Base):
    def test_the_projected_upper_bound_never_underestimates_the_actual_export(self):
        snap = self.st.snapshot()
        projected = self.st._viability_measure(self.st.catalog, ['alpha'])
        src = self.a.life.service.build_source(snap, 'full', 'songs', ['alpha'], None)
        actual = VB.measure_source(src, chunk_size=1000)
        for dim in VB.DIMENSIONS:
            if dim in ('chunks', 'manifest', 'chunk_size', 'payload_bytes'):
                continue                                                   # chunking and serialisation depend on the destination's chunk size
            self.assertGreaterEqual(projected.get(dim), actual.get(dim), dim)


class GroupingTests(Base):
    def test_a_group_never_claims_to_reconstruct_a_published_performance(self):
        self.t.publish(self.t.pin(self.r2))
        g = self.a.life.service.plan_backup_groups(self.a.life.media_id, 'both')
        self.assertFalse(g['splits_published_performance'])
        self.assertEqual({s for grp in g['groups'] for s in grp['songs']} | {o['song'] for o in g['oversized']}, {'alpha', 'beta'})
        self.assertIn('none replaces a backup of the published performance', g['note'])
        self.assertIn('allocation', g)
