"""V4T T6: the management-facing presentation of backup plans (`cue.backup.presentation`): stable constraint codes, the binding constraint, what can
resolve it, and whether capacity facts are measured, reported or assumed. Pure presentation unit tests on the accepted limits (including the exact
8192/8193 closure boundary) plus real plans of the production service over a real temporary store and a SIMULATED medium. No hardware evidence."""
import unittest
from unittest import mock

from cue.archive import viability as VB
from cue.backup import presentation as P
from cue.backup import service as S
from tests.timingarchiverig import ArchRig

BIG = 1 << 40


def measure(**kw):
    base = dict(digests=1, assets=1, songs=1, manifest=1, evidence=1, intent=1, chunks=1, chunk_size=1, asset_bytes=1, payload_bytes=1, gains=0,
                required_capabilities=0, reserved_bytes=0, creative_bytes=0)
    base.update(kw)
    return VB.Measure(**base)


def plan_with(violations=(), refusals=(), profile='full', scope='songs', free=BIG, need=1000, executable=None, lost=()):
    return {'profile': profile, 'scope': scope, 'refusals': list(refusals), 'structural_violations': list(violations),
            'required_bytes': need, 'target': {'free_bytes': free}, 'recoverability': {'complete_backup': not lost, 'not_recoverable': list(lost)},
            'executable': (not violations and not refusals) if executable is None else executable, 'preserves': 'playback and editable material'}


