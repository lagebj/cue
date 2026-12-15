"""Real ffprobe/ffmpeg validation (no mocks)."""
import os
import unittest

from cue.config import Config, AudioConfig
from cue.loader import load_candidate
from cue.setlist import Cue, discover
from cue.validate import Validator, validate_discovery
from tests.helpers import TempDirCase, make_wav, needs_media, read_bytes, write_bytes


def cue_for(path):
    return Cue(os.path.basename(path), os.path.abspath(path), None)


@needs_media
class ValidationTests(TempDirCase):
    v = Validator()

    def path(self, name):
        return os.path.join(self.tmp, name)

    def test_valid_wav_has_duration(self):
        r = self.v.validate(cue_for(make_wav(self.path('a.wav'), 0.5)))
        self.assertTrue(r.ok)
        self.assertAlmostEqual(r.duration, 0.5, delta=0.1)

    def test_garbage_with_supported_extension(self):
        write_bytes(self.path('bad.wav'), os.urandom(4096))
        r = self.v.validate(cue_for(self.path('bad.wav')))
        self.assertFalse(r.ok)
        self.assertTrue(r.problem)

    def test_empty_file(self):
        write_bytes(self.path('empty.mp3'), b'')
        self.assertFalse(self.v.validate(cue_for(self.path('empty.mp3'))).ok)

    def test_corrupt_payload_detected_by_decoding(self):
        p = make_wav(self.path('c.flac'), 1.0)  # ffmpeg picks flac from the extension
        data = bytearray(read_bytes(p))
        for i in range(len(data) // 2, len(data) // 2 + 200):
            data[i] ^= 0xFF
        write_bytes(p, data)
        r = self.v.validate(cue_for(p))
        self.assertFalse(r.ok)

    def test_file_without_audio_stream(self):
        import subprocess
        p = self.path('video.mp3')
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=black:s=16x16:d=0.2',
                        '-f', 'matroska', p], check=True)
        r = self.v.validate(cue_for(p))
        self.assertFalse(r.ok)
        self.assertIn('no audio stream', r.problem)

    def test_inaccessible_file(self):
        r = self.v.validate(cue_for(self.path('missing.wav')))
        self.assertFalse(r.ok)
        self.assertIn('not accessible', r.problem)

    @unittest.skipIf(os.geteuid() == 0, 'root bypasses permissions')
    def test_unreadable_file(self):
        p = make_wav(self.path('a.wav'))
        os.chmod(p, 0)
        self.assertFalse(self.v.validate(cue_for(p)).ok)

    def test_filename_cannot_inject_options_or_shell(self):
        p = make_wav(self.path('-i; touch pwned $(x).wav'))
        self.assertTrue(self.v.validate(cue_for(p)).ok)
        self.assertFalse(os.path.exists(self.path('pwned')))

    def test_missing_tool_is_reported_not_raised(self):
        r = Validator(ffprobe='/nonexistent/ffprobe').validate(cue_for(make_wav(self.path('a.wav'))))
        self.assertFalse(r.ok)

    def test_one_bad_file_invalidates_candidate(self):
        make_wav(self.path('01_a.wav'))
        write_bytes(self.path('02_b.wav'), b'junk')
        valid, results = validate_discovery(discover(self.tmp), self.v)
        self.assertIsNone(valid)
        self.assertEqual([r.ok for r in results], [True, False])

    def test_loader_reports_actionable_problem_and_empty(self):
        cfg = Config(self.tmp, ('wav', 'flac', 'mp3'), AudioConfig('null_sink'))
        res = load_candidate(cfg, self.v)
        self.assertTrue(res.empty)
        self.assertIsNone(res.discovery)
        write_bytes(self.path('bad.wav'), b'junk')
        res = load_candidate(cfg, self.v)
        self.assertIsNone(res.discovery)
        self.assertTrue(res.problems[0].startswith('bad.wav:'))
        make_wav(self.path('bad.wav'))
        self.assertEqual(load_candidate(cfg, self.v).discovery.cues[0].duration > 0, True)

    def test_validation_does_not_modify_source(self):
        p = make_wav(self.path('a.wav'))
        before = (read_bytes(p), os.listdir(self.tmp))
        validate_discovery(discover(self.tmp), self.v)
        self.assertEqual(before, (read_bytes(p), os.listdir(self.tmp)))


if __name__ == '__main__':
    unittest.main()
