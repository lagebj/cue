"""Deployment artefacts for status publication: unit file, installer and examples (static + systemd-analyze)."""
import configparser
import os
import shutil
import subprocess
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
