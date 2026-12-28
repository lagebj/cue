"""V4T T2: the ONE backup-viability evaluator (ADR 0043 section 11; F01, F02), pure. The measure runs the real manifest, evidence and
intent encoders and the canonical format 2 `timing` block; the verdict is judged per dimension, independently. Every bound is read from
its authoritative definition and tested at its boundary and one beyond, logical asset identities are never confused with content
digests, and the evaluator is cross-checked against the REAL archive validator. Pure domain tests: no filesystem, no store."""
import time
import unittest
from dataclasses import replace

from cue.archive import schema as A
from cue.archive import timing_block as TB
from cue.archive import viability as V
from cue.archive import writer as W
from cue.domain.model import Asset, ContentDigest, Cue, Extent, Layer, Library, Song, SongRevision, Termination
from cue.store import evidence as EV
from cue.store import fsio
from cue.store import layout as L
from cue.store import timing_records as TR


def sha(n):
    return '%064x' % n


def uid(n):
    return '11111111-1111-4111-8111-%012x' % n


def build(songs):
    """songs: list of lists of (asset_id, digest). One cue per entry; an asset identity may recur across songs."""
    assets, out = {}, []
    for s, entries in enumerate(songs):
        cues = []
        for c, (aid, digest) in enumerate(entries):
            assets.setdefault(aid, Asset(aid, f'{aid}.wav', ContentDigest('sha256', digest)))
            cues.append(Cue(f's{s}c{c}', f'c{c}', Termination.LEGACY, (Layer(f's{s}l{c}', aid, 'A', Extent.FINITE),)))
        out.append(Song(f's{s}', f's{s}', (SongRevision('r1', tuple(cues)),)))
    lib = Library(tuple(assets.values()), tuple(out), ())
    return lib, {a.digest.value: 1000 for a in assets.values()}


def distinct(songs, per_song):
    return build([[(f'a{s}_{c}', sha(s * 100_000 + c + 1)) for c in range(per_song)] for s in range(songs)])


def measure(lib, sizes, ids=None, **kw):
    return V.measure(lib, ids or [s.song_id for s in lib.songs], sizes, None, **kw)


def real_validator_refuses(lib, sizes, ids=None):
    """What the REAL archive validator says about the format 1 manifest of this scope: the stable code or None."""
    ids = ids or [s.song_id for s in lib.songs]
    songs = [lib.song(i) for i in ids]
    sub = Library(lib.assets, tuple(songs), ())
    out = tuple(A.SongOut(s.song_id, s.song_id, s.revisions[-1].revision_id, len(s.revisions), A.song_closure(sub, s.song_id, 'full'))
                for s in songs)
    src = W.ExportSource('full', 'songs', None, sub, out, sizes, None, {}, {}, {}, A.required_capabilities(sub), '1')
    assets = {d: {'size': sizes[d], 'chunks': [{'index': 0, 'size': sizes[d], 'sha256': sha(1)}]} for d in src.closure()}
    doc = W.manifest_document(src, assets, '22222222-2222-4222-8222-222222222222', '2026-12-27T10:00:00Z', 'reliable')
    try:
        A.validate_manifest(fsio.parse_json(fsio.dumps(doc)))
    except A.ArchiveError as e:
        return e.code
    return None


class LimitsTests(unittest.TestCase):
    def test_the_limits_are_read_from_their_authoritative_definitions(self):
        self.assertEqual(V.LIMITS, {'digests': min(A.MAX_ASSETS, EV.MAX_CLOSURE), 'assets': A.MAX_ASSETS,
                                    'songs': min(A.MAX_SONGS, EV.MAX_SONGS), 'manifest': A.MAX_MANIFEST,
                                    'evidence': EV.MAX_DOC_BYTES, 'intent': L.MAX_INTENT_BYTES, 'chunks': A.MAX_CHUNKS,
                                    'chunk_size': A.CHUNK_MAX, 'asset_bytes': A.MAX_ASSET_BYTES, 'payload_bytes': A.MAX_TOTAL_BYTES,
                                    'gains': A.MAX_GAINS, 'required_capabilities': A.MAX_REQUIRED_CAPABILITIES,
                                    'reserved_bytes': A.MAX_JSON_EXTRA, 'creative_bytes': A.MAX_JSON_EXTRA})
        self.assertEqual(set(V.DIMENSIONS), set(V.LIMITS))
        self.assertEqual((V.LIMITS['digests'], V.LIMITS['assets'], V.LIMITS['manifest'], V.LIMITS['chunks']),
                         (8192, 8192, 16 << 20, 100_000))
        self.assertEqual((V.SONGS_PER_PLAN, V.SONGS_PER_ARCHIVE), (64, 1024))

    def test_there_is_one_chunk_size_contract(self):
        self.assertIs(V.CHUNK_SIZE, A.CHUNK_SIZE)
        self.assertEqual(A.CHUNK_SIZE, A.CHUNK_MAX)
        self.assertLess(A.CHUNK_SIZE, A.FAT32_MAX_FILE)
        self.assertEqual(W.effective_chunk_size(type('T', (), {'max_file_bytes': A.FAT32_MAX_FILE})(), A.CHUNK_SIZE), A.CHUNK_SIZE)


