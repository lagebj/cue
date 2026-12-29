"""PR 40 final integrity remediation, F17: archival history completeness has a DURABLE basis that does not depend on the evidence directory. The
archival ledger lives in the catalog and commits atomically with each archival. Real temporary stores, real archives on a simulated medium, real restore
planning and execution, real evidence loss on disk, real process death at commit boundaries. No hardware."""
import os
import shutil
import unittest
from dataclasses import replace
from unittest import mock

from cue.backup.service import ServiceError
from cue.store import evidence as EV
from cue.store import layout as L
from cue.store import schema as S
from cue.store import timing_records as TR
from cue.store.errors import StoreError
from tests.removalrig import clean_dest
from tests.storerig import die_at, run_child
from tests.test_backup_archived_identity_evidence import Evidence


class Ledger(Evidence):
    def evdir(self):
        return self.st._p(L.RECEIPTS)

    def lose_directory(self):
        shutil.move(self.evdir(), self.evdir() + '.moved')

    def replace_with_empty(self):
        shutil.rmtree(self.evdir())
        os.mkdir(self.evdir(), 0o700)

    def reasons(self, *names):
        return [self.row(n)[1].get('reason') for n in names]

    def acts(self, *names):
        return [self.row(n)[1]['action'] for n in names]

    def assert_a_is_a_copy_b_is_exact(self):
        self.assertEqual(self.acts(self.A, self.B), ['copy', 'restore'])
        self.assertEqual(self.reasons(self.A, self.B), ['ARCHIVED_SONG_NEWER_STATE_EXISTS', None])

    # 1 / 2
    def test_1_a_missing_evidence_directory_is_loss_not_an_empty_history(self):
        self.archive(self.rid_b)
        self.lose_directory()
        self.restart()                                              # the directory is recreated empty by the open
        self.assertEqual(self.st.snapshot().evidence_history, 'unreadable')
        self.assertIn('EVIDENCE_UNREADABLE', [p.code for p in self.st.snapshot().problems])
        self.assertEqual(self.reasons(self.A, self.B), ['ARCHIVE_EVIDENCE_UNREADABLE'] * 2)
        copy = self.assert_copy_only(self.A, 'ARCHIVE_EVIDENCE_UNREADABLE')
        self.assertEqual(self.revisions(copy), [1, 2])

    def test_2_after_recreation_and_another_restart_the_catalog_still_protects_the_identity(self):
        self.archive(self.rid_b)
        self.lose_directory()
        self.restart()
        self.restart()                                              # the directory now exists and is empty: the EVIDENCE alone would say 'complete'
        self.assertEqual(self.st.snapshot().evidence_history, 'complete')
        self.assert_a_is_a_copy_b_is_exact()                        # ... but the ledger committed with the archival says exactly what happened
        self.a.restore(self.a.life, self.A)
        self.assertNotIn('alpha', self.live())

    # 3
    def test_3_a_quarantined_corrupted_tombstone_does_not_erase_the_history(self):
        self.archive(self.rid_b)
        (path,) = self.tomb_files()
        self.corrupt(path)
        self.restart()
        self.assertEqual(self.st.snapshot().evidence_history, 'unreadable')
        os.makedirs(self.evdir() + '.quarantine')
        shutil.move(path, os.path.join(self.evdir() + '.quarantine', 'bad.json'))
        self.restart()
        self.assertEqual(self.st.snapshot().evidence_history, 'complete')       # nothing unreadable remains ...
        self.assert_a_is_a_copy_b_is_exact()                                   # ... and the original identity is STILL not available to the older archive
        self.a.restore(self.a.life, self.A)
        self.assertNotIn('alpha', self.live())
        self.assertEqual(len([x for x in self.live() if x not in ('beta',)]), 1)

    # 4 / 5 / 6 / 7
    def test_4_losing_the_newer_tombstone_while_an_older_one_remains(self):
        C = self.second_archival()
        newest = max((t for t in self.st._evidence.values() if isinstance(t, EV.Tombstone)), key=lambda t: t.seq)
        os.unlink(os.path.join(self.evdir(), newest.tombstone_id + '.json'))
        self.restart()
        self.assertEqual([t.song_id for t in self.st.snapshot().tombstones], ['alpha'])         # the OLDER tombstone (naming B) is all that remains
        self.assertEqual(self.acts(self.B, C), ['copy', 'restore'])                             # B must not become exact; only the archive the ledger names is
        self.assertEqual(self.reasons(self.B), ['ARCHIVED_SONG_NEWER_STATE_EXISTS'])

    def test_5_losing_one_tombstone_while_unrelated_evidence_remains(self):
        self.archive(self.rid_b)
        os.unlink(self.tomb_files()[0])
        self.restart()
        self.assertGreater(len(self.st.snapshot().receipts), 0)
        self.assert_a_is_a_copy_b_is_exact()

    def test_6_losing_the_compaction_summary_and_every_tombstone(self):
        C = self.second_archival()
        self.compact_to_one()
        for f in self.tomb_files():
            os.unlink(f)
        self.restart()
        self.assertEqual(self.st.snapshot().tombstones, ())
        self.assertEqual(self.acts(self.A, self.B, C), ['copy', 'copy', 'restore'])

    def test_7_replacing_the_evidence_directory_with_an_empty_one(self):
        self.archive(self.rid_b)
        self.replace_with_empty()
        self.restart()
        self.assert_a_is_a_copy_b_is_exact()

    # 8
    def test_8a_a_corrupted_catalog_is_never_read_as_an_empty_ledger(self):
        self.archive(self.rid_b)
        with open(self.st._p(L.CATALOG), 'wb') as f:
            f.write(b'{ not json')
        self.restart()
        self.assertNotEqual(self.st.snapshot().state, 'ready')
        with self.assertRaises(ServiceError):
            self.a.plan(self.a.life, self.A)
        self.assertNotIn('alpha', [s.song_id for s in (self.st.snapshot().library.songs if self.st.snapshot().library else [])])

    def test_8b_a_catalog_whose_ledger_was_dropped_falls_back_to_the_evidence_rules(self):
        self.archive(self.rid_b)
        cat = self.st.catalog
        raw = S.encode_catalog(replace(cat, timing=cat.timing.with_archival(None)))
        with open(self.st._p(L.CATALOG), 'wb') as f:
            f.write(raw)
        self.restart()
        self.assertIsNone(self.st.catalog.timing.archival)
        self.assertEqual(self.acts(self.A, self.B), ['copy', 'restore'])                         # the surviving tombstone still protects (the F13/F15 rules)

    def test_8c_a_malformed_ledger_is_refused_by_the_strict_decoder(self):
        for bad in ({'seq': 1, 'entries': [['alpha', None, 5]], 'truncated': False}, {'seq': 1, 'entries': [['b', None, 1], ['a', None, 1]], 'truncated': False},
                    {'seq': 0, 'entries': [], 'truncated': 'no'}, {'seq': 1, 'entries': [['alpha', 'x', 1]], 'truncated': False}):
            with self.subTest(bad=bad), self.assertRaises(StoreError):
                TR.parse_ledger(bad, 10)

    # 9 / 10
    def test_9_evidence_loss_between_planning_and_execution(self):
        self.archive(self.rid_b)
        plan = self.a.plan(self.a.life, self.B)
        self.assertEqual(next(r for r in plan['songs'] if r['song'] == 'alpha')['action'], 'restore')
        self.lose_directory()
        self.restart()
        with self.assertRaises(ServiceError) as cm:
            self.a.life.service.start_restore(plan['plan'], self.a.life.media_id, self.B)
        self.assertEqual(cm.exception.code, 'PLAN_STALE')
        self.assertNotIn('alpha', self.live())

    def test_10_evidence_loss_immediately_before_the_store_commit_without_any_generation_change(self):
        self.archive(self.rid_b)
        gen = self.st.catalog.generation
        exp = self.B_export()
        self.assertEqual(self.st.check_archived_identities(exp, ['alpha']), {})
        self.lose_directory()                                     # a running store: the directory vanishes, the catalog generation does not change
        self.assertEqual(self.st.catalog.generation, gen)
        with self.assertRaises(StoreError) as cm:
            self.st.commit_library(edit=lambda lib, new: lib, expected_generation=gen, archive_identity={'export_id': exp, 'songs': ['alpha']})
        self.assertEqual(cm.exception.code, 'ARCHIVED_IDENTITY_REFUSED')
        older = self.a.manifest(self.A)['export_id'] if 'export_id' in self.a.manifest(self.A) else self.a.manifest(self.A)['export']['id']
        self.assertEqual(self.st.check_archived_identities(older, ['alpha'])['alpha'], 'ARCHIVE_EVIDENCE_UNREADABLE')

    # 11 / 12
    def test_11_and_12_copy_and_skip_while_the_history_is_incomplete(self):
        self.archive(self.rid_b)
        self.lose_directory()
        self.restart()
        before = set(self.live())
        self.assertEqual(self.row(self.A, conflict='skip')[1]['action'], 'skip')
        self.assertEqual(set(self.live()), before)
        self.assert_copy_only(self.A, 'ARCHIVE_EVIDENCE_UNREADABLE')

    # 13
    def test_13_legitimate_compaction_is_not_corruption(self):
        C = self.second_archival()
        self.compact_to_one()
        self.restart()
        self.assertEqual(self.st.snapshot().evidence_history, 'complete')
        self.assertNotIn('EVIDENCE_UNREADABLE', [p.code for p in self.st.snapshot().problems])
        self.assertEqual(self.acts(self.A, self.B, C), ['copy', 'copy', 'restore'])
        self.assertEqual(self.reasons(C), [None])                      # the exact archive stays exact after compaction (the ledger, not the tombstone, proves it)

    # 14 / 15 / 16
    def _archive_in_child(self, boundary):
        def go():
            self.st.fault = die_at(boundary)
            self.archive(self.rid_b)
        return run_child(go)

    def test_14_death_before_the_catalog_commit_leaves_nothing_claimed(self):
        self.assertEqual(self._archive_in_child('archive.catalog.before'), 9)
        self.restart()
        self.assertIn('alpha', self.live())
        self.assertIsNone(self.st.catalog.timing.archival.entry('alpha'))                       # the ledger does not claim an archival that did not commit
        self.assertEqual(self.st.snapshot().tombstones, ())
        self.assertEqual(self.st.snapshot().evidence_history, 'complete')

    def test_15_death_around_the_catalog_rename_is_all_or_nothing(self):
        for boundary, committed in (('catalog.written', False), ('catalog.renamed', True)):
            with self.subTest(boundary=boundary):
                self.tearDown_and_rebuild()
                self.assertEqual(self._archive_in_child(boundary), 9)
                self.restart()
                led = self.st.catalog.timing.archival
                if committed:
                    self.assertNotIn('alpha', self.live())
                    self.assertEqual(led.entry('alpha')[1], self.B_export())                    # archival and ledger came together
                    self.assert_a_is_a_copy_b_is_exact()
                else:
                    self.assertIn('alpha', self.live())
                    self.assertIsNone(led.entry('alpha'))

    def tearDown_and_rebuild(self):
        self.a.cleanup()
        self.setUp()

    def test_16_restart_after_every_state(self):
        self.assert_a_is_a_copy_b_is_exact() if False else None
        self.archive(self.rid_b)
        for _ in range(2):
            self.restart()
            self.assert_a_is_a_copy_b_is_exact()
        self.a.restore(self.a.life, self.B)
        self.restart()
        self.assertEqual(self.revisions(), [2])

    # 17 / 18 / 19 / 20
    def test_17_a_genuinely_clean_appliance_has_a_complete_empty_ledger_and_restores_as_is(self):
        d, pr = clean_dest(self.a)
        led = pr.store.catalog.timing.archival
        self.assertEqual((led.seq, led.entries, led.truncated), (0, (), False))
        self.assertEqual(pr.store.snapshot().evidence_history, 'complete')
        self.a.restore(d, self.A)
        self.assertEqual([x.index for x in pr.store.catalog.timing.song('alpha').revisions], [1, 2])

    def test_18_exact_recovery_is_proved_by_the_ledger_alone(self):
        self.archive(self.rid_b)
        self.replace_with_empty()
        self.restart()
        self.assertEqual(self.reasons(self.B), [None])
        self.a.restore(self.a.life, self.B)
        self.assertEqual(self.revisions(), [2])

    def test_19_a_timing_store_that_predates_the_ledger_is_never_declared_complete_without_justification(self):
        cat = self.st.catalog
        old = replace(cat, timing=cat.timing.with_archival(None))
        raw = S.encode_catalog(old)
        self.assertNotIn(b'archival', raw)                                                        # the catalog bytes of such a store are unchanged
        self.assertIsNone(S.decode_catalog(__import__('json').loads(raw), self.st.store_id).timing.archival)
        self.st.catalog = old
        self.st._publish_snapshot()
        self.assertEqual(self.st.snapshot().timing.archival, None)
        self.archive(self.rid_b)                                                                 # the first archival SEEDS the ledger from what is readable now
        led = self.st.catalog.timing.archival
        self.assertEqual((led.entry('alpha')[1], led.truncated), (self.B_export(), False))
        # ... and truncates it when the evidence it was seeded from is not trustworthy
        self.st.catalog = replace(self.st.catalog, timing=self.st.catalog.timing.with_archival(None))
        self.st._evidence_unreadable = 1
        self.assertTrue(self.st._seed_ledger(self.st.catalog).truncated)

    def test_20_the_ledger_is_bounded_and_summarises_the_oldest_identities(self):
        led = TR.ArchivalLedger()
        with mock.patch.object(TR, 'MAX_LEDGER_ENTRIES', 3):
            for i in range(5):
                led = led.advance([(f's{i}', None)])
        self.assertEqual([e[0] for e in led.entries], ['s2', 's3', 's4'])
        self.assertTrue(led.truncated)
        self.assertEqual(led.seq, 5)
        legacy = EV.archived_identity_verdict('complete', [], [], 'x', 's0', led)
        self.assertEqual(legacy, 'ARCHIVE_HISTORY_COMPACTED')                                    # an identity the bound dropped is unprovable, never unused

    def test_21_a_store_that_never_crossed_the_timing_transition_has_no_ledger(self):
        from tests.test_store_evidence import Rig, songs_only
        r = Rig()
        self.addCleanup(r.cleanup)
        songs_only(r)
        self.assertIsNone(r.store.catalog.timing)
        r.store.archive_songs(['s1'], idle=True)
        self.assertIsNone(r.store.catalog.timing)


if __name__ == '__main__':
    unittest.main()
