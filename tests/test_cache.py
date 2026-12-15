"""Cache recovery, fault injection at every transaction boundary, and deletion safety (SIMULATED power loss)."""
import json
import os
import re
import unittest
from unittest import mock

from cue.cache import ID_RE, CacheError, Crash
from tests.rig import Rig, setlist


def gens(rig):
    return rig.listing('generations')


class LayoutTests(Rig):
    def test_refuses_to_adopt_unrelated_directory_and_symlink_root(self):
        other = os.path.join(self.tmp, 'other')
        os.mkdir(other)
        with open(os.path.join(other, 'precious.txt'), 'w') as f:
            f.write('keep')
        self.cache_dir = other
        with self.assertRaises(CacheError):
            self.new_store().open()
        self.assertTrue(os.path.exists(os.path.join(other, 'precious.txt')))
        link = os.path.join(self.tmp, 'link')
        os.symlink(other, link)
        self.cache_dir = link
        with self.assertRaises(CacheError):
            self.new_store().open()

    def test_second_process_cannot_share_the_cache(self):
        with self.assertRaises(CacheError):
            self.new_store().open()

    def test_cache_is_private(self):
        self.assertEqual(os.stat(self.cache_dir).st_mode & 0o077, 0)


class RetentionTests(Rig):
    def test_activation_rotates_active_previous_and_removes_older(self):
        ids = [self.import_and_activate(setlist(s)).fingerprint for s in range(4)]
        self.assertEqual((self.store.state.active, self.store.state.previous), (ids[3], ids[2]))
        self.assertEqual(sorted(gens(self)), sorted(ids[2:]))
        self.assertEqual(self.listing('staging'), [])


BOUNDARIES = ['before_staging', 'during_copy', 'after_copy', 'after_validation', 'before_publish', 'after_publish',
              'before_state_commit', 'after_state_commit', 'during_cleanup']
COMMITTED = {'after_state_commit', 'during_cleanup'}


class FaultInjectionTests(Rig):
    def crash_at(self, point):
        a = self.import_and_activate(setlist(1)).fingerprint
        src = self.source(setlist(2))
        self.faults.at = point
        try:
            res = self.do_import(src)
            self.importer.activate(res.candidate)
            self.store.cleanup()
        except Crash:
            pass
        else:
            self.fail(f'fault point {point} was never reached: {self.faults.hit}')
        return a

    def test_restart_after_interruption_at_each_boundary_is_consistent(self):
        for point in BOUNDARIES:
            with self.subTest(point=point):
                self.tearDown_dirs()
                a = self.crash_at(point)
                self.reopen()
                st = self.store.state
                if point in COMMITTED:
                    self.assertNotEqual(st.active, a)
                    self.assertEqual(st.previous, a)
                else:
                    self.assertEqual(st.active, a)           # old setlist still active and usable
                    self.assertIsNone(st.previous)
                self.assertEqual(self.store.check_generation(st.active, checksums=True), [])
                self.assertEqual(self.listing('staging'), [])
                self.assertEqual(set(gens(self)), {g for g in (st.active, st.previous) if g})
                # idempotent: a second restart changes nothing
                before = (self.store.state, gens(self))
                self.reopen()
                self.assertEqual((self.store.state, gens(self)), before)

    def tearDown_dirs(self):
        import shutil
        self.store.close()
        shutil.rmtree(self.cache_dir, ignore_errors=True)
        self.faults.at = None
        self.store = self.new_store()
        self.store.open()
        self.importer = self.new_importer()

    def test_crash_never_selects_an_uncommitted_newer_generation(self):
        a = self.crash_at('before_state_commit')
        self.assertEqual(len(gens(self)), 2)                 # published but uncommitted
        self.reopen()
        self.assertEqual(self.store.state.active, a)
        self.assertEqual(gens(self), [a])

    def test_cleanup_failure_is_reported_and_retried(self):
        self.import_and_activate(setlist(1))
        orphan = os.path.join(self.cache_dir, 'generations', 'e' * 64)
        os.makedirs(orphan)
        with mock.patch('cue.cache._rmtree', side_effect=OSError(13, 'Permission denied')):
            rep = self.store.cleanup()
        self.assertTrue(any('could not remove' in w for w in rep.warnings))
        self.assertTrue(os.path.exists(orphan))
        rep = self.store.cleanup()
        self.assertFalse(os.path.exists(orphan))
        self.assertEqual(rep.warnings, [])


