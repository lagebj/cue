"""P01 (PR 30 final remediation): the completion boundary of a backup, ordinary or reconciled, proves that the verified archive
is still present under its final name and is still the one that was verified (directory, manifest and completion marker
identity), after the volume was synchronised and the medium re-proved. An archive that vanished, was replaced or whose manifest
or marker was replaced before that boundary yields no verified evidence, no removal offer and no reclamation authority.
Real temporary files stand in for the volume; this is not hardware evidence, and it is not continuous monitoring."""
import os
import shutil
import unittest

from cue.backup import service as S
from cue.storage import inventory as I
from tests.test_backup_reconcile_integrity import Base


def replace_dir_same_name(path):
    tmp = path + '.copy'
    shutil.copytree(path, tmp)
    shutil.rmtree(path)
    os.rename(tmp, path)


def rewrite_identically(path):
    """Same bytes, new file: a replaced manifest or marker."""
    data = open(path, 'rb').read()
    tmp = path + '.new'
    open(tmp, 'wb').write(data)
    os.replace(tmp, path)


class OrdinaryBackup(Base):
    def run_with(self, at, action):
        def hook(n):
            if n == at:
                action(os.path.join(self.l.media_dir, self.l.archives()[0]))
        self.l.service.fault = hook
        _, tx = self.l.backup('full', setlist_id='show')
        self.l.service.fault = lambda n: None
        return tx['result']

    def assert_no_evidence(self, r):
        self.assertFalse(r['ok'])
        self.assertEqual(r['code'], 'ARCHIVE_CHANGED')
        self.assertNotIn('offer', r)
        self.assertNotIn('verified', [x.status for x in self.l.r.store.snapshot().receipts])
        self.assertNotEqual(self.state(), I.BACKED_UP)
        self.assertNotEqual(self.state('s2'), I.BACKED_UP)

    def test_removal_after_verification_before_synchronisation(self):
        self.assert_no_evidence(self.run_with('archive.parent.syncing', shutil.rmtree))

    def test_removal_during_finalisation(self):
        self.assert_no_evidence(self.run_with('archive.renamed', shutil.rmtree))

    def test_replacement_under_the_same_name(self):
        self.assert_no_evidence(self.run_with('archive.parent.syncing', replace_dir_same_name))

    def test_manifest_replacement(self):
        self.assert_no_evidence(self.run_with('archive.parent.syncing',
                                              lambda d: rewrite_identically(os.path.join(d, 'manifest.json'))))

    def test_completion_marker_replacement(self):
        self.assert_no_evidence(self.run_with('archive.parent.syncing',
                                              lambda d: rewrite_identically(os.path.join(d, 'COMPLETE'))))

    def test_media_removal_during_final_validation(self):
        self.assert_no_evidence(self.run_with('archive.final.validating', lambda d: self.l.system.remove('sdb')))

    def test_an_unchanged_archive_completes(self):
        r = self.run_with('archive.parent.syncing', lambda d: None)
        self.assertTrue(r['ok'])
        self.assertEqual(r['offer'], 'review_material_for_removal')
        self.assertEqual(self.state(), I.BACKED_UP)


class Reconciliation(Base):
    def reconcile_with(self, at, action):
        def hook(n):
            if n == at:
                action(os.path.join(self.l.media_dir, self.l.archives()[0]))
        self.l.service.fault = hook
        r = self.reconcile()['result']
        self.l.service.fault = lambda n: None
        return r

    def assert_refused(self, r):
        self.assertEqual((r['ok'], r['outcome'], r['code']), (False, 'reconciliation_not_durable', 'ARCHIVE_CHANGED'))
        self.assertEqual(r['settled'], [])
        self.assertEqual(self.receipts(), ['interrupted'])
        self.assertNotEqual(self.state(), I.BACKED_UP)

    def test_the_reproduced_removal_before_synchronisation_is_not_a_backup(self):
        self.crash_at('archive.volume.syncing')
        r = self.reconcile_with('archive.parent.syncing', shutil.rmtree)
        self.assert_refused(r)
        self.assertEqual(self.l.archives(), [])
        self.assertEqual(self.reconcile()['result']['outcome'], 'nothing_to_reconcile')   # nothing left to settle; still interrupted
        self.assertEqual(self.receipts(), ['interrupted'])

    def test_replacement_under_the_same_name_does_not_inherit_the_verification(self):
        self.crash_at('archive.volume.syncing')
        self.assert_refused(self.reconcile_with('archive.parent.syncing', replace_dir_same_name))

    def test_manifest_and_marker_replacement(self):
        for fname in ('manifest.json', 'COMPLETE'):
            with self.subTest(fname):
                self.setUp()
                self.crash_at('archive.volume.syncing')
                self.assert_refused(self.reconcile_with('archive.parent.syncing',
                                                        lambda d: rewrite_identically(os.path.join(d, fname))))

    def test_media_removal_during_final_validation(self):
        self.crash_at('archive.volume.syncing')
        r = self.reconcile_with('archive.final.validating', lambda d: self.l.system.remove('sdb'))
        self.assertFalse(r['ok'])
        self.assertEqual(self.receipts(), ['interrupted'])

    def test_a_later_reconciliation_succeeds_after_the_failure(self):
        self.crash_at('archive.volume.syncing')
        self.assert_refused(self.reconcile_with('archive.parent.syncing',
                                                lambda d: rewrite_identically(os.path.join(d, 'COMPLETE'))))
        r = self.reconcile()['result']                       # the archive is intact: a fresh seal is taken and verified again
        self.assertEqual((r['ok'], r['outcome'], len(r['settled'])), (True, 'reconciled', 1))
        self.assertEqual(self.state(), I.BACKED_UP)

    def test_a_unchanged_archive_reconciles(self):
        self.crash_at('archive.volume.syncing')
        r = self.reconcile_with('archive.parent.syncing', lambda d: None)
        self.assertTrue(r['ok'])
        self.assertEqual(self.state(), I.BACKED_UP)


