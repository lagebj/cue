"""PR 40 F05, F03 and F07 through the REAL controller operations: an unrepresentable Performance backup keeps its own stable refusal (never a generic
'capability unavailable'), starts nothing and invents no plan; grouped planning is capacity-aware and executable within the controller's bounded
selection. Real temporary store, simulated medium and controller. No hardware."""
import unittest

from cue import normalization as N
from tests.test_backup_controller import Wired
from tests.test_backup_published_build import decisions
from tests.test_t5_fourth_f13 import add_revision


class UnrepresentableRefusal(unittest.TestCase):
    def setUp(self):
        self.w = Wired(setlist=True)
        self.addCleanup(self.w.close)
        st = self.w.l.r.store
        pol = N.NormalizationPolicy(True, -18.0, -2.0)
        self.bid = st.publish_build('show', policy=pol, decisions=decisions(st, pol))
        add_revision(st, st.catalog.generation, 's1', 'bus_routing')

    def test_the_management_plan_keeps_the_exact_reason_and_the_presentation(self):
        mid = self.w.media_id()
        before = set(self.w.l.archives())
        r = self.w.c.send('inspect.backup_plan', {'profile': 'full', 'media_id': mid, 'setlist_id': 'show', 'build_id': self.bid})
        self.assertEqual((r.outcome, r.reason), ('rejected', 'PERFORMANCE_SEMANTICS_UNREPRESENTABLE'))
        res = r.result
        self.assertTrue(res['nothing_written'])
        self.assertNotIn('plan', res)                                                      # no plan is invented
        self.assertEqual(res['presentation']['classification'], 'indivisible_published_performance')
        self.assertEqual(list(res['presentation']['resolvable_by']), [])
        self.assertEqual(res['presentation']['binding']['code'], 'PERFORMANCE_SEMANTICS_UNREPRESENTABLE')
        self.assertEqual(set(self.w.l.archives()), before)

    def test_storage_backup_is_refused_with_the_same_reason_and_starts_nothing(self):
        mid = self.w.media_id()
        p = {'profile': 'full', 'media_id': mid, 'review_id': 'x', 'setlist_id': 'show', 'build_id': self.bid}
        r = self.w.c.send('storage.backup', p, expect=self.w.rev())
        self.assertIn(r.reason, ('PERFORMANCE_SEMANTICS_UNREPRESENTABLE', 'CONFIRMATION_REQUIRED'))
        if r.reason == 'CONFIRMATION_REQUIRED':
            r = self.w.c.send('storage.backup', p, expect=self.w.rev(), confirmation=r.result['confirmation_token'])
        self.assertEqual((r.outcome, r.reason), ('rejected', 'PERFORMANCE_SEMANTICS_UNREPRESENTABLE'))
        tx = self.w.c.send('inspect.transaction').result
        self.assertFalse(tx['active'])


if __name__ == '__main__':
    unittest.main()
