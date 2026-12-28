"""F06 (PR 30 remediation): storage and media work that blocks (a stalled device scan, a stalled filesystem, a stalled
synchronisation) never holds the controller arbitration lock. While such work is blocked, status, the authoritative
snapshot, physical STOP and a second controller all answer promptly, and confirmation semantics are unchanged.
Simulation only: the stalls are injected events, not hardware."""
import threading
import time
import unittest

from cue.modes import Mode
from tests.controllerrig import SimulatedController
from tests.test_backup_controller import Wired

PROMPT = 1.0        # seconds: far below any stall used here, far above a quick in-memory answer


def prompt(test, fn, what):
    t0 = time.monotonic()
    out = fn()
    test.assertLess(time.monotonic() - t0, PROMPT, f'{what} was not prompt while storage work was blocked')
    return out


class Stall:
    def __init__(self):
        self.entered, self.release = threading.Event(), threading.Event()

    def block(self):
        self.entered.set()
        self.release.wait(10)


class ResponsivenessTests(unittest.TestCase):
    def setUp(self):
        self.w = Wired(spare=True)
        self.addCleanup(self.w.close)
        self.stall = Stall()
        self.addCleanup(self.stall.release.set)
        self.other = SimulatedController(self.w.core)
        self.other.connect()

    def assert_the_appliance_stays_responsive(self):
        r = prompt(self, lambda: self.other.send('inspect.status'), 'inspect.status')
        self.assertEqual(r.outcome, 'accepted')
        prompt(self, lambda: self.w.core.snapshot(self.other.session), 'the authoritative snapshot')
        prompt(self, lambda: self.w.app.execute('stop'), 'physical STOP')
        prompt(self, lambda: self.w.app.snapshot(), 'the application snapshot')
        r = prompt(self, lambda: self.other.send('inspect.backup_status'), 'inspect.backup_status')
        self.assertEqual(r.outcome, 'accepted')

    def in_thread(self, fn):
        out = {}
        t = threading.Thread(target=lambda: out.setdefault('r', fn()), daemon=True)
        t.start()
        self.addCleanup(t.join, 5)
        return out, t

    def test_a_stalled_device_scan_during_the_prepare_confirmation_never_holds_the_lock(self):
        mid = self.w.media_id(prepared=False)
        real = self.w.l.system.scan
        self.w.l.system.scan = lambda: (self.stall.block(), real())[1]
        out, t = self.in_thread(lambda: self.w.c.send('media.prepare', {'media_id': mid}))
        self.assertTrue(self.stall.entered.wait(3))
        self.assert_the_appliance_stays_responsive()
        self.stall.release.set()
        t.join(5)
        self.assertEqual(out['r'].reason, 'CONFIRMATION_REQUIRED')          # confirmation semantics are unchanged

    def test_an_unresponsive_scan_is_refused_in_bounded_time_and_changes_nothing(self):
        mid = self.w.media_id(prepared=False)
        self.w.provider.observe_timeout = 0.2
        self.w.l.system.scan = lambda: (self.stall.block(), [])[1]
        t0 = time.monotonic()
        r = self.w.c.send('media.prepare', {'media_id': mid})
        self.assertLess(time.monotonic() - t0, PROMPT)
        self.assertEqual((r.outcome, r.reason), ('rejected', 'STORAGE_UNRESPONSIVE'))
        self.assertEqual(self.w.l.system.devices['sdc'].partitions, self.w.stick.partitions)   # nothing was formatted
        self.stall.release.set()

    def test_a_stalled_filesystem_during_a_running_backup_leaves_the_controller_responsive_and_stop_available(self):
        l = self.w.l
        l.service.fault = lambda n: self.stall.block() if n == 'archive.chunk.done' else None
        mid = self.w.media_id()
        plan = self.w.c.send('inspect.backup_plan', {'profile': 'full', 'media_id': mid, 'setlist_id': 'show'}).result
        p = {'profile': 'full', 'media_id': mid, 'review_id': plan['plan'], 'setlist_id': 'show'}
        res = self.w.c.confirm('storage.backup', p, expect=self.w.rev())
        self.assertEqual(res.outcome, 'in_progress')
        self.assertTrue(self.stall.entered.wait(3))
        self.assert_the_appliance_stays_responsive()
        r = self.other.send('inspect.transaction')
        self.assertEqual(r.result['transaction']['state'], 'running')
        self.stall.release.set()
        self.assertEqual(self.w.wait()['state'], 'succeeded')

    def test_a_stalled_synchronisation_during_release_never_holds_the_lock(self):
        self.w.l.backup('full', entity_ids=['s1']) if False else None
        mid = self.w.media_id()
        real = self.w.l.system.sync_volume
        self.w.l.system.sync_volume = lambda fd: (self.stall.block(), real(fd))[1]
        out, t = self.in_thread(lambda: self.w.c.send('media.release', {'media_id': mid}))
        self.assertTrue(self.stall.entered.wait(3))
        self.assert_the_appliance_stays_responsive()
        self.stall.release.set()
        t.join(5)
        self.assertEqual(out['r'].outcome, 'accepted')
        self.assertTrue(out['r'].result['synchronised'])

    def test_a_stalled_restore_plan_read_never_holds_the_lock(self):
        mid = self.w.media_id()
        real = self.w.l.system.scan
        self.w.l.system.scan = lambda: (self.stall.block(), real())[1]
        out, t = self.in_thread(lambda: self.w.c.send('inspect.archives', {'media_id': mid}))
        self.assertTrue(self.stall.entered.wait(3))
        self.assert_the_appliance_stays_responsive()
        self.stall.release.set()
        t.join(5)

    def test_physical_stop_is_never_delayed_by_a_blocked_storage_transaction_during_playback_refusal(self):
        l = self.w.l
        l.service.fault = lambda n: self.stall.block() if n == 'archive.chunk.done' else None
        mid = self.w.media_id()
        plan = self.w.c.send('inspect.backup_plan', {'profile': 'full', 'media_id': mid, 'setlist_id': 'show'}).result
        p = {'profile': 'full', 'media_id': mid, 'review_id': plan['plan'], 'setlist_id': 'show'}
        self.w.c.confirm('storage.backup', p, expect=self.w.rev())
        self.assertTrue(self.stall.entered.wait(3))
        t0 = time.monotonic()
        self.w.app.execute('go')                 # playback is not started while a storage transaction is running, or it is
        self.w.app.execute('stop')               # and STOP is prompt either way
        self.assertLess(time.monotonic() - t0, PROMPT)
        self.stall.release.set()


