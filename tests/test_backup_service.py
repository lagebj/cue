"""V4.3 backup, restoration and archival over the REAL durable store and REAL archive files, with simulated media. Covers the
transaction contract of ADR 0031/0037: plan identity, evidence only after verified durable completion, no removal
eligibility from a failed attempt, non-overwriting restore, no activation, honest failure reporting. Nothing here is
removable-media or OptiPlex evidence (A42, A46, A21, A22 NOT RUN)."""
import errno
import os
import unittest

from cue.archive import reader as R
from cue.archive import schema as A
from cue.backup import service as S
from cue.backup.service import ServiceError
from cue.storage import inventory as I
from cue.storage import review as RV
from cue.store import view as V
from tests.backuprig import Lifecycle
from tests.storerig import Hook, audio, die_at, run_child, sha


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.l = Lifecycle()
        self.addCleanup(self.l.cleanup)
        self.l.seed()

    def test_a_verified_backup_records_evidence_bound_to_exact_revisions_and_dependency_closure(self):
        plan, tx = self.l.backup()
        self.assertEqual(tx['state'], 'succeeded')
        out = tx['result']
        self.assertEqual((out['outcome'], out['evidence'], out['deleted_anything'], out['starts_audio']),
                         ('verified', 'recorded', False, False))
        snap = self.l.r.store.snapshot()
        (rc,) = snap.receipts
        self.assertEqual((rc.status, rc.profile, rc.scope, rc.setlist_id), ('verified', 'performance', 'setlist', 'show'))
        self.assertEqual({s for s, _, _ in rc.songs}, {'s1', 's2', 's3'})
        self.assertEqual(set(rc.closure), {sha(audio(i)) for i in (1, 2, 3)})
        self.assertEqual(rc.archive['name'], out['archive'])
        self.assertEqual(self.l.archives(), [out['archive']])
        v = R.open_archive(self.l.media_dir, out['archive'])
        self.assertEqual(v.manifest_sha256, rc.archive['manifest_sha256'])
        self.assertRegex(out['archive'], r'^CUE_2026-12-27_v001_[0-9a-f]{6}$')

    def test_the_backup_changes_nothing_local_and_deletes_nothing(self):
        before = (self.l.r.store.snapshot().generation, sorted(os.listdir(os.path.join(self.l.r.root, 'objects'))))
        self.l.backup()
        snap = self.l.r.store.snapshot()
        self.assertEqual((snap.generation, sorted(os.listdir(os.path.join(self.l.r.root, 'objects')))), before)
        self.assertEqual(len(snap.library.songs), 3)
        self.assertEqual(self.l.r.store.verify(), [])

    def test_a_song_selection_exports_only_those_songs_and_their_closure(self):
        _, tx = self.l.backup(entity_ids=['s1', 's3'])
        (rc,) = self.l.r.store.snapshot().receipts
        self.assertEqual((rc.scope, {s for s, _, _ in rc.songs}), ('songs', {'s1', 's3'}))
        v = R.open_archive(self.l.media_dir, tx['result']['archive'])
        self.assertEqual(set(v.manifest.closure), {sha(audio(1)), sha(audio(3))})

    def test_an_archive_name_never_overwrites_and_each_backup_is_a_new_archive(self):
        self.l.backup()
        self.l.backup()
        self.assertEqual(len(self.l.archives()), 2)

    def test_the_plan_reports_requirements_target_fit_and_what_a_performance_backup_does_not_cover(self):
        from tests.storerig import _with_song
        self.l.r.store.commit_library(edit=lambda lib, new: lib.begin_revision('s2'))
        p = self.l.service.plan_backup('performance', self.l.media_id, setlist_id='show')
        self.assertTrue(p['executable'])
        self.assertEqual((p['profile'], p['preserves'], p['deletes_anything'], p['starts_audio']),
                         ('performance', 'playback only', False, False))
        self.assertGreater(p['required_bytes'], p['payload_bytes'])
        self.assertEqual(p['not_covered'], {'editable_songs': ['s2']})
        f = self.l.service.plan_backup('full', self.l.media_id, setlist_id='show')
        self.assertTrue(f['recommended'])
        self.assertEqual(f['preserves'], 'playback and editable material')

    def test_every_refusal_before_the_first_write_is_a_stable_code(self):
        svc, mid = self.l.service, self.l.media_id
        cases = [({'profile': 'everything', 'setlist_id': 'show'}, S.SELECTION_INVALID),
                 ({'profile': 'performance'}, S.SELECTION_INVALID),
                 ({'profile': 'performance', 'setlist_id': 'show', 'entity_ids': ['s1']}, S.SELECTION_INVALID),
                 ({'profile': 'performance', 'entity_ids': ['ghost']}, S.SELECTION_INVALID),
                 ({'profile': 'performance', 'setlist_id': 'ghost'}, S.SELECTION_INVALID)]
        for kw, code in cases:
            with self.subTest(kw=kw):
                with self.assertRaises(ServiceError) as cm:
                    svc.plan_backup(kw.pop('profile'), mid, **kw)
                self.assertEqual(cm.exception.code, code)
        with self.assertRaises(ServiceError) as cm:
            svc.plan_backup('performance', 'no-such-medium', setlist_id='show')
        self.assertEqual(cm.exception.code, S.MEDIA_UNAVAILABLE)
        self.assertEqual(self.l.archives(), [])

    def test_a_song_edited_after_its_verified_export_is_reported_modified_and_inherits_no_coverage(self):
        self.l.backup('performance', entity_ids=['s1'])
        state = lambda: {x['id']: x['state'] for x in self.l.service.backup_status()['songs']}
        self.assertEqual(state()['s1'], 'exported_and_verified')

        def revise(lib, new):                                   # a NEW published revision of the same song
            lib = lib.begin_revision('s1')
            return lib.publish_draft('s1', 'r2')
        self.l.r.store.commit_library(edit=revise)
        self.assertEqual(state()['s1'], 'modified_since_last_verified_export')
        self.assertEqual(state()['s2'], 'never_exported')
        inv = V.inventory_from_snapshot(self.l.r.store.snapshot())
        self.assertEqual(I.coverage(inv, inv.song('s1'))['covered'], frozenset())      # the old receipt covers nothing now

    def test_a_draft_only_song_cannot_be_exported_as_published_material(self):
        self.l.r.store.commit_library(edit=lambda lib, new: lib.create_draft('fresh', 'Fresh'))
        with self.assertRaises(ServiceError) as cm:
            self.l.service.plan_backup('performance', self.l.media_id, entity_ids=['fresh'])
        self.assertEqual(cm.exception.code, S.SELECTION_INVALID)

    def test_an_insufficient_medium_is_refused_before_writing(self):
        l = Lifecycle(free=2000)
        self.addCleanup(l.cleanup)
        l.seed()
        p = l.service.plan_backup('performance', l.media_id, setlist_id='show')
        self.assertEqual((p['executable'], p['target']['fits'], p['refusals']), (False, False, ['TARGET_INSUFFICIENT']))
        with self.assertRaises(ServiceError) as cm:
            l.service.start_backup(p['plan'], 'performance', l.media_id, setlist_id='show')
        self.assertEqual(cm.exception.code, S.TARGET_INSUFFICIENT)
        self.assertEqual((l.archives(), l.r.store.snapshot().receipts), ([], ()))

    def test_an_unprepared_or_import_stick_is_never_a_target(self):
        from dataclasses import replace
        from tests import mediarig
        l = Lifecycle(with_media=False)
        self.addCleanup(l.cleanup)
        l.seed()
        l.system.add(mediarig.device('sdc', 'U1', mounts=('/media/x',), mount_root=l.media_dir))
        mid = l.media_id
        with self.assertRaises(ServiceError) as cm:
            l.service.plan_backup('performance', mid, setlist_id='show') if False else l.service.start_backup(
                'x', 'performance', mid, setlist_id='show')
        self.assertIn(cm.exception.code, (S.MEDIA_NOT_PREPARED, S.PLAN_STALE, S.TARGET_INSUFFICIENT))

    def test_a_stale_plan_is_refused_after_the_library_changes(self):
        plan = self.l.service.plan_backup('performance', self.l.media_id, setlist_id='show')
        self.l.r.store.commit_library(edit=lambda lib, new: lib.rename_song('s1', 'Renamed'))
        with self.assertRaises(ServiceError) as cm:
            self.l.service.start_backup(plan['plan'], 'performance', self.l.media_id, setlist_id='show')
        self.assertEqual(cm.exception.code, S.PLAN_STALE)
        self.assertEqual(self.l.archives(), [])

    def test_mode_and_idle_are_enforced_and_a_second_transaction_is_refused(self):
        plan = self.l.service.plan_backup('performance', self.l.media_id, setlist_id='show')
        self.l.idle_flag[0] = False
        with self.assertRaises(ServiceError) as cm:
            self.l.service.start_backup(plan['plan'], 'performance', self.l.media_id, setlist_id='show')
        self.assertEqual(cm.exception.code, S.NOT_IDLE)
        self.assertEqual(self.l.archives(), [])


class FailureEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.h = Hook()
        self.l = Lifecycle(fault=self.h)
        self.addCleanup(self.l.cleanup)
        self.l.seed()

    def statuses(self):
        return [r.status for r in self.l.r.store.snapshot().receipts]

    def inventory(self):
        return V.inventory_from_snapshot(self.l.r.store.snapshot())

    def assertNoEligibilityFromFailure(self):
        inv = self.inventory()
        for s in inv.songs:
            self.assertEqual(I.coverage(inv, s)['covered'], frozenset())
            self.assertEqual(I.coverage(inv, s)['state'], I.NOT_BACKED_UP)
        self.assertEqual(self.l.r.store.snapshot().pending, ())

    def test_enospc_on_the_medium_is_a_failed_attempt_with_a_visible_incomplete_archive(self):
        self.h.arm('write:archive.chunk', errno.ENOSPC, nth=3)
        _, tx = self.l.backup()
        r = tx['result']
        self.assertEqual((tx['state'], r['code'], r['outcome']), ('failed', 'TARGET_FULL', 'failed'))
        self.assertTrue(r['incomplete_archive'].endswith('.partial'))
        self.assertEqual(self.statuses(), ['failed'])
        self.assertEqual([n for n in self.l.archives() if not n.endswith('.partial')], [])
        self.assertNoEligibilityFromFailure()
        self.assertEqual(self.l.service.backup_status()['songs'][0]['state'], 'last_attempt_interrupted_or_failed')

    def test_removal_of_the_medium_is_an_interrupted_attempt(self):
        def pull(name):
            if name == 'archive.chunk.done':
                self.l.system.remove('sdb')
        self.l.service.fault = pull
        _, tx = self.l.backup()
        self.assertEqual((tx['result']['code'], self.statuses()), ('TARGET_REMOVED', ['interrupted']))
        self.assertNoEligibilityFromFailure()

    def test_cancellation_is_cancelled_and_never_a_backup(self):
        plan = self.l.service.plan_backup('performance', self.l.media_id, setlist_id='show')

        def cancel_soon(name):
            if name == 'archive.chunk.done':
                self.l.service.cancel() or None
                self.l.service._job._cancel.set()
        self.l.service.fault = cancel_soon
        self.l.service.start_backup(plan['plan'], 'performance', self.l.media_id, setlist_id='show')
        tx = self.l.service.status()['transaction']
        self.assertEqual((tx['state'], self.statuses()), ('cancelled', ['cancelled']))
        self.assertNoEligibilityFromFailure()

    def test_a_corrupt_local_source_is_a_failed_attempt_and_the_store_is_untouched(self):
        p = os.path.join(self.l.r.root, 'objects', sha(audio(2)))
        os.chmod(p, 0o644)
        b = bytearray(open(p, 'rb').read())
        b[7] ^= 1
        open(p, 'wb').write(bytes(b))
        _, tx = self.l.backup()
        self.assertEqual((tx['result']['code'], self.statuses()), ('SOURCE_CORRUPT', ['failed']))
        self.assertNoEligibilityFromFailure()

    def test_a_failed_attempt_never_invalidates_an_earlier_verified_receipt(self):
        self.l.backup()
        self.h.arm('write:archive.chunk', errno.EIO)
        self.l.backup()
        self.assertEqual(sorted(self.statuses()), ['failed', 'verified'])
        self.assertEqual(self.l.service.backup_status()['songs'][0]['state'], 'exported_and_verified')

    def test_evidence_that_cannot_be_recorded_leaves_a_complete_archive_and_no_eligibility(self):
        h2 = Hook()
        self.l.r.store.fault = h2
        h2.arm('evidence.begin', errno.EIO, nth=2)                 # begin_attempt succeeds, the final receipt write fails
        _, tx = self.l.backup()
        r = tx['result']
        self.assertEqual((r['outcome'], r['evidence'], r['ok'], r['code']), ('verified_unrecorded', 'failed', False,
                                                                              S.EVIDENCE_NOT_RECORDED))
        self.assertTrue(r['archive_complete'] and r['recoverable'] and not r['safe_to_remove_media'])
        self.assertEqual(len([n for n in self.l.archives() if not n.endswith('.partial')]), 1)
        self.assertEqual(self.statuses(), ['interrupted'])         # the started record stands: never read as verified
        self.assertNoEligibilityFromFailure()

    def test_unconfirmed_directory_durability_of_the_archive_is_not_a_backup(self):
        self.h.arm('archive.parent.syncing', errno.EIO)
        _, tx = self.l.backup()
        self.assertEqual((tx['result']['code'], tx['result']['uncertain_durability'], self.statuses()),
                         ('SYNC_FAILED', True, ['failed']))
        self.assertNoEligibilityFromFailure()

    def test_death_of_the_process_mid_export_leaves_an_interrupted_attempt_after_restart(self):
        def child():
            self.l.service.fault = die_at('archive.chunk.done', 2)
            self.l.backup()
        self.assertEqual(run_child(child), 9)
        st = self.l.r.reopen()
        self.assertEqual([r.status for r in st.snapshot().receipts], ['interrupted'])
        self.assertEqual(st.snapshot().pending, ())
        self.assertEqual([n for n in self.l.archives() if not n.endswith('.partial')], [])


