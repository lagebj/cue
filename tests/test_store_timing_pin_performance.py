"""V4T T3: a build that pins timing is ONE indivisible performance, so its complete immutable Performance export must be structurally
recoverable BEFORE the build exists. Production store interfaces, the one real evaluator and the REAL production limits on a real
temporary store (reduced limits and overridden sizes only supplement); nothing is hardware evidence and nothing here writes an archive."""
import dataclasses
import unittest
from dataclasses import replace
from unittest import mock

from cue.archive import schema as A
from cue.archive import viability as V
from cue.domain import capabilities as CAP
from cue.domain.model import Cue, Extent, Layer, Setlist, Song, SongRevision, Termination
from cue.store import errors as E
from cue.store import schema as S
from cue.store.errors import StoreError
from cue.store.store import AssetSource
from tests.pinrig import PinRig
from tests.storerig import audio, one_cue_song


def song_of(song_id, asset_ids):
    cues = tuple(Cue(f'{song_id}-c{k}', f'cue {k}', Termination.LEGACY, (Layer(f'{song_id}-l{k}', a, 'A', Extent.FINITE),))
                 for k, a in enumerate(asset_ids))
    return Song(song_id, song_id, (SongRevision('r1', cues),))


def small_json_of(size: int, prefix: str) -> dict:
    """Opaque reserved metadata whose `small_json` accounting is EXACTLY `size` (the validator's own measure)."""
    out, n, k = {}, 2, 0
    while True:
        key = f'{prefix}{k:02d}'
        items, body = [], 2
        while len(out) < 64:
            room = size - n - (len(key) + 3) - body - 1
            if room <= 0:
                break
            take = min(512, room - 2)
            if take < 0:
                break
            items.append('x' * take)
            body += take + 2 + 1
            if len(items) >= 256 or n + len(key) + 3 + body >= size:
                break
        if items:
            out[key] = items
            n += len(key) + 3 + body
        k += 1
        if n >= size or len(out) >= 64:
            break
    assert CAP.small_json(out, 1 << 62) == size, (CAP.small_json(out, 1 << 62), size)
    return out


class Base(unittest.TestCase):
    SONGS = ('alpha', 'beta')

    def setUp(self):
        self.r = PinRig(songs=self.SONGS)
        self.addCleanup(self.r.cleanup)
        self.rec = self.r.approved('alpha', 0)

    @property
    def st(self):
        return self.r.store

    def refused(self, fn, scope='performance'):
        before = self.r.state()
        with self.assertRaises(StoreError) as c:
            fn()
        self.assertEqual(c.exception.code, E.BACKUP_NOT_VIABLE, c.exception.detail)
        self.assertEqual(c.exception.detail['scope'], scope)
        self.assertEqual(self.r.state(), before, 'a refusal changes no byte of the authoritative state')
        self.assertEqual(self.st.snapshot().pending, ())
        return c.exception.detail

    def measure(self, bid, sizes=None):
        cat = self.st.catalog
        return V.measure_performance(cat.library, self.st.published_build(bid), sizes or {d: o.size for d, o in cat.objects.items()}, cat.timing)

    def restore_with(self, setlist, required=(), reserved=None):
        bid = self.r.publish(setlist=setlist)
        pb = self.st.published_build(bid)
        return self.st.restore_build(setlist, [(e.song_id, e.revision.revision_id) for e in pb.build.entries],
                                     {a: {k: getattr(g, k) for k in S._GAIN_KEYS} for a, g in pb.gains.items()},
                                     dataclasses.asdict(pb.policy), required=tuple(required), reserved=reserved)


