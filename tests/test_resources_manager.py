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


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.cat = catalogue(package('fx.one'), package('fx.two', ('c',), route='operator_assisted_checkout'))
        self.mgr = M.Manager(self.cat, M.Store(os.path.join(self.tmp, 'state.json')), ceiling=P.SOUND_RESOURCE_CEILING_BYTES, reserve=10 * GiB, supported_adapters=('fx-engine',))

    def make_available(self, pid='fx.one'):
        self.mgr.record_installed(pid, version='1', installed_bytes=GiB, archive_sha256='a' * 64, content_sha256='b' * 64, ctx=MGMT)
        self.mgr.record_licence(pid, 'permitted', 'reviewed the exact edition', MGMT)
        st = self.mgr.store.load()
        packages = {**st.packages, pid: M.PackageState(**{**vars(st.package(pid)), 'adapter': 'fx-engine'})}
        self.mgr.store.save(M.State(st.revision + 1, packages, st.sources))
        for s in self.cat.sources_of(pid):
            self.mgr.record_qualification(s['source_id'], 'qualified', MGMT)


class CeilingTests(unittest.TestCase):
    def test_the_ceiling_is_exactly_fifty_gibibytes_and_distinct_from_the_reserve(self):
        self.assertEqual(P.SOUND_RESOURCE_CEILING_BYTES, 53_687_091_200)
        self.assertEqual(P.Policy.build(10 * GiB).categories['instruments'].ceiling, 53_687_091_200)
        self.assertEqual(P.Policy.build(10 * GiB).reserve_bytes, 10 * GiB)              # the creative reserve is a different, unchanged number


class EffectiveAvailabilityTests(Base):
    def test_nothing_is_available_until_every_gate_is_satisfied_and_each_reason_is_specific(self):
        sid = 'fx.one.a'
        self.assertEqual(self.mgr.detail(sid, MGMT)['unavailable_reasons'], [M.NOT_INSTALLED, M.INTEGRITY_NOT_VERIFIED, M.LICENCE_NOT_PERMITTED, M.NOT_QUALIFIED, M.NO_SUPPORTED_ENGINE])
        self.mgr.record_installed('fx.one', version='1', installed_bytes=GiB, archive_sha256='a' * 64, content_sha256='b' * 64, ctx=MGMT)
        self.assertNotIn(M.NOT_INSTALLED, self.mgr.detail(sid, MGMT)['unavailable_reasons'])       # installed is not available
        self.assertFalse(self.mgr.detail(sid, MGMT)['effective_available'])

    def test_all_gates_make_it_available_and_there_is_no_force_flag(self):
        self.make_available()
        self.assertTrue(self.mgr.detail('fx.one.a', MGMT)['effective_available'])
        with self.assertRaises(TypeError):
            M.effective(self.cat, self.mgr.store.load(), 'fx.one.a', force=True)               # derived, never editable
        self.assertFalse(hasattr(M.SourceState(), 'effective_available'))

    def test_no_engine_selected_means_nothing_is_effective_on_engine_grounds(self):
        self.make_available()
        m = M.Manager(self.cat, self.mgr.store, ceiling=1, reserve=0)                         # no supported adapter exists
        self.assertEqual(m.detail('fx.one.a', MGMT)['unavailable_reasons'], [M.NO_SUPPORTED_ENGINE])

    def test_unavailable_storage_blocks_everything_without_a_fallback(self):
        self.make_available()
        ctx = M.Context('MANAGEMENT', idle=True, creative_storage_ok=False)
        self.assertEqual(self.mgr.detail('fx.one.a', ctx)['unavailable_reasons'], [M.CREATIVE_STORAGE_UNAVAILABLE])