class LogicalAssetAccountingTests(unittest.TestCase):
    """F01: distinct logical asset identities are never collapsed because their digests match, and one identity used by many songs is
    one logical record."""

    def one_digest(self, n):
        return build([[(f'a{i}', sha(7)) for i in range(n)]])

    def test_8192_distinct_identities_sharing_one_digest_are_viable_and_the_real_validator_agrees(self):
        lib, sizes = self.one_digest(8192)
        m = measure(lib, sizes)
        self.assertEqual((m.assets, m.digests, m.violations()), (8192, 1, ()))
        self.assertIsNone(real_validator_refuses(lib, sizes))

    def test_8193_distinct_identities_sharing_one_digest_are_refused_and_the_real_validator_agrees(self):
        lib, sizes = self.one_digest(8193)
        m = measure(lib, sizes)
        self.assertEqual((m.assets, m.digests, m.violations()), (8193, 1, ('assets',)))
        self.assertEqual(real_validator_refuses(lib, sizes), A.LIMIT_EXCEEDED)

    def test_many_songs_sharing_the_same_identities_are_not_multiplied(self):
        lib, sizes = build([[(f'a{i}', sha(i + 1)) for i in range(9)] for _ in range(1024)])
        m = measure(lib, sizes)
        self.assertEqual((m.assets, m.digests, m.songs, m.violations()), (9, 9, 1024, ()))
        self.assertIsNone(real_validator_refuses(lib, sizes))

    def test_songs_sharing_content_under_different_identities_count_each_identity(self):
        lib, sizes = build([[(f'a{s}_{i}', sha(i + 1)) for i in range(8)] for s in range(3)])
        m = measure(lib, sizes)
        self.assertEqual((m.assets, m.digests), (24, 8))

    def test_8192_and_8193_unique_digests_at_the_boundary(self):
        lib, sizes = distinct(1024, 8)
        m = measure(lib, sizes)
        self.assertEqual((m.digests, m.assets, m.violations()), (8192, 8192, ()))
        lib, sizes = distinct(1, 8193)
        m = measure(lib, sizes)
        self.assertEqual((m.digests, m.assets, m.violations(V.SONGS_PER_PLAN)), (8193, 8193, ('digests', 'assets')))
        self.assertEqual(real_validator_refuses(lib, sizes), A.LIMIT_EXCEEDED)

    def test_timing_documents_are_dependency_digests_and_never_library_asset_identities(self):
        lib, sizes = distinct(1, 2)
        sizes = dict(sizes, **{sha(900 + i): 100 for i in range(6)})
        shared = TR.RevisionRecord(uid(1), 1, sha(900), sha(901), 2, 'approved', None)
        again = TR.RevisionRecord(uid(2), 2, sha(902), sha(901), 3, 'approved', uid(1))      # the SAME profile document, logically twice
        obs = TR.ObservationRecord(sha(903), uid(10), 1)
        tc = TR.TimingCatalog({'s0': TR.TimingSong((obs,), (), (shared, again))})
        before, after = V.measure(lib, ['s0'], sizes, None), V.measure(lib, ['s0'], sizes, tc)
        self.assertEqual(after.assets, before.assets)                       # timing documents are not library assets
        self.assertEqual(after.digests - before.digests, 4)                 # 903, 900, 901, 902: shared profile counted once
        self.assertEqual((after.timing_references, after.timing_digests), (5, 4))      # 1 observation + 2 per revision, logically
        self.assertEqual(after.timing_records, 3)
        self.assertEqual(after.audio_digests, 2)
        self.assertEqual(after.as_dict()['physical_deduplication'], 1)
        self.assertGreater(after.manifest, before.manifest)

    def test_mixed_audio_and_timing_closure_counts_against_the_one_digest_bound(self):
        lib, sizes = distinct(1, 8190)
        extra = {sha(900_000 + i): 10 for i in range(3)}
        rv = TR.RevisionRecord(uid(1), 1, sha(900_000), sha(900_001), 2, 'approved', None)
        ob = TR.ObservationRecord(sha(900_002), uid(10), 1)
        tc = TR.TimingCatalog({'s0': TR.TimingSong((ob,), (), (rv,))})
        m = V.measure(lib, ['s0'], dict(sizes, **extra), tc)
        self.assertEqual((m.audio_digests, m.timing_digests, m.digests, m.assets), (8190, 3, 8193, 8190))
        self.assertEqual(m.violations(V.SONGS_PER_PLAN), ('digests',))


