"""Foreground STOP, job cancellation, audition and review admission, and physical-control independence
(ADR 0023, ADR 0016, OD-03 and OD-04 of 2026-12-25; A93, A99, A102, A103).

SIMULATED: the capture, generation and audition "operations" are fakes that start no audio and write nothing.
These tests prove the semantic admission contract only. They do not show that the appliance can capture,
generate or audition, nor that any audio route is qualified.
"""
import itertools
import unittest
from unittest import mock

from cue import config as cueconfig
from cue.app import CueApp
from cue.controller.core import ControllerCore
from cue.modes import ADMITTED_COMMANDS, PERFORMANCE_COMMANDS, Mode
from cue.state import State
from tests.controllerrig import (SimulatedController, SimulatedCreative, SimulatedFootController, authorizer, enter,
                                 make_app, make_core)

ALL = (Mode.PERFORMANCE, Mode.CREATIVE, Mode.MANAGEMENT)


def creative(**kw):
    cr = SimulatedCreative(**kw)
    core, app, player = make_core(modes=ALL, creative=cr)
    cr.app = app
    enter(app, Mode.CREATIVE)
    c = SimulatedController(core)
    c.connect()
    return core, app, player, cr, c, SimulatedFootController(app, cr)


def queue(c, cr, **kw):
    r = c.send('generation.queue', {'scope': 'cue', **kw}, expect={'domain': cr.rev})
    return r.result['job']


class ForegroundStopTests(unittest.TestCase):
    def test_stop_finishes_the_foreground_capture_and_leaves_background_and_pending_work_alone(self):
        core, app, player, cr, c, foot = creative()
        c.send('session.arm', {'session_id': 'sess1'})
        bg, p1, p2 = queue(c, cr), queue(c, cr), queue(c, cr)
        self.assertEqual((cr.background, cr.pending), ([bg], [p1, p2]))
        self.assertEqual(c.send('capture.start').outcome, 'accepted')
        self.assertEqual(cr.foreground['kind'], 'capture')
        self.assertEqual(foot.press('stop'), 'stopped:capture')
        self.assertEqual((cr.foreground, cr.background, cr.pending, cr.cancelling), (None, [bg], [p1, p2], set()))

    def test_stop_with_only_background_or_pending_work_or_idle_has_no_effect(self):
        core, app, player, cr, c, foot = creative()
        self.assertEqual(foot.press('stop'), 'no_effect')                       # idle
        bg, p1 = queue(c, cr), queue(c, cr)
        for _ in range(3):
            self.assertEqual(foot.press('stop'), 'no_effect')
        self.assertEqual((cr.foreground, cr.background, cr.pending, cr.cancelling), (None, [bg], [p1], set()))
        cr.background.clear()
        self.assertEqual(foot.press('stop'), 'no_effect')                       # pending only
        self.assertEqual(cr.pending, [p1])
        self.assertEqual(player.stops, [])

    def test_stop_during_an_audition_stops_only_the_audition(self):
        core, app, player, cr, c, foot = creative()
        bg = queue(c, cr)
        c.send('audition.select_route', {'route_id': 'route-stereo-1'})
        c.send('audition.start')
        self.assertEqual(cr.foreground['kind'], 'audition')
        self.assertEqual(foot.press('stop'), 'stopped:audition')
        self.assertEqual((cr.foreground, cr.background), (None, [bg]))

    def test_stop_acts_on_an_explicitly_selected_foreground_generation_only(self):
        core, app, player, cr, c, foot = creative()
        bg = queue(c, cr)
        fg = queue(c, cr, foreground=True)
        self.assertEqual(cr.foreground, {'kind': 'offline_generation', 'id': fg})
        self.assertEqual(foot.press('stop'), 'stopped:offline_generation')
        self.assertEqual((cr.foreground, cr.background), (None, [bg]))

    def test_a_background_render_is_never_inferred_to_be_the_foreground_operation(self):
        core, app, player, cr, c, foot = creative()
        queue(c, cr)
        c.refresh()
        self.assertIsNone(c.snapshot['activity']['foreground'])
        self.assertEqual(len(c.snapshot['activity']['background']), 1)

    def test_cancellation_targets_are_distinct_explicit_semantic_commands(self):
        core, app, player, cr, c, foot = creative()
        bg, p1, p2, p3 = (queue(c, cr) for _ in range(4))
        self.assertEqual(c.send('job.cancel', {'job_id': p1}).outcome, 'accepted')          # one pending job
        self.assertEqual(cr.pending, [p2, p3])
        r = c.send('job.cancel', {'job_id': bg})                                              # an active background job
        self.assertEqual((r.outcome, cr.cancelling), ('in_progress', {bg}))                  # requested, not completed
        self.assertIn('not completed', r.detail)
        c.refresh()
        self.assertEqual(list(c.snapshot['activity']['cancelling']), [bg])
        self.assertEqual(c.send('job.cancel_pending', {'job_ids': [p2, p3]}).outcome, 'accepted')   # a selected set
        self.assertEqual(cr.pending, [])
        self.assertEqual(c.send('job.cancel', {'job_id': 'gone'}).reason, 'JOB_NOT_FOUND')
        self.assertEqual(c.send('job.cancel_pending', {'job_ids': [p2, 'gone']}).reason, 'JOB_NOT_FOUND')

    def test_a_set_cancellation_is_all_or_nothing(self):
        core, app, player, cr, c, foot = creative()
        queue(c, cr)
        p1, p2 = queue(c, cr), queue(c, cr)
        self.assertEqual(c.send('job.cancel_pending', {'job_ids': [p1, 'nope', p2]}).reason, 'JOB_NOT_FOUND')
        self.assertEqual(cr.pending, [p1, p2])

    def test_the_foreground_operation_cannot_be_cancelled_through_the_job_command(self):
        core, app, player, cr, c, foot = creative()
        fg = queue(c, cr, foreground=True)
        self.assertEqual(c.send('job.cancel', {'job_id': fg}).reason, 'JOB_NOT_CANCELLABLE')
        self.assertEqual(cr.foreground['id'], fg)

    def test_job_cancellation_needs_no_pedal_gesture_and_no_new_pedal_combination_exists(self):
        self.assertEqual(PERFORMANCE_COMMANDS, ('go', 'stop', 'next', 'previous', 'reset'))
        self.assertEqual(ADMITTED_COMMANDS[Mode.CREATIVE], frozenset())            # no creative pedal vocabulary added
        self.assertEqual(cueconfig.HID_COMMANDS, ('go', 'stop', 'next', 'previous', 'reset'))
        self.assertEqual(cueconfig.NAVIGATION, ('next', 'previous', 'reset'))
        core, app, player, cr, c, foot = creative()
        self.assertEqual(foot.press('cancel_job'), 'no_effect')     # not a pedal command: nothing to express it with

    def test_the_pending_queue_survives_unrelated_foreground_stop_operations(self):
        core, app, player, cr, c, foot = creative()
        c.send('session.arm', {'session_id': 's'})
        queue(c, cr)
        pend = [queue(c, cr), queue(c, cr)]
        for _ in range(3):
            c.send('capture.start')
            foot.press('stop')
        self.assertEqual(cr.pending, pend)


