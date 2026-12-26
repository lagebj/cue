"""V4.1 second review remediation (PR 27): F02a unobserved consumption is never forgotten, F02b recheck is not an
implicit expansion, F02c failure residue and category allocations. Deterministic: simulated clock, no timing."""
import threading
import unittest
from unittest import mock

from cue.storage import ledger as LD
from cue.storage import policy as P
from cue.storage.ledger import Request
from cue.storage.policy import GiB, Category, Policy
from tests.storagerig import make_ledger


def tiny(total=1000, reserve=100, policy=None):
    """A byte-scale ledger: `total` bytes, nothing used, `reserve` protected."""
    led, disk, sampler, clock = make_ledger(total=total, used_pm=0, reserve=reserve, policy=policy)
    return led, disk, sampler, clock


def consume(led, cat='created', n=3, residue=0, fail=False):
    d = led.admit(Request(cat, n, n + residue))
    assert d.ok, d
    return led.release(d.token, remaining=n + residue) if fail else led.commit(d.token, n, residue=residue)


def reading(disk, sampler, used):
    disk.free = disk.available = disk.total - used
    sampler.refresh()


class UnobservedNeverForgottenTests(unittest.TestCase):
    def test_the_reviewed_300_operation_reproduction(self):
        led, disk, sampler, _ = tiny()
        for _ in range(300):
            self.assertTrue(consume(led).ok)
            disk.free = disk.available = disk.available - 3          # the filesystem would show it; no new sample
        self.assertEqual(led.health().admissible, 0)                 # 1000 - 900 - 100 reserve
        self.assertEqual(led.health().admission, 'restricted')
        self.assertEqual(led.admit(Request('created', 100, 100)).reasons, (P.RESERVE_WOULD_BE_BREACHED,))
        self.assertEqual(led.admit(Request('created', 1, 1)).reasons, (P.RESERVE_WOULD_BE_BREACHED,))
        self.assertEqual(led.usage()['created'], 900)

    def test_the_accounting_stays_bounded_without_losing_a_byte(self):
        led, *_ = tiny(total=100000, reserve=10)
        for _ in range(1000):
            consume(led)
        self.assertLessEqual(len(led._unobserved), LD.MAX_UNOBSERVED)
        self.assertEqual(led.usage()['created'], 3000)
        self.assertEqual(led.health().admissible, 100000 - 3000 - 10)

    def test_many_operations_across_categories(self):
        led, *_ = tiny(total=100000, reserve=10)
        cats = ('created', 'creative_working', 'published', 'temporary')
        for i in range(400):
            consume(led, cats[i % 4], 5)
        self.assertLessEqual(len(led._unobserved), LD.MAX_UNOBSERVED)
        self.assertEqual({c: led.usage()[c] for c in cats}, {c: 500 for c in cats})
        self.assertEqual(led.health().admissible, 100000 - 2000 - 10)

    def test_interleaved_commits_and_failures_with_residue(self):
        led, *_ = tiny(total=100000, reserve=10)
        for i in range(300):
            if i % 3 == 0:
                consume(led, 'created', 2, residue=4, fail=True)      # failed, 6 bytes left behind
            else:
                consume(led, 'created', 2, residue=1)                 # committed, 1 byte staging left
        expected = 100 * 6 + 200 * 3
        self.assertEqual(led.health().admissible, 100000 - expected - 10)

    def test_a_reading_that_predates_a_write_cannot_erase_it_even_at_the_bound(self):
        led, disk, sampler, _ = tiny()
        stale = sampler.tick()
        for _ in range(300):
            consume(led)
        s = P.Sample(1000, 1000, 1000, sampler._clock())
        with sampler._lock:
            sampler._sample, sampler._k = s, stale
        self.assertEqual(led.health().admissible, 0)

    def test_a_scan_that_predates_a_write_cannot_erase_it_even_at_the_bound(self):
        led, *_ = tiny()
        early = led.begin_scan()
        for _ in range(300):
            consume(led)
        led.set_usage({'created': 0}, early)
        self.assertEqual(led.usage()['created'], 900)

    def test_reconciliation_restores_capacity_exactly_once(self):
        led, disk, sampler, _ = tiny()
        for _ in range(300):
            consume(led)
        reading(disk, sampler, 900)
        led.set_usage({'created': 900}, led.begin_scan())
        self.assertEqual(led._unobserved, [])
        self.assertEqual(led.usage()['created'], 900)                # not 1800: no double counting
        self.assertEqual(led.health().admissible, 0)
        reading(disk, sampler, 400)                                   # 500 bytes genuinely removed
        led.set_usage({'created': 400}, led.begin_scan())
        self.assertEqual(led.health().admissible, 500)
        self.assertTrue(led.admit(Request('created', 500, 500)).ok)

    def test_a_reading_alone_does_not_release_what_a_scan_has_not_yet_shown(self):
        led, disk, sampler, _ = tiny()
        for _ in range(100):
            consume(led)
        reading(disk, sampler, 300)
        self.assertEqual(led.usage()['created'], 300)                 # category usage still carried by the entries
        self.assertEqual(led.health().admissible, 600)
        led.set_usage({'created': 300}, led.begin_scan())
        self.assertEqual(led.usage()['created'], 300)

    def test_a_failed_measurement_does_not_expand_admission(self):
        led, disk, sampler, _ = tiny()
        for _ in range(300):
            consume(led)
        disk.fail = True
        sampler.refresh()
        self.assertEqual(led.admit(Request('created', 1, 1)).reasons, (P.STORAGE_STATE_UNKNOWN,))
        self.assertEqual(led.health().level, P.UNKNOWN)

    def test_concurrent_reservations_and_commits_at_the_accounting_bound(self):
        with mock.patch.object(LD, 'MAX_UNOBSERVED', 4):
            led, *_ = tiny(total=1000, reserve=100)
            ok = []

            def work():
                for _ in range(40):
                    d = led.admit(Request('created', 3, 3))
                    if d.ok:
                        led.commit(d.token)
                        ok.append(1)
            ts = [threading.Thread(target=work) for _ in range(8)]
            [t.start() for t in ts]
            [t.join() for t in ts]
            self.assertEqual(len(ok), 300)                            # exactly 900 admissible bytes / 3
            self.assertEqual(led.usage()['created'], 900)
            self.assertEqual(led.health().admissible, 0)
            self.assertLessEqual(len(led._unobserved), 4 + 1)


