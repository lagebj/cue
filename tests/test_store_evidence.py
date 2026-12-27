"""V4.3 durable evidence and explicit archival at the STORE level: receipts, restore records, tombstones, compaction,
uncertain durability, and archival (metadata commit before physical reclamation, independent protection, fault
injection including genuine child-process death). REAL temporary filesystem; nothing here is OptiPlex evidence."""
import errno
import os
import unittest

from cue.store import errors as E
from cue.store import evidence as EV
from cue.store import layout as L
from cue.store.errors import StoreError
from tests.storerig import (Hook, Rig, add_songs_and_setlist, audio, die_at, run_child, sha)


def songs_only(r, n=3):
    """n retained songs, no setlist: archival candidates."""
    srcs = [r.source(i) for i in range(1, n + 1)]
    from tests.storerig import _with_song, one_cue_song

    def edit(lib, new):
        for k, a in enumerate(new):
            lib = _with_song(lib, one_cue_song(f's{k + 1}', f'Song {k + 1}', a.asset_id))
        return lib
    r.store.commit_library(sources=srcs, edit=edit)


def attempt(r, songs=(('s1', 1, 'r1'),), closure=None, **kw):
    cl = closure if closure is not None else [sha(audio(1))]
    args = dict(profile='performance', scope='songs', setlist_id=None, songs=songs, closure=cl,
                export_id=L.new_id(), media_id='m-0123456789abcdef', media_label='CUE_BACKUP', clock='unavailable')
    args.update(kw)
    return r.store.begin_attempt(**args)


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.r = Rig()
        self.addCleanup(self.r.cleanup)
        songs_only(self.r)

    def test_an_attempt_is_evidence_before_anything_is_written_and_reads_interrupted_after_a_restart(self):
        a = attempt(self.r)
        snap = self.r.store.snapshot()
        self.assertEqual([x.status for x in snap.receipts], ['started'])            # running: not yet a failure
        st = self.r.reopen()
        rc = st.snapshot().receipts
        self.assertEqual([x.status for x in rc], ['interrupted'])                    # the process that wrote it is gone
        self.assertEqual(st.snapshot().pending, ())                                  # its intent was cleared by recovery
        self.assertIsNotNone(a['receipt_id'])

    def test_the_closure_is_protected_while_an_attempt_runs_and_released_after(self):
        a = attempt(self.r)
        self.assertIn(f'pending:{[t for t in self.r.store._active_exports][0]}',
                      self.r.store.references()[sha(audio(1))])
        self.r.store.collect()                                                       # a recovery in this process spares it
        self.assertEqual(len(self.r.store.snapshot().pending), 1)
        self.r.store.end_attempt(a['attempt'], status='failed', failure='TARGET_REMOVED')
        self.assertEqual(self.r.store.snapshot().pending, ())

    def test_verified_evidence_binds_exact_revisions_and_survives_restart(self):
        a = attempt(self.r)
        arc = {'name': 'CUE_x', 'format': 1, 'manifest_sha256': sha(b'm'), 'manifest_bytes': 10}
        out = self.r.store.end_attempt(a['attempt'], status='verified', archive=arc, exported_bytes=2000,
                                       completed='2026-12-27T10:00:00Z')
        self.assertEqual((out['recorded'], out['durable']), (True, True))
        st = self.r.reopen()
        (rc,) = st.snapshot().receipts
        self.assertEqual((rc.status, rc.songs, rc.exported_bytes), ('verified', (('s1', 1, 'r1'),), 2000))
        self.assertEqual(rc.archive['manifest_sha256'], sha(b'm'))

    def test_every_evidence_write_raises_the_one_domain_revision_by_one(self):
        before = self.r.store.snapshot().revision
        a = attempt(self.r)
        self.assertEqual(self.r.store.snapshot().revision, before + 1)
        self.r.store.end_attempt(a['attempt'], status='failed', failure='IO_FAILED')
        self.assertEqual(self.r.store.snapshot().revision, before + 2)
        st = self.r.reopen()
        self.assertEqual(st.snapshot().revision, before + 2)                          # durable, monotonic across restart

    def test_compaction_keeps_the_latest_verified_per_key_and_five_failures(self):
        arc = {'name': 'CUE_x', 'format': 1, 'manifest_sha256': sha(b'm'), 'manifest_bytes': 10}
        for _ in range(3):
            a = attempt(self.r)
            self.r.store.end_attempt(a['attempt'], status='verified', archive=arc)
        for _ in range(8):
            a = attempt(self.r)
            self.r.store.end_attempt(a['attempt'], status='failed', failure='IO_FAILED')
        rc = self.r.store.snapshot().receipts
        self.assertEqual(sum(1 for x in rc if x.status == 'verified'), 1)             # earlier verified of the SAME key superseded
        self.assertEqual(sum(1 for x in rc if x.status == 'failed'), 5)
        self.assertEqual(len(os.listdir(os.path.join(self.r.root, L.RECEIPTS))), 6)

    def test_a_failed_attempt_never_invalidates_an_earlier_verified_receipt(self):
        arc = {'name': 'CUE_x', 'format': 1, 'manifest_sha256': sha(b'm'), 'manifest_bytes': 10}
        a = attempt(self.r)
        self.r.store.end_attempt(a['attempt'], status='verified', archive=arc)
        for _ in range(9):
            b = attempt(self.r)
            self.r.store.end_attempt(b['attempt'], status='failed', failure='IO_FAILED')
        self.assertEqual(sum(1 for x in self.r.store.snapshot().receipts if x.status == 'verified'), 1)

    def test_a_different_song_set_is_a_different_key_and_both_are_kept(self):
        arc = {'name': 'CUE_x', 'format': 1, 'manifest_sha256': sha(b'm'), 'manifest_bytes': 10}
        for songs in ((('s1', 1, 'r1'),), (('s2', 1, 'r1'),)):
            a = attempt(self.r, songs=songs, closure=[sha(audio(1))])
            self.r.store.end_attempt(a['attempt'], status='verified', archive=arc)
        self.assertEqual(sum(1 for x in self.r.store.snapshot().receipts if x.status == 'verified'), 2)

    def test_evidence_that_cannot_be_written_leaves_the_started_record_and_raises(self):
        a = attempt(self.r)
        hook = Hook()
        self.r.store.fault = hook
        hook.arm('evidence.begin', errno.ENOSPC)
        with self.assertRaises(StoreError) as cm:
            self.r.store.end_attempt(a['attempt'], status='verified',
                                     archive={'name': 'n', 'format': 1, 'manifest_sha256': sha(b'm'), 'manifest_bytes': 1})
        self.assertEqual(cm.exception.code, E.STORAGE_FULL)
        rc = self.r.store.snapshot().receipts
        self.assertEqual([x.status for x in rc], ['interrupted'])                    # never reads as verified
        self.assertEqual(self.r.store.snapshot().pending, ())                         # protection ended

    def test_unconfirmed_durability_is_not_coverage_until_reconciled(self):
        a = attempt(self.r)
        hook = Hook()
        self.r.store.fault = hook
        hook.arm('evidence.syncing', errno.EIO)
        out = self.r.store.end_attempt(a['attempt'], status='verified',
                                       archive={'name': 'n', 'format': 1, 'manifest_sha256': sha(b'm'), 'manifest_bytes': 1})
        self.assertEqual((out['recorded'], out['durable']), (True, False))
        self.assertEqual([x.status for x in self.r.store.snapshot().receipts], ['unverified'])
        hook.disarm()
        self.r.store.reconcile()
        self.assertEqual([x.status for x in self.r.store.snapshot().receipts], ['verified'])

    def test_a_corrupt_evidence_file_is_reported_and_never_counts_but_blocks_nothing(self):
        a = attempt(self.r)
        self.r.store.end_attempt(a['attempt'], status='failed', failure='IO_FAILED')
        p = os.path.join(self.r.root, L.RECEIPTS, os.listdir(os.path.join(self.r.root, L.RECEIPTS))[0])
        with open(p, 'wb') as f:
            f.write(b'{"format":1')
        st = self.r.reopen()
        self.assertEqual(st.snapshot().receipts, ())
        self.assertIn(E.EVIDENCE_UNREADABLE, [x.code for x in st.snapshot().problems])
        self.assertEqual(st.collect().collection_refused, None)                       # history is not a retention root

    def test_a_newer_evidence_format_is_preserved_and_never_rewritten(self):
        a = attempt(self.r)
        self.r.store.end_attempt(a['attempt'], status='failed', failure='IO_FAILED')
        p = os.path.join(self.r.root, L.RECEIPTS, os.listdir(os.path.join(self.r.root, L.RECEIPTS))[0])
        import json
        doc = json.load(open(p))
        doc['format'] = 99
        raw = json.dumps(doc).encode()
        open(p, 'wb').write(raw)
        st = self.r.reopen()
        self.assertEqual(open(p, 'rb').read(), raw)
        self.assertEqual(st.snapshot().receipts, ())

    def test_an_unknown_attempt_is_refused(self):
        with self.assertRaises(StoreError) as cm:
            self.r.store.end_attempt(L.new_id(), status='failed')
        self.assertEqual(cm.exception.code, E.ATTEMPT_UNKNOWN)

    def test_an_export_may_name_only_retained_content(self):
        with self.assertRaises(StoreError) as cm:
            attempt(self.r, closure=[sha(b'not retained')])
        self.assertEqual(cm.exception.code, E.ASSET_UNKNOWN)

    def test_restore_records_are_persisted_and_bounded(self):
        for _ in range(EV.KEEP_RESTORES + 3):
            self.r.store.record_restore(export_id=L.new_id(), profile='full', manifest_sha256=sha(b'm'),
                                        songs=[('a', 'b', 1)], as_copy=True, completed=None, clock='unavailable')
        self.assertEqual(len(self.r.store.snapshot().restores), EV.KEEP_RESTORES)