class EveryDimensionAtItsBoundaryTests(unittest.TestCase):
    """Each applicable bound independently: at the limit viable, one beyond not (real encoders, real counts)."""

    def src(self, sizes=None, **kw):
        lib, base = distinct(1, 2)
        base = dict(zip(base, [10, 10])) if sizes is None else sizes
        ids = tuple(sorted(base))
        songs = (A.SongOut('s0', 's0', 'r1', 1, ids),)
        fields = dict(profile='full', scope='songs', setlist_id=None, library=lib, songs=songs, sizes=base, open=None, gains={},
                      creative={}, reserved={}, required=(), version='1')
        fields.update(kw)
        return W.ExportSource(**fields)

    def test_chunks(self):
        lib, _ = distinct(1, 1)
        d = lib.assets[0].digest.value
        at = V.measure(lib, ['s0'], {d: A.MAX_CHUNKS}, None, chunk_size=1)
        over = V.measure(lib, ['s0'], {d: A.MAX_CHUNKS + 1}, None, chunk_size=1)
        self.assertEqual((at.chunks, 'chunks' in at.violations()), (A.MAX_CHUNKS, False))
        self.assertEqual((over.chunks, 'chunks' in over.violations()), (A.MAX_CHUNKS + 1, True))

    def test_the_last_short_chunk_of_every_asset_counts(self):
        lib, sizes = distinct(1, 2)
        d0, d1 = sorted(sizes)
        m = V.measure(lib, ['s0'], {d0: 10, d1: 11}, None, chunk_size=5)
        self.assertEqual(m.chunks, 2 + 3)
        self.assertEqual(V.measure(lib, ['s0'], {d0: 0, d1: 1}, None).chunks, 1)       # a zero byte asset has no chunk

    def test_chunk_size_must_be_inside_the_one_contract(self):
        lib, sizes = distinct(1, 1)
        self.assertEqual(V.measure(lib, ['s0'], sizes, None, chunk_size=A.CHUNK_MAX).violations(), ())
        for bad in (A.CHUNK_MAX + 1, 0, -1):
            with self.assertRaises(V.NotEvaluable):
                V.measure(lib, ['s0'], sizes, None, chunk_size=bad)

    def test_the_chunk_count_depends_on_the_chunk_size_the_writer_may_use(self):
        lib, sizes = distinct(1, 1)
        d = lib.assets[0].digest.value
        for size, want in ((A.CHUNK_SIZE, 1), (A.CHUNK_SIZE // 2, 2), (1 << 20, 1024)):
            self.assertEqual(V.measure(lib, ['s0'], {d: 1 << 30}, None, chunk_size=size).chunks, want)
        # a destination whose file limit forces a smaller chunk is measured, not assumed away
        small = W.effective_chunk_size(type('T', (), {'max_file_bytes': 1 << 20})(), A.CHUNK_SIZE)
        self.assertEqual(V.measure(lib, ['s0'], {d: 1 << 30}, None, chunk_size=small).chunks, 1024)

    def test_asset_bytes(self):
        lib, _ = distinct(1, 1)
        d = lib.assets[0].digest.value
        self.assertNotIn('asset_bytes', V.measure(lib, ['s0'], {d: A.MAX_ASSET_BYTES}, None).violations())
        self.assertIn('asset_bytes', V.measure(lib, ['s0'], {d: A.MAX_ASSET_BYTES + 1}, None).violations())

    def test_total_payload_bytes_the_review_reproduction(self):
        """An 8 TiB + 1 selection, each asset inside the asset bound (the review's synthetic selection): refused."""
        lib, sizes = distinct(1, 3)
        d0, d1, d2 = sorted(sizes)
        half = A.MAX_TOTAL_BYTES // 2
        self.assertEqual(V.measure(lib, ['s0'], {d0: half, d1: half - 1, d2: 1}, None).violations(), ())
        m = V.measure(lib, ['s0'], {d0: half, d1: half - 1, d2: 2}, None)
        self.assertEqual(m.violations(), ('payload_bytes',))
        self.assertEqual(m.payload_bytes, A.MAX_TOTAL_BYTES + 1)

    def test_gains(self):
        gains = lambda n: {f'g{i}': {} for i in range(n)}
        self.assertNotIn('gains', V.measure_source(self.src(gains=gains(A.MAX_GAINS))).violations())
        self.assertIn('gains', V.measure_source(self.src(gains=gains(A.MAX_GAINS + 1))).violations())

    def test_required_capabilities(self):
        names = lambda n: tuple(f'c{i:02d}' for i in range(n))
        self.assertNotIn('required_capabilities', V.measure_source(self.src(required=names(32))).violations())
        self.assertIn('required_capabilities', V.measure_source(self.src(required=names(33))).violations())

    def test_a_full_archive_with_capability_provenance_is_measured_with_it(self):
        lib, sizes = distinct(1, 1)
        plain = V.measure(lib, ['s0'], sizes, None)
        rich = V.measure(lib, ['s0'], sizes, None, required=('zz_future',), reserved={'k' * 8: 'v' * 400})
        self.assertEqual(rich.required_capabilities, plain.required_capabilities + 1)
        self.assertGreater(rich.reserved_bytes, plain.reserved_bytes)
        self.assertGreater(rich.manifest, plain.manifest)

    def test_reserved_and_creative_metadata_use_the_validators_own_accounting(self):
        fits = {f'k{i:02d}': ['x' * 500] * 100 for i in range(1)}
        self.assertNotIn('reserved_bytes', V.measure_source(self.src(reserved=fits)).violations())
        big = {f'k{i:02d}': ['x' * 500] * 120 for i in range(2)}                  # more than 64 KiB charged
        self.assertIn('reserved_bytes', V.measure_source(self.src(reserved=big)).violations())
        self.assertIn('creative_bytes', V.measure_source(self.src(creative=big)).violations())
        self.assertNotIn('creative_bytes', V.measure_source(self.src(creative=fits)).violations())

    def test_the_songs_dimension_has_a_plan_bound_and_an_archive_bound(self):
        lib, sizes = distinct(65, 1)
        m = measure(lib, sizes)
        self.assertEqual((m.songs, m.violations(V.SONGS_PER_PLAN), m.violations(V.SONGS_PER_ARCHIVE)), (65, ('songs',), ()))
        lib, sizes = distinct(1025, 1)
        self.assertEqual(measure(lib, sizes).violations(), ('songs',))

    def test_the_manifest_bound_with_the_real_timing_block_serialiser(self):
        lib, sizes = distinct(1, 1)

        def size(n):
            obs = tuple(TR.ObservationRecord(sha(i), uid(i), i) for i in range(1, n + 1))
            tc = TR.TimingCatalog({'s0': TR.TimingSong(obs, (), ())})
            return V.measure(lib, ['s0'], dict(sizes, **{o.digest: 10 for o in obs}), tc)
        lo, hi = 1, 140_000
        while hi - lo > 1:                                     # the largest observation count that still fits
            mid = (lo + hi) // 2
            if 'manifest' not in size(mid).violations():
                lo = mid
            else:
                hi = mid
        fit, over = size(lo), size(lo + 1)
        self.assertNotIn('manifest', fit.violations())
        self.assertIn('manifest', over.violations())
        self.assertLessEqual(fit.manifest, A.MAX_MANIFEST)
        self.assertGreater(over.manifest, A.MAX_MANIFEST)

    def test_evidence_and_intent_grow_with_the_scope_and_are_the_real_encoders(self):
        lib, sizes = distinct(2, 3)
        small, both = measure(lib, sizes, ['s0']), measure(lib, sizes)
        self.assertGreater(both.evidence, small.evidence)
        self.assertGreater(both.intent, small.intent)
        self.assertGreater(both.manifest, small.manifest)

    def test_an_unknown_size_is_not_evaluable_never_assumed_viable(self):
        lib, sizes = distinct(1, 2)
        sizes.pop(next(iter(sizes)))
        with self.assertRaises(V.NotEvaluable):
            measure(lib, sizes)


class MeasurementIsConservativeTests(unittest.TestCase):
    """The measurement is an upper bound on any real export of the same scope, and exact where it claims to be."""

    def test_the_manifest_is_never_below_a_real_one_and_differs_only_by_the_write_time_maxima(self):
        lib, sizes = distinct(3, 4)
        m = measure(lib, sizes)
        sub = lib
        out = tuple(A.SongOut(s.song_id, s.song_id, s.revisions[-1].revision_id, 1, A.song_closure(sub, s.song_id, 'full')) for s in lib.songs)
        src = W.ExportSource('full', 'songs', None, sub, out, sizes, None, {}, {}, {}, A.required_capabilities(sub), '1')
        assets = {d: {'size': 1000, 'chunks': [{'index': 0, 'size': 1000, 'sha256': sha(1)}]} for d in src.closure()}
        real = len(fsio.dumps(W.manifest_document(src, assets, '22222222-2222-4222-8222-222222222222', '2026-12-27T10:00:00Z', 'reliable')))
        self.assertGreaterEqual(m.manifest, real)
        self.assertLess(m.manifest - real, 400)            # the proven maxima: a 32-character writer version at 12 bytes a character, the clock word

    def test_the_timing_block_is_a_superset_of_every_retained_record(self):
        rv = TR.RevisionRecord(uid(1), 1, sha(2), sha(3), 2, 'approved', None)
        ca = TR.CandidateRecord(uid(5), sha(4), uid(1), 3)
        ob = TR.ObservationRecord(sha(1), uid(10), 1)
        ts = TR.TimingSong((ob,), (ca,), (rv,), {'p1': 'c1'}, uid(5))
        b = TB.block({'s0': ts})
        self.assertEqual(sorted(b), ['candidates', 'observations', 'pins', 'profiles', 'working'])
        self.assertEqual((len(b['profiles']), len(b['candidates']), len(b['observations'])), (1, 1, 1))
        self.assertEqual(b['working'], {'s0': {'candidate_id': uid(5), 'cues': {'p1': 'c1'}}})
        self.assertEqual(b['pins'], [])
        self.assertEqual(TB.block({'s0': ts}, pins=[('s0', uid(1), sha(2))])['pins'],
                         [{'song_id': 's0', 'revision_id': uid(1), 'revision_digest': sha(2)}])

    def test_a_historical_candidate_without_a_current_one_carries_no_working_association(self):
        ca = TR.CandidateRecord(uid(5), sha(4), uid(1), 3)
        self.assertEqual(TB.block({'s0': TR.TimingSong((), (ca,), ())})['working'], {})

    def test_the_evaluator_is_bounded_for_an_adversarial_chunk_count(self):
        lib, _ = distinct(1, 1)
        d = lib.assets[0].digest.value
        start = time.monotonic()
        m = V.measure(lib, ['s0'], {d: A.MAX_ASSET_BYTES}, None, chunk_size=1)          # 4.4e12 chunks
        self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(m.chunks, A.MAX_ASSET_BYTES)
        self.assertIn('chunks', m.violations())
        self.assertGreater(m.manifest, A.MAX_MANIFEST)                                  # exact, not a lower bound: the manifest violates too

    def test_a_pre_existing_oversized_scope_is_measured_not_refused_to_measure(self):
        lib, sizes = distinct(1, 8300)
        m = measure(lib, sizes)
        self.assertEqual((m.digests, 'digests' in m.violations()), (8300, True))
        self.assertGreater(m.evidence, 0)


class PurityTests(unittest.TestCase):
    """Decision D4: the evaluator and the timing block representation hold no runtime state and do no I/O; the one architectural edge
    (the store's timing persistence imports the evaluator) is not widened."""

    def parse(self, name):
        import ast
        import os
        path = os.path.join(os.path.dirname(__file__), '..', 'cue', 'archive', name)
        with open(path, encoding='utf-8') as f:
            return ast.parse(f.read())

    def test_no_io_clock_thread_or_process_module_is_imported_and_open_is_never_called(self):
        import ast
        forbidden = {'os', 'io', 'time', 'threading', 'subprocess', 'socket', 'random', 'tempfile', 'shutil', 'sys', 'logging'}
        for name in ('viability.py', 'timing_block.py'):
            tree = self.parse(name)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    self.assertFalse({a.name.split('.')[0] for a in node.names} & forbidden, name)
                if isinstance(node, ast.ImportFrom) and node.level == 0:
                    self.assertNotIn((node.module or '').split('.')[0], forbidden, name)
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                    self.assertNotIn(node.func.id, ('open', 'exec', 'eval', '__import__'), name)

    def test_the_evaluator_imports_only_pure_format_and_domain_modules(self):
        import ast
        tree = self.parse('viability.py')
        mods = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                mods.add(('.' * node.level) + (node.module or ''))
        self.assertLessEqual(mods, {'dataclasses', '..domain', '..domain.model', '..store', '.'})

    def test_no_module_state_is_mutated_by_measuring(self):
        lib, sizes = distinct(1, 2)
        before = (dict(V.LIMITS), V.DIMENSIONS)
        measure(lib, sizes)
        self.assertEqual((dict(V.LIMITS), V.DIMENSIONS), before)


class JudgeTests(unittest.TestCase):
    def m(self, **over):
        base = dict(digests=10, assets=10, songs=1, manifest=1000, evidence=1000, intent=1000, chunks=10, chunk_size=A.CHUNK_SIZE,
                    asset_bytes=10, payload_bytes=10, gains=0, required_capabilities=1, reserved_bytes=2, creative_bytes=2)
        base.update(over)
        return V.Measure(**base)

    def test_a_recoverable_scope_stays_recoverable_up_to_the_limit_and_not_beyond(self):
        for dim, lim in V.LIMITS.items():
            if dim == 'songs':
                continue
            self.assertTrue(V.judge(self.m(), self.m(**{dim: lim})).ok, dim)
            v = V.judge(self.m(), self.m(**{dim: lim + 1}))
            self.assertEqual((v.ok, v.reasons), (False, ((dim, 'NEWLY_UNRECOVERABLE'),)), dim)

    def test_a_newly_created_scope_must_be_recoverable(self):
        self.assertTrue(V.judge(None, self.m()).ok)
        v = V.judge(None, self.m(digests=8193))
        self.assertEqual((v.ok, v.reasons), (False, (('digests', 'NEWLY_UNRECOVERABLE'),)))

    def test_an_already_oversized_dimension_may_not_worsen_but_may_stay_or_improve(self):
        over = self.m(digests=9000, assets=9000)
        self.assertTrue(V.judge(over, over).ok)
        self.assertTrue(V.judge(over, self.m(digests=8999, assets=8999)).ok)
        self.assertTrue(V.judge(over, self.m()).ok)
        v = V.judge(over, self.m(digests=9001, assets=9000))
        self.assertEqual((v.ok, v.reasons), (False, (('digests', 'WORSENED'),)))

    def test_a_reduction_in_one_dimension_never_offsets_growth_in_another(self):
        over = self.m(digests=9000, assets=9000, manifest=(16 << 20) + 10)
        v = V.judge(over, self.m(digests=8000, assets=9000, manifest=(16 << 20) + 11))
        self.assertEqual(v.reasons, (('manifest', 'WORSENED'),))
        v = V.judge(self.m(), self.m(digests=9000, assets=9000, manifest=(16 << 20) + 1))
        self.assertEqual(sorted(d for d, _ in v.reasons), ['assets', 'digests', 'manifest'])

    def test_growth_inside_a_satisfied_limit_is_allowed(self):
        self.assertTrue(V.judge(self.m(), self.m(digests=8000, manifest=10 << 20, chunks=99_000)).ok)

    def test_the_songs_bound_depends_on_the_scope(self):
        v = V.judge(self.m(songs=60), self.m(songs=65), songs_limit=V.SONGS_PER_PLAN)
        self.assertEqual(v.reasons, (('songs', 'NEWLY_UNRECOVERABLE'),))
        self.assertTrue(V.judge(self.m(songs=60), self.m(songs=65), songs_limit=V.SONGS_PER_ARCHIVE).ok)


if __name__ == '__main__':
    unittest.main()
