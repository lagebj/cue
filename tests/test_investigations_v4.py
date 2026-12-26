"""Reproducible software evidence for investigations I15 (persistence) and I17 (archive), V4.1.

These tests exercise PROTOTYPES (tests/prototypes/), never runtime code, in isolated temporary directories with
deterministic fault injection. A killed child process is not a power cut, and a simulated FAT32 rule set is not a
FAT32 volume: A21, A22, A42 and A46 stay NOT RUN (docs/V2-QUALIFICATION.md). Nothing here selects a technology."""
import errno
import json
import os
import shutil
import tempfile
import unittest

from tests.prototypes import i15_persistence as P
from tests.prototypes import i17_archive as A


def rd(path):
    with open(path, 'rb') as f:
        return f.read()


def wr(path, data, mode='wb'):
    with open(path, mode) as f:
        f.write(data)


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='cue-i1x-')
        self.addCleanup(shutil.rmtree, self.tmp, True)


class I15DirectoryAndPointerTests(Tmp):
    def test_a_process_killed_at_every_boundary_leaves_a_whole_old_or_new_build(self):
        for boundary, (code, active, problems) in P.crash_matrix_files(self.tmp).items():
            self.assertEqual(code, 9, boundary)                   # the child really died there
            self.assertEqual(problems, [], boundary)
            want = 'b2' if boundary in ('pointer_renamed', 'dir_synced') else 'b1'
            self.assertEqual(active, want, boundary)              # never a partial build, never neither

    def test_enospc_at_each_write_leaves_the_active_build_intact(self):
        for boundary, outcome in P.enospc_files(self.tmp).items():
            self.assertEqual(outcome, 'ENOSPC active=b1', boundary)

    def test_recovery_is_idempotent_and_drops_staging_but_never_a_committed_build(self):
        s = P.FileStore(os.path.join(self.tmp, 's'))
        s.publish('b1', {'one': b'1' * 50})
        wr(os.path.join(s.root, 'tmp', 'junk'), b'x')
        a = s.recover()
        b = s.recover()
        self.assertEqual(a, b)
        self.assertEqual(os.listdir(os.path.join(s.root, 'tmp')), [])
        self.assertEqual(s.pointer()['active'], 'b1')

    def test_a_corrupted_asset_is_detected_by_recovery(self):
        s = P.FileStore(os.path.join(self.tmp, 's'))
        s.publish('b1', {'one': b'1' * 50})
        d = P.digest(b'1' * 50)
        with open(os.path.join(s.root, 'objects', d), 'r+b') as f:
            f.write(b'X')
        self.assertEqual(s.recover()[1], ['active:one:digest'])

    def test_references_are_derived_from_manifests_so_shared_assets_count_once_and_gc_protects_active_and_previous(self):
        s = P.FileStore(os.path.join(self.tmp, 's'))
        s.publish('b1', {'a': b'A' * 10, 'shared': b'S' * 10})
        s.publish('b2', {'b': b'B' * 10, 'shared': b'S' * 10})
        s.publish('b3', {'c': b'C' * 10, 'shared': b'S' * 10})        # b1 is no longer active or previous
        self.assertEqual(s.references()[P.digest(b'S' * 10)], 2)
        self.assertEqual(s.collect_garbage(), 1)                       # only b1's own asset: b2 (previous) and b3 are kept
        self.assertEqual(set(os.listdir(os.path.join(s.root, 'objects'))),
                         {P.digest(x * 10) for x in (b'B', b'C', b'S')})
        self.assertEqual(s.recover()[1], [])

    def test_pinned_gains_live_in_the_immutable_manifest_not_in_a_policy(self):
        s = P.FileStore(os.path.join(self.tmp, 's'))
        s.publish('b1', {'a': b'A' * 10}, gains={P.digest(b'A' * 10): {'gain_db': -3.2, 'policy': 'm18/-2'}})
        before = s.manifest('b1')
        s.publish('b2', {'a': b'A' * 10}, gains={P.digest(b'A' * 10): {'gain_db': -6.0, 'policy': 'm23/-1'}})
        self.assertEqual(s.manifest('b1'), before)                     # a later policy never rewrites a published build
        self.assertEqual(s.manifest('b1')['gains'][P.digest(b'A' * 10)]['gain_db'], -3.2)

    def test_the_format_is_versioned_in_every_file(self):
        s = P.FileStore(os.path.join(self.tmp, 's'))
        s.publish('b1', {'a': b'A'})
        self.assertEqual((s.pointer()['format'], s.manifest('b1')['format']), (P.FORMAT, P.FORMAT))