class ControllerLossTests(unittest.TestCase):
    def test_a_controller_disconnect_during_capture_leaves_it_stoppable_from_the_pedal(self):
        core, app, player, cr, c, foot = creative()
        c.send('session.arm', {'session_id': 's'})
        c.send('capture.start')
        core.disconnect(c.session)
        self.assertEqual(cr.foreground['kind'], 'capture')          # nothing invented: not finalised, not cancelled
        self.assertEqual(c.send('capture.stop').reason, 'SESSION_INVALID')
        self.assertEqual(foot.press('stop'), 'stopped:capture')
        self.assertIsNone(cr.foreground)

    def test_a_stalled_or_failed_display_never_starts_a_capture_or_advances_a_slot(self):
        core, app, player, cr, c, foot = creative()
        c.send('session.arm', {'session_id': 's'})
        from tests.controllerrig import BrokenSink
        core._sinks[c.session] = BrokenSink()
        for _ in range(20):
            core.pump()
        c.disconnect()
        c2 = SimulatedController(core)
        c2.connect()
        self.assertEqual((cr.foreground, cr.armed, player.plays), (None, 's', []))   # armed, but nothing started

    def test_connecting_pumping_and_mode_transitions_never_start_capture_audition_or_playback(self):
        core, app, player, cr, c, foot = creative()
        c.send('session.arm', {'session_id': 's'})
        c.send('audition.select_route', {'route_id': 'route-multi'})
        c.send('audition.preview_stereo')
        queue(c, cr)
        core.pump()
        enter(app, Mode.PERFORMANCE)
        enter(app, Mode.CREATIVE)
        self.assertEqual((cr.foreground, cr.audio_starts, player.plays), (None, 0, []))

    def test_a_physical_go_in_creative_starts_a_capture_only_for_an_armed_target(self):
        core, app, player, cr, c, foot = creative()
        self.assertEqual(foot.press('go'), 'no_effect')
        c.send('session.arm', {'session_id': 's'})
        self.assertEqual(foot.press('go'), 'started:capture')
        self.assertEqual(player.plays, [])                             # a capture is not cue playback


