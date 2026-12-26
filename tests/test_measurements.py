"""Measurement metadata: persistence, staleness, bounded lifecycle with the cache (ADR 0022, ADR 0006/0007)."""
import json
import os
import unittest

from cue.cache import Crash
from cue.loudness import METHOD, Kind, Measurement
from cue.measurements import MeasurementStore
from tests.helpers import TempDirCase, read_bytes, write_bytes
from tests.rig import Rig, setlist

TOOL = 'ffmpeg fake-1'


def ok(digest, lufs=-20.0, tp=-3.0):
    return Measurement(Kind.VALID, digest, lufs, tp, 5.0, tool=TOOL)


class Store(TempDirCase):
    def setUp(self):
        super().setUp()
        self.s = MeasurementStore(os.path.join(self.tmp, 'm'))

    def test_round_trip_of_valid_and_unmeasurable_results(self):
        a = ok('a' * 64)
        b = Measurement(Kind.UNMEASURABLE, 'b' * 64, duration=1.0, tool=TOOL, reason='silent')
        self.assertTrue(self.s.save(a) and self.s.save(b))
        self.assertEqual(self.s.load('a' * 64, METHOD, TOOL), a)
        self.assertEqual(self.s.load('b' * 64, METHOD, TOOL), b)
        self.assertEqual(os.stat(self.s.path('a' * 64)).st_mode & 0o777, 0o600)

    def test_only_properties_of_the_content_are_ever_committed(self):
        for kind in (Kind.FAILED, Kind.TIMEOUT, Kind.CANCELLED, Kind.DEFERRED, Kind.INVALID, Kind.UNSUPPORTED):
            self.assertFalse(self.s.save(Measurement(kind, 'c' * 64, tool=TOOL, reason='x')), kind)
        self.assertEqual(self.s.entries(), [])
        self.assertFalse(self.s.save(Measurement(Kind.VALID, 'c' * 64, -20, -3)))         # no tool identity

    def test_a_different_method_or_tool_version_makes_the_entry_stale(self):
        self.s.save(ok('a' * 64))
        self.assertIsNone(self.s.load('a' * 64, 'ebur128-ffmpeg-v2', TOOL))
        self.assertIsNone(self.s.load('a' * 64, METHOD, 'ffmpeg fake-2'))
        self.assertIsNone(self.s.load('a' * 64, METHOD, None))
        self.assertIsNotNone(self.s.load('a' * 64, METHOD, TOOL))

    def test_changed_content_is_a_different_key(self):
        self.s.save(ok('a' * 64))
        self.assertIsNone(self.s.load('d' * 64, METHOD, TOOL))

    def test_damaged_entries_are_treated_as_absent(self):
        self.s.save(ok('a' * 64))
        p = self.s.path('a' * 64)
        for blob in (b'', b'not json', b'{"format":1}', b'[]', b'x' * 10000,
                     json.dumps({'format': 1, 'digest': 'f' * 64, 'kind': 'valid', 'method': METHOD, 'tool': TOOL}).encode(),
                     json.dumps({'format': 1, 'digest': 'a' * 64, 'kind': 'failed', 'method': METHOD, 'tool': TOOL}).encode(),
                     json.dumps({'format': 1, 'digest': 'a' * 64, 'kind': 'valid', 'lufs': -20, 'true_peak_dbtp': 'x',
                                 'method': METHOD, 'tool': TOOL}).encode()):
            write_bytes(p, blob)
            self.assertIsNone(self.s.load('a' * 64, METHOD, TOOL), blob[:30])

    def test_keys_must_be_sha256_digests(self):
        for bad in ('', '../x', 'A' * 64, 'a' * 63, None):
            with self.assertRaises(ValueError):
                self.s.path(bad)

    def test_a_crash_before_the_atomic_replace_commits_nothing_and_is_swept(self):
        s = MeasurementStore(self.s.directory, fault=lambda n: (_ for _ in ()).throw(Crash(n)))
        with self.assertRaises(Crash):
            s.save(ok('a' * 64))
        self.assertEqual(self.s.entries(), [])                 # the temporary file was removed by the handler
        # a power cut leaves the temporary behind: the sweep removes it and only it
        write_bytes(os.path.join(self.s.directory, 'a' * 64 + '.json.tmp-deadbeef'), b'{')
        write_bytes(os.path.join(self.s.directory, 'unrelated.txt'), b'keep')
        self.assertEqual(self.s.prune(set()), ['a' * 64 + '.json.tmp-deadbeef'])
        self.assertEqual(self.s.entries(), ['unrelated.txt'])

    def test_prune_keeps_exactly_the_referenced_digests(self):
        for c in 'abc':
            self.s.save(ok(c * 64))
        self.assertEqual(sorted(self.s.prune({'a' * 64, 'c' * 64})), ['b' * 64 + '.json'])
        self.assertEqual(self.s.entries(), ['a' * 64 + '.json', 'c' * 64 + '.json'])


