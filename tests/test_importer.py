"""Transactional import, content identity and storage budget (SIMULATED sources; stub validation unless noted)."""
import errno
import os
import threading
import time
import unittest
from unittest import mock

from cue.cache import ID_RE
from cue.importer import Control
from cue.setlist import discover
from tests.helpers import make_wav, needs_media
from tests.rig import MIB, Rig, setlist


def tree(d):
    out = {}
    for base, dirs, files in os.walk(d):
        for n in files:
            p = os.path.join(base, n)
            st = os.stat(p)
            with open(p, 'rb') as f:
                out[os.path.relpath(p, d)] = (st.st_size, st.st_mtime_ns, f.read())
    return out


class ImportTests(Rig):
    def test_successful_import_activates_committed_local_generation(self):
        src = self.source(setlist(1, 3))
        res = self.do_import(src)
        self.assertEqual(res.outcome, 'ready')
        self.assertIsNone(self.store.state.active)          # nothing is active until activation
        self.importer.activate(res.candidate)
        gid = self.store.state.active
        self.assertEqual(gid, res.fingerprint)
        self.assertRegex(gid, ID_RE)
        for cue in res.candidate.discovery.cues:            # playback paths are in the local cache
            self.assertTrue(cue.path.startswith(self.cache_dir), cue.path)
            self.assertTrue(os.path.isfile(cue.path))
        self.assertEqual(self.listing('staging'), [])

    def test_root_only_ordering_and_source_untouched(self):
        files = {'10_Outro.wav': b'o' * 10, '0002_B.wav': b'b' * 10, '01_Intro.wav': b'a' * 10,
                 'zed.wav': b'z' * 10, 'notes.txt': b't', '.hidden.wav': b'h' * 10}
        src = self.source(files)
        os.mkdir(os.path.join(src, 'sub'))
        with open(os.path.join(src, 'sub', '05_Nested.wav'), 'wb') as f:
            f.write(b'n')
        os.symlink(os.path.join(src, '01_Intro.wav'), os.path.join(src, '03_link.wav'))
        before = tree(src)
        res = self.do_import(src)
        self.assertEqual([c.filename for c in res.candidate.discovery.cues],
                         ['01_Intro.wav', '0002_B.wav', '10_Outro.wav', 'zed.wav'])
        self.assertEqual([c.filename for c in res.candidate.discovery.cues],
                         [c.filename for c in discover(src).cues])   # same M1 ordering implementation
        self.assertEqual(tree(src), before)
        self.assertEqual(sorted(os.listdir(src)), sorted(list(files) + ['03_link.wav', 'sub']))

    def test_unusual_and_non_utf8_filenames_survive(self):
        names = ['é_Ünï code.wav', "03_it's; rm -rf.wav", 'a\nb.wav', os.fsdecode(b'\xff\xfe_raw.wav')]
        src = self.source({n: n.encode('utf-8', 'surrogateescape') * 50 for n in names})
        res = self.do_import(src)
        self.assertEqual(res.outcome, 'ready', res.reason)
        self.importer.activate(res.candidate)
        self.reopen()
        disc = self.store.load_discovery(self.store.state.active)
        self.assertEqual(sorted(c.filename for c in disc.cues), sorted(names))
        for c in disc.cues:
            self.assertTrue(os.path.isfile(c.path))

    def test_empty_source_changes_nothing(self):
        self.import_and_activate(setlist(1))
        res = self.do_import(self.source({'readme.txt': b'x'}))
        self.assertEqual(res.outcome, 'empty')
        self.assertIsNotNone(self.store.state.active)

    def test_invalid_audio_is_rejected_and_active_preserved(self):
        first = self.import_and_activate(setlist(1))
        usage = self.store.usage()
        bad = setlist(2)
        bad['02_track1.wav'] = b'BAD' + b'x' * 100
        res = self.do_import(self.source(bad))
        self.assertEqual(res.outcome, 'failed')
        self.assertIn('02_track1.wav', res.reason)
        self.assertEqual(self.store.state.active, first.fingerprint)
        self.assertEqual(self.listing('staging'), [])
        self.assertEqual(self.store.usage(), usage)
        # validation ran on the STAGED copy, not on the source
        self.assertTrue(all(p.startswith(self.cache_dir) for p in self.validator.seen))

    def test_failed_copy_unreadable_source(self):
        src = self.source(setlist(1))
        os.unlink(os.path.join(src, '02_track1.wav'))
        with mock.patch('cue.importer.os.lstat', side_effect=PermissionError(errno.EACCES, 'denied')):
            res = self.do_import(src)
        self.assertEqual(res.outcome, 'failed')
        self.assertEqual(self.listing('staging'), [])

    def test_source_modified_during_import_is_detected(self):
        src = self.source(setlist(1, 3))
        victim = os.path.join(src, '02_track1.wav')

        def modify():
            with open(victim, 'ab') as f:
                f.write(b'more')
        self.faults.hooks['during_copy'] = modify
        res = self.do_import(src)
        self.assertEqual(res.outcome, 'failed')
        self.assertIn('02_track1.wav', res.reason)
        self.assertEqual(self.listing('staging'), [])
        self.assertIsNone(self.store.state.active)

    def test_same_size_modification_during_import_is_detected(self):
        src = self.source(setlist(1, 3))
        victim = os.path.join(src, '03_track2.wav')

        def modify():
            with open(victim, 'rb') as f:
                data = bytearray(f.read())
            data[10] ^= 0xFF
            with open(victim, 'wb') as f:
                f.write(bytes(data))
        self.faults.hooks['during_copy'] = modify
        res = self.do_import(src)
        self.assertEqual(res.outcome, 'failed')
        self.assertIn('modified during import', res.reason)

    def test_removal_during_import_cancels_and_cleans_staging(self):
        first = self.import_and_activate(setlist(1))
        src = self.source(setlist(2, 3))
        present = [True]
        self.faults.hooks['during_copy'] = lambda: present.__setitem__(0, False)
        res = self.do_import(src, alive=lambda: present[0])
        self.assertEqual(res.outcome, 'cancelled')
        self.assertIn('removed', res.reason)
        self.assertEqual(self.listing('staging'), [])
        self.assertEqual(self.store.state.active, first.fingerprint)

    def test_source_io_error_mid_copy_fails_safely(self):
        src = self.source(setlist(1, 3))
        real = open

        def flaky(path, mode='r', *a, **k):
            return real(path, mode, *a, **k)
        with mock.patch('cue.importer._open_source') as m:
            calls = []

            def side(path):
                calls.append(path)
                if len(calls) > 3:   # the three fingerprint reads succeed, the copy fails
                    raise OSError(errno.EIO, 'Input/output error')
                return flaky(path, 'rb')
            m.side_effect = side
            res = self.do_import(src)
        self.assertEqual(res.outcome, 'failed')
        self.assertEqual(self.listing('staging'), [])

    def test_integrity_verification_detects_damaged_staged_copy(self):
        src = self.source(setlist(1))

        def damage():
            tx = os.path.join(self.cache_dir, 'staging', self.listing('staging')[0], 'audio', '01_track0.wav')
            with open(tx, 'r+b') as f:
                f.write(b'Z')
        self.faults.hooks['after_copy'] = damage
        res = self.do_import(src)
        self.assertEqual(res.outcome, 'failed')
        self.assertIn('integrity', res.reason)
        self.assertEqual(self.listing('staging'), [])

    def test_concurrent_import_attempts_are_serialised(self):
        src1, src2 = self.source(setlist(1)), self.source(setlist(2))
        busy = [True]
        done = []
        t = threading.Thread(target=lambda: done.append(self.do_import(src1, idle=lambda: not busy[0], poll=0.01)))
        t.start()
        time.sleep(0.1)
        second = self.do_import(src2)
        self.assertEqual(second.outcome, 'failed')
        self.assertIn('already in progress', second.reason)
        busy[0] = False
        t.join(10)
        self.assertEqual(done[0].outcome, 'ready')
        self.assertTrue(done[0].deferred)

    def test_import_is_gated_while_playback_is_active(self):
        src = self.source(setlist(1))
        idle = [False]
        out = []
        t = threading.Thread(target=lambda: out.append(self.do_import(src, idle=lambda: idle[0], poll=0.01)))
        t.start()
        time.sleep(0.2)
        self.assertEqual(self.listing('staging'), [])        # no staging/copy I/O while playback is active
        self.assertEqual(self.validator.seen, [])
        idle[0] = True
        t.join(10)
        self.assertEqual(out[0].outcome, 'ready')


