"""Deployment artefacts of the optional display adapter: unit, udev rule, installer and remover (static checks plus
systemd-analyze / udevadm where available). Nothing here installs or starts anything."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
D = os.path.join(ROOT, 'deployment', 'display')
UNIT = os.path.join(D, 'cue-display.service')
LAUNCHER = os.path.join(D, 'cue-display')
ENV = dict(os.environ, PYTHONPATH=ROOT)


def code(text):
    """Shell text without comment lines, trailing comments and echo lines."""
    return '\n'.join(re.sub(r'\s#.*$', '', l) for l in text.splitlines() if not l.lstrip().startswith(('#', 'echo')))


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


class Unit(unittest.TestCase):
    def setUp(self):
        self.text = read(UNIT)
        self.exec = {k: v for k, v in re.findall(r'(?m)^([A-Za-z]+)=(.*)$', self.text)}

    def test_it_runs_the_isolated_tree_under_python_isolated_mode_not_opt_cue(self):
        self.assertEqual(self.exec['ExecStart'], '@PREFIX@/cue-display --config @CONFIG@')
        self.assertNotIn('PYTHONPATH', self.text)
        self.assertNotIn('/opt/cue/', self.text.replace('/opt/cue-display', ''))

    def test_it_is_optional_and_independent_of_the_core_service(self):
        for forbidden in ('cue.service', 'Requires=', 'BindsTo=', 'PartOf=', 'Wants='):
            body = '\n'.join(l for l in self.text.splitlines() if not l.startswith('#'))
            self.assertNotIn(forbidden, body, forbidden)
        self.assertIn('cue-display.service', read(os.path.join(D, 'remove-display.sh')))

    def test_it_runs_as_its_own_unprivileged_account(self):
        self.assertEqual(self.exec['User'], 'cue-display')
        self.assertNotIn('SupplementaryGroups', self.exec)
        self.assertEqual(self.exec['NoNewPrivileges'], 'yes')
        self.assertEqual(self.exec.get('CapabilityBoundingSet', ''), '')

    def test_resources_and_logging_are_bounded(self):
        for key in ('MemoryMax', 'TasksMax', 'CPUQuota', 'LimitNOFILE', 'LogRateLimitBurst', 'LogRateLimitIntervalSec'):
            self.assertIn(key, self.exec)
        self.assertEqual(self.exec['Restart'], 'on-failure')
        self.assertIn('StartLimitBurst=', self.text)

    def test_no_network_and_only_usb_devices(self):
        self.assertEqual(self.exec['RestrictAddressFamilies'], 'AF_UNIX AF_NETLINK')
        self.assertEqual(self.exec['DevicePolicy'], 'closed')
        self.assertEqual(self.exec['DeviceAllow'], 'char-usb_device rw')
        self.assertEqual(self.exec['ProtectSystem'], 'strict')
        self.assertNotIn('PrivateDevices', self.exec)

    def test_it_never_writes_below_run_cue_and_has_no_state_directory(self):
        for key in ('ReadWritePaths', 'StateDirectory', 'RuntimeDirectory', 'ConditionPathExists'):
            self.assertNotIn(key, self.exec)

    @unittest.skipUnless(shutil.which('systemd-analyze'), 'systemd-analyze not installed')
    def test_systemd_analyze_verify(self):
        with tempfile.TemporaryDirectory() as d:
            shutil.copy(LAUNCHER, os.path.join(d, 'cue-display'))
            unit = os.path.join(d, 'cue-display.service')
            with open(unit, 'w') as f:
                f.write(self.text.replace('@PREFIX@', d).replace('@CONFIG@', '/etc/hostname'))
            r = subprocess.run(['systemd-analyze', 'verify', unit], capture_output=True, text=True)
        problems = [l for l in (r.stdout + r.stderr).splitlines()
                    if l.strip() and 'cue-display' in l and 'User' not in l and 'not found' not in l.lower()]
        self.assertEqual(problems, [], r.stdout + r.stderr)


class Rule(unittest.TestCase):
    CONFIG = 'display:\n  vendor_id: "1234"\n  product_id: "ABCD"\n  usb_port: "1-4.2"\n'

    def rule(self, config):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'display.yaml')
            with open(p, 'w') as f:
                f.write(config)
            return subprocess.run([sys.executable, '-m', 'cue.display', '--config', p, '--udev-rule'], env=ENV, capture_output=True, text=True)

    def test_the_rule_is_group_only_and_matches_only_the_display_and_accessory_ids(self):
        r = self.rule(self.CONFIG)
        self.assertEqual(r.returncode, 0, r.stderr)
        rules = [l for l in r.stdout.splitlines() if l and not l.startswith('#')]
        self.assertEqual(len(rules), 3)
        for l in rules:
            self.assertIn('GROUP="cue-display"', l)
            self.assertIn('MODE="0660"', l)
            self.assertNotIn('0666', l)
            self.assertNotIn('TAG+="uaccess"', l)
            self.assertIn('ENV{DEVTYPE}=="usb_device"', l)
        ids = [(re.search(r'idVendor\}=="(\w+)"', l).group(1), re.search(r'idProduct\}=="(\w+)"', l).group(1)) for l in rules]
        self.assertEqual(ids, [('1234', 'abcd'), ('18d1', '2d00'), ('18d1', '2d01')])

    def test_the_configured_port_pins_every_rule(self):
        r = self.rule(self.CONFIG)
        self.assertTrue(all('KERNEL=="1-4.2"' in l for l in r.stdout.splitlines() if l and not l.startswith('#')))

    def test_the_stable_port_name_pins_the_controller_and_chain_through_the_installer_command(self):
        r = self.rule('display:\n  vendor_id: "1234"\n  product_id: "ABCD"\n  usb_port: "pci-0000:00:1a.0-usb-0:1.1"\n')
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = [l for l in r.stdout.splitlines() if l and not l.startswith('#')]
        self.assertEqual(len(lines), 3)
        self.assertTrue(all('KERNEL=="[0-9]*-1.1"' in l and 'DEVPATH=="*/0000:00:1a.0/usb*"' in l for l in lines))
        self.assertFalse(any('KERNEL=="1-1.1"' in l or 'KERNEL=="2-1.1"' in l for l in lines))

    def test_placeholders_and_invalid_configuration_produce_no_rule(self):
        r = self.rule('display:\n  vendor_id: "XXXX"\n  product_id: "YYYY"\n')
        self.assertEqual(r.returncode, 2)
        self.assertEqual(r.stdout, '')
        self.assertEqual(self.rule('nothing: 1\n').returncode, 2)
        no_port = self.rule('display:\n  vendor_id: "1234"\n  product_id: "ABCD"\n')
        self.assertEqual((no_port.returncode, no_port.stdout), (2, ''), 'the physical port is mandatory')

    def test_the_hand_install_example_is_also_group_only(self):
        text = read(os.path.join(D, '70-cue-display.rules.example'))
        rules = [l for l in text.splitlines() if l.startswith('SUBSYSTEM')]
        self.assertEqual(len(rules), 3)
        self.assertTrue(all('GROUP="cue-display"' in l and 'MODE="0660"' in l for l in rules))

    @unittest.skipUnless(shutil.which('udevadm'), 'udevadm not installed')
    def test_udevadm_verify_accepts_the_generated_rule(self):
        r = self.rule(self.CONFIG)
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, '71-cue-display.rules')
            with open(p, 'w') as f:
                f.write(r.stdout)
            v = subprocess.run(['udevadm', 'verify', p], capture_output=True, text=True)
            if 'unknown command' in (v.stderr + v.stdout).lower():
                self.skipTest('udevadm verify unavailable')
            real = [l for l in (v.stdout + v.stderr).splitlines()
                    if l.strip() and 'Unknown group' not in l and 'check failed' not in l and not l.strip().startswith(('Fail', 'Success', 'Total')) and 'rules files have been checked' not in l]
            self.assertEqual(real, [], v.stdout + v.stderr)     # the group does not exist in the test environment


class Scripts(unittest.TestCase):
    def test_shell_syntax(self):
        for name in ('install-display.sh', 'remove-display.sh'):
            self.assertEqual(subprocess.run(['sh', '-n', os.path.join(D, name)]).returncode, 0, name)

    def test_the_remover_leaves_cue_alone(self):
        body = '\n'.join(l for l in read(os.path.join(D, 'remove-display.sh')).splitlines() if not l.lstrip().startswith('#'))
        self.assertNotIn('stop cue.service', body)
        self.assertNotIn('disable cue.service', body)
        self.assertNotIn('/opt/cue ', body)
        self.assertNotIn('/opt/cue/', body)
        self.assertNotIn('/var/lib/cue', body)

    def test_the_core_installer_and_unit_are_unchanged_by_the_display(self):
        for rel in ('install.sh', 'systemd/cue.service'):
            text = read(os.path.join(ROOT, 'deployment', rel))
            self.assertNotIn('cue-display', text, rel)
            self.assertNotIn('python3-usb', text, rel)
            self.assertNotIn('libusb', text, rel)


if __name__ == '__main__':
    unittest.main()


def fake_core(root, schema_versions='(1,)'):
    """A stand-in for an installed core: only the status contract module, with the given supported versions."""
    os.makedirs(os.path.join(root, 'cue'))
    with open(os.path.join(root, 'cue', '__init__.py'), 'w'):
        pass
    with open(os.path.join(root, 'cue', 'presentation.py'), 'w') as f:
        f.write(f"SCHEMA = 'cue.status'\nSUPPORTED_SCHEMA_VERSIONS = {schema_versions}\n")


def sh_env(**extra):
    e = {k: v for k, v in os.environ.items() if k not in ('PYTHONPATH', 'PYTHONHOME')}
    e.update(extra)
    return e


class Sandbox(unittest.TestCase):
    """A scratch root under /tmp standing in for the whole filesystem (CUE_DISPLAY_TEST_ROOT): the real scripts run, but
    nothing outside it can be reached and no system-level action (accounts, systemd, udev, apt) is performed."""
    GOOD = 'display:\n  vendor_id: "1234"\n  product_id: "ABCD"\n  usb_port: "1-4.2"\n'

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.realpath(self.tmp.name)
        self.core = os.path.join(self.root, 'opt', 'cue')
        os.makedirs(os.path.join(self.root, 'etc', 'cue'))
        os.makedirs(os.path.join(self.root, 'var', 'lib', 'cue'))
        fake_core(self.core)
        self.cfg = os.path.join(self.root, 'etc', 'cue', 'display.yaml')
        self.prefix = os.path.join(self.root, 'opt', 'cue-display')
        self.cwd = os.path.join(self.root, 'elsewhere')
        os.makedirs(self.cwd)
        self.status = os.path.join(self.root, 'status.json')
        # sentinels that no script may ever modify or delete
        self.sentinels = {
            os.path.join(self.core, 'cue', 'presentation.py'): None,
            os.path.join(self.root, 'etc', 'cue', 'config.yaml'): 'config sentinel\n',
            os.path.join(self.root, 'var', 'lib', 'cue', 'cache.bin'): 'cache sentinel\n',
        }
        for path, text in self.sentinels.items():
            if text is not None:
                with open(path, 'w') as f:
                    f.write(text)
        self.before = self.snapshot_sentinels()

    def snapshot_sentinels(self):
        out = {}
        for path in self.sentinels:
            with open(path, 'rb') as f:
                out[path] = f.read()
        out['tree'] = sorted(os.path.join(d, n) for d, _, ns in os.walk(self.core) for n in ns)
        return out

    def assert_cue_untouched(self):
        self.assertEqual(self.snapshot_sentinels(), self.before)

    def write_config(self, text=GOOD, status_file=None):
        if text is not None:
            if status_file and 'status_file' not in text:
                text += f'  status_file: "{status_file}"\n'
            with open(self.cfg, 'w') as f:
                f.write(text)

    def script(self, name, *args, config=GOOD, status_file=..., env=None, cwd=None):
        if config is not None:
            self.write_config(config, self.status if status_file is ... else status_file)
        e = sh_env(CUE_DISPLAY_TEST_ROOT=self.root, CUE_SKIP_APT='1', **(env or {}))
        return subprocess.run(['sh', os.path.join(D, name), *args], cwd=cwd or self.cwd, env=e, capture_output=True, text=True)

    def preflight(self, **kw):
        env = dict(kw.pop('env', None) or {}, CUE_DISPLAY_PREFLIGHT='1')
        return self.script('install-display.sh', env=env, **kw)

    def install(self, **kw):
        return self.script('install-display.sh', **kw)

    def remove(self, *args, **kw):
        return self.script('remove-display.sh', *args, config=None, **kw)

    def usb_usable(self):
        return subprocess.run(['/usr/bin/python3', '-I', '-c', 'import usb.core, usb.backend.libusb1 as b; assert b.get_backend()'],
                              capture_output=True).returncode == 0


class Launcher(Sandbox):
    def copy_tree(self, tree):
        shutil.copytree(os.path.join(ROOT, 'cue'), os.path.join(tree, 'cue'), ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copy(LAUNCHER, os.path.join(tree, 'cue-display'))

    def test_the_launcher_imports_the_staged_tree_from_an_unrelated_directory(self):
        with tempfile.TemporaryDirectory() as tree:
            self.copy_tree(tree)
            self.write_config()
            r = subprocess.run(['/usr/bin/python3', '-I', os.path.join(tree, 'cue-display'), '--config', self.cfg, '--udev-rule'],
                               cwd=self.cwd, env={'PATH': os.environ['PATH']}, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('KERNEL=="1-4.2"', r.stdout)

    def test_the_launcher_does_not_import_code_from_the_working_directory_or_pythonpath(self):
        evil = os.path.join(self.root, 'evil')
        os.makedirs(os.path.join(evil, 'cue'))
        with open(os.path.join(evil, 'cue', '__init__.py'), 'w') as f:
            f.write('raise SystemExit(99)\n')
        with tempfile.TemporaryDirectory() as tree:
            self.copy_tree(tree)
            self.write_config()
            r = subprocess.run(['/usr/bin/python3', '-I', os.path.join(tree, 'cue-display'), '--config', self.cfg, '--udev-rule'],
                               cwd=evil, env={'PATH': os.environ['PATH'], 'PYTHONPATH': evil}, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_old_pythonpath_invocation_really_cannot_find_the_package(self):
        r = subprocess.run(['/usr/bin/python3', '-I', '-m', 'cue.display', '--udev-rule'], cwd=self.cwd,
                           env={'PATH': os.environ['PATH'], 'PYTHONPATH': ROOT}, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('No module named', r.stderr)


class Preflight(Sandbox):
    """The installer's validation path, executed for real. CUE_DISPLAY_PREFLIGHT=1: every check, nothing changed."""

    def assert_nothing_installed(self):
        self.assertFalse(os.path.exists(self.prefix))
        self.assertFalse(os.path.exists(os.path.join(self.root, 'etc', 'udev')))
        self.assertFalse(os.path.exists(os.path.join(self.root, 'etc', 'systemd')))

    def test_valid_configuration_passes_validation_and_contract_checks_changing_nothing(self):
        if not self.usb_usable():
            self.skipTest('PyUSB/libusb not installed here')
        r = self.preflight()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('Nothing was installed', r.stdout)
        self.assert_nothing_installed()
        self.assert_cue_untouched()

    def test_invalid_configuration_is_reported_as_configuration_not_as_an_import_failure(self):
        for bad in ('display:\n  vendor_id: "XXXX"\n  product_id: "YYYY"\n  usb_port: "1-4"\n',
                    'display:\n  vendor_id: "1234"\n  product_id: "ABCD"\n', 'nothing: 1\n'):
            r = self.preflight(config=bad)
            self.assertEqual(r.returncode, 1)
            self.assertIn('invalid display configuration', r.stderr, bad)
            self.assertNotIn('Traceback', r.stderr)
            self.assertNotIn('could not start', r.stderr)
            self.assertIn('Nothing was changed', r.stderr)

    def test_a_missing_configuration_changes_nothing(self):
        r = self.preflight(config=None)
        self.assertEqual(r.returncode, 1)
        self.assertIn('is missing', r.stderr)

    def test_a_broken_code_tree_is_reported_as_such_not_as_bad_configuration(self):
        with tempfile.TemporaryDirectory() as fake:
            shutil.copytree(ROOT, os.path.join(fake, 'repo'), ignore=shutil.ignore_patterns(
                '.git', 'android', '.cue-work', '__pycache__', 'docs', 'test_*.py', 'display_parity.py', 'displayrig.py'))
            with open(os.path.join(fake, 'repo', 'cue', 'presentation.py'), 'w') as f:
                f.write('raise ImportError("broken")\n')
            self.write_config()
            e = sh_env(CUE_DISPLAY_TEST_ROOT=self.root, CUE_DISPLAY_PREFLIGHT='1', CUE_SKIP_APT='1')
            r = subprocess.run(['sh', os.path.join(fake, 'repo', 'deployment', 'display', 'install-display.sh')], cwd=self.cwd, env=e,
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 1)
            self.assertIn('could not start', r.stderr)
            self.assertNotIn('invalid display configuration', r.stderr)

    def test_an_incompatible_or_missing_core_stops_the_install(self):
        shutil.rmtree(self.core)
        fake_core(self.core, '(2,)')
        r = self.preflight()
        self.assertEqual(r.returncode, 1)
        self.assertIn('contract mismatch', r.stderr)
        self.assertIn('Not upgrading Cue', r.stderr)
        shutil.rmtree(self.core)
        r = self.preflight()
        self.assertEqual(r.returncode, 1)
        self.assertIn('no compatible Cue is installed', r.stderr)

    def test_offline_install_fails_before_any_change_when_the_usb_packages_are_missing(self):
        wrapper = os.path.join(self.root, 'py')
        with open(wrapper, 'w') as f:
            f.write('#!/bin/sh\ncase " $* " in *" --check-deps "*) echo "no PyUSB" >&2; exit 3;; esac\nexec /usr/bin/python3 "$@"\n')
        os.chmod(wrapper, 0o755)
        for fn in (self.preflight, self.install):
            r = fn(env={'CUE_PYTHON': wrapper})
            self.assertEqual(r.returncode, 1)
            self.assertIn('PyUSB/libusb are not usable', r.stderr)
            self.assertIn('Nothing was changed', r.stderr)
            self.assert_nothing_installed()


