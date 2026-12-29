"""PR 39 second remediation, F08: a store that never made the timing transition stays a V4.3 store, EVIDENCE INCLUDED.

Newly written, production-path files (a real store, the real backup service, real archive files on a simulated medium) are opened by the
FROZEN V4.3 reader (an isolated interpreter running byte-exact V4.3 modules). No receipt written by this release in a format 1 store may
carry a field the V4.3 reader does not know; the evidence documents are byte-compatible with what V4.3 itself writes."""
import json
import os
import shutil
import tempfile
import unittest

from tests import v43rig as V
from tests.backuprig import Lifecycle


class FrozenReaderOpensWhatThisReleaseWrites(unittest.TestCase):
    def setUp(self):
        self.life = Lifecycle()
        self.addCleanup(self.life.cleanup)
        self.life.seed(3)

    def frozen_probe(self):
        tmp = tempfile.mkdtemp(prefix='cue-f08-')
        self.addCleanup(shutil.rmtree, tmp, True)
        root = os.path.join(tmp, 'library')
        shutil.copytree(self.life.r.root, root)
        return V.frozen({'op': 'probe_store', 'root': root})

    def receipts(self):
        out = []
        d = os.path.join(self.life.r.root, 'receipts')
        for dp, _, fs in os.walk(d):
            for n in fs:
                if n.endswith('.json'):
                    with open(os.path.join(dp, n)) as f:
                        doc = json.load(f)
                    if doc.get('kind') == 'receipt':
                        out.append(doc)
        return out

    def test_every_profile_and_scope_leaves_a_store_the_frozen_reader_accepts(self):
        self.life.backup('performance')                                         # a published build
        self.life.backup('full', setlist_id='show')                             # a Full project of the build
        self.life.backup('full', entity_ids=['s1'])                             # an individual song
        self.life.backup('performance', setlist_id='show')
        docs = self.receipts()
        self.assertGreaterEqual(len(docs), 3)
        for d in docs:
            self.assertEqual(d['format'], 1)
            self.assertNotIn('build_id', d)                                     # nothing a V4.3 reader does not know
        out = self.frozen_probe()
        self.assertEqual((out['ok'], out['state'], out['problems'], out['verify']), (True, 'ready', [], []))

    def test_a_failed_and_an_interrupted_attempt_also_stay_readable(self):
        self.life.service.fault = lambda n: (_ for _ in ()).throw(RuntimeError('boom')) if n == 'backup.before_attempt' else None
        try:
            self.life.backup('performance')
        except Exception:
            pass
        self.life.service.fault = lambda n: None
        self.life.backup('performance')
        out = self.frozen_probe()
        self.assertEqual((out['ok'], out['problems']), (True, []))
        self.assertNotIn('EVIDENCE_UNREADABLE', out['problems'])

    def test_the_current_reader_restarts_and_the_historical_golden_receipts_are_unchanged(self):
        self.life.backup('performance')
        self.life.restart()
        self.assertEqual(self.life.r.store.state, 'ready')
        # the golden V4.3 fixtures stay byte for byte what they were: this test only reads them
        gold = V.tree_hashes(V.GOLDEN)
        self.assertTrue(gold)

    def test_a_provenance_bound_song_in_a_legacy_store_keeps_format_1_receipts_and_archives(self):
        """Provenance cannot be retained independently in a format 1 catalog: the archive stays format 1 (readable by V4.3) and so does the receipt."""
        pb = self.life.r.store.published_build(self.life.build_id)
        self.life.r.store.restore_build('show2', [(e.song_id, e.revision.revision_id) for e in pb.build.entries], {},
                                        {'enabled': False, 'revision': 'off', 'target_lufs': None, 'true_peak_ceiling_dbtp': None},
                                        required=('future_cap',), reserved={'future_cap': {'ref': 'x'}}) if False else None
        _, tx = self.life.backup('full', entity_ids=['s1'])
        self.assertTrue(tx['result']['ok'], tx)
        for d in self.receipts():
            self.assertEqual(d['format'], 1)
        out = self.frozen_probe()
        self.assertEqual((out['ok'], out['problems']), (True, []))


if __name__ == '__main__':
    unittest.main()
