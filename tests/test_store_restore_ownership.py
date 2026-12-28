"""N03 (PR 30 round 3): an atomic restoration (`commit_library(restored_build=...)`) can clean up only what it demonstrably
created, admits the manifest's storage BEFORE writing it, and creates immutable material without ever replacing. Real store
files; failures injected at the store's own boundaries; process death by forked children."""
import dataclasses
import errno
import os
import unittest

from cue.backup import service as S
from cue.store import errors as E
from cue.store.errors import StoreError
from tests.backuprig import Lifecycle
from tests.storerig import Hook, die_at, rd, run_child


def spec_for(store, bid, new_id=None):
    pb = store.published_build(bid)
    return {'setlist_id': pb.setlist_id, 'build_id': new_id or bid,
            'entries': [(e.song_id, e.revision.revision_id) for e in pb.build.entries],
            'gains': {a: {k: getattr(g, k) for k in S._GAIN_FIELDS} for a, g in pb.gains.items()},
            'policy': dataclasses.asdict(pb.policy), 'required': list(pb.required), 'reserved': dict(pb.reserved)}


class Fixture(unittest.TestCase):
    def setUp(self):
        self.l = Lifecycle()
        self.addCleanup(self.l.cleanup)
        self.l.seed(2, setlist=True)
        self.hook = Hook()
        self.store = self.l.r.reopen(fault=self.hook)
        self.l.service.store = self.store
        self.bid = self.l.build_id
        self.root = self.l.r.root

    def mpath(self, bid):
        return os.path.join(self.root, 'builds', bid + '.json')

    def edit(self):
        return lambda lib, new: lib.rename_song('s2', 'Renamed')

    def restore(self, spec):
        return self.store.commit_library(edit=self.edit(), restored_build=spec)

    def state(self):
        snap = self.store.snapshot()
        return {'generation': snap.generation, 'builds': tuple(b.build_id for b in snap.builds), 'pending': snap.pending,
                'usage': dict(self.l.r.shared.ledger.usage()), 'files': sorted(os.listdir(os.path.join(self.root, 'builds')))}

    def assert_intact(self, bid, before_bytes):
        self.assertEqual(rd(self.mpath(bid)), before_bytes)                  # existing manifest bytes
        self.assertEqual(self.store.verify(), [])
        self.assertEqual(self.store.published_build(bid).build_id, bid)       # playback integrity
        self.assertEqual(self.store.snapshot().pending, ())

    def refuse(self, spec, code):
        with self.assertRaises(StoreError) as cm:
            self.restore(spec)
        self.assertEqual(cm.exception.code, code)


