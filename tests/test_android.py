"""The Android display application: its JVM unit tests, the byte stream the Python adapter really produces fed through
the Java receiver, and the APK build. Skipped where no JDK (or no pinned toolchain) is available; none of this is
evidence about the physical USB path or the ZenPad."""
import os
import re
import shutil
import subprocess
import tempfile
import unittest

from tests.displayrig import ROOT
from tests.test_display_adapter import Rig

ANDROID = os.path.join(ROOT, 'android')
BUILD = os.path.join(ANDROID, 'build')
needs_jdk = unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'no JDK installed')
needs_apk_tools = unittest.skipUnless(
    all(shutil.which(t) for t in ('javac', 'aapt', 'zipalign', 'apksigner', 'keytool'))
    and os.path.exists(os.path.join(ANDROID, '.toolchain', 'android-5.0.1', 'android.jar'))
    and os.path.exists(os.path.join(ANDROID, '.toolchain', 'r8-8.13.25.jar')),
    'APK tooling or the pinned toolchain is missing (android/build.sh toolchain)')


def sh(*args, **kw):
    return subprocess.run(list(args), capture_output=True, text=True, **kw)


@needs_jdk
class JvmTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = sh(os.path.join(ANDROID, 'build.sh'), 'test', timeout=300)

    def test_the_java_unit_tests_pass(self):
        self.assertEqual(self.build.returncode, 0, self.build.stdout + self.build.stderr)
        self.assertRegex(self.build.stdout, r'\d+ passed, 0 failed of \d+')
        self.assertNotIn('FAIL', self.build.stdout)

    def stream(self, seed, max_read):
        r = Rig()
        r.display()
        r.publish('state_ready', seq=1)
        r.tick()
        r.publish('state_playing', seq=2)
        r.tick()
        r.publish('audio_missing', seq=3)
        r.tick()
        r.tick(0.5, 7)                                   # the file stops advancing: stale notices
        r.publish('state_ready', seq=4)
        r.tick()
        data = bytes(r.bus.endpoints[-1].data)
        with tempfile.NamedTemporaryFile(suffix='.bin', delete=False) as f:
            f.write(data)
        self.addCleanup(os.unlink, f.name)
        out = sh('java', '-cp', os.path.join(BUILD, 'test-classes'), 'local.cue.display.StreamCheck', f.name, str(seed), str(max_read))
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout.strip().splitlines()

    def test_what_the_python_adapter_sends_is_what_the_java_receiver_understands(self):
        for seed, max_read in ((1, 300), (2, 7), (4, 1)):      # small reads: every event is seen
            lines = self.stream(seed, max_read)
            heads = [l.split('|')[0] for l in lines[:-1]]
            collapsed = [h for i, h in enumerate(heads) if i == 0 or h != heads[i - 1]]
            self.assertEqual(collapsed, ['READY', 'PLAYING', 'NOT READY', 'CONNECTION LOST', 'READY'], (seed, max_read, lines))
            self.assertEqual(lines[-1], 'errors=0 unsupported=0 ignored=0', (seed, max_read))
        lines = self.stream(3, 4096)                             # large reads: only the newest event of a read is applied
        self.assertEqual(lines[-2], 'READY|live', lines)
        self.assertEqual(lines[-1], 'errors=0 unsupported=0 ignored=0', lines)


@needs_apk_tools
class Apk(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = sh(os.path.join(ANDROID, 'build.sh'), 'reproduce', timeout=600)

    def test_the_apk_builds_and_is_reproducible(self):
        self.assertEqual(self.r.returncode, 0, self.r.stdout + self.r.stderr)
        self.assertIn('reproducible: identical', self.r.stdout)

    def test_the_apk_is_api_21_offline_and_native_code_free(self):
        apk = os.path.join(BUILD, 'a', 'cue-display.apk')
        badging = sh('aapt', 'dump', 'badging', apk).stdout
        self.assertIn("sdkVersion:'21'", badging)
        self.assertNotIn('uses-permission', badging)
        self.assertNotIn('native-code', badging)
        self.assertIn("uses-feature: name='android.hardware.usb.accessory'", badging)
        listing = sh('unzip', '-l', apk).stdout
        self.assertNotRegex(listing, r'\.so\b|lib/')
        names = set(re.findall(r'\s(\S+)$', listing, re.M))
        self.assertTrue({'classes.dex', 'AndroidManifest.xml', 'res/xml/accessory_filter.xml'} <= names)
        self.assertEqual(sh('apksigner', 'verify', '--min-sdk-version', '21', apk).returncode, 0)


if __name__ == '__main__':
    unittest.main()
