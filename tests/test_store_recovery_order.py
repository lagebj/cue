"""PR 28 review finding F02: validate retention roots BEFORE destructive recovery.

Recovery runs in phases: inspect authoritative metadata and transaction evidence (read-only), establish which retention
roots are understood, decide what is demonstrably abandoned technical residue, clean ONLY that, then reconcile usage and
report. Unknown is never absent: while a root cannot be understood nothing meaningful is deleted and no transaction
evidence is erased. Real files in a real temporary store; process death is a real forked child."""
import errno
import json
import os
import unittest
from unittest import mock

from cue.store import errors as E
from cue.store import fsio
from cue.store import layout as L
from cue.store.store import Store
from tests.storerig import Rig, audio, baseline, die_at, rd, run_child, second_build, shared_for, sha


def path(r, *parts):
    return os.path.join(r.root, *parts)


def put(p, data, mode=0o600):
    with open(p, 'wb') as f:
        f.write(data)
    os.chmod(p, mode)


def edit_json(p, fn):
    doc = json.loads(rd(p))
    fn(doc)
    put(p, json.dumps(doc, sort_keys=True, separators=(',', ':')).encode())


def orphan(r, seed=99) -> str:
    """An object no root names: proven unreferenced technical residue once every root is understood."""
    data = audio(seed, 700)
    d = sha(data)
    put(path(r, L.OBJECTS, d), data, 0o444)
    return d


def stage_residue(r) -> str:
    d = path(r, L.STAGING, L.new_id())
    os.makedirs(d)
    put(os.path.join(d, 'obj-0'), b'x' * 500)
    return d


def codes(st):
    return {p.code for p in st.snapshot().problems}


class Base(unittest.TestCase):
    def make(self):
        self.r = Rig()
        self.addCleanup(self.r.cleanup)
        self.b1 = baseline(self.r)
        return self.r

    def manifest(self, bid):
        return path(self.r, L.BUILDS, bid + '.json')


class DanglingSelectionTests(Base):
    def test_an_active_selection_naming_an_unlisted_manifest_deletes_nothing(self):
        r = self.make()
        r.store.close()
        edit_json(path(r, L.CATALOG), lambda d: d.update(builds=[]))          # the catalog loses its build record
        dig = orphan(r)
        st = r.reopen()
        self.assertTrue(os.path.isfile(self.manifest(self.b1)))               # the evidence is not deleted
        self.assertIn(E.SELECTION_DANGLING, codes(st))
        rep = st.report
        self.assertIn('SELECTION_DANGLING', rep.cleanup_refused)
        self.assertEqual((rep.builds_removed, rep.objects_removed), (0, 0))
        self.assertTrue(os.path.isfile(st.objects.path(dig)))                 # nor an object while a root is not understood
        self.assertEqual(st.snapshot().state, 'degraded')
        for _ in range(2):                                                    # and repeated recovery stays conservative
            rep = r.reopen().report
            self.assertTrue(os.path.isfile(self.manifest(self.b1)))
            self.assertEqual(rep.objects_removed, 0)

    def test_a_dangling_previous_selection_deletes_nothing(self):
        r = self.make()
        b2 = second_build(r)
        r.store.activate(b2, idle=True)                                       # previous = b1
        r.store.close()
        edit_json(path(r, L.CATALOG), lambda d: d.update(builds=[b for b in d['builds'] if b['build_id'] != self.b1]))
        dig = orphan(r)
        st = r.reopen()
        self.assertIn(E.SELECTION_DANGLING, codes(st))
        self.assertTrue(os.path.isfile(self.manifest(self.b1)))
        self.assertTrue(os.path.isfile(st.objects.path(dig)))
        self.assertTrue(os.path.isfile(self.manifest(b2)))

    def test_recovery_resumes_when_the_dangling_root_is_repaired(self):
        r = self.make()
        r.store.close()
        saved = rd(path(r, L.CATALOG))
        edit_json(path(r, L.CATALOG), lambda d: d.update(builds=[]))
        dig = orphan(r)
        st = r.reopen()
        self.assertTrue(os.path.isfile(st.objects.path(dig)))
        st.close()
        put(path(r, L.CATALOG), saved)                                        # the operator restores the catalog
        st = r.reopen()
        self.assertEqual(st.snapshot().state, 'ready')
        self.assertFalse(os.path.exists(st.objects.path(dig)))                # now provably unreferenced: collected
        self.assertTrue(os.path.isfile(self.manifest(self.b1)))


