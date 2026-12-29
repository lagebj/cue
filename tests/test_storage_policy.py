"""Shared storage policy: measurement, health, admission and accounting (ADR 0020, V4.1; spec 11.5, A104, A22, A58).

All SIMULATED: a fake filesystem reading and a fake clock. Nothing here is evidence about the OptiPlex SSD."""
import threading
import time
import unittest

from cue.storage import policy as P
from cue.storage.ledger import Ledger, Request, novel_bytes
from cue.storage.policy import GiB, Category, Policy
from tests.storagerig import make_ledger


class HealthBoundaryTests(unittest.TestCase):
    def level(self, pm, reserve=1):
        led, *_ = make_ledger(used_pm=pm, reserve=reserve)
        return led.health()

    def test_85_and_95_percent_are_exact_boundaries(self):
        self.assertEqual(self.level(849).level, P.NORMAL)
        self.assertEqual(self.level(850).level, P.LOW)
        self.assertEqual(self.level(949).level, P.LOW)
        self.assertEqual(self.level(950).level, P.CRITICAL)
        self.assertEqual(self.level(1000).level, P.CRITICAL)

    def test_percentage_is_of_the_measured_capacity_not_the_nominal_ssd(self):
        led, disk, sampler, _ = make_ledger(total=60 * GiB, used_pm=0, reserve=1)
        disk.free = disk.available = 60 * GiB - 51 * GiB     # 51 of a measured 60 GiB: 85 %
        sampler.refresh()
        h = led.health()
        self.assertEqual((h.level, h.used_percent, h.capacity), (P.LOW, 85.0, 60 * GiB))

    def test_displayed_percent_never_shows_a_threshold_that_was_not_crossed(self):
        self.assertEqual(self.level(849).used_percent, 84.9)
        self.assertEqual(P.used_percent(1000, 1000 - 999), 99.9)

    def test_reserve_reached_before_the_percentage_boundary_is_critical_and_restricted_at_once(self):
        led, *_ = make_ledger(used_pm=860, reserve=15 * GiB)    # 86 % used: only LOW by percentage; 14 GiB free < 15
        h = led.health()
        self.assertEqual((h.level, h.cause, h.admission), (P.CRITICAL, 'reserve', 'restricted'))
        self.assertEqual(h.admissible, 0)

    def test_pending_reservations_restrict_admission_without_changing_physical_health(self):
        led, *_ = make_ledger(used_pm=100, reserve=15 * GiB)
        d = led.admit(Request('created', 75 * GiB, 75 * GiB))        # all the admissible room is promised
        self.assertTrue(d.ok)
        h = led.health()
        self.assertEqual((h.level, h.admission, h.cause, h.admissible), (P.NORMAL, 'restricted', 'pending', 0))
        self.assertEqual(h.pending, 75 * GiB)

    def test_the_indicator_separates_the_distinct_quantities_and_never_blocks(self):
        led, *_ = make_ledger(used_pm=500, reserve=15 * GiB)
        ind = led.health().indicator()
        for k in ('free_bytes', 'available_bytes', 'reserve_bytes', 'pending_bytes', 'capacity_bytes', 'used_percent',
                  'level', 'admission', 'age_seconds'):
            self.assertIn(k, ind)
        self.assertIs(ind['blocking'], False)
        self.assertEqual(ind['available_bytes'], 50 * GiB - 15 * GiB)

    def test_filesystem_usage_uses_physical_free_and_admission_uses_available(self):
        led, disk, sampler, _ = make_ledger(used_pm=500, reserve=1)
        disk.available = disk.free - 10 * GiB      # root-reserved blocks: free for root, not for Cue
        sampler.refresh()
        h = led.health()
        self.assertEqual(h.used_percent, 50.0)
        self.assertEqual(h.available, 40 * GiB)


class UnknownStateTests(unittest.TestCase):
    def test_never_measured_is_unknown_not_zero_use_unlimited_or_healthy(self):
        led = Ledger(Policy.build(1), P.Sampler('/sim', lambda p: None))
        h = led.health()
        self.assertEqual((h.level, h.admission), (P.UNKNOWN, 'unknown'))
        self.assertIsNone(h.used_percent)
        self.assertIsNone(h.available)
        self.assertIsNone(h.indicator()['free_bytes'])

    def test_a_stale_reading_is_unknown_after_the_snapshot_freshness_rule(self):
        led, _, _, clock = make_ledger()
        self.assertEqual(led.health().level, P.NORMAL)
        clock.advance(2.0)
        self.assertEqual(led.health().level, P.NORMAL)       # exactly 2 s: not yet stale
        clock.advance(0.01)
        self.assertEqual(led.health().level, P.UNKNOWN)

    def test_a_failed_measurement_removes_the_reading_and_refuses_new_work(self):
        led, disk, sampler, _ = make_ledger()
        disk.fail = True
        self.assertIsNone(sampler.refresh())
        self.assertEqual(led.health().level, P.UNKNOWN)
        self.assertEqual(led.admit(Request('created', 1, 1)).reasons, (P.STORAGE_STATE_UNKNOWN,))
        disk.fail = False
        sampler.refresh()
        self.assertTrue(led.admit(Request('created', 1, 1)).ok)

    def test_implausible_readings_are_failures(self):
        for bad in (P.Sample(0, 0, 0, 1.0), P.Sample(10, 5, 6, 1.0), P.Sample(10, 11, 1, 1.0),
                    P.Sample(10, -1, -1, 1.0)):
            s = P.Sampler('/sim', lambda p, b=bad: b, lambda: 1.0)
            self.assertIsNone(s.refresh(), bad)

    def test_a_clock_going_backwards_is_not_a_fresh_reading(self):
        led, _, _, clock = make_ledger()
        clock.advance(-5)
        self.assertEqual(led.health().level, P.UNKNOWN)