class ExactBoundaries(unittest.TestCase):
    def test_the_closure_boundary_8192_is_viable_and_8193_names_the_dimension(self):
        limit = VB.LIMITS['digests']
        self.assertEqual(limit, 8192)
        self.assertEqual(measure(digests=limit).violations(), ())
        v = measure(digests=limit + 1).violations()
        self.assertEqual(v, ('digests',))
        c = P.plan_presentation(plan_with(violations=v), free_basis='measured', allocation=None, song_count=1)['constraints']
        self.assertEqual([x['code'] for x in c], ['ARCHIVE_LIMIT_DIGESTS'])
        self.assertIn('too many separate recordings and timing records', c[0]['message'])

    def test_several_simultaneous_constraints_are_all_reported_with_one_binding(self):
        v = measure(digests=8193, chunks=VB.LIMITS['chunks'] + 1, songs=65).violations(64)
        pl = plan_with(violations=v, refusals=['BACKUP_NOT_VIABLE', 'TARGET_INSUFFICIENT'], free=10, need=500)
        r = P.plan_presentation(pl, free_basis='reported', allocation={'unit_bytes': 4096, 'basis': 'assumed'}, song_count=1)
        codes = [c['code'] for c in r['constraints']]
        self.assertTrue({'ARCHIVE_LIMIT_DIGESTS', 'ARCHIVE_LIMIT_SONGS', 'ARCHIVE_LIMIT_CHUNKS', P.DESTINATION_TOO_SMALL} <= set(codes), codes)
        self.assertEqual(r['binding']['kind'], 'archive_limit')                              # another USB device cannot cure it
        self.assertNotIn(P.OTHER_USB, r['binding']['resolvable_by'])
        self.assertEqual((r['binding']['resolvable_by'], r['resolvable_by']), ([P.REDUCE_SONG_CONTENT], [P.REDUCE_SONG_CONTENT]))   # one song: not fewer songs either
        short = next(c for c in r['constraints'] if c['code'] == P.DESTINATION_TOO_SMALL)
        self.assertEqual((short['required_bytes'], short['free_bytes'], short['shortfall_bytes']), (500, 10, 490))
        self.assertEqual(r['classification'], P.OVERSIZED_INDIVIDUAL_SONG)
        self.assertTrue(r['nothing_written'])
        self.assertEqual(r['summary'], P.NOTHING_WRITTEN)

    def test_a_destination_only_shortfall_is_cured_by_a_smaller_selection_or_another_usb_device(self):
        r = P.plan_presentation(plan_with(refusals=['TARGET_INSUFFICIENT'], free=10, need=500), free_basis='measured', allocation=None, song_count=3)
        self.assertEqual(r['binding']['code'], P.DESTINATION_TOO_SMALL)
        self.assertEqual(set(r['resolvable_by']), {P.FEWER_SONGS, P.OTHER_USB})

    def test_unknown_free_space_is_never_assumed_to_be_enough(self):
        r = P.plan_presentation(plan_with(refusals=['TARGET_INSUFFICIENT'], free=None), free_basis='unknown', allocation=None, song_count=2)
        self.assertEqual(r['binding']['code'], P.DESTINATION_SPACE_UNKNOWN)
        self.assertEqual(r['capacity']['free_space_basis'], 'unknown')

    def test_capacity_facts_say_whether_they_are_reported_measured_or_assumed(self):
        a = P.plan_presentation(plan_with(), free_basis='reported', allocation={'unit_bytes': 32768, 'basis': 'reported'}, song_count=1)['capacity']
        b = P.plan_presentation(plan_with(), free_basis='measured', allocation={'unit_bytes': 131072, 'basis': 'assumed'}, song_count=1)['capacity']
        self.assertEqual((a['allocation_basis'], a['free_space_basis'], a['conservative']), ('reported', 'reported', False))
        self.assertEqual((b['allocation_basis'], b['free_space_basis'], b['conservative']), ('assumed', 'measured', True))

    def test_every_archive_dimension_has_a_stable_code_and_a_description(self):
        for dim in VB.DIMENSIONS:
            c = P._violation(dim)
            self.assertEqual(c['code'], 'ARCHIVE_LIMIT_' + dim.upper())
            self.assertTrue(c['message'] and c['message'] != P._DIMENSION['not_evaluable'], dim)

    def test_a_published_performance_is_indivisible_and_never_offered_a_smaller_selection(self):
        r = P.plan_presentation(plan_with(violations=('digests',), refusals=['BACKUP_NOT_VIABLE'], profile='performance', scope='setlist'),
                                free_basis='measured', allocation=None, song_count=5)
        self.assertEqual(r['classification'], P.INDIVISIBLE_PUBLISHED_PERFORMANCE)
        self.assertEqual(r['resolvable_by'], [])
        self.assertTrue(all(c['resolvable_by'] == [] for c in r['constraints']))
        self.assertIn(P.PERFORMANCE_SPLIT_REFUSED, [c['code'] for c in r['constraints']])
        self.assertTrue(r['is_performance_backup'])

    def test_the_unrepresentable_performance_refusal_is_presented_without_inventing_a_plan(self):
        r = P.refusal(P.SEMANTICS_UNREPRESENTABLE, 'detail')
        self.assertEqual((r['classification'], r['binding']['code'], r['resolvable_by']), (P.INDIVISIBLE_PUBLISHED_PERFORMANCE,
                                                                                         P.SEMANTICS_UNREPRESENTABLE, []))
        self.assertTrue(r['nothing_written'])

    def test_unrecoverable_songs_are_named_and_never_called_a_complete_backup(self):
        r = P.plan_presentation(plan_with(lost=['alpha']), free_basis='measured', allocation=None, song_count=1)
        c = next(x for x in r['constraints'] if x['code'] == P.NOT_RECOVERABLE)
        self.assertEqual(c['songs'], ['alpha'])
        self.assertEqual(c['resolvable_by'], [])