class StatusPreflight(Sandbox):
    """--check-status on an EXPLICITLY SELECTED status file (display.status_file), through the installer's real path."""

    def setUp(self):
        super().setUp()
        if not self.usb_usable():
            self.skipTest('PyUSB/libusb not installed here')
        sys.path.insert(0, ROOT)
        self.addCleanup(sys.path.remove, ROOT)
        self.tree = os.path.join(self.root, 'tree')                       # the launcher beside the modules it imports
        shutil.copytree(os.path.join(ROOT, 'cue'), os.path.join(self.tree, 'cue'), ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copy(LAUNCHER, os.path.join(self.tree, 'cue-display'))

    def put(self, path, raw):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as f:
            f.write(raw)

    def fresh(self, name='state_ready', **kw):
        from tests.displayrig import status
        import time
        return status(name, seq=kw.pop('seq', 1), mono=time.monotonic(), **kw)

    def check(self, status_file, **kw):
        self.write_config(status_file=status_file)
        e = sh_env()
        return subprocess.run(['/usr/bin/python3', '-I', os.path.join(self.tree, 'cue-display'), '--config', self.cfg, '--check-status'], cwd=self.cwd, env=e,
                              capture_output=True, text=True)

    def test_a_valid_fresh_status_at_the_selected_path(self):
        path = os.path.join(self.root, 'chosen', 'status.json')
        self.put(path, self.fresh())
        r = self.check(path)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn(path, r.stdout)                       # it says which file it judged
        self.assertIn('fresh', r.stdout)
        i = self.preflight(status_file=path)
        self.assertEqual(i.returncode, 0, i.stdout + i.stderr)
        self.assertIn(f'status file: {path}', i.stdout)
        self.assertIn('compatible and fresh', i.stdout)

    def test_the_selected_path_is_judged_not_the_default_one(self):
        # a stale-but-valid DEFAULT file must not influence a selected missing path, and vice versa
        default = os.path.join(self.root, 'run', 'cue', 'status.json')
        self.put(default, self.fresh())
        r = self.check(os.path.join(self.root, 'nowhere.json'))
        self.assertEqual(r.returncode, 10, r.stdout)
        self.assertIn('nowhere.json', r.stdout)
        self.assertIn('absent', r.stdout)

    def test_a_missing_file_is_absent_not_an_error_and_the_install_may_proceed(self):
        i = self.preflight(status_file=os.path.join(self.root, 'missing.json'))
        self.assertEqual(i.returncode, 0, i.stdout + i.stderr)
        self.assertIn('absent', i.stdout)
        self.assertIn('Compatibility was established from', i.stdout)

    def test_an_incompatible_status_stops_the_install(self):
        path = os.path.join(self.root, 's.json')
        self.put(path, self.fresh(schema_version=99))
        self.assertEqual(self.check(path).returncode, 13)
        i = self.preflight(status_file=path)
        self.assertEqual(i.returncode, 1)
        self.assertIn('incompatible contract', i.stderr)
        self.assertIn('Nothing was changed', i.stderr)

    def test_a_valid_but_stale_status_is_compatible_and_does_not_stop_the_install(self):
        from tests.displayrig import status
        import time
        path = os.path.join(self.root, 's.json')
        self.put(path, status('state_ready', seq=1, mono=time.monotonic() - 60))      # a publisher stopped a minute ago
        r = self.check(path)
        self.assertEqual(r.returncode, 11, r.stdout)
        self.assertIn('stale', r.stdout)
        self.assertNotIn('incompatible', r.stdout.replace('not an incompatible', ''))
        i = self.preflight(status_file=path)
        self.assertEqual(i.returncode, 0, i.stdout + i.stderr)
        self.assertIn('compatible but stale', i.stdout)

    def test_a_structurally_invalid_status_stops_the_install(self):
        for raw in (b'{"broken', b'[]', b'', b'{"schema": "cue.status", "schema_version": 1}'):
            path = os.path.join(self.root, 's.json')
            self.put(path, raw)
            self.assertEqual(self.check(path).returncode, 12, raw)
            i = self.preflight(status_file=path)
            self.assertEqual(i.returncode, 1, raw)
            self.assertIn('structurally invalid', i.stderr)

    def test_an_installed_compatible_cue_that_is_not_running_is_installable(self):
        i = self.preflight(status_file=os.path.join(self.root, 'run', 'cue', 'status.json'))   # directory does not even exist
        self.assertEqual(i.returncode, 0, i.stdout + i.stderr)

    def test_a_fresh_status_in_a_non_ready_state_does_not_block_the_install(self):
        for name in ('state_empty', 'audio_missing', 'controller_missing', 'state_error', 'failed_import_retained'):
            path = os.path.join(self.root, 's.json')
            self.put(path, self.fresh(name))
            r = self.check(path)
            self.assertEqual(r.returncode, 0, (name, r.stdout))
            self.assertIn('readiness is not judged', r.stdout)
            i = self.preflight(status_file=path)
            self.assertEqual(i.returncode, 0, (name, i.stdout, i.stderr))

    def test_an_unreadable_selected_path_is_reported_as_such(self):
        path = os.path.join(self.root, 'dir.json')
        os.makedirs(path)
        r = self.check(path)
        self.assertEqual(r.returncode, 14, r.stdout)
        self.assertEqual(self.preflight(status_file=path).returncode, 1)


class Boundaries(Sandbox):
    """Install and removal cannot reach Cue or any unexpected directory. Real scripts, real deletions, inside a scratch root."""

    def installed(self):
        if not self.usb_usable():
            self.skipTest('PyUSB/libusb not installed here')
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def test_install_then_remove_touches_only_the_display_files(self):
        self.installed()
        for rel in ('opt/cue-display/cue-display', 'opt/cue-display/.cue-display-install', 'opt/cue-display/cue/display/adapter.py',
                    'etc/udev/rules.d/71-cue-display.rules', 'etc/systemd/system/cue-display.service'):
            self.assertTrue(os.path.exists(os.path.join(self.root, rel)), rel)
        unit = open(os.path.join(self.root, 'etc/systemd/system/cue-display.service')).read()
        self.assertIn('ExecStart=/opt/cue-display/cue-display --config /etc/cue/display.yaml', unit)   # real paths, not the scratch root
        self.assertNotIn('@', unit)
        self.assert_cue_untouched()
        r = self.remove('--purge')
        self.assertEqual(r.returncode, 0, r.stderr)
        for rel in ('opt/cue-display', 'etc/udev/rules.d/71-cue-display.rules', 'etc/systemd/system/cue-display.service', 'etc/cue/display.yaml'):
            self.assertFalse(os.path.exists(os.path.join(self.root, rel)), rel)
        self.assert_cue_untouched()
        self.assertTrue(os.path.exists(os.path.join(self.root, 'etc/cue/config.yaml')))

    def test_a_reinstall_replaces_only_its_own_tree(self):
        self.installed()
        with open(os.path.join(self.prefix, 'stray'), 'w') as f:
            f.write('x')
        self.assertEqual(self.install().returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(self.prefix, 'stray')))
        self.assert_cue_untouched()

    def test_an_unmarked_existing_directory_is_never_replaced_or_deleted(self):
        os.makedirs(self.prefix)
        keep = os.path.join(self.prefix, 'precious')
        with open(keep, 'w') as f:
            f.write('mine')
        for fn, args in ((self.install, ()), (self.remove, ()), (self.remove, ('--purge',))):
            r = fn(*args) if fn == self.remove else fn()
            self.assertNotEqual(r.returncode, 0)
            self.assertIn('was not created by', r.stderr)
            self.assertEqual(open(keep).read(), 'mine')
        self.assertFalse(os.path.exists(os.path.join(self.root, 'etc', 'udev')), 'nothing else was changed either')

    def test_a_symlinked_target_is_never_followed_or_deleted(self):
        victim = os.path.join(self.root, 'victim')
        os.makedirs(victim)
        with open(os.path.join(victim, 'f'), 'w') as f:
            f.write('v')
        with open(os.path.join(victim, '.cue-display-install'), 'w'):
            pass                                              # even a marker inside the victim does not legitimise a symlink
        os.symlink(victim, self.prefix)
        for r in (self.install(), self.remove()):
            self.assertNotEqual(r.returncode, 0)
        self.assertTrue(os.path.exists(os.path.join(victim, 'f')))
        self.assertTrue(os.path.islink(self.prefix))

    def test_the_stale_staging_directories_are_only_ours_to_delete_when_marked(self):
        os.makedirs(self.prefix + '.old')
        with open(os.path.join(self.prefix + '.old', 'precious'), 'w') as f:
            f.write('x')
        self.assertNotEqual(self.remove().returncode, 0)
        self.assertNotEqual(self.install().returncode, 0)
        self.assertTrue(os.path.exists(os.path.join(self.prefix + '.old', 'precious')))

    def test_a_symlinked_rule_or_unit_is_not_written_through(self):
        target = os.path.join(self.root, 'target')
        with open(target, 'w') as f:
            f.write('keep')
        os.makedirs(os.path.dirname(os.path.join(self.root, 'etc/udev/rules.d/x')))
        os.symlink(target, os.path.join(self.root, 'etc/udev/rules.d/71-cue-display.rules'))
        r = self.install()
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(open(target).read(), 'keep')
        self.assertFalse(os.path.exists(self.prefix))

    def test_purge_removes_display_yaml_only_never_config_yaml(self):
        self.write_config()
        self.assertEqual(self.remove('--purge').returncode, 0)
        self.assertFalse(os.path.exists(self.cfg))
        self.assert_cue_untouched()
        self.assertEqual(self.remove().returncode, 0, 'removal is idempotent')

    def test_removal_without_purge_keeps_the_configuration(self):
        self.write_config()
        self.assertEqual(self.remove().returncode, 0)
        self.assertTrue(os.path.exists(self.cfg))

    def test_a_failed_validation_leaves_an_existing_installation_untouched(self):
        self.installed()
        snap = sorted(os.path.join(d, n) for d, _, ns in os.walk(self.root) for n in ns)
        r = self.install(config='display:\n  vendor_id: "XXXX"\n  product_id: "YYYY"\n  usb_port: "1-4"\n')
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(sorted(os.path.join(d, n) for d, _, ns in os.walk(self.root) for n in ns), snap)
        self.assertTrue(os.path.exists(os.path.join(self.prefix, 'cue-display')))

    def test_the_test_root_hook_refuses_unsafe_roots_so_it_cannot_aim_at_the_real_system(self):
        for bad in ('/', '/opt', '/etc', 'relative/path', self.root + '/../..', '/var/lib', '/home'):
            e = sh_env(CUE_DISPLAY_TEST_ROOT=bad)
            for name in ('install-display.sh', 'remove-display.sh'):
                r = subprocess.run(['sh', os.path.join(D, name)], env=e, capture_output=True, text=True, cwd=self.cwd)
                self.assertNotEqual(r.returncode, 0, (bad, name))
        link = os.path.join(self.root, 'link')
        os.symlink('/', link)
        r = subprocess.run(['sh', os.path.join(D, 'remove-display.sh')], env=sh_env(CUE_DISPLAY_TEST_ROOT=link), capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)

    def test_no_path_overrides_for_the_real_appliance_remain(self):
        for name in ('install-display.sh', 'remove-display.sh', 'paths.sh'):
            body = read(os.path.join(D, name))
            for gone in ('CUE_DISPLAY_PREFIX', 'CUE_DISPLAY_CONFIG', 'CUE_CORE_ROOT', 'CUE_STATUS_FILE'):
                self.assertNotIn(gone, body, (name, gone))
        paths = read(os.path.join(D, 'paths.sh'))
        for fixed in ('/opt/cue-display', '/etc/cue/display.yaml', '/etc/systemd/system/cue-display.service',
                      '/etc/udev/rules.d/71-cue-display.rules'):
            self.assertIn(fixed, paths)
        self.assertNotIn('config.yaml', code(paths))

    def test_the_scripts_never_trigger_the_usb_subsystem_or_reset_anything(self):
        for name in ('install-display.sh', 'remove-display.sh'):
            body = code(read(os.path.join(D, name)))
            for forbidden in ('trigger', 'subsystem-match', 'usbreset', 'authorized', 'unbind', 'bind', 'modprobe', 'rmmod'):
                self.assertNotIn(forbidden, body, (name, forbidden))
            self.assertIn('udevadm control --reload', body)

    def test_the_installer_never_enables_starts_restarts_or_touches_the_core(self):
        body = '\n'.join(l for l in read(os.path.join(D, 'install-display.sh')).splitlines() if not l.lstrip().startswith(('#', 'echo')))
        for forbidden in ('systemctl enable', 'systemctl start', 'restart', 'reboot', 'cue.service', 'systemctl stop', 'rm -rf /opt/cue ',
                          'install.sh', '/var/lib/cue', 'config.yaml'):
            self.assertNotIn(forbidden, body, forbidden)
        self.assertNotIn('python3 -I -m', body)
        text = read(os.path.join(D, 'install-display.sh'))
        for later in ('groupadd', 'useradd', 'mv "$PREFIX', 'systemctl daemon-reload', 'apt-get'):
            self.assertLess(text.index('--udev-rule'), text.index(later), later)
            self.assertLess(text.index('contract mismatch'), text.index(later), later)
            self.assertLess(text.index('--check-status'), text.index(later), later)
