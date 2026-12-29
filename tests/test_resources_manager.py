"""Creative sound-resource lifecycle, management and secure install (ADR 0045). Synthetic fixtures only: no third-party payload exists in the repository
or in CI, and nothing here fetches, plays or renders anything."""
import ast
import json
import os
import shutil
import tempfile
import unittest
import zipfile

from cue.resources import catalogue as C
from cue.resources import install as I
from cue.resources import manager as M
from cue.storage import policy as P

GiB = 1 << 30
MGMT = M.Context('MANAGEMENT', idle=True)


def source(pid, n, **kw):
    d = {'source_id': f'{pid}.{n}', 'display_name': f'Soft {n} drone', 'summary': 'A quiet sustained bed.', 'upstream_names': [n.title()], 'family': 'organic_drone',
         'tonal': 'tonal', 'character': ['dark'], 'roles': ['harmonic_bed'], 'recommended_use': 'unknown', 'avoid_when': 'unknown', 'registers': 'unknown',
         'density': 'unknown', 'capabilities': {k: 'unknown' for k in C.CAPABILITY_FIELDS}, 'defaults': None}
    d.update(kw)
    return d


def package(pid, names=('a', 'b'), route='official_direct_archive', **kw):
    direct = route in C.DIRECT_ROUTES
    d = {'package_id': pid, 'section': '5.1', 'display_name': f'Pack {pid}', 'summary': 'fixture', 'publisher': 'Fixture Publisher', 'upstream_names': [pid],
         'resource_kind': 'sfz', 'engine': {'candidates': ['sfizz'], 'selected': None, 'note': 'investigation candidate only'},
         'acquisition': {'route': route, 'unattended': direct, 'official_page': 'https://example.invalid/p', 'artifact_url': 'https://example.invalid/p.zip' if direct else None,
                         'version': '1', 'expected_digest': None, 'instructions': 'fixture steps'},
         'licence': {'claimed': 'CC0-1.0', 'evidence_url': None, 'attribution': None, 'verified_for_exact_artifact': False, 'notes': 'fixture',
                     **{k: 'unverified' for k in C.LICENCE_FACTS}},
         'install': {'archive_type': 'zip', 'expected_bytes': None, 'notes': 'fixture'}, 'sources': [source(pid, n) for n in names]}
    d.update(kw)
    return d


def catalogue(*packages):
    doc = {'packages': list(packages), 'engines': [], 'profiles': [], 'completeness': [], 'qualification_tasks': []}
    problems = C.validate(doc)
    if problems:
        raise AssertionError(problems)
    pk = {p['package_id']: p for p in packages}
    return C.Catalogue(pk, {s['source_id']: {**s, 'package_id': p['package_id']} for p in packages for s in p['sources']}, {}, {}, (), ())


def make_zip(path, members, *, symlink=None, mode=None):
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
        for name, data in members.items():
            z.writestr(name, data)
        if symlink:
            zi = zipfile.ZipInfo(symlink[0])
            zi.create_system = 3
            zi.external_attr = (0o120777 << 16)
            z.writestr(zi, symlink[1])
        if mode:
            for name, m in mode.items():
                z.getinfo(name).external_attr = m << 16


class SecureInstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.zip = os.path.join(self.tmp, 'a.zip')

    def codes(self, **kw):
        return {f.code for f in I.inspect_zip(self.zip, max_expanded=kw.pop('max_expanded', 1 << 20), **kw).findings}

    def test_a_clean_archive_installs_atomically_and_records_identity(self):
        make_zip(self.zip, {'Lib/a.sfz': '<region> sample=s/a.wav', 'Lib/s/a.wav': b'RIFF' + bytes(100), 'Lib/LICENSE.txt': 'CC0'})
        dest = os.path.join(self.tmp, 'inst', 'fx.one', '1')
        rep = I.install_zip(self.zip, dest, max_expanded=1 << 20)
        self.assertTrue(rep.ok)
        self.assertEqual(sorted(os.listdir(os.path.join(dest, 'Lib'))), ['LICENSE.txt', 'a.sfz', 's'])
        digest, total = I.tree_digest(dest)
        self.assertEqual((len(digest), total), (64, rep.expanded))
        self.assertEqual([n for n in os.listdir(os.path.dirname(dest)) if n.startswith('.staging')], [])
        with self.assertRaises(I.InstallError):                                          # a new version never replaces in place
            I.install_zip(self.zip, dest, max_expanded=1 << 20)

    def test_html_error_pages_and_unsupported_or_corrupt_archives_are_refused_honestly(self):
        open(self.zip, 'wb').write(b'<!DOCTYPE html><html><body>Please log in</body></html>')
        self.assertEqual(self.codes(), {I.HTML_NOT_ARCHIVE})
        open(self.zip, 'wb').write(b'Rar!\x1a\x07\x00' + bytes(50))
        self.assertEqual(self.codes(), {I.UNSUPPORTED_ARCHIVE})
        open(self.zip, 'wb').write(b'PK\x03\x04garbage')
        self.assertEqual(self.codes(), {I.NOT_AN_ARCHIVE})

    def test_unsafe_members_are_all_refused_and_nothing_is_extracted(self):
        make_zip(self.zip, {'../evil.wav': b'x', '/abs.wav': b'x', 'a\\b.wav': b'x', 'ok/./x.wav': b'x'}, symlink=('lnk', '/etc/passwd'))
        self.assertEqual(self.codes(), {I.UNSAFE_PATH, I.LINK_MEMBER})
        dest = os.path.join(self.tmp, 'out')
        with self.assertRaises(I.InstallError):
            I.install_zip(self.zip, dest, max_expanded=1 << 20)
        self.assertEqual((os.path.exists(dest), os.listdir(self.tmp)), (False, ['a.zip']))

    def test_collisions_executables_and_missing_samples_fail_closed(self):
        make_zip(self.zip, {'A.wav': b'1', 'a.wav': b'2', 'inst/setup.exe': b'MZ', 'inst/run.sh': b'#!/bin/sh', 'x/a.sfz': '<region> sample=gone.wav'})
        self.assertEqual(self.codes(), {I.NAME_COLLISION, I.EXECUTABLE_CONTENT, I.MISSING_REFERENCE})
        make_zip(self.zip, {'é.wav': b'1', 'é.wav': b'2'})
        self.assertEqual(self.codes(), {I.NAME_COLLISION})

    def test_bombs_budgets_digests_and_sizes_are_bounded(self):
        make_zip(self.zip, {'zeros.wav': bytes(5_000_000)})
        self.assertIn(I.ARCHIVE_BOMB, self.codes(max_expanded=10_000_000))
        self.assertIn(I.EXPANSION_EXCEEDS_BUDGET, self.codes(max_expanded=1_000_000))
        make_zip(self.zip, {'a.wav': b'abc'})
        self.assertEqual(self.codes(expected_sha256='0' * 64, expected_size=1), {I.DIGEST_MISMATCH, I.SIZE_MISMATCH})
        ok = I.inspect_zip(self.zip, max_expanded=1 << 20)
        self.assertEqual(self.codes(expected_sha256=ok.archive_sha256), set())

    def test_nothing_in_the_archive_is_ever_run(self):
        marker = os.path.join(self.tmp, 'ran')
        make_zip(self.zip, {'a.wav': b'x', 'readme.txt': f'touch {marker}'}, mode={'a.wav': 0o644})
        I.install_zip(self.zip, os.path.join(self.tmp, 'd'), max_expanded=1 << 20)
        self.assertFalse(os.path.exists(marker))


class IndependenceTests(unittest.TestCase):
    """CR-08: approved playback needs no resource, sampler, network or creative disk: no playback-path module imports the resource package."""

    def test_no_performance_path_module_imports_the_resource_package(self):
        root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'cue')
        offenders = []
        for base, _, names in os.walk(root):
            if os.path.relpath(base, root).split(os.sep)[0] == 'resources':
                continue
            for n in names:
                if not n.endswith('.py'):
                    continue
                tree = ast.parse(open(os.path.join(base, n), encoding='utf-8').read())
                for node in ast.walk(tree):
                    mods = [node.module or ''] if isinstance(node, ast.ImportFrom) else [a.name for a in node.names] if isinstance(node, ast.Import) else []
                    if any(m.split('.')[-1] == 'resources' or m.startswith('cue.resources') or '.resources.' in m for m in mods) or \
                            (isinstance(node, ast.ImportFrom) and any(a.name == 'resources' for a in node.names)):
                        offenders.append(os.path.join(base, n))
        self.assertEqual(offenders, [])

    def test_the_resource_package_has_no_network_or_process_capability(self):
        root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'cue', 'resources')
        banned = {'socket', 'urllib', 'http', 'requests', 'subprocess', 'ssl', 'ftplib', 'asyncio', 'multiprocessing'}
        for n in os.listdir(root):
            if n.endswith('.py'):
                for node in ast.walk(ast.parse(open(os.path.join(root, n), encoding='utf-8').read())):
                    for m in ([node.module or ''] if isinstance(node, ast.ImportFrom) else [a.name for a in node.names] if isinstance(node, ast.Import) else []):
                        self.assertNotIn(m.split('.')[0], banned, n)


if __name__ == '__main__':
    unittest.main()
