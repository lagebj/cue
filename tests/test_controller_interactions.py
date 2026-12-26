"""Replays the documented logical interaction fixtures against the real ControllerCore (ADR 0023).

The fixtures in tests/fixtures/controller/interactions.json are what future management-device work consumes;
replaying them here keeps them true. SIMULATED: nothing here is a transport or the ZenPad.
"""
import json
import os
import unittest

from cue import config as cueconfig
from cue.controller.config_service import ConfigService
from cue.modes import Mode
from tests.controllerrig import (SimulatedController, SimulatedCreative, SimulatedFootController, enter, make_core,
                                 temp_config)

FIXTURE = os.path.join(os.path.dirname(__file__), 'fixtures', 'controller', 'interactions.json')


def load():
    with open(FIXTURE, encoding='utf-8') as f:
        return json.load(f)


class InteractionTests(unittest.TestCase):
    def test_every_documented_interaction_replays_as_written(self):
        data = load()
        self.assertGreaterEqual(len(data['interactions']), 8)
        for spec in data['interactions']:
            with self.subTest(spec['name']):
                self.replay(spec)

    def test_the_fixture_names_cover_the_documented_representative_interactions(self):
        names = {i['name'] for i in load()['interactions']}
        self.assertEqual(names, {'connect_and_obtain_authoritative_state', 'idle_navigation_without_starting_playback',
                                 'controller_unplugged_during_playback', 'stale_request_refused_after_reconnect',
                                 'management_configuration_proposal_and_confirmation',
                                 'creative_command_refused_in_performance', 'simulated_capture_and_audition_admission',
                                 'foreground_stop_independent_of_background_work'})

    def test_fixtures_are_plain_json_and_name_no_transport_device_or_path(self):
        text = json.dumps({k: v for k, v in load().items() if k != '_about'}).lower()
        for word in ('android', 'usb', 'bluetooth', 'wifi', 'http', 'websocket', 'adb', '/etc', '/var', 'serial'):
            self.assertNotIn(word, text, word)

    # -- interpreter ---------------------------------------------------------------------------------
    def replay(self, spec):
        setup = spec['setup']
        modes = tuple(Mode(m) for m in setup['modes'])
        cr = SimulatedCreative() if setup.get('creative') else None
        cfg = None
        if setup.get('config'):
            path, _ = temp_config(self)
            cfg = ConfigService(path)
            self.cfg_path = path
        cues = tuple(f'{i}.wav' for i in range(1, setup['cues'] + 1))
        core, app, player = make_core(modes=modes, creative=cr, config=cfg, cues=cues)
        if cr:
            cr.app = app
        foot = SimulatedFootController(app, cr)
        st = {'core': core, 'app': app, 'player': player, 'cr': cr, 'cfg': cfg, 'foot': foot, 'c': None,
              'memo': {}, 'last': None}
        for step in spec['steps']:
            getattr(self, 'do_' + step['do'])(st, step)
        if not any(s['do'] == 'physical' for s in spec['steps']):
            self.assertEqual(player.plays, [], 'an interaction without a physical GO never plays')

    def do_connect(self, st, step):
        st['c'] = SimulatedController(st['core'])
        self.assertEqual(st['c'].connect()['type'], 'welcome')

    def do_reconnect(self, st, step):
        self.do_connect(st, step)

    def do_disconnect(self, st, step):
        self.assertTrue(st['c'].disconnect())

    def do_mode(self, st, step):
        c = st['c']
        r = c.confirm('mode.request', {'target': step['target']})
        self.assertEqual(r.outcome, step['outcome'], r.detail)
        c.refresh()

    def do_send(self, st, step):
        c = st['c']
        payload = json.loads(json.dumps(step['payload']))
        for k, v in payload.items():
            if isinstance(v, str) and v.startswith('$'):
                payload[k] = st['memo'][v[1:]]
        expect = {}
        if step.get('expect_state_revision') == 'current':
            expect['state'] = st['core'].state_revision
        if step.get('expect_domain_revision') == 'current':
            expect['domain'] = st['cr'].rev
        if step.get('expect_config_revision') == 'current':
            expect['config'] = st['cfg'].revision()
        if step.get('confirm'):
            r = c.confirm(step['operation'], payload, expect=expect or None)
        else:
            r = c.send(step['operation'], payload, expect=expect or None)
        st['last'] = r
        self.assertEqual(r.outcome, step['outcome'], (step['operation'], r.reason, r.detail))
        self.assertEqual(r.reason, step.get('reason'), (step['operation'], r.detail))
        if 'remember' in step:
            st['memo'][step['remember']] = r.result[step['remember']]

    def do_physical(self, st, step):
        out = st['foot'].press(step['command'])
        if 'accepted' in step:
            self.assertEqual(out.accepted, step['accepted'])
        if 'result' in step:
            self.assertEqual(out, step['result'])

    def do_playback_event(self, st, step):
        app = st['app']
        app.on_playback_event(step['event'], app.snapshot().session)

    def do_remember_last_message(self, st, step):
        st['memo']['msg'] = dict(st['c'].sent[-1])

    def do_replay_remembered(self, st, step):
        r = st['core'].submit(st['memo']['msg'])
        self.assertEqual((r.outcome, r.reason), (step['outcome'], step['reason']))

    def do_expect_snapshot(self, st, step):
        s = st['c'].snapshot
        self.assertEqual(s['mode'], step.get('mode', s['mode']))
        self.assertEqual(s['epoch'], step.get('epoch', s['epoch']))
        self.assertEqual(s['safely_idle'], step.get('safely_idle', s['safely_idle']))
        self.do_expect_appliance(st, step, fresh=False)

    def do_expect_appliance(self, st, step, fresh=True):
        snap = st['app'].snapshot()
        if 'state' in step:
            self.assertEqual(snap.state.value, step['state'])
        if 'position' in step:
            self.assertEqual(snap.position, step['position'])
        if fresh and st['c'] is not None and st['c'].session and st['core'].sessions.get(st['c'].session):
            c = st['c']
            c.refresh()
            self.assertEqual(c.snapshot['appliance']['state'], snap.state.value)
            self.assertEqual(c.link.view().headline, snap.state.value.upper())

    def do_expect_no_playback(self, st, step):
        self.assertEqual((st['player'].plays, st['player'].stops), ([], []))

    def do_expect_no_audio(self, st, step):
        self.assertEqual((st['cr'].audio_starts, st['player'].plays), (0, []))

    def do_expect_creative_calls(self, st, step):
        self.assertEqual(len(st['cr'].calls), step['count'])

    def do_expect_config(self, st, step):
        self.assertEqual(cueconfig.load(self.cfg_path).log_level, step['logging_level'])

    def do_expect_activity(self, st, step):
        a = st['cr'].activity()
        self.assertEqual(a['foreground'], step['foreground'])
        self.assertEqual((len(a['background']), len(a['pending'])), (step['background'], step['pending']))


if __name__ == '__main__':
    unittest.main()