class IdentityTests(Rig):
    def test_identical_content_on_another_source_is_not_duplicated(self):
        self.import_and_activate(setlist(1))
        res = self.do_import(self.source(setlist(1)))
        self.assertEqual(res.outcome, 'unchanged')
        self.assertEqual(len(self.listing('generations')), 1)
        self.assertEqual(self.listing('staging'), [])

    def test_timestamps_and_labels_do_not_change_identity(self):
        a = self.source(setlist(1))
        ra = self.do_import(a)
        self.importer.discard(ra.candidate)
        for n in os.listdir(a):
            os.utime(os.path.join(a, n), (1, 1))
        rb = self.do_import(a)
        self.assertEqual(ra.fingerprint, rb.fingerprint)

    def test_modified_renamed_added_removed_are_new_identities(self):
        base = setlist(1, 2)
        ids = set()
        variants = [dict(base)]
        m = dict(base); m['02_track1.wav'] = b'different' * 100; variants.append(m)
        r = dict(base); r['03_renamed.wav'] = r.pop('02_track1.wav'); variants.append(r)
        a = dict(base); a['03_extra.wav'] = b'e' * 100; variants.append(a)
        d = dict(base); del d['02_track1.wav']; variants.append(d)
        for v in variants:
            res = self.do_import(self.source(v))
            ids.add(res.fingerprint)
            self.importer.discard(res.candidate)
        self.assertEqual(len(ids), len(variants))

    def test_repeated_insertion_of_active_content_is_a_no_op(self):
        first = self.import_and_activate(setlist(1))
        seq = self.store.state.seq
        for _ in range(3):
            self.assertEqual(self.do_import(self.source(setlist(1))).outcome, 'unchanged')
        self.assertEqual(self.store.state.seq, seq)
        self.assertEqual(self.store.state.active, first.fingerprint)

    def test_candidate_equal_to_previous_reuses_it_without_copying(self):
        a = self.import_and_activate(setlist(1))
        b = self.import_and_activate(setlist(2))
        self.assertEqual(self.store.state.previous, a.fingerprint)
        res = self.do_import(self.source(setlist(1)))
        self.assertTrue(res.candidate.reuse_previous)
        self.assertEqual(self.listing('staging'), [])
        self.importer.activate(res.candidate)
        self.assertEqual((self.store.state.active, self.store.state.previous), (a.fingerprint, b.fingerprint))
        self.assertEqual(len(self.listing('generations')), 2)


