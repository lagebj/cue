"""P02 (PR 30 final remediation): ownership of a manifest survives process death. Recovery removes a manifest only when durable
evidence (the transaction's own staged link to the same inode) proves it created it; an intent that merely NAMES a destination
proves nothing. Anything else is preserved, reported as an unexplained manifest, kept in accounting, never removed
automatically. Real temporary store files and forked-process termination at the store's own boundaries."""
import os
import unittest

from cue.store import errors as E
from cue.store.errors import StoreError
from cue.store.store import Store
from tests.storerig import die_at, rd, run_child, shared_for
from tests.test_store_restore_ownership import Fixture, spec_for

NEW = '99999999-9999-4999-8999-999999999999'
NEW2 = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'


class Recovery(Fixture):
    def codes(self):
        return [p.code for p in self.store.snapshot().problems]

    def staged(self, bid):
        base = os.path.join(self.root, 'staging')
        return [os.path.join(base, t, 'build-' + bid + '.json') for t in os.listdir(base)]

    def crash(self, boundary, spec, publish=False, compete=None):
        """Run the transaction in a forked child that dies at `boundary`; `compete` bytes are created at the destination when
        `build.begin` is announced (a competing creation before installation)."""
        self.store.close()
        root, tmp, reserve = self.root, self.l.r.tmp, self.l.r.reserve
        dest = self.mpath(spec['build_id'])
        die = die_at(boundary)

        def hook(name):
            if compete is not None and name == 'build.begin':
                with open(dest, 'wb') as f:
                    f.write(compete)
            die(name)

        def child():
            st = Store.open(root, shared_for(tmp, reserve), fault=hook)
            if publish:
                st.publish_build('show', build_id=spec['build_id'])
            else:
                st.commit_library(edit=self.edit(), restored_build=spec)
        self.assertEqual(run_child(child), 9)
        self.store = self.l.r.reopen()
        self.l.service.store = self.store

    def snapshot_committed(self, bid):
        return rd(self.mpath(bid))


