"""V4T T0: exercise the ACCEPTED format transition protocol (ADR 0043 section 4.1) and the first synthetic timing transaction
with genuine child-process death at every announced durability boundary, injected EIO and ENOSPC, and the FROZEN V4.3 reader
as the older-release observer. The protocol under test is the investigation prototype `tests/prototypes/t0_transition.py`;
these tests demonstrate that the accepted protocol is sound against the real format 1 plumbing. They are NOT production
integration tests: nothing here proves `enable_timing`, format 2 reading or format 2 recovery exist in `cue/` (that is T2).
Real temporary files, real fsync, real killed processes; simulated: the failure of the disk (an injected errno)."""
import errno
import json
import os
import shutil
import tempfile
import unittest

from cue.store import fsio
from tests import v43rig as V
from tests.prototypes import t0_transition as T
from tests.storerig import run_child

CATALOG_KEYS_IGNORED = ('format', 'generation', 'timing')


def die_at_index(k):
    seen = [0]

    def hook(name):
        if seen[0] == k:
            os._exit(9)
        seen[0] += 1
    return hook


def raise_at_index(k, err):
    seen = [0]

    def hook(name):
        if seen[0] == k:
            seen[0] += 1
            raise OSError(err, os.strerror(err))
        seen[0] += 1
    return hook


def rd(path):
    with open(path, 'rb') as f:
        return f.read()


def library_of(root):
    d = T.raw_catalog(root)
    return {k: v for k, v in d.items() if k not in CATALOG_KEYS_IGNORED and k != 'objects'} | {
        'objects': {k: v for k, v in d['objects'].items() if v['category'] != 'timing'}}


PRISTINE_OBJECTS = set(os.listdir(os.path.join(V.GOLDEN, 'store', 'objects')))


def content_hashes(root):
    """Everything except the catalog, the lock, transaction residue and timing documents: the pre-existing musical content
    (objects, published builds, selection, receipts) the transition must leave byte for byte."""
    return {k: v for k, v in V.tree_hashes(root).items()
            if k not in ('catalog.json', 'lock') and not k.startswith(('pending', 'staging'))
            and not (k.startswith('objects') and k.rsplit(os.sep, 1)[-1] not in PRISTINE_OBJECTS)}


class Base(unittest.TestCase):
    def setUp(self):
        self.w = V.Work()
        self.addCleanup(self.w.cleanup)
        self.pristine_library = library_of(self.w.store)
        self.pristine_content = content_hashes(self.w.store)
        self.pristine_catalog = rd(os.path.join(self.w.store, 'catalog.json'))
        self.n = 0

    def copy(self, root=None):
        self.n += 1
        dst = os.path.join(self.w.tmp, f'case{self.n}')
        shutil.copytree(root or self.w.store, dst)
        return dst

    def transitioned(self):
        root = self.copy()
        self.assertEqual(T.enable_timing(root)['outcome'], 'committed')
        return root

    def frozen_view(self, root):
        """What the frozen V4.3 reader does with this exact state, on a private copy (it recovers and may write)."""
        probe_dir, mutate_dir = self.copy(root), self.copy(root)
        before = V.tree_hashes(probe_dir)
        probe = V.frozen({'op': 'probe_store', 'root': probe_dir})
        mutate = V.frozen({'op': 'mutate_store', 'root': mutate_dir})
        probe['bytes_unchanged'] = V.tree_hashes(probe_dir) == before
        return probe, mutate

    def check_state(self, root, *, committed_expected=None):
        """The invariants every state a transition can leave must satisfy. Returns (observed, probe, mutate)."""
        obs = T.observe(root)
        # F01: a format 2 intent can exist only beside a format 2 catalog (the compatibility fence is the catalog)
        self.assertTrue(not obs['format2_intent'] or obs['catalog_format'] == 2, obs)
        probe, mutate = self.frozen_view(root)
        if obs['catalog_format'] == 2:                                   # the boundary exists: the older reader is fenced out
            self.assertEqual((probe['state'], probe['problems']), ('unavailable', ['CATALOG_UNSUPPORTED']), obs)
            self.assertEqual((mutate['mutated'], mutate['code']), (False, 'STORE_UNAVAILABLE'), obs)
            self.assertTrue(probe['bytes_unchanged'])
        else:                                                            # no boundary yet: a valid format 1 store, fully usable
            self.assertEqual((probe['state'], probe['problems']), ('ready', []), obs)
            self.assertTrue(mutate['mutated'], obs)
        return obs, probe, mutate


