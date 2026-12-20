"""Dedicated-device provisioning of the Android display (PR 16): the read-only preflight, the reviewed hiding allowlist and
the governance that must not move. The decisions themselves (lock-task, maintenance, hiding, deprovisioning) are tested on the
JVM in android/app/src/test/java/local/cue/display/DedicatedTests.java and run through test_android. None of this is
evidence about the ZenPad: physical results live in docs/ACCEPTANCE.md."""
import os
import re
import stat
import subprocess
import tempfile
import unittest

from tests.displayrig import ROOT

ANDROID = os.path.join(ROOT, 'android')
PREFLIGHT = os.path.join(ANDROID, 'tools', 'preflight.sh')

FAKE_ADB = r'''#!/bin/sh
echo "$*" >> "$FAKE_ADB_LOG"
case "$1" in
  get-state) echo device ;;
  pull) : ;;
  shell)
    shift
    case "$*" in
      "getprop ro.product.model") echo "P01Z" ;;
      "getprop ro.build.version.sdk") echo "21" ;;
      "pm path local.cue.display") echo "package:/data/app/local.cue.display-1/base.apk" ;;
      "dumpsys device_policy") printf 'Device Policy Manager state:\n  Enabled Device Admins (User 0):\n' ;;
      "dumpsys account") echo "Accounts: 0" ;;
      "settings get global device_provisioned") echo 1 ;;
      "pm list packages -f") printf 'package:/system/app/A.apk=com.example.a\n' ;;
      *) : ;;
    esac ;;
  *) echo "unexpected adb call: $*" >&2; exit 9 ;;
esac
'''

ALLOWED = re.compile(
    r'^(get-state|pull .*|shell (getprop ro\..*|getprop persist\.sys\.timezone|pm list packages.*|pm list users|pm list features|'
    r'pm path local\.cue\.display|dumpsys (package local\.cue\.display|device_policy|account|battery|user)|'
    r'settings get (global (device_provisioned|adb_enabled|stay_on_while_plugged_in)|secure user_setup_complete|'
    r'system (screen_off_timeout|screen_brightness|screen_brightness_mode))|dpm|ls /data/system/device_owner\.xml))$')