class UnderstandingTests(Base):
    def test_a_missing_retained_object_protects_an_orphan_object_but_not_staging(self):
        r = self.make()
        r.store.close()
        retained = sorted(os.listdir(path(r, L.OBJECTS)))[0]
        os.chmod(path(r, L.OBJECTS, retained), 0o600)
        os.unlink(path(r, L.OBJECTS, retained))
        dig = orphan(r)
        res = stage_residue(r)
        allocated_before = fsio.physical_bytes(res)                          # measured, never assumed (tmpfs differs)
        self.assertTrue(os.path.isdir(res))                                  # the residue exists
        st = r.reopen()
        rep = st.report
        self.assertIn(E.OBJECT_MISSING, codes(st))
        self.assertTrue(os.path.isfile(st.objects.path(dig)))                # might be recoverable content
        self.assertIn('OBJECT_MISSING', rep.collection_refused)
        self.assertEqual(rep.objects_removed, 0)
        self.assertFalse(os.path.exists(res))                                # abandoned staging is safe residue
        self.assertEqual(rep.staging_removed, 1)
        self.assertEqual(rep.bytes_freed, allocated_before)                   # exactly what the filesystem had allocated

    def test_an_unreadable_intent_is_kept_and_blocks_all_cleanup(self):
        r = self.make()
        r.store.close()
        bad = path(r, L.PENDING, L.new_id() + '.json')
        put(bad, b'{ not json')
        dig, res = orphan(r), stage_residue(r)
        st = r.reopen()
        self.assertIn(E.PENDING_UNREADABLE, codes(st))
        self.assertTrue(os.path.isfile(bad))                                   # evidence is not erased
        self.assertTrue(os.path.isfile(st.objects.path(dig)))
        self.assertTrue(os.path.isdir(res))
        self.assertGreaterEqual(st.report.evidence_preserved, 2)
        self.assertEqual((st.report.staging_removed, st.report.intents_cleared, st.report.objects_removed), (0, 0, 0))

    def test_an_intent_of_an_unsupported_format_is_kept_untouched_and_blocks_cleanup(self):
        r = self.make()
        r.store.close()
        bad = path(r, L.PENDING, L.new_id() + '.json')
        put(bad, b'{"format":99,"kind":"intent"}')
        dig = orphan(r)
        st = r.reopen()
        self.assertIn(E.PENDING_UNREADABLE, codes(st))
        self.assertEqual(rd(bad), b'{"format":99,"kind":"intent"}')
        self.assertTrue(os.path.isfile(st.objects.path(dig)))

    def test_a_corrupt_build_manifest_blocks_collection(self):
        r = self.make()
        r.store.close()
        os.chmod(self.manifest(self.b1), 0o600)
        put(self.manifest(self.b1), rd(self.manifest(self.b1))[:-3] + b'zzz', 0o444)
        dig = orphan(r)
        st = r.reopen()
        self.assertIn(E.BUILD_CORRUPT, codes(st))
        self.assertTrue(os.path.isfile(st.objects.path(dig)))
        self.assertTrue(os.path.isfile(self.manifest(self.b1)))                # kept, never "repaired" by deletion

    def test_an_unknown_retention_root_type_is_unsupported_and_untouched(self):
        r = self.make()
        r.store.close()
        edit_json(path(r, L.CATALOG), lambda d: d['extensions'].update(mystery={'x1': {'assets': []}}))
        before = rd(path(r, L.CATALOG))
        dig, res = orphan(r), stage_residue(r)
        st = r.reopen()
        self.assertEqual(st.snapshot().state, 'unavailable')
        self.assertEqual(rd(path(r, L.CATALOG)), before)                       # preserved byte for byte
        self.assertTrue(os.path.isfile(st.objects.path(dig)))
        self.assertTrue(os.path.isdir(res))
        self.assertTrue(os.path.isfile(self.manifest(self.b1)))

    def test_a_valid_orphan_is_collected_when_every_root_is_understood(self):
        r = self.make()
        r.store.close()
        dig = orphan(r)
        st = r.reopen()
        self.assertFalse(os.path.exists(st.objects.path(dig)))
        self.assertEqual((st.report.objects_removed, st.snapshot().state), (1, 'ready'))

    def test_a_stray_manifest_nobody_accounts_for_is_reported_and_kept(self):
        r = self.make()
        r.store.close()
        stray = path(r, L.BUILDS, L.new_id() + '.json')
        put(stray, rd(self.manifest(self.b1)), 0o444)
        st = r.reopen()
        self.assertTrue(os.path.isfile(stray))
        self.assertIn(E.UNEXPLAINED_MANIFEST, codes(st))      # a manifest may encode retention: not a harmless stray