class I15SqliteTests(Tmp):
    def test_a_killed_process_leaves_a_consistent_database_and_a_whole_old_or_new_build(self):
        for boundary, (code, active, integrity) in P.crash_matrix_sqlite(self.tmp).items():
            self.assertEqual((code, integrity), (9, 'ok'), boundary)
            self.assertEqual(active, 'b2' if boundary == 'after_commit' else 'b1', boundary)

    def test_a_full_database_fails_the_transaction_and_keeps_the_previous_state(self):
        msg, intact = P.enospc_sqlite(self.tmp)
        self.assertIn('full', msg)
        self.assertTrue(intact)


class I17ArchiveTests(Tmp):
    def fixture(self, size=3 << 20, name='a.wav', fill=b'\x01\x02\x03'):
        src = os.path.join(self.tmp, 'src')
        os.makedirs(src, exist_ok=True)
        data = (fill * (size // len(fill) + 1))[:size]
        path = os.path.join(src, name)
        return A.make_asset(path, data), path

    def target(self):
        t = os.path.join(self.tmp, 'usb')
        os.makedirs(t, exist_ok=True)
        return t

    def export(self, assets, **kw):
        kw.setdefault('chunk', 1 << 20)
        return A.export(self.target(), 'show', A.STRUCTURE, assets, **kw)

    def test_round_trip_preserves_structure_and_bytes_and_chunks_under_the_fat32_file_limit(self):
        d, src = self.fixture(5 << 20)
        self.export({d: src}, profile='full', chunk=2 << 20, rules=A.TargetRules(max_file=2 << 20, case_insensitive=True))
        root = os.path.join(self.target(), 'show')
        self.assertEqual(A.verify(root), [])
        m, _ = A.read_manifest(root)
        self.assertEqual([c[1] for c in m['assets'][d]['chunks']], [2 << 20, 2 << 20, 1 << 20])
        lib = os.path.join(self.tmp, 'lib')
        os.mkdir(lib)
        songs = A.restore(root, lib)
        self.assertEqual(rd(os.path.join(lib, 'objects', d)), rd(src))
        s = songs['song1']
        layers = s['cues'][0]['layers']
        self.assertEqual((s['revision'], layers[0]['bus'], layers[1]['bus'], layers[0]['loop'], layers[0]['gain_db'],
                          layers[1]['offset_ms']), (3, 'A', 'B', [1000, 8000], -2.5, 250))
        self.assertEqual(m['structure']['full_only']['recipes'][0]['instrument'], {'id': 'piano', 'version': '1.2'})

    def test_a_single_file_larger_than_the_target_limit_is_refused_and_chunking_is_what_makes_it_fit(self):
        d, src = self.fixture(3 << 20)
        rules = A.TargetRules(max_file=1 << 20)
        with self.assertRaises(OSError) as e:
            self.export({d: src}, chunk=4 << 20, rules=rules)
        self.assertEqual(e.exception.errno, errno.EFBIG)
        self.assertFalse(os.path.exists(os.path.join(self.target(), 'show')))
        shutil.rmtree(os.path.join(self.target(), 'show.partial'))
        self.export({d: src}, chunk=1 << 20, rules=A.TargetRules(max_file=1 << 20))
        self.assertEqual(A.verify(os.path.join(self.target(), 'show')), [])

    def test_case_insensitive_and_reserved_names_cannot_collide_because_names_are_lowercase_hex_and_indexes(self):
        d, src = self.fixture()
        self.export({d: src}, rules=A.TargetRules(case_insensitive=True, max_name=255))
        names = [n for _, _, fs in os.walk(os.path.join(self.target(), 'show', 'assets')) for n in fs]
        self.assertTrue(all(n == n.lower() and not n.endswith(('.', ' ')) for n in names))

    def test_an_interruption_at_any_boundary_never_creates_a_valid_archive_and_never_touches_the_sources(self):
        d, src = self.fixture()
        before = rd(src)
        for boundary in ('chunk_written', 'asset_done', 'manifest_written', 'complete_written'):
            def crash(n, b=boundary):
                if n == b:
                    raise KeyboardInterrupt(b)
            t = self.target()
            shutil.rmtree(t)
            with self.assertRaises(KeyboardInterrupt):
                self.export({d: src}, fault=crash)
            self.assertFalse(os.path.exists(os.path.join(t, 'show')), boundary)           # never reported as valid
            self.assertTrue(os.path.isdir(os.path.join(t, 'show.partial')), boundary)   # visibly incomplete
            self.assertEqual(rd(src), before)

    def test_target_full_and_target_removed_mid_export_fail_cleanly(self):
        d, src = self.fixture(3 << 20)
        with self.assertRaises(OSError) as e:
            self.export({d: src}, rules=A.TargetRules(free=2 << 20))
        self.assertEqual(e.exception.errno, errno.ENOSPC)
        shutil.rmtree(self.target())
        calls = []

        def removed(n):
            calls.append(n)
            if len(calls) == 2:
                raise OSError(errno.ENODEV, 'target removed')
        with self.assertRaises(OSError):
            self.export({d: src}, fault=removed)
        self.assertFalse(os.path.exists(os.path.join(self.target(), 'show')))

    def test_the_export_makes_no_local_temporary_copy(self):
        d, src = self.fixture(3 << 20)
        local = set()
        for root in (os.path.dirname(src), tempfile.gettempdir()):
            local |= {os.path.join(dp, f) for dp, _, fs in os.walk(root) if not dp.startswith(self.target()) for f in fs
                      if not dp.startswith(os.path.join(tempfile.gettempdir(), 'cue-i1x-')) or dp.startswith(os.path.dirname(src))}
        self.export({d: src})
        after = set()
        for root in (os.path.dirname(src), tempfile.gettempdir()):
            after |= {os.path.join(dp, f) for dp, _, fs in os.walk(root) if not dp.startswith(self.target()) for f in fs
                      if not dp.startswith(os.path.join(tempfile.gettempdir(), 'cue-i1x-')) or dp.startswith(os.path.dirname(src))}
        self.assertEqual(local, after)

    def test_a_corrupt_source_is_refused_before_the_archive_can_be_completed(self):
        d, src = self.fixture()
        with open(src, 'r+b') as f:
            f.write(b'Z')                                       # the local asset no longer matches its identity
        with self.assertRaises(A.ArchiveError) as e:
            self.export({d: src})
        self.assertEqual(e.exception.code, 'SOURCE_CORRUPT')
        self.assertFalse(os.path.exists(os.path.join(self.target(), 'show')))


class I17AdversarialArchiveTests(Tmp):
    def setUp(self):
        super().setUp()
        src = os.path.join(self.tmp, 'a.wav')
        self.d = A.make_asset(src, b'abcdefgh' * 300000)
        self.usb = os.path.join(self.tmp, 'usb')
        os.mkdir(self.usb)
        A.export(self.usb, 'ok', A.STRUCTURE, {self.d: src}, 'performance', chunk=1 << 20)
        self.root = os.path.join(self.usb, 'ok')
        self.chunk = os.path.join(self.root, 'assets', self.d[:2], A.chunk_name(self.d, 0))

    def copy(self, name='bad'):
        dst = os.path.join(self.usb, name)
        shutil.copytree(self.root, dst)
        return dst

    def manifest(self, root, edit):
        p = os.path.join(root, 'manifest.json')
        m = json.loads(rd(p))
        edit(m)
        wr(p, json.dumps(m, sort_keys=True, separators=(',', ':')), 'w')

    def test_the_good_archive_verifies(self):
        self.assertEqual(A.verify(self.root), [])

    def test_damage_is_detected_and_named(self):
        r = self.copy('trunc')
        c = os.path.join(r, 'assets', self.d[:2], A.chunk_name(self.d, 0))
        os.truncate(c, 100)
        self.assertIn('CHUNK_SIZE', A.verify(r))
        r = self.copy('flip')
        c = os.path.join(r, 'assets', self.d[:2], A.chunk_name(self.d, 0))
        with open(c, 'r+b') as f:
            f.write(b'Q')
        self.assertIn('CHUNK_DIGEST', A.verify(r))
        r = self.copy('missing')
        os.unlink(os.path.join(r, 'assets', self.d[:2], A.chunk_name(self.d, 0)))
        self.assertIn('CHUNK_MISSING', A.verify(r))
        r = self.copy('nomarker')
        os.unlink(os.path.join(r, 'COMPLETE'))
        self.assertEqual(A.verify(r), ['INCOMPLETE'])
        r = self.copy('tampered')
        self.manifest(r, lambda m: m['structure'].update(extra=1))
        self.assertEqual(A.verify(r), ['MARKER_MISMATCH'])

    def test_unsafe_entries_are_refused_and_nothing_outside_the_archive_is_read(self):
        r = self.copy('link')
        os.symlink('/etc/passwd', os.path.join(r, 'assets', 'evil'))
        self.assertIn('UNSAFE_ENTRY', A.verify(r))
        r = self.copy('fifo')
        os.mkfifo(os.path.join(r, 'assets', 'pipe'))
        self.assertIn('UNSAFE_ENTRY', A.verify(r))
        r = self.copy('extra')
        wr(os.path.join(r, 'extra.txt'), 'x', 'w')
        self.assertIn('UNEXPECTED_ENTRY', A.verify(r))
        link = os.path.join(self.usb, 'rootlink')
        os.symlink(self.root, link)
        self.assertEqual(A.verify(link), ['UNSAFE_ENTRY'])

    def test_traversal_and_hostile_manifest_names_are_data_not_paths(self):
        for evil in ('../../etc/passwd', '/abs/path', 'a' * 64 + '/../x', 'A' * 64, '..'):
            r = self.copy('evil')
            self.manifest(r, lambda m, e=evil: m['assets'].update({e: m['assets'][self.d]}))
            wr(os.path.join(r, 'COMPLETE'), A.sha(rd(os.path.join(r, 'manifest.json'))), 'w')
            self.assertEqual(A.verify(r), ['MANIFEST_INVALID'], evil)
            shutil.rmtree(r)

    def test_newer_and_malformed_manifests_are_refused_with_a_stable_code(self):
        r = self.copy('new')
        self.manifest(r, lambda m: m.update(format=2))
        self.assertEqual(A.verify(r), ['UNSUPPORTED_VERSION'])
        shutil.rmtree(r)
        r = self.copy('junk')
        wr(os.path.join(r, 'manifest.json'), '{not json', 'w')
        self.assertEqual(A.verify(r), ['MANIFEST_INVALID'])
        shutil.rmtree(r)
        r = self.copy('huge')
        wr(os.path.join(r, 'manifest.json'), ' ' * (A.MAX_MANIFEST + 1), 'w')
        self.assertEqual(A.verify(r), ['MANIFEST_TOO_LARGE'])

    def test_restore_rejects_a_damaged_archive_before_writing_anything(self):
        r = self.copy('bad')
        os.unlink(os.path.join(r, 'assets', self.d[:2], A.chunk_name(self.d, 0)))
        lib = os.path.join(self.tmp, 'lib')
        os.mkdir(lib)
        with self.assertRaises(A.ArchiveError):
            A.restore(r, lib)
        self.assertEqual(os.listdir(lib), [])

    def test_restore_is_non_overwriting_deduplicating_and_keeps_a_newer_local_revision(self):
        lib = os.path.join(self.tmp, 'lib')
        os.mkdir(lib)
        songs = A.restore(self.root, lib, existing={'song1': 5})            # the local song is newer (5 > 3)
        self.assertEqual(list(songs), ['song1-restored'])
        A.restore(self.root, lib)                                           # a second restore adds no duplicate bytes
        self.assertEqual(os.listdir(os.path.join(lib, 'objects')), [self.d])
        self.assertEqual([n for n in os.listdir(lib) if n.startswith('.stage')], [])

    def test_a_missing_dependency_is_reported(self):
        m, _ = A.read_manifest(self.root)
        self.assertEqual(A.closure_missing(m, [self.d, 'f' * 64]), ['f' * 64])


if __name__ == '__main__':
    unittest.main()
