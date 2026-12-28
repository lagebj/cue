"""V4T T2: the ONE backup-viability evaluator (ADR 0043 section 11), pure. The measure runs the real manifest, evidence and intent
encoders; the verdict is judged per dimension, independently. Boundary cases: 8192 / 8193 unique digests, logical asset overflow despite
deduplication, several violated dimensions at once, a violation that is not worsened, an improving operation and an unrelated oversized
scope. Pure domain tests: no filesystem, no store."""
import unittest
from dataclasses import replace

from cue.archive import schema as A
from cue.archive import viability as V
from cue.domain.model import Asset, ContentDigest, Cue, Extent, Layer, Library, Song, SongRevision, Termination
from cue.store import evidence as EV
from cue.store import timing_records as TR


def sha(n):
    return '%064x' % n


def library(songs, per_song, shared=0):
    """`songs` songs of `per_song` one-layer cues each; `shared` of each song's assets are the SAME content in every song."""
    assets, out, k = {}, [], 0
    for s in range(songs):
        cues = []
        for c in range(per_song):
            digest = sha(c) if c < shared else sha(10_000 + k)
            k += 0 if c < shared else 1
            aid = f'a{digest[-8:]}' if c < shared else f'a{k}'
            assets.setdefault(aid, Asset(aid, f'{aid}.wav', ContentDigest('sha256', digest)))
            cues.append(Cue(f's{s}c{c}', f'c{c}', Termination.LEGACY, (Layer(f's{s}l{c}', aid, 'A', Extent.FINITE),)))
        out.append(Song(f's{s}', f's{s}', (SongRevision('r1', tuple(cues)),)))
    lib = Library(tuple(assets.values()), tuple(out), ())
    sizes = {a.digest.value: 1000 for a in assets.values()}
    return lib, sizes


def measure(lib, sizes, ids=None, **kw):
    return V.measure(lib, ids or [s.song_id for s in lib.songs], sizes, None, **kw)


class LimitsTests(unittest.TestCase):
    def test_the_limits_are_the_confirmed_ones_and_come_from_the_format_constants(self):
        self.assertEqual(V.LIMITS, {'digests': 8192, 'assets': 8192, 'songs': 1024, 'manifest': 16 << 20, 'evidence': 2 << 20,
                                    'intent': 1 << 20, 'chunks': 100_000})
        self.assertEqual((V.SONGS_PER_PLAN, V.SONGS_PER_ARCHIVE), (64, 1024))
        self.assertEqual((A.MAX_ASSETS, A.MAX_MANIFEST, A.MAX_CHUNKS, EV.MAX_DOC_BYTES), (8192, 16 << 20, 100_000, 2 << 20))
        self.assertEqual(V.DIMENSIONS, ('digests', 'assets', 'songs', 'manifest', 'evidence', 'intent', 'chunks'))