class RecheckIsNotExpansionTests(unittest.TestCase):
    def setUp(self):
        self.led, self.disk, self.sampler, _ = tiny(total=1000, reserve=100)

    def test_recheck_cannot_exceed_the_admitted_footprint(self):
        d = self.led.admit(Request('created', 10, 10))
        self.assertEqual(self.led.recheck(d.token, 200).reasons, (P.RECHECK_EXCEEDS_RESERVATION,))
        self.assertEqual(self.led.pending()[0], 10)                 # nothing was granted or changed

    def test_within_and_at_the_exact_authorised_boundary(self):
        d = self.led.admit(Request('created', 10, 10))
        self.assertTrue(self.led.recheck(d.token, 4).ok)
        self.assertTrue(self.led.recheck(d.token, 10).ok)
        self.assertFalse(self.led.recheck(d.token, 11).ok)

    def test_after_a_successful_expansion_the_new_boundary_applies(self):
        d = self.led.admit(Request('created', 10, 10))
        self.assertTrue(self.led.expand(d.token, Request('created', 200, 200)).ok)
        self.assertTrue(self.led.recheck(d.token, 200).ok)
        self.assertFalse(self.led.recheck(d.token, 201).ok)

    def test_after_a_refused_expansion_the_old_boundary_stays(self):
        d = self.led.admit(Request('created', 10, 10))
        self.assertFalse(self.led.expand(d.token, Request('created', 950, 950)).ok)
        self.assertEqual(self.led.recheck(d.token, 200).reasons, (P.RECHECK_EXCEEDS_RESERVATION,))
        self.assertTrue(self.led.recheck(d.token, 10).ok)

    def test_expansion_refused_by_a_category_ceiling_or_the_global_reserve(self):
        pol = Policy.build(100).with_category(Category('created', 'Created', 'operator', ceiling=50))
        led, *_ = tiny(policy=pol)
        d = led.admit(Request('created', 10, 10))
        self.assertEqual(led.expand(d.token, Request('created', 60, 60)).reasons, (P.CATEGORY_CEILING_EXCEEDED,))
        led2, *_ = tiny()
        d2 = led2.admit(Request('created', 10, 10))
        self.assertEqual(led2.expand(d2.token, Request('created', 901, 901)).reasons, (P.RESERVE_WOULD_BE_BREACHED,))

    def test_recheck_respects_a_ceiling_that_others_have_since_consumed(self):
        pol = Policy.build(100).with_category(Category('created', 'Created', 'operator', ceiling=50))
        led, disk, sampler, _ = tiny(policy=pol)
        d = led.admit(Request('created', 30, 30))
        other = led.admit(Request('created', 15, 15))
        led.commit(other.token)
        self.assertTrue(led.recheck(d.token, 30).ok)                 # 15 + 30 <= 50
        led.set_usage({'created': 25}, led.begin_scan())
        self.assertFalse(led.recheck(d.token, 30).ok)                # others now hold 25 + 15 unobserved? no: scan shows 25
        self.assertTrue(led.recheck(d.token, 25).ok)

    def test_after_release_or_commit_the_token_is_unknown(self):
        d = self.led.admit(Request('created', 10, 10))
        self.led.commit(d.token)
        self.assertEqual(self.led.recheck(d.token, 1).reasons, (P.RESERVATION_UNKNOWN,))
        e = self.led.admit(Request('created', 10, 10))
        self.led.release(e.token)
        self.assertEqual(self.led.recheck(e.token, 1).reasons, (P.RESERVATION_UNKNOWN,))

    def test_after_external_growth_and_unknown_state(self):
        d = self.led.admit(Request('created', 10, 10))
        reading(self.disk, self.sampler, 895)
        self.assertEqual(self.led.recheck(d.token, 10).reasons, (P.RESERVE_WOULD_BE_BREACHED,))
        self.disk.fail = True
        self.sampler.refresh()
        self.assertEqual(self.led.recheck(d.token, 1).reasons, (P.STORAGE_STATE_UNKNOWN,))