class RecoveryTests(Rig):
    def two(self):
        a = self.import_and_activate(setlist(1)).fingerprint
        b = self.import_and_activate(setlist(2)).fingerprint
        return a, b

    def damage(self, gid):
        audio = os.path.join(self.cache_dir, 'generations', gid, 'audio')
        os.unlink(os.path.join(audio, sorted(os.listdir(audio))[0]))

    def test_missing_active_file_falls_back_to_previous(self):
        a, b = self.two()
        self.damage(b)
        rep = self.reopen()
        self.assertEqual((self.store.state.active, self.store.state.previous), (a, None))
        self.assertTrue(any('fell back to previous' in x for x in rep.actions))
        self.assertEqual(gens(self), [a])

    def test_both_generations_unusable_gives_empty_with_diagnostics(self):
        a, b = self.two()
        self.damage(a)
        self.damage(b)
        rep = self.reopen()
        self.assertIsNone(self.store.state.active)
        self.assertTrue(any('no valid previous' in x for x in rep.actions))
        self.assertTrue(rep.warnings)

    def test_damaged_previous_is_dropped_active_kept(self):
        a, b = self.two()
        self.damage(a)
        self.reopen()
        self.assertEqual((self.store.state.active, self.store.state.previous), (b, None))

    def test_truncated_file_detected_by_size_and_bitflip_only_by_checksums(self):
        a = self.import_and_activate(setlist(1)).fingerprint
        p = os.path.join(self.cache_dir, 'generations', a, 'audio', '01_track0.wav')
        with open(p, 'r+b') as f:
            f.write(b'Z')
        self.assertEqual(self.store.check_generation(a), [])                  # documented limitation
        self.assertTrue(self.store.check_generation(a, checksums=True))
        with open(p, 'r+b') as f:
            f.truncate(10)
        self.assertTrue(self.store.check_generation(a))

    def test_checksum_verification_on_start_catches_bitflip(self):
        a = self.import_and_activate(setlist(1)).fingerprint
        b = self.import_and_activate(setlist(2)).fingerprint
        with open(os.path.join(self.cache_dir, 'generations', b, 'audio', '01_track0.wav'), 'r+b') as f:
            f.write(b'Z')
        self.reopen()
        self.assertEqual(self.store.state.active, b)              # sizes mode cannot see a same-size flip
        rep = self.reopen(verify_on_start='checksums')
        self.assertEqual(self.store.state.active, a)
        self.assertTrue(any('fell back' in x for x in rep.actions))

    def test_corrupt_manifest_triggers_fallback(self):
        a, b = self.two()
        with open(os.path.join(self.cache_dir, 'generations', b, 'manifest.json'), 'w') as f:
            f.write('{broken')
        self.reopen()
        self.assertEqual(self.store.state.active, a)

    def test_corrupt_state_restores_nothing_and_deletes_nothing(self):
        a, b = self.two()
        with open(os.path.join(self.cache_dir, 'state.json'), 'w') as f:
            f.write('not json')
        rep = self.reopen()
        self.assertIsNone(self.store.state.active)
        self.assertIsNotNone(rep.fatal)
        self.assertEqual(sorted(gens(self)), sorted([a, b]))                  # still on disk, never guessed
        # a later successful import commits fresh state and reclaims the unreferenced data
        self.import_and_activate(setlist(3))
        self.assertEqual(len(gens(self)), 1)

    def test_abandoned_staging_and_orphans_removed_unexpected_left_alone(self):
        a, b = self.two()
        os.makedirs(os.path.join(self.cache_dir, 'staging', 'tx-' + 'a' * 16, 'audio'))
        os.makedirs(os.path.join(self.cache_dir, 'generations', 'c' * 64))
        os.makedirs(os.path.join(self.cache_dir, 'generations', 'not-managed'))
        with open(os.path.join(self.cache_dir, 'stray.txt'), 'w') as f:
            f.write('x')
        rep = self.reopen()
        self.assertEqual(self.listing('staging'), [])
        self.assertEqual(sorted(gens(self)), sorted([a, b, 'not-managed']))
        self.assertTrue(os.path.exists(os.path.join(self.cache_dir, 'stray.txt')))
        self.assertEqual(sum('unexpected entry' in w for w in rep.warnings), 2)

    def test_cleanup_never_follows_symbolic_links(self):
        outside = os.path.join(self.tmp, 'outside')
        os.mkdir(outside)
        victim = os.path.join(outside, 'keep.txt')
        with open(victim, 'w') as f:
            f.write('keep')
        tx = os.path.join(self.cache_dir, 'staging', 'tx-' + 'b' * 16)
        os.makedirs(tx)
        os.symlink(outside, os.path.join(tx, 'link'))
        os.symlink(outside, os.path.join(self.cache_dir, 'generations', 'd' * 64))
        self.reopen()
        self.assertTrue(os.path.exists(victim))
        self.assertEqual(self.listing('staging'), [])
        self.assertFalse(os.path.lexists(os.path.join(self.cache_dir, 'generations', 'd' * 64)))

    def test_delete_refuses_unmanaged_paths(self):
        self.import_and_activate(setlist(1))
        self.assertFalse(self.store._remove(self.store.gen_root, '../..', re.compile('.*')))   # outside the managed dir
        self.assertFalse(self.store._remove(self.store.gen_root, 'not-a-generation', ID_RE))
        self.assertTrue(os.path.isdir(self.tmp))

    def test_committed_state_survives_restart_without_the_source(self):
        a = self.import_and_activate(setlist(1)).fingerprint
        self.reopen()
        disc = self.store.load_discovery(a)
        self.assertEqual(len(disc.cues), 2)
        self.assertTrue(all(os.path.isfile(c.path) for c in disc.cues))
        with open(os.path.join(self.cache_dir, 'state.json')) as f:
            state = json.load(f)
        self.assertEqual(state['active'], a)


if __name__ == '__main__':
    unittest.main()
