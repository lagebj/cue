"""V4T T3 (PR 37 F06): the handling of a shared timing-document failure does not depend on the entry point that discovers it. Publication,
preparation, activation, rollback, verify() and recovery observe content through ONE mechanism and propagate a confirmed failure to every
retained build that names the document before they return; a verification that could not be performed is reported as unavailable and
never as corruption; a build-specific approved-meaning failure stays with its build. Real production entry points on a real temporary
store; controlled injection only where the filesystem cannot reproduce a condition reliably."""
import os
import unittest
from unittest import mock

from cue.domain import timing as T
from cue.store import errors as E
from cue.store.errors import StoreError
from tests.pinrig import PinRig


class Base(unittest.TestCase):
    def setUp(self):
        self.r = PinRig()
        self.addCleanup(self.r.cleanup)
        self.rec = self.r.approved('alpha', 0)
        self.pin = self.r.pin(self.rec)
        self.a, self.b = self.r.publish(self.pin), self.r.publish(self.pin)
        self.c = self.r.publish()
        for bid in (self.a, self.b, self.c):
            self.st.prepare(bid)

    @property
    def st(self):
        return self.r.store

    def path(self, d):
        return os.path.join(self.r.root, 'objects', d)

    def states(self):
        return [self.st.readiness(x) for x in (self.a, self.b, self.c)]

    def publish_refused(self):
        with self.assertRaises(StoreError) as c:
            self.r.publish(self.pin)
        self.assertEqual(c.exception.code, E.TIMING_PIN_INVALID)
        return c.exception.detail['reason']

    def unreadable(self, digest):
        real = self.st.objects.verify
        self.st.objects.verify = lambda d, size=None: E.OBJECT_UNREADABLE if d == digest else real(d, size)

    def assert_damaged(self):
        a, b, c = self.states()
        self.assertEqual((a[0], b[0], c[0]), ('damaged', 'damaged', 'prepared'), (a, b, c))

    def assert_unverified(self):
        a, b, c = self.states()
        self.assertEqual((a, b), (('unverified', ('VERIFICATION_UNAVAILABLE',)),) * 2)
        self.assertEqual(c[0], 'prepared')


