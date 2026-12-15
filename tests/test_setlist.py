import os
import unittest

from cue.setlist import discover
from tests.helpers import TempDirCase, touch_files


class DiscoveryTests(TempDirCase):
    def names(self, **kw):
        return [c.filename for c in discover(self.tmp, **kw).cues]

    def check(self, files, expected):
        touch_files(self.tmp, files)
        self.assertEqual(self.names(), expected)

    # -- discovery rules --
    def test_root_files_only_ignoring_nested_and_subdirectories(self):
        os.mkdir(os.path.join(self.tmp, 'sub'))
        os.mkdir(os.path.join(self.tmp, 'dir.wav'))
        touch_files(self.tmp, ['sub/nested.wav', '01_a.wav'])
        d = discover(self.tmp)
        self.assertEqual([c.filename for c in d.cues], ['01_a.wav'])

    def test_ignores_hidden_metadata_unsupported_and_symlinks(self):
        touch_files(self.tmp, ['.hidden.wav', '._01_a.wav', '.DS_Store', 'Thumbs.db', 'notes.txt', 'a.ogg', 'real.wav'])
        os.symlink(os.path.join(self.tmp, 'real.wav'), os.path.join(self.tmp, 'link.wav'))
        os.symlink(self.tmp, os.path.join(self.tmp, 'linkdir'))
        self.assertEqual(self.names(), ['real.wav'])

    def test_extensions_case_insensitive(self):
        self.check(['a.WAV', 'b.Flac', 'c.mP3'], ['a.WAV', 'b.Flac', 'c.mP3'])

    def test_supported_formats_boundary_is_a_parameter(self):
        touch_files(self.tmp, ['a.wav', 'b.ogg'])
        self.assertEqual(self.names(formats=('wav', 'ogg')), ['a.wav', 'b.ogg'])
        self.assertEqual(self.names(formats=('ogg',)), ['b.ogg'])

    def test_empty_directory(self):
        d = discover(self.tmp)
        self.assertEqual((d.cues, d.warnings), ((), ()))

    def test_missing_directory_raises(self):
        with self.assertRaises(OSError):
            discover(os.path.join(self.tmp, 'nope'))

    def test_source_unmodified_and_names_preserved(self):
        touch_files(self.tmp, ['01_Intro.wav', 'Zed.wav'])
        before = {n: os.stat(os.path.join(self.tmp, n)).st_mtime_ns for n in os.listdir(self.tmp)}
        discover(self.tmp)
        after = {n: os.stat(os.path.join(self.tmp, n)).st_mtime_ns for n in os.listdir(self.tmp)}
        self.assertEqual(before, after)
        self.assertEqual(sorted(os.listdir(self.tmp)), ['01_Intro.wav', 'Zed.wav'])

    # -- ordering --
    def test_prefix_widths(self):
        for files in (['3_c.wav', '1_a.wav', '2_b.wav'], ['03_c.wav', '01_a.wav', '02_b.wav'],
                      ['003_c.wav', '001_a.wav', '002_b.wav'], ['0003_c.wav', '0001_a.wav', '0002_b.wav']):
            with self.subTest(files=files):
                self.setUp()
                touch_files(self.tmp, files)
                self.assertEqual([n[-5] for n in self.names()], ['a', 'b', 'c'])

    def test_mixed_padding_and_numeric_beyond_nine_and_ninety_nine(self):
        self.check(['010_Outro.wav', '0002_Transition.wav', '01_Intro.wav', '003_Atmosphere.wav'],
                   ['01_Intro.wav', '0002_Transition.wav', '003_Atmosphere.wav', '010_Outro.wav'])
        self.setUp()
        self.check(['100_c.wav', '9_a.wav', '99_b.wav', '1000_d.wav'], ['9_a.wav', '99_b.wav', '100_c.wav', '1000_d.wav'])

    def test_alphabetical_case_insensitive_with_tiebreak(self):
        self.check(['Transition.wav', 'atmosphere.wav', 'Outro.wav', 'Interlude.wav'],
                   ['atmosphere.wav', 'Interlude.wav', 'Outro.wav', 'Transition.wav'])
        self.setUp()
        self.check(['a.wav', 'A.wav'], ['A.wav', 'a.wav'])  # equal case-insensitively: original name decides

    def test_mixed_numbered_and_unnumbered(self):
        self.check(['Atmosphere.wav', '010_Transition.wav', '01_Intro.wav', '003_Interlude.wav', 'Outro.wav'],
                   ['01_Intro.wav', '003_Interlude.wav', '010_Transition.wav', 'Atmosphere.wav', 'Outro.wav'])

    def test_duplicate_prefixes_ordered_and_warned_not_rejected(self):
        touch_files(self.tmp, ['01_b.wav', '1_A.wav', '2_x.wav'])
        d = discover(self.tmp)
        self.assertEqual([c.filename for c in d.cues], ['01_b.wav', '1_A.wav', '2_x.wav'])
        self.assertEqual(len(d.warnings), 1)
        self.assertIn('duplicate numeric prefix 1', d.warnings[0])
        self.assertIn('01_b.wav', d.warnings[0])
        self.assertIn('1_A.wav', d.warnings[0])

    def test_prefix_needs_underscore_and_ascii_digits(self):
        self.check(['02-b.wav', '1_a.wav', '٣_c.wav', '2b.wav'], ['1_a.wav', '02-b.wav', '2b.wav', '٣_c.wav'])

    def test_gaps_do_not_affect_cue_numbering(self):
        touch_files(self.tmp, ['01_a.wav', '05_b.wav', '20_c.wav'])
        d = discover(self.tmp)
        self.assertEqual([c.number for c in d.cues], [1, 5, 20])
        self.assertEqual(len(d.cues), 3)

    def test_spaces_and_unicode(self):
        self.check(['02_Å lesund.wav', '01_My Intro.wav', 'Ærlig.wav'], ['01_My Intro.wav', '02_Å lesund.wav', 'Ærlig.wav'])

    def test_repeated_discovery_identical(self):
        touch_files(self.tmp, ['b.wav', 'a.wav', '2_x.wav', '10_y.wav', 'B.wav'])
        self.assertEqual(discover(self.tmp), discover(self.tmp))

    def test_timestamps_do_not_determine_order(self):
        touch_files(self.tmp, ['01_a.wav', '02_b.wav'])
        os.utime(os.path.join(self.tmp, '01_a.wav'), (2_000_000_000, 2_000_000_000))
        self.assertEqual(self.names(), ['01_a.wav', '02_b.wav'])


if __name__ == '__main__':
    unittest.main()
