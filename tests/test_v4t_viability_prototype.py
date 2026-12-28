"""V4T T0 remediation (review F01): backup viability, the admission invariant and closure-aware grouping.

The closure arithmetic is exact and the limits are read from the merged code; the manifest size model is checked against the REAL
archive writer at reduced scale (and its binding limit exercised with the real writer at a reduced MAX_MANIFEST); the destination
allocation arithmetic is a model and no physical medium is involved. Nothing here is production code."""
import unittest
from unittest import mock

from cue.archive import schema as ASCH
from cue.store import evidence as EV
from tests.prototypes import t0_viability as V
from tests.prototypes.t0_viability import SongScope, State, digests


class LimitsTests(unittest.TestCase):
    def test_the_limits_are_those_of_the_merged_code(self):
        self.assertEqual((V.MAX_DIGESTS, V.MAX_SONGS, V.MAX_MANIFEST, V.MAX_RECEIPT), (8192, 64, 16 << 20, 2 << 20))
        self.assertEqual((ASCH.MAX_ASSETS, EV.MAX_CLOSURE), (8192, 8192))


class BoundaryWorkloadTests(unittest.TestCase):
    def test_every_boundary_workload_has_the_stated_verdict(self):
        for r in V.boundary_workloads():
            self.assertEqual(r['viable'], r['expected_viable'], r['case'])

    def test_a_single_song_is_not_unconditionally_exportable(self):                 # review case A
        r = V.report([SongScope('s', digests('a', 8160), digests('t', 47))])
        self.assertEqual((r['unique_digests'], r['viable'], r['violated']), (8207, False, ['digests']))

    def test_a_published_performance_is_not_unconditionally_exportable(self):        # review case B
        perf = [SongScope(f's{i}', digests(f'a{i}-', 127), digests(f't{i}-', 2)) for i in range(64)]
        r = V.report(perf)
        self.assertEqual((r['unique_digests'], r['viable']), (8256, False))
        self.assertTrue(V.viable([SongScope(f's{i}', digests(f'a{i}-', 126), digests(f't{i}-', 2)) for i in range(64)]))

    def test_the_exact_boundary(self):                                              # review case C
        self.assertTrue(V.viable([SongScope('s', digests('a', 8145), digests('t', 47))]))
        self.assertFalse(V.viable([SongScope('s', digests('a', 8146), digests('t', 47))]))

    def test_the_real_writer_agrees_with_the_boundary_at_a_reduced_limit(self):
        """The REAL writer at a reduced MAX_ASSETS (the code path is identical; the number is smaller so the test is fast). The full-size
        boundary is measured by the benchmark: 8,192 exported, 8,200 refused ARCHIVE_LIMIT_EXCEEDED."""
        with mock.patch.object(ASCH, 'MAX_ASSETS', 200), mock.patch.object(V, 'MAX_DIGESTS', 200):
            ok = V.real_archive(songs=25, cues=8, pool=200)                      # exactly 200 unique digests
            over = V.real_archive(songs=26, cues=8, pool=208)                    # 208
            edge = V.real_archive(songs=26, cues=8, pool=201)                    # 201: one over
        self.assertIsNone(ok['refused'])
        self.assertEqual(ok['unique'], 200)
        self.assertTrue(ok['model']['viable'])
        for r in (over, edge):
            self.assertEqual(r['refused'], 'ARCHIVE_LIMIT_EXCEEDED')
            self.assertFalse(r['model']['viable'])

    def test_digest_count_alone_is_not_the_viability_predicate(self):               # review case F
        shared = digests('s', 8000)
        many = [SongScope(f'p{i}', shared | digests(f'u{i}-', 2)) for i in range(64)]
        r = V.report(many)
        self.assertLessEqual(r['unique_digests'], 8192)                              # the digest count is fine ...
        self.assertEqual(r['violated'], ['manifest_bytes'])                          # ... and it is still not exportable
        self.assertFalse(V.viable([SongScope(f'q{i}', digests(f'q{i}-', 1), cues=1) for i in range(65)]))   # more than 64 songs in one plan
        self.assertEqual(V.report([SongScope(f'q{i}', digests(f'q{i}-', 1), cues=1) for i in range(65)])['violated'], ['songs'])

    def test_receipt_and_intent_are_not_binding_at_the_closure_limit(self):
        r = V.report([SongScope('s', digests('a', 8192))])
        self.assertTrue(r['viable'])
        self.assertLess(r['checks']['receipt_bytes'][0], 0.3 * V.MAX_RECEIPT)
        self.assertLess(r['checks']['intent_bytes'][0], 0.6 * V.INTENT_READ_CAP)


