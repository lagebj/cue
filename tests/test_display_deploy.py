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
ENV = dict(os.environ, PYTHONPATH=ROOT)


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


class Unit(unittest.TestCase):
    def setUp(self):
        self.text = read(UNIT)
        self.exec = {k: v for k, v in re.findall(r'(?m)^([A-Za-z]+)=(.*)$', self.text)}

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
        r = subprocess.run(['systemd-analyze', 'verify', UNIT], capture_output=True, text=True)
        problems = [l for l in (r.stdout + r.stderr).splitlines()
                    if l.strip() and 'cue-display' in l and 'User' not in l and 'not found' not in l.lower()]
        self.assertEqual(problems, [], r.stdout + r.stderr)


class Rule(unittest.TestCase):
    CONFIG = 'display:\n  vendor_id: "1234"\n  product_id: "ABCD"\n'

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

    def test_a_configured_port_pins_every_rule(self):
        r = self.rule(self.CONFIG + '  usb_port: "1-4.2"\n')
        self.assertTrue(all('KERNEL=="1-4.2"' in l for l in r.stdout.splitlines() if l and not l.startswith('#')))

    def test_placeholders_and_invalid_configuration_produce_no_rule(self):
        r = self.rule('display:\n  vendor_id: "XXXX"\n  product_id: "YYYY"\n')
        self.assertEqual(r.returncode, 2)
        self.assertEqual(r.stdout, '')
        self.assertEqual(self.rule('nothing: 1\n').returncode, 2)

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

    def test_the_installer_changes_nothing_before_validation_and_never_enables_or_starts(self):
        text = read(os.path.join(D, 'install-display.sh'))
        body = '\n'.join(l for l in text.splitlines() if not l.lstrip().startswith(('#', 'echo')))
        self.assertNotIn('systemctl enable', body)
        self.assertNotIn('systemctl start', body)
        self.assertNotIn('restart', body)
        self.assertNotIn('reboot', body)
        self.assertNotIn('/etc/cue/config.yaml', body)
        self.assertNotIn('cue.service', body)
        self.assertLess(text.index('--udev-rule'), text.index('apt-get'))
        self.assertLess(text.index('--udev-rule'), text.index('groupadd'))

    def test_the_remover_leaves_cue_alone(self):
        body = '\n'.join(l for l in read(os.path.join(D, 'remove-display.sh')).splitlines() if not l.lstrip().startswith('#'))
        self.assertNotIn('stop cue.service', body)
        self.assertNotIn('disable cue.service', body)
        self.assertNotIn('/opt/cue', body)
        self.assertNotIn('/var/lib/cue', body)

    def test_the_core_installer_and_unit_are_unchanged_by_the_display(self):
        for rel in ('install.sh', 'systemd/cue.service'):
            text = read(os.path.join(ROOT, 'deployment', rel))
            self.assertNotIn('cue-display', text, rel)
            self.assertNotIn('python3-usb', text, rel)
            self.assertNotIn('libusb', text, rel)


if __name__ == '__main__':
    unittest.main()