class AuditionTests(unittest.TestCase):
    def test_selecting_a_route_or_preparing_a_preview_starts_no_audio(self):
        core, app, player, cr, c, foot = creative()
        self.assertEqual(c.send('audition.select_route', {'route_id': 'route-stereo-1'}).outcome, 'accepted')
        r = c.send('audition.preview_stereo')
        self.assertEqual(r.outcome, 'accepted')
        self.assertIn('no audio was started', r.detail)
        c.send('audition.select_layer', {'layer_id': 'l1'})
        c.send('audition.select_material', {'material_id': 'm1'})
        self.assertEqual((cr.audio_starts, cr.foreground, player.plays), (0, None, []))

    def test_an_invalid_or_unqualified_route_is_refused_before_any_audio(self):
        core, app, player, cr, c, foot = creative()
        for route in ('route-unknown', 'iD4-unqualified', 'x'):
            r = c.send('audition.select_route', {'route_id': route})
            self.assertEqual((r.outcome, r.reason), ('rejected', 'AUDITION_ROUTE_UNSAFE'), route)
        self.assertIsNone(cr.route)
        self.assertEqual(c.send('audition.preview_stereo').reason, 'AUDITION_ROUTE_UNSAFE')   # no route selected
        self.assertEqual(c.send('audition.start').reason, 'AUDITION_ROUTE_UNSAFE')
        self.assertEqual((cr.audio_starts, cr.foreground), (0, None))

    def test_audition_starts_only_on_an_explicit_start_and_only_the_fake_counts_it(self):
        core, app, player, cr, c, foot = creative()
        c.send('audition.select_route', {'route_id': 'route-stereo-1'})
        self.assertEqual(c.send('audition.start').outcome, 'accepted')
        self.assertEqual((cr.audio_starts, player.plays), (1, []))     # never the performance player
        self.assertEqual(c.send('audition.stop').outcome, 'accepted')
        self.assertIsNone(cr.foreground)

    def test_audition_is_not_admitted_in_performance_or_management(self):
        for mode in (Mode.PERFORMANCE, Mode.MANAGEMENT):
            cr = SimulatedCreative()
            core, app, player = make_core(modes=ALL, creative=cr)
            if mode is not Mode.PERFORMANCE:
                enter(app, mode)
            c = SimulatedController(core)
            c.connect()
            for op, pl in (('audition.start', {}), ('audition.select_route', {'route_id': 'route-multi'}),
                           ('audition.preview_stereo', {}), ('candidate.compare', {'candidate_ids': ['a', 'b']})):
                self.assertEqual(c.send(op, pl).reason, 'MODE_NOT_ADMITTED', (mode, op))
            self.assertEqual(cr.calls, [])

    def test_audition_is_refused_with_playback_active_before_anything_else(self):
        cr = SimulatedCreative()
        core, app, player = make_core(creative=cr)
        c = SimulatedController(core)
        c.connect()
        app.execute('go')
        for op, pl in (('audition.start', {}), ('audition.select_route', {'route_id': 'route-multi'}),
                       ('audition.preview_stereo', {})):
            self.assertEqual(c.send(op, pl).reason, 'PLAYBACK_ACTIVE', op)
        self.assertEqual((cr.calls, cr.audio_starts, len(player.plays), app.snapshot().state),
                         ([], 0, 1, State.STARTING))

    def test_defence_in_depth_playback_active_wins_even_inside_creative(self):
        core, app, player, cr, c, foot = creative()
        with mock.patch.object(CueApp, 'playback_active', new_callable=mock.PropertyMock, return_value=True):
            self.assertEqual(c.send('audition.start').reason, 'PLAYBACK_ACTIVE')
        self.assertEqual(c.send('audition.select_route', {'route_id': 'route-multi'}).outcome, 'accepted')

    def test_stereo_audition_never_touches_performance_routing_or_selection(self):
        cr = SimulatedCreative()
        core, app, player = make_core(modes=ALL, creative=cr)
        app.execute('next')                                           # the operator's performance selection: cue 2
        before = app.snapshot()
        enter(app, Mode.CREATIVE)
        c = SimulatedController(core)
        c.connect()
        c.send('audition.select_route', {'route_id': 'route-stereo-1'})
        c.send('audition.preview_stereo')
        c.send('audition.solo', {'layer_id': 'l1', 'enabled': True})
        c.send('audition.start')
        c.send('audition.stop')
        enter(app, Mode.PERFORMANCE)
        self.assertEqual(app.snapshot(), before)                      # the previous performance selection is intact
        self.assertEqual(player.plays, [])
        # no operation exists that changes performance buses, devices or published routing
        from cue.controller.operations import OPERATIONS
        for op in OPERATIONS:
            self.assertNotRegex(op, r'(bus|device|downmix|routing|output)')

    def test_a_stereo_only_interface_is_a_route_not_a_collapse_of_performance_buses(self):
        # the contract: only audition routes are selectable, only in CREATIVE, and they are judged by the fake's
        # qualification, never inferred; returning to PERFORMANCE leaves nothing selected there
        cr = SimulatedCreative(qualified_routes=('route-stereo-1',))
        core, app, player = make_core(modes=ALL, creative=cr)
        enter(app, Mode.CREATIVE)
        c = SimulatedController(core)
        c.connect()
        self.assertEqual(c.send('audition.select_route', {'route_id': 'route-multi'}).reason, 'AUDITION_ROUTE_UNSAFE')
        self.assertEqual(c.send('audition.select_route', {'route_id': 'route-stereo-1'}).outcome, 'accepted')

    def test_selection_navigation_and_comparison_never_approve_publish_or_promote(self):
        core, app, player, cr, c, foot = creative()
        for op, pl in (('audition.select_material', {'material_id': 'm'}), ('audition.previous', {}),
                       ('audition.next', {}), ('audition.restart', {}), ('audition.repeat', {}),
                       ('candidate.compare', {'candidate_ids': ['a', 'b']})):
            self.assertEqual(c.send(op, pl).outcome, 'accepted', op)
        names = [n for n, _ in cr.calls]
        for forbidden in ('draft.approve', 'song.publish', 'candidate.restore', 'setlist.manage'):
            self.assertNotIn(forbidden, names)
        self.assertEqual(cr.rev, 1)                                    # listening changed no revision


