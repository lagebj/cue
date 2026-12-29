"""V4T T3: the two documents of every pin of every retained build are retention dependencies of that build. Production store interfaces and
the real derived retention graph on a real temporary store; software evidence only."""
import json
import os
import unittest

from cue.storage import review as R
from cue.store import errors as E
from cue.store import layout as L
from cue.store.errors import StoreError
from cue.store.view import inventory_from_snapshot, retention_understood
from tests.pinrig import PinRig, tree
from tests.storerig import rd


class Base(unittest.TestCase):
    def setUp(self):
        self.r = PinRig()
        self.addCleanup(self.r.cleanup)
        self.rec = self.r.approved('alpha', 0)
        self.bid = self.r.publish(self.r.pin(self.rec))

    @property
    def st(self):
        return self.r.store

    def docs(self):
        return (self.rec.revision_digest, self.rec.profile_digest)

    def on_disk(self, d):
        return os.path.exists(os.path.join(self.r.root, 'objects', d))

    def retire_and_reset(self):
        self.st.retire('alpha', self.rec.revision_id, mode='rehearsal', authorised=True, idle=True, expected_generation=self.r.gen)
        self.r.observe(4, song='alpha')
        ts = self.st.catalog.timing.song('alpha')
        self.st.reset('alpha', reviewed=sorted({o.digest for o in ts.observations} | {c.digest for c in ts.candidates}),
                      mode='management', authorised=True, idle=True, expected_generation=self.r.gen)


class RootTests(Base):
    def test_both_documents_are_named_roots_of_the_build_and_of_the_derived_graph(self):
        roots = self.st.references()
        for d in self.docs():
            self.assertIn(f'build:{self.bid}', roots[d])
        for d in self.docs():
            self.assertIn(d, self.st.catalog.build(self.bid).digests)
            self.assertEqual(self.st.catalog.objects[d].category, 'timing')

    def test_the_catalog_object_records_equal_the_roots_exactly(self):
        self.assertEqual(set(self.st.catalog.objects), set(self.st.references()))

    def test_every_retained_build_protects_its_pins_not_only_the_active_and_previous(self):
        b2 = self.r.publish(self.r.pin(self.rec))
        b3 = self.r.publish()
        self.st.activate(b3, idle=True)
        self.st.activate(self.r.publish(), idle=True)           # the pinned builds are neither active nor previous
        snap = self.st.snapshot()
        self.assertNotIn(self.bid, (snap.active, snap.previous))
        for d in self.docs():
            self.assertTrue({f'build:{self.bid}', f'build:{b2}'} <= set(self.st.references()[d]))

    def test_the_inventory_and_the_collector_agree_about_the_pinned_documents(self):
        snap = self.st.snapshot()
        self.assertTrue(retention_understood(snap)[0])
        inv = inventory_from_snapshot(snap)
        for d in self.docs():
            self.assertIn(f'sha256:{d}', inv.retained)
            self.assertIn('in_published_build', inv.retained[f'sha256:{d}'])

    def test_a_pending_publication_protects_both_documents(self):
        from tests.storerig import die_at, run_child
        from cue.store.store import Store
        from tests.storerig import shared_for
        self.st.close()
        pin = self.r.pin(self.rec)
        dec = self.r.decisions

        def child():
            st = Store.open(self.r.root, shared_for(self.r.tmp), fault=die_at('catalog.before'))
            st.publish_build('both', policy=__import__('tests.pinrig', fromlist=['POL']).POL, decisions=dec(), timing=[pin])
        self.assertEqual(run_child(child), 9)
        names = os.listdir(os.path.join(self.r.root, 'pending'))
        self.assertEqual(len(names), 1)
        intent = json.loads(rd(os.path.join(self.r.root, 'pending', names[0])))
        self.assertTrue(set(self.docs()) <= set(intent['digests']))
        st = self.r.reopen()
        self.assertEqual(st.snapshot().problems, ())
        self.assertTrue(all(self.on_disk(d) for d in self.docs()))
        self.assertEqual(st.verify(), [])


