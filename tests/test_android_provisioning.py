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
    def test_the_v2_authorisation_record_is_present_and_the_hold_history_kept(self):
        # PR 20 replaced the hold by the owner's authorisation of 2026-12-25; the dedicated-device work must not move either record
        roadmap = open(os.path.join(ROOT, 'docs', 'ROADMAP.md')).read()
        self.assertIn('**Status: V2 DEVELOPMENT IS AUTHORISED', roadmap)
        self.assertIn('History: why the hold existed (preserved)', roadmap)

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

    def test_it_is_disabled_by_default_closes_itself_and_never_claims_to_be_adb_only(self):
        src = self.source()
        m = open(os.path.join(ANDROID, 'app', 'src', 'main', 'AndroidManifest.xml')).read()
        self.assertRegex(m, r'(?s)<receiver\s+android:name="\.RecoveryReceiver"\s+android:enabled="false"')
        self.assertIn('COMPONENT_ENABLED_STATE_DISABLED', src)
        self.assertIn('signature|system|development', src)
        # the permission is not ADB-only: no source, manifest or document may say that it is
        wrong = re.compile(r'(held|sent)\s+only\s+by\s+(the\s+)?ADB|only\s+(the\s+)?ADB\s+shell\s+(and|or)\s+the\s+system|ADB-only|ADB shell \(and the system\) holds', re.I)
        for rel in ('android/app/src/main/java/local/cue/display/RecoveryReceiver.java', 'android/app/src/main/AndroidManifest.xml',
                    'docs/DISPLAY-PROVISIONING.md', 'docs/adr/0032-dedicated-android-display-device.md', 'android/README.md'):
            text = open(os.path.join(ROOT, rel)).read()
            for line in text.splitlines():
                if wrong.search(line) and 'NOT' not in line and 'not ' not in line:
                    self.fail(rel + ' still describes DUMP as ADB-only: ' + line.strip())

    def test_the_manifest_gates_it_and_requests_no_permission_itself(self):
        m = open(os.path.join(ANDROID, 'app', 'src', 'main', 'AndroidManifest.xml')).read()
        self.assertNotIn('uses-permission', m)
        self.assertIn('android:permission="android.permission.DUMP"', m)


FAKE_ADB_HOLDERS = r'''#!/bin/sh
echo "$*" >> "$FAKE_ADB_LOG"
case "$1" in
  get-state) echo device ;;
  shell)
    shift
    case "$*" in
      "pm list packages") printf 'package:com.example.holder\r\npackage:com.example.plain\r\npackage:local.cue.display\r\n' ;;
      "dumpsys package com.example.holder") printf 'Packages:\n  Package [com.example.holder] (1):\n    install permissions:\n      android.permission.DUMP: granted=true\n      android.permission.INTERNET: granted=true\n' ;;
      "dumpsys package com.example.plain") printf 'Packages:\n  Package [com.example.plain] (2):\n    install permissions:\n      android.permission.INTERNET: granted=true\n' ;;
      "dumpsys package local.cue.display") printf 'Packages:\n  Package [local.cue.display] (3):\n    grantedPermissions:\n' ;;
      *) : ;;
    esac ;;
  *) echo "unexpected adb call: $*" >&2; exit 9 ;;
esac
'''

HOLDERS = os.path.join(ANDROID, 'tools', 'permission-holders.sh')


class PermissionHoldersIsReadOnly(unittest.TestCase):
    """The inspection that decides who can send the PIN-reset broadcast must itself change nothing."""

    def run_script(self, *args, adb_text=FAKE_ADB_HOLDERS):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        bindir = os.path.join(tmp.name, 'bin')
        os.mkdir(bindir)
        adb = os.path.join(bindir, 'adb')
        with open(adb, 'w') as f:
            f.write(adb_text)
        os.chmod(adb, os.stat(adb).st_mode | stat.S_IXUSR)
        log = os.path.join(tmp.name, 'calls.log')
        env = dict(os.environ, PATH=bindir + os.pathsep + os.environ['PATH'], FAKE_ADB_LOG=log)
        r = subprocess.run(['sh', HOLDERS, *args], capture_output=True, text=True, env=env, timeout=60)
        calls = open(log).read().splitlines() if os.path.exists(log) else []
        return r, calls

    def test_it_sends_only_the_package_list_and_per_package_dumps(self):
        r, calls = self.run_script()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for c in calls:
            self.assertRegex(c, r'^(get-state|shell (pm list packages|dumpsys package [A-Za-z0-9._]+))$', c)
        self.assertIn('Nothing was changed on the tablet', r.stdout)

    def test_it_finds_a_holder_and_does_not_blame_the_others(self):
        r, _ = self.run_script()
        self.assertIn('com.example.holder', r.stdout)
        self.assertNotIn('  com.example.plain', r.stdout)
        self.assertIn('packages holding it: 1', r.stdout)
        self.assertIn('NOT limited to the ADB shell', open(HOLDERS).read())

    def test_a_readable_format_is_counted_as_readable(self):
        r, _ = self.run_script()
        self.assertIn('with a readable permission list: 3', r.stdout, r.stdout)    # all three print a permissions section
        self.assertNotIn('could not tell', r.stdout)

    def test_an_unreadable_dump_is_reported_as_could_not_tell_not_as_nobody(self):
        blind = FAKE_ADB_HOLDERS.replace('install permissions:', 'x').replace('grantedPermissions:', 'x')
        r, _ = self.run_script(adb_text=blind)
        self.assertIn('could not tell', r.stdout)
        self.assertNotIn('no installed package is recorded', r.stdout)

    def test_it_rejects_a_permission_argument_that_is_not_a_name(self):
        r, calls = self.run_script('x;reboot')
        self.assertEqual(r.returncode, 2)
        self.assertEqual(calls, [])