class ArchivalTests(unittest.TestCase):
    def setUp(self):
        self.r = Rig()
        self.addCleanup(self.r.cleanup)
        songs_only(self.r)

    def objects(self):
        return sorted(os.listdir(os.path.join(self.r.root, 'objects')))

    def test_archival_commits_metadata_then_reclaims_exactly_the_unreferenced_bytes(self):
        self.assertEqual(len(self.objects()), 3)
        out = self.r.store.archive_songs(['s1'], idle=True)
        self.assertEqual((out['metadata'], out['physical']), ('committed', 'complete'))
        self.assertEqual(self.objects(), sorted([sha(audio(2)), sha(audio(3))]))
        self.assertGreater(out['reclaimed_bytes'], 0)
        snap = self.r.store.snapshot()
        self.assertEqual([s.song_id for s in snap.library.songs], ['s2', 's3'])
        (t,) = snap.tombstones
        self.assertEqual((t.song_id, t.label), ('s1', 'Song 1'))
        self.assertEqual(self.r.store.verify(), [])
        self.assertEqual(self.r.reopen().snapshot().tombstones[0].song_id, 's1')

    def test_a_shared_asset_stays_while_another_song_uses_it(self):
        from tests.storerig import _with_song, one_cue_song
        a_id = self.r.store.snapshot().library.songs[0].revisions[0].cues[0].layers[0].asset_id
        self.r.store.commit_library(edit=lambda lib, new: _with_song(lib, one_cue_song('twin', 'Twin', a_id, cue_id='twin-c')))
        out = self.r.store.archive_songs(['s1'], idle=True)
        self.assertIn(sha(audio(1)), self.objects())                                   # twin still retains it
        self.assertEqual(out['reclaimed_bytes'], 0)

    def test_a_song_in_a_setlist_a_build_a_pin_or_a_transaction_is_refused_by_the_store_itself(self):
        r = Rig()
        self.addCleanup(r.cleanup)
        r.store.commit_library(sources=[r.source(1), r.source(2), r.source(3)],
                               edit=add_songs_and_setlist([('a', 'A', 0), ('b', 'B', 1)]), pins_add=[sha(audio(3))])
        with self.assertRaises(StoreError) as cm:
            r.store.archive_songs(['a'], idle=True)
        self.assertIn('IN_SETLIST', cm.exception.detail['reasons'])
        b = r.store.publish_build('show')
        from cue.domain.model import Setlist
        r.store.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('show', 'Show', ('b',))))
        with self.assertRaises(StoreError) as cm:
            r.store.archive_songs(['a'], idle=True)
        self.assertIn('IN_PUBLISHED_BUILD', cm.exception.detail['reasons'])
        self.assertEqual(len(os.listdir(os.path.join(r.root, 'objects'))), 3)
        self.assertEqual(r.store.verify(), [])
        self.assertTrue(b)

    def test_a_song_being_exported_is_protected(self):
        a = attempt(self.r)
        with self.assertRaises(StoreError) as cm:
            self.r.store.archive_songs(['s1'], idle=True)
        self.assertIn('IN_TRANSACTION', cm.exception.detail['reasons'])
        self.r.store.end_attempt(a['attempt'], status='cancelled', failure='CANCELLED')
        self.assertEqual(self.r.store.archive_songs(['s1'], idle=True)['metadata'], 'committed')

    def test_not_idle_stale_generation_unknown_and_duplicate_selections_change_nothing(self):
        g = self.r.store.snapshot().generation
        for kw, code in (({'idle': False}, E.NOT_IDLE), ({'idle': True, 'expected_generation': g - 1}, E.REVISION_CONFLICT)):
            with self.assertRaises(StoreError) as cm:
                self.r.store.archive_songs(['s1'], **kw)
            self.assertEqual(cm.exception.code, code)
        for ids in (['nope'], ['s1', 's1'], []):
            with self.assertRaises(StoreError) as cm:
                self.r.store.archive_songs(ids, idle=True)
            self.assertEqual(cm.exception.code, E.ARCHIVAL_REFUSED)
        self.assertEqual((self.r.store.snapshot().generation, len(self.objects())), (g, 3))

    def test_failed_physical_cleanup_after_the_commit_is_reported_and_stays_accounted(self):
        hook = Hook()
        self.r.store.fault = hook
        self.r.objects_remove = self.r.store.objects.remove

        def refuse(d):
            raise OSError(errno.EIO, 'injected')
        self.r.store.objects.remove = refuse
        out = self.r.store.archive_songs(['s1'], idle=True)
        self.assertEqual(out['metadata'], 'committed')
        self.assertEqual(out['physical'], 'pending')
        self.assertEqual(out['reclaimed_bytes'], 0)
        self.assertGreater(out['remaining_unreferenced_bytes'], 0)
        self.assertIn(E.CLEANUP_FAILED, [p.code for p in self.r.store.snapshot().problems])
        self.assertEqual([s.song_id for s in self.r.store.snapshot().library.songs], ['s2', 's3'])
        self.r.store.objects.remove = self.r.objects_remove
        rep = self.r.store.collect()                                                    # the next recovery finishes it
        self.assertEqual(rep.objects_removed, 1)
        self.assertEqual(self.objects(), sorted([sha(audio(2)), sha(audio(3))]))

    def test_a_failure_before_the_commit_changes_nothing_and_leaves_no_tombstone(self):
        hook = Hook()
        self.r.store.fault = hook
        hook.arm('archive.catalog.before', errno.EIO)
        g = self.r.store.snapshot().generation
        with self.assertRaises(StoreError):
            self.r.store.archive_songs(['s1'], idle=True)
        snap = self.r.store.snapshot()
        self.assertEqual((snap.generation, len(snap.library.songs), snap.tombstones), (g, 3, ()))
        self.assertEqual(len(self.objects()), 3)
        self.assertEqual(os.listdir(os.path.join(self.r.root, L.RECEIPTS)), [])
        self.assertEqual(snap.pending, ())

    def test_death_at_every_boundary_leaves_the_old_or_the_new_state_never_a_blend(self):
        boundaries = ['archive.catalog.before', 'catalog.written', 'catalog.renamed', 'catalog.durable', 'intent.cleared',
                      'evidence.renamed']
        for b in boundaries:
            with self.subTest(boundary=b):
                r = Rig()
                self.addCleanup(r.cleanup)
                songs_only(r)
                code = run_child(lambda: (setattr(r.store, 'fault', die_at(b)), r.store.archive_songs(['s1'], idle=True)))
                self.assertEqual(code, 9)
                st = r.reopen()
                ids = [s.song_id for s in st.snapshot().library.songs]
                self.assertIn(ids, (['s1', 's2', 's3'], ['s2', 's3']))
                self.assertEqual(st.verify(), [])
                have = sorted(os.listdir(os.path.join(r.root, 'objects')))
                if 's1' in ids:                                                       # not committed: nothing lost
                    self.assertEqual(len(have), 3)
                    self.assertEqual(st.snapshot().tombstones, ())
                else:                                                                 # committed: reclaimed by recovery
                    self.assertEqual(have, sorted([sha(audio(2)), sha(audio(3))]))
                    self.assertEqual(len(st.snapshot().tombstones), 1)
                self.assertEqual(st.snapshot().pending, ())
                st.collect()                                                          # repeated recovery is idempotent
                self.assertEqual(sorted(os.listdir(os.path.join(r.root, 'objects'))), have)

    def test_an_uncertain_archival_commit_refuses_writes_until_reconciled_and_deletes_nothing(self):
        hook = Hook()
        self.r.store.fault = hook
        hook.arm('catalog.syncing', errno.EIO)
        with self.assertRaises(StoreError) as cm:
            self.r.store.archive_songs(['s1'], idle=True)
        self.assertEqual(cm.exception.code, E.COMMIT_UNCERTAIN)
        self.assertEqual(len(self.objects()), 3)                                       # nothing physical is touched
        with self.assertRaises(StoreError) as cm:
            self.r.store.archive_songs(['s2'], idle=True)
        self.assertEqual(cm.exception.code, E.STORE_UNRECONCILED)
        hook.disarm()
        self.r.store.reconcile()
        self.assertEqual(len(self.objects()), 2)

    def test_archival_is_never_an_ordinary_edit(self):
        with self.assertRaises(StoreError) as cm:
            self.r.store.commit_library(edit=lambda lib, new: __import__('dataclasses').replace(lib, songs=lib.songs[1:]))
        self.assertEqual(cm.exception.code, E.DESTRUCTIVE_TRANSITION)


if __name__ == '__main__':
    unittest.main()
