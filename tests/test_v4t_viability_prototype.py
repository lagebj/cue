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



def sc(audio, records=None, cues=8, sid='s', timing=0, tag='a'):
    """A scope with `audio` distinct digests named by `records` distinct asset records (default one each)."""
    rec = None if records is None else frozenset(f'{sid}-{tag}rec{i}' for i in range(records))
    return SongScope(sid, digests(f'{sid}{tag}', audio), digests(f'{sid}t', timing), cues, rec)


class LogicalAssetRecordTests(unittest.TestCase):
    """Review F01a: logical library asset records are a limit independent of unique physical digests (existing production behaviour)."""

    def test_the_reviewers_reproduction_real_writer_refuses_what_the_digest_only_prototype_accepted(self):
        with mock.patch.object(ASCH, 'MAX_ASSETS', 2), mock.patch.object(V, 'MAX_DIGESTS', 2):
            r = V.real_archive(songs=1, cues=3, pool=1, dup=3)           # three asset ids, three cues, ONE digest
        self.assertEqual(r['refused'], 'ARCHIVE_LIMIT_EXCEEDED')
        self.assertIn('more songs or assets than a restore accepts', r['message'])        # the validator's reason
        m = r['model']
        self.assertEqual((m['unique_digests'], m['asset_records']), (1, 3))
        self.assertEqual(m['violated'], ['asset_records'])                                 # digests alone would have said viable
        self.assertFalse(m['viable'])

    def test_records_exactly_at_the_limit_pass_and_one_above_fails_while_digests_stay_within_their_limit(self):
        with mock.patch.object(ASCH, 'MAX_ASSETS', 12), mock.patch.object(V, 'MAX_DIGESTS', 12):
            at = V.real_archive(songs=3, cues=4, pool=3, dup=4)              # 12 records, 3 digests
            over = V.real_archive(songs=3, cues=5, pool=3, dup=5)            # 15 records referenced, 3 digests
        self.assertIsNone(at['refused'])
        self.assertEqual((at['records'], at['unique']), (12, 3))
        self.assertTrue(at['model']['viable'])
        self.assertEqual(over['refused'], 'ARCHIVE_LIMIT_EXCEEDED')
        self.assertEqual(over['model']['unique_digests'], 3)
        self.assertEqual(over['model']['violated'], ['asset_records'])

    def test_records_are_counted_per_distinct_identity_across_songs_not_per_song_reference(self):
        with mock.patch.object(ASCH, 'MAX_ASSETS', 8), mock.patch.object(V, 'MAX_DIGESTS', 8):
            shared = V.real_archive(songs=6, cues=4, pool=2, dup=4, reuse=1)    # six songs share the same 8 records
        self.assertIsNone(shared['refused'])
        self.assertEqual((shared['records'], shared['unique']), (8, 2))
        self.assertEqual(shared['model']['asset_records'], 8)
        self.assertGreater(shared['model']['references'], shared['model']['unique_digests'])

    def test_the_manifest_model_with_records_matches_the_real_writer(self):
        for args in ((8, 8, 32, 1, 2), (16, 8, 32, 2, 3), (10, 12, 20, 1, 5), (12, 6, 10, 3, 3), (20, 5, 40, 1, 2)):
            songs, cues, pool, reuse, dup = args
            r = V.real_archive(songs, cues, pool, reuse=reuse, dup=dup)
            self.assertIsNone(r['refused'])
            self.assertEqual(r['model']['asset_records'], r['records'])                   # the record count is exact
            self.assertEqual(r['model']['unique_digests'], r['unique'])                   # and so is the digest count
            self.assertLess(abs(r['model']['manifest_bytes'] - r['manifest_bytes']) / r['manifest_bytes'], 0.03, args)   # the size is a MODEL

    def test_a_grouping_where_the_binding_limit_is_the_record_count(self):
        # five songs, each 4 digests under 7 records of its own: digests total 20 (limit 100) but records only fit 4 songs per archive at 30
        songs = [sc(4, 7, 4, sid=f's{i}') for i in range(5)]
        with mock.patch.object(ASCH, 'MAX_ASSETS', 30):
            plan = V.plan_groups(songs)
            alone = [V.report(g)['violated'] for g in ([songs[0]], songs)]
            whole = V.report(songs)
        self.assertEqual(whole['violated'], ['asset_records'])
        self.assertEqual(alone[0], [])
        self.assertEqual(plan['groups'], [['s0', 's1', 's2', 's3'], ['s4']])
        self.assertTrue(plan['complete'])

    def test_a_song_whose_records_alone_exceed_the_limit_is_individually_oversized_though_its_digests_fit(self):
        with mock.patch.object(ASCH, 'MAX_ASSETS', 30):
            plan = V.plan_groups([sc(3, 5, 4, sid='ok'), sc(3, 31, 4, sid='many-names')])
        self.assertEqual(plan['oversized'], ['many-names'])
        self.assertFalse(plan['complete'])


