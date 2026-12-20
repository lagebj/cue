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


class Preflight(unittest.TestCase):
    """The installer's own validation path, executed for real (CUE_DISPLAY_PREFLIGHT=1: every check, nothing changed)."""
    GOOD = 'display:\n  vendor_id: "1234"\n  product_id: "ABCD"\n  usb_port: "1-4.2"\n'

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.core = os.path.join(self.tmp.name, 'core')
        fake_core(self.core)
        self.cfg = os.path.join(self.tmp.name, 'display.yaml')
        self.cwd = os.path.join(self.tmp.name, 'elsewhere')
        os.makedirs(self.cwd)

    def run_installer(self, config=GOOD, skip_apt=True, cwd=None, status=None, env=None):
        if config is not None:
            with open(self.cfg, 'w') as f:
                f.write(config)
        e = {k: v for k, v in os.environ.items() if k not in ('PYTHONPATH', 'PYTHONHOME')}
        e.update(CUE_DISPLAY_PREFLIGHT='1', CUE_DISPLAY_CONFIG=self.cfg, CUE_CORE_ROOT=self.core, CUE_DISPLAY_PREFIX=os.path.join(self.tmp.name, 'prefix'),
                 CUE_STATUS_FILE=status or os.path.join(self.tmp.name, 'absent.json'))
        if skip_apt:
            e['CUE_SKIP_APT'] = '1'
        e.update(env or {})
        return subprocess.run(['sh', os.path.join(D, 'install-display.sh')], cwd=cwd or self.cwd, env=e, capture_output=True, text=True)

    def usb_usable(self):
        return subprocess.run(['/usr/bin/python3', '-I', '-c', 'import usb.core, usb.backend.libusb1 as b; assert b.get_backend()'],
                              capture_output=True).returncode == 0

    def test_the_launcher_imports_the_staged_tree_from_an_unrelated_directory(self):
        # the exact interpreter invocation of the service and installer: python3 -I <launcher>, run from another cwd
        with tempfile.TemporaryDirectory() as tree:
            shutil.copytree(os.path.join(ROOT, 'cue'), os.path.join(tree, 'cue'), ignore=shutil.ignore_patterns('__pycache__'))
            shutil.copy(LAUNCHER, os.path.join(tree, 'cue-display'))
            with open(self.cfg, 'w') as f:
                f.write(self.GOOD)
            r = subprocess.run(['/usr/bin/python3', '-I', os.path.join(tree, 'cue-display'), '--config', self.cfg, '--udev-rule'],
                               cwd=self.cwd, env={'PATH': os.environ['PATH']}, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('KERNEL=="1-4.2"', r.stdout)

    def test_the_launcher_does_not_import_code_from_the_working_directory_or_pythonpath(self):
        evil = os.path.join(self.tmp.name, 'evil')
        os.makedirs(os.path.join(evil, 'cue'))
        with open(os.path.join(evil, 'cue', '__init__.py'), 'w') as f:
            f.write('raise SystemExit(99)\n')
        with tempfile.TemporaryDirectory() as tree:
            shutil.copytree(os.path.join(ROOT, 'cue'), os.path.join(tree, 'cue'), ignore=shutil.ignore_patterns('__pycache__'))
            shutil.copy(LAUNCHER, os.path.join(tree, 'cue-display'))
            with open(self.cfg, 'w') as f:
                f.write(self.GOOD)
            r = subprocess.run(['/usr/bin/python3', '-I', os.path.join(tree, 'cue-display'), '--config', self.cfg, '--udev-rule'],
                               cwd=evil, env={'PATH': os.environ['PATH'], 'PYTHONPATH': evil}, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_old_pythonpath_invocation_really_cannot_find_the_package(self):
        # documents the defect this replaced: -I ignores PYTHONPATH
        r = subprocess.run(['/usr/bin/python3', '-I', '-m', 'cue.display', '--udev-rule'], cwd=self.cwd,
                           env={'PATH': os.environ['PATH'], 'PYTHONPATH': ROOT}, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('No module named', r.stderr)

    @unittest.skipUnless(os.path.exists('/usr/bin/python3'), 'needs /usr/bin/python3')
    def test_valid_configuration_passes_validation_and_contract_checks_changing_nothing(self):
        if not self.usb_usable():
            self.skipTest('PyUSB/libusb not installed here')
        r = self.run_installer()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('Nothing was installed', r.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, 'prefix')))

    def test_invalid_configuration_is_reported_as_configuration_not_as_an_import_failure(self):
        for bad in ('display:\n  vendor_id: "XXXX"\n  product_id: "YYYY"\n  usb_port: "1-4"\n',
                    'display:\n  vendor_id: "1234"\n  product_id: "ABCD"\n', 'nothing: 1\n'):
            r = self.run_installer(bad)
            self.assertEqual(r.returncode, 1)
            self.assertIn('invalid display configuration', r.stderr, bad)
            self.assertNotIn('Traceback', r.stderr)
            self.assertNotIn('could not start', r.stderr)
            self.assertIn('Nothing was changed', r.stderr)

    def test_a_missing_configuration_changes_nothing(self):
        r = self.run_installer(config=None)
        self.assertEqual(r.returncode, 1)
        self.assertIn('is missing', r.stderr)

    def test_a_broken_code_tree_is_reported_as_such_not_as_bad_configuration(self):
        with tempfile.TemporaryDirectory() as fake:
            shutil.copytree(ROOT, os.path.join(fake, 'repo'), ignore=shutil.ignore_patterns('.git', 'android', '.cue-work', '__pycache__', 'docs', 'test_*.py', 'display_parity.py', 'displayrig.py', 'fixtures_display'))
            with open(os.path.join(fake, 'repo', 'cue', 'presentation.py'), 'w') as f:
                f.write('raise ImportError("broken")\n')
            with open(self.cfg, 'w') as f:
                f.write(self.GOOD)
            e = dict(os.environ, CUE_DISPLAY_PREFLIGHT='1', CUE_DISPLAY_CONFIG=self.cfg, CUE_CORE_ROOT=self.core, CUE_SKIP_APT='1')
            r = subprocess.run(['sh', os.path.join(fake, 'repo', 'deployment', 'display', 'install-display.sh')], cwd=self.cwd, env=e, capture_output=True, text=True)
            self.assertEqual(r.returncode, 1)
            self.assertIn('could not start', r.stderr)
            self.assertNotIn('invalid display configuration', r.stderr)

    def test_an_incompatible_or_missing_core_stops_the_install(self):
        shutil.rmtree(self.core)
        fake_core(self.core, '(2,)')
        r = self.run_installer()
        self.assertEqual(r.returncode, 1)
        self.assertIn('contract mismatch', r.stderr)
        self.assertIn('Not upgrading Cue', r.stderr)
        shutil.rmtree(self.core)
        r = self.run_installer()
        self.assertEqual(r.returncode, 1)
        self.assertIn('no compatible Cue is installed', r.stderr)

    def test_a_present_but_incompatible_status_file_stops_the_install(self):
        status = os.path.join(self.tmp.name, 'status.json')
        with open(status, 'w') as f:
            f.write('{"schema": "cue.status", "schema_version": 99}')
        r = self.run_installer(status=status)
        self.assertEqual(r.returncode, 1)
        self.assertIn('not a live, compatible status', r.stderr)

    def test_offline_install_fails_before_any_change_when_the_usb_packages_are_missing(self):
        wrapper = os.path.join(self.tmp.name, 'py')
        with open(wrapper, 'w') as f:
            f.write('#!/bin/sh\ncase " $* " in *" --check-deps "*) echo "no PyUSB" >&2; exit 3;; esac\nexec /usr/bin/python3 "$@"\n')
        os.chmod(wrapper, 0o755)
        r = self.run_installer(env={'CUE_PYTHON': wrapper})
        self.assertEqual(r.returncode, 1)
        self.assertIn('PyUSB/libusb are not usable', r.stderr)
        self.assertIn('Nothing was changed', r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, 'prefix')))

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