class PublicationDiscoversSharedFailureTests(Base):
    def test_a_missing_shared_profile_document_withdraws_both_builds_before_the_refusal_returns(self):
        os.unlink(self.path(self.rec.profile_digest))
        self.assertEqual(self.states()[0][0], 'prepared')                       # nothing has looked yet
        self.publish_refused()
        self.assert_damaged()

    def test_a_missing_shared_revision_document_propagates(self):
        os.unlink(self.path(self.rec.revision_digest))
        self.publish_refused()
        self.assert_damaged()

    def test_a_shared_digest_mismatch_propagates(self):
        p = self.path(self.rec.profile_digest)
        os.chmod(p, 0o644)
        data = bytearray(open(p, 'rb').read())
        data[len(data) // 2] ^= 1
        open(p, 'wb').write(bytes(data))
        self.publish_refused()
        self.assert_damaged()

    def test_a_size_mismatch_propagates(self):
        p = self.path(self.rec.revision_digest)
        os.chmod(p, 0o644)
        with open(p, 'ab') as f:
            f.write(b' ')
        self.publish_refused()
        self.assert_damaged()

    def test_a_confirmed_malformed_document_propagates(self):
        real = T.decode_document

        def decode(data, *, expected_kind=None):
            if expected_kind == T.REVISION:
                raise T.TimingError(T.NOT_CANONICAL, 'document', 'injected')
            return real(data, expected_kind=expected_kind)
        with mock.patch.object(T, 'decode_document', decode):
            self.publish_refused()
        self.assert_damaged()

    def test_unavailable_verification_withdraws_preparation_without_claiming_corruption(self):
        self.unreadable(self.rec.profile_digest)
        self.assertEqual(self.publish_refused(), 'VERIFICATION_UNAVAILABLE')
        self.assert_unverified()
        self.assertFalse(set(self.st._damaged) & {self.a, self.b})

    def test_a_document_read_that_fails_is_unavailable_not_a_broken_pin_chain(self):
        real = __import__('cue.store.fsio', fromlist=['x']).read_bounded

        def read(path, limit=None):
            if path.endswith(self.rec.profile_digest):
                raise PermissionError(13, 'injected')
            return real(path) if limit is None else real(path, limit)
        with mock.patch('cue.store.fsio.read_bounded', read):
            self.assertEqual(self.publish_refused(), 'VERIFICATION_UNAVAILABLE')
        self.assert_unverified()

    def test_an_established_finding_is_not_downgraded_by_a_later_unavailable_observation(self):
        os.unlink(self.path(self.rec.profile_digest))
        self.publish_refused()
        self.assert_damaged()
        self.unreadable(self.rec.revision_digest)
        self.publish_refused()
        self.assert_damaged()                                                    # still damaged: only an authoritative verification resolves it

    def test_a_build_specific_semantic_failure_stays_local_in_publication_too(self):
        """An intact approved revision of ANOTHER song structure is refused for this build and changes nobody's readiness."""
        before = self.states()
        with self.assertRaises(StoreError) as c:
            self.r.publish((self.r.pin(self.rec, 'beta')))                       # beta's pin of alpha's revision: association mismatch
        self.assertEqual(c.exception.code, E.TIMING_PIN_INVALID)
        self.assertEqual(self.states(), before)


class EntryPointsAgreeTests(Base):
    def entry_points(self):
        out = {}
        out['publish'] = lambda: self.r.publish(self.pin)
        out['prepare'] = lambda: self.st.prepare(self.a)
        out['activate'] = lambda: self.st.activate(self.a, idle=True)
        return out

    def run_each(self, inject):
        results = {}
        for name, call in self.entry_points().items():
            self.tearDown_and_setUp()
            inject()
            with self.assertRaises(StoreError):
                call()
            results[name] = [x[0] for x in self.states()]
        return results

    def tearDown_and_setUp(self):
        self.r.cleanup()
        self.setUp()

    def test_publication_preparation_and_selection_classify_a_missing_document_identically(self):
        got = self.run_each(lambda: os.unlink(self.path(self.rec.profile_digest)))
        self.assertEqual(set(map(tuple, got.values())), {('damaged', 'damaged', 'prepared')}, got)

    def test_publication_preparation_and_selection_classify_unavailability_identically(self):
        got = self.run_each(lambda: self.unreadable(self.rec.profile_digest))
        self.assertEqual(set(map(tuple, got.values())), {('unverified', 'unverified', 'prepared')}, got)


class VerifyTests(Base):
    def test_explicit_verify_distinguishes_unavailable_verification_from_confirmed_damage(self):
        self.unreadable(self.rec.profile_digest)
        found = self.st.verify()
        self.assert_unverified()
        self.assertFalse(set(self.st._damaged) & {self.a, self.b})
        self.assertNotIn(E.TIMING_PIN_INVALID, [c for v in self.st._damaged.values() for c in v])
        self.assertTrue(found)                                                    # the unreadable object itself is still reported

    def test_explicit_verify_reports_confirmed_damage_as_damage_for_every_dependent_build(self):
        os.unlink(self.path(self.rec.profile_digest))
        found = self.st.verify()
        self.assert_damaged()
        self.assertTrue(all(any(b in str(f) for f in found) for b in (self.a, self.b)))

    def test_an_unreadable_document_read_in_verify_is_unverified_not_timing_pin_invalid(self):
        real = __import__('cue.store.fsio', fromlist=['x']).read_bounded

        def read(path, limit=None):
            if path.endswith(self.rec.profile_digest):
                raise PermissionError(13, 'injected')
            return real(path) if limit is None else real(path, limit)
        self.unreadable(self.rec.profile_digest)
        with mock.patch('cue.store.fsio.read_bounded', read):
            self.st.verify()
        self.assert_unverified()

    def test_collection_stays_refused_while_a_pinned_document_cannot_be_verified(self):
        self.unreadable(self.rec.profile_digest)
        self.st.verify()
        self.assertTrue(self.st._objects_not_understood())


class RecoveryAndRepairTests(Base):
    def test_recovery_preserves_the_evidence_and_repair_does_not_restore_preparation(self):
        keep = open(self.path(self.rec.profile_digest), 'rb').read()
        os.unlink(self.path(self.rec.profile_digest))
        self.publish_refused()
        st = self.r.reopen()
        st.recover()
        self.assertFalse(os.path.exists(self.path(self.rec.profile_digest)))      # nothing recreated or adopted
        self.assertEqual(st.readiness(self.c)[0], 'unverified')                   # history proves nothing after a restart
        open(self.path(self.rec.profile_digest), 'wb').write(keep)                # an operator restores the file
        self.assertNotEqual(st.readiness(self.a)[0], 'prepared')
        self.assertEqual(st.prepare(self.a)['prepared'], True)


class OneObservationTests(Base):
    def test_a_shared_document_is_hashed_once_per_operation(self):
        calls = []
        real = self.st.objects.verify
        self.st.objects.verify = lambda d, size=None: (calls.append(d), real(d, size))[1]
        self.st.prepare(self.a)
        self.assertEqual(calls.count(self.rec.profile_digest), 1)
        self.assertEqual(calls.count(self.rec.revision_digest), 1)

    def test_no_verification_or_read_in_the_playback_path(self):
        self.st.activate(self.c, idle=True)
        self.st.objects.verify = mock.Mock(side_effect=AssertionError('no verification in the playback path'))
        with mock.patch('cue.store.fsio.read_bounded', side_effect=AssertionError('no read in the playback path')):
            self.assertTrue(self.st.playback_plan())


if __name__ == '__main__':
    unittest.main()