class AdmissionTests(Base):
    def test_timing_operations_on_a_format1_store_are_refused_and_write_nothing(self):
        root = self.copy()
        before = V.tree_hashes(root)
        self.assertEqual(T.timing_transaction(root, T.synthetic_timing_document())['code'], T.TIMING_NOT_ENABLED)
        self.assertEqual(V.tree_hashes(root), before)

    def test_an_unresolved_intent_refuses_the_transition(self):
        root = self.copy()
        with open(os.path.join(root, 'pending', '00000000-0000-4000-8000-000000000000.json'), 'wb') as f:
            f.write(b'{"unreadable"')
        before = V.tree_hashes(root)
        self.assertEqual(T.enable_timing(root), {'outcome': 'refused', 'code': 'STORE_NOT_READY'})      # degraded: PENDING_UNREADABLE
        self.assertEqual(V.tree_hashes(root), before)

    def test_the_transition_changes_nothing_but_the_catalog_format_generation_and_timing_key(self):
        root = self.transitioned()
        self.assertEqual(content_hashes(root), self.pristine_content)       # objects, builds, selection, receipts: byte for byte
        self.assertEqual(library_of(root), self.pristine_library)           # semantically identical library
        new = T.raw_catalog(root)
        old = json.loads(self.pristine_catalog)
        self.assertEqual((new['format'], new['generation'], new['timing']), (2, old['generation'] + 1, {'songs': {}}))
        self.assertEqual(T.observe(root)['intents'], [])
        self.assertEqual(sorted(os.listdir(os.path.join(root, 'staging'))), [])

    def test_restart_after_a_durable_transition_is_an_empty_format2_store(self):
        root = self.transitioned()
        st = T.open_and_recover(root)
        self.assertEqual((st['catalog_format'], st['timing_songs'], st['intents'], st['boundary'], st['uncertain']),
                         (2, [], [], True, False))
        self.assertEqual(content_hashes(root), self.pristine_content)       # no selection change: nothing is activated or played

    def test_a_second_transition_is_refused_because_the_store_is_already_format2(self):
        root = self.transitioned()
        self.assertEqual(T.enable_timing(root)['outcome'], 'refused')


class NegativeControlTests(Base):
    """F01, reproduced against the frozen V4.3 reader: the ORIGINAL proposal's state (a format 1 catalog with a format 2
    pending intent) does NOT fence an older reader out. This is why the compatibility boundary is the catalog format."""

    def test_the_original_proposal_leaves_the_older_reader_degraded_but_still_writing(self):
        root = self.copy()
        T.format1_intent_beside_format2_catalog(root)             # name is historical: format 1 catalog + format 2 intent
        obs = T.observe(root)
        self.assertEqual((obs['catalog_format'], obs['format2_intent']), (1, True))
        probe, mutate = self.frozen_view(root)
        self.assertEqual((probe['state'], probe['problems']), ('degraded', ['PENDING_UNREADABLE']))   # reports it ...
        self.assertTrue(mutate['mutated'])                                                           # ... and edits anyway
        self.assertEqual(mutate['generation'], mutate['generation_before'] + 1)

    def test_the_older_reader_advance_makes_the_unrecoverable_intent_look_committed(self):
        root = self.copy()
        T.format1_intent_beside_format2_catalog(root)
        edited = self.copy(root)
        r = V.frozen({'op': 'mutate_store', 'root': edited})
        self.assertTrue(r['mutated'])
        (name, intent), = T.pending(edited)
        self.assertEqual(intent['format'], 2)                      # the older reader kept the intent it cannot read
        # recovery decides commit by `catalog.generation > intent.base_generation`: the older reader's own edit satisfies it
        self.assertGreater(T.raw_catalog(edited)['generation'], intent['base_generation'])

    def test_the_accepted_protocol_never_produces_that_state(self):
        base = self.transitioned()
        names = T.announcements(lambda f: T.timing_transaction(self.copy(base), T.synthetic_timing_document(), fault=f))
        for k in range(len(names) + 1):
            root = self.copy(base)
            run_child(lambda: T.timing_transaction(root, T.synthetic_timing_document(), fault=die_at_index(k)))
            self.assertEqual(T.observe(root)['catalog_format'], 2)   # a format 2 intent always sits beside a format 2 catalog
        names = T.announcements(lambda f: T.enable_timing(self.copy(), f))
        for k in range(len(names) + 1):
            root = self.copy()
            run_child(lambda: T.enable_timing(root, die_at_index(k)))
            obs = T.observe(root)
            self.assertFalse(obs['format2_intent'], (k, obs))      # the transition itself writes only format 1 intents


