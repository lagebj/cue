"""Inspection of the level policy through the simulated controller protocol, and the unchanged status v1 (ADR 0022/0023).

SIMULATED controller and fake player. `cue.status` v1 stays read-only and byte-for-byte what it was; the new
inspection is a separate logical operation of the controller protocol and starts, stops and changes nothing.
"""
import json
import os
import time
import unittest

from cue.app import CueApp
from cue import contract
from cue.controller.operations import OPERATIONS
from cue.loudness import Kind, Measurement
from cue.modes import Mode
from cue.normalization import GainPlan, NormalizationPolicy, decide
from tests import status_scenarios as sc
from tests.controllerrig import SimulatedController, authorizer, enter, make_app, make_core, setlist
from tests.helpers import FakePlayer

POLICY = NormalizationPolicy(True, -18.0, -2.0)
D = 'd' * 64


def m(lufs, tp, kind=Kind.VALID):
    return Measurement(Kind.VALID, D, lufs, tp, 3.0, tool='ffmpeg 7.1')


def planned(app, names, **meas):
    app.configure_normalization(POLICY)
    assert app.load_setlist(setlist(*names), 'sid')
    plan = GainPlan('sid', POLICY.revision, tuple(decide(n, meas.get(n.replace('.', '_')), POLICY) for n in names))
    assert app.set_gain_plan(plan)
    return plan


class Inspect(unittest.TestCase):
    def rig(self, mode=Mode.PERFORMANCE, **kw):
        core, app, player = make_core(modes=(Mode.PERFORMANCE, Mode.CREATIVE, Mode.MANAGEMENT), cues=(), **kw)
        return core, app, player

    def test_the_operation_is_read_only_inspection_available_in_every_mode(self):
        op = OPERATIONS['inspect.normalization']
        self.assertEqual(op.row, 'inspect_core')
        self.assertFalse(op.spec.idle)
        self.assertEqual((op.permission, op.kind), ('inspect', 'inspection'))
        self.assertEqual(op.spec.modes, frozenset(('performance', 'creative', 'management')))

    def test_per_asset_state_measurements_gain_and_policy_revision_are_reported(self):
        core, app, player = self.rig()
        planned(app, ('a.wav', 'b.wav', 'c.wav'), a_wav=m(-12, -0.5), b_wav=m(-23, -5))
        c = SimulatedController(core)
        c.connect()
        r = c.send('inspect.normalization')
        self.assertEqual((r.outcome, r.reason), ('accepted', None))
        v = r.result
        self.assertTrue(v['enabled'])
        self.assertEqual(dict(v['policy']), {'target_lufs': -18.0, 'true_peak_ceiling_dbtp': -2.0,
                                             'revision': POLICY.revision, 'bypass_count': 0})
        rows = {x['filename']: x for x in v['assets']}
        self.assertEqual((rows['a.wav']['state'], rows['a.wav']['gain_db'], rows['a.wav']['lufs'],
                          rows['a.wav']['true_peak_dbtp'], rows['a.wav']['measurement_valid']),
                         ('applied', -6.0, -12, -0.5, True))
        self.assertEqual(rows['b.wav']['state'], 'unity')
        self.assertEqual((rows['c.wav']['state'], rows['c.wav']['measurement_valid'], rows['c.wav']['gain_db']),
                         ('missing', False, 0.0))
        for x in rows.values():
            self.assertEqual(x['policy_revision'], POLICY.revision)
        self.assertEqual(v['activity']['state'], 'idle')
        self.assertFalse(v['satisfied'])                       # c.wav still waits for analysis
        self.assertEqual(rows['a.wav']['digest'], D[:12])
        self.assertEqual(rows['a.wav']['tool'], 'ffmpeg 7.1')

    def test_disabled_policy_reports_disabled_and_claims_nothing(self):
        core, app, player = self.rig()
        app.load_setlist(setlist('a.wav'), 'sid')
        c = SimulatedController(core)
        c.connect()
        v = c.send('inspect.normalization').result
        self.assertEqual((v['enabled'], v['policy'], list(v['assets']), v['activity']['state']),
                         (False, None, [], 'disabled'))

    def test_every_activity_state_and_a_refused_candidate_are_visible(self):
        core, app, player = self.rig()
        planned(app, ('a.wav',), a_wav=m(-12, -0.5))
        c = SimulatedController(core)
        c.connect()
        for state in ('waiting', 'analyzing', 'deferred', 'idle', 'refused'):
            app.set_normalization_activity(state, f'detail {state}')
            a = c.send('inspect.normalization').result['activity']
            self.assertEqual((a['state'], a['detail']), (state, f'detail {state}'))
        bad = GainPlan('sid2', POLICY.revision, (decide('s.wav', Measurement(Kind.UNMEASURABLE, D, reason='silent', tool='t'), POLICY),
                                                  decide('x.wav', Measurement(Kind.FAILED, D, reason='tool', tool='t'), POLICY)))
        app.set_refused_plan(bad)
        refused = {x['filename']: x['state'] for x in c.send('inspect.normalization').result['refused']}
        self.assertEqual(refused, {'s.wav': 'unmeasurable', 'x.wav': 'failed'})

    def test_text_from_outside_the_appliance_is_sanitised_and_the_list_is_bounded(self):
        core, app, player = self.rig()
        names = tuple(f'{i:03d}.wav' for i in range(100)) + ('token=abc.wav',)
        planned(app, names)
        c = SimulatedController(core)
        c.connect()
        v = c.send('inspect.normalization').result
        self.assertEqual((len(v['assets']), v['truncated']), (64, True))
        from cue.controller.core import _clean_view
        odd = CueApp(FakePlayer())
        odd.configure_normalization(POLICY)
        odd.load_setlist(setlist('token=abc.wav'), 'sid')
        self.assertNotIn('abc', json.dumps(_clean_view(odd.normalization_view())))     # the filter reaches every string

    def test_inspection_changes_nothing_and_never_starts_audio(self):
        core, app, player = self.rig()
        planned(app, ('a.wav',), a_wav=m(-12, -0.5))
        c = SimulatedController(core)
        c.connect()
        before, epoch = app.snapshot(), app.control_epoch
        for _ in range(3):
            c.send('inspect.normalization')
        self.assertEqual((app.snapshot(), app.control_epoch, player.plays, player.stops), (before, epoch, [], []))

    def test_a_controller_without_the_inspect_permission_is_refused(self):
        core, app, player = make_core(cues=(), grants={'sim-none': frozenset()})
        c = SimulatedController(core, label='sim-none')
        c.connect()
        self.assertEqual(c.send('inspect.normalization').reason, 'UNAUTHORIZED')

    def test_inspection_is_immediate_while_a_cue_plays_and_does_not_disturb_it(self):
        core, app, player = self.rig()
        planned(app, ('a.wav', 'b.wav'), a_wav=m(-12, -0.5), b_wav=m(-12, -0.5))
        c = SimulatedController(core)
        c.connect()
        self.assertTrue(app.execute('go').accepted)
        app.on_playback_event('started', app.snapshot().session)
        t = time.monotonic()
        v = c.send('inspect.normalization').result
        self.assertLess(time.monotonic() - t, 0.5)
        self.assertEqual(v['playing_gain_db'], -6.0)
        self.assertEqual(player.gains, [-6.0])