class PreflightIsReadOnly(unittest.TestCase):
    def run_preflight(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        bindir = os.path.join(tmp.name, 'bin')
        os.mkdir(bindir)
        adb = os.path.join(bindir, 'adb')
        with open(adb, 'w') as f:
            f.write(FAKE_ADB)
        os.chmod(adb, os.stat(adb).st_mode | stat.S_IXUSR)
        log = os.path.join(tmp.name, 'calls.log')
        env = dict(os.environ, PATH=bindir + os.pathsep + os.environ['PATH'], FAKE_ADB_LOG=log)
        out = os.path.join(tmp.name, 'out')
        r = subprocess.run(['sh', PREFLIGHT, out], capture_output=True, text=True, env=env, timeout=60)
        calls = open(log).read().splitlines() if os.path.exists(log) else []
        return r, calls, out

    def test_it_runs_and_sends_only_inspection_commands(self):
        r, calls, out = self.run_preflight()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(calls)
        for c in calls:
            self.assertRegex(c, ALLOWED, 'not an inspection command: ' + c)
        self.assertIn('Nothing was changed on the tablet', r.stdout)
        self.assertTrue(os.path.exists(os.path.join(out, 'packages-all.txt')))

    def test_it_reports_what_matters_for_provisioning_without_predicting_the_outcome(self):
        r, _, _ = self.run_preflight()
        for needle in ('ro.build.version.sdk=21', 'RESULT: no device owner is recorded', 'device_provisioned=1', 'only known by attempting'):
            self.assertIn(needle, r.stdout)

    def test_it_never_prints_a_serial_number(self):
        r, calls, _ = self.run_preflight()
        self.assertFalse([c for c in calls if 'serialno' in c], calls)

    def test_the_script_has_no_mutating_adb_verb_and_refuses_unknown_commands(self):
        src = open(PREFLIGHT).read()
        code = '\n'.join(l for l in src.splitlines() if not l.lstrip().startswith('#'))
        for verb in ('install', 'uninstall', 'push', 'reboot', 'root', 'remount', 'sideload', 'forward', 'tcpip', 'wait-for'):
            self.assertIsNone(re.search(r'\badb\s+(-\w+\s+)*' + verb + r'\b', code), verb)
        self.assertIn('refuses a non-read-only command', code)


class HidingAllowlist(unittest.TestCase):
    def packages(self):
        text = open(os.path.join(ANDROID, 'app', 'src', 'main', 'assets', 'hide-allowlist.txt')).read()
        return [l.split('#')[0].strip() for l in text.splitlines() if l.split('#')[0].strip()]

    def test_every_entry_is_a_package_name_and_none_is_protected(self):
        java = open(os.path.join(ANDROID, 'app', 'src', 'main', 'java', 'local', 'cue', 'display', 'PackagePolicy.java')).read()
        exact = re.findall(r'"([a-z0-9_.]+)"', re.search(r'PROTECTED_EXACT = \{(.*?)\};', java, re.S).group(1))
        prefix = re.findall(r'"([a-z0-9_.]+)"', re.search(r'PROTECTED_PREFIX = \{(.*?)\};', java, re.S).group(1))
        for p in self.packages():
            self.assertRegex(p, r'^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)+$')
            self.assertNotIn(p, exact)
            self.assertFalse([x for x in prefix if p.startswith(x)], p)

    def test_the_package_inventory_is_not_committed(self):
        # hiding is applied only from a reviewed list; the raw device inventory names the device and stays out of Git
        for base, _, files in os.walk(ANDROID):
            if '.toolchain' in base or '.keystore' in base or os.sep + 'build' in base:
                continue
            for f in files:
                self.assertFalse(f.startswith('packages-') or f in ('installed.apk', 'device_policy.txt'), f)


class GovernanceDoesNotMove(unittest.TestCase):
    def test_the_v2_hold_text_is_unchanged(self):
        roadmap = open(os.path.join(ROOT, 'docs', 'ROADMAP.md')).read()
        self.assertIn('**Status: V2 IMPLEMENTATION HOLD IS IN FORCE.**', roadmap)

    def test_the_host_adapter_and_core_are_not_touched_by_dedicated_mode(self):
        # the Android side must stay a read-only receiver: no playback or control vocabulary in the app sources
        src = ''
        base = os.path.join(ANDROID, 'app', 'src', 'main', 'java')
        for d, _, files in os.walk(base):
            for f in files:
                src += open(os.path.join(d, f)).read()
        for banned in ('FileOutputStream', 'getOutputStream', '/run/cue', 'sendCommand'):
            self.assertNotIn(banned, src, banned)


if __name__ == '__main__':
    unittest.main()


class RecoveryReceiverIsNarrow(unittest.TestCase):
    """The ADB-assisted PIN recovery must stay a narrow, permission-gated reset, not a general command interface."""

    def source(self):
        base = os.path.join(ANDROID, 'app', 'src', 'main', 'java', 'local', 'cue', 'display')
        return open(os.path.join(base, 'RecoveryReceiver.java')).read()

    def test_it_accepts_no_parameter_and_only_resets_the_credential(self):
        src = self.source()
        self.assertNotIn('getStringExtra', src)
        self.assertNotIn('getExtras', src)
        self.assertNotIn('setPin', src)
        self.assertNotIn('authorize', src)
        self.assertIn('resetCredential()', src)

    def test_the_manifest_gates_it_and_requests_no_permission_itself(self):
        m = open(os.path.join(ANDROID, 'app', 'src', 'main', 'AndroidManifest.xml')).read()
        self.assertNotIn('uses-permission', m)
        self.assertIn('android:permission="android.permission.DUMP"', m)