class TransitionCrashTests(Base):
    def test_every_boundary_leaves_a_state_the_frozen_reader_treats_correctly(self):
        names = T.announcements(lambda f: T.enable_timing(self.copy(), f))
        renamed = names.index('catalog.renamed')
        seen_formats = []
        for k in range(len(names) + 1):
            root = self.copy()
            status = run_child(lambda: T.enable_timing(root, die_at_index(k)))
            self.assertEqual(status, 9 if k < len(names) else 0, (k, names[k:k + 1]))
            obs, probe, mutate = self.check_state(root)
            expect_fmt = 2 if k >= renamed else 1                    # `catalog.renamed` is announced AFTER the rename: the boundary exists from there
            self.assertEqual(obs['catalog_format'], expect_fmt, (k, names[k - 1:k]))
            seen_formats.append(expect_fmt)
            if expect_fmt == 1:                                       # the old catalog stands byte for byte
                self.assertEqual(rd(os.path.join(root, 'catalog.json')), self.pristine_catalog, k)
            # recovery (format 1: the real machine; format 2: the model T2 must provide) ends in a clean, committed state
            rec = T.open_and_recover(root)
            self.assertEqual((rec['catalog_format'], rec['intents'], rec['staging'], rec['uncertain']), (expect_fmt, [], 0, False), k)
            self.assertEqual(rec['generation'], T.raw_catalog(self.w.store)['generation'] + (1 if expect_fmt == 2 else 0))
            self.assertEqual(content_hashes(root), self.pristine_content, k)       # pre-existing musical content intact
            self.assertEqual(library_of(root), self.pristine_library, k)
            if expect_fmt == 1:                                       # recovered format 1 is still a valid, writable V4.3 store
                probe, mutate = self.frozen_view(root)
                self.assertEqual(probe['problems'], [])
        self.assertEqual(seen_formats, sorted(seen_formats))          # monotone: the format never goes back to 1

    def test_a_crash_after_the_rename_clears_the_format1_intent_as_committed(self):
        names = T.announcements(lambda f: T.enable_timing(self.copy(), f))
        k = names.index('intent.clearing')
        root = self.copy()
        run_child(lambda: T.enable_timing(root, die_at_index(k)))
        obs = T.observe(root)
        self.assertEqual((obs['catalog_format'], obs['intents']), (2, [(1, 'commit', self.pristine_generation())]))
        self.assertEqual(T.open_and_recover(root)['intents'], [])

    def pristine_generation(self):
        return json.loads(self.pristine_catalog)['generation']