class BudgetTests(Rig):
    def test_individual_setlist_limit(self):
        self.reopen(max_setlist_bytes=10_000, max_total_bytes=64 * MIB)
        res = self.do_import(self.source(setlist(1, 3, 5000)))
        self.assertEqual(res.outcome, 'failed')
        self.assertIn('per-setlist limit', res.reason)
        self.assertEqual(self.listing('staging'), [])

    def test_total_cache_limit_preserves_active_and_reports_diagnostics(self):
        self.reopen(max_total_bytes=int(3.5 * MIB), max_setlist_bytes=2 * MIB, min_free_bytes=0)
        a = self.import_and_activate(setlist(1, 2, 600_000))
        res = self.do_import(self.source(setlist(2, 2, 950_000)))   # fits alone, not beside the active setlist
        self.assertEqual(res.outcome, 'failed')
        self.assertIn('limit', res.reason)
        self.assertIn('nothing safe left to reclaim', res.reason)
        self.assertEqual(self.store.state.active, a.fingerprint)    # active never evicted for an unvalidated candidate
        self.assertEqual(len(self.listing('generations')), 1)

    def test_minimum_free_space_reserve(self):
        self.reopen(min_free_bytes=100 * MIB)
        self.free[0] = 100 * MIB + 1000
        res = self.do_import(self.source(setlist(1)))
        self.assertEqual(res.outcome, 'failed')
        self.assertIn('reserve', res.reason)
        self.assertEqual(self.listing('staging'), [])

    def test_staging_counts_against_total_budget(self):
        seen = []
        self.faults.hooks['after_copy'] = lambda: seen.append(self.store.usage())
        res = self.do_import(self.source(setlist(1, 2, 300_000)))
        self.assertEqual(res.outcome, 'ready')
        self.assertGreaterEqual(seen[0], 600_000)
        self.assertGreaterEqual(self.store.usage(), 600_000)       # still counted while pending activation

    def test_obsolete_and_abandoned_data_reclaimed_before_rejecting(self):
        self.reopen(max_total_bytes=4 * MIB, max_setlist_bytes=2 * MIB, min_free_bytes=0)
        orphan = os.path.join(self.cache_dir, 'generations', 'f' * 64)
        os.makedirs(orphan)
        with open(os.path.join(orphan, 'junk'), 'wb') as f:
            f.write(b'x' * int(3.5 * MIB))
        res = self.do_import(self.source(setlist(1, 2, 400_000)))
        self.assertEqual(res.outcome, 'ready', res.reason)
        self.assertFalse(os.path.exists(orphan))

    def test_previous_generation_evicted_to_make_room_but_never_active(self):
        self.reopen(max_total_bytes=5 * MIB, max_setlist_bytes=2 * MIB, min_free_bytes=0)
        a = self.import_and_activate(setlist(1, 2, 700_000))
        b = self.import_and_activate(setlist(2, 2, 700_000))
        self.assertEqual((self.store.state.active, self.store.state.previous), (b.fingerprint, a.fingerprint))
        res = self.do_import(self.source(setlist(3, 2, 700_000)))
        self.assertEqual(res.outcome, 'ready', res.reason)
        self.assertIsNone(self.store.state.previous)                # previous evicted
        self.assertEqual(self.store.state.active, b.fingerprint)    # active untouched
        self.assertEqual(self.listing('generations'), [b.fingerprint])

    def test_protected_playback_reference_is_never_deleted(self):
        self.reopen(max_total_bytes=5 * MIB, max_setlist_bytes=2 * MIB, min_free_bytes=0)
        a = self.import_and_activate(setlist(1, 2, 700_000))
        b = self.import_and_activate(setlist(2, 2, 700_000))
        res = self.importer.run(self.source(setlist(3, 2, 700_000)), Control(), protected={a.fingerprint})
        self.assertEqual(res.outcome, 'failed')
        self.assertTrue(os.path.isdir(os.path.join(self.cache_dir, 'generations', a.fingerprint)))
        self.assertEqual(self.store.state.active, b.fingerprint)

    def test_enospc_while_writing(self):
        src = self.source(setlist(1))
        real = os.fdopen

        def fdopen(fd, mode='r', *a, **k):
            f = real(fd, mode, *a, **k)
            if 'w' in mode:
                f.write = mock.Mock(side_effect=OSError(errno.ENOSPC, 'No space left on device'))
            return f
        with mock.patch('cue.importer.os.fdopen', fdopen):
            res = self.do_import(src)
        self.assertEqual(res.outcome, 'failed')
        self.assertIn('storage full', res.reason)
        self.assertEqual(self.listing('staging'), [])

    def test_free_space_shrinking_during_import_is_detected(self):
        self.reopen(min_free_bytes=50 * MIB)
        self.free[0] = 80 * MIB
        self.faults.hooks['during_copy'] = lambda: self.free.__setitem__(0, 50 * MIB + 10)
        res = self.do_import(self.source(setlist(1, 3, 400_000)))
        self.assertEqual(res.outcome, 'failed')
        self.assertIn('reserve', res.reason)
        self.assertEqual(self.listing('staging'), [])


