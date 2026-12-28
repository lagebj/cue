"""Transitional external preparation of backup media (PR 30 round 3): `scripts/cue-mark-backup-media.py` writes only the
validated Cue marker to an explicitly named, already formatted, blank removable volume. It never formats, deletes or overwrites,
refuses a playback stick, the system volume and anything it cannot positively accept, and its marker is recognised by the
appliance's own rules. Temporary directories stand in for volumes; no device is touched."""
import importlib.util
import io
import os
import shutil
import tempfile
import unittest
from unittest import mock

from cue.media import model as M
from tests import mediarig as R
from tests.backuprig import Lifecycle

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'scripts', 'cue-mark-backup-media.py')
spec = importlib.util.spec_from_file_location('cue_mark_backup_media', SCRIPT)
mark = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mark)


class Volume(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix='cue-vol-')
        self.addCleanup(shutil.rmtree, self.root, True)
        p = mock.patch('os.path.ismount', lambda path: os.path.abspath(path) == self.root)
        p.start()
        self.addCleanup(p.stop)

    def run_main(self, *args, answer='yes\n', forbidden=None):
        out = io.StringIO()
        with mock.patch.object(mark, 'forbidden_devices', lambda: forbidden or {}):
            code = mark.main([self.root, *args], stdin=io.StringIO(answer), out=out)
        return code, out.getvalue()

    def marker(self):
        return os.path.join(self.root, mark.MARKER_NAME)

    def assert_nothing_written(self):
        self.assertFalse(os.path.lexists(self.marker()))


class AcceptanceTests(Volume):
    def test_a_blank_volume_is_marked_with_a_marker_the_appliance_recognises(self):
        code, text = self.run_main()
        self.assertEqual(code, 0, text)
        data = open(self.marker(), 'rb').read()
        status, m = M.parse_marker(data)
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
        self.assertEqual(open(self.marker(), 'rb').read(), data)             # the backup did not alter the marker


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

    def test_the_system_working_and_home_volumes_are_refused(self):
        real = mark.forbidden_devices()
        self.assertTrue(real)                                                 # the working directory's volume is among them
        code, text = self.run_main(forbidden=real)
        self.assertEqual(code, 2)
        self.assertIn('can never be backup media', text)
        self.assert_nothing_written()

    def test_a_folder_that_is_not_a_volume_root_is_refused(self):
        sub = os.path.join(self.root, 'inside')
        os.makedirs(sub)
        out = io.StringIO()
        self.assertEqual(mark.main([sub, '--yes'], out=out), 2)
        self.assertIn('ROOT of a mounted volume', out.getvalue())
        self.assertEqual(os.listdir(sub), [])

    def test_relative_missing_and_symlinked_paths_are_refused(self):
        for bad in ('relative/path', os.path.join(self.root, 'missing')):
            self.assertEqual(mark.main([bad, '--yes'], out=io.StringIO()), 2)
        link = self.root + '-link'
        os.symlink(self.root, link)
        self.addCleanup(os.unlink, link)
        self.assertEqual(mark.main([link, '--yes'], out=io.StringIO()), 2)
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

    def test_a_failed_write_removes_only_the_file_this_run_created(self):
        with mock.patch('os.fsync', side_effect=OSError(5, 'I/O error')):
            code, text = self.run_main()
        self.assertEqual(code, 2)
        self.assertIn('could not be written', text)
        self.assert_nothing_written()

    def test_a_marker_that_appears_during_the_run_is_never_replaced(self):
        real = os.open

        def racing(path, flags, mode=0o777):
            if str(path).endswith(mark.MARKER_NAME):
                open(path, 'wb').write(b'other')
            return real(path, flags, mode)
        with mock.patch('os.open', racing):
            code, _ = self.run_main()
        self.assertEqual(code, 2)
        self.assertEqual(open(self.marker(), 'rb').read(), b'other')


if __name__ == '__main__':
    unittest.main()
