import os
import unittest

from cue import config
from cue.config import ConfigError
from tests.helpers import TempDirCase

VALID = """
setlist:
  source_directory: {src}
audio:
  backend: null_sink
"""


class ConfigTests(TempDirCase):
    def write(self, text, name='c.yaml'):
        p = os.path.join(self.tmp, name)
        with open(p, 'w') as f:
            f.write(text)
        return p

    def problems(self, text):
        with self.assertRaises(ConfigError) as cm:
            config.load(self.write(text))
        return ' | '.join(cm.exception.problems)

    def test_valid_minimal_defaults(self):
        c = config.load(self.write(VALID.format(src=self.tmp)))
        self.assertEqual((c.audio.backend, c.supported_formats, c.start_timeout), ('null_sink', ('wav', 'flac', 'mp3'), 5.0))

    def test_relative_source_resolves_against_config_file(self):
        os.mkdir(os.path.join(self.tmp, 'sl'))
        self.assertEqual(config.load(self.write(VALID.format(src='sl'))).source_directory, os.path.join(self.tmp, 'sl'))

    def test_valid_alsa(self):
        c = config.load(self.write(VALID.format(src=self.tmp).replace('null_sink', 'alsa')
                                   + '  device: "hw:CARD=X,DEV=0"\n  sample_rate: 48000\n  channels: 2\n'))
        self.assertEqual((c.audio.device, c.audio.sample_rate, c.audio.channels), ('hw:CARD=X,DEV=0', 48000, 2))

    def test_missing_file(self):
        with self.assertRaises(ConfigError):
            config.load(os.path.join(self.tmp, 'none.yaml'))

    def test_invalid_yaml(self):
        self.assertIn('invalid YAML', self.problems('a: [unclosed'))

    def test_not_a_mapping_and_empty(self):
        self.assertIn('mapping', self.problems('- a\n- b'))
        self.assertIn('mapping', self.problems(''))

    def test_missing_required_properties(self):
        p = self.problems('logging: {}')
        self.assertIn('setlist', p)
        self.assertIn('audio', p)
        self.assertIn('source_directory', self.problems('setlist: {}\naudio: {backend: null_sink}'))

    def test_invalid_types(self):
        base = VALID.format(src=self.tmp)
        self.assertIn('source_directory', self.problems(base.replace(self.tmp, '123')))
        self.assertIn('start_timeout', self.problems(base + 'playback:\n  start_timeout_seconds: fast\n'))
        self.assertIn('start_timeout', self.problems(base + 'playback:\n  start_timeout_seconds: -1\n'))
        self.assertIn('supported_formats', self.problems(base + '  supported_formats: wav\n'))

    def test_invalid_audio_output(self):
        base = VALID.format(src=self.tmp)
        self.assertIn('backend', self.problems(base.replace('null_sink', 'pulse')))
        self.assertIn('backend', self.problems(base.replace('null_sink', 'null')))  # YAML null is not a backend
        self.assertIn('device', self.problems(base.replace('null_sink', 'alsa')))  # explicit device required
        self.assertIn('device', self.problems(base.replace('null_sink', 'alsa') + '  device: "  "\n'))
        self.assertIn('only valid', self.problems(base + '  device: hw:0\n'))
        self.assertIn('sample_rate', self.problems(base + '  sample_rate: 0\n'))
        self.assertIn('channels', self.problems(base + '  channels: true\n'))

    def test_missing_source_directory(self):
        self.assertIn('not a directory', self.problems(VALID.format(src=self.tmp + '/missing')))

    def test_unsupported_format_and_unknown_keys_rejected(self):
        base = VALID.format(src=self.tmp)
        self.assertIn('supported_formats', self.problems(base.replace('audio:', '  supported_formats: [ogg]\naudio:')))
        self.assertIn('unknown property "audio.mpv_args"', self.problems(base + '  mpv_args: [--foo]\n'))
        self.assertIn('unknown top-level', self.problems(base + 'controller: {}\n'))

    def test_logging_validation_and_safe_load(self):
        base = VALID.format(src=self.tmp)
        self.assertIn('logging.level', self.problems(base + 'logging:\n  level: LOUD\n'))
        self.assertIn('logging.format', self.problems(base + 'logging:\n  format: xml\n'))
        self.assertIn('invalid YAML', self.problems('x: !!python/object/apply:os.system ["true"]'))

    def test_shipped_examples_parse(self):
        root = os.path.dirname(os.path.dirname(__file__))
        os.makedirs(os.path.join(root, '.cue-work', 'setlist'), exist_ok=True)
        config.load(os.path.join(root, 'examples', 'config.dev-null.yaml'))
        # the ALSA example points at a path that only exists on the appliance
        with self.assertRaises(ConfigError) as cm:
            config.load(os.path.join(root, 'examples', 'config.alsa.yaml'))
        self.assertEqual(len(cm.exception.problems), 1)
        self.assertIn('source_directory', cm.exception.problems[0])


if __name__ == '__main__':
    unittest.main()
