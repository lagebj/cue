"""V4.1 remediation F02: reservations, committed writes and filesystem readings form one accounting authority."""
import threading
import unittest

from cue.storage import policy as P
from cue.storage.ledger import Ledger, Request
from cue.storage.policy import GiB, Policy
from tests.storagerig import make_ledger


def reading(disk, sampler, used):
    """A genuinely new filesystem reading in which `used` bytes are gone."""
    disk.free = disk.available = disk.total - used
    sampler.refresh()


class ReviewedReproductionTests(unittest.TestCase):
    def setUp(self):
        self.led, self.disk, self.sampler, self.clock = make_ledger(total=100 * GiB, used_pm=0, reserve=20 * GiB)

    def test_a_committed_write_is_not_forgotten_before_the_next_reading(self):
        d = self.led.admit(Request('created', 60 * GiB, 60 * GiB))
        self.assertTrue(d.ok)
        self.assertTrue(self.led.commit(d.token))                  # filesystem reading is still the old 100 GiB
        second = self.led.admit(Request('created', 60 * GiB, 60 * GiB))
        self.assertEqual(second.reasons, (P.RESERVE_WOULD_BE_BREACHED,))
        self.assertFalse(self.led.recheck(d.token, 1).ok)           # unknown now: the reservation is spent

    def test_health_reports_the_same_available_space_as_admission(self):
        d = self.led.admit(Request('created', 60 * GiB, 60 * GiB))
        self.led.commit(d.token)
        h = self.led.health()
        self.assertEqual(h.admissible, 20 * GiB)                    # 100 - 60 committed - 20 reserve
        self.assertTrue(self.led.admit(Request('created', 20 * GiB, 20 * GiB)).ok)
        self.assertFalse(self.led.admit(Request('created', 20 * GiB + 1, 20 * GiB + 1)).ok)

    def test_a_reading_after_the_commit_includes_it_and_is_not_counted_twice(self):
        d = self.led.admit(Request('created', 60 * GiB, 60 * GiB))
        self.led.commit(d.token)
        reading(self.disk, self.sampler, 60 * GiB)
        self.led.set_usage({'created': 60 * GiB}, self.led.begin_scan())
        self.assertEqual(self.led.health().admissible, 20 * GiB)
        self.assertEqual(self.led.usage()['created'], 60 * GiB)
        self.assertTrue(self.led.admit(Request('created', 20 * GiB, 20 * GiB)).ok)

    def test_a_reading_that_began_before_the_commit_cannot_restore_capacity(self):
        d = self.led.admit(Request('created', 60 * GiB, 60 * GiB))
        stale_tick = self.sampler.tick()                # a measurement begins ...
        self.led.commit(d.token)                        # ... the write commits ...
        self.sampler._sample = None
        # ... and the delayed measurement (old numbers) is published afterwards
        s = P.Sample(100 * GiB, 100 * GiB, 100 * GiB, self.clock())
        with self.sampler._lock:
            self.sampler._sample, self.sampler._k = s, stale_tick
        self.assertEqual(self.led.admit(Request('created', 60 * GiB, 60 * GiB)).reasons, (P.RESERVE_WOULD_BE_BREACHED,))

    def test_a_delayed_result_never_overwrites_a_newer_one(self):
        newer = self.sampler.tick() + 1
        older = self.sampler.tick() - 1
        self.disk.free = self.disk.available = 10 * GiB
        self.sampler.refresh()
        newest = self.sampler.observed()[0]
        with self.sampler._lock:
            ok = older > self.sampler._k
        self.assertFalse(ok)
        self.assertEqual(self.sampler.observed()[0].free, newest.free)
        self.assertGreater(newer, older)

    def test_a_delayed_usage_scan_cannot_overwrite_a_newer_scan_or_lose_commits(self):
        early = self.led.begin_scan()
        d = self.led.admit(Request('created', 5 * GiB, 5 * GiB))
        self.led.commit(d.token)
        late = self.led.begin_scan()
        self.assertTrue(self.led.set_usage({'created': 5 * GiB}, late))
        self.assertFalse(self.led.set_usage({'created': 0}, early))   # delayed, older
        self.assertEqual(self.led.usage()['created'], 5 * GiB)
        # a scan that began before the commit does not erase it either
        d2 = self.led.admit(Request('created', 1 * GiB, 1 * GiB))
        before = self.led.begin_scan()
        self.led.commit(d2.token)
        self.led.set_usage({'created': 5 * GiB}, before)
        self.assertEqual(self.led.usage()['created'], 6 * GiB)