class InterruptedPublicationTests(Base):
    def interrupted_publication(self):
        r = self.make()
        second = r.store.commit_library(edit=lambda lib, new: lib.rename_song('beta', 'Beta (new)'))
        r.store.close()

        def run():
            Store.open(r.root, shared_for(r.tmp), fault=die_at('build.renamed')).publish_build('show')
        self.assertEqual(run_child(run), 9)
        built = [n for n in os.listdir(path(r, L.BUILDS)) if n[:-5] != self.b1]
        self.assertEqual(len(built), 1)
        return r, built[0]

    def test_an_abandoned_publication_is_cleaned_only_when_the_roots_are_understood(self):
        r, built = self.interrupted_publication()
        st = r.reopen()
        self.assertFalse(os.path.exists(path(r, L.BUILDS, built)))             # proven by its intent: never reached the catalog
        self.assertEqual(os.listdir(path(r, L.PENDING)), [])
        self.assertEqual((st.report.builds_removed, st.report.intents_cleared), (1, 1))
        self.assertEqual(st.verify(), [])

    def test_with_a_corrupt_selection_the_interrupted_publication_is_kept_as_evidence_then_resumed(self):
        r, built = self.interrupted_publication()
        saved = rd(path(r, L.SELECTION))
        put(path(r, L.SELECTION), b'garbage')
        st = r.reopen()
        self.assertIn(E.SELECTION_CORRUPT, codes(st))
        self.assertTrue(os.path.isfile(path(r, L.BUILDS, built)))              # evidence kept
        self.assertEqual(len(os.listdir(path(r, L.PENDING))), 1)
        self.assertGreaterEqual(st.report.evidence_preserved, 1)
        self.assertEqual((st.report.builds_removed, st.report.intents_cleared), (0, 0))
        self.assertEqual(rd(path(r, L.SELECTION)), b'garbage')                  # and the damaged file is never replaced
        st.close()
        put(path(r, L.SELECTION), saved)                                       # repaired by the operator
        st = r.reopen()
        self.assertFalse(os.path.exists(path(r, L.BUILDS, built)))
        self.assertEqual(os.listdir(path(r, L.PENDING)), [])
        self.assertEqual(st.snapshot().state, 'ready')