class GroupedPresentation(unittest.TestCase):
    def test_independent_groups_an_oversized_song_and_the_performance_note(self):
        plan = {'groups': [{'songs': ['b', 'c'], 'required_bytes': 100, 'fits_medium': True, 'recoverability': {'complete_backup': True, 'not_recoverable': []}},
                           {'songs': ['d'], 'required_bytes': 900, 'fits_medium': False, 'recoverability': {'complete_backup': True, 'not_recoverable': []}}],
                'oversized': [{'song': 'a', 'violations': ['digests', 'chunks']}], 'complete': False, 'free_bytes': 500,
                'allocation': {'unit_bytes': 4096, 'basis': 'assumed'}}
        r = P.groups_presentation(plan, free_basis='measured')
        self.assertEqual(r['classification'], P.SPLITTABLE_FULL_SETLIST)
        self.assertEqual([g['complete_on_its_own'] for g in r['groups']], [True, False])
        self.assertTrue(all(g['independent'] for g in r['groups']))
        self.assertEqual(r['groups'][1]['binding']['code'], P.DESTINATION_TOO_SMALL)
        self.assertEqual(r['groups'][1]['binding']['shortfall_bytes'], 400)
        o = r['oversized_songs'][0]
        self.assertEqual((o['song'], o['in_any_group'], o['classification']), ('a', False, P.OVERSIZED_INDIVIDUAL_SONG))
        self.assertEqual([c['code'] for c in o['constraints']], ['ARCHIVE_LIMIT_DIGESTS', 'ARCHIVE_LIMIT_CHUNKS'])
        self.assertTrue(all(c['resolvable_by'] == [P.REDUCE_SONG_CONTENT] for c in o['constraints']))
        self.assertFalse(r['complete'])
        self.assertFalse(r['is_performance_backup'])
        self.assertIn('not a backup of the published performance', r['performance_note'])
        self.assertTrue(r['capacity']['conservative'])

    def test_a_complete_grouping_is_still_not_a_performance_backup(self):
        plan = {'groups': [{'songs': ['a'], 'required_bytes': 1, 'fits_medium': True, 'recoverability': {'complete_backup': True}}],
                'oversized': [], 'complete': True, 'free_bytes': 500, 'allocation': None}
        r = P.groups_presentation(plan, free_basis='reported')
        self.assertTrue(r['complete'])
        self.assertFalse(r['is_performance_backup'])
        self.assertIsNone(r['summary'])


