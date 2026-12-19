"""Deployment artefacts for status publication: unit file, installer and examples (static + systemd-analyze)."""
import configparser
import os
import shutil
import subprocess
import tempfile
import unittest

from cue import config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UNIT = os.path.join(ROOT, 'deployment', 'systemd', 'cue.service')


def unit():
    cp = configparser.ConfigParser(strict=False, interpolation=None)
    cp.optionxform = str
    cp.read(UNIT)
    return cp


class UnitTests(unittest.TestCase):
    def test_runtime_directory_is_volatile_systemd_owned_and_readable_by_local_consumers(self):
        s = unit()['Service']
        self.assertEqual((s['RuntimeDirectory'], s['RuntimeDirectoryMode']), ('cue', '0755'))
        self.assertIn('XDG_RUNTIME_DIR=/run/cue', s['Environment'])
        self.assertEqual((s['User'], s['Group']), ('cue', 'cue'))

    def test_persistent_state_stays_separate_from_volatile_status(self):
        s = unit()['Service']
        self.assertEqual(s['StateDirectory'], 'cue')
        self.assertNotIn('/run/cue', s['StateDirectory'])
        self.assertEqual(s['ProtectSystem'], 'full')     # nothing outside the declared directories is writable

    def test_no_dependency_on_a_display_service_or_network(self):
        u = unit()['Unit']
        deps = ' '.join(u.get(k, '') for k in ('After', 'Before', 'Wants', 'Requires', 'BindsTo', 'PartOf', 'Requisite')).lower()
        for word in ('display', 'network', 'adb', 'android', 'accessory'):
            self.assertNotIn(word, deps)
        self.assertNotIn('Requires', u)

    def test_service_cannot_start_playback_by_restarting(self):
        # headless has no command input and loads the cache silently; the unit passes nothing that plays
        exec_start = unit()['Service']['ExecStart']
        self.assertIn('--headless', exec_start)
        for flag in ('--go', '--play', '--autoplay'):
            self.assertNotIn(flag, exec_start)

    @unittest.skipUnless(shutil.which('systemd-analyze'), 'systemd-analyze not installed')
    def test_systemd_analyze_verify(self):
        r = subprocess.run(['systemd-analyze', 'verify', UNIT], capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stderr.strip()), (0, ''), r.stderr)


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding='utf-8') as f:
        return f.read()


class InstallerTests(unittest.TestCase):
    def test_shell_syntax(self):
        for script in ('install.sh', 'bootstrap.sh'):
            self.assertEqual(subprocess.run(['sh', '-n', os.path.join(ROOT, 'deployment', script)]).returncode, 0, script)

    def test_installer_does_not_touch_the_runtime_directory_or_overwrite_config(self):
        text = read('deployment', 'install.sh')
        self.assertNotIn('/run/cue', text)               # systemd owns it
        self.assertIn('if [ ! -e "$CFG" ]', text)        # configuration is only created when absent
        commands = [l for l in text.splitlines() if not l.lstrip().startswith('#') and 'echo' not in l]
        for word in ('systemctl start', 'systemctl restart', 'systemctl enable', 'reboot', 'ssh ', 'scp '):
            self.assertFalse([l for l in commands if word in l], word)