class RepresentationTests(Base):
    def test_the_measure_is_the_export_of_the_projected_build_with_its_pins_and_nothing_that_learned(self):
        self.r.observe(3, song='alpha')
        self.r.add_candidate(6, song='alpha')                      # working data of the same song: never part of a Performance scope
        plain = self.r.publish()
        pinned = self.r.publish(self.r.pin(self.rec))
        a, b = self.measure(plain), self.measure(pinned)
        self.assertEqual((a.timing_references, a.timing_records, a.timing_digests), (0, 0, 0))
        self.assertEqual((b.timing_references, b.timing_records, b.timing_digests), (2, 1, 2))
        self.assertEqual(b.digests, a.digests + 2)                  # exactly the two pinned documents
        self.assertGreater(b.manifest, a.manifest)                  # growth due to the pin block and the capability is measured
        self.assertEqual(b.required_capabilities, a.required_capabilities + 1)
        self.assertEqual((a.songs, a.assets, a.gains), (b.songs, b.assets, b.gains))

    def test_the_measure_uses_the_exact_pinned_song_revision_not_the_latest_editable_one(self):
        bid = self.r.publish(self.r.pin(self.rec))
        before = self.measure(bid)
        extra = self.st.catalog.library.assets[0].asset_id
        r2 = SongRevision('r2', self.st.catalog.library.song('alpha').revisions[0].cues + (Cue('alpha-c9', 'new', Termination.LEGACY,
                                                                                               (Layer('alpha-l9', extra, 'A', Extent.FINITE),)),))
        self.st.commit_library(edit=lambda lib, new: replace(lib, songs=tuple(
            replace(s, revisions=s.revisions + (r2,)) if s.song_id == 'alpha' else s for s in lib.songs)), expected_generation=self.r.gen)
        self.assertEqual(self.measure(bid), before, 'a later editable revision does not change the historical performance')

    def test_shared_audio_and_timing_digests_count_physically_once(self):
        b1 = self.r.publish(self.r.pin(self.rec))
        b2 = self.r.publish(self.r.pin(self.rec))
        self.assertEqual(self.measure(b1).digests, self.measure(b2).digests)
        pb = self.st.published_build(b1)
        self.assertEqual(self.measure(b1).digests, len({a.digest.value for a in pb.build.assets}) + 2)

    def test_the_two_documents_of_one_pin_shared_by_two_songs_would_still_be_one_physical_copy(self):
        """Two songs may pin logical revisions whose documents have identical bytes: the digest is counted once, the references twice."""
        b = self.r.approved('beta', 0)
        bid = self.r.publish(self.r.pin(self.rec), self.r.pin(b, 'beta'))
        m = self.measure(bid)
        shared = {self.rec.profile_digest, self.rec.revision_digest} & {b.profile_digest, b.revision_digest}
        self.assertEqual(m.timing_references, 4)
        self.assertEqual(m.timing_digests, 4 - len(shared))