class ProductionPlans(unittest.TestCase):
    def setUp(self):
        self.a = ArchRig()
        self.addCleanup(self.a.cleanup)
        self.t, self.l = self.a.t, self.a.life
        self.t.observe(1)
        self.rec = self.t.approved('alpha', 0)
        self.pinned = self.t.publish(self.t.pin(self.rec))

    def plan(self, profile='full', **sel):
        return self.l.service.plan_backup(profile, self.l.media_id, **(sel or {'entity_ids': ['alpha', 'beta']}))

    def nothing_written(self):
        self.assertEqual(self.l.archives(), [])
        self.assertEqual(self.l.r.store.snapshot().receipts, ())

    def test_an_executable_plan_has_no_constraints_and_says_where_its_capacity_facts_come_from(self):
        self.l.system.mutate('sdb', allocation_unit=32 << 10, free_bytes=BIG)
        p = self.plan()
        pr = p['presentation']
        self.assertEqual((pr['executable'], pr['constraints'], pr['binding'], pr['nothing_written']), (True, [], None, False))
        self.assertEqual((pr['capacity']['allocation_basis'], pr['capacity']['free_space_basis']), ('reported', 'reported'))
        self.assertFalse(pr['is_performance_backup'])

    def test_an_insufficient_destination_reports_the_exact_shortfall_and_writes_nothing(self):
        self.l.system.mutate('sdb', allocation_unit=128 << 10, free_bytes=BIG)
        need = self.plan()['required_bytes']
        self.l.system.mutate('sdb', allocation_unit=128 << 10, free_bytes=need - 1)
        p = self.plan()
        pr = p['presentation']
        self.assertEqual(pr['binding']['code'], P.DESTINATION_TOO_SMALL)
        self.assertEqual(pr['binding']['shortfall_bytes'], 1)
        self.assertEqual(pr['resolvable_by'], sorted({P.FEWER_SONGS, P.OTHER_USB}))
        self.assertEqual(pr['classification'], P.ORDINARY)
        self.nothing_written()

    def test_an_assumed_allocation_is_visible_as_conservative(self):
        self.l.system.mutate('sdb', allocation_unit=None, free_bytes=BIG)
        with mock.patch('cue.backup.service.os.statvfs', side_effect=OSError):
            pr = self.plan()['presentation']
        self.assertEqual((pr['capacity']['allocation_basis'], pr['capacity']['conservative']), ('assumed', True))

    def test_a_song_over_an_archive_limit_is_oversized_and_another_stick_does_not_help(self):
        with mock.patch.dict(VB.LIMITS, {'chunks': 1}):
            p = self.plan(entity_ids=['alpha'])
        pr = p['presentation']
        self.assertEqual(pr['classification'], P.OVERSIZED_INDIVIDUAL_SONG)
        self.assertEqual(pr['binding']['code'], 'ARCHIVE_LIMIT_CHUNKS')
        self.assertNotIn(P.OTHER_USB, pr['resolvable_by'])
        self.assertFalse(p['executable'])
        self.nothing_written()

    def test_a_full_setlist_over_a_limit_is_explained_with_its_independent_groups(self):
        with mock.patch.object(S, 'MAX_SONGS_PER_EXPORT', 1):
            p = self.plan('full', setlist_id='both')
        self.assertIn('BACKUP_NOT_VIABLE', p['refusals'])
        g = p['grouped']['presentation']
        self.assertEqual(g['classification'], P.SPLITTABLE_FULL_SETLIST)
        self.assertEqual([x['songs'] for x in g['groups']], [['alpha'], ['beta']])
        self.assertTrue(all(x['complete_on_its_own'] for x in g['groups']))
        self.assertTrue(g['complete'])
        self.assertFalse(g['is_performance_backup'])
        self.assertFalse(p['grouped']['splits_published_performance'])
        self.nothing_written()

    def test_an_oversized_song_in_a_setlist_is_in_no_group(self):
        real = VB.measure_source

        class Big:
            def violations(self, songs_limit=64):
                return ('digests',)
        with mock.patch.object(VB, 'measure_source', lambda src, **kw: Big() if 'alpha' in {x.song_id for x in src.songs} else real(src, **kw)):
            g = self.l.service.plan_backup_groups(self.l.media_id, 'both')
        pr = g['presentation']
        self.assertEqual([x['song'] for x in pr['oversized_songs']], ['alpha'])
        self.assertEqual([x['songs'] for x in pr['groups']], [['beta']])
        self.assertEqual(pr['oversized_songs'][0]['binding']['code'], 'ARCHIVE_LIMIT_DIGESTS')
        self.assertFalse(pr['complete'])
        self.nothing_written()

    def test_a_published_performance_plan_is_never_split_and_names_itself_a_performance_backup(self):
        p = self.l.service.plan_backup('performance', self.l.media_id, setlist_id='both', build_id=self.pinned)
        pr = p['presentation']
        self.assertEqual(pr['classification'], P.INDIVISIBLE_PUBLISHED_PERFORMANCE)
        self.assertTrue(pr['is_performance_backup'])
        self.assertNotIn('grouped', p)
        with mock.patch.dict(VB.LIMITS, {'chunks': 1}):
            q = self.l.service.plan_backup('performance', self.l.media_id, setlist_id='both', build_id=self.pinned)
        self.assertNotIn('grouped', q)
        self.assertEqual(q['presentation']['resolvable_by'], [])
        self.assertFalse(q['executable'])

    def test_a_legacy_receipt_without_timing_gives_no_timing_coverage_in_the_retention_view(self):
        from cue.store import view as V
        b = ArchRig()
        self.addCleanup(b.cleanup)
        b.export('full', entity_ids=['alpha'])                                                  # taken before any timing knowledge
        b.t.observe(1, song='alpha')
        row = V.library_view(b.t.store.snapshot())['timing']['songs'][0]
        self.assertFalse(row['backup']['covers_editing'])
        self.assertNotEqual(row['backup']['state'], 'full')

    def test_a_partial_receipt_is_never_combined_into_a_complete_claim(self):
        from cue.store import view as V
        self.a.export('performance', entity_ids=['alpha'])                                       # playback only
        row = V.library_view(self.t.store.snapshot())['timing']['songs'][0]
        self.assertNotEqual(row['backup']['state'], 'full')
        self.assertFalse(row['backup']['covers_editing'])
        self.a.export('full', entity_ids=['beta'])                                               # another song: proves nothing about alpha
        row = V.library_view(self.t.store.snapshot())['timing']['songs'][0]
        self.assertNotEqual(row['backup']['state'], 'full')


if __name__ == '__main__':
    unittest.main()
