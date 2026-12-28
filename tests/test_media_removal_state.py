"""N05 (PR 30 round 3): "safe to remove" needs POSITIVE evidence that the confirmed device is unmounted, from a readable
topology and mount inventory covering every partition. A missing mount root, an unreadable topology, an ambiguous identity or a
protected device is `unknown`, never safe. Simulated media only."""
import os
import tempfile
import unittest
from dataclasses import replace

from cue.media.prepare import MediaManager
from cue.media.system import FakeMediaSystem
from tests import mediarig as R


class RemovalStateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='cue-rm-')
        self.sys = FakeMediaSystem()
        self.dev = R.prepared('sdb', 'B1', root=self.tmp)
        self.sys.add(self.dev)
        self.mgr = MediaManager(self.sys, None, import_identities=lambda: set())
        self.mid = self.mgr.scan()[0].media_id

    def status(self):
        return self.mgr.safe_removal_status(self.mid)

    def assert_unsafe(self, state='unknown'):
        st = self.status()
        self.assertEqual((st['state'], st['safe']), (state, False), st)
        return st

    def test_an_unreadable_topology_with_no_mount_root_is_unknown_not_safe(self):
        self.sys.mutate('sdb', unreadable=True, mount_root=None, partitions=(R.part('sdb1', 'exfat'),))
        self.assert_unsafe()
        self.assertIn('could not be read', self.status()['reason'])

    def test_a_device_whose_mount_root_is_unknown_but_a_partition_is_mounted_is_mounted(self):
        self.sys.mutate('sdb', mount_root=None, partitions=(R.part('sdb1', 'exfat', mounts=('/media/q',)),))
        self.assert_unsafe('mounted')

    def test_a_mounted_secondary_partition_is_never_safe(self):
        self.sys.mutate('sdb', mount_root=None, partitions=(R.part('sdb1', 'exfat'), R.part('sdb2', 'ext4', mounts=('/media/x',))))
        self.assert_unsafe('mounted')

    def test_an_ambiguous_identity_is_never_safe(self):
        self.sys.mutate('sdb', identity=None, mount_root=None, partitions=())
        mid = self.mgr.scan()[0].media_id
        self.assertIsNone(mid)
        # an unknown medium has no media id to ask about: nothing can be reported safe for it
        self.assertEqual(self.mgr.safe_removal_status(self.mid)['safe'], False)

    def test_a_protected_device_is_not_removable_because_no_mount_root_is_known(self):
        self.sys.mutate('sdb', boot=True, mount_root=None, partitions=(R.part('sdb1', 'exfat'),))
        self.assert_unsafe()
        self.sys.mutate('sdb', boot=False, store=True)
        self.assert_unsafe()

    def test_an_import_source_is_not_removable_through_this_path(self):
        self.sys.mutate('sdb', import_active=True, mount_root=None, partitions=(R.part('sdb1', 'exfat'),))
        self.assert_unsafe()

    def test_a_missing_instance_number_is_unknown(self):
        self.sys.mutate('sdb', diskseq=None, mount_root=None, partitions=())
        self.assert_unsafe()

    def test_a_read_and_unmounted_device_is_safe_only_on_positive_evidence(self):
        self.sys.mutate('sdb', mount_root=None, partitions=(R.part('sdb1', 'exfat'),))
        st = self.status()
        self.assertEqual((st['state'], st['safe']), ('safe_to_remove', True))

    def test_a_failed_release_after_a_successful_sync_is_unknown(self):
        t = self.mgr.resolve_target(self.mid, 'x')
        t.release(synced=True)
        self.sys.unmount_fails = True
        st = self.mgr.unmount(self.mid)
        self.assertEqual((st['state'], st['safe']), ('unknown', False))

    def test_a_failed_synchronisation_is_unknown(self):
        self.sys.sync_fails = True
        t = self.mgr.resolve_target(self.mid, 'x')
        t.release(synced=True)
        self.assert_unsafe()

    def test_a_successful_unmount_is_safe_and_a_replacement_afterwards_inherits_nothing(self):
        t = self.mgr.resolve_target(self.mid, 'x')
        t.release(synced=True)
        st = self.mgr.unmount(self.mid)
        self.assertEqual((st['state'], st['safe']), ('safe_to_remove', True))
        self.sys.remove('sdb')
        st = self.status()
        self.assertEqual((st['state'], st['safe']), ('absent', False))
        self.sys.add(R.prepared('sdb', 'B1', root=self.tmp))             # a different instance, mounted
        self.assertEqual(self.status()['safe'], False)


if __name__ == '__main__':
    unittest.main()
