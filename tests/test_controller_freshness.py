"""Snapshot freshness, ordering, link loss and bounded delivery (ADR 0023, ADR 0015, A26).

SIMULATED consumers only. The monotonic clock is injected, so no test sleeps.
"""
import json
import threading
import unittest

from cue import presentation
from cue.controller import link as linkmod
from cue.controller.core import HEARTBEAT_SECONDS
from cue.controller.link import SnapshotLink
from cue.controller.messages import PROTOCOL, thaw
from cue.modes import Mode
from cue.state import State
from tests.controllerrig import (BoundedQueueSink, BrokenSink, ConflatingSink, SimulatedController,
                                 SimulatedCreative, SimulatedFootController, enter, make_core)


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def snap(seq, state='ready', instance='i-a', session='s-1'):
    """A complete, valid logical snapshot (the receiver validates the whole contract before it accepts one)."""
    return {'protocol': PROTOCOL, 'version': 1, 'type': 'snapshot', 'instance': instance, 'session': session,
            'seq': seq, 'mode': 'performance', 'epoch': 0, 'state_revision': seq, 'config_revision': None,
            'domain': {'supported': False, 'revision': None},
            'appliance': {'state': state, 'position': 1, 'total': 3, 'filename': 'a.wav', 'next_filename': None,
                          'error': None},
            'safely_idle': True, 'activity': {'supported': False}, 'capabilities': {},
            'operations': {'admitted': [], 'refused': {}},
            'config': {'supported': False, 'revision': None, 'staged': None, 'recovery_required': False}}


def welcome(seq=1, state='ready', instance='i-a', session='s-1'):
    """What a genuinely new connection returns; the only thing that can establish the receiver's stream."""
    return {'type': 'welcome', 'session': session, 'instance': instance,
            'snapshot': snap(seq, state, instance, session)}


class LinkTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.link = SnapshotLink(clock=self.clock)

    def test_the_staleness_threshold_and_heartbeat_follow_the_v1_status_contract(self):
        self.assertEqual(self.link.stale_after, presentation.STALE_AFTER)
        self.assertEqual(presentation.STALE_AFTER, 2.0)
        self.assertEqual(HEARTBEAT_SECONDS, 0.25)
        self.assertGreaterEqual(self.link.stale_after / HEARTBEAT_SECONDS, 8)

    def test_waiting_before_any_snapshot_is_unknown(self):
        v = self.link.view()
        self.assertEqual((v.link, v.headline), ('waiting', 'UNKNOWN'))

    def test_a_fresh_snapshot_is_live_and_reports_the_state(self):
        v = self.link.establish(welcome(1, 'playing'))
        self.assertEqual((v.link, v.headline), ('live', 'PLAYING'))
        self.assertEqual(self.link.update(snap(2, 'stopping')).headline, 'STOPPING')

    def test_a_snapshot_cannot_establish_a_stream_by_itself(self):
        v = self.link.update(snap(1, 'playing'))
        self.assertEqual((v.link, v.headline), ('waiting', 'UNKNOWN'))

    def test_stale_state_is_never_presented_as_ready_or_playing(self):
        for state in ('ready', 'playing', 'stopping'):
            link = SnapshotLink(clock=self.clock)
            link.establish(welcome(1, state))
            self.clock.t += 1.9
            self.assertEqual(link.view().headline, state.upper())
            self.clock.t += 0.2
            v = link.view()
            self.assertEqual((v.link, v.headline), ('stale', 'UNKNOWN'), state)
            self.assertEqual(v.snapshot['appliance']['state'], state)   # kept only as the last KNOWN state

    def test_a_replayed_or_reordered_snapshot_cannot_refresh_a_stale_link(self):
        self.link.establish(welcome(5, 'ready'))
        self.clock.t += 3
        for replay in (snap(5, 'playing'), snap(4, 'playing'), snap(1, 'playing')):
            v = self.link.update(replay)
            self.assertEqual((v.link, v.headline), ('stale', 'UNKNOWN'))
        v = self.link.update(snap(6, 'ready'))
        self.assertEqual((v.link, v.headline), ('live', 'READY'))

    def test_a_replay_cannot_revert_newer_accepted_state(self):
        self.link.establish(welcome(5, 'playing'))
        v = self.link.update(snap(4, 'ready'))
        self.assertEqual(v.headline, 'PLAYING')

    def test_a_new_application_instance_or_session_is_recognised_even_with_a_lower_sequence(self):
        self.link.establish(welcome(50, 'playing', 'i-a', 's-1'))
        v = self.link.establish(welcome(1, 'ready', 'i-b', 's-1'))
        self.assertEqual((v.headline, v.note), ('READY', 'new connection'))
        v = self.link.establish(welcome(1, 'ready', 'i-b', 's-2'))
        self.assertEqual(v.link, 'live')
        # the superseded streams can no longer speak, whatever their sequence numbers
        self.assertEqual(self.link.update(snap(99, 'playing', 'i-b', 's-1')).headline, 'READY')
        self.assertEqual(self.link.update(snap(99, 'playing', 'i-a', 's-1')).headline, 'READY')

    def test_unsupported_versions_are_incompatible_and_malformed_ones_invalid_never_the_same(self):
        v = self.link.update(dict(snap(1), version=2))
        self.assertEqual(v.link, 'incompatible')
        link = SnapshotLink(clock=self.clock)
        for bad in (None, 'x', [], {}, dict(snap(1), seq=0), dict(snap(1), seq='1'), dict(snap(1), appliance=[]),
                    dict(snap(1), type='response'), dict(snap(1), protocol='cue.status'), dict(snap(1), version='1'),
                    dict(snap(1), extra={'a': {'b': {'c': {'d': {'e': {'f': {'g': 1}}}}}}}), dict(snap(1), seq=float('nan'))):
            self.assertEqual(link.update(bad).link, 'invalid', repr(bad)[:50])

    def test_garbage_after_a_good_snapshot_does_not_revive_or_destroy_it(self):
        self.link.establish(welcome(3, 'ready'))
        self.clock.t += 3
        self.assertEqual(self.link.update('garbage').link, 'stale')
        self.assertEqual(self.link.update(dict(snap(4), version=9)).link, 'stale')
        self.assertEqual(self.link.update(snap(3)).link, 'stale')

    def test_a_lost_connection_is_link_lost_not_the_last_state(self):
        self.link.establish(welcome(1, 'playing'))
        v = self.link.lost()
        self.assertEqual((v.link, v.headline), ('lost', 'LINK LOST'))
        self.assertEqual(self.link.view().headline, 'LINK LOST')
        self.assertEqual(SnapshotLink(clock=self.clock).lost().headline, 'LINK LOST')
        self.assertEqual(self.link.update(snap(2, 'ready')).headline, 'LINK LOST')   # a snapshot cannot end the loss
        self.assertEqual(self.link.establish(welcome(1, 'ready', 'i-a', 's-2')).headline, 'READY')   # a new connection does


