"""Controller sessions, ordering, replay protection, reconnection and bounded resources (ADR 0023, A26).

SIMULATED: the "link" is in-process. Real cable behaviour (unplug, power loss, ZenPad crash) is hardware
qualification (A26/A27, V11) and is not claimed here. Race tests use explicit events and barriers, not sleeps.
"""
import threading
import unittest

from cue.controller import sessions
from cue.controller.core import ControllerCore
from cue.controller.messages import PROTOCOL
from cue.modes import Mode
from cue.state import State
from tests.controllerrig import (SimulatedController, SimulatedCreative, SimulatedFootController, authorizer,
                                 enter, make_core)


def creative_rig(mode=Mode.CREATIVE, **kw):
    cr = SimulatedCreative()
    core, app, player = make_core(modes=(Mode.PERFORMANCE, Mode.CREATIVE, Mode.MANAGEMENT), creative=cr, **kw)
    cr.app = app
    if mode is not Mode.PERFORMANCE:
        enter(app, mode)
    c = SimulatedController(core)
    c.connect()
    return core, app, player, cr, c


class SessionLifecycleTests(unittest.TestCase):
    def test_connecting_executes_nothing_and_grants_a_fresh_authoritative_snapshot(self):
        core, app, player, cr, _ = creative_rig(Mode.PERFORMANCE)
        before = (app.snapshot(), app.control_epoch, app.mode)
        c = SimulatedController(core)
        w = c.connect()
        self.assertEqual(w['type'], 'welcome')
        self.assertEqual((w['snapshot']['mode'], w['snapshot']['epoch'], w['snapshot']['appliance']['state']),
                         ('performance', 0, 'ready'))
        self.assertEqual((app.snapshot(), app.control_epoch, app.mode, player.plays, cr.calls), (*before, [], []))

    def test_every_connection_has_a_new_unguessable_session_identity(self):
        core, *_ = make_core()
        ids = set()
        for _ in range(200):
            w = core.connect('sim-zenpad')
            self.assertRegex(w['session'], r's-[0-9a-f]+-[0-9a-f]{16}')
            ids.add(w['session'])
            core.disconnect(w['session'])
        self.assertEqual(len(ids), 200)

    def test_an_identity_is_never_reused_while_live(self):
        core, app, player = make_core()
        core2 = ControllerCore(app, authorizer=authorizer(), rng=lambda: 'fixed')
        a, b = core2.connect('sim-zenpad'), core2.connect('sim-terminal')
        self.assertEqual((a['type'], b['type']), ('welcome', 'welcome'))
        self.assertNotEqual(a['session'], b['session'])     # even a constant random source cannot repeat an identity
        core2.disconnect(a['session'])
        self.assertNotEqual(core2.connect('sim-zenpad')['session'], a['session'])   # nor reuse a closed one

    def test_unauthorised_and_malformed_controllers_get_no_session(self):
        core, *_ = make_core()
        for label in ('stranger', '', None, 5, '../x', 'a b', object()):
            self.assertEqual(core.connect(label)['reason'], 'UNAUTHORIZED', label)
        bad = ControllerCore(core.app, authorizer=lambda label: 1 / 0)
        self.assertEqual(bad.connect('sim-zenpad')['reason'], 'UNAUTHORIZED')
        self.assertEqual(len(core.sessions), 0)

    def test_a_session_is_bounded_in_number_and_a_connection_never_evicts_another(self):
        core, *_ = make_core()
        live = [core.connect('sim-zenpad') for _ in range(sessions.MAX_LIVE)]
        self.assertTrue(all(w['type'] == 'welcome' for w in live))
        self.assertEqual(core.connect('sim-zenpad')['reason'], 'SESSION_LIMIT_EXCEEDED')
        self.assertTrue(all(core.sessions.get(w['session']) for w in live))
        core.disconnect(live[0]['session'])
        self.assertEqual(core.connect('sim-zenpad')['type'], 'welcome')

    def test_session_identity_alone_grants_no_authority(self):
        core, app, player, cr, c = creative_rig(Mode.CREATIVE)
        reader = SimulatedController(core, label='sim-reader')
        reader.connect()
        self.assertEqual(reader.send('layer.lock', {'layer_id': 'l'}, expect={'domain': cr.rev}).reason, 'UNAUTHORIZED')
        # grants cannot be claimed in a message
        m = reader.message('layer.lock', {'layer_id': 'l'}, grants=['creative'])
        self.assertEqual(core.submit(m).reason, 'MALFORMED_MESSAGE')
        # nor can another session's identity be borrowed without being valid
        self.assertEqual(core.submit(reader.message('inspect.status', session='s-0123456789abcdef')).reason,
                         'SESSION_INVALID')

    def test_a_disconnected_session_is_invalid_and_leaves_nothing_behind(self):
        core, app, player, cr, c = creative_rig(Mode.CREATIVE)
        self.assertEqual(c.send('inspect.layers').outcome, 'accepted')
        self.assertTrue(c.disconnect())
        self.assertFalse(c.disconnect())
        r = c.send('inspect.layers')
        self.assertEqual(r.reason, 'SESSION_INVALID')
        self.assertIsNone(core.snapshot(c.session))
        self.assertEqual((len(core.sessions), core._sinks), (0, {}))
        self.assertEqual(c.link.view().link, 'lost')
        self.assertEqual(c.link.view().headline, 'LINK LOST')


