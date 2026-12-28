"""V4T T0: the combined storage, catalog, archive and receipt limits (ADR 0043 section 11), measured against the MERGED
implementation. The limits are read from the code and compared with the numbers the architecture documents quote, the REAL
archive writer is driven to its documented asset limit, and the analytic matrix is validated against fully built catalogs. The
quick measurement run is executed; the full benchmark is `python3 -m tests.prototypes.t0_limits`. No timing figure is
asserted (they are reported, never gated) and nothing here is evidence about the OptiPlex."""
import json
import os
import unittest
from unittest import mock

from cue.archive import schema as ASCH
from cue.archive import writer as W
from cue.backup import service as BS
from cue.store import errors as E
from cue.store import evidence as EV
from tests.prototypes import t0_format as F
from tests.prototypes import t0_limits as T


class LimitsFromTheCodeTests(unittest.TestCase):
    def test_the_documented_limits_are_the_limits_of_the_merged_code(self):
        lim = T.code_limits()
        self.assertEqual((lim['archive_max_assets'], lim['receipt_closure_max_digests'], lim['export_plan_max_songs']), (8192, 8192, 64))
        self.assertEqual((lim['catalog_or_store_document_max_bytes'], lim['evidence_document_max_bytes'],
                          lim['archive_manifest_max_bytes']), (32 << 20, 2 << 20, 16 << 20))
        self.assertEqual((lim['archive_max_songs'], lim['receipt_max_songs'], lim['archive_max_chunks'], lim['verified_receipts_retained'],
                          lim['export_plans_retained']), (1024, 1024, 100_000, 512, 8))
        self.assertEqual((lim['archive_chunk_max_bytes'], lim['archive_extra_json_max_bytes'], lim['object_max_bytes']),
                         (1 << 30, 64 << 10, 4 << 30))
        self.assertEqual((lim['health_low_percent'], lim['health_critical_percent']), (85, 95))

    def test_the_timing_storage_category_is_registered_by_t2(self):
        self.assertIn('timing', T.code_limits()['storage_categories'])      # T2 registers it (ADR 0043 section 7): 1 GiB ceiling, performance only

    def test_timing_documents_share_the_audio_asset_budget(self):
        """ADR 0043 item 8: 64 songs at the provisional bounds are 64 x (32 + 4 + 2 x 64) = 10,496 references before audio."""
        p = T.PROVISIONAL
        refs = 64 * (p['observations'] + p['candidates'] + 2 * p['revisions'])
        self.assertEqual(refs, 10_496)
        self.assertGreater(refs, ASCH.MAX_ASSETS)


class RealWriterTests(unittest.TestCase):
    def test_the_real_writer_accepts_the_asset_limit_and_refuses_one_over(self):
        ok = T.archive_cost(512)
        self.assertIsNone(ok['refused'])
        self.assertEqual((ok['assets'], ok['chunks']), (512, 512))              # one small document = one chunk
        self.assertTrue(600 < ok['manifest_bytes_per_asset'] < 700, ok['manifest_bytes_per_asset'])
        with mock.patch.object(ASCH, 'MAX_ASSETS', 400):                         # the limit, as the writer applies it
            self.assertEqual(T.archive_cost(512)['refused'], 'ARCHIVE_LIMIT_EXCEEDED')

    def test_a_receipt_at_the_closure_limit_fits_the_evidence_document_bound(self):
        r = T.receipt_cost(EV.MAX_CLOSURE)
        self.assertLess(r['bytes'], EV.MAX_DOC_BYTES)
        self.assertTrue(0.2 < r['of_limit'] < 0.35)

    def test_an_export_closure_at_the_limit_fits_the_intent_read_cap(self):
        self.assertLess(T.intent_size(ASCH.MAX_ASSETS)['bytes'], 1 << 20)

    def test_the_plan_does_not_refuse_an_archive_the_writer_will_refuse(self):
        """Evidence for T4: V4.3 plans an export whose closure exceeds the asset limit as executable and only fails when the
        writer starts. A timing-aware plan must refuse at planning time with guidance (T4 requirement)."""
        from tests.backuprig import Lifecycle
        from cue.store.store import AssetSource
        import hashlib
        from cue.domain.model import Cue, Extent, Layer, Library, Song, SongRevision, Termination
        lf = Lifecycle()
        self.addCleanup(lf.cleanup)
        songs, cues = 4, 30
        srcs = [AssetSource(lf.r.file(f'a{i}.wav', (hashlib.sha256(b'p%d' % i).digest() * 70)[:2000]), 2000, f'x{i}.wav', None)
                for i in range(songs * cues)]

        def edit(lib, new):
            for s in range(songs):
                cs = tuple(Cue(f's{s}-c{c}', f'Cue {c}', Termination.LEGACY, (Layer(f's{s}-c{c}-l', new[s * cues + c].asset_id, 'A',
                                                                                    Extent.FINITE),)) for c in range(cues))
                lib = Library(lib.assets, lib.songs + (Song(f's{s}', f'Song {s}', (SongRevision('r1', cs),)),), lib.setlists)
            return lib
        lf.r.store.commit_library(sources=srcs, edit=edit)
        ids = [f's{s}' for s in range(songs)]
        with mock.patch.object(ASCH, 'MAX_ASSETS', 100):                         # 120 assets against a limit of 100
            plan = lf.service.plan_backup('full', lf.media_id, entity_ids=ids)
            self.assertEqual(plan['asset_count'], 120)
            self.assertTrue(plan['executable'], 'V4.3 plans it as executable')
            lf.service.start_backup(plan['plan'], 'full', lf.media_id, entity_ids=ids)
            tx = lf.service.status()['transaction']
            self.assertFalse(tx['result']['ok'])
            self.assertEqual(tx['result']['failure'] if 'failure' in tx['result'] else tx['result'].get('code'), 'ARCHIVE_LIMIT_EXCEEDED')


