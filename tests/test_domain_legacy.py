"""V1 milestone: the legacy USB adapter represents the existing discovery result as V2 domain concepts.

It never re-sorts: it consumes the order of the authoritative `cue.setlist.discover` (ADR 0002)."""
import hashlib
import os
import unittest

from cue.app import CueApp
from cue.domain.legacy import legacy_library, ordered_playable
from cue.domain.model import Extent, Termination
from cue.setlist import discover
from tests.helpers import TempDirCase, write_bytes


def sha(path: str) -> str:
    with open(path, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


def real_digest(path: str):
    from cue.domain.model import ContentDigest
    return ContentDigest('sha256', sha(path))


ORDERING_FIXTURES = {
    'prefix widths': ['010_Outro.wav', '0002_Transition.wav', '01_Intro.wav', '003_Atmosphere.wav'],
    'spec example': ['01_Intro.wav', '002_Interlude.wav', '0003_Outro.wav'],
    'mixed named and numbered': ['b.wav', '2_two.flac', 'A.mp3', '10_ten.wav', '1_one.wav', 'Z.wav'],
    'casing and ties': ['01_b.wav', '01_B.wav', '01_a.wav', 'x.wav', 'X.wav'],
    'unicode': ['02_Ärger.wav', '02_arger.wav', '01_Éclat.wav', 'ñandú.wav', 'Zebra.wav'],
    'unnumbered only': ['zeta.wav', 'Alpha.wav', 'beta.mp3'],
}


class LegacyAdapterTests(TempDirCase):
    def make(self, names, extra=True):
        for i, n in enumerate(names):
            write_bytes(os.path.join(self.tmp, n), f'audio-{i}-{n}'.encode())
        if extra:   # things discovery must ignore
            os.mkdir(os.path.join(self.tmp, 'nested'))
            write_bytes(os.path.join(self.tmp, 'nested', '00_hidden_in_subdir.wav'), b'n')
            write_bytes(os.path.join(self.tmp, '.hidden.wav'), b'h')
            write_bytes(os.path.join(self.tmp, 'notes.txt'), b't')
            write_bytes(os.path.join(self.tmp, 'cover.png'), b'p')
        return discover(self.tmp)

    def adapt(self, d):
        return legacy_library(d, lambda c: real_digest(c.path))

    def test_every_ordering_fixture_is_represented_in_exactly_the_discovered_order(self):
        for title, names in ORDERING_FIXTURES.items():
            with self.subTest(title):
                for n in os.listdir(self.tmp):
                    p = os.path.join(self.tmp, n)
                    if os.path.isdir(p):
                        import shutil
                        shutil.rmtree(p)
                    else:
                        os.remove(p)
                d = self.make(names)
                result = self.adapt(d)
                self.assertEqual([label for label, _ in ordered_playable(result.library, result.setlist_id)],
                                 [c.filename for c in d.cues])

    def test_the_spec_example_follows_the_numeric_ordering_contract(self):
        d = self.make(['0003_Outro.wav', '002_Interlude.wav', '01_Intro.wav'])
        r = self.adapt(d)
        self.assertEqual([lab for lab, _ in ordered_playable(r.library, r.setlist_id)],
                         ['01_Intro.wav', '002_Interlude.wav', '0003_Outro.wav'])

    def test_each_file_becomes_one_song_one_cue_one_layer_one_asset(self):
        d = self.make(['01_a.wav', '02_b.flac', '03_c.mp3'])
        r = self.adapt(d)
        lib = r.library
        self.assertEqual((len(lib.songs), len(lib.assets), len(lib.setlists)), (3, 3, 1))
        for c, sid in zip(d.cues, lib.setlist(r.setlist_id).songs):
            song = lib.song(sid)
            self.assertEqual(song.label, c.filename)
            (cue,) = song.latest_published.cues
            (layer,) = cue.layers
            self.assertEqual(cue.label, c.filename)
            self.assertEqual(cue.termination, Termination.LEGACY)
            self.assertEqual((layer.bus, layer.extent), ('A', Extent.FINITE))
            self.assertEqual(lib.asset(layer.asset_id).digest.value, sha(c.path))
            self.assertEqual(lib.asset(layer.asset_id).label, c.filename)
            self.assertIsNone(song.draft)

    def test_the_resolved_build_plays_the_same_files_in_the_same_order_as_the_existing_workflow(self):
        d = self.make(ORDERING_FIXTURES['mixed named and numbered'])
        r = self.adapt(d)
        build = r.library.resolve(r.setlist_id, 'activation-1')
        resolved = [(e.revision.cues[0].label, build_asset(build, e.revision.cues[0].layers[0].asset_id).digest.value)
                    for e in build.entries]
        self.assertEqual(resolved, [(c.filename, sha(c.path)) for c in d.cues])

    def test_the_adapter_and_the_app_agree_on_the_armed_sequence(self):
        d = self.make(ORDERING_FIXTURES['unicode'])
        app = CueApp()
        self.assertTrue(app.load_setlist(d))
        r = self.adapt(d)
        self.assertEqual(app.engine.cues, tuple(label for label, _ in ordered_playable(r.library, r.setlist_id)))

    def test_ignored_files_do_not_become_songs(self):
        d = self.make(['01_a.wav'])
        r = self.adapt(d)
        self.assertEqual([lab for lab, _ in ordered_playable(r.library, r.setlist_id)], ['01_a.wav'])
        self.assertTrue(d.ignored)

    def test_the_stick_is_only_read(self):
        d = self.make(['01_a.wav', '02_b.wav'])
        before = {n: (os.stat(os.path.join(self.tmp, n)).st_mtime_ns, sha(os.path.join(self.tmp, n)))
                  for n in os.listdir(self.tmp) if os.path.isfile(os.path.join(self.tmp, n))}
        self.adapt(d)
        after = {n: (os.stat(os.path.join(self.tmp, n)).st_mtime_ns, sha(os.path.join(self.tmp, n))) for n in before}
        self.assertEqual(before, after)
        self.assertEqual(sorted(os.listdir(self.tmp)), sorted(list(before) + ['nested']))

    def test_identical_bytes_under_two_names_share_one_asset_but_stay_two_songs_in_order(self):
        for n in ('01_a.wav', '02_b.wav', '03_c.wav'):
            write_bytes(os.path.join(self.tmp, n), b'same bytes' if n != '03_c.wav' else b'other')
        d = discover(self.tmp)
        r = self.adapt(d)
        lib = r.library
        self.assertEqual((len(lib.songs), len(lib.assets)), (3, 2))
        self.assertEqual(len({s.song_id for s in lib.songs}), 3)
        self.assertEqual([lab for lab, _ in ordered_playable(lib, r.setlist_id)], ['01_a.wav', '02_b.wav', '03_c.wav'])

    def test_an_identical_filename_with_different_bytes_is_a_different_asset(self):
        a = os.path.join(self.tmp, 'x'); os.mkdir(a)
        b = os.path.join(self.tmp, 'y'); os.mkdir(b)
        write_bytes(os.path.join(a, '01_same.wav'), b'one')
        write_bytes(os.path.join(b, '01_same.wav'), b'two')
        ra, rb = self.adapt(discover(a)), self.adapt(discover(b))
        (la,), (lb,) = ordered_playable(ra.library, ra.setlist_id), ordered_playable(rb.library, rb.setlist_id)
        self.assertEqual(la[0], lb[0])
        self.assertNotEqual(la[1], lb[1])

    def test_ids_are_stable_for_the_same_content_and_independent_of_position(self):
        d1 = self.make(['01_a.wav', '02_b.wav'], extra=False)
        r1 = self.adapt(d1)
        first = {s.label: s.song_id for s in r1.library.songs}
        os.rename(os.path.join(self.tmp, '01_a.wav'), os.path.join(self.tmp, '09_a.wav'))
        r2 = self.adapt(discover(self.tmp))
        second = {s.label: s.song_id for s in r2.library.songs}
        self.assertEqual(first['02_b.wav'], second['02_b.wav'])   # unchanged content: same identity

    def test_an_unreadable_file_fails_the_adaptation_and_adds_nothing(self):
        d = self.make(['01_a.wav'], extra=False)

        def boom(cue):
            raise OSError('unreadable')
        with self.assertRaises(OSError):
            legacy_library(d, boom)

    def test_an_empty_stick_yields_an_empty_library_and_setlist(self):
        r = self.adapt(discover(self.tmp))
        self.assertEqual((r.library.songs, r.library.assets), ((), ()))
        self.assertEqual(ordered_playable(r.library, r.setlist_id), ())


def build_asset(build, asset_id):
    return next(a for a in build.assets if a.asset_id == asset_id)


if __name__ == '__main__':
    unittest.main()
