"""V4.2 storage admission integration: the durable store, the USB cache and ONE ledger over ONE filesystem. The
filesystem reading is simulated where a test must control free space; the files, the transactions and the accounting
are real."""
import os
import threading
import time
import unittest

from cue.storage import policy as P
from cue.storage.ledger import Request
from cue.storage.policy import Category, Policy
from cue.store import errors as E
from cue.store.errors import StoreError
from cue.store.shared import Admission
from tests.rig import Rig as CacheRig, setlist
from tests.storerig import AssetSource, Rig, add_songs_and_setlist, audio, rd, sha

MIB = 1 << 20


class CacheHarness(CacheRig):
    def runTest(self):
        pass


def cache_harness(test):
    h = CacheHarness()
    h.setUp()
    test.addCleanup(h.tearDown)
    return h


class FakeFs:
    """A controllable `statvfs` reading of the filesystem the store lives on."""

    def __init__(self, total=1 << 30, available=1 << 30):
        self.total, self.available = total, available
        self.fail = False
        self.hook = None

    def __call__(self, path):
        if self.fail:
            raise OSError(5, 'simulated I/O error')
        if self.hook:
            self.hook()
        return P.Sample(self.total, self.available, self.available, time.monotonic())


class Base(unittest.TestCase):
    def make(self, reserve=1000, available=1 << 30, policy=None):
        self.fs = FakeFs(available=available)
        self.r = Rig(reserve=reserve, measure=self.fs, policy=policy)
        self.addCleanup(self.r.cleanup)
        self.shared, self.s, self.led = self.r.shared, self.r.store, self.r.shared.ledger
        return self


class LifecycleTests(Base):
    def test_every_write_is_admitted_and_its_actual_bytes_are_accounted_without_residue(self):
        self.make()
        self.s.commit_library(sources=[self.r.source(1, n=20000), self.r.source(2, n=9000)],
                              edit=add_songs_and_setlist([('a', 'A', 0), ('b', 'B', 1)]))
        self.assertEqual(self.led.pending()[0], 0)
        self.s.publish_build('show')
        self.assertEqual(self.led.pending()[0], 0)
        self.shared.collect()
        self.assertEqual(self.led.usage(), self.s.usage_by_category())            # the ledger equals the filesystem
        self.assertGreater(self.led.usage()['published'], 0)
        self.assertEqual(self.led.health().admission, 'open')

    def test_a_logical_reference_is_not_an_additional_physical_byte(self):
        self.make()
        data = audio(3, 20000)
        srcs = [AssetSource(self.r.file(f'{i}.wav', data), len(data), f'copy {i}') for i in range(4)]
        self.s.commit_library(sources=srcs)
        self.shared.collect()
        objects = self.s.usage_by_category()['created']
        self.assertLess(objects, 3 * 20480)                                        # one 20 KiB object plus metadata
        self.assertEqual(len(self.s.snapshot().objects), 1)

    def test_the_peak_footprint_includes_metadata_and_staging(self):
        self.make()
        seen = {}
        orig = self.led.admit

        def spy(req):
            d = orig(req)
            seen.setdefault('reqs', []).append(req)
            return d
        self.led.admit = spy
        self.s.commit_library(sources=[self.r.source(1, n=10000)])
        req = seen['reqs'][0]
        self.assertGreater(req.final_bytes, 12288)                                 # object plus catalog growth, in whole blocks
        self.assertGreater(req.peak_bytes - req.final_bytes, 8192)                 # temporary catalog and intent
        self.assertEqual(req.staging_category, 'temporary')

    def test_admission_refuses_before_anything_is_written(self):
        self.make(reserve=10 * MIB, available=10 * MIB + 1000)
        with self.assertRaises(StoreError) as c:
            self.s.commit_library(sources=[self.r.source(1, n=50000)])
        self.assertEqual(c.exception.code, E.STORAGE_REFUSED)
        self.assertIn(P.RESERVE_WOULD_BE_BREACHED, c.exception.detail['reasons'])
        self.assertEqual(os.listdir(os.path.join(self.r.root, 'staging')), [])
        self.assertEqual(os.listdir(os.path.join(self.r.root, 'pending')), [])
        self.assertEqual(os.listdir(os.path.join(self.r.root, 'objects')), [])
        self.assertEqual(self.led.pending()[0], 0)
        self.assertEqual(self.s.snapshot().generation, 0)

    def test_an_unknown_filesystem_state_is_never_read_as_free_space(self):
        self.make()
        self.fs.fail = True
        with self.assertRaises(StoreError) as c:
            self.s.commit_library(sources=[self.r.source(1)])
        self.assertIn(P.STORAGE_STATE_UNKNOWN, c.exception.detail['reasons'])
        self.assertEqual(self.s.snapshot().generation, 0)

    def test_a_category_ceiling_is_honoured_and_no_speculative_ceiling_is_applied_by_default(self):
        self.make()                                                                # default: no ceiling anywhere
        self.s.commit_library(sources=[self.r.source(1, n=200000)])
        pol = Policy.build(1000).with_category(Category('created', 'Created', 'operator', ceiling=40000))
        self.make(policy=pol)
        with self.assertRaises(StoreError) as c:
            self.s.commit_library(sources=[self.r.source(1, n=200000)])
        self.assertIn(P.CATEGORY_CEILING_EXCEEDED, c.exception.detail['reasons'])

    def test_external_growth_during_a_stream_stops_the_write_safely_and_cleans_up(self):
        self.make(reserve=MIB, available=64 * MIB)
        big = 6 * MIB

        class Source:
            def __init__(self, fs):
                self.left, self.fs = big, fs

            def read(self, n):
                n = min(n, self.left)
                self.left -= n
                if self.left < 2 * MIB:
                    self.fs.available = MIB // 2                                   # something else filled the disk
                return b'\x05' * n
        with self.assertRaises(StoreError) as c:
            self.s.commit_library(sources=[AssetSource(Source(self.fs), big, 'Big.wav')])
        self.assertIn(c.exception.code, (E.STORAGE_REFUSED,))
        self.assertEqual(os.listdir(os.path.join(self.r.root, 'staging')), [])
        self.assertEqual(os.listdir(os.path.join(self.r.root, 'objects')), [])
        self.assertEqual(self.led.pending()[0], 0)
        self.assertEqual(self.s.snapshot().generation, 0)

    def test_expansion_is_explicit_when_the_catalog_outgrows_its_estimate(self):
        self.make()
        calls = []
        orig = self.led.expand
        self.led.expand = lambda t, r: (calls.append(r), orig(t, r))[1]

        def edit(lib, new):
            from tests.storerig import _with_song, one_cue_song
            from cue.domain.model import Setlist
            for i in range(60):
                lib = _with_song(lib, one_cue_song(f'song-{i:03d}-' + 'x' * 100, 'S' * 100, new[0].asset_id))
            return lib
        self.s.commit_library(sources=[self.r.source(1)], edit=edit)
        self.assertTrue(calls)                                                     # grew past the estimate: expanded, not exceeded
        self.assertEqual(self.led.pending()[0], 0)
        self.shared.collect()
        self.assertEqual(self.led.admit(Request('created', 1, 1)).ok, True)