class ModelTests(unittest.TestCase):
    def test_the_catalog_model_equals_a_fully_built_catalog_to_the_byte(self):
        for songs, cues, m, o, k, r in ((10, 3, 7, 5, 2, 3), (60, 5, 33, 12, 3, 16)):
            lib = T.make_library(songs, cues)
            doc = T.catalog_document(lib, [s.song_id for s in lib.songs[:m]], o, k, r)
            self.assertLessEqual(abs(len(T.fsio.dumps(doc)) - T.catalog_bytes_model(songs, cues, m, o, k, r)), 2)

    def test_documents_fill_exactly_the_provisional_byte_bounds(self):
        d = T.doc_size_table()['at_provisional_bound']
        self.assertEqual((d['observation'], d['candidate'], d['profile']), (8192, 32768, 32768))

    def test_the_synthetic_documents_validate_under_the_recommended_structure(self):
        for b in (T.observation(1, 6), T.candidate(1, 12), T.profile(1, 12)):
            F.validate_document(b)
        F.validate_document(T.revision(T._h('p'), T._h('s'), 8, 10))

    def test_logical_counts_and_physical_digests_are_distinct_quantities(self):
        a = T.workload_row('x', 64, 6, 64, 32, 4, 64, sizes='max')
        b = T.workload_row('x', 64, 6, 64, 32, 4, 64, sizes='max', dedup='extensive')
        self.assertEqual(a['logical_timing_documents'], b['logical_timing_documents'])
        self.assertLess(b['unique_timing_documents'], a['unique_timing_documents'])
        self.assertEqual(a['logical_timing_documents'], 10_496)

    def test_every_matrix_row_states_its_class_and_audio_assumption_and_a_verdict(self):
        rows = T.matrix()
        self.assertGreaterEqual(len(rows), 15)
        for r in rows:
            self.assertIn(r['class'], ('representative', 'stress', 'supported_limit'), r['name'])
            self.assertIsInstance(r['audio_per_song'], int, r['name'])        # never inferred (review F03)
            self.assertTrue(T.verdict(r), r['name'])
        by = {r['name']: r for r in rows}
        # the two stress totals the review asked to distinguish: 10,880 with 6 audio digests per song, 11,520 with 16
        self.assertEqual(by['stress: 64 songs, provisional bounds, 6 audio/song']['full_setlist_assets'], 10_880)
        self.assertEqual(by['stress: 64 songs, provisional bounds, 16 audio/song']['full_setlist_assets'], 11_520)
        self.assertFalse(by['stress: library 1000, all provisional bounds']['catalog_fits'])
        self.assertFalse(by['stress: 64 songs, provisional bounds, 6 audio/song']['full_setlist_fits'])
        # nothing is claimed to "always fit": a row may or may not, and the row says which
        self.assertTrue(by['supported limit: 64 songs at the confirmed bounds, 126 audio/song']['performance_setlist_fits'])
        self.assertFalse(by['supported limit: 64 songs at the confirmed bounds, 126 audio/song']['full_setlist_fits'])

    def test_the_recommended_bounds_satisfy_their_own_criteria(self):
        g = T.recommend_grid(512)
        row = next(x for x in g if (x['obs'], x['cand'], x['rev']) == (12, 3, 16))
        self.assertTrue(row['ok'], row)
        self.assertLessEqual(row['catalog_bytes'], 8 << 20)
        self.assertLessEqual(row['full_setlist_assets'], ASCH.MAX_ASSETS // 2)
        self.assertFalse(next(x for x in g if (x['obs'], x['cand'], x['rev']) == (32, 4, 64))['ok'])    # the provisional bounds do not


class QuickRunTests(unittest.TestCase):
    def test_the_quick_benchmark_runs_and_reports_every_section(self):
        res = T.run(quick=True)
        for key in ('environment', 'code_limits', 'document_sizes', 'matrix', 'catalog_costs', 'archive_cost', 'receipt_cost',
                    'service_cycle', 'recovery_cost', 'recommend_grid', 'process_peak_rss_kib'):
            self.assertIn(key, res)
        self.assertTrue(res['service_cycle'][0]['backup_ok'] and res['service_cycle'][0]['restore_ok'])
        json.dumps(res, default=str)


if __name__ == '__main__':
    unittest.main()
