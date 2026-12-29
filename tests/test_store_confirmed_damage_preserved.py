"""V4T T4 (PR 37 carry-forward): a verification that cannot be performed never erases damage that was already CONFIRMED.

Observed defect: two retained builds depend on one timing document; both are prepared; the document is removed; both correctly become
damaged and lose preparation; a later `verify()` cannot read the object (`OBJECT_UNREADABLE`) and the global bad-digest map was replaced
wholesale, so both builds were downgraded from `damaged` to `unverified`. Playback and collection stayed blocked, but the diagnosis was
lost. An inconclusive observation now never replaces a confirmed finding; only a conclusive one (the content verifies, or is confirmed
bad again) does; a repair never restores preparation. Real temporary store; no new persistence; no hot-path I/O."""
import os
import shutil
import unittest

from cue.store import errors as E
from cue.store.errors import StoreError
from tests.pinrig import PinRig


class Base(unittest.TestCase):
    def setUp(self):
        self.r = PinRig()
        self.addCleanup(self.r.cleanup)
        self.rec = self.r.approved('alpha', 0)
        self.a = self.r.publish(self.r.pin(self.rec))
        self.b = self.r.publish(self.r.pin(self.rec))
        self.c = self.r.publish()
        for bid in (self.a, self.b, self.c):
            self.st.prepare(bid)
        self.doc = self.rec.profile_digest

    @property
    def st(self):
        return self.r.store

    def path(self, digest):
        return os.path.join(self.r.root, 'objects', digest)

    def unreadable(self, *digests):
        real = self.st.objects.verify
        self.st.objects.verify = lambda d, size=None: E.OBJECT_UNREADABLE if d in digests else real(d, size)
        self.addCleanup(setattr, self.st.objects, 'verify', real)

    def states(self):
        return [self.st.readiness(x)[0] for x in (self.a, self.b, self.c)]

    def damage_the_shared_document(self):
        self.keep = os.path.join(self.r.tmp, 'keep')
        shutil.copy2(self.path(self.doc), self.keep)
        os.unlink(self.path(self.doc))
        with self.assertRaises(StoreError):
            self.st.prepare(self.a)
        self.assertEqual(self.states(), ['damaged', 'damaged', 'prepared'])


class ConfirmedDamageSurvivesUnavailableVerificationTests(Base):
    def test_a_later_unreadable_verification_does_not_downgrade_either_build(self):
        self.damage_the_shared_document()
        self.unreadable(self.doc)
        found = self.st.verify()
        self.assertEqual(self.states(), ['damaged', 'damaged', 'prepared'])
        self.assertTrue(all(self.st.readiness(x)[1] for x in (self.a, self.b)))
        self.assertNotIn(('VERIFICATION_UNAVAILABLE',), [self.st.readiness(x)[1] for x in (self.a, self.b)])
        self.assertTrue(any(self.a in str(f) for f in found) and any(self.b in str(f) for f in found), [str(f) for f in found])

    def test_the_confirmed_code_is_still_the_reported_reason(self):
        self.damage_the_shared_document()
        self.unreadable(self.doc)
        self.st.verify()
        for x in (self.a, self.b):
            self.assertIn(E.OBJECT_MISSING, self.st.readiness(x)[1])                 # the confirmed cause is still the reported one
            self.assertNotIn('VERIFICATION_UNAVAILABLE', self.st.readiness(x)[1])

    def test_repeated_unavailable_verifications_stay_damaged(self):
        self.damage_the_shared_document()
        self.unreadable(self.doc)
        for _ in range(3):
            self.st.verify()
            self.assertEqual(self.states(), ['damaged', 'damaged', 'prepared'])

    def test_an_unavailable_observation_during_preparation_does_not_downgrade_either(self):
        self.damage_the_shared_document()
        self.unreadable(self.doc)
        with self.assertRaises(StoreError):
            self.st.prepare(self.b)
        self.assertEqual(self.states(), ['damaged', 'damaged', 'prepared'])

    def test_playback_and_collection_stay_refused(self):
        self.damage_the_shared_document()
        self.unreadable(self.doc)
        self.st.verify()
        for bid in (self.a, self.b):
            with self.assertRaises(StoreError) as c:
                self.st.playback_plan(bid)
            self.assertIn(c.exception.code, (E.PLAYBACK_NOT_READY, E.PLAYBACK_UNSUPPORTED))   # a pinned build is also unsupported
        report = self.st.collect()
        self.assertEqual(report.objects_removed, 0)
        self.assertTrue(self.st.snapshot().roots.get(self.doc))             # the damaged document is still a retention root

    def test_the_confirmed_state_survives_a_snapshot_rebuild(self):
        self.damage_the_shared_document()
        self.unreadable(self.doc)
        self.st.verify()
        snap = self.st.snapshot()
        self.assertEqual({b: snap.readiness[b][0] for b in (self.a, self.b)}, {self.a: 'damaged', self.b: 'damaged'})
        self.st.recover()                                                    # structural re-inspection must not forget it either
        self.assertEqual(self.states()[:2], ['damaged', 'damaged'])