class ProductionLimitTests(Base):
    def add_songs(self, n, setlist):
        aid = self.st.catalog.library.assets[0].asset_id

        def edit(lib, new):
            songs = tuple(one_cue_song(f's{k:04d}', f's{k}', aid) for k in range(n))
            return replace(lib, songs=lib.songs + songs).with_setlist(Setlist(setlist, setlist, ('alpha',) + tuple(s.song_id for s in songs)))
        self.st.commit_library(edit=edit, expected_generation=self.r.gen)

    def test_exactly_64_songs_publish_and_65_are_refused_although_every_song_is_individually_viable(self):
        """F01: the operational limit of an indivisible Performance export is the backup plan's own (64); the archive's 1024 is the format's."""
        self.add_songs(V.SONGS_PER_PLAN - 1, 'at-limit')
        bid = self.r.publish(self.r.pin(self.rec), setlist='at-limit')
        self.assertEqual(self.measure(bid).songs, V.SONGS_PER_PLAN)
        self.assertEqual(self.st.published_build(bid).pins[0].song_id, 'alpha')
        aid = self.st.catalog.library.assets[0].asset_id
        self.st.commit_library(edit=lambda lib, new: replace(lib, songs=lib.songs + (one_cue_song('extra', 'extra', aid),)).with_setlist(
            Setlist('over', 'over', tuple(self.st.catalog.library.setlist('at-limit').songs) + ('extra',))), expected_generation=self.r.gen)
        d = self.refused(lambda: self.r.publish(self.r.pin(self.rec), setlist='over'))
        self.assertEqual(d['reasons'], [['songs', 'NEWLY_UNRECOVERABLE']])
        self.assertEqual((d['measure']['songs'], d['limits']['songs']), (V.SONGS_PER_PLAN + 1, V.SONGS_PER_PLAN))
        self.assertEqual(d['before'], [])
        self.assertEqual(d['after'], ['songs'])
        self.assertNotIn('split', str(d).lower())                                   # never proposes splitting a published performance
        for sid in ('s0000', 'extra'):
            self.assertEqual(self.st._viability_measure(self.st.catalog, [sid]).violations(), ())
        # unrelated oversized LEGACY content is not blocked: a timing-independent build of the same setlist publishes as in V4.3
        legacy = self.r.publish(setlist='over')
        self.assertEqual(self.st.published_build(legacy).pins, ())

    def test_publication_and_backup_planning_apply_the_same_operational_song_limit(self):
        from cue.backup import service as SV
        self.assertIs(SV.MAX_SONGS_PER_EXPORT, V.SONGS_PER_PLAN)
        self.assertEqual(V.SONGS_PER_PLAN, 64)
        self.assertEqual(V.LIMITS['songs'], A.MAX_SONGS)                           # the format's absolute maximum is unchanged
        self.add_songs(V.SONGS_PER_PLAN, 'over')
        self.refused(lambda: self.r.publish(self.r.pin(self.rec), setlist='over'))
        # the same measure judged by the planning rule says exactly the same
        legacy = self.r.publish(setlist='over')
        m = self.measure(legacy)
        self.assertEqual(m.violations(SV.MAX_SONGS_PER_EXPORT), ('songs',))
        self.assertEqual(m.violations(), ())                                       # at the format limit alone it would have been admitted

    def test_the_binding_limit_in_the_refusal_is_the_operational_one_and_other_dimensions_stay_at_theirs(self):
        self.add_songs(V.SONGS_PER_PLAN, 'over')
        d = self.refused(lambda: self.r.publish(self.r.pin(self.rec), setlist='over'))
        self.assertEqual(d['limits']['songs'], 64)
        self.assertEqual(d['limits']['assets'], A.MAX_ASSETS)
        self.assertEqual(d['limits']['gains'], A.MAX_GAINS)
        self.assertEqual(V.LIMITS['songs'], A.MAX_SONGS)

    def test_a_pinned_build_of_another_setlist_is_not_blocked_by_an_oversized_legacy_one(self):
        self.add_songs(V.SONGS_PER_PLAN + 1, 'over')
        self.r.publish(setlist='over')                                              # legacy oversized content exists and is preserved
        bid = self.r.publish(self.r.pin(self.rec))                                  # the independent, valid operation succeeds
        self.assertEqual(len(self.st.published_build(bid).pins), 1)

    def test_exactly_32_required_capabilities_publish_and_33_are_refused(self):
        self.st.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('beta-only', 'B', ('beta',))), expected_generation=self.r.gen)
        names = tuple(f'cap{i:02d}' for i in range(A.MAX_REQUIRED_CAPABILITIES - 3))     # + legacy_cue + adaptive_timing = 31
        self.restore_with('beta-only', required=names)
        bid = self.r.publish(self.r.pin(self.rec))
        self.assertEqual(self.measure(bid).required_capabilities, A.MAX_REQUIRED_CAPABILITIES - 1)
        self.restore_with('beta-only', required=('capxx',))
        bid = self.r.publish(self.r.pin(self.rec))
        self.assertEqual(self.measure(bid).required_capabilities, A.MAX_REQUIRED_CAPABILITIES)
        self.restore_with('beta-only', required=('capyy',))
        d = self.refused(lambda: self.r.publish(self.r.pin(self.rec)))
        self.assertIn(['required_capabilities', 'NEWLY_UNRECOVERABLE'], d['reasons'])
        self.assertEqual((d['measure']['required_capabilities'], d['limits']['required_capabilities']),
                         (A.MAX_REQUIRED_CAPABILITIES + 1, A.MAX_REQUIRED_CAPABILITIES))

    def test_reserved_metadata_exactly_at_the_limit_publishes_and_one_over_is_refused(self):
        self.st.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('beta-only', 'B', ('beta',))).with_setlist(
            Setlist('alpha-only', 'A', ('alpha',))), expected_generation=self.r.gen)
        self.restore_with('beta-only', reserved=small_json_of(32768, 'b'))
        self.restore_with('alpha-only', reserved=small_json_of(32770, 'a'))      # two disjoint documents merge as n1 + n2 - 2 = 65536
        bid = self.r.publish(self.r.pin(self.rec))
        self.assertEqual(self.measure(bid).reserved_bytes, A.MAX_JSON_EXTRA)
        self.assertEqual(self.measure(bid).violations(), ())

    def test_reserved_metadata_one_over_the_limit_is_refused_and_measured(self):
        self.st.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('beta-only', 'B', ('beta',))).with_setlist(
            Setlist('alpha-only', 'A', ('alpha',))), expected_generation=self.r.gen)
        self.restore_with('beta-only', reserved=small_json_of(32768, 'b'))
        self.restore_with('alpha-only', reserved=small_json_of(32771, 'a'))      # 65537
        d = self.refused(lambda: self.r.publish(self.r.pin(self.rec)))
        self.assertIn(['reserved_bytes', 'NEWLY_UNRECOVERABLE'], d['reasons'])
        self.assertEqual((d['measure']['reserved_bytes'], d['limits']['reserved_bytes']), (A.MAX_JSON_EXTRA + 1, A.MAX_JSON_EXTRA))