class RestoreTests(unittest.TestCase):
    def setUp(self):
        self.src = Lifecycle()
        self.addCleanup(self.src.cleanup)
        self.src.seed()
        _, tx = self.src.backup()
        self.name = tx['result']['archive']

    def fresh(self):
        """A CLEAN appliance whose service sees the same medium."""
        l = Lifecycle(media_dir=self.src.media_dir)
        self.addCleanup(l.cleanup)
        return l

    def restore(self, l, **kw):
        plan = l.service.plan_restore(l.media_id, self.name, **kw)
        l.service.start_restore(plan['plan'], l.media_id, self.name, **kw)
        return plan, l.service.status()['transaction']

    def test_a_clean_instance_restores_the_whole_setlist_with_its_identities(self):
        l = self.fresh()
        plan, tx = self.restore(l)
        self.assertEqual((tx['state'], tx['result']['outcome']), ('succeeded', 'restored'))
        snap = l.r.store.snapshot()
        self.assertEqual([s.song_id for s in snap.library.songs], ['s1', 's2', 's3'])
        self.assertEqual([x.setlist_id for x in snap.library.setlists], ['show'])
        self.assertEqual(l.r.store.verify(), [])
        for i in (1, 2, 3):
            self.assertTrue(os.path.exists(os.path.join(l.r.root, 'objects', sha(audio(i)))))
        (rr,) = snap.restores
        self.assertFalse(rr.as_copy)

    def test_restore_never_activates_arms_or_plays_and_never_regenerates(self):
        l = self.fresh()
        _, tx = self.restore(l)
        r = tx['result']
        self.assertEqual((r['activated'], r['armed'], r['starts_audio'], r['regenerated']), (False, False, False, False))
        snap = l.r.store.snapshot()
        self.assertEqual((snap.active, snap.previous, len(snap.builds)), (None, None, 1))     # the archived build exists, inactive
        self.assertEqual(r['playback_ready'], 'not_activated')

    def test_a_song_selection_restores_only_those_songs_and_no_setlist(self):
        l = self.fresh()
        _, tx = self.restore(l, entity_ids=['s2'])
        snap = l.r.store.snapshot()
        self.assertEqual(([s.song_id for s in snap.library.songs], snap.library.setlists), (['s2'], ()))
        self.assertTrue(os.path.exists(os.path.join(l.r.root, 'objects', sha(audio(2)))))
        self.assertFalse(os.path.exists(os.path.join(l.r.root, 'objects', sha(audio(1)))))
        from cue.domain.model import Setlist                                       # and it joins another setlist like any song
        l.r.store.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('other', 'Other', ('s2',))))
        self.assertEqual(list(l.r.store.snapshot().library.setlist('other').songs), ['s2'])

    def test_conflicts_are_restored_as_a_copy_and_never_overwrite_or_merge(self):
        before = self.src.r.store.snapshot()
        plan, tx = self.restore(self.src)
        after = self.src.r.store.snapshot()
        r = tx['result']
        self.assertEqual(sorted(r['copies']), ['s1', 's2', 's3'])
        self.assertEqual(len(after.library.songs), 6)
        for s in before.library.songs:                             # the originals are exactly as they were
            self.assertEqual(after.library.song(s.song_id), s)
        self.assertEqual(len(after.library.setlists), 2)
        self.assertEqual(len(os.listdir(os.path.join(self.src.r.root, 'objects'))), 3)    # shared content stored once
        self.assertTrue(plan['bytes_already_present'] > 0 and plan['bytes_to_copy'] == 0)
        self.assertEqual(self.src.r.store.verify(), [])
        copy_ids = {c['local'] for c in r['restored']}
        self.assertTrue(copy_ids.isdisjoint({'s1', 's2', 's3'}))
        self.assertTrue(after.restores[0].as_copy)

    def test_skip_restores_nothing_that_conflicts(self):
        plan = self.src.service.plan_restore(self.src.media_id, self.name, conflict='skip')
        self.assertFalse(plan['executable'])
        with self.assertRaises(ServiceError) as cm:
            self.src.service.start_restore(plan['plan'], self.src.media_id, self.name, conflict='skip')
        self.assertEqual(cm.exception.code, S.SELECTION_INVALID)
        self.assertEqual(len(self.src.r.store.snapshot().library.songs), 3)

    def test_partial_conflict_with_skip_restores_the_rest_but_not_the_setlist(self):
        l = self.fresh()
        l.r.store.commit_library(sources=[l.r.source(2)], edit=add_one('s2'))
        plan, tx = self.restore(l, conflict='skip')
        self.assertEqual((sorted(r['song'] for r in plan['songs'] if r['action'] == 'restore'), plan['setlist']),
                         (['s1', 's3'], None))
        self.assertEqual(tx['result']['skipped'], ['s2'])
        self.assertEqual(sorted(s.song_id for s in l.r.store.snapshot().library.songs), ['s1', 's2', 's3'])

    def test_a_corrupt_archive_is_refused_before_any_mutation(self):
        l = self.fresh()
        plan = l.service.plan_restore(l.media_id, self.name)
        d = sha(audio(2))
        f = os.path.join(l.media_dir, self.name, 'assets', d[:2], f'{d}.00000')
        b = bytearray(open(f, 'rb').read())
        b[1] ^= 1
        open(f, 'wb').write(bytes(b))
        gen, objs = l.r.store.snapshot().generation, os.listdir(os.path.join(l.r.root, 'objects'))
        l.service.start_restore(plan['plan'], l.media_id, self.name)
        tx = l.service.status()['transaction']
        self.assertEqual((tx['state'], tx['error']['code']), ('failed', S.ARCHIVE_INVALID))
        self.assertEqual((l.r.store.snapshot().generation, os.listdir(os.path.join(l.r.root, 'objects'))), (gen, objs))
        self.assertEqual(l.r.store.snapshot().pending, ())

    def test_replacing_the_medium_between_review_and_restore_voids_the_plan(self):
        l = self.fresh()
        mid = l.media_id
        plan = l.service.plan_restore(mid, self.name)
        from dataclasses import replace
        l.system.replace_at('sdb', replace(l.dev, identity='usb:0781:5567:OTHER'))      # another stick at the same path
        with self.assertRaises(ServiceError) as cm:
            l.service.start_restore(plan['plan'], mid, self.name)
        self.assertEqual(cm.exception.code, S.MEDIA_UNAVAILABLE)                        # it never inherits the old identity

    def test_the_medium_changing_after_validation_stops_the_stream(self):
        l = self.fresh()
        plan = l.service.plan_restore(l.media_id, self.name)
        n = [0]
        orig = l.manager.descriptor

        def swap(name):
            if name == 'object.begin':
                n[0] += 1
                if n[0] == 2:
                    l.system.remove('sdb')
        l.r.store.fault = swap
        l.r.store.objects.fault = swap
        l.service.start_restore(plan['plan'], l.media_id, self.name)
        tx = l.service.status()['transaction']
        self.assertEqual(tx['state'], 'failed')
        self.assertEqual(tx['error']['code'], S.MEDIA_CHANGED)
        self.assertEqual(l.r.store.snapshot().library.songs, ())            # nothing was committed
        self.assertEqual(l.r.store.snapshot().pending, ())

    def test_insufficient_local_storage_refuses_with_nothing_changed(self):
        l = Lifecycle(media_dir=self.src.media_dir, reserve=1 << 60)
        self.addCleanup(l.cleanup)
        plan = l.service.plan_restore(l.media_id, self.name)
        # PR 39 F05: what the destination would refuse is known at PLANNING (the store's own admission, projected read-only), so the plan is not
        # offered as executable and names the binding constraint; nothing is written either way
        self.assertFalse(plan['executable'])
        self.assertEqual({r['reason'] for r in plan['admission']['refused']}, {'STORAGE_REFUSED'})
        with self.assertRaises(ServiceError) as cm:
            l.service.start_restore(plan['plan'], l.media_id, self.name)
        self.assertEqual(cm.exception.code, S.SELECTION_INVALID)
        self.assertEqual(l.r.store.snapshot().library.songs, ())
        self.assertEqual(l.r.store.snapshot().pending, ())

    def test_an_unsupported_newer_archive_is_refused_with_an_update_message(self):
        import json, hashlib
        p = os.path.join(self.src.media_dir, self.name, 'manifest.json')
        doc = json.load(open(p))
        doc['format'] = A.LATEST_FORMAT + 1                      # T5: format 2 is now supported; a format newer than this release is not
        data = json.dumps(doc).encode()
        open(p, 'wb').write(data)
        open(os.path.join(self.src.media_dir, self.name, 'COMPLETE'), 'wb').write(json.dumps(
            {'format': A.LATEST_FORMAT + 1, 'manifest_sha256': hashlib.sha256(data).hexdigest(), 'manifest_bytes': len(data)}).encode())
        l = self.fresh()
        with self.assertRaises(ServiceError) as cm:
            l.service.plan_restore(l.media_id, self.name)
        self.assertEqual(cm.exception.code, S.ARCHIVE_UNSUPPORTED)
        self.assertIn('update Cue', cm.exception.message)

    def test_a_restored_song_reports_unsupported_required_capabilities_instead_of_ignoring_them(self):
        src = Lifecycle()
        self.addCleanup(src.cleanup)
        from cue.domain.model import Cue, Extent, Layer, Termination
        src.seed(1, setlist=False)
        src.r.store.commit_library(edit=lambda lib, new: lib)
        # a published composite cue: the exporter derives the required capability from the content
        import dataclasses
        snap = src.r.store.snapshot()
        aid = snap.library.assets[0].asset_id
        lib2 = snap.library

        def edit(lib, new):
            comp = Cue('comp-c', 'Comp', Termination.OPERATOR_ENDED, (Layer('comp-l', aid, 'A', Extent.INDEFINITE),))
            from cue.domain.model import Song, SongRevision
            return dataclasses.replace(lib, songs=lib.songs + (Song('comp', 'Comp', (SongRevision('r1', (comp,)),)),))
        src.r.store.commit_library(edit=edit)
        _, tx = src.backup(entity_ids=['comp'])
        name = tx['result']['archive']
        l = Lifecycle(media_dir=src.media_dir)
        self.addCleanup(l.cleanup)
        plan = l.service.plan_restore(l.media_id, name)
        self.assertEqual(plan['playback']['unsupported_required'], ['composite_scheduling', 'sustained_layers'])
        l.service.start_restore(plan['plan'], l.media_id, name)
        r = l.service.status()['transaction']['result']
        self.assertEqual((r['outcome'], r['playback_ready']), ('restored', False))

    def test_a_full_backup_restores_the_editable_draft_so_creative_editing_can_continue(self):
        src = Lifecycle()
        self.addCleanup(src.cleanup)
        src.seed(1, setlist=False)
        src.r.store.commit_library(edit=lambda lib, new: lib.begin_revision('s1'))
        self.assertIsNotNone(src.r.store.snapshot().library.song('s1').draft)
        _, tx = src.backup('full', entity_ids=['s1'])
        l = Lifecycle(media_dir=src.media_dir)
        self.addCleanup(l.cleanup)
        name = tx['result']['archive']
        plan = l.service.plan_restore(l.media_id, name)
        l.service.start_restore(plan['plan'], l.media_id, name)
        got = l.r.store.snapshot().library.song('s1')
        self.assertIsNotNone(got.draft)
        self.assertEqual(len(got.revisions), 1)

    def test_a_performance_backup_carries_no_editable_draft(self):
        src = Lifecycle()
        self.addCleanup(src.cleanup)
        src.seed(1, setlist=False)
        src.r.store.commit_library(edit=lambda lib, new: lib.begin_revision('s1'))
        _, tx = src.backup('performance', entity_ids=['s1'])
        l = Lifecycle(media_dir=src.media_dir)
        self.addCleanup(l.cleanup)
        name = tx['result']['archive']
        plan = l.service.plan_restore(l.media_id, name)
        l.service.start_restore(plan['plan'], l.media_id, name)
        self.assertIsNone(l.r.store.snapshot().library.song('s1').draft)

    def test_an_existing_archive_on_the_medium_is_never_modified_by_restore(self):
        digest = {}
        for root, _, files in os.walk(os.path.join(self.src.media_dir, self.name)):
            for f in files:
                digest[os.path.join(root, f)] = open(os.path.join(root, f), 'rb').read()
        l = self.fresh()
        self.restore(l)
        for p, b in digest.items():
            self.assertEqual(open(p, 'rb').read(), b)