class IndependentObjectsTests(Base):
    def test_one_object_damaged_and_another_unavailable_is_still_damaged(self):
        self.damage_the_shared_document()
        other = self.rec.revision_digest
        self.unreadable(other)
        self.st.verify()
        self.assertEqual(self.states(), ['damaged', 'damaged', 'prepared'])

    def test_a_merely_unavailable_object_without_prior_damage_is_unverified_not_damaged(self):
        self.unreadable(self.doc)
        self.st.verify()
        self.assertEqual(self.st.readiness(self.a), ('unverified', ('VERIFICATION_UNAVAILABLE',)))
        self.assertEqual(self.st.readiness(self.b), ('unverified', ('VERIFICATION_UNAVAILABLE',)))
        self.assertEqual(self.st.readiness(self.c)[0], 'prepared')          # an unrelated, clean build is untouched

    def test_an_unrelated_unavailable_object_does_not_erase_known_damage(self):
        self.damage_the_shared_document()
        unrelated = next(d for d in self.st.catalog.objects if d not in (self.rec.profile_digest, self.rec.revision_digest))
        self.unreadable(unrelated)
        self.st.verify()
        self.assertEqual(self.st.readiness(self.a)[0], 'damaged')
        self.assertEqual(self.st.readiness(self.b)[0], 'damaged')

    def test_damage_to_one_document_does_not_leak_to_a_build_that_does_not_depend_on_it(self):
        self.damage_the_shared_document()
        self.unreadable(self.doc)
        self.st.verify()
        self.assertNotEqual(self.st.readiness(self.c)[0], 'damaged')


class RepairTests(Base):
    def test_authoritative_verification_of_repaired_content_clears_the_damage_but_not_preparation(self):
        self.damage_the_shared_document()
        self.unreadable(self.doc)
        self.st.verify()
        self.assertEqual(self.states()[:2], ['damaged', 'damaged'])
        # stop injecting; the operator restores the file; a conclusive verification resolves the finding
        del self.st.objects.verify
        shutil.copy2(self.keep, self.path(self.doc))
        self.st.verify()
        for bid in (self.a, self.b):
            self.assertEqual(self.st.readiness(bid)[0], 'unverified')        # no longer damaged ...
            self.assertEqual(self.st.readiness(bid)[1], ('NOT_PREPARED',))   # ... and never implicitly prepared
            with self.assertRaises(StoreError) as c:
                self.st.playback_plan(bid)
            self.assertIn(c.exception.code, (E.PLAYBACK_NOT_READY, E.PLAYBACK_UNSUPPORTED))   # a pinned build is also unsupported

    def test_fresh_preparation_is_required_after_repair(self):
        self.damage_the_shared_document()
        self.unreadable(self.doc)
        self.st.verify()
        del self.st.objects.verify
        shutil.copy2(self.keep, self.path(self.doc))
        self.st.verify()
        self.assertEqual(self.st.prepare(self.a)['prepared'], True)
        self.assertEqual(self.st.readiness(self.a)[0], 'prepared')
        self.assertEqual(self.st.readiness(self.b)[0], 'unverified')         # each build needs its own preparation

    def test_a_repair_that_is_not_yet_verifiable_stays_damaged(self):
        self.damage_the_shared_document()
        shutil.copy2(self.keep, self.path(self.doc))
        self.unreadable(self.doc)                                            # restored, but the store cannot prove it
        self.st.verify()
        self.assertEqual(self.states()[:2], ['damaged', 'damaged'])


if __name__ == '__main__':
    unittest.main()
