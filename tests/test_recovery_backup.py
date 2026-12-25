"""deployment/backup-appliance.sh: the operator-run recovery backup and its non-destructive verification. Everything runs against a
scratch root below /tmp (CUE_BACKUP_TEST_ROOT); nothing here touches the real appliance, installs or starts anything."""
import hashlib
import os
import shutil
import stat
import subprocess
import tarfile
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, 'deployment', 'backup-appliance.sh')

FILES = {
    'etc/cue/config.yaml': ('0640', 'audio:\n  device: x\n'),
    'etc/cue/display.yaml': ('0644', 'display:\n  usb_port: "pci-0000:00:1a.0-usb-0:1.1"\n'),
    'opt/cue/VERSION': ('0644', 'a37908f\n'),
    'opt/cue/cue/__init__.py': ('0644', '"""cue"""\n'),
    'opt/cue-display/cue-display': ('0755', '#!/bin/sh\n'),
    'opt/cue-display/cue/aoa.py': ('0644', 'x = 1\n'),
    'etc/systemd/system/cue.service': ('0644', '[Service]\n'),
    'etc/systemd/system/cue-display.service': ('0644', '[Service]\n'),
    'etc/udev/rules.d/70-cue-controller.rules': ('0644', '# r\n'),
    'etc/udev/rules.d/71-cue-display.rules': ('0644', '# r\n'),
    'etc/polkit-1/rules.d/50-cue-udisks.rules': ('0644', '// r\n'),
    'etc/systemd/logind.conf.d/50-cue.conf': ('0644', '[Login]\n'),
    'etc/systemd/sleep.conf.d/50-cue.conf': ('0644', '[Sleep]\n'),
    'etc/default/grub': ('0644', 'GRUB_TIMEOUT=5\n'),
    'etc/fstab': ('0644', '# fstab\n'),
    'etc/hostname': ('0644', 'cue\n'),
}


def slurp(path, mode='r'):
    with open(path, mode) as f:
        return f.read()