class AssetRecordLimitTests(unittest.TestCase):
    """8192 DISTINCT asset records (one physical object shared by all of them) at the production limit. One rig for the class: building it
    costs seconds, and the tests only publish or are refused."""

    ONE = 14

    @classmethod
    def setUpClass(cls):
        cls.r = PinRig(songs=('alpha',))
        r = cls.r
        cls.rec = r.approved('alpha', 0)
        path = r.file('same.wav', audio(99))
        n = A.MAX_ASSETS - 2 + 1                                                   # alpha's own two records + n more = limit + 1
        srcs = [AssetSource(path, 2000, f'same {k}.wav', f'dup{k:05d}') for k in range(n)]

        def edit(lib, new):
            songs, k = [], 0
            for s in range(V.SONGS_PER_PLAN - 1):                                  # 63 songs of 130 records + alpha's 2 = 8192 in 64 songs
                songs.append(song_of(f's{s:04d}', [new[k + j].asset_id for j in range(130)]))
                k += 130
            songs.append(song_of('spare', [new[k].asset_id]))
            assert k + 1 == n
            lib = replace(lib, songs=lib.songs + tuple(songs))
            at = ('alpha',) + tuple(s.song_id for s in songs[:V.SONGS_PER_PLAN - 1])      # 64 songs, 8192 asset records
            return lib.with_setlist(Setlist('at', 'at', at)).with_setlist(Setlist('over', 'over', at + ('spare',)))
        r.store.commit_library(sources=srcs, edit=edit, expected_generation=r.gen)

    @classmethod
    def tearDownClass(cls):
        cls.r.cleanup()

    def test_8192_distinct_asset_records_sharing_content_publish_and_8193_are_refused_with_every_violated_dimension(self):
        r, st = self.r, self.r.store
        # the build with 64 songs (the operational limit) and exactly 8192 distinct records (and 8192 pinned gains): within every limit; the audio is ONE object
        b = r.publish(r.pin(self.rec), setlist='at')
        pb = st.published_build(b)
        m = V.measure_performance(st.catalog.library, pb, {d: o.size for d, o in st.catalog.objects.items()}, st.catalog.timing)
        self.assertEqual((m.assets, m.gains, m.songs), (A.MAX_ASSETS, A.MAX_ASSETS, V.SONGS_PER_PLAN))
        self.assertEqual(m.violations(), ())
        self.assertLess(m.audio_digests, 5)                                         # physical deduplication: not 8192 audio files
        # an 8193rd distinct record (and a 65th song) in one performance: two dimensions violated at once, both reported
        with self.assertRaises(StoreError) as c:
            r.publish(r.pin(self.rec), setlist='over')
        d = c.exception.detail
        self.assertEqual((c.exception.code, d['scope']), (E.BACKUP_NOT_VIABLE, 'performance'))
        got = {tuple(x) for x in d['reasons']}
        self.assertIn(('assets', 'NEWLY_UNRECOVERABLE'), got)
        self.assertIn(('gains', 'NEWLY_UNRECOVERABLE'), got)
        self.assertIn(('songs', 'NEWLY_UNRECOVERABLE'), got)
        self.assertEqual((d['measure']['assets'], d['limits']['assets']), (A.MAX_ASSETS + 1, A.MAX_ASSETS))


