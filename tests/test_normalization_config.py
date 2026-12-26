"""Level policy configuration and its management contract (ADR 0022, ADR 0023): YAML model and staged changes."""
import math
import os
import unittest

import yaml

from cue import config
from cue.config import ConfigError
from cue.controller.config_service import MANAGED, ConfigService
from cue.modes import Mode
from cue.normalization import NormalizationPolicy
from tests.controllerrig import SimulatedController, SimulatedCreative, enter, make_core, temp_config
from tests.helpers import TempDirCase, read_bytes

USB = """
setlist:
  source_mode: simulated_usb
  source_directory: {src}
cache:
  directory: {cache}
audio:
  backend: null_sink
"""


class YamlModel(TempDirCase):
    def load(self, extra='', mode='usb'):
        src = os.path.join(self.tmp, 'src')
        os.makedirs(src, exist_ok=True)
        if mode == 'usb':
            text = USB.format(src=src, cache=os.path.join(self.tmp, 'var', 'cache', 'cue')) + extra
        else:
            text = f'setlist:\n  source_directory: {src}\naudio:\n  backend: null_sink\n' + extra
        p = os.path.join(self.tmp, 'c.yaml')
        with open(p, 'w') as f:
            f.write(text)
        return config.load(p)

    def problems(self, extra, mode='usb'):
        with self.assertRaises(ConfigError) as cm:
            self.load(extra, mode)
        return ' | '.join(cm.exception.problems)

    def test_an_existing_configuration_without_the_section_means_unity(self):
        for mode in ('usb', 'directory'):
            p = self.load(mode=mode).normalization
            self.assertEqual(p, NormalizationPolicy())
            self.assertFalse(p.enabled)
            self.assertEqual(p.revision, 'off')

    def test_every_shipped_example_is_still_valid_and_disabled(self):
        root = os.path.join(os.path.dirname(__file__), '..', 'examples')
        for name in sorted(os.listdir(root)):
            if not name.startswith('config.'):
                continue
            with open(os.path.join(root, name)) as f:
                data = yaml.safe_load(f)
            data.setdefault('setlist', {})
            if data['setlist'].get('source_directory'):
                data['setlist']['source_directory'] = self.tmp
            try:
                cfg = config.parse(data, base_dir=self.tmp)
            except ConfigError as e:     # an example that needs real device paths is validated elsewhere
                self.assertNotIn('normalization', str(e), name)
                continue
            self.assertFalse(cfg.normalization.enabled, name)

    def test_defaults_when_enabled_are_the_exploratory_values(self):
        p = self.load('normalization:\n  enabled: true\n').normalization
        self.assertEqual((p.enabled, p.target_lufs, p.true_peak_ceiling_dbtp, p.bypass), (True, -18.0, -2.0, ()))

    def test_explicit_values_and_the_bypass_list(self):
        p = self.load('normalization:\n  enabled: true\n  target_lufs: -16\n  true_peak_ceiling_dbtp: -1.5\n'
                      '  bypass: [03_amb.wav, 04_sting.wav]\n').normalization
        self.assertEqual((p.target_lufs, p.true_peak_ceiling_dbtp, p.bypass), (-16.0, -1.5, ('03_amb.wav', '04_sting.wav')))
        self.assertIsInstance(p.target_lufs, float)

    def test_disabled_policy_keeps_its_values_but_never_acts(self):
        p = self.load('normalization:\n  enabled: false\n  target_lufs: -20\n').normalization
        self.assertEqual((p.enabled, p.target_lufs, p.revision), (False, -20.0, 'off'))

    def test_invalid_values_are_rejected_through_the_existing_validation(self):
        for extra, needle in (
                ('normalization:\n  enabled: yes please\n', 'must be true or false'),
                ('normalization:\n  enabled: 1\n', 'must be true or false'),
                ('normalization:\n  enabled: true\n  target_lufs: 3\n', 'target_lufs'),
                ('normalization:\n  enabled: true\n  target_lufs: .nan\n', 'target_lufs'),
                ('normalization:\n  enabled: true\n  target_lufs: .inf\n', 'target_lufs'),
                ('normalization:\n  enabled: true\n  target_lufs: "-18"\n', 'target_lufs'),
                ('normalization:\n  enabled: true\n  target_lufs: true\n', 'target_lufs'),
                ('normalization:\n  enabled: true\n  true_peak_ceiling_dbtp: 1\n', 'true_peak_ceiling_dbtp'),
                ('normalization:\n  enabled: true\n  true_peak_ceiling_dbtp: -.inf\n', 'true_peak_ceiling_dbtp'),
                ('normalization:\n  enabled: true\n  bypass: a.wav\n', 'bypass'),
                ('normalization:\n  enabled: true\n  bypass: [../a.wav]\n', 'bypass'),
                ('normalization:\n  enabled: true\n  bypass: [a.wav, a.wav]\n', 'bypass'),
                ('normalization:\n  gain: 3\n', 'unknown property "normalization.gain"'),
                ('normalization: on\n', '"normalization" must be a mapping'),
                ('normalization:\n  positive_gain: true\n', 'unknown property')):
            self.assertIn(needle, self.problems(extra), extra)

    def test_there_is_no_way_to_configure_a_positive_gain(self):
        for key in ('gain_db', 'max_gain_db', 'boost', 'amplify', 'makeup_gain_db', 'limiter', 'compressor'):
            self.assertIn('unknown property', self.problems(f'normalization:\n  enabled: true\n  {key}: 3\n'))

    def test_enabled_normalization_needs_a_cache_source_mode(self):
        self.assertIn('requires source_mode', self.problems('normalization:\n  enabled: true\n', mode='directory'))
        self.assertFalse(self.load('normalization:\n  enabled: false\n', mode='directory').normalization.enabled)

    def test_the_documented_example_in_the_appliance_configuration_is_valid_when_uncommented(self):
        with open(os.path.join(os.path.dirname(__file__), '..', 'examples', 'config.appliance.yaml')) as f:
            text = f.read()
        start = next(i for i, ln in enumerate(text.splitlines()) if ln.startswith('# normalization:'))
        lines = []
        for ln in text.splitlines()[start:]:
            if not ln.startswith('#'):
                break
            lines.append(ln[2:] if ln.startswith('# ') else '')
        doc = yaml.safe_load('\n'.join(lines))
        self.assertIn('normalization', doc)
        self.assertEqual(doc['normalization']['enabled'], False)
        self.assertEqual(doc['normalization']['target_lufs'], -18.0)
        self.assertEqual(doc['normalization']['true_peak_ceiling_dbtp'], -2.0)