def sha(path):
    with open(path, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


class Rig(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(dir='/tmp')
        self.root = os.path.join(self.tmp, 'root')
        self.out = os.path.join(self.tmp, 'out')
        for rel, (mode, text) in FILES.items():
            p = os.path.join(self.root, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, 'w') as f:
                f.write(text)
            os.chmod(p, int(mode, 8))
        wants = os.path.join(self.root, 'etc/systemd/system/multi-user.target.wants')
        os.makedirs(wants)
        os.symlink('/etc/systemd/system/cue.service', os.path.join(wants, 'cue.service'))
        os.symlink('/etc/systemd/system/cue-display.service', os.path.join(wants, 'cue-display.service'))
        cache = os.path.join(self.root, 'var/lib/cue/setlists/generations/g1/audio')
        os.makedirs(cache)
        with open(os.path.join(cache, '01 song.wav'), 'wb') as f:
            f.write(b'RIFF' + b'\0' * 4096)                  # stands in for regenerable audio
        self.env = dict(os.environ, CUE_BACKUP_TEST_ROOT=self.root)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_script(self, *args, **env):
        return subprocess.run(['bash', SCRIPT, *args], env=dict(self.env, **env), capture_output=True, text=True)

    def create(self, **env):
        r = self.run_script('create', self.out, **env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def snapshot(self):
        snap = {}
        for d, _, fs in os.walk(self.root):
            for f in fs:
                p = os.path.join(d, f)
                snap[p] = (os.path.islink(p) and os.readlink(p)) or (sha(p), stat.S_IMODE(os.lstat(p).st_mode))
        return snap


class Create(Rig):
    def test_the_archive_holds_every_expected_path_with_its_permissions(self):
        self.create()
        with tarfile.open(os.path.join(self.out, 'appliance-config.tgz')) as t:
            members = {m.name: m for m in t.getmembers()}
        for rel, (mode, _) in FILES.items():
            self.assertIn(rel, members, rel)
            self.assertEqual(oct(members[rel].mode & 0o7777), oct(int(mode, 8)), rel)
        self.assertTrue(members['etc/systemd/system/multi-user.target.wants/cue.service'].issym())

    def test_the_audio_cache_is_never_archived_only_listed_and_measured(self):
        self.create()
        with tarfile.open(os.path.join(self.out, 'appliance-config.tgz')) as t:
            self.assertFalse([m.name for m in t.getmembers() if 'var/lib/cue' in m.name or m.name.endswith('.wav')])
        listing = slurp(os.path.join(self.out, 'cache-listing.txt'))
        self.assertIn('setlists', listing)

    def test_the_outputs_are_private_and_checksummed(self):
        self.create()
        self.assertEqual(stat.S_IMODE(os.stat(self.out).st_mode), 0o700)
        sums = slurp(os.path.join(self.out, 'SHA256SUMS')).split('\n')
        names = {l.split(None, 1)[1].lstrip('*') for l in sums if l}
        self.assertIn('appliance-config.tgz', names)
        self.assertIn('inventory.txt', names)
        for l in filter(None, sums):
            digest, name = l.split(None, 1)
            self.assertEqual(sha(os.path.join(self.out, name.lstrip('*'))), digest, name)

    def test_the_inventories_name_the_baseline(self):
        self.create()
        inv = slurp(os.path.join(self.out, 'inventory.txt'))
        self.assertIn('a37908f', inv)                      # /opt/cue/VERSION
        for name in ('dpkg-all.tsv', 'apt-manual.txt', 'systemd-state.txt', 'accounts.txt', 'live-meta.txt', 'live-files.sha256', 'df.txt'):
            self.assertTrue(os.path.exists(os.path.join(self.out, name)), name)

    def test_a_missing_expected_path_stops_the_backup_and_names_it(self):
        os.remove(os.path.join(self.root, 'etc/polkit-1/rules.d/50-cue-udisks.rules'))
        r = self.run_script('create', self.out)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('50-cue-udisks.rules', r.stdout + r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.out, 'appliance-config.tgz')))

    def test_too_little_free_space_stops_before_anything_is_written(self):
        r = self.run_script('create', self.out, CUE_BACKUP_MIN_FREE_KB=str(10 ** 12))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('free', (r.stdout + r.stderr).lower())
        self.assertFalse(os.path.exists(self.out))

    def test_it_refuses_an_existing_output_directory(self):
        os.makedirs(self.out)
        r = self.run_script('create', self.out)
        self.assertNotEqual(r.returncode, 0)

    def test_creating_and_verifying_never_change_the_system_tree(self):
        before = self.snapshot()
        self.create()
        self.assertEqual(self.run_script('verify', self.out).returncode, 0)
        self.assertEqual(self.snapshot(), before)


class Failure(Rig):
    @unittest.skipIf(os.geteuid() == 0, 'root can read a mode 000 file')
    def test_a_failed_create_removes_its_incomplete_directory(self):
        os.chmod(os.path.join(self.root, 'etc/cue/config.yaml'), 0)
        r = self.run_script('create', self.out)
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(os.path.exists(self.out), r.stdout + r.stderr)

    def test_outside_test_mode_the_root_is_slash_and_never_an_empty_string(self):
        # Regression (2026-12-25): with an empty root, `tar -C ""` failed on the real appliance, which the scratch-root tests missed.
        text = slurp(SCRIPT)
        self.assertRegex(text, r'(?m)^ROOT=/$')
        self.assertNotIn('"$ROOT/', text)
        self.assertRegex(text, r'R=\$\{ROOT%/\}')


class Verify(Rig):
    def test_a_good_backup_verifies_and_equals_the_live_files(self):
        self.create()
        r = self.run_script('verify', self.out)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('integrity: ok', r.stdout)
        self.assertIn('restored copy equals the recorded files', r.stdout)
        self.assertIn('equals the live system', r.stdout)

    def test_a_changed_live_file_is_reported_but_does_not_fail_the_backup(self):
        self.create()
        with open(os.path.join(self.root, 'etc/cue/display.yaml'), 'a') as f:
            f.write('# edited later\n')
        r = self.run_script('verify', self.out)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('DIFFERS FROM LIVE', r.stdout)
        self.assertIn('etc/cue/display.yaml', r.stdout)

    def test_a_damaged_archive_fails_verification(self):
        self.create()
        p = os.path.join(self.out, 'appliance-config.tgz')
        data = bytearray(slurp(p, 'rb'))
        data[len(data) // 2] ^= 0xFF
        with open(p, 'wb') as f:
            f.write(bytes(data))
        r = self.run_script('verify', self.out)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('integrity', (r.stdout + r.stderr).lower())

    def test_a_missing_output_directory_is_an_error(self):
        r = self.run_script('verify', os.path.join(self.tmp, 'nope'))
        self.assertNotEqual(r.returncode, 0)

    def test_the_restore_goes_to_a_temporary_directory_that_is_removed(self):
        self.create()
        before = set(os.listdir(self.tmp))
        self.run_script('verify', self.out)
        self.assertEqual(set(os.listdir(self.tmp)), before)


class Usage(unittest.TestCase):
    def test_unknown_commands_and_a_non_root_run_outside_test_mode_are_refused(self):
        r = subprocess.run(['bash', SCRIPT, 'frobnicate'], capture_output=True, text=True, env=dict(os.environ, CUE_BACKUP_TEST_ROOT=tempfile.mkdtemp(dir='/tmp')))
        self.assertNotEqual(r.returncode, 0)
        env = {k: v for k, v in os.environ.items() if k != 'CUE_BACKUP_TEST_ROOT'}
        r = subprocess.run(['bash', SCRIPT, 'create', '/tmp/should-not-exist-cue-backup'], capture_output=True, text=True, env=env)
        if os.geteuid() != 0:
            self.assertNotEqual(r.returncode, 0)
            self.assertIn('root', (r.stdout + r.stderr).lower())
            self.assertFalse(os.path.exists('/tmp/should-not-exist-cue-backup'))


if __name__ == '__main__':
    unittest.main()