class ReducedLimitAndSizeTests(Base):
    """Exact boundaries of dimensions a real store cannot reach cheaply: sizes are overridden on the real projected build and limits are
    read from the evaluator's own refusal, never guessed. These supplement the production-limit tests above."""

    def test_the_manifest_dimension_is_exact_at_its_limit_and_refused_one_over(self):
        pin = self.r.pin(self.rec)
        with mock.patch.dict(V.LIMITS, {'manifest': 1}):
            d = self.refused(lambda: self.r.publish(pin))
        m = d['measure']['manifest']
        self.assertEqual(d['reasons'], [['manifest', 'NEWLY_UNRECOVERABLE']])
        with mock.patch.dict(V.LIMITS, {'manifest': m - 1}):
            self.refused(lambda: self.r.publish(pin))
        with mock.patch.dict(V.LIMITS, {'manifest': m}):
            self.assertIsNotNone(self.r.publish(pin))

    def test_several_violated_dimensions_are_all_reported(self):
        with mock.patch.dict(V.LIMITS, {'manifest': 1, 'evidence': 1, 'gains': 1, 'intent': 1}):
            d = self.refused(lambda: self.r.publish(self.r.pin(self.rec)))
        self.assertEqual({r[0] for r in d['reasons']}, {'manifest', 'evidence', 'gains', 'intent'})
        self.assertTrue(all(r[1] == 'NEWLY_UNRECOVERABLE' for r in d['reasons']))

    def test_chunk_count_size_and_payload_dimensions_use_the_real_chunk_contract(self):
        bid = self.r.publish(self.r.pin(self.rec))
        cat = self.st.catalog
        sizes = {d: o.size for d, o in cat.objects.items()}
        big = next(a.digest.value for a in self.st.published_build(bid).build.assets)
        pb = self.st.published_build(bid)
        small = 1 << 20           # a destination's smaller chunk (the planning contract of D2): at the shared 1 GiB chunk the count limit is unreachable
        measure = lambda sz, **kw: V.measure_performance(cat.library, pb, sz, cat.timing, **kw)
        others = measure(sizes, chunk_size=small).chunks - 1          # every other object is one chunk
        m_at = measure(dict(sizes, **{big: (A.MAX_CHUNKS - others) * small}), chunk_size=small)
        m_over = measure(dict(sizes, **{big: (A.MAX_CHUNKS - others) * small + 1}), chunk_size=small)
        self.assertEqual((m_at.chunks, m_at.violations()), (A.MAX_CHUNKS, ()))
        self.assertEqual((m_over.chunks, m_over.violations()), (A.MAX_CHUNKS + 1, ('chunks',)))
        audio = [a.digest.value for a in pb.build.assets]
        self.assertEqual(measure(dict(sizes, **{audio[0]: A.MAX_ASSET_BYTES})).violations(), ())
        self.assertEqual(measure(dict(sizes, **{audio[0]: A.MAX_ASSET_BYTES + 1})).violations(), ('asset_bytes',))
        both = dict(sizes, **{d: A.MAX_ASSET_BYTES for d in audio})        # two objects at the per-asset limit together pass the total
        self.assertEqual(measure(both).violations(), ('payload_bytes',))

    def test_a_scope_that_cannot_be_measured_fails_closed_and_changes_nothing(self):
        with mock.patch('cue.archive.performance.source_from_build', side_effect=RuntimeError('boom')):
            d = self.refused(lambda: self.r.publish(self.r.pin(self.rec)))
        self.assertEqual(d['reasons'], [['*', 'NOT_EVALUABLE']])

    def test_an_unknown_size_is_not_evaluable_never_viable(self):
        bid = self.r.publish(self.r.pin(self.rec))
        cat = self.st.catalog
        sizes = {d: o.size for d, o in cat.objects.items() if d != self.rec.profile_digest}
        with self.assertRaises(V.NotEvaluable):
            V.measure_performance(cat.library, self.st.published_build(bid), sizes, cat.timing)