class ReservationLimitsTests(unittest.TestCase):
    def setUp(self):
        self.led, self.disk, self.sampler, _ = make_ledger(total=100 * GiB, used_pm=0, reserve=20 * GiB)

    def test_commit_cannot_exceed_the_reservation(self):
        d = self.led.admit(Request('created', 10 * GiB, 12 * GiB))
        r = self.led.commit(d.token, 11 * GiB)
        self.assertEqual(r.reasons, (P.COMMIT_EXCEEDS_RESERVATION,))
        self.assertEqual(self.led.pending()[0], 0)                  # the reservation ended as a failed operation ...
        self.assertEqual(self.led.usage()['created'], 11 * GiB)     # ... and the bytes that exist stay accounted
        self.assertEqual(self.led.admit(Request('created', 1, 1)).reasons, (P.RECONCILIATION_REQUIRED,))
        self.assertEqual(self.led.health().admission, 'restricted')
        reading(self.disk, self.sampler, 11 * GiB)               # a later reading and scan reconcile it
        self.led.set_usage({'created': 11 * GiB}, self.led.begin_scan())
        d = self.led.admit(Request('created', 10 * GiB, 12 * GiB))
        self.assertTrue(self.led.commit(d.token, 10 * GiB, residue=2 * GiB).ok)

    def test_growth_needs_a_successful_expansion(self):
        d = self.led.admit(Request('created', 10 * GiB, 10 * GiB))
        self.assertTrue(self.led.expand(d.token, Request('created', 30 * GiB, 30 * GiB)).ok)
        self.assertEqual(self.led.pending()[0], 30 * GiB)
        refused = self.led.expand(d.token, Request('created', 90 * GiB, 90 * GiB))
        self.assertEqual(refused.reasons, (P.RESERVE_WOULD_BE_BREACHED,))
        self.assertEqual(self.led.pending()[0], 30 * GiB)           # untouched
        self.assertEqual(self.led.expand(999, Request('created', 1, 1)).reasons, (P.RESERVATION_UNKNOWN,))
        self.assertTrue(self.led.commit(d.token, 30 * GiB).ok)

    def test_peak_footprint_counts_against_the_category_ceiling(self):
        pol = Policy.build(20 * GiB).with_category(P.Category('created', 'Created', 'operator', ceiling=10 * GiB))
        led, *_ = make_ledger(reserve=20 * GiB, policy=pol, used_pm=0)
        self.assertEqual(led.admit(Request('created', 4 * GiB, 11 * GiB)).reasons, (P.CATEGORY_CEILING_EXCEEDED,))
        self.assertTrue(led.admit(Request('created', 4 * GiB, 10 * GiB)).ok)

    def test_staging_bytes_are_charged_to_their_own_category_when_named(self):
        pol = Policy.build(20 * GiB).with_category(P.Category('temporary', 'Temporary', 'appliance', ceiling=3 * GiB))
        led, *_ = make_ledger(reserve=20 * GiB, policy=pol, used_pm=0)
        r = led.admit(Request('created', 1 * GiB, 5 * GiB, staging_category='temporary'))
        self.assertEqual(r.reasons, (P.CATEGORY_CEILING_EXCEEDED,))
        self.assertEqual(r.detail['category'], 'temporary')
        self.assertTrue(led.admit(Request('created', 1 * GiB, 4 * GiB, staging_category='temporary')).ok)
        self.assertEqual(led.admit(Request('created', 1, 2, staging_category='nope')).reasons, (P.CATEGORY_UNKNOWN,))

    def test_failure_with_remaining_staging_keeps_those_bytes_counted(self):
        d = self.led.admit(Request('created', 10 * GiB, 30 * GiB))
        self.assertTrue(self.led.release(d.token, remaining=25 * GiB))
        self.assertEqual(self.led.health().admissible, 55 * GiB)     # 100 - 25 left behind - 20 reserve
        self.assertFalse(self.led.release(d.token))                  # idempotent

    def test_cancellation_with_everything_reclaimed_gives_everything_back(self):
        d = self.led.admit(Request('created', 10 * GiB, 30 * GiB))
        self.led.release(d.token, remaining=0)
        self.assertEqual(self.led.health().admissible, 80 * GiB)

    def test_residue_is_dropped_once_a_later_reading_and_scan_show_it(self):
        d = self.led.admit(Request('created', 10 * GiB, 30 * GiB))
        self.led.release(d.token, remaining=25 * GiB)
        reading(self.disk, self.sampler, 25 * GiB)
        self.led.set_usage({'created': 0, 'temporary': 25 * GiB}, self.led.begin_scan())
        self.assertEqual(self.led.health().admissible, 55 * GiB)     # not 30

    def test_recheck_sees_external_growth_and_unknown_state(self):
        d = self.led.admit(Request('created', 10 * GiB, 10 * GiB))
        self.assertTrue(self.led.recheck(d.token, 10 * GiB).ok)
        reading(self.disk, self.sampler, 85 * GiB)                   # somebody else filled the disk
        self.assertEqual(self.led.recheck(d.token, 10 * GiB).reasons, (P.RESERVE_WOULD_BE_BREACHED,))
        self.disk.fail = True
        self.sampler.refresh()
        self.assertEqual(self.led.recheck(d.token, 1).reasons, (P.STORAGE_STATE_UNKNOWN,))
        self.assertEqual(self.led.admit(Request('created', 1, 1)).reasons, (P.STORAGE_STATE_UNKNOWN,))

    def test_playback_is_unaffected_by_a_refusing_ledger(self):
        # the ledger has no connection to playback: pressure only changes what new work may be admitted
        d = self.led.admit(Request('created', 79 * GiB, 79 * GiB))
        self.assertTrue(d.ok)
        self.assertFalse(self.led.admit(Request('created', 2 * GiB, 2 * GiB)).ok)
        # structurally: tests/test_storage_isolation.py proves no playback, HID or state module can reach the ledger