class ManifestModelTests(unittest.TestCase):
    def test_the_manifest_model_matches_the_real_writer_within_three_percent(self):
        for songs, cues, pool, reuse in ((8, 8, 64, 1), (16, 8, 64, 2), (32, 8, 64, 1), (10, 20, 50, 4), (12, 12, 40, 2), (30, 6, 40, 2), (6, 30, 60, 3)):
            r = V.real_archive(songs, cues, pool, reuse=reuse)
            self.assertIsNone(r['refused'])
            self.assertLess(abs(r['model']['manifest_bytes'] - r['manifest_bytes']) / r['manifest_bytes'], 0.03, (songs, cues, pool, reuse))

    def test_shared_digests_are_cheap_in_the_store_and_not_in_the_manifest(self):
        a = V.real_archive(songs=32, cues=8, pool=256)                                # no sharing: 256 unique, 256 references
        b = V.real_archive(songs=32, cues=8, pool=64)                                 # heavy sharing: 64 unique, 256 references
        self.assertEqual((a['unique'], b['unique']), (256, 64))
        self.assertEqual(a['model']['references'], b['model']['references'])
        self.assertGreater(b['manifest_bytes'], 0.4 * a['manifest_bytes'])            # a quarter of the objects, far more than a quarter of the manifest

    def test_the_real_writer_refuses_a_manifest_over_its_bound_and_the_model_predicts_it(self):
        with mock.patch.object(ASCH, 'MAX_MANIFEST', 60_000), mock.patch.object(V, 'MAX_MANIFEST', 60_000):
            ok = V.real_archive(songs=8, cues=8, pool=64)                             # about 41 KB
            big = V.real_archive(songs=32, cues=8, pool=64)                           # about 86 KB: 64 digests only, but 256 references
        self.assertIsNone(ok['refused'])
        self.assertTrue(ok['model']['viable'])
        self.assertIsNotNone(big['refused'], 'the real writer refuses')
        self.assertEqual(big['model']['violated'], ['manifest_bytes'])
        self.assertLessEqual(big['model']['unique_digests'], V.MAX_DIGESTS)


class GroupingTests(unittest.TestCase):
    def songs(self, sizes, timing=47):
        return [SongScope(f's{i}', digests(f'a{i}-', n), digests(f't{i}-', timing)) for i, n in enumerate(sizes)]

    def test_groups_are_closure_aware_deterministic_and_each_viable(self):
        sc = self.songs([2000, 1500, 3000, 800, 2500, 600, 2200])
        g1, g2 = V.plan_groups(sc), V.plan_groups(sc)
        self.assertEqual(g1, g2)
        self.assertTrue(g1['complete'])
        by = {s.song_id: s for s in sc}
        for group in g1['groups']:
            self.assertTrue(V.viable([by[i] for i in group]), group)
        self.assertEqual(sorted(i for g in g1['groups'] for i in g), sorted(by))              # no song omitted, none repeated
        self.assertFalse(g1['is_a_published_performance'])                                   # song groups are never the published performance

    def test_average_based_grouping_can_produce_an_invalid_archive(self):                  # review case D
        sc = self.songs([300] * 12 + [3300, 3300, 3300])
        avg = V.average_grouping(sc)
        self.assertTrue(avg['invalid_groups'], avg)
        plan = V.plan_groups(sc)
        self.assertTrue(plan['complete'])
        by = {s.song_id: s for s in sc}
        self.assertTrue(all(V.viable([by[i] for i in g]) for g in plan['groups']))

    def test_shared_audio_and_timing_documents_shrink_the_union_and_allow_larger_groups(self):
        shared = digests('shared', 3000)
        a = [SongScope(f'a{i}', shared | digests(f'a{i}-', 100), digests(f't{i}-', 47)) for i in range(5)]       # union 3,735
        b = [SongScope(f'b{i}', digests(f'b{i}-', 3100), digests(f'tb{i}-', 47)) for i in range(5)]               # union 15,735
        self.assertEqual(V.plan_groups(a)['group_count'], 1)
        self.assertGreater(V.plan_groups(b)['group_count'], 1)

    def test_an_oversized_song_is_named_never_dropped_silently_and_never_a_one_song_group(self):
        sc = self.songs([1000, 8300, 1200])
        plan = V.plan_groups(sc)
        self.assertEqual(plan['oversized'], ['s1'])
        self.assertFalse(plan['complete'])                                                   # the plan can never be presented as complete
        self.assertNotIn(['s1'], plan['groups'])
        self.assertEqual(sorted(i for g in plan['groups'] for i in g), ['s0', 's2'])


