"""V4T T0: the FROZEN V4.3 reader (byte-exact copies of the merged V4.3 modules, run in an isolated interpreter) as the
older-release reference. It demonstrates actual historical behaviour, not an approximation: format 1 stores and archives are
read and restored, a format 2 catalog or archive is refused as UNSUPPORTED (never as corruption), nothing is rewritten, and no
library mutation is possible in a store the older reader does not support. The 'future writer' documents are synthetic files
built by `tests/v43rig.py`; no production module writes format 2. Real files; no hardware."""
import hashlib
import json
import os
import subprocess
import unittest

from tests import v43rig as V
from tests.test_v43_golden_compat import expected


class FrozenBase(unittest.TestCase):
    def setUp(self):
        self.w = V.Work()
        self.addCleanup(self.w.cleanup)
        self.gen = V.generated()
        self.exp = expected()


class FrozenReferenceTests(unittest.TestCase):
    def test_the_vendored_files_are_the_recorded_bytes(self):
        with open(os.path.join(V.FROZEN_DIR, 'MANIFEST.json')) as f:
            man = json.load(f)
        self.assertEqual(man['source_commit'], V.SOURCE_COMMIT)
        on_disk = set()
        for d, _, fs in os.walk(os.path.join(V.FROZEN_DIR, 'cue')):
            for n in fs:
                if n.endswith('.py'):
                    on_disk.add(os.path.relpath(os.path.join(d, n), V.FROZEN_DIR))
        self.assertEqual(on_disk, set(man['files']))
        for rel, want in man['files'].items():
            self.assertEqual(V.sha_file(os.path.join(V.FROZEN_DIR, rel)), want, rel)

    def test_the_vendored_files_equal_the_merged_v43_blobs_when_history_is_available(self):
        have = subprocess.run(['git', 'cat-file', '-e', V.SOURCE_COMMIT + '^{commit}'], cwd=V.REPO, capture_output=True)
        if have.returncode != 0:
            self.skipTest('the V4.3 commit is not in this clone (shallow history); the recorded digests above still bind it')
        with open(os.path.join(V.FROZEN_DIR, 'MANIFEST.json')) as f:
            man = json.load(f)
        for rel in man['files']:
            blob = subprocess.run(['git', 'show', f'{V.SOURCE_COMMIT}:{rel}'], cwd=V.REPO, capture_output=True, check=True).stdout
            self.assertEqual(hashlib.sha256(blob).hexdigest(), man['files'][rel], rel)

    def test_the_reference_imports_nothing_but_the_frozen_modules(self):
        w = V.Work()
        self.addCleanup(w.cleanup)
        out = V.frozen({'op': 'probe_store', 'root': w.store})
        self.assertEqual(out['foreign_modules'], [])
        self.assertEqual(out['frozen_cue'], os.path.join(V.FROZEN_DIR, 'cue'))


class FrozenFormat1Tests(FrozenBase):
    def test_the_frozen_reader_opens_the_golden_store(self):
        out = V.frozen({'op': 'probe_store', 'root': self.w.store})
        self.assertEqual((out['ok'], out['state'], out['problems'], out['verify']), (True, 'ready', [], []))
        self.assertEqual((out['generation'], out['songs'], out['assets'], out['objects']), (6, ['alpha', 'beta', 'gamma', 'idea'], 5, 5))
        ids = self.gen['builds']
        self.assertEqual((out['active'], out['previous']), (ids['build_gains'], ids['build_unity']))
        self.assertEqual(out['builds'], sorted(ids.values()))

    def test_a_valid_format1_store_stays_writable_by_the_older_reader(self):
        """The boundary does not exist yet: a pre-transition store is a perfectly good V4.3 store (ADR 0043 section 4.1)."""
        out = V.frozen({'op': 'mutate_store', 'root': self.w.store})
        self.assertEqual((out['ok'], out['mutated']), (True, True))
        self.assertEqual(out['generation'], out['generation_before'] + 1)

    def test_the_frozen_reader_agrees_with_the_frozen_identities_of_every_archive(self):
        for key, e in self.exp['archives'].items():
            with self.subTest(archive=key):
                a = V.frozen({'op': 'identities', 'dir': self.w.archives, 'name': e['name']})
                self.assertEqual((a['identity'], a['fingerprints'], a['manifest_sha256']),
                                 (e['identity'], e['fingerprints'], e['manifest_sha256']))
                p = V.frozen({'op': 'probe_archive', 'dir': self.w.archives, 'name': e['name']})
                self.assertEqual((p['ok'], p['format'], p['profile'], p['songs'], p['assets']),
                                 (True, 1, e['profile'], e['songs'], e['assets']))

    def test_the_frozen_reader_restores_each_golden_archive_without_activating(self):
        for key, e in self.exp['archives'].items():
            with self.subTest(archive=key):
                r = V.frozen({'op': 'restore', 'dir': self.w.archives, 'name': e['name']})
                self.assertEqual((r['ok'], r['executable'], r['restored'], r['activates'], r['starts_audio']),
                                 (True, True, True, False, False))
                self.assertEqual((r['after']['active'], r['after']['previous'], r['after']['problems']), (None, None, []))
                self.assertEqual(r['after']['songs'], e['songs'])
                self.assertEqual(r['unsupported_required'], [x for x in e['required'] if x != 'legacy_cue'])
        r = V.frozen({'op': 'restore', 'dir': self.w.archives, 'name': self.exp['archives']['performance_reserved']['name']})
        (state,) = r['build_readiness'].values()
        self.assertEqual(state, [False, [['CAPABILITY_UNSUPPORTED']]])      # unready, never reinterpreted