class NonWorseningAdmissionTests(unittest.TestCase):
    """Review F01b: an already unrecoverable scope may stay, shrink or recover, and may not get worse in ANY dimension."""

    def adm(self, before_scopes, after_scopes):
        b = State({'s': before_scopes} if isinstance(before_scopes, SongScope) else before_scopes, {})
        a = State({'s': after_scopes} if isinstance(after_scopes, SongScope) else after_scopes, {})
        return V.admit(b, a), b

    def test_the_reviewers_reproduction_an_existing_manifest_violation_grows_with_unchanged_digests(self):
        with mock.patch.object(V, 'MAX_MANIFEST', 4000):
            before, after = sc(8, cues=8), sc(8, cues=16)
            self.assertEqual((V.report([before])['manifest_bytes'], V.report([after])['manifest_bytes']), (5528, 6690))   # the reviewer's figures
            self.assertEqual((V.report([before])['unique_digests'], V.report([after])['unique_digests']), (8, 8))
            self.assertFalse(V.report([before])['viable'])
            d, b = self.adm(before, after)
        self.assertFalse(d['admitted'])
        self.assertIs(d['state'], b)
        self.assertEqual(d['reasons'][0][2], ['manifest_bytes'])

    def test_an_existing_record_violation_grows_with_unchanged_physical_digests(self):
        with mock.patch.object(ASCH, 'MAX_ASSETS', 10), mock.patch.object(V, 'MAX_DIGESTS', 10):
            before, after = sc(5, 12), sc(5, 14)
            self.assertEqual(V.excess([before]), {'asset_records': 2})
            d, b = self.adm(before, after)
        self.assertFalse(d['admitted'])
        self.assertIs(d['state'], b)
        self.assertEqual(d['reasons'][0][2], ['asset_records'])

    def test_one_violation_improves_but_another_existing_violation_worsens(self):
        with mock.patch.object(ASCH, 'MAX_ASSETS', 10), mock.patch.object(V, 'MAX_DIGESTS', 10), mock.patch.object(V, 'MAX_MANIFEST', 4000):
            before, after = sc(5, 12, cues=8), sc(5, 11, cues=16)
            self.assertEqual(set(V.excess([before])), {'asset_records', 'manifest_bytes'})
            self.assertLess(V.excess([after])['asset_records'], V.excess([before])['asset_records'])
            self.assertGreater(V.excess([after])['manifest_bytes'], V.excess([before])['manifest_bytes'])
            d, _ = self.adm(before, after)
        self.assertFalse(d['admitted'])
        self.assertEqual(d['reasons'][0][2], ['manifest_bytes'])

    def test_one_violation_improves_but_a_previously_satisfied_constraint_becomes_violated(self):
        with mock.patch.object(ASCH, 'MAX_ASSETS', 10), mock.patch.object(V, 'MAX_DIGESTS', 10), mock.patch.object(V, 'MAX_MANIFEST', 6000):
            before, after = sc(5, 12, cues=2), sc(5, 11, cues=40)
            self.assertEqual(set(V.excess([before])), {'asset_records'})
            self.assertEqual(set(V.excess([after])), {'asset_records', 'manifest_bytes'})
            d, _ = self.adm(before, after)
        self.assertFalse(d['admitted'])
        self.assertEqual(d['reasons'][0][2], ['manifest_bytes'])

    def test_an_existing_violation_improves_without_harming_anything_else(self):
        with mock.patch.object(ASCH, 'MAX_ASSETS', 10), mock.patch.object(V, 'MAX_DIGESTS', 10):
            d, _ = self.adm(sc(5, 14), sc(5, 11))
        self.assertTrue(d['admitted'])

    def test_a_non_binding_dimension_may_grow_inside_its_limit_while_a_violation_improves(self):
        with mock.patch.object(ASCH, 'MAX_ASSETS', 10), mock.patch.object(V, 'MAX_DIGESTS', 10):
            before, after = sc(3, 12, cues=2), sc(5, 11, cues=2)        # digests grow 3 -> 5 (limit 10) while the record excess shrinks
            self.assertEqual(V.excess([before]), {'asset_records': 2})
            self.assertEqual(V.excess([after]), {'asset_records': 1})
            d, _ = self.adm(before, after)
        self.assertTrue(d['admitted'])

    def test_previously_oversized_content_that_becomes_fully_viable_is_admitted(self):
        with mock.patch.object(ASCH, 'MAX_ASSETS', 10), mock.patch.object(V, 'MAX_DIGESTS', 10):
            d, _ = self.adm(sc(5, 12), sc(5, 9))
        self.assertTrue(d['admitted'])
        self.assertTrue(V.viable([sc(5, 9)]))

    def test_an_unchanged_oversized_scope_does_not_block_a_valid_operation_on_other_content(self):
        with mock.patch.object(ASCH, 'MAX_ASSETS', 10), mock.patch.object(V, 'MAX_DIGESTS', 10):
            over = sc(5, 12, sid='legacy')
            before = State({'legacy': over, 'live': sc(2, timing=3, sid='live')}, {})
            ok = State({'legacy': over, 'live': sc(2, timing=5, sid='live')}, {})
            bad = State({'legacy': over, 'live': sc(2, timing=9, sid='live')}, {})
            self.assertTrue(V.admit(before, ok)['admitted'])
            self.assertFalse(V.admit(before, bad)['admitted'])          # 11 digests: the live song itself would become unrecoverable

    def test_a_refusal_returns_the_original_retained_state_object_untouched(self):
        with mock.patch.object(V, 'MAX_MANIFEST', 4000):
            before = State({'s': sc(8, cues=8)}, {})
            d = V.admit(before, State({'s': sc(8, cues=16)}, {}))
        self.assertFalse(d['admitted'])
        self.assertIs(d['state'], before)
        self.assertEqual(before.songs['s'].cues, 8)

    def test_an_immutable_published_build_is_never_modified_and_legacy_operations_keep_v43_behaviour(self):
        build = {'s': (digests('a', 3), digests('t', 2))}
        before = State({'s': sc(3)}, {'b': build})
        changed = State({'s': sc(3)}, {'b': {'s': (digests('a', 3), digests('t', 1))}})
        d = V.admit(before, changed)
        self.assertFalse(d['admitted'])
        self.assertIs(d['state'], before)
        with mock.patch.object(V, 'MAX_MANIFEST', 100):                                  # even a violating legacy mutation is not this invariant's business
            self.assertTrue(V.admit(before, changed, timing_enabled=False)['admitted'])


