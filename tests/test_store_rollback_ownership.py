"""P02 (PR 30, last round): ordinary rollback enforces the same ownership invariant as crash recovery. A manifest is removed only
when durable evidence (the transaction's staged hard link is the same inode as the file now at the destination) proves it is the
one this transaction created; the memory of having created "something" at a pathname proves nothing. Anything else is preserved,
reported as UNEXPLAINED_MANIFEST and accounted. Real temporary files, real inode replacement; restoration and publication."""
import errno
import os
import unittest

from cue.store import errors as E
from cue.store.errors import StoreError
from tests.storerig import rd
from tests.test_store_restore_ownership import Fixture, spec_for

NEW = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'
ALT = 'cccccccc-cccc-4ccc-8ccc-cccccccccccc'
OTHER = b'an unrelated file that is not ours'


class RollbackCases:
    def arm(self, at, action):
        """`action(dest)` runs when the store announces `at`, then the operation fails with EIO."""
        dest = self.mpath(NEW)

        def hook(name):
            if name == at:
                action(dest)
                raise OSError(errno.EIO, 'injected')
        self.store.fault = hook

    def run_failing(self):
        with self.assertRaises(Exception):
            self.run_txn(NEW)
        self.store.fault = lambda n: None

    def codes(self):
        return [(p.code, p.subject) for p in self.store.verify()]       # recomputed from the files on disk

    @staticmethod
    def replace_with_other(dest):
        os.unlink(dest)
        open(dest, 'wb').write(OTHER)

    def staged(self):
        base = os.path.join(self.root, 'staging')
        return [os.path.join(base, t, 'build-' + NEW + '.json') for t in os.listdir(base)]

    def assert_committed_intact(self, data):
        self.assertEqual(rd(self.mpath(self.bid)), data)
        self.assertEqual(self.store.published_build(self.bid).build_id, self.bid)
        self.assertEqual(self.store.snapshot().pending, ())

    # 1
    def test_a_failure_before_creation_removes_nothing_unrelated(self):
        stray = self.mpath(ALT)
        open(stray, 'wb').write(b'stray')
        data = rd(self.mpath(self.bid))
        self.arm('build.written', lambda d: None)
        self.run_failing()
        self.assertFalse(os.path.exists(self.mpath(NEW)))
        self.assertEqual(rd(stray), b'stray')
        self.assert_committed_intact(data)

    # 2
    def test_a_failure_after_creation_removes_the_demonstrably_owned_manifest(self):
        data = rd(self.mpath(self.bid))
        self.arm('build.renamed', lambda d: None)
        self.run_failing()
        self.assertFalse(os.path.exists(self.mpath(NEW)))
        self.assertNotIn((E.UNEXPLAINED_MANIFEST, 'builds/' + NEW), self.codes())
        self.assert_committed_intact(data)
        self.assertEqual(os.listdir(os.path.join(self.root, 'staging')), [])

    # 3
    def test_a_replaced_manifest_is_preserved_reported_and_accounted(self):
        data = rd(self.mpath(self.bid))
        self.arm('build.renamed', self.replace_with_other)
        self.run_failing()
        self.assertEqual(rd(self.mpath(NEW)), OTHER)
        self.assertIn((E.UNEXPLAINED_MANIFEST, 'builds/' + NEW), self.codes())
        self.assertGreater(self.l.r.shared.ledger.usage().get('published', 0), 0)
        self.assertNotIn(NEW, [b.build_id for b in self.store.snapshot().builds])
        self.assert_committed_intact(data)
        self.assertEqual(os.listdir(os.path.join(self.root, 'staging')), [])     # evidence was judged first, then staging removed

    # 4
    def test_lost_ownership_evidence_means_ambiguous_residue_is_preserved(self):
        data = rd(self.mpath(self.bid))

        def lose_evidence(dest):
            for p in self.staged():
                os.unlink(p)
        self.arm('build.renamed', lose_evidence)
        self.run_failing()
        self.assertTrue(os.path.exists(self.mpath(NEW)))
        self.assertIn((E.UNEXPLAINED_MANIFEST, 'builds/' + NEW), self.codes())
        self.assert_committed_intact(data)

    # 5
    def test_a_competing_creation_at_the_destination_is_preserved(self):
        data = rd(self.mpath(self.bid))
        self.arm('build.begin', lambda d: open(d, 'wb').write(OTHER))
        self.run_failing()
        self.assertEqual(rd(self.mpath(NEW)), OTHER)
        self.assertIn((E.UNEXPLAINED_MANIFEST, 'builds/' + NEW), self.codes())
        self.assert_committed_intact(data)

    # 6
    def test_a_restart_after_the_rollback_keeps_the_residue_preserved_and_accounted(self):
        self.arm('build.renamed', self.replace_with_other)
        self.run_failing()
        self.store = self.l.r.reopen()
        self.assertEqual(rd(self.mpath(NEW)), OTHER)
        self.assertIn((E.UNEXPLAINED_MANIFEST, 'builds/' + NEW), self.codes())
        self.assertGreater(self.l.r.shared.ledger.usage().get('published', 0), 0)

    # 7
    def test_a_valid_alternative_identity_succeeds_and_the_occupied_one_stays_refused(self):
        data = rd(self.mpath(self.bid))
        self.arm('build.renamed', self.replace_with_other)
        self.run_failing()
        self.run_txn(ALT)
        self.assertIn(ALT, [b.build_id for b in self.store.snapshot().builds])
        with self.assertRaises(StoreError) as cm:
            self.run_txn(NEW)
        self.assertEqual(cm.exception.code, E.BUILD_EXISTS)
        self.assertEqual(rd(self.mpath(NEW)), OTHER)
        self.assert_committed_intact(data)
        self.assertEqual(self.store.verify()[0].code, E.UNEXPLAINED_MANIFEST)


class RestorationRollback(RollbackCases, Fixture):
    def run_txn(self, bid):
        self.store.commit_library(edit=self.edit(), restored_build=spec_for(self.store, self.bid, bid))


class PublicationRollback(RollbackCases, Fixture):
    def run_txn(self, bid):
        self.store.publish_build('show', build_id=bid)



if __name__ == '__main__':
    unittest.main()