class ArchivalAndObservationTests(unittest.TestCase):
    """R07: archival and physical reclamation run as the bounded storage job; the controller lock is held for admission only."""

    def setUp(self):
        self.w = Wired(setlist=False, spare=True)
        self.addCleanup(self.w.close)
        self.stall = Stall()
        self.addCleanup(self.stall.release.set)
        self.other = SimulatedController(self.w.core)
        self.other.connect()

    check = ResponsivenessTests.assert_the_appliance_stays_responsive

    def start_archive(self, arm=None):
        self.w.backup('performance', entity_ids=['s1'])
        if arm:
            arm()
        rv = self.w.c.send('inspect.storage_review', {'disposition': 'archive', 'entity_ids': ['s1']}).result
        p = {'entity_ids': ['s1'], 'review_id': rv['review']}
        first = self.w.c.send('storage.archive', p, expect=self.w.rev())
        t0 = time.monotonic()
        res = self.w.c.send('storage.archive', p, expect=self.w.rev(), confirmation=first.result['confirmation_token'])
        self.assertLess(time.monotonic() - t0, PROMPT)               # admission returns at once
        return res

    def assert_other_permitted_operations(self):
        self.assertEqual(prompt(self, lambda: self.other.send('inspect.storage_review',
                          {'disposition': 'archive', 'entity_ids': ['s2']}), 'a review').outcome, 'accepted')
        busy = prompt(self, lambda: self.other.send('storage.reconcile', {'media_id': self.w.media_id()}), 'a second storage op')
        self.assertEqual(busy.outcome, 'rejected')                    # mutual exclusion is preserved, and prompt

    def test_a_blocked_metadata_commit_does_not_hold_the_controller_lock(self):
        store = self.w.l.r.store
        real = store.archive_songs
        store.archive_songs = lambda *a, **k: (self.stall.block(), real(*a, **k))[1]
        res = self.start_archive()
        self.assertEqual(res.outcome, 'in_progress')
        self.assertTrue(self.stall.entered.wait(3))
        self.check()
        self.assert_other_permitted_operations()
        self.assertEqual(self.other.send('inspect.transaction').result['transaction']['state'], 'running')
        self.stall.release.set()
        self.assertEqual(self.w.wait()['state'], 'succeeded')
        self.assertNotIn('s1', [s.song_id for s in self.w.l.r.store.snapshot().library.songs])

    def test_blocked_physical_reclamation_does_not_hold_the_controller_lock(self):
        store = self.w.l.r.store
        real = store._reclaim_after_commit

        def arm():
            store._reclaim_after_commit = lambda *a, **k: (self.stall.block(), real(*a, **k))[1]
        res = self.start_archive(arm)
        self.assertEqual(res.outcome, 'in_progress')
        self.assertTrue(self.stall.entered.wait(3))          # the metadata is committed; the bytes are being reclaimed
        self.check()
        self.assert_other_permitted_operations()
        self.stall.release.set()
        self.assertEqual(self.w.wait()['state'], 'succeeded')

    def test_the_archive_job_does_not_run_under_the_arbitration_lock_at_all(self):
        store = self.w.l.r.store
        seen = {}
        real = store.archive_songs

        def probe(*a, **k):
            seen['free'] = self.w.app._lock.acquire(timeout=1.0)   # the one arbitration lock; free once admission returns
            if seen['free']:
                self.w.app._lock.release()
            return real(*a, **k)
        store.archive_songs = probe
        self.start_archive()
        self.w.wait()
        self.assertIs(seen.get('free'), True)

    def test_a_permanently_stalled_observation_never_accumulates_workers(self):
        mid = self.w.media_id()
        self.w.provider.observe_timeout = 0.05
        self.w.l.system.scan = lambda: (self.stall.block(), [])[1]
        base = threading.active_count()
        before = len([t for t in threading.enumerate() if t.name == 'cue-media-observe'])
        results = [self.w.l.service.observe_media(mid, 0.02) for _ in range(40)]
        self.assertTrue(all(r == self.w.l.service.UNRESPONSIVE for r in results))
        workers = [t for t in threading.enumerate() if t.name == 'cue-media-observe']
        self.assertLessEqual(len(workers) - before, self.w.l.service.OBSERVE_WORKERS)
        self.assertLessEqual(threading.active_count() - base, self.w.l.service.OBSERVE_WORKERS)
        t0 = time.monotonic()
        self.assertEqual(self.w.l.service.observe_media(mid, 5), self.w.l.service.UNRESPONSIVE)   # saturated: immediate refusal
        self.assertLess(time.monotonic() - t0, PROMPT)
        self.stall.release.set()

    def test_the_observer_recovers_when_the_device_answers_again(self):
        mid = self.w.media_id()
        real = self.w.l.system.scan
        self.w.l.system.scan = lambda: (self.stall.block(), real())[1]
        for _ in range(5):
            self.w.l.service.observe_media(mid, 0.02)
        self.stall.release.set()
        self.w.l.system.scan = real
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            got = self.w.l.service.observe_media(mid, 1.0)
            if got != self.w.l.service.UNRESPONSIVE:
                break
            time.sleep(0.02)
        self.assertNotEqual(got, self.w.l.service.UNRESPONSIVE)

    def test_a_stalled_observation_through_the_controller_is_refused_promptly_and_repeatably(self):
        mid = self.w.media_id(prepared=False)
        self.w.provider.observe_timeout = 0.05
        self.w.l.system.scan = lambda: (self.stall.block(), [])[1]
        for _ in range(10):
            r = prompt(self, lambda: self.w.c.send('media.prepare', {'media_id': mid}), 'a repeated prepare request')
            self.assertEqual((r.outcome, r.reason), ('rejected', 'STORAGE_UNRESPONSIVE'))
        self.assertLessEqual(self.w.l.service._observers, self.w.l.service.OBSERVE_WORKERS)
        self.check()
        self.stall.release.set()


if __name__ == '__main__':
    unittest.main()