class UnresolvedAccountingTests(Base):
    def test_unresolved_residue_stops_an_admitted_write_until_authoritatively_reconciled(self):
        self.make()
        other = self.led.admit(Request('created', 10, 10))
        state = {}

        def hook(name):
            if name == 'object.staged' and not state:
                state['x'] = self.led.release(other.token, remaining=10 ** 6)       # some other operation's unknown residue
        self.s.fault = hook
        self.s.objects.fault = hook
        with self.assertRaises(StoreError) as c:
            self.s.commit_library(sources=[self.r.source(1)])
        self.assertEqual(c.exception.code, E.STORAGE_REFUSED)
        self.assertEqual(c.exception.detail['reasons'], [P.RECONCILIATION_REQUIRED])
        self.assertEqual(self.s.snapshot().generation, 0)                          # nothing committed past unresolved accounting
        self.assertEqual(os.listdir(os.path.join(self.r.root, 'staging')), [])
        self.s.fault = self.s.objects.fault = lambda n: None
        with self.assertRaises(StoreError) as c:                                   # new admission uses the same accounting
            self.s.commit_library(sources=[self.r.source(1)])
        self.assertEqual(c.exception.detail['reasons'], [P.RECONCILIATION_REQUIRED])
        self.fs.available = (1 << 30) - 10 ** 6                                    # the residue is real: physical reading
        self.shared.collect()                                                      # a reading AND a scan that began later
        self.assertEqual(self.s.commit_library(sources=[self.r.source(1)]).generation, 1)

    def test_a_failed_operation_accounts_the_residue_it_left_in_each_category(self):
        self.make()
        calls = []
        orig = self.led.release

        def spy(token, remaining=0, residue=None):
            calls.append((remaining, residue))
            return orig(token, remaining, residue)
        self.led.release = spy
        # an undeletable staging directory is residue in `temporary`
        import stat
        hook_state = {}

        def hook(name):
            if name == 'object.staged' and not hook_state:
                hook_state['dir'] = os.path.join(self.r.root, 'staging', os.listdir(os.path.join(self.r.root, 'staging'))[0])
                os.mkdir(os.path.join(hook_state['dir'], 'locked'))
                with open(os.path.join(hook_state['dir'], 'locked', 'f'), 'wb') as fh:
                    fh.write(b'x' * 5000)
                os.chmod(os.path.join(hook_state['dir'], 'locked'), stat.S_IRUSR | stat.S_IXUSR)
                raise OSError(5, 'simulated failure after staging')
        self.s.fault = hook
        self.s.objects.fault = hook
        try:
            with self.assertRaises(StoreError):
                self.s.commit_library(sources=[self.r.source(1)])
            residue = calls[-1][1]
            self.assertGreater(residue.get('temporary', 0), 0)
            self.assertNotIn('created', residue)
            self.assertGreater(self.led.usage().get('temporary', 0), 0)           # still accounted, never free space
        finally:
            os.chmod(os.path.join(hook_state['dir'], 'locked'), 0o700)


