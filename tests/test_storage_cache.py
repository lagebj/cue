"""The USB cache is a category of the shared storage policy (ADR 0020, ADR 0007; spec 11.5, A22, A58).

Real temporary directories (isolated, small), fake free-space provider. SIMULATED storage: no SSD, no USB."""
import os
import unittest

from cue.cache import CacheFull
from cue.storage import policy as P
from cue.storage.ledger import Ledger, Request
from cue.storage.policy import Policy, Sampler
from tests.rig import MIB, Rig, setlist
from tests.storagerig import Clock


class CacheKeysKeepTheirMeaningTests(Rig):
    def test_the_policy_is_derived_from_the_existing_cache_keys_and_nothing_else(self):
        c = self.policy(max_total_bytes=20 * MIB, max_setlist_bytes=8 * MIB, min_free_bytes=3 * MIB)
        pol = Policy.from_cache(c)
        cat = pol.categories['usb_cache']
        self.assertEqual((pol.reserve_bytes, cat.ceiling, cat.item_ceiling), (3 * MIB, 20 * MIB, 8 * MIB))
        self.assertTrue(all(x.ceiling is None for k, x in pol.categories.items() if k not in ('usb_cache', 'timing', 'instruments')))   # none approved but ADR 0043's and ADR 0045's (50 GiB)
        self.assertEqual(pol.categories['timing'].ceiling, 1 << 30)       # a ceiling, never a reservation

    def test_the_cache_and_the_shared_rule_refuse_for_the_same_reasons_in_the_same_words(self):
        self.free[0] = 2 * MIB
        pol = self.policy(min_free_bytes=MIB)
        with self.assertRaises(CacheFull) as e:
            self.store.reserve(3 * MIB)
        self.assertIn(P.limit_shortfalls(self.store.usage(), self.free[0], 3 * MIB, pol.max_total_bytes,
                                         pol.min_free_bytes)[0], str(e.exception))

    def test_a_ledger_over_the_same_policy_agrees_with_the_cache_on_the_boundary(self):
        pol = Policy.from_cache(self.policy(max_total_bytes=64 * MIB, min_free_bytes=MIB))
        clock = Clock()
        s = Sampler('/sim', lambda p: P.Sample(1000 * MIB, 10 * MIB, 10 * MIB, clock()), clock)
        s.refresh()
        led = Ledger(pol, s)
        self.free[0] = 10 * MIB
        ok = 9 * MIB                                  # leaves exactly the 1 MiB reserve
        self.assertTrue(led.admit(Request('usb_cache', ok, ok)).ok)
        self.store.reserve(ok)                        # the cache admits the same amount
        led2 = Ledger(pol, s)
        self.assertFalse(led2.admit(Request('usb_cache', ok + 1, ok + 1)).ok)
        with self.assertRaises(CacheFull):
            self.store.reserve(ok + 1)

    def test_automatic_disposable_cleanup_is_unchanged_by_the_shared_policy(self):
        ids = [self.import_and_activate(setlist(s)).fingerprint for s in range(4)]
        self.assertEqual(sorted(self.listing('generations')), sorted(ids[2:]))      # active + previous only
        self.assertEqual(self.listing('staging'), [])


class BreakdownTests(Rig):
    def test_the_breakdown_separates_retained_obsolete_staging_and_measurement_bytes(self):
        self.import_and_activate(setlist(1))
        self.import_and_activate(setlist(2))
        b = self.store.breakdown()
        self.assertEqual(b['total'], self.store.usage())
        self.assertGreater(b['generations'], 0)
        self.assertEqual(b['obsolete'], 0)
        self.assertLessEqual(b['staging'], 4096)           # only the empty directory's own block
        self.assertEqual(b['temporary'], b['staging'] + b['measurements'] + b['obsolete'])
        stray = os.path.join(self.store.gen_root, 'f' * 64)
        os.makedirs(stray)
        with open(os.path.join(stray, 'x.bin'), 'wb') as f:
            f.write(b'x' * 8192)
        b2 = self.store.breakdown()
        self.assertGreaterEqual(b2['obsolete'], 8192)
        self.assertEqual(b2['disposable'], b2['staging'] + b2['obsolete'])
        self.assertEqual(b2['generations'], b['generations'])      # the retained generations are untouched by it

    def test_the_breakdown_never_changes_anything(self):
        self.import_and_activate(setlist(1))
        before = (self.listing('generations'), self.listing('staging'), self.store.usage())
        self.store.breakdown()
        self.assertEqual(before, (self.listing('generations'), self.listing('staging'), self.store.usage()))


if __name__ == '__main__':
    unittest.main()
