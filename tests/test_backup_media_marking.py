"""Transitional external preparation of backup media (PR 30 rounds 3 and final): `scripts/cue-mark-backup-media.py` writes only
the validated Cue marker to a volume the operator names. The volume is opened once and held; the confirmation is bound to that
held volume; the path is proved to still name it and its contents are inspected again immediately before the write; the write
goes through the held descriptor. It never formats, deletes or overwrites, and refuses a playback stick, the system, home and
working volumes and anything it cannot positively accept. Every observation of the host is injected, so no test depends on where
the machine puts its temporary directory. Temporary directories stand in for volumes; no device is touched."""
import importlib.util
import io
import os
import shutil
import tempfile
import unittest
from unittest import mock

from cue.media import model as M
from tests.backuprig import Lifecycle

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'scripts', 'cue-mark-backup-media.py')
spec = importlib.util.spec_from_file_location('cue_mark_backup_media', SCRIPT)
mark = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mark)


class Obs(mark.Observations):
    """Controlled observations: the volume is (or is not) a mount root; the host's volumes are whatever the test says."""

    def __init__(self, devices=None, is_root=True, hook=None):
        super().__init__(stat_dev=lambda p: (devices or {}).get(p), paths=tuple((w, p) for w, p in (devices_paths(devices))),
                         environ={})
        self.root_answer, self.hook, self.calls = is_root, hook, 0

    def is_volume_root(self, vol):
        self.calls += 1
        if self.hook:
            self.hook(self.calls)
        return self.root_answer


def devices_paths(devices):
    names = {'/sys': 'the system volume', '/home': 'your home folder volume', '/cwd': 'the current working volume',
             '/py': 'the Python installation volume', '/tool': 'the volume holding this tool'}
    return [(names[p], p) for p in (devices or {}) if p in names]


class Replace:
    """A stdin whose confirmation happens AFTER the volume was swapped for another one at the same path."""

    def __init__(self, swap, answer='yes\n'):
        self.swap, self.answer = swap, answer

    def readline(self):
        self.swap()
        return self.answer


class Volume(unittest.TestCase):
    def setUp(self):
        self.base = tempfile.mkdtemp(prefix='cue-vol-')
        self.addCleanup(shutil.rmtree, self.base, True)
        self.root = os.path.join(self.base, 'CUE_BACKUP')
        os.mkdir(self.root)
        self.dev = os.stat(self.root).st_dev

    def run_main(self, *args, answer='yes\n', obs=None, stdin=None, root=None):
        out = io.StringIO()
        code = mark.main([root or self.root, *args], stdin=stdin or io.StringIO(answer), out=out, obs=obs or Obs())
        return code, out.getvalue()

    def marker(self, root=None):
        return os.path.join(root or self.root, mark.MARKER_NAME)

    def assert_nothing_written(self, *roots):
        for r in roots or (self.root,):
            self.assertFalse(os.path.lexists(self.marker(r)), r)

    def swap_for_playback_stick(self):
        """The operator pulls the stick and plugs a Cue playback stick into the same path."""
        os.rename(self.root, self.root + '.original')
        os.mkdir(self.root)
        open(os.path.join(self.root, '01 Intro.wav'), 'wb').write(b'x')


