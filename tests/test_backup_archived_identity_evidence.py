"""PR 40 final remediation, F15: archival evidence that cannot be read, or is not confirmed durable, is NEVER proof that a song identity was unused.
Real temporary stores, real archives on a simulated medium, real restore planning and execution, real evidence files corrupted on disk, real process
death at evidence boundaries. No hardware."""
import errno
import os
import unittest
from unittest import mock

from cue.store import evidence as EV
from cue.store import layout as L
from cue.store.errors import StoreError
from tests.storerig import die_at, run_child
from tests.test_backup_archived_identity import Base
from tests.removalrig import clean_dest


class Hook:
    def __init__(self):
        self.armed = {}

    def arm(self, name, err=errno.EIO):
        self.armed[name] = err

    def __call__(self, name):
        e = self.armed.pop(name, None)
        if e:
            raise OSError(e, os.strerror(e))


class Evidence(Base):
    def tomb_files(self):
        return [os.path.join(self.st._p(L.RECEIPTS), t.tombstone_id + '.json') for t in self.st._evidence.values() if isinstance(t, EV.Tombstone)]

    def corrupt(self, path):
        with open(path, 'wb') as f:
            f.write(b'{ not json')

    def restart(self):
        self.a.life.restart()
        self.st = self.a.life.service.store
        return self.st

    def second_archival(self):
        """A restore of B, then a second archival of the same identity (a newer tombstone): returns archive C."""
        self.archive(self.rid_b)
        self.a.restore(self.a.life, self.B)
        self.t.songs = tuple(self.live())
        C, _ = self.a.export('full', entity_ids=['alpha'])
        self.archive()
        return C

    def compact_to_one(self):
        with mock.patch.object(EV, 'KEEP_TOMBSTONES', 1):
            with self.st._mutex, self.st.shared.writers:
                self.st._compact_evidence()
                self.st._publish_snapshot()

    def actions(self, *names):
        return [self.row(n)[1] for n in names]

    def assert_copy_only(self, name, reason):
        plan, row = self.row(name)
        self.assertEqual((row['action'], row['conflict'], row['reason']), ('copy', True, reason))
        before = set(self.live())
        self.a.restore(self.a.life, name)
        self.assertNotIn('alpha', self.live())                                                   # the original identity is NOT recreated
        new = set(self.live()) - before
        self.assertEqual(len(new), 1)                                                            # the operator keeps a safe independent copy
        return new.pop()

    # ---- 1 / 12
    def test_1_a_corrupted_tombstone_then_restart_never_restores_the_original_identity(self):
        self.archive(self.rid_b)
        (path,) = self.tomb_files()
        self.corrupt(path)
        st = self.restart()
        self.assertEqual(st.snapshot().evidence_history, 'unreadable')
        self.assertIn('EVIDENCE_UNREADABLE', [p.code for p in st.snapshot().problems])             # still visible after restart
        copy = self.assert_copy_only(self.A, 'ARCHIVE_EVIDENCE_UNREADABLE')
        self.assertEqual(self.revisions(copy), [1, 2])                                           # the historical work is still recoverable, as a copy

    def test_12_with_trustworthy_evidence_the_exact_archive_restores_the_exact_state(self):
        self.archive(self.rid_b)
        st = self.restart()
        self.assertEqual(st.snapshot().evidence_history, 'complete')
        _p, row = self.row(self.B)
        self.assertEqual((row['action'], row.get('reason')), ('restore', None))
        self.a.restore(self.a.life, self.B)
        self.assertEqual(self.revisions(), [2])

    def test_1b_even_the_exact_archive_is_a_copy_while_history_is_unreadable_and_the_operator_keeps_a_path(self):
        self.archive(self.rid_b)
        self.corrupt(self.tomb_files()[0])
        self.restart()
        _p, row = self.row(self.B)
        self.assertEqual((row['action'], row['reason']), ('copy', 'ARCHIVE_EVIDENCE_UNREADABLE'))
        _p, row = self.row(self.B, conflict='skip')
        self.assertEqual(row['action'], 'skip')
        # an UNRELATED song in the same archive family is not forbidden: ordinary restoration of a never-archived clean destination is unchanged
        d, pr = clean_dest(self.a)
        self.a.restore(d, self.A)
        self.assertIn('alpha', [x.song_id for x in pr.store.snapshot().library.songs])

    # ---- 2
    def test_2_a_corrupted_summary_then_restart(self):
        C = self.second_archival()
        self.compact_to_one()
        (summary,) = [t for t in self.st._evidence.values() if isinstance(t, EV.Tombstone) and t.summary]
        self.corrupt(os.path.join(self.st._p(L.RECEIPTS), summary.tombstone_id + '.json'))
        self.restart()
        self.assertEqual(self.st.snapshot().evidence_history, 'unreadable')
        _p, row = self.row(C)
        self.assertEqual((row['action'], row['reason']), ('copy', 'ARCHIVE_EVIDENCE_UNREADABLE'))

    # ---- 3
    def test_3_an_older_readable_tombstone_is_not_authoritative_when_newer_evidence_is_unreadable(self):
        self.archive(self.rid_b)
        self.a.restore(self.a.life, self.B)
        self.t.songs = tuple(self.live())
        C, _ = self.a.export('full', entity_ids=['alpha'])
        self.archive()                                                                           # newest tombstone names C
        newest = max((t for t in self.st._evidence.values() if isinstance(t, EV.Tombstone)), key=lambda t: t.seq)
        self.corrupt(os.path.join(self.st._p(L.RECEIPTS), newest.tombstone_id + '.json'))
        self.restart()
        older = [t for t in self.st.snapshot().tombstones if t.song_id == 'alpha']
        self.assertEqual(len(older), 1)                                                          # the readable one names B ...
        _p, row = self.row(self.B)
        self.assertEqual((row['action'], row['reason']), ('copy', 'ARCHIVE_EVIDENCE_UNREADABLE'))  # ... and still must not restore the original identity

    # ---- 4
    def test_4_unreadable_evidence_directory_entries(self):
        self.archive(self.rid_b)
        root = self.st._p(L.RECEIPTS)
        for kind in ('dir', 'symlink', 'stray'):
            with self.subTest(kind=kind):
                path = os.path.join(root, {'dir': os.urandom(0).hex() + '11111111-1111-4111-8111-111111111111.json', 'symlink': '22222222-2222-4222-8222-222222222222.json',
                                           'stray': 'notes.txt'}[kind])
                if kind == 'dir':
                    os.mkdir(path)
                elif kind == 'symlink':
                    os.symlink('/nonexistent', path)
                else:
                    open(path, 'w').write('x')
                self.restart()
                self.assertEqual(self.st.snapshot().evidence_history, 'unreadable')
                self.assertEqual(self.row(self.A)[1]['reason'], 'ARCHIVE_EVIDENCE_UNREADABLE')
                (os.rmdir if kind == 'dir' else os.unlink)(path)
                self.restart()
                self.assertEqual(self.st.snapshot().evidence_history, 'complete')                # removed by the operator: trusted again, not before

    def test_4b_an_unlistable_evidence_directory_is_unreadable_not_empty(self):
        self.archive(self.rid_b)
        real = os.listdir

        def deny(path='.'):
            if os.path.basename(str(path)) == L.RECEIPTS:
                raise PermissionError(errno.EACCES, 'denied')
            return real(path)
        with mock.patch('cue.store.store.os.listdir', side_effect=deny):
            self.restart()
            self.assertEqual(self.st.snapshot().evidence_history, 'unreadable')
            self.assertEqual(self.st.snapshot().tombstones, ())
            self.assertEqual(self.row(self.A)[1]['action'], 'copy')

    # ---- 5
    def test_5_evidence_exceeding_its_bound_is_unreadable_not_empty(self):
        self.archive(self.rid_b)
        with mock.patch.object(EV, 'KEEP_VERIFIED', 1), mock.patch.object(EV, 'KEEP_RESTORES', 1), \
                mock.patch.object(EV, 'KEEP_TOMBSTONES', 1), mock.patch.object(EV, 'KEEP_FAILED', 1):
            root = self.st._p(L.RECEIPTS)
            for i in range(20):
                open(os.path.join(root, 'junk%d.txt' % i), 'w').write('x')
            self.restart()
            self.assertEqual(self.st.snapshot().evidence_history, 'unreadable')
            self.assertEqual(self.row(self.A)[1]['reason'], 'ARCHIVE_EVIDENCE_UNREADABLE')
            self.assertEqual(self.row(self.B)[1]['action'], 'copy')

    # ---- 6
    def test_6_an_unconfirmed_summary_drops_nothing_and_history_reads_unconfirmed(self):
        self.second_archival()
        before = {t.tombstone_id for t in self.st._evidence.values() if isinstance(t, EV.Tombstone)}
        with mock.patch.object(EV, 'KEEP_TOMBSTONES', 1), mock.patch('cue.store.store.fsio.fsync_dir', side_effect=OSError(errno.EIO, 'io')):
            with self.st._mutex, self.st.shared.writers:
                self.st._compact_evidence()
                self.st._publish_snapshot()
        after = {t.tombstone_id for t in self.st._evidence.values() if isinstance(t, EV.Tombstone)}
        self.assertTrue(before <= after)                                                        # every protective tombstone is still there (plus the unconfirmed summary)
        self.assertEqual(self.st.snapshot().evidence_history, 'unconfirmed')
        self.assertEqual(self.row(self.A)[1]['reason'], 'ARCHIVE_EVIDENCE_UNCONFIRMED')
        self.st.reconcile()                                                                      # durability is confirmed explicitly, never assumed
        self.assertEqual(self.st.snapshot().evidence_history, 'complete')

    def test_6b_a_summary_whose_confirmation_succeeds_on_retry_completes_the_compaction(self):
        self.second_archival()
        h = Hook()
        self.st.fault = h
        h.arm('evidence.syncing')
        self.compact_to_one()
        tombs = [t for t in self.st._evidence.values() if isinstance(t, EV.Tombstone)]
        self.assertEqual(len([t for t in tombs if t.summary]), 1)
        self.assertEqual(self.st.snapshot().evidence_history, 'complete')

    # ---- 7 / 8
    def test_7_interrupted_compaction_before_individual_tombstones_are_removed(self):
        self.second_archival()
        n = len([t for t in self.st._evidence.values() if isinstance(t, EV.Tombstone)])

        def go():
            self.st.fault = die_at('evidence.renamed')                                           # dies right after the summary rename
            with mock.patch.object(EV, 'KEEP_TOMBSTONES', 1):
                self.st._compact_evidence()
        self.assertEqual(run_child(go), 9)
        self.restart()
        tombs = [t for t in self.st._evidence.values() if isinstance(t, EV.Tombstone)]
        self.assertEqual(len(tombs), n + 1)                                                      # nothing protective was lost: summary AND every tombstone
        self.assertEqual(self.st.snapshot().evidence_history, 'complete')
        self.assertEqual(self.row(self.A)[1]['action'], 'copy')
        self.compact_to_one()                                                                    # a later compaction finishes the job and stays bounded
        self.assertEqual(len([t for t in self.st._evidence.values() if isinstance(t, EV.Tombstone) and not t.summary]), 1)

    def test_8_interrupted_compaction_during_summary_replacement(self):
        C = self.second_archival()
        self.compact_to_one()                                                                    # summary S1 exists
        self.a.restore(self.a.life, C)
        self.t.songs = tuple(self.live())
        D, _ = self.a.export('full', entity_ids=['alpha'])
        self.archive()                                                                           # a further tombstone

        def go():
            self.st.fault = die_at('evidence.renamed')                                           # dies after the NEW summary rename, before dropping S1
            with mock.patch.object(EV, 'KEEP_TOMBSTONES', 1):
                self.st._compact_evidence()
        self.assertEqual(run_child(go), 9)
        self.restart()
        summaries = [t for t in self.st._evidence.values() if isinstance(t, EV.Tombstone) and t.summary]
        self.assertEqual(len(summaries), 2)                                                      # both survive; there was never a window without a summary
        self.assertEqual(self.row(self.A)[1]['action'], 'copy')
        self.assertEqual(self.row(D)[1]['action'], 'restore')                                    # the exact archive of the latest archival still restores exactly
        self.compact_to_one()
        self.assertEqual(len([t for t in self.st._evidence.values() if isinstance(t, EV.Tombstone) and t.summary]), 1)

    def test_8b_a_summary_that_cannot_be_written_leaves_the_tombstones(self):
        self.second_archival()
        n = len([t for t in self.st._evidence.values() if isinstance(t, EV.Tombstone)])
        h = Hook()
        self.st.fault = h
        h.arm('evidence.begin', errno.ENOSPC)
        self.compact_to_one()
        self.assertEqual(len([t for t in self.st._evidence.values() if isinstance(t, EV.Tombstone)]), n)

    # ---- 9
    def test_9_evidence_becoming_unreadable_between_planning_and_execution_stops_the_restore(self):
        self.archive(self.rid_b)
        plan = self.a.plan(self.a.life, self.B)
        self.assertEqual(next(r for r in plan['songs'] if r['song'] == 'alpha')['action'], 'restore')
        self.corrupt(self.tomb_files()[0])
        self.restart()                                                                           # the evidence is now unreadable
        from cue.backup.service import ServiceError
        with self.assertRaises(ServiceError) as cm:
            self.a.life.service.start_restore(plan['plan'], self.a.life.media_id, self.B)
        self.assertEqual(cm.exception.code, 'PLAN_STALE')                                        # the reviewed plan is no authority once the history is unreadable
        self.assertNotIn('alpha', self.live())                                                   # nothing was restored under the original identity

    def test_9b_the_store_commit_is_an_independent_last_word_without_a_generation_change(self):
        self.archive(self.rid_b)
        gen = self.st.catalog.generation
        self.assertEqual(self.st.check_archived_identities(self.B_export(), ['alpha']), {})
        self.corrupt(self.tomb_files()[0])                                                       # the evidence changes; the catalog generation does not
        self.assertEqual(self.st.catalog.generation, gen)
        with self.assertRaises(StoreError) as cm:
            self.st.commit_library(edit=lambda lib, new: lib, expected_generation=gen, archive_identity={'export_id': self.B_export(), 'songs': ['alpha']})
        self.assertEqual((cm.exception.code, cm.exception.detail['reasons']), ('ARCHIVED_IDENTITY_REFUSED', ['ARCHIVE_EVIDENCE_UNREADABLE']))
        self.assertEqual(self.st.catalog.generation, gen)                                        # nothing committed

    def B_export(self):
        m = self.a.manifest(self.B)
        return m.get('export_id') or m['export']['id']

    # ---- 10 / 11
    def test_10_the_historical_archive_is_restored_as_an_independent_copy(self):
        self.archive(self.rid_b)
        self.corrupt(self.tomb_files()[0])
        self.restart()
        copy = self.assert_copy_only(self.A, 'ARCHIVE_EVIDENCE_UNREADABLE')
        self.assertEqual(self.revisions(copy), [1, 2])
        self.assertEqual(self.restart().snapshot().evidence_history, 'unreadable')               # restoring a copy does not heal or hide the damage

    def test_11_the_historical_archive_is_skipped_when_requested(self):
        self.archive(self.rid_b)
        self.corrupt(self.tomb_files()[0])
        self.restart()
        before = set(self.live())
        plan, row = self.row(self.A, conflict='skip')
        self.assertEqual(row['action'], 'skip')
        self.assertEqual(set(self.live()), before)

    # ---- 13 / 14 / 15
    def test_13_a_clean_destination_with_complete_and_empty_history_restores_as_is(self):
        d, pr = clean_dest(self.a)
        self.assertEqual(pr.store.snapshot().evidence_history, 'complete')
        self.assertEqual(pr.store.snapshot().tombstones, ())
        self.a.restore(d, self.A)
        self.assertEqual([x.index for x in pr.store.catalog.timing.song('alpha').revisions], [1, 2])

    def test_14_and_15_repeated_cycles_restart_after_each_state(self):
        self.archive(self.rid_b)
        self.restart()
        self.assertEqual(self.row(self.B)[1]['action'], 'restore')
        self.a.restore(self.a.life, self.B)
        self.t.songs = tuple(self.live())
        C, _ = self.a.export('full', entity_ids=['alpha'])
        self.restart()
        self.archive()
        self.restart()
        self.assertEqual([self.row(n)[1]['action'] for n in (self.A, self.B, C)], ['copy', 'copy', 'restore'])
        self.compact_to_one()
        self.restart()
        self.assertEqual(self.st.snapshot().evidence_history, 'complete')
        self.assertEqual([self.row(n)[1]['action'] for n in (self.A, self.B, C)], ['copy', 'copy', 'restore'])

    def test_archival_tombstones_must_be_durable_before_the_catalog_commit(self):
        h = Hook()
        self.st.fault = h
        h.arm('evidence.syncing')
        with mock.patch('cue.store.store.fsio.fsync_dir', side_effect=OSError(errno.EIO, 'io')):
            with self.assertRaises(StoreError):
                self.archive(self.rid_b)
        self.assertIn('alpha', self.live())                                                      # the catalog never committed
        self.assertEqual(self.tomb_files(), [])                                                  # and no tombstone claims an archival that did not happen


if __name__ == '__main__':
    unittest.main()