class EnablementTests(Base):
    def test_disabling_is_reversible_persistent_and_leaves_everything_else_alone(self):
        self.make_available()
        before = self.mgr.store.load()
        self.mgr.set_source_enabled('fx.one.a', False, MGMT)
        d = self.mgr.detail('fx.one.a', MGMT)
        self.assertEqual((d['effective_available'], d['unavailable_reasons']), (False, [M.DISABLED_BY_OPERATOR]))
        again = M.Manager(self.cat, M.Store(self.mgr.store.path), ceiling=1, reserve=0, supported_adapters=('fx-engine',))   # "after a restart"
        self.assertEqual(again.detail('fx.one.a', MGMT)['state']['operator_enabled'], False)
        self.assertEqual(again.store.load().package('fx.one'), before.package('fx.one'))        # files, integrity, licence: untouched
        self.mgr.set_source_enabled('fx.one.a', True, MGMT)
        self.assertTrue(self.mgr.detail('fx.one.a', MGMT)['effective_available'])

    def test_a_group_toggle_never_overwrites_a_childs_own_choice(self):
        self.make_available()
        self.mgr.set_source_enabled('fx.one.a', False, MGMT)
        self.mgr.set_package_enabled('fx.one', False, MGMT)
        self.assertEqual(self.mgr.detail('fx.one.b', MGMT)['unavailable_reasons'], [M.PACKAGE_DISABLED])
        self.mgr.set_package_enabled('fx.one', True, MGMT)
        self.assertTrue(self.mgr.detail('fx.one.b', MGMT)['effective_available'])
        self.assertEqual(self.mgr.detail('fx.one.a', MGMT)['unavailable_reasons'], [M.DISABLED_BY_OPERATOR])   # restored, not overridden

    def test_changes_need_management_mode_and_an_idle_appliance_and_a_current_revision(self):
        for ctx, code in ((M.Context('PERFORMANCE', idle=True), M.NOT_MANAGEMENT), (M.Context('CREATIVE', idle=True), M.NOT_MANAGEMENT),
                          (M.Context('MANAGEMENT', idle=False), M.NOT_IDLE), (M.Context('MANAGEMENT', idle=True, playing=True), M.NOT_IDLE)):
            with self.assertRaises(M.ResourceError) as e:
                self.mgr.set_source_enabled('fx.one.a', False, ctx)
            self.assertEqual(e.exception.code, code)
        self.assertEqual(self.mgr.store.load().revision, 0)                                 # nothing changed
        self.mgr.set_source_enabled('fx.one.a', False, MGMT, expected_revision=0)
        with self.assertRaises(M.ResourceError) as e:
            self.mgr.set_source_enabled('fx.one.b', False, MGMT, expected_revision=0)
        self.assertEqual(e.exception.code, M.STALE_REVISION)

    def test_unknown_ids_are_refused_and_the_state_survives_a_corrupt_file_unreset(self):
        with self.assertRaises(M.ResourceError):
            self.mgr.set_source_enabled('nope', True, MGMT)
        self.mgr.set_source_enabled('fx.one.a', False, MGMT)
        with open(self.mgr.store.path, 'w') as f:
            f.write('{broken')
        with self.assertRaises(M.ResourceError) as e:
            self.mgr.overview(MGMT)
        self.assertEqual(e.exception.code, M.STATE_UNREADABLE)
        self.assertEqual(open(self.mgr.store.path).read(), '{broken')                    # never silently reset


class ListingAndOverviewTests(Base):
    def test_lists_meaning_first_hides_unavailable_by_default_and_searches_original_names(self):
        self.make_available()
        rows = self.mgr.list_sources(MGMT)
        self.assertEqual([r['label'] for r in rows], ['Soft a drone', 'Soft b drone'])
        self.assertEqual(len(self.mgr.list_sources(MGMT, available_only=False)), 3)
        un = [r for r in self.mgr.list_sources(MGMT, available_only=False) if not r['available']]
        self.assertEqual((un[0]['source_id'], un[0]['reasons'][0]), ('fx.two.c', M.NOT_INSTALLED))
        self.assertEqual([r['source_id'] for r in self.mgr.list_sources(MGMT, text='  '.strip() or 'a', available_only=False)][:1], ['fx.one.a'])
        self.assertEqual([r['source_id'] for r in self.mgr.list_sources(MGMT, text='C', available_only=False, family='organic_drone')][:1], ['fx.one.a'])

    def test_overview_reports_footprint_ceiling_free_reserve_and_reasons(self):
        self.make_available()
        o = self.mgr.overview(MGMT, free_bytes=100 * GiB)
        self.assertEqual((o['footprint_bytes'], o['ceiling_bytes'], o['creative_reserve_bytes'], o['creative_free_bytes']), (GiB, 53_687_091_200, 10 * GiB, 100 * GiB))
        self.assertEqual((o['sources'], o['available_sources'], o['unavailable_sources'], o['installed_packages']), (3, 2, 1, 1))
        self.assertEqual(o['unavailable_reasons'][M.NOT_INSTALLED], 1)


