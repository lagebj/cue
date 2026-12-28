"""V4T T2 second remediation (F09, F10): the archive format is decided by the SELECTED dependencies, never by the store's catalog format;
oversized scopes are measured exactly (chunk lists by arithmetic) so they compare dimension by dimension; write-time fields are bounded
in SERIALISED BYTES (Unicode); a library edit is judged on the actual dependency closure of every timing-bearing song. Pure measurement
tests and real temporary stores; no appliance evidence."""
import unittest
from dataclasses import replace
from unittest import mock

from cue.archive import schema as A
from cue.archive import viability as V
from cue.archive import writer as W
from cue.domain.model import Library
from cue.store import errors as E
from cue.store import evidence as EV
from cue.store import fsio
from cue.store import timing_records as TR
from cue.store.errors import StoreError
from tests.test_timing_viability import distinct, measure, sha, uid
from tests.timingstorerig import SONG, TimingRig



def names(lib, total):
    """Extra capability names that bring the library's own requirement set to exactly `total` names."""
    have = set(A.required_capabilities(lib))
    extra = [f'c{i:02d}' for i in range(100) if f'c{i:02d}' not in have]
    return tuple(extra[:total - len(have)])


def record(song_digest_base=900):
    rv = TR.RevisionRecord(uid(1), 1, sha(song_digest_base), sha(song_digest_base + 1), 2, 'approved', None)
    ob = TR.ObservationRecord(sha(song_digest_base + 2), uid(10), 1)
    return TR.TimingSong((ob,), (), (rv,)), {sha(song_digest_base + k): 100 for k in range(3)}


class ChunkArithmeticTests(unittest.TestCase):
    def test_the_chunk_list_arithmetic_equals_the_serialiser_across_decimal_width_boundaries(self):
        for size, cs in ((0, 5), (1, 5), (5, 5), (6, 5), (1234, 1), (1000, 10), (9, 1), (10, 1), (11, 1), (99, 1), (100, 1), (101, 1),
                         (1000, 1), (1001, 1), (123456, 7), (10 ** 5 + 1, 1), (999, 1000), (1000, 1000), (1001, 1000)):
            n = V._chunks(size, cs)
            real = len(b','.join(fsio.dumps({'index': k, 'sha256': 'f' * 64, 'size': min(cs, size - k * cs)}) for k in range(n)))
            self.assertEqual(V.chunk_list_bytes(size, cs), real, (size, cs))

    def test_the_whole_manifest_equals_the_real_serialised_document_at_the_same_write_time_values(self):
        lib, sizes = distinct(2, 3)
        sizes = {d: 1234 + 7 * i for i, d in enumerate(sorted(sizes))}
        for cs in (1, 7, 100, 1233, 1234, 10 ** 6):
            m = V.measure(lib, [s.song_id for s in lib.songs], sizes, None, chunk_size=cs)
            songs = lib.songs
            out = tuple(A.SongOut(s.song_id, s.song_id, s.revisions[-1].revision_id, 1, A.song_closure(lib, s.song_id, 'full')) for s in songs)
            src = W.ExportSource('full', 'songs', None, lib, out, sizes, None, {}, {}, {}, A.required_capabilities(lib), V._wide(32))
            assets = {d: {'size': n, 'chunks': [{'index': k, 'size': min(cs, n - k * cs), 'sha256': 'f' * 64}
                                                 for k in range(V._chunks(n, cs))]} for d, n in sizes.items()}
            doc = W.manifest_document(src, assets, 'f' * 36, '2000-01-01T00:00:00Z', 'unreliable')
            self.assertEqual(m.manifest, len(fsio.dumps(doc)), cs)

    def test_an_impossible_chunk_count_costs_no_allocation_and_is_still_exact(self):
        lib, _ = distinct(1, 1)
        d = lib.assets[0].digest.value
        small = V.measure(lib, ['s0'], {d: 10 ** 9}, None, chunk_size=1)
        self.assertEqual(small.chunks, 10 ** 9)
        self.assertEqual(small.manifest, V.chunk_list_bytes(10 ** 9, 1) + V.measure(lib, ['s0'], {d: 0}, None).manifest + 9)       # + the nine extra digits of the asset size field


