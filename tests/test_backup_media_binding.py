"""F04 (PR 30 remediation): archive I/O stays bound to the CONFIRMED removable filesystem and archive. A directory stands in
for the mounted volume; "the appliance's own disk" is a different directory that takes its place when the volume goes. The
proof that nothing reached internal storage is that directory staying empty. Simulation only (no real device)."""
import os
import shutil
import unittest

from cue.archive import reader as R
from cue.archive import schema as A
from cue.backup import service as S
from cue.backup.service import ServiceError
from tests.backuprig import Lifecycle


def tree(path):
    return sorted(os.path.relpath(os.path.join(d, f), path) for d, _, fs in os.walk(path) for f in fs + _)


class MediumBindingTests(unittest.TestCase):
    def setUp(self):
        self.l = Lifecycle()
        self.addCleanup(self.l.cleanup)
        self.l.seed(2, setlist=False)
        self.medium = self.l.media_dir

    def detach_and_substitute(self):
        """The volume is unmounted and the mount point (a directory of the appliance's own disk) is empty again."""
        gone = self.medium + '.detached'
        os.rename(self.medium, gone)
        os.mkdir(self.medium)
        return gone

    def plan_and_run(self, **sel):
        sel = sel or {'entity_ids': ['s1']}
        plan = self.l.service.plan_backup('full', self.l.media_id, **sel)
        self.l.service.start_backup(plan['plan'], 'full', self.l.media_id, **sel)
        return self.l.service.status()['transaction']

    # -- disappearance ----------------------------------------------------------------------------------------------------
    def test_removal_before_the_first_write_writes_nothing_anywhere(self):
        mid = self.l.media_id
        plan = self.l.service.plan_backup('full', mid, entity_ids=['s1'])
        self.detach_and_substitute()
        self.l.system.remove('sdb')
        with self.assertRaises(ServiceError) as cm:
            self.l.service.start_backup(plan['plan'], 'full', mid, entity_ids=['s1'])
        self.assertEqual(cm.exception.code, S.MEDIA_UNAVAILABLE)
        self.assertEqual(tree(self.medium), [])                                  # nothing on the appliance's own disk

    def test_unmount_during_the_stream_never_continues_into_the_underlying_directory(self):
        hits = []

        def pull(name):
            if name == 'archive.chunk.done' and not hits:
                hits.append(self.detach_and_substitute())
        self.l.service.fault = pull
        tx = self.plan_and_run()
        self.assertEqual(tx['result']['code'], A.TARGET_REMOVED)
        self.assertEqual(tree(self.medium), [])                                  # F04: no archive data on internal storage
        self.assertTrue(hits)
        self.assertEqual(self.l.r.store._active_exports, {})

    def test_unmount_without_the_system_noticing_is_still_caught_by_the_held_volume(self):
        """The media layer still lists the device and its mount path (a stale view); the held descriptor does not match."""
        def pull(name):
            if name == 'archive.chunk.done':
                self.detach_and_substitute()
        self.l.service.fault = pull
        tx = self.plan_and_run()
        self.assertEqual(tx['result']['code'], A.TARGET_REMOVED)
        self.assertEqual(tree(self.medium), [])

    def test_remounting_a_different_filesystem_at_the_same_path_is_not_the_confirmed_medium(self):
        def swap(name):
            if name == 'archive.chunk.done':
                self.detach_and_substitute()
                os.makedirs(os.path.join(self.medium, 'someone-elses-files'))   # another volume mounted at the same path
        self.l.service.fault = swap
        tx = self.plan_and_run()
        self.assertEqual(tx['result']['code'], A.TARGET_REMOVED)
        self.assertEqual(tree(self.medium), ['someone-elses-files'])             # untouched: nothing of ours was written to it

    def test_a_volume_that_comes_back_is_a_new_medium_not_a_continuation(self):
        t = self.l.manager.resolve_target(self.l.media_id, 'probe', write=True)
        self.l.system.volume_fault = 'MEDIA_CHANGED'
        self.assertFalse(t.still_present(fresh=True))
        self.l.system.volume_fault = None
        self.assertFalse(t.still_present(fresh=True))                            # once lost, always lost
        t.release()

    def test_a_volume_that_is_not_the_confirmed_mount_cannot_be_claimed(self):
        self.l.system.volume_fault = 'NOT_MOUNTED'
        with self.assertRaises(ServiceError) as cm:
            self.l.service.plan_restore(self.l.media_id, 'CUE_x')
        self.assertEqual(cm.exception.code, S.MEDIA_NOT_PREPARED)
        self.l.system.volume_fault = 'MEDIA_CHANGED'
        with self.assertRaises(ServiceError) as cm:
            self.l.service.plan_restore(self.l.media_id, 'CUE_x')
        self.assertEqual(cm.exception.code, S.MEDIA_CHANGED)

    # -- read-only ----------------------------------------------------------------------------------------------------------
    def make_read_only(self):
        from cue.media.model import RawPartition
        raw = self.l.system.devices['sdb']
        p = raw.partitions[0]
        self.l.system.mutate('sdb', partitions=(RawPartition(p.name, p.size_bytes, p.fstype, p.label, p.mountpoints, True,
                                                              p.swap, p.lvm_member, p.raid_member, p.holders),))

    def test_a_read_only_medium_is_a_restore_source_and_never_a_backup_destination(self):
        self.l.backup('full', entity_ids=['s1'])
        name = self.l.archives()[0]
        self.make_read_only()
        view = self.l.service.media_view()['media'][0]
        self.assertEqual({k: view['uses'][k] for k in ('read', 'restore', 'backup', 'read_only')},
                         {'read': True, 'restore': True, 'backup': False, 'read_only': True})
        plan = self.l.service.plan_backup('full', self.l.media_id, entity_ids=['s1'])
        self.assertFalse(plan['executable'])
        self.assertIn(S.MEDIA_READ_ONLY, plan['refusals'])
        with self.assertRaises(ServiceError) as cm:
            self.l.service.start_backup(plan['plan'], 'full', self.l.media_id, entity_ids=['s1'])
        self.assertEqual(cm.exception.code, S.MEDIA_READ_ONLY)
        self.l.service.plan_restore(self.l.media_id, name)                     # reading it is fine

    # -- finalisation -------------------------------------------------------------------------------------------------------
    def test_a_competing_finalisation_never_overwrites_what_appeared_at_the_final_name(self):
        planted = []

        def race(name):
            if name == 'archive.rename':
                final = [n for n in os.listdir(self.medium) if n.endswith('.partial')][0][:-len('.partial')]
                os.mkdir(os.path.join(self.medium, final))                       # someone creates the final name first
                planted.append(final)
        self.l.service.fault = race
        tx = self.plan_and_run()
        self.assertEqual(tx['result']['code'], A.NAME_EXISTS)
        self.assertEqual(tree(os.path.join(self.medium, planted[0])), [])        # their directory is untouched
        self.assertTrue(any(n.endswith('.partial') for n in os.listdir(self.medium)))   # ours stays visibly incomplete
        (rc,) = self.l.r.store.snapshot().receipts
        self.assertNotEqual(rc.status, 'verified')                              # a refused finalisation is never a backup

    def test_an_existing_valid_archive_is_never_replaced(self):
        self.l.backup('full', entity_ids=['s1'])
        (name,) = self.l.archives()
        before = open(os.path.join(self.medium, name, 'manifest.json'), 'rb').read()
        self.l.backup('full', entity_ids=['s2'])
        self.assertEqual(len(self.l.archives()), 2)
        self.assertEqual(open(os.path.join(self.medium, name, 'manifest.json'), 'rb').read(), before)

    # -- the confirmed archive ---------------------------------------------------------------------------------------------
    def restore_fixture(self):
        self.l.backup('full', entity_ids=['s1'])
        (name,) = self.l.archives()
        other = Lifecycle(media_dir=self.medium)
        self.addCleanup(other.cleanup)
        return other, name

    def test_replacing_the_archive_between_plan_and_execution_voids_the_plan_even_if_valid(self):
        other, name = self.restore_fixture()
        plan = other.service.plan_restore(other.media_id, name)
        # a DIFFERENT, fully valid archive takes the same name
        keep = os.path.join(self.medium, name)
        shutil.rmtree(keep)
        self.l.backup('full', entity_ids=['s2'])
        replacement = [n for n in self.l.archives() if n != name][0]
        os.rename(os.path.join(self.medium, replacement), keep)
        with self.assertRaises(ServiceError) as cm:
            other.service.start_restore(plan['plan'], other.media_id, name)
        self.assertEqual(cm.exception.code, S.PLAN_STALE)
        self.assertEqual([s.song_id for s in other.r.store.snapshot().library.songs], [])

    def test_a_symlink_substituted_for_a_directory_of_the_archive_is_refused(self):
        other, name = self.restore_fixture()
        plan = other.service.plan_restore(other.media_id, name)
        assets = os.path.join(self.medium, name, 'assets')
        decoy = os.path.join(self.medium, 'decoy')
        os.rename(assets, decoy)
        os.symlink(decoy, assets)
        with self.assertRaises(ServiceError) as cm:
            other.service.start_restore(plan['plan'], other.media_id, name)
        self.assertIn(cm.exception.code, (S.ARCHIVE_INVALID, S.ARCHIVE_UNAVAILABLE))
        self.assertEqual([s.song_id for s in other.r.store.snapshot().library.songs], [])

    def test_path_substitution_after_validation_cannot_redirect_the_held_archive(self):
        other, name = self.restore_fixture()
        target = other.manager.resolve_target(other.media_id, 'probe')
        view = R.open_archive(target.root, name, full=True)
        digest = sorted(view.manifest.assets)[0]
        good = bytes(view.asset_source(digest).read(10))
        # the name is now a different directory (and a symlink farm): the held descriptor still reads the validated one
        moved = os.path.join(self.medium, name)
        os.rename(moved, moved + '.aside')
        os.symlink('/nonexistent', moved)
        again = bytes(view.asset_source(digest).read(10))
        self.assertEqual(good, again)
        view.close()
        target.release()

    # -- safe release (R06): in use / mounted / synchronised / released / absent / unknown are never conflated -----------------
    def release(self):
        return self.l.service.release_media(self.l.media_id)

    def test_a_synchronised_but_still_mounted_volume_is_never_safe_to_remove(self):
        self.l.system.unmount_supported = False                                  # Cue Core has no release capability here
        self.l.backup('full', entity_ids=['s1'])
        r = self.release()
        self.assertEqual((r['state'], r['safe'], r['synchronised'], r['release_available']), ('synchronised', False, True, False))
        self.assertIn('still mounted', r['reason'])

    def test_safe_to_remove_only_after_the_confirmed_filesystem_was_unmounted(self):
        self.l.backup('full', entity_ids=['s1'])
        r = self.release()
        self.assertEqual((r['state'], r['safe'], r['synchronised']), ('safe_to_remove', True, True))
        self.assertIsNone(self.l.system.devices['sdb'].mount_root)

    def test_a_failed_synchronisation_is_never_reported_as_safe_to_remove(self):
        self.l.system.sync_fails = True
        self.l.backup('full', entity_ids=['s1'])
        r = self.release()
        self.assertEqual((r['safe'], r['synchronised'], r['state']), (False, False, 'unknown'))
        self.assertIsNotNone(self.l.system.devices['sdb'].mount_root)             # and nothing was unmounted

    def test_a_failed_unmount_is_unknown_not_released(self):
        self.l.system.unmount_fails = True
        self.l.backup('full', entity_ids=['s1'])
        r = self.release()
        self.assertEqual((r['state'], r['safe'], r['synchronised']), ('unknown', False, True))
        self.assertIn('could not be unmounted', r['reason'])

    def test_another_writer_keeps_the_volume_mounted_and_the_release_refused(self):
        self.l.system.other_writer = True
        self.l.backup('full', entity_ids=['s1'])
        r = self.release()
        self.assertEqual((r['safe'], r['state']), (False, 'unknown'))

    def test_a_medium_replaced_at_the_same_mount_after_the_sync_is_not_reported_synchronised(self):
        self.l.system.unmount_supported = False
        self.l.backup('full', entity_ids=['s1'])
        self.assertEqual(self.release()['state'], 'synchronised')
        from tests import mediarig
        self.l.system.replace_at('sdb', mediarig.prepared('sdb', 'ZZ9', root=self.medium))
        st = self.l.service.media.safe_removal_status(self.l.service.media.scan()[0].media_id)
        self.assertEqual((st['state'], st['safe']), ('mounted', False))          # a different medium: no record applies

    def test_a_remount_after_the_sync_invalidates_the_synchronised_record(self):
        self.l.system.unmount_supported = False
        self.l.backup('full', entity_ids=['s1'])
        self.release()
        self.l.system.mutate('sdb', mount_root=self.medium + '/elsewhere')
        self.assertEqual(self.l.service.media.safe_removal_status(self.l.media_id)['state'], 'unknown')

    def test_the_release_uses_the_confirmed_identity_not_a_fresh_observation(self):
        t = self.l.manager.resolve_target(self.l.media_id, 'probe', write=True)
        revision = t._revision
        self.l.system.mutate('sdb', free_bytes=5)                                # observation noise
        t.release(synced=True)
        rec = self.l.manager._synced[next(iter(self.l.manager._synced))]
        self.assertEqual(rec['revision'], revision)

    def test_the_status_of_a_device_in_use_or_gone_is_stated_not_assumed(self):
        t = self.l.manager.resolve_target(self.l.media_id, 'x')
        self.assertEqual(self.release()['state'], 'in_use')
        t.release()
        mid = self.l.media_id
        self.l.system.remove('sdb')
        r = self.l.service.release_media(mid)
        self.assertEqual((r['state'], r['safe']), ('absent', False))

    def test_interrupted_creation_leaves_a_partial_that_is_never_listed_as_complete(self):
        from tests.storerig import die_at
        self.l.service.fault = lambda n: (_ for _ in ()).throw(OSError(5, 'io')) if n == 'archive.complete.written' else None
        self.plan_and_run()
        listing = R.list_archives(self.medium)['archives']
        self.assertEqual({a['state'] for a in listing}, {'incomplete'})


if __name__ == '__main__':
    unittest.main()