class SnapshotContentTests(unittest.TestCase):
    def test_the_v1_status_contract_is_unchanged_and_does_not_accept_controller_messages(self):
        self.assertEqual((presentation.SCHEMA, presentation.SUPPORTED_SCHEMA_VERSIONS), ('cue.status', (1,)))
        core, *_ = make_core()
        c = SimulatedController(core)
        c.connect()
        payload, err, kind = presentation.decode(json.dumps(thaw(c.snapshot)).encode())
        self.assertIsNone(payload)
        self.assertNotEqual(PROTOCOL, presentation.SCHEMA)

    def test_the_snapshot_carries_state_revisions_epoch_ordering_and_explicit_absence(self):
        core, app, player = make_core()
        c = SimulatedController(core)
        w = c.connect()
        s = w['snapshot']
        for k in ('protocol', 'version', 'type', 'instance', 'session', 'seq', 'mode', 'epoch', 'state_revision',
                  'config_revision', 'domain', 'appliance', 'safely_idle', 'activity', 'capabilities', 'operations', 'config'):
            self.assertIn(k, s)
        self.assertEqual((s['mode'], s['epoch'], s['session'], s['seq'], s['safely_idle']),
                         ('performance', 0, c.session, 1, True))
        self.assertEqual(core.snapshot(c.session)['seq'], 2)
        self.assertEqual(s['activity'], {'supported': False})
        json.dumps(s, allow_nan=False)

    def test_snapshot_operation_listing_never_names_an_operation_outside_the_allow_list(self):
        from cue.controller.operations import OPERATIONS
        core, *_ = make_core()
        c = SimulatedController(core)
        c.connect()
        ops = c.snapshot['operations']
        named = set(ops['admitted']) | {i for ids in ops['refused'].values() for i in ids}
        self.assertEqual(named, set(OPERATIONS))

    def test_foreground_background_pending_and_cancelling_are_distinct_fields(self):
        cr = SimulatedCreative()
        core, app, player = make_core(modes=(Mode.PERFORMANCE, Mode.CREATIVE), creative=cr)
        enter(app, Mode.CREATIVE)
        c = SimulatedController(core)
        c.connect()
        c.send('generation.queue', {'scope': 'cue'}, expect={'domain': cr.rev})
        c.send('generation.queue', {'scope': 'cue'}, expect={'domain': cr.rev})
        c.send('generation.queue', {'scope': 'cue', 'foreground': True}, expect={'domain': cr.rev})
        c.send('job.cancel', {'job_id': cr.background[0]})
        a = c.refresh() and c.snapshot['activity']
        self.assertEqual(set(a), {'supported', 'foreground', 'background', 'pending', 'cancelling'})
        self.assertEqual((a['foreground']['kind'], len(a['background']), len(a['pending']), len(a['cancelling'])),
                         ('offline_generation', 1, 1, 1))


