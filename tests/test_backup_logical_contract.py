"""PR 40 F08: the logical management contract for everything the T5 handover assigned to T6 (stable codes and fields; no Android presentation, no new
policy). Real plans of the production service over a real temporary store and a SIMULATED medium. No hardware."""
import unittest
from unittest import mock

from cue.backup import presentation as P
from cue.store import view as V
from tests.timingarchiverig import ArchRig


class Contract(unittest.TestCase):
    def setUp(self):
        self.a = ArchRig()
        self.addCleanup(self.a.cleanup)
        self.t = self.a.t
        self.t.observe(1, song='alpha')
        self.rec = self.t.approved('alpha', 0)
        self.t.add_candidate(5, song='alpha', based_on=self.rec.revision_id, based_digest=self.rec.revision_digest)

    def test_a_full_restore_plan_states_the_kind_of_recovery_and_carries_no_hidden_policy(self):
        name, _ = self.a.export('full', entity_ids=['alpha', 'beta'])
        pr = self.a.plan(self.a.dest(), name)['presentation']
        self.assertEqual(pr['recovery']['kind'], 'full_song_recovery')
        self.assertTrue(pr['recovery']['restores_editable_material'] and not pr['recovery']['restores_published_performance'])
        self.assertTrue(pr['recovery']['carries_timing_records'])
        self.assertEqual([r['outcome'] for r in pr['songs']], ['restored', 'restored'])
        self.assertFalse(pr['enables_timing'] or pr['approves_anything'] or pr['starts_audio'])
        self.assertTrue(pr['nothing_changed_by_planning'])

    def test_a_performance_restore_plan_is_not_a_full_recovery(self):
        bid = self.t.publish(self.t.pin(self.rec))
        name, _ = self.a.export('performance', setlist_id='both', build_id=bid)
        pr = self.a.plan(self.a.dest(), name)['presentation']
        self.assertEqual(pr['recovery']['kind'], 'performance_recovery')
        self.assertFalse(pr['recovery']['restores_editable_material'])
        self.assertTrue(pr['recovery']['restores_published_performance'])

    def test_a_format_2_archive_without_timing_records_is_distinguished_from_one_with_them(self):
        bid = self.t.publish(self.t.pin(self.rec))
        pname, _ = self.a.export('performance', setlist_id='both', build_id=bid)
        pr = self.a.plan(self.a.dest(), pname)['presentation']
        self.assertEqual(pr['recovery']['format'], 2)
        self.assertTrue(pr['recovery']['carries_timing_records'])               # pins are timing records of the performance only
        fname, _ = self.a.export('full', entity_ids=['beta'])                       # a song with no timing knowledge: a format 1 archive
        pf = self.a.plan(self.a.dest(), fname)['presentation']
        self.assertEqual((pf['recovery']['format'], pf['recovery']['carries_timing_records']), (1, False))

    def test_a_refused_destination_names_the_per_song_reason_and_the_reduced_selection(self):
        name, _ = self.a.export('full', entity_ids=['alpha', 'beta'])
        pr = self.a.plan(self.a.dest(enable=False), name)['presentation']
        rows = {r['song']: r for r in pr['songs']}
        self.assertEqual(rows['alpha']['outcome'], 'not_restored')
        self.assertEqual(rows['alpha']['refusal']['code'], 'TIMING_NOT_ENABLED')
        self.assertEqual(rows['alpha']['refusal']['kind'], 'destination')
        self.assertEqual(rows['beta']['outcome'], 'restored')
        self.assertIsNone(rows['beta']['refusal'])

    def test_a_restore_that_renumbers_says_the_numbering_is_local_and_not_exact(self):
        r2 = self.t.approved('alpha', 1)
        bid = self.t.publish(self.t.pin(r2))
        pname, _ = self.a.export('performance', setlist_id='both', build_id=bid)
        pr = self.a.plan(self.a.dest(), pname)['presentation']
        alpha = next(r for r in pr['songs'] if r['song'] == 'alpha')
        self.assertTrue(alpha['revision_numbering_is_local'])
        self.assertEqual(alpha['revision_numbering'][0]['archived_number'], 2)
        self.assertEqual(alpha['revision_numbering'][0]['local_number'], 1)
        self.assertFalse(alpha['revision_numbering'][0]['exact_reconstruction'])

    def test_unrecoverable_material_carries_its_capability_provenance_reason(self):
        lost = [{'song': 'alpha', 'reason': 'CAPABILITY_PROVENANCE_NOT_CARRIED'}, {'song': 'beta', 'reason': 'CAPABILITY_PROVENANCE_DIFFERS'}]
        r = P.recoverability_presentation({'complete_backup': False, 'not_recoverable': lost})
        self.assertFalse(r['complete_backup'])
        self.assertEqual([(x['song'], x['code'], x['kind']) for x in r['unrecoverable']],
                         [('alpha', 'CAPABILITY_PROVENANCE_NOT_CARRIED', 'recoverability'), ('beta', 'CAPABILITY_PROVENANCE_DIFFERS', 'recoverability')])
        plan = {'profile': 'full', 'scope': 'songs', 'refusals': [], 'structural_violations': [], 'required_bytes': 1, 'target': {'free_bytes': 10},
                'recoverability': {'complete_backup': False, 'not_recoverable': lost}, 'executable': True}
        pres = P.plan_presentation(plan, free_basis='measured', allocation=None, song_count=2)
        c = next(x for x in pres['constraints'] if x['code'] == P.NOT_RECOVERABLE)
        self.assertEqual(c['songs'], ['alpha', 'beta'])
        self.assertEqual([x['code'] for x in c['reasons']], ['CAPABILITY_PROVENANCE_NOT_CARRIED', 'CAPABILITY_PROVENANCE_DIFFERS'])

    def test_the_backup_plan_carries_the_recoverability_statement(self):
        p = self.a.life.service.plan_backup('full', self.a.life.media_id, entity_ids=['alpha'])
        self.assertTrue(p['recoverability_presentation']['complete_backup'])
        self.assertEqual(p['recoverability_presentation']['unrecoverable'], [])

    def test_association_states_are_exposed_as_distinct_lists_in_the_retention_view(self):
        row = next(x for x in V.library_view(self.t.store.snapshot())['timing']['songs'] if x['song_id'] == 'alpha')
        a = row['working']['association']
        self.assertEqual(a['state'], 'current')
        for k in ('stale', 'unreconstructable', 'ambiguous', 'contextual', 'structure_not_retained'):
            self.assertIn(k, a)
            self.assertIsInstance(a[k], list)
        self.assertFalse(a['active'])

    def test_the_unrepresentable_performance_refusal_is_mapped_by_stable_code(self):
        r = P.refusal(P.SEMANTICS_UNREPRESENTABLE, 'x')
        self.assertEqual((r['classification'], r['binding']['code'], list(r['resolvable_by'])), ('indivisible_published_performance', P.SEMANTICS_UNREPRESENTABLE, []))


if __name__ == '__main__':
    unittest.main()