class TransitionFaultTests(Base):
    def run_with(self, k, err):
        root = self.copy()
        return root, T.enable_timing(root, raise_at_index(k, err))

    def test_eio_at_every_boundary_is_either_nothing_committed_or_visibly_unconfirmed(self):
        names = T.announcements(lambda f: T.enable_timing(self.copy(), f))
        outcomes = {}
        for k in range(len(names)):
            root, res = self.run_with(k, errno.EIO)
            obs, probe, mutate = self.check_state(root)
            outcomes[names[k]] = res['outcome']
            if res['outcome'] == 'failed':                            # before the rename: the format 1 catalog stands, clean
                self.assertEqual((obs['catalog_format'], obs['intents'], obs['staging']), (1, [], 0), names[k])
                self.assertEqual(rd(os.path.join(root, 'catalog.json')), self.pristine_catalog)
            elif res['outcome'] == 'uncertain':                      # renamed, durability unconfirmed: fail closed
                self.assertEqual(obs['catalog_format'], 2)
                self.assertEqual(len(obs['intents']), 1)              # the intent is KEPT: it is the evidence
                self.assertEqual(T.timing_transaction(root, T.synthetic_timing_document())['code'], T.TIMING_UNRECONCILED)
            else:
                self.assertEqual(res['outcome'], 'committed', (names[k], res))
                self.assertEqual(obs['catalog_format'], 2)
            self.assertEqual(content_hashes(root), self.pristine_content, names[k])
            self.assertEqual(library_of(root), self.pristine_library, names[k])
        self.assertEqual(outcomes['catalog.syncing'], 'uncertain')    # the sync after the rename: uncertain durability
        self.assertEqual(outcomes['catalog.renamed'], 'uncertain')
        self.assertEqual(outcomes['catalog.written'], 'failed')
        self.assertEqual(outcomes['intent.begin'], 'failed')
        self.assertEqual(outcomes['intent.clearing'], 'committed')    # housekeeping failure never un-commits
        self.assertIn('failed', outcomes.values())
        self.assertIn('uncertain', outcomes.values())

    def test_enospc_at_every_physical_write_commits_nothing(self):
        names = T.announcements(lambda f: T.enable_timing(self.copy(), f))
        writes = [k for k, n in enumerate(names) if n.startswith('write:')]
        self.assertTrue(writes)
        for k in writes:
            root, res = self.run_with(k, errno.ENOSPC)
            self.assertEqual((res['outcome'], res['code']), ('failed', 'ENOSPC'), names[k])
            obs, _, _ = self.check_state(root)
            self.assertEqual((obs['catalog_format'], obs['intents'], obs['staging']), (1, [], 0))
            self.assertEqual(rd(os.path.join(root, 'catalog.json')), self.pristine_catalog)

    def test_uncertain_durability_resolves_only_when_the_directory_sync_succeeds(self):
        names = T.announcements(lambda f: T.enable_timing(self.copy(), f))
        root, res = self.run_with(names.index('catalog.syncing'), errno.EIO)
        self.assertEqual(res['outcome'], 'uncertain')
        calls = []

        def failing(path):
            calls.append(path)
            raise OSError(errno.EIO, 'injected')
        still = T.open_and_recover(root, sync=failing)               # the disk keeps failing: still unresolved, nothing deleted
        self.assertTrue(still['uncertain'] and not still['boundary'])
        self.assertEqual(len(T.observe(root)['intents']), 1)
        self.assertEqual(T.timing_transaction(root, T.synthetic_timing_document())['code'], T.TIMING_UNRECONCILED)
        done = T.reconcile(root)                                     # sync works: the intent proves what committed
        self.assertEqual((done['uncertain'], done['boundary'], done['intents']), (False, True, []))
        self.assertEqual(T.timing_transaction(root, T.synthetic_timing_document())['outcome'], 'committed')