class BackpressureTests(unittest.TestCase):
    def test_a_conflating_consumer_never_accumulates_a_backlog(self):
        core, app, player = make_core()
        sink = ConflatingSink()
        c = SimulatedController(core, sink=sink)
        c.connect()
        for _ in range(2000):
            core.pump()
        self.assertEqual(sink.offered, 2000)
        self.assertEqual(sink.latest['seq'], 2001)         # only the newest is held

    def test_a_bounded_queue_consumer_drops_the_oldest_and_counts_it(self):
        core, app, player = make_core()
        sink = BoundedQueueSink(4)
        c = SimulatedController(core, sink=sink)
        c.connect()
        for _ in range(100):
            core.pump()
        self.assertEqual((len(sink.queue), sink.dropped), (4, 96))   # the welcome snapshot is returned by connect, not offered through pump
        self.assertEqual([m['seq'] for m in sink.queue], [98, 99, 100, 101])

    def test_a_broken_consumer_cannot_disturb_the_appliance_or_other_consumers(self):
        core, app, player = make_core()
        bad = SimulatedController(core, sink=BrokenSink())
        bad.connect()
        good_sink = ConflatingSink()
        good = SimulatedController(core, label='sim-terminal', sink=good_sink)
        good.connect()
        before = (app.snapshot(), core.state_revision)
        for _ in range(50):
            self.assertEqual(core.pump(), 1)
        self.assertEqual(core.sink_errors, 50)
        self.assertEqual(good_sink.offered, 50)
        self.assertEqual((app.snapshot(), core.state_revision), before)     # delivery changes no state and no revision

    def test_a_stalled_consumer_never_blocks_the_physical_path_or_the_application_lock(self):
        core, app, player = make_core()
        inside, release = threading.Event(), threading.Event()

        class Stalled:
            def offer(self, message):
                inside.set()
                release.wait(5)
        c = SimulatedController(core, sink=Stalled())
        c.connect()
        t = threading.Thread(target=core.pump)
        t.start()
        self.assertTrue(inside.wait(5))
        foot = SimulatedFootController(app)
        self.assertTrue(foot.press('go').accepted)                           # GO is not delayed by the stalled sink
        self.assertIsNotNone(app.try_snapshot(timeout=1.0))
        app.on_playback_event('started', app.snapshot().session)
        self.assertTrue(foot.press('stop').accepted)
        self.assertEqual((len(player.plays), len(player.stops)), (1, 1))
        release.set()
        t.join(5)

    def test_a_disconnected_consumer_is_forgotten_by_the_publisher(self):
        core, app, player = make_core()
        sink = ConflatingSink()
        c = SimulatedController(core, sink=sink)
        c.connect()
        core.pump()
        c.disconnect()
        self.assertEqual(core.pump(), 0)
        self.assertEqual(sink.offered, 1)

    def test_the_end_to_end_consumer_sees_stale_when_publication_stops(self):
        clock = Clock()
        core, app, player = make_core()
        c = SimulatedController(core, clock=clock)
        c.connect()
        for _ in range(8):
            clock.t += HEARTBEAT_SECONDS
            c.take(core.snapshot(c.session))
            self.assertEqual(c.link.view().link, 'live')
        app.execute('go')
        clock.t += 2.5                                         # the publisher stalled; the appliance state moved on
        v = c.link.view()
        self.assertEqual((v.link, v.headline), ('stale', 'UNKNOWN'))
        self.assertEqual(app.snapshot().state, State.STARTING)  # and playback never noticed


if __name__ == '__main__':
    unittest.main()