class OversizedScopesCompareDimensionByDimensionTests(unittest.TestCase):
    """F10A: the review's reproduction. The chunk count is ALREADY violated; the manifest violation grows; the operation must not pass."""

    def test_a_manifest_that_grows_while_the_chunk_count_stays_violated_is_worsened(self):
        lib, sizes = distinct(1, 2)
        d0, d1 = sorted(sizes)
        sizes = {d0: 10 ** 9, d1: 10}
        before = V.measure(lib, ['s0'], sizes, None, chunk_size=1)
        ts, docs = record()
        after = V.measure(lib, ['s0'], dict(sizes, **docs), TR.TimingCatalog({'s0': ts}), chunk_size=1)
        self.assertIn('chunks', before.violations())
        self.assertIn('manifest', before.violations())
        v = V.judge(before, after)
        self.assertFalse(v.ok)
        self.assertIn(('manifest', 'WORSENED'), v.reasons)

    def test_unchanged_oversized_dimensions_are_allowed_and_improvement_stays_possible(self):
        lib, sizes = distinct(1, 2)
        d0, d1 = sorted(sizes)
        big = V.measure(lib, ['s0'], {d0: 10 ** 9, d1: 10}, None, chunk_size=1)
        self.assertTrue(V.judge(big, big).ok)
        smaller = V.measure(lib, ['s0'], {d0: 10 ** 8, d1: 10}, None, chunk_size=1)
        self.assertTrue(V.judge(big, smaller).ok)                                    # remediation of an oversized scope
        self.assertTrue(V.judge(big, V.measure(lib, ['s0'], {d0: 10, d1: 10}, None)).ok)

    def test_an_improvement_in_one_dimension_never_excuses_the_growth_of_another(self):
        lib, sizes = distinct(1, 2)
        d0, d1 = sorted(sizes)
        before = V.measure(lib, ['s0'], {d0: 10 ** 9, d1: 10}, None, chunk_size=1)
        ts, docs = record()
        after = V.measure(lib, ['s0'], {d0: 10 ** 8, d1: 10, **docs}, TR.TimingCatalog({'s0': ts}), chunk_size=1)
        self.assertLess(after.chunks, before.chunks)                                   # chunks improved ...
        self.assertGreater(after.digests, before.digests)
        v = V.judge(before, after)                                                      # ... but a SATISFIED dimension may not start to violate
        self.assertEqual(v.ok, 'digests' not in after.violations() and after.manifest <= max(before.manifest, V.LIMITS['manifest']))


class SerialisedWidthTests(unittest.TestCase):
    """F10B: bytes, not characters. Printable supplementary characters are 12 bytes each in the canonical ASCII serialisation."""
    ASTRAL = '\U0001F600'

    def test_a_valid_unicode_writer_version_never_exceeds_the_measurement(self):
        lib, sizes = distinct(1, 2)
        out = (A.SongOut('s0', 's0', 'r1', 1, A.song_closure(lib, 's0', 'full')),)
        version = self.ASTRAL * 32
        self.assertTrue(version.isprintable() and len(version) == 32)
        src = W.ExportSource('full', 'songs', None, lib, out, sizes, None, {}, {}, {}, A.required_capabilities(lib), version)
        assets = {d: {'size': n, 'chunks': [{'index': 0, 'size': n, 'sha256': 'f' * 64}]} for d, n in sizes.items()}
        real = len(fsio.dumps(W.manifest_document(src, assets, '22222222-2222-4222-8222-222222222222', '2026-12-27T10:00:00Z', 'unreliable')))
        m = V.measure(lib, ['s0'], sizes, None)
        self.assertGreaterEqual(m.manifest, real)
        A.validate_manifest(fsio.parse_json(fsio.dumps(W.manifest_document(src, assets, '22222222-2222-4222-8222-222222222222', '2026-12-27T10:00:00Z', 'unreliable'))))
        self.assertEqual(len(fsio.dumps(self.ASTRAL * 32)), 32 * 12 + 2)

    def test_a_valid_unicode_receipt_never_exceeds_the_measurement(self):
        lib, sizes = distinct(1, 2)
        m = V.measure(lib, ['s0'], sizes, None)
        closure = tuple(sorted(sizes))
        rc = EV.Receipt('f' * 36, 5, 'verified', 'full', 'songs', None, (('s0', 1, 'r1'),), closure, 'f' * 36, 'media', self.ASTRAL * 64,
                        {'name': self.ASTRAL * 128, 'format': 1, 'manifest_sha256': 'f' * 64, 'manifest_bytes': 1234}, 2468,
                        '2026-12-27T10:00:00Z', 'unreliable', None, None, (('s0', 'f' * 64, 'f' * 64),), 'f' * 64)
        real = len(EV.encode_receipt(rc, 's' * 36))
        self.assertGreaterEqual(m.evidence, real)

    def test_the_worst_case_character_is_the_supplementary_one(self):
        widths = {len(fsio.dumps(c)) - 2 for c in ('a', 'é', '中', self.ASTRAL, '￮')}
        self.assertEqual(max(widths), 12)
        self.assertEqual(len(V._wide(5)), 5)