class MeasureTests(unittest.TestCase):
    def test_8192_unique_digests_are_viable_and_8193_are_not(self):
        lib, sizes = library(1024, 8)                  # 8192 digests
        m = measure(lib, sizes)
        self.assertEqual((m.digests, m.assets, m.violations()), (8192, 8192, ()))
        lib, sizes = library(1024, 8)
        last = lib.songs[-1]
        extra_cue = Cue('x', 'x', Termination.LEGACY, (Layer('xl', 'extra', 'A', Extent.FINITE),))
        grown = replace(last, revisions=(SongRevision('r1', last.revisions[0].cues + (extra_cue,)),))
        lib2 = Library(lib.assets + (Asset('extra', 'e.wav', ContentDigest('sha256', sha(99_999))),), lib.songs[:-1] + (grown,), ())
        m = measure(lib2, dict(sizes, **{sha(99_999): 10}))
        self.assertEqual((m.digests, m.violations()), (8193, ('digests', 'assets')))

    def test_logical_asset_records_overflow_despite_deduplication(self):
        lib, sizes = library(1024, 9, shared=9)        # 1024 songs all using the same 9 contents
        m = measure(lib, sizes)
        self.assertEqual(m.digests, 9)                 # deduplicated: nowhere near the unique bound
        self.assertEqual(m.assets, 9216)               # but 1024 x 9 logical records
        self.assertEqual(m.violations(), ('assets',))  # exactly one dimension

    def test_the_songs_dimension_has_a_plan_bound_and_an_archive_bound(self):
        lib, sizes = library(65, 1)
        m = measure(lib, sizes)
        self.assertEqual(m.songs, 65)
        self.assertEqual(m.violations(V.SONGS_PER_PLAN), ('songs',))
        self.assertEqual(m.violations(V.SONGS_PER_ARCHIVE), ())
        lib, sizes = library(1025, 1)
        self.assertEqual(measure(lib, sizes).violations(), ('songs',))

    def test_chunks_follow_the_chunk_size_and_several_dimensions_are_reported_together(self):
        lib, sizes = library(1, 1)
        digest = next(iter(sizes))
        sizes = {digest: 150_000}
        m = measure(lib, sizes, chunk_size=1)
        self.assertEqual(m.chunks, 150_000)
        self.assertIn('chunks', m.violations())
        self.assertGreater(m.manifest, 10_000_000)
        ok = measure(lib, sizes)                       # at the writer's maximum chunk size the same scope is one chunk
        self.assertEqual((ok.chunks, ok.violations()), (1, ()))

    def test_a_zero_byte_asset_has_no_chunks_and_a_small_one_has_one(self):
        lib, sizes = library(1, 2)
        d0, d1 = list(sizes)
        self.assertEqual(measure(lib, {d0: 0, d1: 1}).chunks, 1)

    def test_an_unknown_size_is_not_evaluable_never_assumed_viable(self):
        lib, sizes = library(1, 2)
        sizes.pop(next(iter(sizes)))
        with self.assertRaises(V.NotEvaluable):
            measure(lib, sizes)

    def test_the_manifest_is_the_real_encoder_and_grows_with_the_content_and_with_timing(self):
        lib, sizes = library(2, 3)
        small = measure(lib, sizes, ['s0'])
        both = measure(lib, sizes)
        self.assertGreater(both.manifest, small.manifest)
        self.assertGreater(both.evidence, small.evidence)
        self.assertGreater(both.intent, small.intent)

    def test_timing_documents_count_as_ordinary_assets_and_references_count_independently_of_dedup(self):
        lib, sizes = library(1, 2)
        obs = TR.ObservationRecord(sha(1), '11111111-1111-4111-8111-000000000001', 1)
        rv = TR.RevisionRecord('22222222-2222-4222-8222-000000000001', 1, sha(2), sha(3), 2, 'approved', None)
        tc = TR.TimingCatalog({'s0': TR.TimingSong((obs,), (), (rv,))})
        sizes = dict(sizes, **{sha(1): 100, sha(2): 100, sha(3): 100})
        before = V.measure(lib, ['s0'], sizes, None)
        after = V.measure(lib, ['s0'], sizes, tc)
        self.assertEqual((after.digests - before.digests, after.assets - before.assets), (3, 3))       # 1 observation + 2 per revision
        self.assertGreater(after.manifest, before.manifest)


class JudgeTests(unittest.TestCase):
    def m(self, **over):
        base = dict(digests=10, assets=10, songs=1, manifest=1000, evidence=1000, intent=1000, chunks=10)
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
        self.assertTrue(V.judge(over, over).ok)                                   # not worsened
        self.assertTrue(V.judge(over, self.m(digests=8999, assets=8999)).ok)      # improved (still oversized)
        self.assertTrue(V.judge(over, self.m()).ok)                               # improved to viable
        v = V.judge(over, self.m(digests=9001, assets=9000))
        self.assertEqual((v.ok, v.reasons), (False, (('digests', 'WORSENED'),)))

    def test_dimensions_are_independent_a_violation_in_one_does_not_excuse_another(self):
        over = self.m(digests=9000, assets=9000)
        v = V.judge(over, self.m(digests=9000, assets=9000, chunks=100_001))
        self.assertEqual(v.reasons, (('chunks', 'NEWLY_UNRECOVERABLE'),))
        v = V.judge(self.m(), self.m(digests=9000, assets=9000, manifest=(16 << 20) + 1))
        self.assertEqual(sorted(d for d, _ in v.reasons), ['assets', 'digests', 'manifest'])

    def test_an_oversized_scope_never_judges_another_scope(self):
        self.assertTrue(V.judge(self.m(), self.m(digests=11)).ok)                 # the other scope is simply judged on its own measures

    def test_an_improving_operation_is_always_allowed(self):
        bad = self.m(digests=9000, assets=9000, manifest=(16 << 20) + 5)
        self.assertTrue(V.judge(bad, self.m(digests=100, assets=100, manifest=10)).ok)

    def test_the_songs_bound_depends_on_the_scope(self):
        v = V.judge(self.m(songs=60), self.m(songs=65), songs_limit=V.SONGS_PER_PLAN)
        self.assertEqual(v.reasons, (('songs', 'NEWLY_UNRECOVERABLE'),))
        self.assertTrue(V.judge(self.m(songs=60), self.m(songs=65), songs_limit=V.SONGS_PER_ARCHIVE).ok)


if __name__ == '__main__':
    unittest.main()