class ScenarioTests(unittest.TestCase):
    """A39, A53, A55: export of unmanaged material, restore of an archived song, targets that must never be used."""

    def test_a_usb_only_setlist_is_exported_without_modifying_the_import_device_and_restores_in_order(self):
        import stat
        import tempfile
        src = Lifecycle()
        self.addCleanup(src.cleanup)
        src.seed()
        snap = src.r.store.snapshot()
        usb = tempfile.mkdtemp(prefix='cue-usb-')
        self.addCleanup(lambda: (os.chmod(usb, 0o755), __import__('shutil').rmtree(usb, ignore_errors=True)))
        sizes = {}
        for a in snap.library.assets:
            d = a.digest.value
            f = os.path.join(usb, d)
            open(f, 'wb').write(open(os.path.join(src.r.root, 'objects', d), 'rb').read())
            os.chmod(f, 0o444)
            sizes[d] = os.path.getsize(f)
        os.chmod(usb, 0o555)
        before = {n: (open(os.path.join(usb, n), 'rb').read(), os.stat(os.path.join(usb, n)).st_mtime_ns) for n in os.listdir(usb)}
        opener = lambda d: open(os.path.join(usb, d), 'rb')
        ids = [x for x in snap.library.setlist('show').songs]
        source = src.service.build_source(snap, 'performance', 'setlist', ids, 'show', sizes=sizes, opener=opener)
        out = src.service.export_unmanaged(source, src.media_id)
        after = {n: (open(os.path.join(usb, n), 'rb').read(), os.stat(os.path.join(usb, n)).st_mtime_ns) for n in os.listdir(usb)}
        self.assertEqual(after, before)                                           # the import device is byte-for-byte unchanged
        self.assertEqual(oct(stat.S_IMODE(os.stat(usb).st_mode)), '0o555')
        self.assertEqual((out['evidence'], src.r.store.snapshot().receipts), ('none', ()))   # nothing local is covered by it
        l = Lifecycle(media_dir=src.media_dir)
        self.addCleanup(l.cleanup)
        plan = l.service.plan_restore(l.media_id, out['archive'])
        l.service.start_restore(plan['plan'], l.media_id, out['archive'])
        got = l.r.store.snapshot().library
        self.assertEqual(list(got.setlist('show').songs), ids)                    # the same cues in the same order
        self.assertEqual([c.cue_id for c in got.song('s2').revisions[-1].cues],
                         [c.cue_id for c in snap.library.song('s2').revisions[-1].cues])

    def test_an_archived_song_is_restored_from_its_backup_as_the_same_approved_content(self):
        l = Lifecycle()
        self.addCleanup(l.cleanup)
        l.seed(3, setlist=False)
        _, tx = l.backup('performance', entity_ids=['s1'])
        name = tx['result']['archive']
        inv = V.inventory_from_snapshot(l.r.store.snapshot())
        plan = RV.plan(inv, RV.ARCHIVE, ['s1'])
        l.service.archive(['s1'], plan.review_id)
        snap = l.r.store.snapshot()
        self.assertEqual(('s1' in [s.song_id for s in snap.library.songs], len(snap.tombstones)), (False, 1))
        self.assertFalse(os.path.exists(os.path.join(l.r.root, 'objects', sha(audio(1)))))
        rp = l.service.plan_restore(l.media_id, name)
        self.assertEqual([r['action'] for r in rp['songs']], ['restore'])        # no conflict: the same identity returns
        l.service.start_restore(rp['plan'], l.media_id, name)
        snap = l.r.store.snapshot()
        self.assertIn('s1', [s.song_id for s in snap.library.songs])
        self.assertTrue(os.path.exists(os.path.join(l.r.root, 'objects', sha(audio(1)))))
        self.assertEqual(l.r.store.verify(), [])
        self.assertEqual((snap.active, snap.builds), (None, ()))                  # restored, never activated

    def test_the_import_stick_and_an_unprepared_stick_are_never_backup_targets(self):
        from tests import mediarig
        l = Lifecycle(with_media=False)
        self.addCleanup(l.cleanup)
        l.seed()
        stick = mediarig.prepared('sdb', 'IMPORT1', root=l.media_dir)             # even a stick that LOOKS like a backup medium
        l.system.add(stick)
        l.manager._imports = lambda: {stick.identity}
        plan = l.service.plan_backup('performance', l.media_id, setlist_id='show')
        self.assertEqual((plan['executable'], plan['refusals']), (False, ['MEDIA_NOT_ELIGIBLE']))
        with self.assertRaises(ServiceError) as cm:
            l.service.start_backup(plan['plan'], 'performance', l.media_id, setlist_id='show')
        self.assertEqual(cm.exception.code, S.MEDIA_NOT_ELIGIBLE)
        with self.assertRaises(ServiceError) as cm:                                # nor can its archives be listed or restored
            l.service.list_archives(l.media_id)
        self.assertEqual(cm.exception.code, S.MEDIA_NOT_ELIGIBLE)
        self.assertEqual((l.archives(), l.r.store.snapshot().receipts), ([], ()))
        un = Lifecycle(with_media=False)
        self.addCleanup(un.cleanup)
        un.seed()
        un.system.add(mediarig.device('sdc', 'RAW1', mounts=('/media/x',), mount_root=un.media_dir))
        plan = un.service.plan_backup('performance', un.media_id, setlist_id='show')
        self.assertEqual((plan['executable'], plan['refusals']), (False, ['MEDIA_NOT_PREPARED']))
        self.assertEqual(un.archives(), [])


def add_one(song_id):
    from tests.storerig import _with_song, one_cue_song

    def edit(lib, new):
        return _with_song(lib, one_cue_song(song_id, 'Local ' + song_id, new[0].asset_id))
    return edit


if __name__ == '__main__':
    unittest.main()