class PhysicalIndependenceTests(unittest.TestCase):
    """GO and STOP are physical and need no session, snapshot, response, configuration UI or connection."""

    COMMANDS = ('go', 'stop', 'next', 'previous', 'reset')

    def test_a_subscribed_controller_core_changes_no_application_behaviour_for_any_short_command_sequence(self):
        for seq in itertools.product(self.COMMANDS, repeat=4):
            plain, p1 = make_app()
            watched, p2 = make_app()
            ControllerCore(watched, authorizer=authorizer())        # subscribed, no session, no controller at all
            for cmd in seq:
                a, b = plain.execute(cmd), watched.execute(cmd)
                self.assertEqual(a, b, (seq, cmd))
                if plain.snapshot().state == State.STARTING:
                    for app in (plain, watched):
                        app.on_playback_event('started', app.snapshot().session)
                elif plain.snapshot().state == State.STOPPING:
                    for app in (plain, watched):
                        app.on_playback_event('stopped', app.snapshot().session)
            self.assertEqual(plain.snapshot(), watched.snapshot(), seq)
            self.assertEqual((p1.plays, p1.stops), (p2.plays, p2.stops), seq)

    def test_go_and_stop_work_with_no_controller_session_no_snapshot_and_no_core(self):
        app, player = make_app()
        foot = SimulatedFootController(app)
        self.assertTrue(foot.press('go').accepted)
        app.on_playback_event('started', app.snapshot().session)
        self.assertTrue(foot.press('stop').accepted)
        self.assertEqual((len(player.plays), len(player.stops)), (1, 1))

    def test_physical_commands_never_look_at_a_display_snapshot_or_revision(self):
        core, app, player = make_core()
        c = SimulatedController(core)
        c.connect()
        seen = c.snapshot['state_revision']
        app.execute('next')
        app.execute('previous')
        self.assertNotEqual(core.state_revision, seen)               # the controller's view is stale ...
        foot = SimulatedFootController(app)
        self.assertTrue(foot.press('go').accepted)                    # ... and the pedal does not care
        self.assertEqual(len(player.plays), 1)

    def test_the_epoch_fence_is_the_only_gate_a_physical_edge_has_and_it_is_the_v1_one(self):
        core, app, player = make_core(modes=ALL, creative=SimulatedCreative())
        foot = SimulatedFootController(app)
        old = app.control_epoch
        enter(app, Mode.CREATIVE)
        enter(app, Mode.PERFORMANCE)
        self.assertEqual(foot.press('go', epoch=old), 'STALE_EPOCH')   # a press held across transitions is stale
        self.assertEqual(player.plays, [])
        self.assertTrue(foot.press('go').accepted)                     # a fresh edge works

    def test_unplugging_the_controller_during_playback_changes_nothing(self):
        core, app, player, = make_core()[:3]
        c = SimulatedController(core)
        c.connect()
        SimulatedFootController(app).press('go')
        app.on_playback_event('started', app.snapshot().session)
        snap = app.snapshot()
        core.disconnect(c.session)
        for _ in range(10):
            core.pump()
        self.assertEqual((app.snapshot(), player.stops), (snap, []))
        self.assertEqual(c.link.lost().headline, 'LINK LOST')


if __name__ == '__main__':
    unittest.main()
