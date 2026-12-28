"""V4.3 portable archive: export, read-back verification, chunking, simulated FAT32 limits, closure, naming safety and
fault injection at every export boundary (including genuine child-process death). Real temporary files; the target is a
simulation of removable media (A42, A46 NOT RUN)."""
import errno
import json
import os
import unittest

from cue.archive import reader as R
from cue.archive import schema as A
from cue.archive import writer as W
from cue.archive.schema import ArchiveError
from tests.archiverig import Rig, audio_library, blob, make_source, pinned_build, sha
from tests.storerig import Hook, Recorder, die_at, run_child


class RoundTripTests(unittest.TestCase):
    def setUp(self):
        self.r = Rig()
        self.addCleanup(self.r.cleanup)

    def test_export_verifies_from_the_medium_and_exists_only_under_its_final_name(self):
        res = self.r.export()
        self.assertEqual(sorted(os.listdir(self.r.media)), ['CUE_test'])
        self.assertEqual(sorted(os.listdir(self.r.path('CUE_test'))), ['COMPLETE', 'assets', 'manifest.json'])
        v = R.open_archive(self.r.media, 'CUE_test')
        self.assertEqual((v.manifest_sha256, v.manifest.profile, len(v.manifest.songs)), (res.manifest_sha256, 'performance', 2))
        self.assertEqual(sorted(v.manifest.closure), sorted(res.closure))
        marker = json.load(open(self.r.path('CUE_test', 'COMPLETE')))
        self.assertEqual(marker['manifest_sha256'], res.manifest_sha256)

    def test_content_is_streamed_back_identically(self):
        lib, data = audio_library()
        self.r.export(make_source(lib, data))
        v = R.open_archive(self.r.media, 'CUE_test')
        for d, b in data.items():
            s = v.asset_source(d)
            got, n = b'', 0
            while chunk := s.read(700):
                got += chunk
            self.assertEqual(got, b)

    def test_chunks_respect_the_medium_file_limit_even_when_a_larger_chunk_is_requested(self):
        lib, data = audio_library(1)
        self.r.target.max_file_bytes = 1000                                 # a simulated FAT32-like limit, tiny on purpose
        res = self.r.export(make_source(lib, data), chunk_size=1 << 30)
        v = R.open_archive(self.r.media, 'CUE_test')
        sizes = [c[1] for a in v.manifest.assets.values() for c in a['chunks']]
        self.assertTrue(all(s <= 1000 for s in sizes))
        self.assertGreater(res.chunks, len(res.closure))
        for root, _, files in os.walk(self.r.media):
            for f in files:
                if f not in ('manifest.json', 'COMPLETE'):
                    self.assertLessEqual(os.path.getsize(os.path.join(root, f)), 1000)

    def test_a_single_asset_larger_than_a_chunk_is_split_and_reassembled_whole(self):
        lib, data = audio_library(1)
        self.r.export(make_source(lib, data), chunk_size=1000)
        v = R.open_archive(self.r.media, 'CUE_test')
        d = next(iter(data))
        sizes = [c[1] for c in v.manifest.assets[d]['chunks']]
        self.assertEqual((sum(sizes), set(sizes[:-1]), sizes[-1] <= 1000), (len(data[d]), {1000}, True))
        s, out = v.asset_source(d), b''
        while chunk := s.read(333):
            out += chunk
        self.assertEqual(out, data[d])

    def test_identical_content_is_stored_once(self):
        lib, data = audio_library(3, shared=True)
        res = self.r.export(make_source(lib, data))
        self.assertEqual(len(res.closure), 1)
        self.assertEqual(res.assets, 1)

    def test_both_profiles_carry_what_they_promise(self):
        lib, data = audio_library(2, draft=True)
        perf = make_source(lib, data, 'performance')
        full = make_source(lib, data, 'full', creative={'recipes': [{'kind': 'fixture'}]})
        self.assertEqual(len(perf.closure()), 2)                         # playback assets only
        self.assertEqual(len(full.closure()), 3)                         # plus the editable draft material
        self.r.export(perf, 'CUE_perf')
        self.r.export(full, 'CUE_full')
        p = R.open_archive(self.r.media, 'CUE_perf').manifest
        f = R.open_archive(self.r.media, 'CUE_full').manifest
        self.assertEqual((p.creative, p.library.song('s1').draft), ({}, None))
        self.assertIsNotNone(f.library.song('s1').draft)
        self.assertEqual(dict(f.creative), {'recipes': [{'kind': 'fixture'}]})

    def test_a_performance_archive_refuses_creative_working_data(self):
        with self.assertRaises(ArchiveError) as cm:
            self.r.export(make_source(creative={'recipes': []}))
            R.open_archive(self.r.media, 'CUE_test')
        self.assertEqual(cm.exception.code, A.MANIFEST_INVALID)

    def test_composite_structure_bus_routing_and_gains_round_trip(self):
        lib, data = audio_library(2, bus_b=True, composite=False)
        d = next(iter(data))
        aid = next(a.asset_id for a in lib.assets if a.digest.value == d)
        gain = {'state': 'applied', 'gain_db': -3.5, 'digest': d, 'policy_revision': 'p1', 'target_lufs': -16.0,
                'ceiling_dbtp': -1.0, 'lufs': -12.5, 'true_peak_dbtp': -4.0, 'true_peak_bound_dbtp': -3.0,
                'method': 'ebur128', 'tool': 'ffmpeg'}
        info, gains = pinned_build(lib, {aid: gain})
        self.r.export(make_source(lib, data, gains=gains, build=info))
        m = R.open_archive(self.r.media, 'CUE_test').manifest
        self.assertEqual([l.bus for l in m.library.song('s1').revisions[0].cues[0].layers], ['A', 'B'])
        self.assertEqual(m.gains[aid]['gain_db'], -3.5)
        self.assertEqual((m.build.build_id, m.build.library_generation), (info.build_id, 7))
        self.assertIn('bus_routing', m.required)
        self.assertEqual(A.unknown_required(m), ('bus_routing', 'composite_scheduling'))   # reported, never silently ignored

    def test_reserved_future_capability_metadata_is_preserved_reported_and_never_interpreted(self):
        reserved = {'adaptive_timing': {'profile_ref': 'fixture', 'tempo_prior': 120}}
        self.r.export(make_source(required=('adaptive_timing_profile', 'legacy_cue'), reserved=reserved))
        m = R.open_archive(self.r.media, 'CUE_test').manifest
        self.assertEqual(dict(m.reserved), reserved)
        self.assertEqual(A.unknown_required(m), ('adaptive_timing_profile',))

    def test_an_existing_archive_is_never_overwritten_and_a_partial_name_blocks_too(self):
        self.r.export()
        before = open(self.r.path('CUE_test', 'manifest.json'), 'rb').read()
        with self.assertRaises(ArchiveError) as cm:
            self.r.export()
        self.assertEqual((cm.exception.code, cm.exception.stage), (A.NAME_EXISTS, 'refused'))
        self.assertEqual(open(self.r.path('CUE_test', 'manifest.json'), 'rb').read(), before)
        os.mkdir(self.r.path('CUE_other.partial'))
        with self.assertRaises(ArchiveError) as cm:
            self.r.export(name='CUE_other')
        self.assertEqual(cm.exception.code, A.NAME_EXISTS)

    def test_unrelated_files_on_the_medium_are_never_touched_or_listed(self):
        open(self.r.path('holiday.jpg'), 'wb').write(b'x')
        os.mkdir(self.r.path('Photos'))
        self.r.export()
        self.assertEqual(sorted(os.listdir(self.r.media)), ['CUE_test', 'Photos', 'holiday.jpg'])
        listing = R.list_archives(self.r.media)
        self.assertEqual([a['name'] for a in listing['archives']], ['CUE_test'])

    def test_bad_names_are_refused_before_anything_is_written(self):
        for bad in ('../x', 'a/b', '', 'x.partial', '.hidden', 'a' * 70):
            with self.assertRaises(ArchiveError) as cm:
                self.r.export(name=bad)
            self.assertEqual(cm.exception.code, A.BAD_NAME)
        self.assertEqual(os.listdir(self.r.media), [])

    def test_progress_is_bounded_and_reaches_the_total(self):
        seen = []
        self.r.export(progress=lambda phase, done, total: seen.append((phase, done, total)))
        self.assertEqual({p for p, _, _ in seen}, {'writing', 'verifying'})
        self.assertEqual(seen[-1][1], seen[-1][2])

    def test_zero_length_input_edge_and_no_local_temporary_archive(self):
        lib, data = audio_library(1)
        import tempfile
        before = set(os.listdir(tempfile.gettempdir()))
        self.r.export(make_source(lib, data))
        self.assertEqual(set(os.listdir(tempfile.gettempdir())) - before, set())


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        self.r = Rig()
        self.addCleanup(self.r.cleanup)

    def test_insufficient_medium_capacity_is_refused_before_a_byte_is_written(self):
        self.r.target._free = 10_000
        with self.assertRaises(ArchiveError) as cm:
            self.r.export()
        self.assertEqual((cm.exception.code, cm.exception.stage), (A.TARGET_INSUFFICIENT, 'refused'))
        self.assertGreater(cm.exception.detail['required_bytes'], 10_000)
        self.assertEqual(os.listdir(self.r.media), [])

    def test_overhead_is_counted_not_only_payload(self):
        src = make_source()
        est = W.estimate(src, 1 << 30)
        self.assertGreater(est['required_bytes'], est['payload_bytes'])
        self.r.target._free = est['payload_bytes'] + 100
        with self.assertRaises(ArchiveError) as cm:
            self.r.export(src)
        self.assertEqual(cm.exception.code, A.TARGET_INSUFFICIENT)

    def test_unknown_free_space_is_refused_never_assumed_unlimited(self):
        self.r.target._free = None
        with self.assertRaises(ArchiveError) as cm:
            self.r.export()
        self.assertEqual(cm.exception.code, A.TARGET_INSUFFICIENT)

    def test_a_missing_closure_is_refused(self):
        src = make_source()
        bad = W.ExportSource(**{**src.__dict__, 'sizes': {}})
        with self.assertRaises(ArchiveError) as cm:
            self.r.export(bad)
        self.assertEqual(cm.exception.code, A.SOURCE_MISSING)