class BoundedGrowthTests(Rig):
    def test_many_distinct_setlists_keep_cache_bounded(self):
        self.reopen(max_total_bytes=8 * MIB, max_setlist_bytes=2 * MIB, min_free_bytes=0)
        peak = 0
        for seed in range(150):
            self.import_and_activate(setlist(seed, 3, 100_000))
            peak = max(peak, self.store.usage())
            self.assertLessEqual(len(self.listing('generations')), 2)
            self.assertEqual(self.listing('staging'), [])
            self.assertLessEqual(self.store.usage(), 8 * MIB)
        self.assertLessEqual(peak, 2 * 300_000 + 4 * MIB)
        self.assertEqual(len(self.listing('generations')), 2)

    def test_repeated_failed_imports_do_not_grow_cache(self):
        self.import_and_activate(setlist(0))
        baseline = self.store.usage()
        for seed in range(1, 40):
            bad = setlist(seed)
            bad['02_track1.wav'] = b'BAD' + b'x' * 50
            self.assertEqual(self.do_import(self.source(bad)).outcome, 'failed')
            self.store.cleanup()
        self.assertEqual(self.store.usage(), baseline)

    def test_retain_none_keeps_only_active(self):
        self.reopen(retain_previous=0)
        for seed in range(5):
            self.import_and_activate(setlist(seed))
        self.assertEqual(len(self.listing('generations')), 1)
        self.assertIsNone(self.store.state.previous)


@needs_media
class RealValidationTests(Rig):
    validator_class = None

    def new_importer(self):
        from cue.importer import Importer
        from cue.validate import Validator
        return Importer(self.store, Validator(), ('wav', 'flac', 'mp3'), fault=self.faults)

    def test_real_audio_import_and_corrupt_audio_rejection(self):
        good = self.source({})
        for i in range(2):
            make_wav(os.path.join(good, f'{i + 1:02d}_t.wav'), 0.3, 300 + i)
        res = self.do_import(good)
        self.assertEqual(res.outcome, 'ready', res.reason)
        self.assertAlmostEqual(res.candidate.discovery.cues[0].duration, 0.3, places=1)
        self.importer.activate(res.candidate)
        active = self.store.state.active
        bad = self.source({'01_x.wav': b'RIFF' + b'\x00' * 40})
        r2 = self.do_import(bad)
        self.assertEqual(r2.outcome, 'failed')
        self.assertEqual(self.store.state.active, active)
        self.assertEqual(self.listing('staging'), [])


if __name__ == '__main__':
    unittest.main()