class ControllerRuleTests(unittest.TestCase):
    """deployment/controller-rule.sh against a scratch directory and a recording fake udevadm (SIMULATED: no udev)."""
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.rule = os.path.join(self.tmp, '70-cue-controller.rules')
        self.other = os.path.join(self.tmp, '99-operator.rules')
        with open(self.other, 'w') as f:
            f.write('# operator rule\n')
        self.log = os.path.join(self.tmp, 'udevadm.log')
        self.fake = os.path.join(self.tmp, 'udevadm')
        with open(self.fake, 'w') as f:
            f.write(f'#!/bin/sh\necho "$@" >> {self.log}\n')
        os.chmod(self.fake, 0o755)

    def config(self, enabled=True, vid='1a2b', pid='3c4d'):
        path = os.path.join(self.tmp, 'config.yaml')
        with open(path, 'w') as f:
            f.write(f"controller:\n  enabled: {str(enabled).lower()}\n  device:\n    vendor_id: '{vid}'\n    product_id: '{pid}'\n")
        return path

    def run_rule(self, cfg):
        r = subprocess.run(['sh', os.path.join(ROOT, 'deployment', 'controller-rule.sh'), cfg,
                            os.path.join(ROOT, 'deployment', 'udev', '70-cue-controller.rules.example'), self.rule],
                           capture_output=True, text=True, env={**os.environ, 'UDEVADM': self.fake})
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def reloads(self):
        if not os.path.exists(self.log):
            return 0
        with open(self.log) as f:
            return f.read().count('control --reload')

    def text(self):
        with open(self.rule) as f:
            return f.read()

    def test_enable_installs_only_the_configured_ids_and_is_idempotent(self):
        self.run_rule(self.config())
        self.assertIn('idVendor}=="1a2b"', self.text())
        self.assertIn('idProduct}=="3c4d"', self.text())
        self.assertEqual(oct(os.stat(self.rule).st_mode & 0o777), '0o644')
        self.assertEqual(self.reloads(), 1)
        self.assertIn('already installed', self.run_rule(self.config()))
        self.assertEqual(self.reloads(), 1)               # unchanged rule: no reload
        self.assertFalse([n for n in os.listdir(self.tmp) if '.new.' in n])

    def test_changing_controller_identity_replaces_the_rule(self):
        self.run_rule(self.config())
        self.run_rule(self.config(vid='dead', pid='beef'))
        t = self.text()
        self.assertIn('"dead"', t)
        self.assertNotIn('1a2b', t)
        self.assertEqual(self.reloads(), 2)

    def test_disabling_the_controller_removes_the_stale_rule_and_keeps_unrelated_rules(self):
        self.run_rule(self.config())
        out = self.run_rule(self.config(enabled=False))
        self.assertFalse(os.path.exists(self.rule))
        self.assertIn('removed', out)
        self.assertIn('reconnected', out)                 # operator is told the live node keeps its permissions
        self.assertTrue(os.path.exists(self.other))
        self.assertEqual(self.reloads(), 2)
        self.run_rule(self.config(enabled=False))         # repeat: nothing to do, no further reload
        self.assertEqual(self.reloads(), 2)

    def test_placeholder_ids_remove_the_rule_too(self):
        self.run_rule(self.config())
        self.run_rule(self.config(vid='XXXX', pid='YYYY'))
        self.assertFalse(os.path.exists(self.rule))

    def test_never_reads_or_modifies_other_rule_files(self):
        before = os.stat(self.other).st_mtime_ns
        self.run_rule(self.config())
        self.run_rule(self.config(enabled=False))
        self.assertEqual(os.stat(self.other).st_mtime_ns, before)

    def test_the_installer_delegates_to_the_managed_rule_script(self):
        self.assertIn('controller-rule.sh', read('deployment', 'install.sh'))
        self.assertEqual(subprocess.run(['sh', '-n', os.path.join(ROOT, 'deployment', 'controller-rule.sh')]).returncode, 0)


class ExampleTests(unittest.TestCase):
    def test_every_example_configuration_still_parses_unchanged(self):
        d = os.path.join(ROOT, 'examples')
        for name in sorted(os.listdir(d)):
            if name.startswith('config.'):
                try:
                    config.load(os.path.join(d, name))
                except config.ConfigError as e:
                    # examples that name directories which only exist on a developer machine are the only tolerated problems
                    self.assertTrue(all('not a directory' in p for p in e.problems), f'{name}: {e.problems}')

    def test_the_appliance_example_does_not_force_a_status_key_that_would_break_rollback(self):
        text = read('examples', 'config.appliance.yaml')
        self.assertNotIn('\nstatus:', text)


if __name__ == '__main__':
    unittest.main()