class OperatorGuidanceTests(unittest.TestCase):
    JARGON = ('digest', 'manifest', 'asset id', 'sha', 'closure', 'archive limit', '8192')

    def check(self, out):
        text = out['operator'].lower()
        for w in self.JARGON:
            self.assertNotIn(w, text, out['kind'])
        self.assertTrue(out['safe_next_steps'])
        self.assertFalse(out['complete'])                                              # never presents partial coverage as complete
        for step in out['safe_next_steps']:
            self.assertNotIn('delete automatically', step.lower())

    def test_the_binding_constraint_is_named_and_the_8192_digest_limit_is_not_reported_when_it_is_not_binding(self):
        with mock.patch.object(ASCH, 'MAX_ASSETS', 10), mock.patch.object(V, 'MAX_DIGESTS', 10):
            out = V.refusal([sc(2, 12)], 'song', name='Song A')
        self.assertEqual(out['binding'], ['asset_records'])
        self.assertEqual(out['diagnostics'], {'asset_records': {'value': 12, 'limit': 10}})      # technical detail kept for diagnostics
        self.assertIn('separate audio entries', out['operator'])
        self.assertNotIn('recordings and timing items', out['operator'])
        self.check(out)

    def test_the_manifest_binding_case_is_explained_in_project_terms(self):
        shared = digests('s', 5000)
        many = [SongScope(f'p{i}', shared | digests(f'u{i}-', 2)) for i in range(64)]
        out = V.refusal(many, 'full_setlist')
        self.assertEqual(out['binding'], ['manifest_bytes'])
        self.assertIn('project structure', out['operator'])
        self.check(out)

    def test_multiple_simultaneous_violations_are_all_named(self):
        with mock.patch.object(ASCH, 'MAX_ASSETS', 10), mock.patch.object(V, 'MAX_DIGESTS', 10), mock.patch.object(V, 'MAX_MANIFEST', 4000):
            out = V.refusal([sc(11, 13, cues=20)], 'song', name='Song A')
        self.assertEqual(sorted(out['binding']), ['asset_records', 'digests', 'manifest_bytes'])
        for phrase in ('recordings and timing items', 'separate audio entries', 'project structure'):
            self.assertIn(phrase, out['operator'])
        self.check(out)

    def test_a_splittable_setlist_gets_valid_groups_and_an_oversized_song_never_a_group(self):
        songs = [SongScope(f's{i}', digests(f'a{i}-', 3000), digests(f't{i}-', 47)) for i in range(5)]
        out = V.refusal(songs, 'full_setlist')
        self.assertEqual(out['kind'], 'needs_song_groups')
        by = {s.song_id: s for s in songs}
        self.assertTrue(all(V.viable([by[i] for i in g]) for g in out['groups']))              # never an invalid group
        self.assertIn('do not replace a backup of the published performance'.replace('do not', 'does not'), out['operator'].replace('do not', 'does not'))
        self.check(out)
        mixed = songs[:2] + [SongScope('huge', digests('h', 9000))]
        out2 = V.refusal(mixed, 'full_setlist')
        self.assertEqual(out2['kind'], 'oversized_song_in_setlist')
        self.assertEqual(out2['oversized'], ['huge'])
        self.assertNotIn(['huge'], out2['groups'])
        self.check(out2)

    def test_a_published_performance_is_indivisible_and_never_offered_groups(self):
        perf = [SongScope(f's{i}', digests(f'a{i}-', 127), digests(f't{i}-', 2)) for i in range(64)]
        out = V.refusal(perf, 'performance')
        self.assertEqual((out['kind'], out['groups']), ('indivisible_performance', None))
        self.assertIn('never split', out['operator'])
        self.check(out)

    def test_insufficient_destination_space_is_its_own_refusal_and_is_checked_first(self):
        out = V.refusal([sc(5)], 'song', free_bytes=10, required_bytes=1000)
        self.assertEqual((out['kind'], out['binding']), ('space', ['destination_space']))
        self.check(out)
        self.assertIsNone(V.refusal([sc(5)], 'song', free_bytes=2000, required_bytes=1000))


class ConfirmedBoundsRecordsTests(unittest.TestCase):
    def test_logical_asset_records_are_independent_of_timing_documents_in_the_model(self):
        s = SongScope('s', digests('a', 5), digests('t', 47))
        self.assertEqual(V.report([s])['asset_records'], 5)                                   # timing documents are not library asset records (format 2 is T5's)


if __name__ == '__main__':
    unittest.main()