def digests(res):
    return {f.sha256 for f in res.candidate.manifest.files}


class CacheLifecycle(Rig):
    """Records follow the existing generation retention: active, previous, protected and pending are kept."""

    def record(self, res):
        for d in digests(res):
            self.assertTrue(self.store.measurements.save(ok(d)))

    def stored(self):
        return {n[:-5] for n in self.store.measurements.entries()}

    def test_the_directory_is_part_of_the_cache_layout_and_not_reported_as_unexpected(self):
        report = self.reopen()
        self.assertTrue(os.path.isdir(os.path.join(self.cache_dir, 'measurements')))
        self.assertFalse([w for w in report.warnings if 'measurements' in w], report.warnings)

    def test_cleanup_removes_records_of_evicted_generations_but_keeps_retained_ones(self):
        r1 = self.import_and_activate(setlist(1))
        self.record(r1)
        r2 = self.import_and_activate(setlist(2))       # r1 becomes previous (retain_previous = 1)
        self.record(r2)
        self.store.cleanup()
        self.assertEqual(self.stored(), digests(r1) | digests(r2))
        r3 = self.import_and_activate(setlist(3))       # r1 is evicted; r2 previous; r3 active
        self.record(r3)
        self.store.cleanup()
        self.assertEqual(self.stored(), digests(r2) | digests(r3))

    def test_a_pending_candidate_and_protected_generations_keep_their_records(self):
        r1 = self.import_and_activate(setlist(1))
        self.record(r1)
        res = self.do_import(self.source(setlist(2)))   # staged, not activated: not a generation yet
        self.assertEqual(res.outcome, 'ready')
        self.record(res)
        self.store.cleanup((), digests(res))
        self.assertEqual(self.stored(), digests(r1) | digests(res))
        self.store.cleanup()                            # nothing names the pending digests any more
        self.assertEqual(self.stored(), digests(r1))

    def test_nothing_is_pruned_when_a_retained_manifest_cannot_be_read(self):
        r1 = self.import_and_activate(setlist(1))
        self.record(r1)
        os.unlink(os.path.join(self.cache_dir, 'generations', self.store.state.active, 'manifest.json'))
        rep = self.store.cleanup()
        self.assertEqual(self.stored(), digests(r1))
        self.assertTrue([w for w in rep.warnings if 'loudness' in w])

    def test_startup_reconciliation_prunes_orphans_only(self):
        r1 = self.import_and_activate(setlist(1))
        self.record(r1)
        self.store.measurements.save(ok('e' * 64))      # orphan
        self.reopen()
        self.assertEqual(self.stored(), digests(r1))

    def test_records_count_against_the_cache_usage_and_stay_tiny(self):
        r1 = self.import_and_activate(setlist(1, n=3))
        before = self.store.usage()
        self.record(r1)
        grown = self.store.usage() - before
        self.assertGreater(grown, 0)
        self.assertLess(grown, 3 * 8192)                # metadata only, never an audio copy
        for n in self.store.measurements.entries():
            self.assertLess(os.path.getsize(os.path.join(self.cache_dir, 'measurements', n)), 1024)


if __name__ == '__main__':
    unittest.main()