class ReplayAndOrderingTests(unittest.TestCase):
    def setUp(self):
        self.core, self.app, self.player, self.cr, self.c = creative_rig(Mode.CREATIVE)

    def lock(self, **kw):
        return self.c.send('layer.lock', {'layer_id': 'l1'}, expect={'domain': self.cr.rev}, **kw)

    def test_a_duplicate_request_is_answered_without_a_second_execution(self):
        m = self.c.message('draft.create', {'name': 'Song'})
        first, second = self.core.submit(m), self.core.submit(m)
        self.assertEqual((first.outcome, second.reason, second.duplicate_of), ('accepted', 'DUPLICATE_REQUEST', 'accepted'))
        self.assertEqual(len(self.cr.calls), 1)
        # a duplicate of a refused request stays refused and says so
        bad = self.c.message('layer.lock', {'layer_id': 'l'}, expect={'domain': 99})
        a, b = self.core.submit(bad), self.core.submit(bad)
        self.assertEqual((a.reason, b.reason, b.duplicate_of), ('REVISION_CONFLICT', 'DUPLICATE_REQUEST', 'rejected'))

    def test_a_reused_request_identity_with_different_content_is_still_a_duplicate(self):
        self.core.submit(self.c.message('draft.create', {'name': 'One'}, request='same'))
        r = self.core.submit(self.c.message('draft.create', {'name': 'Two'}, request='same'))
        self.assertEqual(r.reason, 'DUPLICATE_REQUEST')
        self.assertEqual(self.cr.names, {'One'})

    def test_reordered_requests_cannot_repeat_or_apply_late(self):
        earlier = self.c.message('draft.create', {'name': 'Earlier'})
        later = self.c.message('draft.create', {'name': 'Later'})
        self.assertEqual(self.core.submit(later).outcome, 'accepted')
        r = self.core.submit(earlier)
        self.assertEqual(r.reason, 'OUT_OF_ORDER_REQUEST')
        self.assertEqual(self.cr.names, {'Later'})
        # the same sequence number with a new identity is also not newer
        r = self.core.submit(self.c.message('draft.create', {'name': 'Again'}, seq=later['seq']))
        self.assertEqual(r.reason, 'OUT_OF_ORDER_REQUEST')

    def test_gaps_in_the_sequence_are_allowed_but_never_going_back(self):
        self.assertEqual(self.c.send('inspect.layers', seq=5).outcome, 'accepted')
        self.assertEqual(self.c.send('inspect.layers', seq=9).outcome, 'accepted')
        self.assertEqual(self.c.send('inspect.layers', seq=8).reason, 'OUT_OF_ORDER_REQUEST')

    def test_a_replay_older_than_the_remembered_history_is_still_refused_by_the_sequence(self):
        first = self.c.message('draft.create', {'name': 'First'})
        self.assertEqual(self.core.submit(first).outcome, 'accepted')
        for _ in range(sessions.HISTORY + 10):
            self.c.send('inspect.layers')
        self.assertEqual(self.core.submit(first).reason, 'OUT_OF_ORDER_REQUEST')   # evicted from history, not from order
        self.assertEqual(self.cr.names, {'First'})

    def test_a_refused_request_consumes_its_position_and_cannot_be_judged_twice(self):
        stale = self.c.message('layer.lock', {'layer_id': 'l'}, expect={'domain': 99})
        self.assertEqual(self.core.submit(stale).reason, 'REVISION_CONFLICT')
        fixed = dict(stale, expect={'domain': self.cr.rev})
        self.assertEqual(self.core.submit(fixed).reason, 'DUPLICATE_REQUEST')
        self.assertEqual(self.cr.locked, set())

    def test_a_request_from_an_earlier_control_epoch_is_rejected_after_a_mode_change(self):
        queued = self.c.message('layer.generate', {'layer_id': 'l9'})         # built in CREATIVE, epoch 1
        enter(self.app, Mode.PERFORMANCE)
        enter(self.app, Mode.CREATIVE)                                         # epoch 3: same mode, different epoch
        r = self.core.submit(queued)
        self.assertEqual(r.reason, 'STALE_EPOCH')
        self.assertEqual(self.cr.calls, [])
        self.c.refresh()
        self.assertEqual(self.c.send('layer.generate', {'layer_id': 'l9'}).outcome, 'accepted')

    def test_the_outstanding_limit_is_enforced_and_released(self):
        t = sessions.SessionTable()
        s = t.open('x', ())
        for i in range(sessions.MAX_OUTSTANDING):
            self.assertIs(t.reserve(s.id, f'r{i}', i + 1), s)
        self.assertEqual(t.reserve(s.id, 'rx', 99).reason, 'OUTSTANDING_LIMIT')
        t.complete(s.id, 'r0', 'accepted', None)
        self.assertIs(t.reserve(s.id, 'rx', 99), s)

    def test_history_is_bounded_per_session(self):
        for _ in range(sessions.HISTORY * 3):
            self.c.send('inspect.layers')
        self.assertLessEqual(len(self.core.sessions.get(self.c.session).history), sessions.HISTORY)