class ProvisioningPlanTests(Base):
    def test_a_plan_counts_archive_and_expansion_reports_conflicts_and_never_raises_the_ceiling(self):
        m = {'fx.one': {'archive': 20 * GiB, 'expanded': 30 * GiB}, 'fx.two': {'archive': 15 * GiB, 'expanded': 25 * GiB}}
        r = self.mgr.plan_provisioning(['fx.one', 'fx.two'], MGMT, measured=m, free_bytes=200 * GiB)
        self.assertEqual((r['added_bytes'], r['peak_bytes'], r['fits'], r['ceiling_changed']), (55 * GiB, 75 * GiB, False, False))
        self.assertEqual([c['kind'] for c in r['conflicts']], ['ceiling'])
        self.assertEqual(r['conflicts'][0]['over_by_bytes'], 5 * GiB)
        self.assertEqual(r['operator_assisted'], ['fx.two'])                                # a human step is never claimed unattended

    def test_unknown_sizes_are_never_asserted_to_fit(self):
        r = self.mgr.plan_provisioning(['fx.one'], MGMT, measured={}, free_bytes=500 * GiB)
        self.assertEqual((r['fits'], r['fit_asserted'], r['size_unknown']), (False, False, ['fx.one']))

    def test_the_creative_reserve_and_free_space_bound_the_plan(self):
        r = self.mgr.plan_provisioning(['fx.one'], MGMT, measured={'fx.one': {'archive': 5 * GiB, 'expanded': 8 * GiB}}, free_bytes=20 * GiB)
        self.assertEqual([c['kind'] for c in r['conflicts']], ['creative_free_space'])
        self.assertEqual(r['conflicts'][0]['short_by_bytes'], 3 * GiB)
        ok = self.mgr.plan_provisioning(['fx.one'], MGMT, measured={'fx.one': {'archive': 5 * GiB, 'expanded': 8 * GiB}}, free_bytes=30 * GiB)
        self.assertTrue(ok['fits'])

    def test_lowering_the_ceiling_below_use_needs_an_operator_and_evicts_nothing(self):
        self.make_available()
        r = self.mgr.reduce_ceiling(GiB // 2)
        self.assertEqual((r['needs_operator_resolution'], r['over_by_bytes'], r['evicts_anything']), (True, GiB // 2, False))
        self.assertEqual(self.mgr.store.load().package('fx.one').acquisition, 'installed')

    def test_uninstall_previews_impact_needs_confirmation_and_keeps_enablement_choices(self):
        self.make_available()
        self.mgr.set_source_enabled('fx.one.a', False, MGMT)
        pv = self.mgr.uninstall_preview('fx.one', MGMT, dependents=('draft-2', 'draft-1'))
        self.assertEqual((pv['reclaims_bytes'], pv['editable_dependents'], pv['approved_audio_affected'], pv['published_builds_affected']), (GiB, ['draft-1', 'draft-2'], False, False))
        removed = []
        with self.assertRaises(M.ResourceError) as e:
            self.mgr.uninstall('fx.one', MGMT, confirmed=False, expected_revision=pv['revision'], remover=removed.append)
        self.assertEqual((e.exception.code, removed), (M.CONFIRMATION_REQUIRED, []))
        self.mgr.uninstall('fx.one', MGMT, confirmed=True, expected_revision=pv['revision'], remover=removed.append)
        self.assertEqual(removed, ['fx.one'])
        self.assertEqual((self.mgr.store.load().package('fx.one').installed_bytes, self.mgr.store.load().source('fx.one.a').enabled), (0, False))

    def test_a_failed_removal_leaves_the_state_unchanged(self):
        self.make_available()
        rev = self.mgr.store.load().revision

        def boom(_):
            raise OSError('disk')
        with self.assertRaises(OSError):
            self.mgr.uninstall('fx.one', MGMT, confirmed=True, expected_revision=rev, remover=boom)
        self.assertEqual(self.mgr.store.load().revision, rev)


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

    def test_the_state_document_is_plain_json_on_the_creative_filesystem_only(self):
        with tempfile.TemporaryDirectory() as d:
            s = M.Store(os.path.join(d, 'r.json'))
            s.save(M.State(1, {'p': M.PackageState()}, {'s': M.SourceState()}))
            self.assertEqual(json.load(open(s.path))['schema'], 1)


if __name__ == '__main__':
    unittest.main()
