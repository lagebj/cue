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
        with open(self.fake, 'w') as f:       # FAIL_ON=reload|trigger makes that subcommand fail
            f.write('#!/bin/sh\necho "$@" >> "$LOG"\ncase "$1" in\n  control) [ "${FAIL_ON:-}" = reload ] && exit 1 ;;\n'
                    '  trigger) [ "${FAIL_ON:-}" = trigger ] && exit 1 ;;\nesac\nexit 0\n')
        os.chmod(self.fake, 0o755)
        self.cfgs = 0

    def config(self, body):
        self.cfgs += 1
        path = os.path.join(self.tmp, f'config{self.cfgs}.yaml')
        with open(path, 'w') as f:
            f.write(body)
        return path

    def ctl(self, enabled='true', vid="'1a2b'", pid="'3c4d'"):
        return self.config(f"controller:\n  enabled: {enabled}\n  device:\n    vendor_id: {vid}\n    product_id: {pid}\n")

    def run_rule(self, cfg, fail_on='', expect=0):
        r = subprocess.run(['sh', os.path.join(ROOT, 'deployment', 'controller-rule.sh'), cfg,
                            os.path.join(ROOT, 'deployment', 'udev', '70-cue-controller.rules.example'), self.rule],
                           capture_output=True, text=True,
                           env={**os.environ, 'UDEVADM': self.fake, 'LOG': self.log, 'FAIL_ON': fail_on})
        self.assertEqual(r.returncode, expect, r.stdout + r.stderr)
        return r

    def calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log) as f:
            return f.read().splitlines()

    RELOAD, TRIGGER = 'control --reload', 'trigger --subsystem-match=input --action=change'

    def text(self):
        with open(self.rule) as f:
            return f.read()

    def ids_in_rule(self):
        import re
        t = self.text()
        return re.search(r'idVendor\}=="(\w+)"', t).group(1), re.search(r'idProduct\}=="(\w+)"', t).group(1)

    # -- install / replace / remove, and the exact udev sequence ---------------------------------------------
    def test_first_install_then_every_repeat_reloads_and_triggers_in_order(self):
        self.run_rule(self.ctl())
        self.assertEqual(self.ids_in_rule(), ('1a2b', '3c4d'))
        self.assertEqual(oct(os.stat(self.rule).st_mode & 0o777), '0o644')
        self.assertEqual(self.calls(), [self.RELOAD, self.TRIGGER])
        self.assertEqual(self.text().count('\n'), 1)               # exactly one rule line, comments stripped
        self.run_rule(self.ctl())                                  # unchanged file: still converges the udev state
        self.assertEqual(self.calls(), [self.RELOAD, self.TRIGGER] * 2)
        self.assertEqual([n for n in os.listdir(self.tmp) if '.new' in n], [])

    def test_changing_controller_identity_replaces_the_rule(self):
        self.run_rule(self.ctl())
        self.run_rule(self.ctl(vid="'dead'", pid="'beef'"))
        self.assertEqual(self.ids_in_rule(), ('dead', 'beef'))
        self.assertNotIn('1a2b', self.text())
        self.assertEqual(self.calls(), [self.RELOAD, self.TRIGGER] * 2)

    def test_disabling_removes_the_managed_rule_only_and_repeats_converge(self):
        self.run_rule(self.ctl())
        r = self.run_rule(self.ctl(enabled='false'))
        self.assertFalse(os.path.exists(self.rule))
        self.assertIn('removed', r.stdout)
        self.assertIn('reconnect', r.stdout)                       # live nodes keep their permissions: say so
        self.assertEqual(self.calls(), [self.RELOAD, self.TRIGGER] * 2)
        self.run_rule(self.ctl(enabled='false'))                   # repeated removal
        self.assertEqual(self.calls(), [self.RELOAD, self.TRIGGER] * 3)
        with open(self.other) as f:
            self.assertEqual(f.read(), '# operator rule\n')

    def test_unrelated_rule_files_are_never_modified(self):
        before = os.stat(self.other).st_mtime_ns
        for cfg in (self.ctl(), self.ctl(enabled='false'), self.ctl(vid="'zz'")):
            self.run_rule(cfg, expect=2 if 'zz' in open(cfg).read() else 0)
        self.assertEqual(os.stat(self.other).st_mtime_ns, before)

    # -- failure and interruption: a later run must finish the job -------------------------------------------
    def test_failed_reload_is_reported_and_retried(self):
        r = self.run_rule(self.ctl(), fail_on='reload', expect=1)
        self.assertIn('reload', r.stderr)
        self.assertEqual(self.calls(), [self.RELOAD])               # trigger is not attempted after a failed reload
        self.run_rule(self.ctl())
        self.assertEqual(self.calls(), [self.RELOAD, self.RELOAD, self.TRIGGER])

    def test_failed_trigger_is_reported_and_retried(self):
        r = self.run_rule(self.ctl(), fail_on='trigger', expect=1)
        self.assertIn('trigger', r.stderr)
        self.run_rule(self.ctl())
        self.assertEqual(self.calls(), [self.RELOAD, self.TRIGGER, self.RELOAD, self.TRIGGER])

    def test_failed_removal_operations_are_retried(self):
        self.run_rule(self.ctl())
        for fail in ('reload', 'trigger'):
            self.run_rule(self.ctl(enabled='false'), fail_on=fail, expect=1)
            self.assertFalse(os.path.exists(self.rule))
            open(self.log, 'w').close()
            self.run_rule(self.ctl(enabled='false'))
            self.assertEqual(self.calls(), [self.RELOAD, self.TRIGGER], fail)

    def test_interrupted_install_and_removal_converge_on_the_next_run(self):
        # killed after the file was replaced but before udev was told, leaving a temp file behind
        with open(self.rule, 'w') as f:
            f.write('stale\n')
        stale_tmp = self.rule + '.new.99999'
        with open(stale_tmp, 'w') as f:
            f.write('partial')
        self.run_rule(self.ctl())
        self.assertEqual(self.ids_in_rule(), ('1a2b', '3c4d'))
        self.assertFalse(os.path.exists(stale_tmp))
        self.assertEqual(self.calls(), [self.RELOAD, self.TRIGGER])
        os.remove(self.rule)                                       # killed after removal, before udev was told
        open(self.log, 'w').close()
        self.run_rule(self.ctl(enabled='false'))
        self.assertEqual(self.calls(), [self.RELOAD, self.TRIGGER])

    # -- one interpretation of controller ids, shared with the application -----------------------------------
    def test_valid_identifiers_are_normalised_exactly_as_the_application_reads_them(self):
        cases = {("'04B3'", "'3108'"): ('04b3', '3108'), ("'0x04b3'", "'0x3108'"): ('04b3', '3108'),
                 ("'4b3'", "'c4d'"): ('04b3', '0c4d'), ('" 1a2b "', "'  0xC4D'"): ('1a2b', '0c4d'),
                 ("'0'", "'f'"): ('0000', '000f')}
        for (v, p), expected in cases.items():
            with self.subTest(v=v, p=p):
                cfg = self.ctl(vid=v, pid=p)
                self.run_rule(cfg)
                self.assertEqual(self.ids_in_rule(), expected)
                data = __import__('yaml').safe_load(open(cfg))
                data['controller']['mappings'] = {'KEY_F1': 'GO'}
                app = config.parse({**data, 'setlist': {'source_mode': 'directory', 'source_directory': self.tmp},
                                    'audio': {'backend': 'null_sink'}})
                ident = app.controller.device
                self.assertEqual(('%04x' % ident.vendor_id, '%04x' % ident.product_id), expected)

    def test_disabled_absent_and_placeholder_controllers_remove_the_managed_rule(self):
        cases = {'disabled': self.ctl(enabled='false'), 'disabled with junk ids': self.ctl(enabled='false', vid="'zz'"),
                 'no controller section': self.config("setlist:\n  source_mode: usb\n"),
                 'null section': self.config("controller:\n"), 'placeholders': self.ctl(vid="'XXXX'", pid="'YYYY'"),
                 'lowercase placeholders': self.ctl(vid="'xxxx'", pid="'yyyy'")}
        for name, cfg in cases.items():
            with self.subTest(name):
                self.run_rule(self.ctl())
                self.assertTrue(os.path.exists(self.rule))
                open(self.log, 'w').close()
                self.run_rule(cfg)
                self.assertFalse(os.path.exists(self.rule))
                self.assertEqual(self.calls(), [self.RELOAD, self.TRIGGER])

    def test_invalid_configuration_never_masquerades_as_disabled(self):
        cases = {'bad hex': self.ctl(vid="'zz12'"), 'too long': self.ctl(vid="'12345'"), 'empty': self.ctl(vid="''"),
                 'unquoted number': self.ctl(vid='1234'), 'one placeholder only': self.ctl(vid="'1a2b'", pid="'YYYY'"),
                 'injection': self.ctl(vid="'1a2b/;rm'"), 'enabled not bool': self.ctl(enabled="'yes'"),
                 'controller not a mapping': self.config("controller: [1, 2]\n"),
                 'device missing': self.config("controller:\n  enabled: true\n"),
                 'device not a mapping': self.config("controller:\n  enabled: true\n  device: 5\n"),
                 'not yaml': self.config("controller: [\n"), 'not a mapping': self.config("- a\n"),
                 'missing file': os.path.join(self.tmp, 'nope.yaml')}
        for name, cfg in cases.items():
            with self.subTest(name):
                self.run_rule(self.ctl())
                before = self.text()
                open(self.log, 'w').close()
                r = self.run_rule(cfg, expect=2)
                self.assertEqual(self.text(), before, 'an invalid config must leave the existing rule alone')
                self.assertEqual(self.calls(), [])                  # and must not touch udev
                self.assertTrue(r.stderr.strip(), 'the problem is reported')
        os.remove(self.rule)
        r = self.run_rule(self.ctl(vid="'zz'"), expect=2)           # nothing is installed for invalid ids either
        self.assertFalse(os.path.exists(self.rule))

    def test_the_installer_delegates_to_the_managed_rule_script_and_reports_its_failure(self):
        text = read('deployment', 'install.sh')
        self.assertIn('controller-rule.sh', text)
        self.assertIn('RULE_RC', text)                              # failure is surfaced, not swallowed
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