class ReconnectionTests(unittest.TestCase):
    """Cases 1 to 10 of the reconnection contract."""

    def test_1_disconnect_before_request_delivery(self):
        core, app, player, cr, c = creative_rig(Mode.CREATIVE)
        m = c.message('draft.create', {'name': 'Song'})
        c.disconnect()
        self.assertEqual(core.submit(m).reason, 'SESSION_INVALID')
        self.assertEqual((cr.calls, cr.names), ([], set()))

    def test_2_disconnect_during_an_admitted_request_keeps_its_own_lifecycle(self):
        core, app, player, cr, c = creative_rig(Mode.CREATIVE)
        cr.hold = threading.Event()
        out = []
        t = threading.Thread(target=lambda: out.append(c.send('layer.lock', {'layer_id': 'l1'}, expect={'domain': cr.rev})))
        t.start()
        self.assertTrue(cr.entered.wait(5))            # the request is admitted and executing
        core.disconnect(c.session)                      # the controller vanishes mid-request
        cr.hold.set()
        t.join(5)
        self.assertFalse(t.is_alive())
        self.assertEqual(cr.locked, {'l1'})             # the admitted operation was neither cancelled nor undone
        self.assertEqual(len(core.sessions), 0)         # nothing is retained for the dead session
        self.assertEqual(c.send('inspect.layers').reason, 'SESSION_INVALID')

    def test_3_reconnect_before_an_earlier_response_was_delivered_repeats_nothing(self):
        core, app, player, cr, c = creative_rig(Mode.CREATIVE)
        c.send('draft.create', {'name': 'Song'})        # executed; the controller never saw the answer
        old = list(c.sent)
        c.disconnect()
        c2 = SimulatedController(core)
        c2.connect()
        for m in old:
            self.assertEqual(core.submit(m).reason, 'SESSION_INVALID')
        self.assertEqual(cr.names, {'Song'})
        self.assertEqual(len(cr.calls), 1)
        # the new session starts clean: it must read state and decide again; nothing was queued for it
        self.assertEqual(c2.send('draft.create', {'name': 'Song'}).reason, 'NAME_CONFLICT')

    def test_4_replay_from_a_previous_session_is_rejected(self):
        core, app, player, cr, c = creative_rig(Mode.CREATIVE)
        for i in range(5):
            c.send('draft.create', {'name': f'S{i}'})
        old = list(c.sent)
        core.disconnect(c.session)
        n = len(cr.calls)
        c2 = SimulatedController(core)
        c2.connect()
        self.assertTrue(all(core.submit(m).reason == 'SESSION_INVALID' for m in old))
        # even relabelled with the new session, an old request is judged by the new session's order and epoch
        relabelled = [dict(m, session=c2.session) for m in old]
        first = core.submit(relabelled[0])          # judged on its own merits in the new session: 'S0' exists
        self.assertEqual((first.outcome, first.reason), ('rejected', 'NAME_CONFLICT'))
        self.assertEqual(core.submit(relabelled[0]).reason, 'DUPLICATE_REQUEST')
        self.assertEqual(len(cr.calls), n + 1)

    def test_5_duplicates_in_the_current_session_and_6_out_of_order(self):
        # covered in ReplayAndOrderingTests; here: both at once, interleaved
        core, app, player, cr, c = creative_rig(Mode.CREATIVE)
        a, b, d = (c.message('draft.create', {'name': n}) for n in 'ABD')
        results = [core.submit(x).reason for x in (b, a, b, d, a, d)]
        self.assertEqual(results, [None, 'OUT_OF_ORDER_REQUEST', 'DUPLICATE_REQUEST', None, 'OUT_OF_ORDER_REQUEST',
                                   'DUPLICATE_REQUEST'])
        self.assertEqual(cr.names, {'B', 'D'})

    def test_7_commands_retained_across_a_mode_and_control_epoch_change_are_rejected(self):
        core, app, player, cr, c = creative_rig(Mode.CREATIVE)
        retained = [c.message('layer.generate', {'layer_id': f'l{i}'}) for i in range(3)]
        enter(app, Mode.PERFORMANCE)
        self.assertTrue(all(core.submit(m).reason == 'STALE_EPOCH' for m in retained))
        self.assertEqual(cr.calls, [])

    def test_8_controller_restart_while_the_appliance_is_playing(self):
        core, app, player, cr, c = creative_rig(Mode.PERFORMANCE)
        foot = SimulatedFootController(app)
        self.assertTrue(foot.press('go').accepted)
        app.on_playback_event('started', app.snapshot().session)
        core.disconnect(c.session)                       # the controller process dies
        self.assertEqual((app.snapshot().state, player.stops, len(player.plays)), (State.PLAYING, [], 1))
        c2 = SimulatedController(core)
        w = c2.connect()                                 # and restarts: connecting changes nothing
        self.assertEqual((w['snapshot']['appliance']['state'], w['snapshot']['safely_idle']), ('playing', False))
        self.assertEqual((app.snapshot().state, player.stops, len(player.plays)), (State.PLAYING, [], 1))
        self.assertEqual(c2.send('cue.next').reason, 'PLAYBACK_ACTIVE')
        self.assertTrue(foot.press('stop').accepted)     # the pedal still stops it
        self.assertEqual(len(player.stops), 1)

    def test_9_controller_reconnect_while_a_cue_is_stopping(self):
        core, app, player, cr, c = creative_rig(Mode.PERFORMANCE)
        foot = SimulatedFootController(app)
        foot.press('go')
        sess = app.snapshot().session
        app.on_playback_event('started', sess)
        foot.press('stop')
        self.assertEqual(app.snapshot().state, State.STOPPING)
        core.disconnect(c.session)
        c2 = SimulatedController(core)
        w = c2.connect()
        self.assertEqual(w['snapshot']['appliance']['state'], 'stopping')
        self.assertFalse(w['snapshot']['safely_idle'])
        self.assertEqual(c2.send('mode.request', {'target': 'creative'}).reason, 'NOT_IDLE')
        self.assertEqual(c2.send('cue.next').reason, 'PLAYBACK_ACTIVE')
        app.on_playback_event('stopped', sess)           # STOP re-arms the same cue; nothing advanced
        self.assertEqual((app.snapshot().state, app.snapshot().position), (State.READY, 1))
        self.assertEqual(len(player.plays), 1)

    def test_10_repeated_connection_and_disconnection_does_not_grow_resources(self):
        core, app, player, cr, c = creative_rig(Mode.CREATIVE)
        core.disconnect(c.session)
        for i in range(3000):
            cc = SimulatedController(core)
            cc.connect()
            cc.send('inspect.layers')
            if i % 3 == 0:
                cc.send('draft.create', {'name': f'n{i}'})
            core.disconnect(cc.session)
        self.assertEqual((len(core.sessions), len(core._sinks), core.sessions._live), (0, 0, {}))
        self.assertEqual(len(cr.names), 1000)            # provider data is the fake's own, not protocol retention

    def test_no_controller_lifecycle_event_starts_playback_and_no_go_is_ever_retried(self):
        core, app, player, cr, c = creative_rig(Mode.PERFORMANCE)
        for _ in range(20):
            cc = SimulatedController(core)
            cc.connect()
            cc.send('cue.go')
            cc.send('cue.stop')
            cc.send('cue.next')
            cc.disconnect()
            core.pump()
        self.assertEqual((player.plays, player.stops), ([], []))
        self.assertEqual(app.snapshot().state, State.READY)