class AcceptanceTests(Volume):
    def test_a_blank_volume_is_marked_with_a_marker_the_appliance_recognises(self):
        code, text = self.run_main()
        self.assertEqual(code, 0, text)
        status, _ = M.parse_marker(open(self.marker(), 'rb').read())
        self.assertEqual(status, 'valid')
        self.assertEqual(os.listdir(self.root), [mark.MARKER_NAME])           # exactly one file

    def test_the_tool_and_the_appliance_share_one_marker_contract(self):
        self.assertEqual((mark.MARKER_NAME, mark.MARKER_KIND, mark.MARKER_FORMAT, mark.AUDIO_EXTENSIONS),
                         (M.MARKER_NAME, M.MARKER_KIND, M.MARKER_FORMAT, M.AUDIO_EXTENSIONS))
        self.assertEqual(mark.encode_marker('0b4c1d2e-3f4a-4b5c-8d6e-7f8091a2b3c4', '2026-12-28'),
                         M.encode_marker('0b4c1d2e-3f4a-4b5c-8d6e-7f8091a2b3c4', '2026-12-28'))

    def test_the_tool_does_not_import_cue(self):
        src = open(SCRIPT).read()
        self.assertNotIn('import cue', src)
        self.assertNotIn('from cue', src)

    def test_housekeeping_folders_and_existing_archives_are_accepted_and_untouched(self):
        os.makedirs(os.path.join(self.root, 'System Volume Information'))
        os.makedirs(os.path.join(self.root, 'CUE_2026-12-27_v001_abcdef'))
        keep = os.path.join(self.root, 'CUE_2026-12-27_v001_abcdef', 'COMPLETE')
        open(keep, 'wb').write(b'archive')
        self.assertEqual(self.run_main()[0], 0)
        self.assertEqual(open(keep, 'rb').read(), b'archive')

    def test_an_already_marked_volume_is_reported_and_left_untouched(self):
        self.run_main()
        before = open(self.marker(), 'rb').read()
        code, text = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn('already marked', text)
        self.assertEqual(open(self.marker(), 'rb').read(), before)

    def test_the_marked_volume_is_a_usable_backup_target_on_the_appliance(self):
        self.run_main()
        data = open(self.marker(), 'rb').read()
        l = Lifecycle(media_dir=self.root)
        self.addCleanup(l.cleanup)
        l.seed(2, setlist=False)
        l.system.mutate('sdb', marker_bytes=data)
        d = l.manager.scan()[0]
        self.assertEqual((d.role, d.marker), (M.PREPARED_BACKUP, 'valid'))
        _, tx = l.backup('full', entity_ids=['s1'])
        self.assertTrue(tx['result']['ok'], tx)
        self.assertEqual(open(self.marker(), 'rb').read(), data)

    def test_the_manual_procedure_prints_a_valid_marker_and_touches_no_volume(self):
        out = io.StringIO()
        self.assertEqual(mark.main(['--print-marker'], out=out), 0)
        self.assertEqual(M.parse_marker(out.getvalue().encode())[0], 'valid')
        self.assertEqual(os.listdir(self.root), [])

    def test_a_computer_that_cannot_bind_the_write_to_the_volume_refuses_to_write(self):
        with mock.patch.object(mark, 'supported', lambda: False):
            code, text = self.run_main()
        self.assertEqual(code, 2)
        self.assertIn('--print-marker', text)
        self.assert_nothing_written()


class StaleConfirmationTests(Volume):
    """P03: the confirmation belongs to the volume that was inspected, never to a path."""

    def test_a_replacement_volume_after_confirmation_is_refused(self):
        code, text = self.run_main(stdin=Replace(self.swap_for_playback_stick))
        self.assertEqual(code, 2, text)
        self.assertIn('changed after you confirmed', text)
        self.assert_nothing_written(self.root, self.root + '.original')

    def test_the_replacement_playback_stick_is_never_marked(self):
        self.run_main(stdin=Replace(self.swap_for_playback_stick))
        self.assertEqual(os.listdir(self.root), ['01 Intro.wav'])

    def test_a_replacement_between_the_last_check_and_the_write_cannot_redirect_the_write(self):
        def swap_on_recheck(n):
            if n == 2:                               # the inspection immediately before the write
                self.swap_for_playback_stick()
        code, text = self.run_main('--yes', obs=Obs(hook=swap_on_recheck))
        self.assertEqual(os.listdir(self.root), ['01 Intro.wav'])                    # the replacement was never written
        self.assertTrue(os.path.exists(self.marker(self.root + '.original')))        # the confirmed volume was (held descriptor)

    def test_a_volume_that_disappears_after_confirmation_is_refused(self):
        code, text = self.run_main(stdin=Replace(lambda: os.rename(self.root, self.root + '.gone')))
        self.assertEqual(code, 2)
        self.assertIn('changed after you confirmed', text)
        self.assert_nothing_written(self.root + '.gone')

    def test_a_volume_that_gained_audio_after_confirmation_is_refused(self):
        code, text = self.run_main(stdin=Replace(lambda: open(os.path.join(self.root, 'a.mp3'), 'wb').write(b'x')))
        self.assertEqual(code, 2)
        self.assert_nothing_written()

    def test_a_marker_that_appears_during_the_run_is_never_replaced(self):
        real = os.open

        def racing(path, flags, mode=0o777, **kw):
            if str(path) == mark.MARKER_NAME and flags & os.O_EXCL:
                open(os.path.join(self.root, mark.MARKER_NAME), 'wb').write(b'other')
            return real(path, flags, mode, **kw)
        with mock.patch('os.open', racing), mock.patch.object(mark, 'supported', lambda: True):
            code, _ = self.run_main()
        self.assertEqual(code, 2)
        self.assertEqual(open(self.marker(), 'rb').read(), b'other')

    def test_cleanup_after_a_failed_write_never_removes_another_file_with_the_marker_name(self):
        def fail_and_replace(fd):
            os.unlink(self.marker())                     # someone swaps the file under the name while we are writing
            open(self.marker(), 'wb').write(b'belongs to somebody else')
            raise OSError(5, 'I/O error')
        with mock.patch('os.fsync', side_effect=fail_and_replace):
            code, text = self.run_main()
        self.assertEqual(code, 2)
        self.assertEqual(open(self.marker(), 'rb').read(), b'belongs to somebody else')

    def test_a_failed_write_removes_only_the_file_this_run_created(self):
        with mock.patch('os.fsync', side_effect=OSError(5, 'I/O error')):
            code, text = self.run_main()
        self.assertEqual(code, 2)
        self.assertIn('could not be written', text)
        self.assert_nothing_written()