class FormatFollowsTheSelectionTests(unittest.TestCase):
    """F09: the lowest compatible archive format is chosen from the selected dependency closure."""

    def test_a_timing_independent_selection_is_the_same_in_a_format_1_and_a_format_2_store(self):
        lib, sizes = distinct(2, 2)
        base = V.measure(lib, ['s0'], sizes, None, required=names(lib, 32))
        empty = V.measure(lib, ['s0'], sizes, TR.TimingCatalog(), required=names(lib, 32))
        ts, docs = record()
        other = V.measure(lib, ['s0'], dict(sizes, **docs), TR.TimingCatalog({'s1': ts}), required=names(lib, 32))       # only ANOTHER song has timing
        self.assertEqual(base, empty)
        self.assertEqual(base, other)
        self.assertEqual((base.required_capabilities, base.violations()), (32, ()))

    def test_the_first_timing_record_introduces_the_format_2_dependency_and_a_viable_32_becomes_an_unviable_33(self):
        lib, sizes = distinct(1, 2)
        before = V.measure(lib, ['s0'], sizes, TR.TimingCatalog(), required=names(lib, 32))
        ts, docs = record()
        after = V.measure(lib, ['s0'], dict(sizes, **docs), TR.TimingCatalog({'s0': ts}), required=names(lib, 32))
        self.assertEqual((before.required_capabilities, after.required_capabilities), (32, 33))
        v = V.judge(before, after)
        self.assertEqual((v.ok, v.reasons), (False, (('required_capabilities', 'NEWLY_UNRECOVERABLE'),)))

    def test_a_pre_existing_violation_follows_section_11_2(self):
        lib, sizes = distinct(1, 2)
        names33 = names(lib, 33)
        before = V.measure(lib, ['s0'], sizes, None, required=names33)
        self.assertEqual(before.violations(), ('required_capabilities',))
        ts, docs = record()
        after = V.measure(lib, ['s0'], dict(sizes, **docs), TR.TimingCatalog({'s0': ts}), required=names33)
        self.assertEqual(after.required_capabilities, 34)                        # the format 2 requirement is real and WORSENS it
        self.assertEqual(V.judge(before, after).reasons, (('required_capabilities', 'WORSENED'),))

    def test_a_song_whose_only_records_are_gone_returns_to_the_format_1_representation(self):
        lib, sizes = distinct(1, 2)
        m = V.measure(lib, ['s0'], sizes, TR.TimingCatalog({'s0': TR.TimingSong()}))
        self.assertEqual(m, V.measure(lib, ['s0'], sizes, None))

    def test_retained_approved_knowledge_is_never_stripped_from_the_representation(self):
        lib, sizes = distinct(1, 2)
        ts, docs = record()
        approved_only = TR.TimingSong((), (), ts.revisions)
        m = V.measure(lib, ['s0'], dict(sizes, **docs), TR.TimingCatalog({'s0': approved_only}))
        self.assertEqual((m.timing_records, m.timing_digests, m.required_capabilities),
                         (1, 2, V.measure(lib, ['s0'], sizes, None).required_capabilities + 1))

    def test_a_mixed_selection_with_one_timing_song_is_a_format_2_archive(self):
        lib, sizes = distinct(2, 2)
        ts, docs = record()
        m = V.measure(lib, ['s0', 's1'], dict(sizes, **docs), TR.TimingCatalog({'s0': ts}))
        plain = V.measure(lib, ['s0', 's1'], sizes, None)
        self.assertEqual(m.required_capabilities, plain.required_capabilities + 1)


class StoreFormatSelectionTests(unittest.TestCase):
    def test_resetting_the_last_working_record_does_not_downgrade_the_local_catalog_and_keeps_approved_knowledge(self):
        r = TimingRig(enable=True)
        self.addCleanup(r.cleanup)
        r.observe(0)
        r.add_candidate(0)
        r.approve()
        r.observe(1)
        ts = r.store.catalog.timing.song(SONG)
        reviewed = [o.digest for o in ts.observations] + [c.digest for c in ts.candidates]
        r.store.reset(SONG, reviewed=reviewed, mode='management', authorised=True, idle=True, expected_generation=r.gen)
        self.assertIsNotNone(r.store.catalog.timing)
        self.assertEqual(len(r.store.catalog.timing.song(SONG).revisions), 1)
        m = r.store._viability_measure(r.store.catalog, [SONG])
        self.assertGreaterEqual(m.timing_records, 1)                              # the approved revision is still a retained dependency

    def test_the_first_observation_of_a_song_in_a_format_2_store_is_judged_against_the_format_1_baseline(self):
        r = TimingRig(enable=True, songs=('alpha', 'beta'))
        self.addCleanup(r.cleanup)
        before = r.store._viability_measure(r.store.catalog, ['alpha'])
        self.assertEqual(before.timing_records, 0)
        lim = before.required_capabilities
        with mock.patch.dict(V.LIMITS, {'required_capabilities': lim}):             # the baseline is exactly at the limit
            with self.assertRaises(StoreError) as c:
                r.observe(0, song='alpha')
            self.assertEqual(c.exception.code, E.BACKUP_NOT_VIABLE)
            self.assertIn(['required_capabilities', 'NEWLY_UNRECOVERABLE'], c.exception.detail['reasons'])
            r.store.commit_library(sources=[r.source(55)], expected_generation=r.gen)    # timing-independent work is unaffected
        self.assertTrue(r.store.catalog.timing.song('alpha').empty)