class StagedChangeAndSessionTests(unittest.TestCase):
    pass  # configuration/session interplay is covered in tests/test_controller_config.py


class ConcurrencyTests(unittest.TestCase):
    def test_concurrent_delivery_of_the_same_request_executes_it_exactly_once(self):
        core, app, player, cr, c = creative_rig(Mode.CREATIVE)
        m = c.message('draft.create', {'name': 'Once'})
        n = 8
        barrier = threading.Barrier(n)
        out = []

        def go():
            barrier.wait()
            out.append(core.submit(m))
        threads = [threading.Thread(target=go) for _ in range(n)]
        [t.start() for t in threads]
        [t.join(5) for t in threads]
        self.assertEqual(sorted(r.reason or 'ok' for r in out), ['DUPLICATE_REQUEST'] * (n - 1) + ['ok'])
        self.assertEqual(cr.calls, [('draft.create', {'name': 'Once'})])
        for r in out:
            if r.reason == 'DUPLICATE_REQUEST':
                self.assertIn(r.duplicate_of, ('in_progress', 'accepted'))

    def test_a_duplicate_arriving_while_the_first_is_executing_is_refused_without_waiting_for_it(self):
        core, app, player, cr, c = creative_rig(Mode.CREATIVE)
        m = c.message('draft.create', {'name': 'Slow'})
        cr.hold = threading.Event()
        first = []
        t = threading.Thread(target=lambda: first.append(core.submit(m)))
        t.start()
        self.assertTrue(cr.entered.wait(5))
        dup = core.submit(m)                              # returns while the first is still inside the handler
        self.assertEqual((dup.reason, dup.duplicate_of), ('DUPLICATE_REQUEST', 'in_progress'))
        cr.hold.set()
        t.join(5)
        self.assertEqual((first[0].outcome, len(cr.calls)), ('accepted', 1))

    def test_a_request_racing_a_mode_change_is_executed_in_its_epoch_or_refused_never_in_the_new_mode(self):
        for _ in range(60):
            core, app, player, cr, c = creative_rig(Mode.CREATIVE)
            cr.app = app
            m = c.message('layer.generate', {'layer_id': 'l1'})
            barrier = threading.Barrier(2)
            res = []

            def req():
                barrier.wait()
                res.append(core.submit(m))

            def change():
                barrier.wait()
                res.append(app.request_mode(Mode.PERFORMANCE, quiesce_creative=cr.quiesce))
            ts = [threading.Thread(target=req), threading.Thread(target=change)]
            [t.start() for t in ts]
            [t.join(5) for t in ts]
            self.assertTrue(all(mode is Mode.CREATIVE for mode in cr.modes), cr.modes)
            self.assertEqual(len(cr.modes), 1 if any(getattr(r, 'outcome', '') == 'accepted' for r in res) else 0)

    def test_a_physical_go_racing_a_controller_navigation_stays_serialised(self):
        seen = set()
        for _ in range(80):
            core, app, player, cr, c = creative_rig(Mode.PERFORMANCE, cues=('a.wav', 'b.wav', 'c.wav', 'd.wav'))
            foot = SimulatedFootController(app)
            barrier = threading.Barrier(2)
            res = {}

            def nav():
                barrier.wait()
                res['nav'] = c.send('cue.next')

            def go():
                barrier.wait()
                res['go'] = foot.press('go')
            ts = [threading.Thread(target=nav), threading.Thread(target=go)]
            [t.start() for t in ts]
            [t.join(5) for t in ts]
            snap = app.snapshot()
            self.assertEqual(len(player.plays), 1)                                   # one GO plays exactly one cue
            if res['nav'].outcome == 'accepted':                                     # navigation first: GO plays cue 2
                self.assertEqual(player.plays[0][1], '/src/b.wav')
            else:                                                                    # GO first: navigation ignored
                self.assertEqual((res['nav'].reason, player.plays[0][1]), ('PLAYBACK_ACTIVE', '/src/a.wav'))
            self.assertEqual(snap.state, State.STARTING)
            seen.add(res['nav'].outcome)
        self.assertTrue(seen <= {'accepted', 'rejected'})

    def test_a_physical_stop_racing_a_controller_disconnect_always_stops(self):
        for _ in range(60):
            core, app, player, cr, c = creative_rig(Mode.PERFORMANCE)
            foot = SimulatedFootController(app)
            foot.press('go')
            app.on_playback_event('started', app.snapshot().session)
            barrier = threading.Barrier(2)
            res = []

            def stop():
                barrier.wait()
                res.append(foot.press('stop'))

            def drop():
                barrier.wait()
                core.disconnect(c.session)
            ts = [threading.Thread(target=stop), threading.Thread(target=drop)]
            [t.start() for t in ts]
            [t.join(5) for t in ts]
            self.assertTrue(res[0].accepted)
            self.assertEqual((app.snapshot().state, len(player.stops)), (State.STOPPING, 1))


if __name__ == '__main__':
    unittest.main()