class SurvivalTests(Base):
    def test_a_pinned_revision_survives_retirement_working_data_reset_and_recovery(self):
        self.retire_and_reset()
        rep = self.st.recover()
        self.assertIsNone(rep.collection_refused)
        self.assertTrue(all(self.on_disk(d) for d in self.docs()))
        self.assertTrue(all(d in self.st.catalog.objects for d in self.docs()))
        self.assertEqual(self.st.verify(), [])
        self.assertEqual(self.st.prepare(self.bid)['prepared'], True)

    def test_the_documents_survive_when_no_timing_record_names_them_any_more_only_the_build_does(self):
        """The catalog's logical records are the authority of the pin; the build's retention digests keep the bytes regardless."""
        rec = self.st.catalog.build(self.bid)
        self.assertTrue(set(self.docs()) <= set(rec.digests))
        import dataclasses
        from cue.store import schema as S
        cat = self.st.catalog
        keep = S.root_digests(dataclasses.replace(cat, timing=None))
        self.assertTrue(set(self.docs()) <= keep)

    def test_storage_pressure_collection_never_removes_a_pinned_document(self):
        self.retire_and_reset()
        self.st.shared.collect()
        self.st.recover()
        self.assertTrue(all(self.on_disk(d) for d in self.docs()))

    def test_working_data_of_the_same_song_is_collected_while_the_pinned_documents_stay(self):
        self.r.observe(4, song='alpha')
        ts = self.st.catalog.timing.song('alpha')
        obs = [o.digest for o in ts.observations]
        self.st.reset('alpha', reviewed=sorted({o.digest for o in ts.observations} | {c.digest for c in ts.candidates}),
                      mode='management', authorised=True, idle=True, expected_generation=self.r.gen)
        self.assertFalse(any(self.on_disk(d) for d in obs))
        self.assertTrue(all(self.on_disk(d) for d in self.docs()))

    def test_builds_sharing_documents_keep_one_physical_copy(self):
        before = sorted(os.listdir(os.path.join(self.r.root, 'objects')))
        b2 = self.r.publish(self.r.pin(self.rec))
        self.assertEqual(sorted(os.listdir(os.path.join(self.r.root, 'objects'))), before)
        self.assertEqual(sum(1 for n in before if n in self.docs()), 2)
        self.assertEqual(self.st.catalog.build(b2).digests, self.st.catalog.build(self.bid).digests)

    def test_a_distinct_unpinned_revision_is_not_retained_by_the_build(self):
        other = self.r.approved('alpha', 1)
        roots = self.st.references()
        self.assertNotIn(f'build:{self.bid}', roots[other.revision_digest])
        self.assertNotIn(f'build:{self.bid}', roots[other.profile_digest])


class RemovalAndLibraryTests(Base):
    def test_the_store_reports_which_builds_pin_which_revision(self):
        self.assertEqual(self.st.revision_pins(), {('alpha', self.rec.revision_id): [self.bid]})

    def test_a_song_with_a_pinned_revision_cannot_be_removed_by_a_library_edit_or_archived(self):
        before = self.r.state()
        with self.assertRaises(StoreError) as c:
            self.st.commit_library(edit=lambda lib, new: type(lib)(lib.assets, tuple(s for s in lib.songs if s.song_id != 'alpha'), ()),
                                   expected_generation=self.r.gen)
        self.assertEqual(c.exception.code, E.DESTRUCTIVE_TRANSITION)
        self.assertEqual(self.r.state(), before)
        self.assertIn('IN_PUBLISHED_BUILD', [b for _, b in self.st._archive_blockers(['alpha'])])
        self.assertIn('TIMING_KNOWLEDGE_NOT_COVERED_BY_FULL_BACKUP', [b for _, b in self.st._archive_blockers(['alpha'])])   # D-T6-2: the replacement protection

    def test_the_management_review_offers_nothing_for_a_song_a_build_pins(self):
        inv = inventory_from_snapshot(self.st.snapshot())
        plan = R.plan(inv, R.ARCHIVE, ['alpha'])
        self.assertFalse(plan.executable)
        self.assertEqual([(i.entity_id, i.eligible, i.reclaimable_bytes) for i in plan.items], [('alpha', False, 0)])


class CorruptEvidenceTests(Base):
    def tamper(self, data=None, fmt=None):
        p = os.path.join(self.r.root, 'builds', self.bid + '.json')
        raw = rd(p)
        if fmt is not None:
            raw = raw.replace(b'"format":2', b'"format":%d' % fmt, 1)
        os.chmod(p, 0o644)
        with open(p, 'wb') as f:
            f.write(data if data is not None else raw)

    def stray(self):
        """An object nothing names: ordinarily collectable."""
        d = 'ab' * 32
        p = os.path.join(self.r.root, 'objects', d)
        with open(p, 'wb') as f:
            f.write(b'orphan')
        return d

    def assert_protected_and_blocked(self):
        stray = self.stray()
        st = self.r.reopen()
        rep = st.recover()
        self.assertIsNotNone(rep.collection_refused or rep.cleanup_refused)
        self.assertTrue(os.path.exists(os.path.join(self.r.root, 'objects', stray)), 'nothing is collected while a root is not understood')
        self.assertTrue(all(self.on_disk(d) for d in self.docs()))
        self.assertTrue(all(d in st.references() for d in self.docs()))      # the catalog's retention digests still protect them

    def test_a_corrupt_build_file_protects_its_pins_and_blocks_collection(self):
        self.tamper(data=b'{not json')
        self.assert_protected_and_blocked()

    def test_an_unknown_future_build_format_protects_its_pins_and_blocks_collection(self):
        self.tamper(fmt=3)
        self.assert_protected_and_blocked()

    def test_an_unknown_timing_key_in_the_build_protects_its_pins_and_blocks_collection(self):
        doc = json.loads(rd(os.path.join(self.r.root, 'builds', self.bid + '.json')))
        doc['timing']['unexpected'] = []
        from cue.store import fsio
        self.tamper(data=fsio.dumps(doc))
        self.assert_protected_and_blocked()

    def test_a_missing_pinned_document_is_not_an_absent_root(self):
        os.unlink(os.path.join(self.r.root, 'objects', self.rec.profile_digest))
        st = self.r.reopen()
        self.assertIn(self.rec.profile_digest, st.references())
        self.assertEqual(st.readiness(self.bid)[0], 'damaged')
        self.assertIsNotNone(st._objects_not_understood())
        self.assertTrue(any(p.code == E.OBJECT_MISSING for p in st.snapshot().problems))


if __name__ == '__main__':
    unittest.main()
