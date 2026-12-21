"""The Python reference decisions that the Android implementation must reproduce (see tests/display_parity.py),
plus the consistency of the Android identity and permissions with the host adapter."""
import json
import os
import re
import unittest

from cue.display import aoa
from tests import display_parity as dp

GOLDEN = os.path.join(dp.ROOT, 'tests', 'fixtures', 'display', 'parity.json')
ANDROID = os.path.join(dp.ROOT, 'android', 'app', 'src', 'main')


class Golden(unittest.TestCase):
    def test_the_recorded_decisions_are_the_references_current_decisions(self):
        doc = dp.document()
        if os.environ.get('CUE_UPDATE_FIXTURES'):
            with open(GOLDEN, 'w', encoding='utf-8') as f:
                json.dump(doc, f, indent=None, separators=(',', ':'), sort_keys=True, ensure_ascii=True)
                f.write('\n')
        with open(GOLDEN, encoding='utf-8') as f:
            self.assertEqual(json.load(f), json.loads(json.dumps(doc)),
                             'regenerate deliberately: CUE_UPDATE_FIXTURES=1 python3 -m unittest tests.test_display_parity')

    def test_the_scenarios_exercise_every_state_the_android_screen_must_tell_apart(self):
        seen = {s['link'] for sc in dp.scenarios() for st in sc['steps'] for s in [st['expect']]}
        self.assertEqual(seen, {'waiting', 'live', 'stale', 'incompatible', 'invalid', 'shutdown'})
        headlines = {st['expect']['headline'] for sc in dp.scenarios() for st in sc['steps']}
        for h in ('READY', 'READY: CHECK WARNINGS', 'NOT READY', 'NO SETLIST', 'SET COMPLETE', 'ERROR', 'PLAYING', 'STARTING', 'STOPPING',
                  'STARTING UP', 'CONNECTION LOST', 'WAITING FOR CUE', 'INVALID STATUS', 'INCOMPATIBLE STATUS VERSION', 'CUE SHUTTING DOWN'):
            self.assertIn(h, headlines)


class AndroidIdentity(unittest.TestCase):
    def read(self, rel):
        with open(os.path.join(ANDROID, rel), encoding='utf-8') as f:
            return f.read()

    def test_the_accessory_filter_matches_what_the_host_sends(self):
        text = self.read('res/xml/accessory_filter.xml')
        attrs = dict(re.findall(r'(manufacturer|model|version)="([^"]*)"', text))
        self.assertEqual(attrs, {'manufacturer': aoa.IDENTITY[aoa.STR_MANUFACTURER], 'model': aoa.IDENTITY[aoa.STR_MODEL],
                                 'version': aoa.IDENTITY[aoa.STR_VERSION]})

    def test_the_manifest_is_offline_and_declares_only_the_accessory(self):
        m = self.read('AndroidManifest.xml')
        self.assertNotIn('android.permission.INTERNET', m)
        self.assertNotIn('uses-permission', m)
        self.assertIn('android.hardware.usb.accessory', m)
        self.assertIn('android.hardware.usb.action.USB_ACCESSORY_ATTACHED', m)
        self.assertIn('minSdkVersion="21"', m)
        self.assertIn('android:allowBackup="false"', m)
        self.assertNotIn('android:debuggable', m)

    def test_dedicated_mode_components_are_inert_and_least_privilege(self):
        """Device Owner support adds no permission and no exported control path: the HOME trampoline is disabled by default, the
        maintenance screen is not exported, and the admin receiver is protected by the system's bind permission."""
        m = self.read('AndroidManifest.xml')
        self.assertNotIn('uses-permission', m)
        self.assertRegex(m, r'(?s)<activity\s+android:name="\.Home"\s+android:enabled="false"')
        self.assertRegex(m, r'(?s)<activity\s+android:name="\.MaintenanceActivity"[^>]*android:exported="false"')
        self.assertRegex(m, r'(?s)<receiver[^>]*android:name="\.DeviceAdmin"[^>]*android:permission="android.permission.BIND_DEVICE_ADMIN"')
        self.assertEqual(m.count('<receiver'), 2, 'the device-admin receiver and the ADB-gated PIN recovery receiver, nothing else')
        # the recovery receiver can only be sent by holders of DUMP (the ADB shell, the system), never by an installed app
        self.assertRegex(m, r'(?s)<receiver\s+android:name="\.RecoveryReceiver"\s+android:enabled="false"\s+android:exported="true"\s+android:permission="android.permission.DUMP"')
        self.assertEqual(m.count('local.cue.display.RESET_MAINTENANCE_PIN'), 1, 'one recovery action')
        self.assertNotIn('android.intent.category.HOME', m.split('android:name=".Home"')[0], 'the always-on activities are never a launcher')
        admin = self.read(os.path.join('res', 'xml', 'device_admin.xml'))
        self.assertNotIn('<force-lock', admin)
        self.assertNotIn('<wipe-data', admin)
        self.assertNotIn('<reset-password', admin)

    def test_no_network_or_forbidden_apis_in_the_sources(self):
        src = os.path.join(ANDROID, 'java')
        text = ''
        for base, _, files in os.walk(src):
            for f in files:
                with open(os.path.join(base, f), encoding='utf-8') as fh:
                    text += fh.read()
        for banned in ('java.net.', 'WebView', 'HttpURLConnection', 'Socket', 'android.bluetooth', 'android.net.wifi', 'ConnectivityManager',
                       'google', 'firebase', 'analytics', 'Runtime.getRuntime().exec', 'ProcessBuilder'):
            self.assertNotIn(banned, text, banned)


if __name__ == '__main__':
    unittest.main()
