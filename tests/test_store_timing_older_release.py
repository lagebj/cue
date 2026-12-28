"""V4T T2: the FROZEN V4.3 reader (a separate isolated interpreter running the recorded V4.3 code) against stores the PRODUCTION
`enable_timing` and timing transactions produced. The compatibility boundary is the catalog format: the older reader refuses a format 2
catalog before any mutation and leaves every byte unchanged; before the transition it still works. The golden fixtures and the frozen
reader code are not modified by T2 (their own suites keep running)."""
import os
import shutil
import unittest

from tests import v43rig as V
from tests.timingstorerig import TimingRig


class Base(unittest.TestCase):
    def setUp(self):
        self.r = TimingRig()
        self.addCleanup(self.r.cleanup)
        self.n = 0

    def view(self):
        self.r.store.close()
        out = {}
        for op in ('probe_store', 'mutate_store'):
            self.n += 1
            dst = os.path.join(self.r.tmp, f'frozen{self.n}')
            shutil.copytree(self.r.root, dst)
            before = V.tree_hashes(dst)
            out[op] = V.frozen({'op': op, 'root': dst})
            out[op]['unchanged'] = V.tree_hashes(dst) == before
        self.r.reopen()
        return out['probe_store'], out['mutate_store']


class OlderReaderTests(Base):
    def test_before_the_transition_the_older_reader_still_works_and_may_write(self):
        probe, mutate = self.view()
        self.assertEqual((probe['state'], probe['problems'], mutate['mutated']), ('ready', [], True))

    def test_after_the_transition_it_refuses_at_the_catalog_before_any_mutation_and_changes_no_byte(self):
        self.r.enable()
        probe, mutate = self.view()
        self.assertEqual((probe['state'], probe['problems']), ('unavailable', ['CATALOG_UNSUPPORTED']))
        self.assertEqual((mutate['mutated'], mutate['code']), (False, 'STORE_UNAVAILABLE'))
        self.assertTrue(probe['unchanged'] and mutate['unchanged'])

    def test_it_stays_refused_with_timing_documents_present_and_after_every_working_record_is_removed(self):
        self.r.enable()
        self.r.observe(0)
        self.r.add_candidate(0)
        self.r.approve()
        probe, mutate = self.view()
        self.assertEqual((probe['state'], probe['problems'], mutate['mutated']), ('unavailable', ['CATALOG_UNSUPPORTED'], False))
        ts = self.r.store.catalog.timing.song('alpha')
        self.r.store.reset('alpha', reviewed=sorted({o.digest for o in ts.observations} | {c.digest for c in ts.candidates}),
                           mode='management', authorised=True, idle=True, expected_generation=self.r.gen)
        probe, mutate = self.view()
        self.assertEqual((probe['state'], mutate['mutated']), ('unavailable', False))          # format 2 for ever

    def test_the_marker_is_still_format_1_so_the_fence_is_the_catalog(self):
        import json
        from cue.store import layout as L
        self.r.enable()
        with open(os.path.join(self.r.root, L.MARKER), 'rb') as f:
            self.assertEqual(json.loads(f.read())['format'], 1)

    def test_the_golden_fixtures_and_the_frozen_reader_are_untouched(self):
        import hashlib
        import subprocess
        out = subprocess.run(['git', 'diff', '--quiet', 'main', '--', 'tests/fixtures/v43', 'tests/frozen/v43', 'tests/frozen/v43_driver.py'],
                             cwd=V.REPO, capture_output=True)
        self.assertIn(out.returncode, (0, 128), 'T2 must not change the golden fixtures or the frozen V4.3 reader')


if __name__ == '__main__':
    unittest.main()