class SharedFilesystemTests(Base):
    def test_cache_and_store_report_disjoint_categories_and_identical_audio_is_two_physical_copies(self):
        self.make()
        cr = cache_harness(self)
        data = audio(5, 30000)
        # the same audio in a cache generation and in the store: two files, two physical copies
        res = cr.import_and_activate({'01_a.wav': data})
        self.shared.register_cache(cr.store)
        self.s.commit_library(sources=[AssetSource(self.r.file('a.wav', data), len(data), 'a.wav')])
        self.shared.collect()
        usage = self.led.usage()
        self.assertEqual(usage['usb_cache'], cr.store.usage())
        self.assertEqual(usage['created'], self.s.usage_by_category()['created'])
        self.assertGreaterEqual(usage['created'] + usage['usb_cache'], 2 * 30000)    # both copies exist physically
        self.assertEqual(sum(usage.values()), cr.store.usage() + sum(self.s.usage_by_category().values()))

    def test_no_hardlink_or_coupling_weakens_independent_eviction(self):
        self.make()
        cr = cache_harness(self)
        data = audio(6, 30000)
        cr.import_and_activate({'01_a.wav': data})
        self.s.commit_library(sources=[AssetSource(self.r.file('a.wav', data), len(data), 'a.wav')])
        obj = os.path.join(self.r.root, 'objects', sha(data))
        self.assertEqual(os.stat(obj).st_nlink, 1)
        for n in range(4):                                                         # the cache evicts the content ...
            cr.import_and_activate(setlist(n))
        self.assertEqual(rd(obj), data)                                           # ... the store's copy is untouched
        self.assertEqual(self.s.verify(), [])

    def test_a_cache_import_and_a_store_transaction_cannot_write_at_the_same_time(self):
        self.make()
        entered, release, order = threading.Event(), threading.Event(), []

        def cache_writer():
            with self.shared.cache_write(4096) as adm:
                order.append('cache-in')
                entered.set()
                release.wait(10)
                order.append('cache-out')
                adm.finish([(4096, 0)])

        def store_writer():
            entered.wait(10)
            self.s.commit_library(sources=[self.r.source(1)])
            order.append('store')
        a, b = threading.Thread(target=cache_writer), threading.Thread(target=store_writer)
        a.start()
        b.start()
        time.sleep(0.3)
        self.assertEqual(order, ['cache-in'])                                     # the store transaction waits
        release.set()
        a.join(10)
        b.join(10)
        self.assertEqual(order, ['cache-in', 'cache-out', 'store'])

    def test_concurrent_admissions_cannot_oversubscribe_the_known_reservations(self):
        self.make(reserve=1000, available=100_000)
        results, gate = [], threading.Barrier(8)

        def worker():
            gate.wait()
            try:
                with Admission(self.shared, [Request('created', 30_000, 30_000)]) as adm:
                    results.append('in')
                    time.sleep(0.2)
                    adm.finish([(30_000, 0)])
            except StoreError as e:
                results.append(e.code)
        ts = [threading.Thread(target=worker) for _ in range(8)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(20)
        self.assertEqual(results.count('in'), 3)                                  # 3 x 30000 fit above the 1000 reserve
        self.assertEqual(results.count(E.STORAGE_REFUSED), 5)

    def test_a_store_that_is_not_ready_does_not_block_the_cache_and_playback_workflow(self):
        self.make()
        self.s.close()
        cr = cache_harness(self)
        res = cr.import_and_activate({'01_a.wav': audio(1, 4000)})
        self.assertEqual(res.outcome, 'ready')


if __name__ == '__main__':
    unittest.main()
