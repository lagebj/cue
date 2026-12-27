"""V4.2 carry-forward from PR 27 (final review): an ALREADY ADMITTED writer must not keep consuming while category
accounting is unresolved, and failure residue of different categories is accounted where it can be, or conservatively
reconciled first. Deterministic: simulated clock and filesystem, no timing."""
import unittest

from cue.storage import policy as P
from cue.storage.ledger import Request
from tests.storagerig import make_ledger


def tiny(total=1000, reserve=100):
    return make_ledger(total=total, used_pm=0, reserve=reserve)


def reading(disk, sampler, used):
    disk.free = disk.available = disk.total - used
    sampler.refresh()


class RecheckWhileUnresolvedTests(unittest.TestCase):
    def setUp(self):
        self.led, self.disk, self.sampler, _ = tiny()
        self.a = self.led.admit(Request('created', 50, 100))
        self.b = self.led.admit(Request('created', 10, 10))
        self.assertTrue(self.a.ok and self.b.ok)

    def test_the_gap_a_fresh_reading_alone_authorised_continued_writing(self):
        """Reproduction of the PR 27 finding: another operation reports more residue than it was admitted for; the
        ledger restricts NEW admission, and the existing writer must be refused too."""
        self.assertFalse(self.led.release(self.b.token, remaining=200).ok)       # unresolved residue
        self.assertEqual(self.led.admit(Request('created', 1, 1)).reasons, (P.RECONCILIATION_REQUIRED,))
        self.sampler.refresh()                                                   # a fresh sample, no scan
        d = self.led.recheck(self.a.token, 100)
        self.assertFalse(d.ok)
        self.assertEqual(d.reasons, (P.RECONCILIATION_REQUIRED,))

    def test_a_reading_without_a_scan_is_not_reconciliation_and_neither_is_a_scan_without_a_reading(self):
        self.led.release(self.b.token, remaining=200)
        reading(self.disk, self.sampler, 200)
        self.assertEqual(self.led.recheck(self.a.token, 10).reasons, (P.RECONCILIATION_REQUIRED,))
        led, disk, sampler, _ = tiny()
        a, b = led.admit(Request('created', 50, 100)), led.admit(Request('created', 10, 10))
        led.release(b.token, remaining=200)
        led.set_usage({'created': 200}, led.begin_scan())                        # scan but no later reading
        self.assertEqual(led.recheck(a.token, 10).reasons, (P.RECONCILIATION_REQUIRED,))

    def test_both_a_later_reading_and_a_later_scan_reconcile_and_work_resumes(self):
        self.led.release(self.b.token, remaining=200)
        reading(self.disk, self.sampler, 200)
        self.led.set_usage({'created': 200}, self.led.begin_scan())
        d = self.led.recheck(self.a.token, 60)
        self.assertTrue(d.ok, d)
        self.assertTrue(self.led.commit(self.a.token, 50, 10).ok)

    def test_a_reading_that_began_before_the_residue_cannot_reconcile_it(self):
        scan = self.led.begin_scan()                       # a scan begins ...
        self.led.release(self.b.token, remaining=200)      # ... then residue appears
        reading(self.disk, self.sampler, 200)
        self.led.set_usage({'created': 0}, scan)           # the late scan result cannot have seen it
        self.assertEqual(self.led.recheck(self.a.token, 10).reasons, (P.RECONCILIATION_REQUIRED,))

    def test_finishing_an_admitted_operation_is_still_possible_and_accounted(self):
        """Reports of physical facts are never refused for lack of reconciliation."""
        self.led.release(self.b.token, remaining=200)
        d = self.led.release(self.a.token, remaining=30)
        self.assertTrue(d.ok)
        self.assertEqual(self.led.usage()['created'], 230)

    def test_expansion_is_also_refused_while_unresolved(self):
        self.led.release(self.b.token, remaining=200)
        self.assertEqual(self.led.expand(self.a.token, Request('created', 60, 120)).reasons,
                         (P.RECONCILIATION_REQUIRED,))

    def test_a_resolved_state_is_unchanged(self):
        self.assertTrue(self.led.recheck(self.a.token, 100).ok)


class CrossCategoryResidueTests(unittest.TestCase):
    def test_precise_residue_is_accounted_in_the_categories_where_it_is(self):
        led, disk, sampler, _ = tiny()
        d = led.admit(Request('created', 100, 300, staging_category='temporary'))
        r = led.release(d.token, residue={'created': 80, 'temporary': 120})
        self.assertTrue(r.ok, r)
        self.assertEqual((led.usage()['created'], led.usage()['temporary']), (80, 120))
        self.assertEqual(led.admit(Request('created', 1, 1)).ok, True)           # within what was admitted

    def test_precise_residue_beyond_the_allocation_of_its_category_is_refused_and_still_accounted(self):
        led, *_ = tiny()
        d = led.admit(Request('created', 100, 300, staging_category='temporary'))
        r = led.release(d.token, residue={'created': 150, 'temporary': 10})
        self.assertEqual(r.reasons, (P.RELEASE_EXCEEDS_RESERVATION,))
        self.assertEqual((led.usage()['created'], led.usage()['temporary']), (150, 10))
        self.assertEqual(led.admit(Request('created', 1, 1)).reasons, (P.RECONCILIATION_REQUIRED,))

    def test_an_unknown_category_in_the_report_is_conservative(self):
        led, *_ = tiny()
        d = led.admit(Request('created', 100, 300, staging_category='temporary'))
        r = led.release(d.token, residue={'nowhere': 5})
        self.assertFalse(r.ok)
        self.assertEqual(led.admit(Request('created', 1, 1)).reasons, (P.RECONCILIATION_REQUIRED,))

    def test_an_unsplit_residue_across_two_categories_is_reconciled_before_further_writes(self):
        """The old scalar form cannot say which category holds the bytes: attributing them to one category could
        under-count the other, so admission waits for a reading and a scan."""
        led, disk, sampler, _ = tiny()
        d = led.admit(Request('created', 100, 300, staging_category='temporary'))
        self.assertTrue(led.release(d.token, remaining=250).ok)
        self.assertEqual(sum(led.usage().values()), 250)                          # never lost, never doubled
        self.assertEqual(led.admit(Request('created', 1, 1)).reasons, (P.RECONCILIATION_REQUIRED,))
        reading(disk, sampler, 250)
        led.set_usage({'created': 100, 'temporary': 150}, led.begin_scan())
        self.assertTrue(led.admit(Request('created', 1, 1)).ok)

    def test_a_same_category_scalar_residue_within_the_reservation_is_unchanged(self):
        led, *_ = tiny()
        d = led.admit(Request('created', 10, 30))
        self.assertTrue(led.release(d.token, remaining=30).ok)
        self.assertTrue(led.admit(Request('created', 1, 1)).ok)

    def test_a_zero_residue_is_a_confirmed_cleanup_in_every_category(self):
        led, *_ = tiny()
        d = led.admit(Request('created', 100, 300, staging_category='temporary'))
        self.assertTrue(led.release(d.token, remaining=0).ok)
        self.assertEqual(sum(led.usage().values()), 0)
        self.assertTrue(led.admit(Request('created', 1, 1)).ok)


if __name__ == '__main__':
    unittest.main()