class FailureResidueTests(unittest.TestCase):
    def test_residue_larger_than_the_reservation_is_accounted_in_full_and_reported(self):
        led, *_ = tiny()
        d = led.admit(Request('created', 10, 10))
        r = led.release(d.token, remaining=200)
        self.assertEqual((r.ok, r.reasons), (False, (P.RELEASE_EXCEEDS_RESERVATION,)))
        self.assertEqual(r.detail['accounted_bytes'], 200)
        self.assertEqual(led.usage()['created'], 200)
        self.assertEqual(led.health().admissible, 700)               # 1000 - 200 - 100
        self.assertEqual(led.health().admission, 'restricted')       # until reconciled
        self.assertEqual(led.admit(Request('created', 1, 1)).reasons, (P.RECONCILIATION_REQUIRED,))

    def test_residue_equal_to_and_smaller_than_the_reservation(self):
        led, *_ = tiny()
        d = led.admit(Request('created', 10, 30))
        self.assertTrue(led.release(d.token, remaining=30).ok)
        self.assertEqual(led.usage()['created'], 30)
        e = led.admit(Request('created', 10, 30))
        self.assertTrue(led.release(e.token, remaining=5).ok)
        self.assertEqual(led.usage()['created'], 35)
        self.assertEqual(led.admit(Request('created', 1, 1)).ok, True)    # within budget: no reconciliation needed

    def test_unknown_or_invalid_residue_is_accounted_as_the_whole_admitted_footprint(self):
        for bad in (None, -1, 'x', 1.5, True):
            led, *_ = tiny()
            d = led.admit(Request('created', 10, 30))
            r = led.release(d.token, remaining=bad) if bad is not True else led.release(d.token, remaining=True)
            self.assertEqual(r.reasons, (P.REQUEST_INVALID,), bad)
            self.assertEqual(led.usage()['created'] + led.usage().get('temporary', 0), 30, bad)
            self.assertEqual(led.admit(Request('created', 1, 1)).reasons, (P.RECONCILIATION_REQUIRED,), bad)

    def test_residue_after_cancellation_and_confirmed_cleanup(self):
        led, disk, sampler, _ = tiny()
        d = led.admit(Request('created', 10, 30))
        led.release(d.token, remaining=25)
        self.assertEqual(led.health().admissible, 1000 - 25 - 100)
        e = led.admit(Request('created', 10, 30))
        led.release(e.token, remaining=0)                             # confirmed: everything reclaimed
        self.assertEqual(led.health().admissible, 1000 - 25 - 100)
        reading(disk, sampler, 0)                                     # the residue was cleaned up and measured
        led.set_usage({'created': 0}, led.begin_scan())
        self.assertEqual(led.health().admissible, 900)

    def test_out_of_budget_residue_is_reconciled_by_a_later_reading_and_scan(self):
        led, disk, sampler, _ = tiny()
        d = led.admit(Request('created', 10, 10))
        led.release(d.token, remaining=200)
        reading(disk, sampler, 200)
        self.assertEqual(led.admit(Request('created', 1, 1)).reasons, (P.RECONCILIATION_REQUIRED,))   # scan still owed
        led.set_usage({'created': 200}, led.begin_scan())
        self.assertEqual(led.usage()['created'], 200)
        self.assertTrue(led.admit(Request('created', 1, 1)).ok)

    def test_a_commit_beyond_the_staging_category_allocation_is_refused_and_still_accounted(self):
        pol = Policy.build(1).with_category(Category('created', 'Created', 'operator', ceiling=100)) \
                             .with_category(Category('temporary', 'Temporary', 'appliance', ceiling=90))
        led, *_ = tiny(policy=pol, reserve=1)
        d = led.admit(Request('created', 10, 100, staging_category='temporary'))
        self.assertTrue(d.ok)
        r = led.commit(d.token, 0, residue=100)
        self.assertEqual(r.reasons, (P.COMMIT_EXCEEDS_RESERVATION,))
        self.assertEqual(led.usage()['temporary'], 100)               # evidence of the bytes is never erased
        self.assertEqual(led.pending()[0], 0)

    def test_a_commit_beyond_the_final_category_allocation_is_refused_and_still_accounted(self):
        led, *_ = tiny()
        d = led.admit(Request('created', 10, 30))
        r = led.commit(d.token, 15)
        self.assertEqual(r.reasons, (P.COMMIT_EXCEEDS_RESERVATION,))
        self.assertEqual(led.usage()['created'], 15)

    def test_unused_reservation_in_one_category_does_not_authorise_another(self):
        led, *_ = tiny()
        d = led.admit(Request('created', 50, 60, staging_category='temporary'))     # staging allowance is 10
        r = led.commit(d.token, 0, residue=60)                                       # final unused, staging over
        self.assertEqual(r.reasons, (P.COMMIT_EXCEEDS_RESERVATION,))
        self.assertEqual(led.usage()['temporary'], 60)

    def test_an_explicit_expansion_authorises_the_larger_footprint_and_a_refused_one_changes_nothing(self):
        led, *_ = tiny()
        d = led.admit(Request('created', 10, 30))
        self.assertFalse(led.expand(d.token, Request('created', 10, 5000)).ok)
        self.assertEqual(led.pending()[0], 30)
        self.assertTrue(led.expand(d.token, Request('created', 10, 100)).ok)
        self.assertTrue(led.commit(d.token, 10, residue=90).ok)

    def test_repeated_releases_and_commits_are_refused_without_double_accounting(self):
        led, *_ = tiny()
        d = led.admit(Request('created', 10, 30))
        self.assertTrue(led.release(d.token, remaining=7).ok)
        for _ in range(3):
            self.assertEqual(led.release(d.token, remaining=7).reasons, (P.RESERVATION_UNKNOWN,))
            self.assertEqual(led.commit(d.token).reasons, (P.RESERVATION_UNKNOWN,))
        self.assertEqual(led.usage()['created'], 7)


if __name__ == '__main__':
    unittest.main()