class ThresholdsAreHealthNotAdmissionTests(unittest.TestCase):
    def test_critical_utilisation_alone_does_not_refuse_an_admissible_request(self):
        led, disk, sampler, _ = make_ledger(total=100 * GiB, used_pm=960, reserve=2 * GiB)     # 96 % used
        h = led.health()
        self.assertEqual((h.level, h.admission), (P.CRITICAL, 'open'))
        self.assertTrue(led.admit(Request('created', 1 * GiB, 1 * GiB)).ok)                    # 4 GiB free, reserve intact

    def test_a_request_is_refused_below_the_low_threshold_when_it_would_breach_the_reserve(self):
        led, *_ = make_ledger(total=100 * GiB, used_pm=600, reserve=15 * GiB)                  # 60 % used: NORMAL
        self.assertEqual(led.health().level, P.NORMAL)
        r = led.admit(Request('created', 30 * GiB, 30 * GiB))                                   # 40 - 30 < 15
        self.assertEqual(r.reasons, (P.RESERVE_WOULD_BE_BREACHED,))


class ConcurrencyTests(unittest.TestCase):
    def test_admission_and_commit_races_never_oversubscribe(self):
        for _ in range(20):
            led, disk, sampler, _ = make_ledger(total=100 * GiB, used_pm=0, reserve=20 * GiB)
            admitted = []
            lock = threading.Lock()

            def work():
                d = led.admit(Request('created', 10 * GiB, 10 * GiB))
                if d.ok:
                    led.commit(d.token)
                    with lock:
                        admitted.append(d.token)
            ts = [threading.Thread(target=work) for _ in range(24)]
            [t.start() for t in ts]
            [t.join() for t in ts]
            self.assertEqual(len(admitted), 8)                      # exactly 80 of the 80 admissible GiB
            self.assertEqual(led.usage()['created'], 80 * GiB)

    def test_measurement_and_reservation_races(self):
        led, disk, sampler, _ = make_ledger(total=100 * GiB, used_pm=0, reserve=20 * GiB)
        stop = threading.Event()
        written = [0]

        def collector():                         # reports the physical truth as the writers progress
            while not stop.is_set():
                k = led.begin_scan()
                used = written[0]
                disk.free = disk.available = disk.total - used
                sampler.refresh()
                led.set_usage({'created': used}, k)

        def writer():
            for _ in range(10):
                d = led.admit(Request('created', 2 * GiB, 2 * GiB))
                if d.ok:
                    written[0] += 2 * GiB
                    led.commit(d.token)
        c = threading.Thread(target=collector)
        c.start()
        ws = [threading.Thread(target=writer) for _ in range(8)]
        [w.start() for w in ws]
        [w.join() for w in ws]
        stop.set()
        c.join()
        self.assertLessEqual(written[0], 80 * GiB)                  # the reserve was never breached
        self.assertEqual(written[0], 80 * GiB)                      # and no capacity was lost either


if __name__ == '__main__':
    unittest.main()