class FirstTimingTransactionTests(Base):
    def setUp(self):
        super().setUp()
        self.base = self.transitioned()
        self.doc = T.synthetic_timing_document(1)

    def test_a_commit_adds_exactly_one_content_addressed_document(self):
        root = self.copy(self.base)
        res = T.timing_transaction(root, self.doc)
        self.assertEqual(res['outcome'], 'committed')
        cat = T.raw_catalog(root)
        self.assertEqual(cat['objects'][res['digest']]['category'], 'timing')
        self.assertEqual(cat['timing']['songs']['alpha']['observations'][0]['digest'], res['digest'])
        self.assertEqual(content_hashes(root), self.pristine_content)   # the timing document is not musical content

    def test_every_boundary_gives_old_or_new_timing_state_never_a_partial_one(self):
        names = T.announcements(lambda f: T.timing_transaction(self.copy(self.base), self.doc, fault=f))
        renamed = names.index('catalog.renamed')
        digest = __import__('hashlib').sha256(self.doc).hexdigest()
        base_gen = T.raw_catalog(self.base)['generation']
        for k in range(len(names) + 1):
            root = self.copy(self.base)
            status = run_child(lambda: T.timing_transaction(root, self.doc, fault=die_at_index(k)))
            self.assertEqual(status, 9 if k < len(names) else 0)
            obs = T.observe(root)
            self.assertEqual(obs['catalog_format'], 2)
            probe, mutate = self.frozen_view(root)                      # the frozen reader refuses every state, and edits nothing
            self.assertEqual((probe['problems'], mutate['code']), (['CATALOG_UNSUPPORTED'], 'STORE_UNAVAILABLE'), k)
            self.assertTrue(probe['bytes_unchanged'])
            new = k >= renamed
            self.assertEqual(obs['generation'], base_gen + (1 if new else 0), k)
            T.open_and_recover(root)
            rec = T.observe(root)
            self.assertEqual((rec['intents'], rec['staging']), ([], 0), k)
            self.assertEqual(rec['timing_songs'], ['alpha'] if new else [], k)
            self.assertEqual(os.path.exists(os.path.join(root, 'objects', digest)), new, k)   # no orphan document either way
            self.assertEqual(content_hashes(root), self.pristine_content, k)

    def test_enospc_and_eio_inside_the_first_timing_transaction_leave_the_old_state(self):
        names = T.announcements(lambda f: T.timing_transaction(self.copy(self.base), self.doc, fault=f))
        base_bytes = rd(os.path.join(self.base, 'catalog.json'))
        for k, n in enumerate(names):
            if not (n.startswith('write:') or n in ('catalog.before', 'catalog.written', 'object.written', 'intent.written')):
                continue
            for err in (errno.EIO, errno.ENOSPC):
                root = self.copy(self.base)
                res = T.timing_transaction(root, self.doc, fault=raise_at_index(k, err))
                self.assertEqual(res['outcome'], 'failed', (n, err))
                self.assertEqual(rd(os.path.join(root, 'catalog.json')), base_bytes)
                self.assertEqual((T.observe(root)['intents'], T.observe(root)['staging']), ([], 0))
                # directory order is not specified: compare the sorted names AND the bytes of every object (review F02)
                got = sorted(os.listdir(os.path.join(root, 'objects')))
                self.assertEqual(got, sorted(os.listdir(os.path.join(self.base, 'objects'))), (n, err))
                for name in got:
                    self.assertEqual(rd(os.path.join(root, 'objects', name)), rd(os.path.join(self.base, 'objects', name)), (n, err, name))

    def test_uncertain_catalog_durability_in_a_timing_transaction_refuses_the_next_one(self):
        names = T.announcements(lambda f: T.timing_transaction(self.copy(self.base), self.doc, fault=f))
        root = self.copy(self.base)
        res = T.timing_transaction(root, self.doc, fault=raise_at_index(names.index('catalog.syncing'), errno.EIO))
        self.assertEqual(res['outcome'], 'uncertain')
        self.assertEqual(T.timing_transaction(root, T.synthetic_timing_document(2))['code'], T.TIMING_UNRECONCILED)
        self.assertEqual(T.reconcile(root)['intents'], [])
        self.assertEqual(T.timing_transaction(root, T.synthetic_timing_document(2))['outcome'], 'committed')

    def test_identical_document_bytes_are_stored_once_but_each_transaction_is_distinct(self):
        root = self.copy(self.base)
        a = T.timing_transaction(root, self.doc)
        b = T.timing_transaction(root, self.doc)
        self.assertEqual((a['outcome'], b['outcome'], a['digest']), ('committed', 'committed', b['digest']))
        obs = T.raw_catalog(root)['timing']['songs']['alpha']['observations']
        self.assertEqual(len(obs), 2)                                  # two logical records ...
        self.assertEqual(len([d for d in T.raw_catalog(root)['objects'].values() if d['category'] == 'timing']), 1)   # ... one object


class OneWayTests(Base):
    def test_removing_all_timing_material_does_not_lower_the_format(self):
        root = self.transitioned()
        self.assertEqual(T.timing_transaction(root, T.synthetic_timing_document())['outcome'], 'committed')
        after = T.reset_timing(root)
        self.assertEqual((after['catalog_format'], after['timing_songs']), (2, []))
        self.assertEqual(content_hashes(root), self.pristine_content)
        probe, mutate = self.frozen_view(root)
        self.assertEqual((probe['state'], probe['problems'], mutate['code']),
                         ('unavailable', ['CATALOG_UNSUPPORTED'], 'STORE_UNAVAILABLE'))
        self.assertEqual(T.enable_timing(root)['outcome'], 'refused')   # and there is no way back through the protocol

    def test_a_valid_pre_transition_store_stays_usable_by_the_older_reader(self):
        probe, mutate = self.frozen_view(self.w.store)
        self.assertEqual((probe['state'], probe['problems'], mutate['mutated']), ('ready', [], True))


if __name__ == '__main__':
    unittest.main()