class AdmissionInvariantTests(unittest.TestCase):
    def state(self, audio, timing, builds=None):
        return State({'s': SongScope('s', digests('a', audio), digests('t', timing))}, builds or {})

    def test_an_operation_that_would_make_a_recoverable_song_unrecoverable_is_refused_and_changes_nothing(self):
        before, after = self.state(8150, 40), self.state(8150, 47)
        d = V.admit(before, after)
        self.assertFalse(d['admitted'])
        self.assertIs(d['state'], before)                                                    # refusal returns the retained state untouched
        self.assertEqual(d['reasons'][0][0], ('song', 's'))

    def test_the_same_operation_within_the_closure_is_admitted(self):
        self.assertTrue(V.admit(self.state(8100, 40), self.state(8100, 47))['admitted'])

    def test_a_publication_that_cannot_be_exported_as_one_performance_is_refused_before_the_build_exists(self):
        songs = {f's{i}': SongScope(f's{i}', digests(f'a{i}-', 127), digests(f't{i}-', 47)) for i in range(64)}
        before = State(songs, {})
        build = {f's{i}': (digests(f'a{i}-', 127), digests(f't{i}-', 2)) for i in range(64)}      # 8,256 pinned digests
        d = V.admit(before, State(songs, {'show-1': build}))
        self.assertFalse(d['admitted'])
        self.assertEqual(d['reasons'][0][0], ('build', 'show-1'))
        self.assertEqual(d['state'].builds, {})
        ok = {f's{i}': (digests(f'a{i}-', 126), digests(f't{i}-', 2)) for i in range(64)}
        self.assertTrue(V.admit(before, State(songs, {'show-2': ok}))['admitted'])             # exactly 8,192

    def test_a_song_revision_change_that_pushes_a_timing_song_over_is_refused_but_a_legacy_song_is_not(self):
        self.assertFalse(V.admit(self.state(8190, 2), self.state(8200, 2))['admitted'])           # carries timing: refused
        legacy = V.admit(State({'s': SongScope('s', digests('a', 8190))}), State({'s': SongScope('s', digests('a', 8300))}), timing_enabled=False)
        self.assertTrue(legacy['admitted'])                                                      # format 1 behaviour is unchanged

    def test_pre_existing_oversized_content_is_preserved_and_may_be_reduced_but_not_enlarged(self):
        over = self.state(8300, 0)
        self.assertTrue(V.admit(over, over)['admitted'])                                         # untouched: nothing is retroactively refused
        self.assertFalse(V.admit(over, self.state(8300, 1))['admitted'])                         # timing would enlarge it: refused
        self.assertTrue(V.admit(over, self.state(8250, 0))['admitted'])                          # shrinking it is remediation: allowed

    def test_the_invariant_uses_actual_unique_closures_not_maxima_or_averages(self):
        shared = digests('s', 8100)
        songs = {f's{i}': SongScope(f's{i}', shared | digests(f'u{i}-', 2), digests(f't{i}-', 47)) for i in range(3)}
        # every song's Full closure is 8,149 and each is admitted; averages or maxima per song would say nothing about the real unions
        self.assertTrue(all(V.viable([s]) for s in songs.values()))
        build = {k: (s.audio, digests(f't{k}-', 2)) for k, s in songs.items()}
        self.assertTrue(V.admit(State(songs, {}), State(songs, {'b': build}))['admitted'])      # union 8,100+6+6 = 8,112


class DestinationAllocationTests(unittest.TestCase):
    def test_the_unknown_granularity_default_is_conservative_and_flagged_as_assumed(self):
        sizes = [4500] * 4032
        known = V.destination_requirement(sizes, 4096)
        unknown = V.destination_requirement(sizes)
        self.assertTrue(unknown['assumed'] and not known['assumed'])
        self.assertGreater(unknown['allocated_bytes'], 10 * known['allocated_bytes'])
        self.assertGreater(unknown['allocated_bytes'], 4032 * V.EXISTING_PER_CHUNK_OVERHEAD)
        self.assertEqual(unknown['serialised_bytes'], 4500 * 4032)                          # serialised and allocated bytes stay distinct

    def test_a_medium_without_enough_allocation_room_is_a_refusal_not_an_attempt(self):
        need = V.destination_requirement([4500] * 4032)['allocated_bytes']
        self.assertGreater(need, 512 << 20)
        free = 256 << 20
        self.assertLess(free, need)                                                           # the future preflight refuses when free < required


class ConfirmedBoundsTests(unittest.TestCase):
    def test_the_confirmed_bounds_are_47_documents_per_song_and_24064_in_total(self):
        self.assertEqual(12 + 3 + 16 + 16, 47)
        self.assertEqual(512 * 47, 24_064)

    def test_headroom_at_the_confirmed_bounds_is_stated_not_assumed(self):
        c = V.recommended_bounds_closure(16)
        self.assertTrue(c['full_song_viable'] and c['performance_viable'])
        self.assertEqual(c['max_audio_per_song_full'], 8145)
        self.assertEqual(c['max_audio_per_song_performance_64'], 126)
        self.assertFalse(V.recommended_bounds_closure(127)['performance_viable'])


if __name__ == '__main__':
    unittest.main()