class AdmissionTests(unittest.TestCase):
    def test_global_reserve_and_category_ceiling_are_enforced_independently(self):
        pol = Policy.build(10 * GiB).with_category(Category('created', 'Created', 'operator', ceiling=5 * GiB))
        led, *_ = make_ledger(policy=pol, used_pm=100)
        ceiling = led.admit(Request('created', 6 * GiB, 6 * GiB))
        self.assertEqual(ceiling.reasons, (P.CATEGORY_CEILING_EXCEEDED,))      # plenty of room globally
        reserve = led.admit(Request('published', 81 * GiB, 81 * GiB))            # no ceiling: the reserve decides
        self.assertEqual(reserve.reasons, (P.RESERVE_WOULD_BE_BREACHED,))
        both = led.admit(Request('created', 99 * GiB, 99 * GiB))
        self.assertEqual(set(both.reasons), {P.CATEGORY_CEILING_EXCEEDED, P.RESERVE_WOULD_BE_BREACHED})

    def test_ceilings_are_limits_not_allocations(self):
        pol = Policy.build(10 * GiB).with_category(Category('created', 'Created', 'operator', ceiling=50 * GiB))
        led, *_ = make_ledger(policy=pol, used_pm=100)
        self.assertEqual(led.health().admissible, 80 * GiB)          # nothing was set aside for the category
        self.assertTrue(led.admit(Request('published', 80 * GiB, 80 * GiB)).ok)

    def test_peak_footprint_includes_staging_and_temporary_bytes(self):
        led, *_ = make_ledger(used_pm=100, reserve=15 * GiB)          # 90 GiB free, 75 admissible
        self.assertFalse(led.admit(Request('created', 40 * GiB, 80 * GiB)).ok)   # fits finally, not at its peak
        self.assertTrue(led.admit(Request('created', 40 * GiB, 70 * GiB)).ok)

    def test_pending_reservations_count_against_later_requests_and_release_restores_room(self):
        led, *_ = make_ledger(used_pm=100, reserve=15 * GiB)
        a = led.admit(Request('created', 40 * GiB, 40 * GiB))
        self.assertTrue(a.ok)
        self.assertFalse(led.admit(Request('created', 40 * GiB, 40 * GiB)).ok)
        led.release(a.token)
        self.assertTrue(led.admit(Request('created', 40 * GiB, 40 * GiB)).ok)

    def test_concurrent_reservations_cannot_oversubscribe(self):
        led, *_ = make_ledger(used_pm=100, reserve=15 * GiB)          # 75 GiB admissible
        results, barrier = [], threading.Barrier(24)

        def go():
            barrier.wait()
            results.append(led.admit(Request('created', 10 * GiB, 10 * GiB)))
        ts = [threading.Thread(target=go) for _ in range(24)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(sum(r.ok for r in results), 7)               # 7 x 10 <= 75 < 8 x 10
        self.assertEqual(len({r.token for r in results if r.ok}), 7)

    def test_category_ceiling_counts_pending_work_too(self):
        pol = Policy.build(1).with_category(Category('created', 'Created', 'operator', ceiling=10 * GiB))
        led, *_ = make_ledger(policy=pol)
        self.assertTrue(led.admit(Request('created', 6 * GiB, 6 * GiB)).ok)
        self.assertEqual(led.admit(Request('created', 6 * GiB, 6 * GiB)).reasons, (P.CATEGORY_CEILING_EXCEEDED,))

    def test_item_ceiling_is_a_separate_limit(self):
        pol = Policy.build(1).with_category(Category('usb_cache', 'Imported', 'appliance', ceiling=20 * GiB,
                                                       item_ceiling=8 * GiB))
        led, *_ = make_ledger(policy=pol)
        self.assertEqual(led.admit(Request('usb_cache', 9 * GiB, 9 * GiB)).reasons, (P.ITEM_CEILING_EXCEEDED,))

    def test_external_growth_between_admission_and_write_stops_the_work_safely(self):
        led, disk, sampler, _ = make_ledger(used_pm=100, reserve=15 * GiB)
        d = led.admit(Request('created', 20 * GiB, 20 * GiB))
        self.assertTrue(d.ok)
        self.assertTrue(led.recheck(d.token, 20 * GiB).ok)
        disk.free = disk.available = 30 * GiB                           # another process filled the disk
        sampler.refresh()
        r = led.recheck(d.token, 20 * GiB)
        self.assertEqual(r.reasons, (P.RESERVE_WOULD_BE_BREACHED,))
        self.assertEqual(led.admit(Request('created', 20 * GiB, 20 * GiB)).reasons, (P.RESERVE_WOULD_BE_BREACHED,))

    def test_recheck_with_a_failed_measurement_refuses(self):
        led, disk, sampler, _ = make_ledger()
        d = led.admit(Request('created', 1, 1))
        disk.fail = True
        sampler.refresh()
        self.assertEqual(led.recheck(d.token, 1).reasons, (P.STORAGE_STATE_UNKNOWN,))

    def test_malformed_requests_and_unknown_categories_are_refused_with_stable_codes(self):
        led, *_ = make_ledger()
        self.assertEqual(led.admit(Request('created', -1, 1)).reasons, (P.REQUEST_INVALID,))
        self.assertEqual(led.admit(Request('created', 5, 4)).reasons, (P.REQUEST_INVALID,))
        self.assertEqual(led.admit(Request('created', True, True)).reasons, (P.REQUEST_INVALID,))
        self.assertEqual(led.admit(Request('nonsense', 1, 1)).reasons, (P.CATEGORY_UNKNOWN,))
        self.assertEqual(led.admit('x').reasons, (P.REQUEST_INVALID,))
        for r in (P.REQUEST_INVALID, P.CATEGORY_UNKNOWN, P.STORAGE_STATE_UNKNOWN):
            self.assertIn(r, P.REFUSAL_REASONS)

    def test_the_number_of_outstanding_reservations_is_bounded(self):
        led, *_ = make_ledger()
        led._max_pending = 3
        for _ in range(3):
            self.assertTrue(led.admit(Request('created', 1, 1)).ok)
        self.assertEqual(led.admit(Request('created', 1, 1)).reasons, (P.TOO_MANY_PENDING,))

    def test_commit_turns_a_reservation_into_usage_and_is_idempotent(self):
        led, *_ = make_ledger()
        d = led.admit(Request('created', 5, 9))
        self.assertTrue(led.commit(d.token, 4))
        self.assertFalse(led.commit(d.token))                                              # repeated: refused
        self.assertEqual(led.usage()['created'], 4)
        self.assertEqual(led.pending()[0], 0)

    def test_future_categories_need_no_engine_to_exist(self):
        pol = Policy.build(1).with_category(Category('stems_future', 'Future', 'operator', ceiling=3 * GiB))
        led, *_ = make_ledger(policy=pol)
        self.assertTrue(led.admit(Request('stems_future', 1, 1)).ok)
        self.assertIn('instruments', Policy.build(1).categories)      # the shipped registry names them already
        self.assertEqual(Policy.build(1).categories['instruments'].ceiling, 53_687_091_200)   # owner decision CR-04 (ADR 0045): 50 GiB, a ceiling and never a reservation
        for c in ('synthesis', 'models'):
            self.assertIsNone(Policy.build(1).categories[c].ceiling)       # nothing else gains an approved number


class SharedAssetAccountingTests(unittest.TestCase):
    def test_a_shared_asset_is_counted_once(self):
        from tests.storagerig import inventory
        from cue.storage.inventory import usage_by_category
        inv = inventory()
        self.assertEqual(usage_by_category(inv)['created'], 100 + 400 + 200 + 300 + 1000)   # not 400 twice

    def test_novel_bytes_charges_only_content_not_already_stored(self):
        known = {'d1', 'd2'}
        self.assertEqual(novel_bytes({'d1': 100, 'd3': 7, 'd4': 5}, known), 12)
        self.assertEqual(novel_bytes({'d1': 100}, known), 0)


class MeasurementIsolationTests(unittest.TestCase):
    def test_reading_the_current_state_never_measures_and_a_stalled_filesystem_cannot_block_it(self):
        led, disk, sampler, _ = make_ledger()
        calls = disk.calls
        disk.gate = threading.Event()
        t = threading.Thread(target=sampler.refresh)
        t.start()
        time.sleep(0.05)                                   # the collector is stuck in the filesystem
        t0 = time.monotonic()
        h = led.health()
        d = led.admit(Request('created', 1, 1))
        self.assertLess(time.monotonic() - t0, 0.5)
        self.assertEqual(h.level, P.NORMAL)                # the last reading is still served while fresh
        self.assertTrue(d.ok)
        self.assertEqual(disk.calls, calls + 1)            # only the collector's own call touched the "disk"
        disk.gate.set()
        t.join()

    def test_units_are_bytes_and_human_text_is_presentation_only(self):
        self.assertEqual(P.human(15 * GiB), '15.0 GiB')
        self.assertEqual(P.human(512 * 1024 * 1024), '512 MiB')
        self.assertEqual(P.human(None), 'unknown')


if __name__ == '__main__':
    unittest.main()
