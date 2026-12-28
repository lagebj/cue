"""V4T T3 (PR 37 F04): a publication that pins timing is a timing-dependent commit, so it is judged against the SAME timing catalog
admission ceiling as every other timing commit, on the ACTUAL encoded projected catalog, before anything is written. Reduced-limit
boundaries through the real publication entry point; the constants themselves are asserted unchanged."""
import os
import unittest
from unittest import mock

from cue.domain import timing as T
from cue.store import errors as E
from cue.store import layout as L
from cue.store import timing_records as TR
from cue.store.errors import StoreError
from tests.pinrig import PinRig


class CeilingTests(unittest.TestCase):
    def setUp(self):
        self.r = PinRig()
        self.addCleanup(self.r.cleanup)
        self.rec = self.r.approved('alpha', 0)
        self.pin = self.r.pin(self.rec)

    @property
    def st(self):
        return self.r.store

    def catalog_size(self):
        return os.path.getsize(os.path.join(self.r.root, 'catalog.json'))

    def with_ceiling(self, n):
        return mock.patch.object(T, 'CATALOG_ADMISSION_CEILING_BYTES', n)

    def refused(self, ceiling):
        before = self.r.state()
        with self.with_ceiling(ceiling), self.assertRaises(StoreError) as c:
            self.r.publish(self.pin)
        self.assertEqual(c.exception.code, E.TIMING_BOUND_EXCEEDED)
        self.assertEqual(c.exception.detail['constraint'], TR.CATALOG_ADMISSION_CEILING)
        self.assertEqual(c.exception.detail['limit'], ceiling)
        self.assertEqual(self.r.state(), before, 'no manifest, pending intent, generation or selection changed')
        self.assertEqual(self.st.snapshot().pending, ())
        return c.exception.detail['bytes']

    def test_the_constants_are_unchanged(self):
        self.assertEqual(T.CATALOG_ADMISSION_CEILING_BYTES, 16 << 20)
        self.assertEqual(L.MAX_CATALOG_BYTES if hasattr(L, 'MAX_CATALOG_BYTES') else 32 << 20, 32 << 20)

    def test_publication_is_exactly_admitted_at_the_ceiling_and_refused_one_byte_beyond(self):
        n = self.refused(1)                                           # the measured size of the projected catalog, from the refusal itself
        self.assertGreater(n, self.catalog_size())
        self.refused(n - 1)
        with self.with_ceiling(n):
            bid = self.r.publish(self.pin)
        self.assertEqual(self.catalog_size(), n)
        self.assertEqual(len(self.st.published_build(bid).pins), 1)

    def test_an_already_oversized_catalog_is_not_silently_enlarged_by_a_pinned_publication(self):
        self.refused(self.catalog_size() - 100)                       # the retained catalog is already beyond the (reduced) ceiling

    def test_timing_independent_publication_keeps_its_previous_behaviour_under_the_same_ceiling(self):
        with self.with_ceiling(1):
            bid = self.r.publish()
        self.assertEqual(self.st.published_build(bid).pins, ())

    def test_the_ceiling_check_precedes_the_manifest_the_intent_and_every_write(self):
        from tests.storerig import Recorder
        rec = Recorder()
        self.st.fault = rec
        self.st.objects.fault = rec
        with self.with_ceiling(1), self.assertRaises(StoreError):
            self.r.publish(self.pin)
        self.assertEqual([b for b in rec.boundaries() if 'staging' in str(b) or 'intent' in str(b) or 'build' in str(b)], [])
        self.assertEqual(os.listdir(os.path.join(self.r.root, 'pending')), [])


if __name__ == '__main__':
    unittest.main()