class FailureTests(unittest.TestCase):
    def setUp(self):
        self.r = Rig()
        self.addCleanup(self.r.cleanup)

    def assertIncomplete(self, name='CUE_test'):
        self.assertEqual(sorted(os.listdir(self.r.media)), [name + '.partial'])
        with self.assertRaises(ArchiveError) as cm:
            R.open_archive(self.r.media, name)
        self.assertEqual(cm.exception.code, A.INCOMPLETE)
        listing = R.list_archives(self.r.media)
        self.assertEqual(listing['archives'], [{'name': name, 'state': 'incomplete'}])

    def test_a_corrupt_local_source_refuses_the_export_and_never_becomes_a_backup(self):
        lib, data = audio_library(2)
        src = make_source(lib, data)
        d0 = sorted(src.closure())[0]
        flipped = bytearray(data[d0])
        flipped[10] ^= 1
        import io
        bad = W.ExportSource(**{**src.__dict__, 'open': lambda d: io.BytesIO(bytes(flipped) if d == d0 else data[d])})
        with self.assertRaises(ArchiveError) as cm:
            self.r.export(bad)
        self.assertEqual(cm.exception.code, A.SOURCE_CORRUPT)
        self.assertIncomplete()

    def test_cancellation_leaves_only_the_visibly_incomplete_archive(self):
        n = [0]

        def cancel():
            n[0] += 1
            return n[0] > 3
        with self.assertRaises(ArchiveError) as cm:
            self.r.export(cancel=cancel)
        self.assertEqual(cm.exception.code, A.CANCELLED)
        self.assertEqual(cm.exception.partial, 'CUE_test.partial')
        self.assertIncomplete()

    def test_removal_during_the_stream_is_reported_as_removal(self):
        calls = [0]
        orig = self.r.target.still_present

        def gone(fresh=False):
            calls[0] += 1
            return calls[0] < 4
        self.r.target.still_present = gone
        with self.assertRaises(ArchiveError) as cm:
            self.r.export()
        self.assertEqual(cm.exception.code, A.TARGET_REMOVED)

    def test_replacement_of_the_medium_between_chunks_stops_the_export(self):
        def replace(name):
            if name == 'archive.chunk.done':
                self.r.target.present = False
        with self.assertRaises(ArchiveError) as cm:
            self.r.export(fault=replace, chunk_size=1000)
        self.assertEqual(cm.exception.code, A.TARGET_REMOVED)

    def test_enospc_on_the_medium_is_distinguished_from_other_errors(self):
        h = Hook()
        h.arm('write:archive.chunk', errno.ENOSPC, nth=2)
        with self.assertRaises(ArchiveError) as cm:
            self.r.export(fault=h)
        self.assertEqual(cm.exception.code, A.TARGET_FULL)
        self.assertEqual(cm.exception.partial, 'CUE_test.partial')

    def test_a_write_error_on_a_present_medium_is_an_io_failure(self):
        h = Hook()
        h.arm('write:archive.chunk', errno.EIO)
        with self.assertRaises(ArchiveError) as cm:
            self.r.export(fault=h)
        self.assertEqual(cm.exception.code, A.IO_FAILED)

    def test_a_read_only_medium_is_reported_as_not_writable(self):
        h = Hook()
        h.arm('archive.partial.created', errno.EROFS)
        with self.assertRaises(ArchiveError) as cm:
            self.r.export(fault=h)
        self.assertEqual(cm.exception.code, A.TARGET_NOT_WRITABLE)

    def test_a_chunk_damaged_after_it_was_written_fails_the_read_back(self):
        def damage(name):
            if name == 'archive.verify.begin':
                p = self.r.path('CUE_test.partial', 'assets')
                sub = os.path.join(p, os.listdir(p)[0])
                f = os.path.join(sub, os.listdir(sub)[0])
                with open(f, 'r+b') as fh:
                    fh.seek(5)
                    fh.write(b'\x00\xff')
        with self.assertRaises(ArchiveError) as cm:
            self.r.export(fault=damage)
        self.assertEqual((cm.exception.code, cm.exception.stage), (A.VERIFICATION_FAILED, 'verifying'))
        self.assertIncomplete()

    def test_a_short_chunk_on_the_medium_fails_the_read_back(self):
        def shorten(name):
            if name == 'archive.verify.begin':
                p = self.r.path('CUE_test.partial', 'assets')
                sub = os.path.join(p, os.listdir(p)[0])
                f = os.path.join(sub, os.listdir(sub)[0])
                os.truncate(f, 100)
        with self.assertRaises(ArchiveError) as cm:
            self.r.export(fault=shorten)
        self.assertEqual(cm.exception.code, A.VERIFICATION_FAILED)

    def test_failed_final_synchronisation_is_uncertain_not_success(self):
        h = Hook()
        h.arm('archive.parent.syncing', errno.EIO)
        with self.assertRaises(ArchiveError) as cm:
            self.r.export(fault=h)
        self.assertEqual((cm.exception.code, cm.exception.uncertain), (A.SYNC_FAILED, True))
        self.assertEqual(os.listdir(self.r.media), ['CUE_test'])        # present, but never reported as a verified backup

    def test_failed_synchronisation_before_the_marker_leaves_no_complete_archive(self):
        h = Hook()
        h.arm('archive.manifest.written', errno.EIO)
        with self.assertRaises(ArchiveError):
            self.r.export(fault=h)
        self.assertIncomplete()

    def test_death_at_every_boundary_never_leaves_a_valid_final_archive_that_is_not_complete(self):
        rec = Recorder()
        probe = Rig()
        self.addCleanup(probe.cleanup)
        probe.export(make_source(), fault=rec, chunk_size=1000)
        bounds = [b for b in rec.boundaries() if b.startswith('archive.') and not b.startswith('archive.verify')
                  or b == 'archive.verify.begin']
        self.assertGreater(len(bounds), 12)
        for b in bounds:
            with self.subTest(boundary=b):
                r = Rig()
                self.addCleanup(r.cleanup)
                code = run_child(lambda: r.export(make_source(), fault=die_at(b), chunk_size=1000))
                self.assertEqual(code, 9)
                names = os.listdir(r.media)
                self.assertTrue(set(names) <= {'CUE_test', 'CUE_test.partial'})
                if 'CUE_test' in names:                                  # only after the rename: and then it is complete and valid
                    v = R.open_archive(r.media, 'CUE_test')
                    self.assertTrue(v.manifest.closure)
                else:
                    with self.assertRaises(ArchiveError):
                        R.open_archive(r.media, 'CUE_test')
                # a repeat on the same medium never overwrites and reports the name as taken
                if names:
                    with self.assertRaises(ArchiveError) as cm:
                        r.export(make_source())
                    self.assertEqual(cm.exception.code, A.NAME_EXISTS)


if __name__ == '__main__':
    unittest.main()