class CleanupFailureTests(Base):
    def test_a_failed_cleanup_never_claims_freed_bytes_stays_accounted_and_is_retried(self):
        r = self.make()
        r.store.close()
        res = stage_residue(r)
        with mock.patch('cue.store.fsio.remove_tree', side_effect=OSError(errno.EIO, 'EIO')):
            st = r.reopen()
        self.assertIn(E.CLEANUP_FAILED, codes(st))
        self.assertEqual(st.report.bytes_freed, 0)                              # nothing was freed, so nothing is claimed
        self.assertEqual(st.report.staging_removed, 0)
        self.assertTrue(os.path.isdir(res))
        r.shared.collect()
        self.assertGreater(r.shared.ledger.usage().get('temporary', 0), 0)      # still accounted
        rep = st.recover()
        self.assertFalse(os.path.exists(res))
        self.assertGreater(rep.bytes_freed, 0)
        self.assertEqual(st.snapshot().state, 'ready')
        self.assertEqual(st.recover().bytes_freed, 0)                           # repeated recovery is idempotent

    def test_safe_residue_is_cleaned_while_uncertain_musical_artifacts_are_preserved_and_reported_exactly(self):
        r = self.make()
        r.store.close()
        retained = sorted(os.listdir(path(r, L.OBJECTS)))[0]
        os.chmod(path(r, L.OBJECTS, retained), 0o600)
        put(path(r, L.OBJECTS, retained), b'short')                              # a retained object with the wrong size
        dig, res = orphan(r), stage_residue(r)
        st = r.reopen()
        rep = st.report
        self.assertIn(E.OBJECT_SIZE, codes(st))
        self.assertTrue(os.path.isfile(st.objects.path(dig)))
        self.assertTrue(os.path.isfile(path(r, L.OBJECTS, retained)))            # damaged, not deleted
        self.assertFalse(os.path.exists(res))
        self.assertEqual((rep.staging_removed, rep.objects_removed, rep.builds_removed), (1, 0, 0))
        self.assertTrue(rep.collection_refused)


