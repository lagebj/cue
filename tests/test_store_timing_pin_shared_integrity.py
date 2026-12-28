"""V4T T3 (PR 37 F03): a timing document is SHARED content. When the store discovers that a document is missing, truncated, altered or
malformed, every retained build that depends on that content identity loses its preparation and is reported damaged, whichever build
was being inspected, exactly as for audio. A failure that belongs to one build's own association stays that build's. A repair never
restores preparation; only a fresh `prepare` does. Real temporary store; no hot-path I/O is added."""
import os
import shutil
import unittest
from unittest import mock

from cue.store import errors as E
from cue.store.errors import StoreError
from cue.store.timing_pins import TimingPins
from cue.domain import timing as T
from tests.pinrig import PinRig


class Base(unittest.TestCase):
    def setUp(self):
        self.r = PinRig()
        self.addCleanup(self.r.cleanup)
        self.rec = self.r.approved('alpha', 0)
        self.a = self.r.publish(self.r.pin(self.rec))
        self.b = self.r.publish(self.r.pin(self.rec))
        self.c = self.r.publish()                                   # an unrelated timing-independent build
        for bid in (self.a, self.b, self.c):
            self.st.prepare(bid)
        self.assertEqual([self.st.readiness(x)[0] for x in (self.a, self.b, self.c)], ['prepared'] * 3)

    @property
    def st(self):
        return self.r.store

    def path(self, digest):
        return os.path.join(self.r.root, 'objects', digest)

    def backup_of(self, digest):
        keep = os.path.join(self.r.tmp, 'keep-' + digest)
        shutil.copy2(self.path(digest), keep)
        return keep

    def tamper(self, digest):                         # same length, other bytes: a digest mismatch, not a size problem
        p = self.path(digest)
        os.chmod(p, 0o644)
        data = bytearray(open(p, 'rb').read())
        data[len(data) // 2] ^= 1
        open(p, 'wb').write(bytes(data))

    def assert_only_c_ready(self, damaged=True):
        self.assertEqual(self.st.readiness(self.a)[0], 'damaged')
        self.assertEqual(self.st.readiness(self.b)[0], 'damaged' if damaged else 'unverified')
        self.assertEqual(self.st.readiness(self.c)[0], 'prepared')


class SharedDocumentFailureTests(Base):
    def test_a_missing_shared_profile_document_withdraws_every_dependent_build(self):
        os.unlink(self.path(self.rec.profile_digest))
        with self.assertRaises(StoreError):
            self.st.prepare(self.a)
        self.assert_only_c_ready()
        self.assertIn(E.OBJECT_MISSING, self.st.readiness(self.b)[1])

    def test_a_missing_shared_revision_document_propagates(self):
        os.unlink(self.path(self.rec.revision_digest))
        with self.assertRaises(StoreError):
            self.st.prepare(self.b)
        self.assert_only_c_ready()

    def test_a_shared_revision_document_whose_bytes_changed_propagates(self):
        self.tamper(self.rec.revision_digest)
        with self.assertRaises(StoreError):
            self.st.prepare(self.a)
        self.assert_only_c_ready()
        self.assertTrue(self.st.readiness(self.b)[1])

    def test_a_shared_profile_document_digest_mismatch_propagates_and_the_evidence_is_preserved(self):
        self.tamper(self.rec.profile_digest)
        bad = open(self.path(self.rec.profile_digest), 'rb').read()
        with self.assertRaises(StoreError):
            self.st.activate(self.a, idle=True)                      # activation is refused structurally, whatever the capability
        self.assert_only_c_ready()
        self.assertEqual(open(self.path(self.rec.profile_digest), 'rb').read(), bad)      # nothing repaired, replaced or removed
        self.st.recover()
        self.assertEqual(open(self.path(self.rec.profile_digest), 'rb').read(), bad)

    def test_a_confirmed_malformed_shared_document_propagates(self):
        """The bytes hash to their name but are not a valid canonical document of their kind (controlled injection: such an object cannot
        be produced through the store, which only ever writes valid documents)."""
        real = T.decode_document

        def decode(data, *, expected_kind=None):
            if expected_kind == T.PROFILE:
                raise T.TimingError(T.NOT_CANONICAL, 'document', 'injected')
            return real(data, expected_kind=expected_kind)
        with mock.patch.object(T, 'decode_document', decode):
            with self.assertRaises(StoreError):
                self.st.prepare(self.a)
        self.assert_only_c_ready()

    def test_the_restart_state_agrees_after_verify_and_recovery(self):
        os.unlink(self.path(self.rec.profile_digest))
        with self.assertRaises(StoreError):
            self.st.prepare(self.a)
        found = self.st.verify()
        subjects = {str(f) for f in found}
        self.assertTrue(any(self.a in s for s in subjects) and any(self.b in s for s in subjects), subjects)
        self.assertFalse(any(self.c in s for s in subjects), subjects)
        st = self.r.reopen()
        st.recover()
        self.assertEqual(st.readiness(self.c)[0], 'unverified')                 # nothing is prepared by history
        subjects = {str(f) for f in st.verify()}
        self.assertTrue(any(self.a in s for s in subjects) and any(self.b in s for s in subjects), subjects)
        self.assertFalse(os.path.exists(self.path(self.rec.profile_digest)))      # and nothing was recreated


class RepairTests(Base):
    def test_a_repair_never_restores_preparation_only_a_fresh_prepare_does(self):
        keep = self.backup_of(self.rec.profile_digest)
        os.unlink(self.path(self.rec.profile_digest))
        with self.assertRaises(StoreError):
            self.st.prepare(self.a)
        self.assert_only_c_ready()
        shutil.copy2(keep, self.path(self.rec.profile_digest))                      # an operator restores the file
        self.assertEqual(self.st.readiness(self.b)[0], 'damaged')                   # still not prepared
        self.assertEqual(self.st.prepare(self.b)['prepared'], True)
        self.assertEqual(self.st.readiness(self.b)[0], 'prepared')
        self.assertEqual(self.st.readiness(self.a)[0], 'damaged')                   # A needs its own fresh preparation
        self.st.prepare(self.a)
        self.assertEqual(self.st.readiness(self.a)[0], 'prepared')


class DistinctionTests(Base):
    def test_unavailable_verification_is_not_confirmed_damage(self):
        real = self.st.objects.verify
        self.st.objects.verify = lambda d, size=None: E.OBJECT_UNREADABLE if d == self.rec.profile_digest else real(d, size)
        with self.assertRaises(StoreError):
            self.st.prepare(self.a)
        self.assertNotEqual(self.st.readiness(self.a)[0], 'damaged')
        self.assertEqual(self.st.readiness(self.b), ('unverified', ('VERIFICATION_UNAVAILABLE',)))
        self.assertEqual(self.st.readiness(self.c)[0], 'prepared')

    def test_a_build_specific_association_failure_damages_only_that_build(self):
        orig = TimingPins._pin_findings

        def findings(this, pb):
            return [(f'build:{pb.build_id}', T.STRUCTURE_MISMATCH)] if pb.build_id == self.a else orig(this, pb)
        with mock.patch.object(TimingPins, '_pin_findings', findings):
            with self.assertRaises(StoreError):
                self.st.prepare(self.a)
        self.assertEqual(self.st.readiness(self.a)[0], 'damaged')
        self.assertEqual(self.st.readiness(self.b)[0], 'prepared')                  # the shared documents are intact: B is unaffected
        self.assertEqual(self.st.readiness(self.c)[0], 'prepared')

    def test_a_timing_independent_build_is_never_touched_by_timing_document_damage(self):
        os.unlink(self.path(self.rec.revision_digest))
        with self.assertRaises(StoreError):
            self.st.prepare(self.a)
        self.assertEqual(self.st.readiness(self.c)[0], 'prepared')


class HotPathTests(Base):
    def test_playback_reads_memory_only_and_never_verifies_a_timing_document(self):
        self.st.activate(self.c, idle=True)
        self.st.objects.verify = mock.Mock(side_effect=AssertionError('no verification in the playback path'))
        with mock.patch('cue.store.fsio.read_bounded', side_effect=AssertionError('no read in the playback path')):
            self.assertTrue(self.st.playback_plan())


if __name__ == '__main__':
    unittest.main()