class FrozenFormat2RefusalTests(FrozenBase):
    def format2_store(self):
        V.make_format2_catalog(self.w.store, {'songs': {'alpha': {'observations': [], 'candidates': [], 'revisions': [],
                                                                  'working': {}}}})

    def test_a_format2_catalog_is_refused_as_unsupported_not_as_corruption(self):
        self.format2_store()
        out = V.frozen({'op': 'probe_store', 'root': self.w.store})
        self.assertEqual((out['ok'], out['state']), (True, 'unavailable'))
        self.assertEqual(out['problems'], ['CATALOG_UNSUPPORTED'])
        self.assertNotIn('CATALOG_CORRUPT', out['problems'])
        self.assertIsNone(out['songs'])

    def test_generic_corruption_is_a_different_refusal(self):
        p = os.path.join(self.w.store, 'catalog.json')
        with open(p, 'rb') as f:
            doc = json.loads(f.read())
        doc['timing'] = {'songs': {}}                       # an unknown key at format 1: STORE_CORRUPT
        with open(p, 'wb') as f:
            f.write(V.canonical(doc))
        out = V.frozen({'op': 'probe_store', 'root': self.w.store})
        self.assertEqual((out['state'], out['problems']), ('unavailable', ['CATALOG_CORRUPT']))

    def test_no_library_mutation_is_possible_and_no_byte_changes(self):
        self.format2_store()
        before = V.tree_hashes(self.w.store)
        out = V.frozen({'op': 'mutate_store', 'root': self.w.store})
        self.assertEqual((out['ok'], out['mutated'], out['code']), (True, False, 'STORE_UNAVAILABLE'))
        self.assertEqual(V.tree_hashes(self.w.store), before)       # nothing read-modified, rewritten, collected or deleted

    def test_musical_data_is_preserved_byte_for_byte_when_the_newer_format_is_refused(self):
        self.format2_store()
        before = {k: v for k, v in V.tree_hashes(self.w.store).items() if not k.startswith('catalog')}
        V.frozen({'op': 'probe_store', 'root': self.w.store})
        V.frozen({'op': 'mutate_store', 'root': self.w.store})
        after = {k: v for k, v in V.tree_hashes(self.w.store).items() if not k.startswith('catalog')}
        self.assertEqual(after, before)
        self.assertEqual(len([k for k in after if k.startswith('objects')]), 5)
        self.assertEqual(len([k for k in after if k.startswith('builds')]), 3)

    def test_a_format2_archive_is_refused_before_the_manifest_is_read_further(self):
        name = self.exp['archives']['performance']['name']
        V.make_format2_archive(os.path.join(self.w.archives, name))
        out = V.frozen({'op': 'probe_archive', 'dir': self.w.archives, 'name': name})
        self.assertEqual((out['ok'], out['code']), (False, 'ARCHIVE_UNSUPPORTED_FORMAT'))
        r = V.frozen({'op': 'restore', 'dir': self.w.archives, 'name': name})
        self.assertFalse(r['ok'])
        self.assertEqual(r['stage'], 'plan')

    def test_a_format2_manifest_under_a_format1_marker_is_also_unsupported(self):
        name = self.exp['archives']['full']['name']
        V.make_format2_archive(os.path.join(self.w.archives, name), marker_format=1)
        out = V.frozen({'op': 'probe_archive', 'dir': self.w.archives, 'name': name})
        self.assertEqual((out['ok'], out['code']), (False, 'ARCHIVE_UNSUPPORTED_FORMAT'))

    def test_archive_damage_is_a_different_refusal(self):
        name = self.exp['archives']['performance']['name']
        with open(os.path.join(self.w.archives, name, 'manifest.json'), 'ab') as f:
            f.write(b' ')
        out = V.frozen({'op': 'probe_archive', 'dir': self.w.archives, 'name': name})
        self.assertEqual((out['ok'], out['code']), (False, 'MANIFEST_DIGEST_MISMATCH'))

    def test_a_format2_archive_leaves_the_archive_bytes_unchanged(self):
        name = self.exp['archives']['performance']['name']
        V.make_format2_archive(os.path.join(self.w.archives, name))
        before = V.tree_hashes(self.w.archives)
        V.frozen({'op': 'probe_archive', 'dir': self.w.archives, 'name': name})
        V.frozen({'op': 'restore', 'dir': self.w.archives, 'name': name})
        self.assertEqual(V.tree_hashes(self.w.archives), before)


if __name__ == '__main__':
    unittest.main()