class StatusV1Unchanged(unittest.TestCase):
    def test_enabling_the_policy_adds_nothing_to_the_published_status(self):
        def payload(app):
            return contract.build(app.snapshot(), version='fixture', instance=sc.INSTANCE, lifecycle='operational',
                                  seq=1, mono=1.0, interval=0.25)
        plain = sc.make_app()
        shown = sc.make_app()
        shown.configure_normalization(POLICY)
        plan = GainPlan(sc.SETLIST_ID, POLICY.revision,
                        tuple(decide(n, m(-12, -0.5), POLICY) for n in sc.NAMES))
        self.assertTrue(shown.set_gain_plan(plan))
        shown.set_normalization_activity('analyzing', 'x.wav')
        shown.set_refused_plan(plan)
        self.assertEqual(payload(plain), payload(shown))          # byte-for-byte the same document
        self.assertNotIn('normalization', json.dumps(payload(shown)).lower())
        self.assertNotIn('lufs', json.dumps(payload(shown)).lower())
        self.assertEqual((contract.SCHEMA, contract.SCHEMA_VERSION), ('cue.status', 1))

    def test_the_snapshot_dataclass_gained_no_field(self):
        import dataclasses
        from cue.app import Snapshot
        self.assertFalse([f.name for f in dataclasses.fields(Snapshot) if 'norm' in f.name or 'gain' in f.name])


if __name__ == '__main__':
    unittest.main()