def chunk(d, n=0):
    assets = os.path.join(d, 'assets')
    sub = sorted(os.listdir(assets))[0]
    return os.path.join(assets, sub, sorted(os.listdir(os.path.join(assets, sub)))[n])


def truncate(d):
    p = chunk(d)
    size = os.path.getsize(p)
    with open(p, 'r+b') as f:
        f.truncate(size - 1)


def replace_with_other_file(d):
    p = chunk(d)
    size = os.path.getsize(p)
    os.unlink(p)
    open(p, 'wb').write(b'\x07' * size)


def modify_same_size(d):
    p = chunk(d)
    data = bytearray(open(p, 'rb').read())
    data[0] ^= 0xFF
    st = os.stat(p)
    with open(p, 'r+b') as f:
        f.write(bytes(data))
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))       # even with the old modification time restored: the change time moves


def nested_dir(d):
    return os.path.join(d, 'assets', sorted(os.listdir(os.path.join(d, 'assets')))[0])


PAYLOAD_CHANGES = {
    'remove a chunk': lambda d: os.unlink(chunk(d)),
    'truncate a chunk': truncate,
    'replace a chunk with another file': replace_with_other_file,
    'identical bytes, different identity': lambda d: rewrite_identically(chunk(d)),
    'modify without changing size': modify_same_size,
    'remove a nested directory': lambda d: shutil.rmtree(nested_dir(d)),
    'replace a nested directory': lambda d: replace_dir_same_name(nested_dir(d)),
    'remove the assets directory': lambda d: shutil.rmtree(os.path.join(d, 'assets')),
    'replace the assets directory': lambda d: replace_dir_same_name(os.path.join(d, 'assets')),
}


class PayloadOrdinaryBackup(OrdinaryBackup):
    """P01 (final): the payload chunks are part of the completion boundary, not only the manifest and marker."""

    def test_every_payload_change_after_verification_prevents_verified_evidence(self):
        for what, action in PAYLOAD_CHANGES.items():
            with self.subTest(what):
                self.setUp()
                r = self.run_with('archive.parent.syncing', action)
                self.assert_no_evidence(r)
                snap = self.l.r.store.snapshot()
                self.assertEqual(sorted(s.song_id for s in snap.library.songs), ['s1', 's2'])      # local material intact
                self.assertEqual(self.l.r.store.verify(), [])
                self.assertNotIn('verified', [x.status for x in snap.receipts])

    def test_the_change_is_caught_at_the_other_completion_boundaries_too(self):
        for at in ('archive.renamed', 'archive.parent.synced', 'archive.volume.syncing', 'archive.final.validating'):
            with self.subTest(at):
                self.setUp()
                self.assert_no_evidence(self.run_with(at, lambda d: os.unlink(chunk(d))))

    def test_the_unchanged_payload_completes_and_the_archive_validates_in_full(self):
        r = self.run_with('archive.parent.syncing', lambda d: None)
        self.assertTrue(r['ok'])
        from cue.archive import reader as R
        R.open_archive(self.l.media_dir, self.l.archives()[0], full=True)


class PayloadReconciliation(Reconciliation):
    def test_every_payload_change_after_the_baseline_prevents_reconciliation_and_stays_retryable(self):
        for what, action in PAYLOAD_CHANGES.items():
            with self.subTest(what):
                self.setUp()
                self.crash_at('archive.volume.syncing')
                self.assert_refused(self.reconcile_with('archive.parent.syncing', action))
                self.assertEqual(self.receipts(), ['interrupted'])
                self.assertEqual(self.l.r.store.verify(), [])

    def test_a_chunk_changed_before_the_full_verification_is_caught_by_the_verification(self):
        self.crash_at('archive.volume.syncing')
        d = os.path.join(self.l.media_dir, self.l.archives()[0])
        truncate(d)
        r = self.reconcile()['result']
        self.assertEqual((r['settled'], len(r['unmatched'])), ([], 1))          # reported, nothing recorded
        self.assertEqual(self.receipts(), ['interrupted'])
        self.assertNotEqual(self.state(), I.BACKED_UP)

    def test_a_valid_archive_still_reconciles_and_a_failed_attempt_is_retryable(self):
        self.crash_at('archive.volume.syncing')
        self.assert_refused(self.reconcile_with('archive.parent.syncing',
                                                lambda d: rewrite_identically(chunk(d))))
        r = self.reconcile()['result']
        self.assertEqual((r['ok'], len(r['settled'])), (True, 1))
        self.assertEqual(self.state(), I.BACKED_UP)


if __name__ == '__main__':
    unittest.main()
