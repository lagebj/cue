"""V4.3 untrusted archive input: every external archive is hostile until proven otherwise. Each case is mutated from a
real exported archive and must be refused BEFORE anything is staged, with a stable code, and without ever reading or
writing outside the archive. Real files; simulated media (A42, A46 NOT RUN)."""
import copy
import hashlib
import json
import os
import shutil
import unittest

from cue.archive import reader as R
from cue.archive import schema as A
from cue.archive.schema import ArchiveError
from tests.archiverig import Rig, audio_library, make_source
from tests.storerig import audio


def rewrite_manifest(rig, mutate, name='CUE_test', fix_marker=True):
    p = rig.path(name, 'manifest.json')
    doc = json.load(open(p))
    mutate(doc)
    data = json.dumps(doc, sort_keys=True, separators=(',', ':')).encode()
    open(p, 'wb').write(data)
    if fix_marker:
        open(rig.path(name, 'COMPLETE'), 'wb').write(json.dumps({'format': 1, 'manifest_sha256': hashlib.sha256(data).hexdigest(),
                                                                 'manifest_bytes': len(data)}).encode())


class AdversarialTests(unittest.TestCase):
    def setUp(self):
        self.r = Rig()
        self.addCleanup(self.r.cleanup)
        lib, self.data = audio_library(2)
        self.r.export(make_source(lib, self.data), chunk_size=1000)
        self.name = 'CUE_test'

    def refused(self, code, full=True):
        with self.assertRaises(ArchiveError) as cm:
            R.open_archive(self.r.media, self.name, full=full)
        self.assertEqual(cm.exception.code, code, cm.exception)
        return cm.exception

    def a_chunk(self):
        d = sorted(self.data)[0]
        return d, self.r.path(self.name, 'assets', d[:2], f'{d}.00000')

    def test_the_pristine_archive_is_accepted(self):
        self.assertTrue(R.open_archive(self.r.media, self.name).manifest.closure)

    def test_a_missing_completion_marker_is_an_incomplete_archive(self):
        os.unlink(self.r.path(self.name, 'COMPLETE'))
        self.refused(A.INCOMPLETE)

    def test_a_partial_directory_is_never_an_archive(self):
        os.rename(self.r.path(self.name), self.r.path(self.name + '.partial'))
        self.refused(A.INCOMPLETE)

    def test_a_tampered_manifest_does_not_match_the_marker(self):
        p = self.r.path(self.name, 'manifest.json')
        open(p, 'ab').write(b' ')
        self.refused(A.MANIFEST_MISMATCH)

    def test_a_truncated_chunk_is_corrupt(self):
        _, f = self.a_chunk()
        os.truncate(f, 10)
        self.refused(A.CHUNK_CORRUPT)

    def test_a_flipped_bit_is_corrupt_with_the_right_size(self):
        _, f = self.a_chunk()
        b = bytearray(open(f, 'rb').read())
        b[3] ^= 1
        open(f, 'wb').write(bytes(b))
        self.refused(A.CHUNK_CORRUPT)

    def test_a_missing_chunk_is_refused(self):
        _, f = self.a_chunk()
        os.unlink(f)
        self.refused(A.CHUNK_MISSING)

    def test_an_unexpected_entry_anywhere_is_refused(self):
        for where in ('', 'assets', os.path.join('assets', sorted(self.data)[0][:2])):
            with self.subTest(where=where):
                p = self.r.path(self.name, where, 'surprise.txt')
                open(p, 'w').write('x')
                self.refused(A.UNEXPECTED_ENTRY)
                os.unlink(p)

    def test_a_symbolic_link_is_refused_never_followed(self):
        d, f = self.a_chunk()
        outside = os.path.join(self.r.tmp, 'outside')
        shutil.copy(f, outside)
        os.unlink(f)
        os.symlink(outside, f)
        self.refused(A.UNSAFE_ENTRY)

    def test_a_linked_manifest_a_linked_marker_and_a_linked_assets_directory_are_refused(self):
        for entry in ('manifest.json', 'COMPLETE', 'assets'):
            with self.subTest(entry=entry):
                src = self.r.path(self.name, entry)
                hold = os.path.join(self.r.tmp, 'hold-' + entry)
                os.rename(src, hold)
                os.symlink(hold, src)
                with self.assertRaises(ArchiveError) as cm:
                    R.open_archive(self.r.media, self.name)
                self.assertIn(cm.exception.code, (A.UNSAFE_ENTRY, A.INCOMPLETE, A.NOT_AN_ARCHIVE))
                os.unlink(src)
                os.rename(hold, src)

    def test_a_linked_archive_directory_itself_is_refused(self):
        os.rename(self.r.path(self.name), os.path.join(self.r.tmp, 'real'))
        os.symlink(os.path.join(self.r.tmp, 'real'), self.r.path(self.name))
        self.refused(A.UNSAFE_ENTRY)

    def test_a_fifo_where_a_chunk_belongs_is_refused_without_blocking(self):
        d, f = self.a_chunk()
        os.unlink(f)
        os.mkfifo(f)
        self.refused(A.UNSAFE_ENTRY)

    def test_hostile_and_case_folded_chunk_names_are_unexpected(self):
        d, f = self.a_chunk()
        for evil in (d.upper() + '.00000', '../../escape.00000', d + '.0000', d + '.00000.bak', d[:-1] + '.00000'):
            with self.subTest(name=evil):
                p = os.path.join(os.path.dirname(f), os.path.basename(evil))
                try:
                    open(p, 'w').write('x')
                except OSError:
                    continue
                self.refused(A.UNEXPECTED_ENTRY)
                os.unlink(p)

    def test_a_misplaced_chunk_in_the_wrong_prefix_directory_is_refused(self):
        d, f = self.a_chunk()
        other = '00' if d[:2] != '00' else '01'
        os.mkdir(self.r.path(self.name, 'assets', other))
        shutil.copy(f, self.r.path(self.name, 'assets', other, os.path.basename(f)))
        self.refused(A.UNEXPECTED_ENTRY)

    def test_a_newer_format_is_refused_with_a_stable_code_and_not_read_further(self):
        rewrite_manifest(self.r, lambda d: d.update(format=A.LATEST_FORMAT + 1))     # format 2 is T5's timing format: the first unknown one is 3
        e = self.refused(A.UNSUPPORTED_FORMAT)
        self.assertEqual(e.detail['supported'], A.LATEST_FORMAT)

    def test_a_format_1_manifest_cannot_carry_format_2_keys_and_a_format_2_one_must(self):
        rewrite_manifest(self.r, lambda d: d.update(timing={}))
        self.refused(A.MANIFEST_INVALID)

    def test_a_newer_format_in_the_marker_is_refused_before_the_manifest_is_read(self):
        open(self.r.path(self.name, 'COMPLETE'), 'wb').write(b'{"format":9,"manifest_sha256":"x","manifest_bytes":1}')
        os.unlink(self.r.path(self.name, 'manifest.json'))
        self.refused(A.UNSUPPORTED_FORMAT)

    def test_an_oversized_manifest_is_refused_unread(self):
        with open(self.r.path(self.name, 'manifest.json'), 'wb') as f:
            f.truncate(A.MAX_MANIFEST + 1)
        self.refused(A.MANIFEST_TOO_LARGE)

    def test_malformed_markers_and_manifests_are_refused(self):
        for raw in (b'', b'null', b'[]', b'{"format":1}', b'not json', b'{"format":1,"manifest_sha256":"zz","manifest_bytes":3}'):
            with self.subTest(raw=raw):
                keep = open(self.r.path(self.name, 'COMPLETE'), 'rb').read()
                open(self.r.path(self.name, 'COMPLETE'), 'wb').write(raw)
                with self.assertRaises(ArchiveError) as cm:
                    R.open_archive(self.r.media, self.name)
                self.assertIn(cm.exception.code, (A.MANIFEST_INVALID,))
                open(self.r.path(self.name, 'COMPLETE'), 'wb').write(keep)

    def mutate_refused(self, mutate, code=A.MANIFEST_INVALID):
        keep = open(self.r.path(self.name, 'manifest.json'), 'rb').read()
        marker = open(self.r.path(self.name, 'COMPLETE'), 'rb').read()
        rewrite_manifest(self.r, mutate)
        try:
            with self.assertRaises(ArchiveError) as cm:
                R.open_archive(self.r.media, self.name, full=False)
            self.assertEqual(cm.exception.code, code, cm.exception)
        finally:
            open(self.r.path(self.name, 'manifest.json'), 'wb').write(keep)
            open(self.r.path(self.name, 'COMPLETE'), 'wb').write(marker)

    def test_schema_violations_are_refused_by_the_strict_validator(self):
        d0 = sorted(self.data)[0]

        def m(f):
            return f
        cases = {
            'unknown key': lambda d: d.update(extra=1),
            'missing key': lambda d: d.pop('gains'),
            'wrong kind': lambda d: d.update(kind='other'),
            'bad profile': lambda d: d.update(profile='everything'),
            'bad uuid': lambda d: d['export'].update(id='not-a-uuid'),
            'bad date': lambda d: d['export'].update(created='yesterday'),
            'bad clock': lambda d: d['export'].update(clock='maybe'),
            'string size': lambda d: d['assets'][d0].update(size='3'),
            'negative size': lambda d: d['assets'][d0].update(size=-1),
            'bool size': lambda d: d['assets'][d0].update(size=True),
            'non contiguous index': lambda d: d['assets'][d0]['chunks'][0].update(index=5),
            'oversize chunk': lambda d: d['assets'][d0]['chunks'][0].update(size=(1 << 30) + 1),
            'zero chunk': lambda d: d['assets'][d0]['chunks'][0].update(size=0),
            'bad chunk digest': lambda d: d['assets'][d0]['chunks'][0].update(sha256='Z' * 64),
            'size sum': lambda d: d['assets'][d0].update(size=d['assets'][d0]['size'] + 1),
            'reserved deep': lambda d: d['capabilities']['reserved'].update(x={'a': {'b': {'c': {'d': {'e': {'f': 1}}}}}}),
            'reserved huge text': lambda d: d['capabilities']['reserved'].update(x='y' * 600),
            'creative in performance': lambda d: d.update(creative={'recipes': []}),
            'bad capability name': lambda d: d['capabilities'].update(required=['Bad Name']),
            'unsorted capabilities': lambda d: d['capabilities'].update(required=['legacy_cue', 'a_cap']),
            'receipt mismatch': lambda d: d['receipt'].update(profile='full'),
            'receipt song revision': lambda d: d['receipt']['songs'].update(s1=99),
            'gain for unknown asset': lambda d: d['gains'].update(nope={'state': 'unity'}),
            'no songs': lambda d: d.update(songs=[]),
            'duplicate song': lambda d: d['songs'].append(copy.deepcopy(d['songs'][0])),
            'wrong revision': lambda d: d['songs'][0].update(revision_id='r9'),
            'closure lie': lambda d: d['songs'][0].update(assets=[]),
        }
        for label, mut in cases.items():
            with self.subTest(case=label):
                self.mutate_refused(mut, (A.MANIFEST_INVALID, A.DEPENDENCY_MISSING)[0] if label not in (
                    'closure lie',) else A.DEPENDENCY_MISSING) if label != 'size sum' else self.mutate_refused(mut)

    def test_a_dependency_missing_from_the_asset_table_is_refused(self):
        d0 = sorted(self.data)[0]
        self.mutate_refused(lambda d: d['assets'].pop(d0), A.DEPENDENCY_MISSING)

    def test_an_asset_nothing_needs_is_refused_as_not_in_the_closure(self):
        self.mutate_refused(lambda d: d['assets'].update({'a' * 64: {'size': 0, 'chunks': []}}), A.DEPENDENCY_MISSING)

    def test_aggregate_limits_are_enforced_before_any_chunk_is_trusted(self):
        d0 = sorted(self.data)[0]
        self.mutate_refused(lambda d: d['assets'][d0].update(size=A.MAX_ASSET_BYTES + 1), A.MANIFEST_INVALID)

    def test_an_embedded_setlist_naming_a_song_the_archive_lacks_is_refused(self):
        def mut(d):
            d['library']['setlists'][0]['songs'].append({'song': 'ghost', 'position': 3})
        self.mutate_refused(mut, A.MANIFEST_INVALID)

    def test_the_embedded_library_is_validated_by_the_domain_validator(self):
        def mut(d):
            d['library']['songs'][0]['published'][0]['cues'][0]['layers'][0]['asset'] = 'dangling'
        self.mutate_refused(mut, A.MANIFEST_INVALID)

    def test_a_manifest_naming_a_path_never_uses_it(self):
        d0 = sorted(self.data)[0]

        def mut(d):
            d['library']['assets'][0]['label'] = '../../etc/passwd'
        keep = open(self.r.path(self.name, 'manifest.json'), 'rb').read()
        rewrite_manifest(self.r, mut)
        v = R.open_archive(self.r.media, self.name)                    # a label is only text: it never becomes a path
        self.assertTrue(v.manifest.closure)
        self.assertFalse(os.path.exists('/etc/passwd.00000'))

    def test_a_stream_detects_corruption_introduced_after_validation(self):
        v = R.open_archive(self.r.media, self.name)
        d, f = self.a_chunk()
        b = bytearray(open(f, 'rb').read())
        b[0] ^= 1
        open(f, 'wb').write(bytes(b))
        s = v.asset_source(d)
        with self.assertRaises(ArchiveError) as cm:
            while s.read(500):
                pass
        self.assertEqual(cm.exception.code, A.CHUNK_CORRUPT)

    def test_the_stream_stops_when_the_media_identity_guard_fails(self):
        v = R.open_archive(self.r.media, self.name)
        d, _ = self.a_chunk()
        state = {'ok': True}

        def guard():
            if not state['ok']:
                raise ArchiveError(A.MEDIA_CHANGED, 'replaced')
        s = v.asset_source(d, guard=guard)
        s.read(100)
        state['ok'] = False
        with self.assertRaises(ArchiveError) as cm:
            while s.read(400):
                pass
        self.assertEqual(cm.exception.code, A.MEDIA_CHANGED)

    def test_listing_never_trusts_or_follows_a_hostile_directory(self):
        os.mkdir(self.r.path('CUE_evil'))
        open(self.r.path('CUE_evil', 'manifest.json'), 'w').write('{}')
        os.symlink('/etc', self.r.path('CUE_link'))
        out = R.list_archives(self.r.media)['archives']
        states = {a['name']: a['state'] for a in out}
        self.assertEqual(states['CUE_test'], 'complete')
        self.assertNotIn('CUE_link', states)
        self.assertEqual(states['CUE_evil'], 'incomplete')


if __name__ == '__main__':
    unittest.main()