class UnexplainedManifestTests(Base):
    """PR 28 second review F02a: a manifest nothing explains may encode retention. The audio it names is not provably
    unreferenced, so it is neither collected nor reported as understood; a harmless stray file is a different thing."""

    def inactive_build_with_unique_audio(self):
        """The older catalog is restored after a second build (with its own audio) was published: that build's manifest
        and audio object are on disk, but no catalog record and no intent explains them."""
        r = self.make()
        old = rd(path(r, L.CATALOG))
        r.store.commit_library(
            sources=[r.source(7, 'extra.wav')],
            edit=lambda lib, new: __import__('tests.storerig', fromlist=['x'])._with_song(
                lib, __import__('tests.storerig', fromlist=['x']).one_cue_song('extra', 'Extra', new[0].asset_id)
            ).with_setlist(__import__('cue.domain.model', fromlist=['x']).Setlist('second', 'Second', ('alpha', 'extra'))))
        b2 = r.store.publish_build('second')
        new = rd(path(r, L.CATALOG))
        r.store.close()
        put(path(r, L.CATALOG), old)
        return r, b2, old, new, sha(audio(7))

    def test_an_older_catalog_beside_a_newer_inactive_manifest_keeps_its_unique_audio(self):
        r, b2, old, new, dig = self.inactive_build_with_unique_audio()
        res = stage_residue(r)
        st = r.reopen()
        self.assertTrue(os.path.isfile(path(r, L.OBJECTS, dig)))               # potentially meaningful content survives
        self.assertTrue(os.path.isfile(self.manifest(b2)))                      # evidence kept, never adopted or rewritten
        self.assertIn(E.UNEXPLAINED_MANIFEST, codes(st))
        self.assertEqual(rd(path(r, L.CATALOG)), old)                           # the catalog is not "fixed" to hide it
        self.assertEqual(st.selection.active, self.b1)                          # nothing activated automatically
        self.assertEqual(st.report.objects_removed, 0)
        self.assertTrue(st.report.collection_refused)
        self.assertFalse(os.path.exists(res))                                   # proven technical residue still goes
        from cue.store.view import inventory_from_snapshot, library_view, retention_understood
        self.assertFalse(retention_understood(st.snapshot())[0])                # the operator view agrees with the collector
        self.assertIsNone(inventory_from_snapshot(st.snapshot()))
        self.assertFalse(library_view(st.snapshot())['retention']['understood'])
        for _ in range(2):
            r.reopen()
            self.assertTrue(os.path.isfile(path(r, L.OBJECTS, dig)))

    def test_collection_resumes_only_when_the_discrepancy_is_explicitly_resolved(self):
        r, b2, old, new, dig = self.inactive_build_with_unique_audio()
        st = r.reopen()
        self.assertTrue(os.path.isfile(path(r, L.OBJECTS, dig)))
        st.close()
        put(path(r, L.CATALOG), new)                                            # the operator restores the newer catalog
        st = r.reopen()
        self.assertEqual((st.snapshot().state, st.verify()), ('ready', []))
        self.assertTrue(os.path.isfile(path(r, L.OBJECTS, dig)))                # now explained and retained, not collected
        self.assertEqual(len(st.catalog.builds), 2)

    def test_removing_the_unexplained_manifest_by_hand_lets_the_orphan_object_be_collected(self):
        r, b2, old, new, dig = self.inactive_build_with_unique_audio()
        st = r.reopen()
        st.close()
        os.chmod(self.manifest(b2), 0o600)
        os.unlink(self.manifest(b2))                                            # an explicit operator act
        st = r.reopen()
        self.assertFalse(os.path.exists(path(r, L.OBJECTS, dig)))               # proven unreferenced now
        self.assertEqual(st.snapshot().state, 'ready')

    def test_an_unreadable_or_unsupported_unexplained_manifest_blocks_collection_too(self):
        for blob in (b'\x00garbage', b'{"format":99,"kind":"build"}', b'{}'):
            with self.subTest(blob[:12]):
                r = self.make()
                r.store.close()
                stray = path(r, L.BUILDS, L.new_id() + '.json')
                put(stray, blob, 0o444)
                dig = orphan(r)
                st = r.reopen()
                self.assertIn(E.UNEXPLAINED_MANIFEST, codes(st))
                self.assertTrue(os.path.isfile(st.objects.path(dig)))
                self.assertEqual(rd(stray), blob)
                r.cleanup()

    def test_several_unexplained_manifests_sharing_content_all_protect_it(self):
        r, b2, old, new, dig = self.inactive_build_with_unique_audio()
        twin = path(r, L.BUILDS, L.new_id() + '.json')
        put(twin, rd(self.manifest(b2)), 0o444)
        st = r.reopen()
        self.assertEqual(sum(1 for p in st.snapshot().problems if p.code == E.UNEXPLAINED_MANIFEST), 2)
        os.chmod(self.manifest(b2), 0o600)
        os.unlink(self.manifest(b2))
        st = r.reopen()                                                         # one explanation removed: still uncertain
        self.assertTrue(os.path.isfile(path(r, L.OBJECTS, dig)))
        self.assertEqual(sum(1 for p in st.snapshot().problems if p.code == E.UNEXPLAINED_MANIFEST), 1)

    def test_an_ordinary_stray_file_is_reported_but_does_not_block_collection(self):
        r = self.make()
        r.store.close()
        put(path(r, L.BUILDS, 'notes.txt'), b'hello')
        dig = orphan(r)
        st = r.reopen()
        self.assertIn(E.STRAY_ENTRY, codes(st))
        self.assertNotIn(E.UNEXPLAINED_MANIFEST, codes(st))
        self.assertFalse(os.path.exists(st.objects.path(dig)))                  # harmless strays are not musical roots
        self.assertTrue(os.path.isfile(path(r, L.BUILDS, 'notes.txt')))


if __name__ == '__main__':
    unittest.main()