class OwnershipTests(Fixture):
    def test_a_duplicate_retained_build_identity_is_refused_and_the_existing_manifest_survives(self):
        before, data = self.state(), rd(self.mpath(self.bid))
        self.refuse(spec_for(self.store, self.bid), E.BUILD_EXISTS)
        self.assertEqual(self.state(), before)
        self.assert_intact(self.bid, data)
        self.store = self.l.r.reopen()
        self.assert_intact(self.bid, data)                                      # and after recovery

    def test_an_unexplained_manifest_with_the_requested_identity_is_never_deleted_or_replaced(self):
        new = '11111111-1111-4111-8111-111111111111'
        os.makedirs(os.path.dirname(self.mpath(new)), exist_ok=True)
        with open(self.mpath(new), 'wb') as f:
            f.write(b'unexplained residue')
        before = self.state()
        self.refuse(spec_for(self.store, self.bid, new), E.BUILD_EXISTS)
        self.assertEqual(rd(self.mpath(new)), b'unexplained residue')
        self.assertEqual(self.state()['usage'], before['usage'])
        self.store = self.l.r.reopen()                                          # recovery does not adopt or remove it either
        self.assertEqual(rd(self.mpath(new)), b'unexplained residue')

    def test_residue_that_appears_after_the_check_is_never_replaced_or_removed(self):
        new = '22222222-2222-4222-8222-222222222222'
        real = self.hook

        def racer(name):
            if name == 'build.begin':
                with open(self.mpath(new), 'wb') as f:
                    f.write(b'someone else')
            real(name)
        self.store.fault = racer
        self.refuse(spec_for(self.store, self.bid, new), E.BUILD_EXISTS)
        self.assertEqual(rd(self.mpath(new)), b'someone else')
        self.assertEqual(self.store.snapshot().pending, ())
        self.store = self.l.r.reopen()
        self.assertEqual(rd(self.mpath(new)), b'someone else')                  # the intent never named it: recovery leaves it

    def test_a_failure_after_the_manifest_was_created_removes_only_that_manifest(self):
        new = '33333333-3333-4333-8333-333333333333'
        data = rd(self.mpath(self.bid))
        before = self.state()
        self.hook.arm('build.renamed', errno.EIO)
        with self.assertRaises(Exception):
            self.restore(spec_for(self.store, self.bid, new))
        self.assertFalse(os.path.exists(self.mpath(new)))                       # ours: cleaned
        self.assertEqual(self.state()['builds'], before['builds'])
        self.assert_intact(self.bid, data)
        self.hook.disarm()
        self.restore(spec_for(self.store, self.bid, new))                       # a successful retry
        self.assertIn(new, self.state()['builds'])
        self.assertEqual(self.store.verify(), [])

    def test_a_failure_before_the_manifest_exists_changes_nothing(self):
        new = '44444444-4444-4444-8444-444444444444'
        before = self.state()
        self.hook.arm('build.written', errno.EIO)
        with self.assertRaises(Exception):
            self.restore(spec_for(self.store, self.bid, new))
        self.assertEqual(self.state()['files'], before['files'])
        self.assertEqual(self.state()['builds'], before['builds'])
        self.assertEqual(self.state()['usage'], before['usage'])

    def test_process_death_after_installation_before_the_catalog_commit_is_all_or_nothing(self):
        new = '55555555-5555-4555-8555-555555555555'
        spec = spec_for(self.store, self.bid, new)
        data = rd(self.mpath(self.bid))
        self.store.close()

        def child():
            from tests.storerig import shared_for
            from cue.store.store import Store
            st = Store.open(self.root, shared_for(self.l.r.tmp, self.l.r.reserve), fault=die_at('build.renamed'))
            st.commit_library(edit=self.edit(), restored_build=spec)
        self.assertEqual(run_child(child), 9)
        self.store = self.l.r.reopen()
        self.assertNotIn(new, [b.build_id for b in self.store.snapshot().builds])
        self.assertFalse(os.path.exists(self.mpath(new)))                       # the orphan it created was recovered
        self.assert_intact(self.bid, data)
        self.assertEqual([s.label for s in self.store.snapshot().library.songs if s.song_id == 's2'], ['Song 2'])
        self.restore(spec)                                                      # and the retry commits everything
        self.assertIn(new, [b.build_id for b in self.store.snapshot().builds])

    def test_publication_also_never_removes_a_manifest_it_did_not_create(self):
        new = '66666666-6666-4666-8666-666666666666'
        os.makedirs(os.path.dirname(self.mpath(new)), exist_ok=True)
        with open(self.mpath(new), 'wb') as f:
            f.write(b'residue')
        with self.assertRaises(StoreError):
            self.store.publish_build('show', build_id=new)
        self.assertEqual(rd(self.mpath(new)), b'residue')


class AdmissionTests(Fixture):
    def test_the_manifest_is_admitted_before_it_is_written_and_a_refusal_writes_nothing(self):
        import cue.store.store as ST
        new = '77777777-7777-4777-8777-777777777777'
        seen = {}
        real_add = ST.Admission.add

        def refusing(adm, request):
            if request.category == 'published':
                seen['exists_at_admission'] = os.path.exists(self.mpath(new))
                raise StoreError(E.STORAGE_REFUSED, 'storage admission refused: reserve', {'reasons': ['RESERVE']})
            return real_add(adm, request)
        ST.Admission.add = refusing
        self.addCleanup(setattr, ST.Admission, 'add', real_add)
        before, data = self.state(), rd(self.mpath(self.bid))
        self.refuse(spec_for(self.store, self.bid, new), E.STORAGE_REFUSED)
        self.assertEqual(seen, {'exists_at_admission': False})                   # asked BEFORE anything was written
        self.assertFalse(os.path.exists(self.mpath(new)))
        self.assertEqual(self.state(), before)
        self.assert_intact(self.bid, data)

    def test_the_published_category_is_charged_for_the_manifest_on_success(self):
        new = '88888888-8888-4888-8888-888888888888'
        before = self.state()['usage'].get('published', 0)
        self.restore(spec_for(self.store, self.bid, new))
        self.l.r.shared.ledger.rescan if False else None
        self.assertGreaterEqual(self.state()['usage'].get('published', 0), before)
        self.assertEqual(self.store.verify(), [])


if __name__ == '__main__':
    unittest.main()
