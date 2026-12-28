"""V4T T4 remediation F02 (PR 38): structural recovery never clears CONFIRMED damage on the strength of a file's presence or size.

Review reproduction: two prepared builds share a profile document; it is removed and both become damaged; a file of the expected size
is put back whose read fails (PermissionError); `recover()` made both `unverified`. Existence and size are not integrity: only an
authoritative verification (hash and canonical form) resolves a confirmed finding, and nothing ever restores preparation. Real temporary
store; fault injection by a real unreadable file where the platform allows it, otherwise by the object layer's own verification result."""
import os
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
        self.path = os.path.join(self.r.root, 'objects', self.doc)
        self.good = open(self.path, 'rb').read()

    @property
    def st(self):
        return self.r.store

    def states(self):
        return [self.st.readiness(x)[0] for x in (self.a, self.b, self.c)]

    def replace_with(self, data, mode=0o000):
        if os.path.exists(self.path):
            os.chmod(self.path, 0o644)
            os.unlink(self.path)
        with open(self.path, 'wb') as f:
            f.write(data)
        os.chmod(self.path, mode)
        if mode == 0 and os.geteuid() == 0:
            self.skipTest('root can read a mode 000 file')

    def damage_by_removal(self):
        os.chmod(self.path, 0o644)
        os.unlink(self.path)
        with self.assertRaises(StoreError):
            self.st.prepare(self.a)
        self.st.verify()
        self.assertEqual(self.states(), ['damaged', 'damaged', 'prepared'])

    def restore_good(self):
        if os.path.exists(self.path):
            os.chmod(self.path, 0o644)
            os.unlink(self.path)
        with open(self.path, 'wb') as f:
            f.write(self.good)
        os.chmod(self.path, 0o444)


class RecoveryTests(Base):
    def test_a_missing_object_replaced_by_an_unreadable_file_of_the_expected_size_stays_damaged(self):
        self.damage_by_removal()
        self.replace_with(b'\0' * len(self.good))
        self.st.recover()
        self.assertEqual(self.states(), ['damaged', 'damaged', 'prepared'])
        for bid in (self.a, self.b):
            self.assertIn(E.OBJECT_MISSING, self.st.readiness(bid)[1])

    def test_a_wrongly_sized_object_replaced_by_an_unreadable_file_of_the_expected_size_stays_damaged(self):
        os.chmod(self.path, 0o644)
        open(self.path, 'wb').write(self.good[:-3])
        with self.assertRaises(StoreError):
            self.st.prepare(self.a)
        self.assertEqual(self.states(), ['damaged', 'damaged', 'prepared'])
        self.replace_with(b'\0' * len(self.good))
        self.st.recover()
        self.assertEqual(self.states(), ['damaged', 'damaged', 'prepared'])

    def test_recovery_then_an_unavailable_verification_keeps_the_finding(self):
        self.damage_by_removal()
        self.replace_with(b'\0' * len(self.good))
        self.st.recover()
        self.st.verify()
        self.assertEqual(self.states(), ['damaged', 'damaged', 'prepared'])

    def test_repeated_recovery_attempts_are_stable(self):
        self.damage_by_removal()
        self.replace_with(b'\0' * len(self.good))
        for _ in range(3):
            self.st.recover()
            self.assertEqual(self.states(), ['damaged', 'damaged', 'prepared'])

    def test_a_same_sized_file_with_other_bytes_is_not_repair_and_recovery_does_not_clear_the_finding(self):
        self.damage_by_removal()
        self.replace_with(b'\1' * len(self.good), 0o444)             # readable, right size, wrong content
        self.st.recover()
        self.assertEqual(self.states(), ['damaged', 'damaged', 'prepared'])
        self.st.verify()
        self.assertEqual(self.states(), ['damaged', 'damaged', 'prepared'])

    def test_an_unrelated_build_never_inherits_the_damage(self):
        self.damage_by_removal()
        self.replace_with(b'\0' * len(self.good))
        self.st.recover()
        self.assertEqual(self.st.readiness(self.c)[0], 'prepared')


class RepairTests(Base):
    def test_authoritative_verification_of_the_repaired_content_resolves_but_never_prepares(self):
        self.damage_by_removal()
        self.replace_with(b'\0' * len(self.good))
        self.st.recover()
        self.restore_good()
        self.st.recover()
        self.assertEqual(self.states()[:2], ['damaged', 'damaged'])          # presence and size alone still prove nothing
        self.st.verify()
        for bid in (self.a, self.b):
            self.assertEqual(self.st.readiness(bid), ('unverified', ('NOT_PREPARED',)))
        self.assertEqual(self.st.readiness(self.c)[0], 'prepared')

    def test_every_affected_build_needs_its_own_fresh_preparation(self):
        self.damage_by_removal()
        self.restore_good()
        self.st.verify()
        self.assertEqual(self.st.prepare(self.a)['prepared'], True)
        self.assertEqual(self.st.readiness(self.a)[0], 'prepared')
        self.assertEqual(self.st.readiness(self.b)[0], 'unverified')
        self.assertEqual(self.st.prepare(self.b)['prepared'], True)

    def test_playback_of_a_pinned_build_stays_refused_throughout(self):
        self.damage_by_removal()
        self.replace_with(b'\0' * len(self.good))
        self.st.recover()
        self.restore_good()
        self.st.verify()
        self.st.prepare(self.a)
        with self.assertRaises(StoreError) as c:
            self.st.playback_plan(self.a)
        self.assertEqual(c.exception.code, E.PLAYBACK_UNSUPPORTED)           # the runtime capability is unsupported, however intact

    def test_existing_v43_readiness_after_a_plain_missing_audio_object(self):
        audio = next(d for d in self.st.catalog.build(self.c).digests)
        p = os.path.join(self.r.root, 'objects', audio)
        os.chmod(p, 0o644)
        os.unlink(p)
        self.st.recover()
        self.assertEqual(self.st.readiness(self.c)[0], 'damaged')
        open(p, 'wb').write(b'x')
        os.chmod(p, 0o444)
        self.st.recover()
        self.assertEqual(self.st.readiness(self.c)[0], 'damaged')


if __name__ == '__main__':
    unittest.main()