class Managed(unittest.TestCase):
    """The controller may stage and apply the three scalar settings, restart-only, and never the bypass list."""

    def rig(self, usb=True, mode=Mode.MANAGEMENT):
        self.path, _ = temp_config(self, usb=usb)
        self.svc = ConfigService(self.path)
        core, app, player = make_core(modes=(Mode.PERFORMANCE, Mode.CREATIVE, Mode.MANAGEMENT),
                                      creative=SimulatedCreative(), config=self.svc)
        if mode is not Mode.PERFORMANCE:
            enter(app, mode)
        c = SimulatedController(core)
        c.connect()
        return core, app, player, c

    def rev(self):
        return {'config': self.svc.revision()}

    def test_the_settings_are_listed_restart_only_with_bounds(self):
        for k, lo, hi in (('normalization.target_lufs', -50, 0), ('normalization.true_peak_ceiling_dbtp', -20, 0)):
            s = MANAGED[k]
            self.assertEqual((s.effect, s.kind, s.lo, s.hi), ('restart', 'float', lo, hi))
        self.assertEqual(MANAGED['normalization.enabled'].kind, 'bool')
        self.assertNotIn('normalization.bypass', MANAGED)

    def test_enabling_is_staged_confirmed_applied_and_changes_nothing_that_is_running(self):
        core, app, player, c = self.rig()
        before_snapshot, epoch = app.snapshot(), app.control_epoch
        st = c.send('config.stage', {'changes': {'normalization.enabled': True, 'normalization.target_lufs': -16}},
                    expect=self.rev())
        self.assertEqual(st.outcome, 'accepted', st.detail)
        self.assertEqual({(x['key'], x['effect']) for x in st.result['changes']},
                         {('normalization.enabled', 'restart'), ('normalization.target_lufs', 'restart')})
        self.assertEqual(config.load(self.path).normalization.enabled, False)       # staged only: file untouched
        done = c.confirm('config.apply', {'proposal_id': st.result['proposal']}, expect=self.rev())
        self.assertEqual(done.outcome, 'accepted', done.detail)
        policy = config.load(self.path).normalization
        self.assertEqual((policy.enabled, policy.target_lufs, policy.true_peak_ceiling_dbtp), (True, -16.0, -2.0))
        # nothing running changed: not the application's policy, not a cue, not a gain
        self.assertEqual((app.snapshot(), app.control_epoch, player.plays, player.stops), (before_snapshot, epoch, [], []))
        self.assertFalse(app.normalization_enabled)

    def test_rollback_restores_the_previous_bytes(self):
        core, app, player, c = self.rig()
        original = read_bytes(self.path)
        st = c.send('config.stage', {'changes': {'normalization.enabled': True}}, expect=self.rev())
        c.confirm('config.apply', {'proposal_id': st.result['proposal']}, expect=self.rev())
        self.assertNotEqual(read_bytes(self.path), original)
        back = c.confirm('config.rollback', {}, expect=self.rev())
        self.assertEqual(back.outcome, 'accepted', back.detail)
        self.assertFalse(config.load(self.path).normalization.enabled)

    def test_values_that_would_permit_positive_gain_or_the_wrong_type_are_refused(self):
        core, app, player, c = self.rig()
        for ch in ({'normalization.target_lufs': 3}, {'normalization.target_lufs': math.nan},
                   {'normalization.true_peak_ceiling_dbtp': 1.0}, {'normalization.enabled': 1},
                   {'normalization.enabled': 'true'}, {'normalization.target_lufs': True}):
            r = c.send('config.stage', {'changes': ch}, expect=self.rev())
            self.assertNotEqual(r.outcome, 'accepted', ch)

    def test_the_bypass_list_and_unknown_normalization_keys_are_protected(self):
        core, app, player, c = self.rig()
        for key in ('normalization.bypass', 'normalization.gain_db', 'normalization.limiter'):
            r = c.send('config.stage', {'changes': {key: 'x'}}, expect=self.rev())
            self.assertEqual(r.reason, 'SETTING_NOT_MANAGEABLE', key)

    def test_enabling_in_a_document_that_cannot_hold_a_cache_is_refused_by_the_existing_validation(self):
        core, app, player, c = self.rig(usb=False)          # source_mode directory
        r = c.send('config.stage', {'changes': {'normalization.enabled': True}}, expect=self.rev())
        self.assertEqual(r.reason, 'INVALID_CONFIGURATION')
        self.assertFalse(config.load(self.path).normalization.enabled)

    def test_policy_changes_are_refused_in_performance_where_cues_play(self):
        core, app, player, c = self.rig(mode=Mode.PERFORMANCE)
        r = c.send('config.stage', {'changes': {'normalization.enabled': True}}, expect=self.rev())
        self.assertEqual(r.reason, 'MODE_NOT_ADMITTED')      # configuration belongs to MANAGEMENT, which is idle-only


if __name__ == '__main__':
    unittest.main()
