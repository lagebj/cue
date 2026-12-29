"""V4T T4 remediation F04 (PR 38): the timing scope a snapshot exposes is recursively immutable.

Review reproduction: the nested song-to-revision mapping of `Snapshot.build_timing` was a plain dict shared with the build-support cache;
clearing it made the inventory reclassify pinned documents as editable. A snapshot is a lock-free, immutable read model: no consumer can
change it, the cache behind it, a later snapshot or an inventory built from it."""
import unittest
from dataclasses import FrozenInstanceError

from tests.coveragerig import CoverageRig


class Base(unittest.TestCase):
    def setUp(self):
        self.r = CoverageRig()
        self.addCleanup(self.r.cleanup)
        self.rec = self.r.approved('alpha', 0)
        self.bid = self.r.publish(self.r.pin(self.rec))

    def snap(self):
        return self.r.store.snapshot()


class ImmutabilityTests(Base):
    def test_the_song_to_revision_mapping_cannot_be_mutated(self):
        entries, pins = self.snap().build_timing[self.bid]
        for mutate in (lambda: entries.clear(), lambda: entries.__setitem__('alpha', 'x'), lambda: entries.pop('alpha'),
                       lambda: entries.update({'z': 'y'}), lambda: entries.__delitem__('alpha')):
            with self.assertRaises((TypeError, AttributeError)):
                mutate()
        self.assertEqual(dict(entries)['alpha'], self.r.lib().song('alpha').revisions[-1].revision_id)

    def test_the_outer_mapping_and_the_pins_cannot_be_mutated(self):
        bt = self.snap().build_timing
        with self.assertRaises(TypeError):
            bt['x'] = ({}, ())
        with self.assertRaises(TypeError):
            del bt[self.bid]
        entries, pins = bt[self.bid]
        self.assertIsInstance(pins, tuple)
        with self.assertRaises(AttributeError):
            pins.append(None)
        with self.assertRaises(FrozenInstanceError):
            pins[0].revision_digest = 'f' * 64

    def test_the_snapshot_itself_is_frozen(self):
        with self.assertRaises(Exception):
            self.snap().build_timing = {}

    def test_an_attempted_mutation_cannot_change_the_build_support_cache_or_the_inventory(self):
        before = self.r.entry()
        entries, _ = self.snap().build_timing[self.bid]
        with self.assertRaises((TypeError, AttributeError)):
            entries.clear()
        self.r.store._publish_snapshot()                                 # rebuilt from the build-support cache
        again = self.r.entry()
        self.assertEqual((again.playback_fp, again.editable_fp, again.assets), (before.playback_fp, before.editable_fp, before.assets))
        self.assertEqual(dict(self.snap().build_timing[self.bid][0])['alpha'], self.r.lib().song('alpha').revisions[-1].revision_id)

    def test_a_previously_obtained_snapshot_keeps_its_state_after_a_later_transaction(self):
        old = self.snap()
        old_scope = {b: (dict(e), tuple(p)) for b, (e, p) in old.build_timing.items()}
        later = self.r.publish(self.r.pin(self.r.approved('alpha', 1)))
        new = self.snap()
        self.assertIn(later, new.build_timing)
        self.assertNotIn(later, old.build_timing)
        self.assertEqual({b: (dict(e), tuple(p)) for b, (e, p) in old.build_timing.items()}, old_scope)

    def test_two_snapshots_never_share_a_mutable_structure(self):
        a = self.snap().build_timing[self.bid][0]
        self.r.store._publish_snapshot()
        b = self.snap().build_timing[self.bid][0]
        for m in (a, b):
            with self.assertRaises((TypeError, AttributeError)):
                m.clear()


if __name__ == '__main__':
    unittest.main()