class RefusalTests(Volume):
    def test_a_playback_stick_is_never_converted(self):
        open(os.path.join(self.root, '01 Intro.WAV'), 'wb').write(b'x')
        code, text = self.run_main('--allow-other-files')                     # the override never covers audio
        self.assertEqual(code, 2)
        self.assertIn('playback USB stick', text)
        self.assert_nothing_written()

    def test_other_files_need_an_explicit_override(self):
        open(os.path.join(self.root, 'notes.txt'), 'wb').write(b'x')
        self.assertEqual(self.run_main()[0], 2)
        self.assert_nothing_written()
        self.assertEqual(self.run_main('--allow-other-files')[0], 0)
        self.assertEqual(open(os.path.join(self.root, 'notes.txt'), 'rb').read(), b'x')

    def test_each_host_volume_is_refused_when_the_selected_volume_is_on_it_and_accepted_when_it_is_not(self):
        for path, what in (('/sys', 'system volume'), ('/home', 'home folder'), ('/cwd', 'working volume'),
                           ('/py', 'Python installation'), ('/tool', 'this tool')):
            with self.subTest(path):
                same = {'/sys': 1, '/home': 2, '/cwd': 3, '/py': 4, '/tool': 5}
                same[path] = self.dev                                          # the selected volume IS that host volume
                code, text = self.run_main(obs=Obs(devices=same))
                self.assertEqual(code, 2, text)
                self.assertIn(what, text)
                self.assert_nothing_written()
        different = {'/sys': self.dev + 1, '/home': self.dev + 2, '/cwd': self.dev + 3, '/py': self.dev + 4, '/tool': self.dev + 5}
        self.assertEqual(self.run_main(obs=Obs(devices=different))[0], 0)      # none matches: accepted

    def test_the_system_drive_variable_is_honoured(self):
        obs = Obs(devices={'/sys': self.dev + 1})
        obs.environ = {'SystemDrive': 'C:'}
        obs.stat_dev = lambda p: self.dev if p == 'C:' + os.sep else None
        code, text = self.run_main(obs=obs)
        self.assertEqual(code, 2)
        self.assertIn('system drive', text)

    def test_a_folder_that_is_not_a_volume_root_is_refused_by_the_real_check(self):
        sub = os.path.join(self.root, 'inside')
        os.makedirs(sub)
        out = io.StringIO()
        self.assertEqual(mark.main([sub, '--yes'], out=out, obs=mark.Observations(paths=())), 2)   # the production root check
        self.assertIn('ROOT of a mounted volume', out.getvalue())
        self.assertEqual(os.listdir(sub), [])

    def test_a_volume_root_check_that_says_no_is_respected(self):
        self.assertEqual(self.run_main(obs=Obs(is_root=False))[0], 2)
        self.assert_nothing_written()

    def test_relative_missing_and_symlinked_paths_are_refused(self):
        for bad in ('relative/path', os.path.join(self.root, 'missing')):
            self.assertEqual(mark.main([bad, '--yes'], out=io.StringIO(), obs=Obs()), 2)
        link = self.root + '-link'
        os.symlink(self.root, link)
        self.addCleanup(os.unlink, link)
        self.assertEqual(mark.main([link, '--yes'], out=io.StringIO(), obs=Obs()), 2)
        self.assert_nothing_written()

    def test_a_foreign_file_with_the_marker_name_is_never_overwritten(self):
        open(self.marker(), 'wb').write(b'not a marker')
        self.assertEqual(self.run_main()[0], 2)
        self.assertEqual(open(self.marker(), 'rb').read(), b'not a marker')

    def test_a_symlink_with_the_marker_name_is_refused(self):
        os.symlink('/etc/hostname', self.marker())
        self.assertEqual(self.run_main()[0], 2)
        self.assertTrue(os.path.islink(self.marker()))

    def test_declining_the_confirmation_and_dry_run_write_nothing(self):
        self.assertEqual(self.run_main(answer='no\n')[0], 1)
        self.assert_nothing_written()
        code, text = self.run_main('--dry-run')
        self.assertEqual(code, 0)
        self.assertIn('Dry run', text)
        self.assert_nothing_written()


if __name__ == '__main__':
    unittest.main()