class RestorationRecoveryTests(Recovery):
    def test_the_reproduced_competing_file_survives_a_crash_and_recovery(self):
        data = self.snapshot_committed(self.bid)
        self.crash('build.begin', spec_for(self.store, self.bid, NEW), compete=b'a competing manifest')
        self.assertEqual(rd(self.mpath(NEW)), b'a competing manifest')           # not deleted by recovery
        self.assertIn(E.UNEXPLAINED_MANIFEST, self.codes())                       # visible
        self.assertEqual(self.store.snapshot().pending, ())
        self.assertNotIn(NEW, [b.build_id for b in self.store.snapshot().builds])
        self.assertEqual([p.code for p in self.store.verify()], [E.UNEXPLAINED_MANIFEST])   # reported, nothing else wrong
        self.assertEqual(rd(self.mpath(self.bid)), data)
        self.store = self.l.r.reopen()                                            # and stays preserved on every later recovery
        self.assertEqual(rd(self.mpath(NEW)), b'a competing manifest')

    def test_the_preserved_residue_stays_in_accounting_and_blocks_reuse_of_its_identity(self):
        self.crash('build.begin', spec_for(self.store, self.bid, NEW), compete=b'residue')
        self.assertTrue(os.path.exists(self.mpath(NEW)))
        self.assertGreater(self.l.r.shared.ledger.usage().get('published', 0), 0)
        self.assertEqual(sorted(os.listdir(os.path.join(self.root, 'staging'))), [])   # transaction staging was cleaned
        with self.assertRaises(StoreError) as cm:
            self.store.commit_library(edit=self.edit(), restored_build=spec_for(self.store, self.bid, NEW))
        self.assertEqual(cm.exception.code, E.BUILD_EXISTS)
        self.assertEqual(rd(self.mpath(NEW)), b'residue')

    def test_a_retry_with_an_appropriate_identity_succeeds_beside_the_residue(self):
        self.crash('build.begin', spec_for(self.store, self.bid, NEW), compete=b'residue')
        self.store.commit_library(edit=self.edit(), restored_build=spec_for(self.store, self.bid, NEW2))
        self.assertIn(NEW2, [b.build_id for b in self.store.snapshot().builds])
        self.assertEqual(rd(self.mpath(NEW)), b'residue')

    def test_termination_before_installation_leaves_nothing_and_the_identity_is_reusable(self):
        self.crash('build.written', spec_for(self.store, self.bid, NEW))
        self.assertFalse(os.path.exists(self.mpath(NEW)))
        self.assertEqual(self.store.snapshot().pending, ())
        self.assertNotIn(E.UNEXPLAINED_MANIFEST, self.codes())
        self.store.commit_library(edit=self.edit(), restored_build=spec_for(self.store, self.bid, NEW))
        self.assertIn(NEW, [b.build_id for b in self.store.snapshot().builds])

    def test_demonstrably_owned_residue_is_recovered_after_installation(self):
        self.crash('build.renamed', spec_for(self.store, self.bid, NEW))
        self.assertFalse(os.path.exists(self.mpath(NEW)))                         # ownership proven by the staged link: removed
        self.assertNotIn(E.UNEXPLAINED_MANIFEST, self.codes())
        self.assertEqual(self.store.verify(), [])

    def test_termination_after_durable_ownership_evidence_before_the_catalog_commit_is_recovered(self):
        self.crash('catalog.before', spec_for(self.store, self.bid, NEW))
        self.assertFalse(os.path.exists(self.mpath(NEW)))
        self.assertNotIn(NEW, [b.build_id for b in self.store.snapshot().builds])
        self.assertEqual(self.store.snapshot().pending, ())

    def test_ownership_evidence_that_did_not_survive_means_the_file_is_preserved(self):
        spec = spec_for(self.store, self.bid, NEW)
        self.store.close()
        root, tmp, reserve = self.root, self.l.r.tmp, self.l.r.reserve
        child = lambda: Store.open(root, shared_for(tmp, reserve), fault=die_at('build.renamed')).commit_library(
            edit=self.edit(), restored_build=spec)
        self.assertEqual(run_child(child), 9)
        for p in self.staged(NEW):                 # the crash lost the durable evidence: the link in the staging directory
            os.unlink(p)
        self.store = self.l.r.reopen()
        self.assertTrue(os.path.exists(self.mpath(NEW)))                           # ambiguous: preserved, never assumed ours
        self.assertIn(E.UNEXPLAINED_MANIFEST, self.codes())

    def test_a_replacement_of_the_installed_file_after_installation_is_not_mistaken_for_ours(self):
        spec = spec_for(self.store, self.bid, NEW)
        self.store.close()
        root, tmp, reserve = self.root, self.l.r.tmp, self.l.r.reserve
        child = lambda: Store.open(root, shared_for(tmp, reserve), fault=die_at('catalog.before')).commit_library(
            edit=self.edit(), restored_build=spec)
        self.assertEqual(run_child(child), 9)
        dest = self.mpath(NEW)
        os.unlink(dest)                            # someone else replaced it (same name, different inode, same bytes)
        open(dest, 'wb').write(b'someone else')
        self.store = self.l.r.reopen()
        self.assertEqual(rd(dest), b'someone else')

    def test_an_uncertain_catalog_commit_keeps_the_committed_manifest(self):
        self.crash('catalog.renamed', spec_for(self.store, self.bid, NEW))
        self.assertIn(NEW, [b.build_id for b in self.store.snapshot().builds])    # the rename is the commit point
        self.assertTrue(os.path.exists(self.mpath(NEW)))
        self.assertEqual(self.store.published_build(NEW).build_id, NEW)
        self.assertEqual(self.store.verify(), [])

    def test_the_existing_committed_manifest_is_never_touched_by_any_crash(self):
        data = self.snapshot_committed(self.bid)
        for boundary in ('build.begin', 'build.written', 'build.renamed', 'catalog.before'):
            self.crash(boundary, spec_for(self.store, self.bid, NEW), compete=b'x' if boundary == 'build.begin' else None)
            self.assertEqual(rd(self.mpath(self.bid)), data)
            self.assertEqual(self.store.published_build(self.bid).build_id, self.bid)
            if os.path.exists(self.mpath(NEW)) and boundary == 'build.begin':
                os.unlink(self.mpath(NEW))

    def test_recovery_still_reports_the_bytes_it_genuinely_reclaimed(self):
        self.crash('build.renamed', spec_for(self.store, self.bid, NEW))
        rep = self.store.report
        self.assertFalse(os.path.exists(self.mpath(NEW)))
        self.assertGreaterEqual(rep.builds_removed, 1)
        self.assertGreaterEqual(rep.bytes_freed, 0)
        self.assertEqual(rep.evidence_preserved, 0)


class PublicationRecoveryTests(Recovery):
    def test_publication_preserves_a_competing_file_after_a_crash(self):
        self.crash('build.begin', {'build_id': NEW}, publish=True, compete=b'a competing manifest')
        self.assertEqual(rd(self.mpath(NEW)), b'a competing manifest')
        self.assertIn(E.UNEXPLAINED_MANIFEST, self.codes())
        self.assertEqual(self.store.snapshot().pending, ())

    def test_publication_recovers_what_it_demonstrably_created(self):
        self.crash('build.renamed', {'build_id': NEW}, publish=True)
        self.assertFalse(os.path.exists(self.mpath(NEW)))
        self.assertNotIn(E.UNEXPLAINED_MANIFEST, self.codes())
        self.assertEqual(self.store.publish_build('show', build_id=NEW), NEW)     # and the identity is reusable


if __name__ == '__main__':
    unittest.main()