class IndependenceTests(Base):
    def test_a_timing_independent_publication_is_never_evaluated_as_a_performance_scope(self):
        with mock.patch.dict(V.LIMITS, {'songs': 1}), mock.patch.object(type(self.st), '_guard_performance') as g:
            self.assertIsNotNone(self.r.publish())
        g.assert_not_called()

    def test_the_t2_full_scope_guard_still_runs_for_a_pinned_publication(self):
        with mock.patch.object(type(self.st), '_guard_build_for_timing') as g:
            self.r.publish(self.r.pin(self.rec))
        self.assertEqual(g.call_count, 1)

    def test_a_pin_publication_that_fits_performance_but_not_a_song_full_scope_is_still_refused_by_the_t2_guard(self):
        self.st.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('beta-only', 'B', ('beta',))), expected_generation=self.r.gen)
        names = tuple(f'cap{i:02d}' for i in range(A.MAX_REQUIRED_CAPABILITIES - 1))
        self.restore_with('beta-only', required=names)
        with mock.patch.object(type(self.st), '_guard_performance'):               # Performance admission neutralised: F15 must still refuse
            with self.assertRaises(StoreError) as c:
                self.r.publish(self.r.pin(self.rec))
        self.assertEqual((c.exception.code, c.exception.detail['scope'], c.exception.detail['cause']), (E.BACKUP_NOT_VIABLE, 'song', 'BUILD_PROVENANCE'))

    def test_the_restoration_paths_cannot_create_a_pin_so_they_keep_their_v43_behaviour(self):
        import inspect
        self.assertNotIn('timing', inspect.signature(type(self.st).restore_build).parameters)
        self.assertNotIn('pins', inspect.signature(type(self.st).commit_library).parameters.keys() - {'pins_add', 'pins_remove'})
        bid = self.r.publish()
        pb = self.st.published_build(bid)
        again = self.st.restore_build('both', [(e.song_id, e.revision.revision_id) for e in pb.build.entries],
                                      {a: {k: getattr(g, k) for k in S._GAIN_KEYS} for a, g in pb.gains.items()},
                                      dataclasses.asdict(pb.policy), required=(), reserved=None)
        self.assertEqual(self.st.published_build(again).pins, ())

    def restore_with(self, setlist, required=()):
        bid = self.r.publish(setlist=setlist)
        pb = self.st.published_build(bid)
        return self.st.restore_build(setlist, [(e.song_id, e.revision.revision_id) for e in pb.build.entries],
                                     {a: {k: getattr(g, k) for k in S._GAIN_KEYS} for a, g in pb.gains.items()},
                                     dataclasses.asdict(pb.policy), required=tuple(required), reserved=None)


if __name__ == '__main__':
    unittest.main()