class DependencyAwareLibraryGuardTests(unittest.TestCase):
    """F10C: a library edit is judged on the actual projected dependency closure of every timing-bearing song."""

    def setUp(self):
        self.r = TimingRig(enable=True, songs=('alpha', 'beta'))
        self.addCleanup(self.r.cleanup)
        self.r.observe(0, song='alpha')

    def limit_now(self, sid='alpha', **extra):
        m = self.r.store._viability_measure(self.r.store.catalog, [sid])
        return mock.patch.dict(V.LIMITS, {'manifest': m.manifest, **extra})

    def rename(self, asset_id, label):
        return lambda lib, new: replace(lib, assets=tuple(replace(a, label=label) if a.asset_id == asset_id else a for a in lib.assets))

    def alpha_asset(self):
        song = self.r.store.catalog.library.song('alpha')
        return song.revisions[0].cues[0].layers[0].asset_id

    def test_renaming_a_referenced_asset_that_pushes_the_manifest_over_its_limit_is_refused(self):
        aid = self.alpha_asset()
        with self.limit_now():
            gen = self.r.gen
            with self.assertRaises(StoreError) as c:
                self.r.store.commit_library(edit=self.rename(aid, 'a much longer and different file name.wav'), expected_generation=gen)
            self.assertEqual((c.exception.code, c.exception.detail['song_id']), (E.BACKUP_NOT_VIABLE, 'alpha'))
            self.assertIn(['manifest', 'NEWLY_UNRECOVERABLE'], c.exception.detail['reasons'])
        self.assertEqual(self.r.gen, gen)

    def test_a_rename_that_stays_within_the_limit_is_accepted(self):
        aid = self.alpha_asset()
        with self.limit_now(manifest=1 << 24):
            self.r.store.commit_library(edit=self.rename(aid, 'renamed.wav'), expected_generation=self.r.gen)

    def test_an_unrelated_asset_rename_is_not_blocked_by_an_oversized_timing_song(self):
        r = TimingRig(enable=True, songs=('alpha', 'beta', 'gamma'))
        self.addCleanup(r.cleanup)
        r.observe(0, song='alpha')
        gamma_asset = r.store.catalog.library.song('gamma').revisions[0].cues[0].layers[0].asset_id
        with mock.patch.dict(V.LIMITS, {'manifest': 1}):                           # alpha's scope is oversized under this limit
            r.store.commit_library(edit=self.rename(gamma_asset, 'renamed gamma.wav'), expected_generation=r.gen)

    def test_an_asset_shared_by_two_timing_songs_is_evaluated_for_each_individual_scope(self):
        r = TimingRig(enable=True, songs=('alpha', 'beta'))
        self.addCleanup(r.cleanup)
        shared = r.store.catalog.library.song('alpha').revisions[0].cues[0].layers[0].asset_id

        def share(lib, new):                                                      # beta's DRAFT now also uses alpha's asset (no timing yet)
            lib = lib.begin_revision('beta')
            d = lib.song('beta').draft
            c0 = replace(d.cues[0], layers=tuple(replace(l, asset_id=shared) for l in d.cues[0].layers))
            nd = replace(d, cues=(c0,) + d.cues[1:])
            return replace(lib, songs=tuple(replace(s, draft=nd) if s.song_id == 'beta' else s for s in lib.songs))
        r.store.commit_library(edit=share, expected_generation=r.gen)
        r.observe(0, song='alpha')
        r.observe(0, song='beta')
        r.observe(1, song='beta')                                                  # beta holds more records: its manifest is the larger
        a = r.store._viability_measure(r.store.catalog, ['alpha']).manifest
        b = r.store._viability_measure(r.store.catalog, ['beta']).manifest
        self.assertLess(a, b)
        with mock.patch.dict(V.LIMITS, {'manifest': b}):                          # beta at its limit, alpha with headroom
            with self.assertRaises(StoreError) as c:
                r.store.commit_library(edit=self.rename(shared, 'a considerably longer shared file name.wav'), expected_generation=r.gen)
            self.assertEqual((c.exception.code, c.exception.detail['song_id']), (E.BACKUP_NOT_VIABLE, 'beta'))

    def test_a_change_that_makes_no_closure_differ_is_never_evaluated(self):
        with mock.patch.object(V, 'measure', side_effect=AssertionError('must not be evaluated')):
            self.r.store.commit_library(edit=lambda lib, new: lib, expected_generation=self.r.gen)


if __name__ == '__main__':
    unittest.main()
