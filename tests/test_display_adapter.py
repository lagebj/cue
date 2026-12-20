"""The host-side display adapter against simulated USB (no hardware): selection, AOA negotiation, status handling,
delivery, failure and recovery, shutdown and isolation. A passing test here is never physical evidence."""
import json
import logging
import os
import tempfile
import threading
import time
import unittest

from cue import presentation as pr
from cue.display import adapter as ad
from cue.display import config as dcfg
from cue.display.config import ConfigError
from cue.display import protocol
from cue.display.aoa import (ACCESSORY_PIDS, GOOGLE_VID, IDENTITY, REQ_GET_PROTOCOL, REQ_SEND_STRING, REQ_START, UsbFailure)
from tests.displayrig import Clock, FakeBus, status

VID, PID = 0x1234, 0x5678


def cfg(**kw):
    base = dict(vendor_id=VID, product_id=PID, serial=None, usb_port='1-2', status_file='/unused', interval=0.1)
    base.update(kw)
    return dcfg.DisplayConfig(**base)


class Rig:
    """Adapter + bus + a status 'file' the test controls (reader returns what `self.raw` holds)."""
    def __init__(self, **kw):
        self.clock = Clock()
        self.bus = FakeBus(self.clock)
        self.raw = None
        self.reads = 0
        self.read_error = None
        self.adapter = ad.DisplayAdapter(cfg(**kw), self.bus, clock=self.clock, sleep=self.clock.sleep, reader=self._read)

    def _read(self, path):
        self.reads += 1
        if self.read_error:
            raise self.read_error
        return self.raw

    def display(self, port='1-2', serial='S1'):
        return self.bus.add(VID, PID, port, serial=serial)

    def publish(self, name='state_ready', seq=1, **kw):
        self.raw = status(name, seq=seq, mono=self.clock(), **kw)
        return self.raw

    def tick(self, dt=0.1, n=1):
        for _ in range(n):
            self.adapter.tick()
            self.clock.t += dt

    def frames(self, i=-1):
        return self.bus.endpoints[i].frames()

    def types(self, i=-1):
        return [(f[1], json.loads(f[2])['link'] if f[1] == protocol.T_NOTICE else json.loads(f[2])['seq']) for f in self.frames(i)]


class SnapshotConsistency(unittest.TestCase):
    """What is forwarded is the bytes of a snapshot the status link ACCEPTED, never another file with equal identifiers."""
    def sent_seqs(self, r, i=-1):
        return [json.loads(f[2])['seq'] for f in r.frames(i) if f[1] == protocol.T_STATUS]

    def test_a_duplicate_identifier_with_different_content_is_never_forwarded(self):
        r = Rig()
        r.display()
        first = r.publish(seq=5)
        r.tick()
        r.raw = status('state_playing', seq=5, mono=r.clock())        # same instance and seq, different content
        r.tick(n=3)
        statuses = [f[2] for f in r.frames() if f[1] == protocol.T_STATUS]
        self.assertEqual(statuses, [first], 'only the accepted bytes, once')

    def test_an_accepted_snapshot_that_was_not_transmitted_is_sent_after_connecting_if_still_fresh(self):
        r = Rig()
        accepted = r.publish(seq=7)
        r.tick(n=3)                                  # no display yet: the link accepts seq 7, nothing can be sent
        r.display()
        r.tick(0.1, 3)
        self.assertEqual([f[2] for f in r.frames() if f[1] == protocol.T_STATUS], [accepted])

    def test_an_accepted_snapshot_goes_stale_unsent_if_the_connection_comes_too_late(self):
        r = Rig()
        r.publish(seq=7)
        r.tick()
        r.clock.t += 3                               # not republished: older than the freshness window
        r.display()
        r.tick(0.1, 3)
        self.assertEqual(self.sent_seqs(r), [], 'a stale snapshot is never presented as live')
        self.assertIn('stale', [json.loads(f[2])['link'] for f in r.frames() if f[1] == protocol.T_NOTICE])

    def test_after_invalid_status_only_an_advancing_sequence_is_forwarded_again(self):
        r = Rig()
        r.display()
        r.publish(seq=10)
        r.tick()
        r.raw = b'{"broken'
        r.tick()
        replay = status(seq=10, mono=r.clock())      # the same sequence again after the invalid message
        r.raw = replay
        r.tick(n=2)
        self.assertEqual(self.sent_seqs(r), [10], 'a replay does not recover the link')
        r.publish(seq=11)
        r.tick()
        self.assertEqual(self.sent_seqs(r), [10, 11])

    def test_a_slow_usb_consumer_sees_only_current_snapshots_never_a_backlog(self):
        r = Rig()
        r.display()
        r.publish(seq=1)
        r.tick()
        r.bus.endpoints[-1].max_chunk = 7            # a very slow consumer: every write is partial
        for seq in range(2, 30):
            r.publish(seq=seq)
            r.tick()
        sent = self.sent_seqs(r)
        self.assertEqual(sent, sorted(set(sent)), 'strictly increasing, no duplicates, no replays')
        self.assertLessEqual(r.adapter.stats['status'], 29)
        r.bus.endpoints[-1].max_chunk = None
        r.publish(seq=30)
        r.tick()
        self.assertEqual(self.sent_seqs(r)[-1], 30)

    def test_reconnection_sends_the_accepted_snapshot_exactly_once(self):
        r = Rig()
        r.display()
        r.publish(seq=3)
        r.tick()
        r.bus.endpoints[0].fail = UsbFailure('gone')
        r.bus.unplug_port('1-2')
        r.publish(seq=4)
        r.tick()
        r.bus.add(GOOGLE_VID, ACCESSORY_PIDS[1], '1-2', serial=None, name='again')
        for seq in range(5, 12):                    # backoff before reconnecting; Cue keeps publishing
            r.publish(seq=seq)
            r.tick(0.25)
        self.assertEqual(len(r.bus.endpoints), 2)
        sent = self.sent_seqs(r, 1)
        self.assertEqual(sent, sorted(set(sent)), 'once each, in order')
        self.assertNotIn(3, sent, 'nothing replayed from the old link')
        self.assertEqual(sent[-1], 11)
        self.assertEqual(self.sent_seqs(r, 0), [3])


class SelectionAndNegotiation(unittest.TestCase):
    def test_negotiates_exactly_the_selected_device_with_the_documented_identity(self):
        r = Rig()
        keyboard = r.bus.add(0x046d, 0xc31c, '1-1')
        audio = r.bus.add(0x2708, 0x0002, '1-3')
        disp = r.display()
        r.publish()
        r.tick()
        self.assertEqual([n for n, req in r.bus.requests()], [disp.name] * 6)
        self.assertEqual([req for _, req in r.bus.requests()], [REQ_GET_PROTOCOL] + [REQ_SEND_STRING] * 4 + [REQ_START])
        strings = [d for _, req, d in r.bus.control_log if req == REQ_SEND_STRING]
        self.assertEqual(strings, [(i, t.encode() + b'\0') for i, t in IDENTITY.items()])
        self.assertEqual(IDENTITY, {0: 'Cue', 1: 'Cue Display', 2: 'Cue Appliance Status Display', 3: '1.0'})
        self.assertIsNotNone(r.adapter.endpoint)

    def test_only_configured_ids_and_accessory_ids_are_ever_looked_up(self):
        r = Rig()
        r.bus.add(0x046d, 0xc31c, '1-1')
        r.display()
        r.publish()
        r.tick(n=3)
        self.assertEqual(set(r.bus.find_log), {(VID, (PID,)), (GOOGLE_VID, ACCESSORY_PIDS)})

    def test_unrelated_devices_receive_nothing_even_when_the_display_is_absent(self):
        r = Rig()
        r.bus.add(0x046d, 0xc31c, '1-1')
        r.tick(n=5)
        self.assertEqual(r.bus.control_log, [])
        self.assertIsNone(r.adapter.endpoint)

    def test_a_matching_device_at_another_port_is_never_negotiated_with(self):
        r = Rig()
        other = r.display('1-4', 'S2')
        r.publish()
        r.tick(n=5)
        self.assertEqual(r.bus.control_log, [])
        self.assertIsNone(r.adapter.endpoint)
        mine = r.display('1-2', 'S1')
        r.tick(0.5, 4)
        self.assertEqual({n for n, _ in r.bus.requests()}, {mine.name})
        self.assertNotIn(other.name, {n for n, _ in r.bus.requests()})

    def test_the_serial_must_match_when_configured(self):
        r = Rig(serial='S2')
        r.display('1-2', 'S1')
        r.tick(n=5)
        self.assertEqual(r.bus.control_log, [])
        ok = Rig(serial='S1')
        ok.display('1-2', 'S1')
        ok.publish()
        ok.tick()
        self.assertIsNotNone(ok.adapter.endpoint)

    def test_a_replacement_device_at_the_port_with_another_serial_is_refused_in_both_modes(self):
        r = Rig(serial='S1')
        d = r.display('1-2', 'S1')
        r.publish()
        r.tick()
        self.assertIsNotNone(r.adapter.endpoint)
        r.bus.endpoints[0].fail = UsbFailure('gone')
        r.bus.unplug_port('1-2')
        r.publish(seq=2)
        r.tick()
        # another device, already in accessory mode, shows up at the same port: serial differs, never opened
        r.bus.add(GOOGLE_VID, ACCESSORY_PIDS[0], '1-2', serial='OTHER', name='replacement')
        r.tick(0.5, 20)
        self.assertEqual(len(r.bus.endpoints), 1)
        # a replacement in NORMAL mode with the wrong serial is not negotiated with either
        r2 = Rig(serial='S1')
        r2.display('1-2', 'WRONG')
        r2.tick(0.5, 10)
        self.assertEqual(r2.bus.control_log, [])

    def test_a_configured_serial_that_the_accessory_cannot_present_fails_closed_unless_we_negotiated_it(self):
        r = Rig(serial='S1')
        r.bus.add(GOOGLE_VID, ACCESSORY_PIDS[0], '1-2', serial=None, name='unknown accessory')
        r.publish()
        r.tick(0.5, 10)
        self.assertIsNone(r.adapter.endpoint)
        self.assertEqual(r.bus.endpoints, [])
        # the display we verified in normal mode re-enumerates without a readable serial: the port is the boundary
        r2 = Rig(serial='S1')
        r2.display('1-2', 'S1')
        r2.bus.reenumerate_serial = None
        r2.publish()
        r2.tick()
        self.assertIsNotNone(r2.adapter.endpoint)

    def test_without_a_serial_the_port_is_the_pairing_boundary_and_a_changed_serial_is_noticed(self):
        r = Rig()
        r.display('1-2', 'S1')
        r.publish()
        r.tick()
        self.assertIsNotNone(r.adapter.endpoint)
        ep = r.bus.endpoints[0]
        ep.fail = UsbFailure('timeout')              # the app stopped reading; the accessory device itself stays
        r.publish(seq=2)
        r.tick()
        self.assertIsNone(r.adapter.endpoint)
        for d in r.bus.devices:
            d._serial = 'SWAPPED'                    # somebody swapped the hardware without our noticing the removal
        r.tick(0.5, 20)
        self.assertEqual(len(r.bus.endpoints), 1, 'a different serial than the one seen when we opened it is refused')

    def test_replacement_after_removal_starts_over_with_the_normal_mode_checks(self):
        r = Rig(serial='S1')
        r.display('1-2', 'S1')
        r.publish()
        r.tick()
        r.bus.endpoints[0].fail = UsbFailure('gone')
        r.bus.unplug_port('1-2')
        r.publish(seq=2)
        r.tick(0.5, 3)
        wrong = r.bus.add(VID, PID, '1-2', serial='S9', name='wrong')
        r.tick(0.5, 10)
        self.assertEqual([n for n, _ in r.bus.requests() if n == wrong.name], [], 'wrong serial never negotiated')
        self.assertEqual(len(r.bus.endpoints), 1)

    def test_unreadable_serial_excludes_the_device(self):
        r = Rig(serial='S1')
        r.bus.add(VID, PID, '1-2', serial=None)
        r.tick(n=3)
        self.assertEqual(r.bus.control_log, [])

    def test_reenumeration_is_correlated_by_port_not_by_newest_google_device(self):
        r = Rig()
        r.bus.add(GOOGLE_VID, ACCESSORY_PIDS[0], '1-7', name='someone elses phone')   # unrelated accessory device
        r.display('1-2')
        r.publish()
        r.tick()
        ep = r.bus.endpoints
        self.assertEqual(len(ep), 1)
        self.assertTrue(all(n != 'someone elses phone' for n, _ in r.bus.requests()))

    def test_no_reenumeration_within_the_bound_fails_without_opening_anything(self):
        r = Rig()
        r.bus.reenumerate_after = None
        r.display()
        r.tick()
        self.assertIsNone(r.adapter.endpoint)
        self.assertEqual(r.bus.endpoints, [])
        self.assertGreaterEqual(r.clock() - 1000.0, ad.REENUMERATION_TIMEOUT)
        self.assertLess(r.clock() - 1000.0, ad.REENUMERATION_TIMEOUT + 1)

    def test_a_display_already_in_accessory_mode_at_the_configured_port_is_adopted_without_negotiation(self):
        r = Rig()
        r.bus.add(GOOGLE_VID, ACCESSORY_PIDS[1], '1-2', name='acc')
        r.publish()
        r.tick()
        self.assertIsNotNone(r.adapter.endpoint)
        self.assertEqual(r.bus.control_log, [], 'adoption sends no AOA request')

    def test_an_accessory_at_another_port_is_ignored_and_never_opened(self):
        r = Rig()
        other = r.bus.add(GOOGLE_VID, ACCESSORY_PIDS[0], '1-5', name='other')
        r.tick(n=5)
        self.assertIsNone(r.adapter.endpoint)
        self.assertEqual(r.bus.endpoints, [])
        self.assertEqual(r.bus.control_log, [])
        self.assertGreater(other.released, 0)

    def test_unsupported_aoa_protocol_is_a_failure_and_sends_no_strings(self):
        r = Rig()
        d = r.display()
        d.protocol = 0
        r.tick()
        self.assertEqual([req for _, req in r.bus.requests()], [REQ_GET_PROTOCOL])
        self.assertIsNone(r.adapter.endpoint)

    def test_permission_failure_is_reported_and_retried_with_bounded_delays(self):
        r = Rig()
        d = r.display()
        d.fail_control = UsbFailure('permission', 'denied')
        attempts = []
        for _ in range(60):
            before = len(r.bus.control_log)
            r.adapter.tick()
            if len(r.bus.control_log) > before:
                attempts.append(r.clock())
            r.clock.t += 0.5
        gaps = [b - a for a, b in zip(attempts, attempts[1:])]
        self.assertGreaterEqual(len(attempts), 5)
        self.assertTrue(all(g <= ad.RETRY_MAX + 0.5 for g in gaps), gaps)
        self.assertGreater(max(gaps), ad.RETRY_MIN * 2)
        self.assertIsNone(r.adapter.endpoint)

    def test_missing_usb_backend_is_not_retried_forever(self):
        class NoBackend(FakeBus):
            def find(self, vid, pids):
                raise UsbFailure('nobackend', 'libusb missing')
        clock = Clock()
        a = ad.DisplayAdapter(cfg(), NoBackend(clock), clock=clock, sleep=clock.sleep, reader=lambda p: None)
        with self.assertRaises(UsbFailure):
            a.tick()


class StatusDelivery(unittest.TestCase):
    def connected(self, **kw):
        r = Rig(**kw)
        r.display()
        r.publish(seq=1)
        r.tick()
        return r

    def test_valid_status_is_forwarded_byte_for_byte_with_original_identity(self):
        r = self.connected()
        sent = r.frames()[0]
        self.assertEqual(sent[1], protocol.T_STATUS)
        self.assertEqual(sent[2], r.raw)
        msg = json.loads(sent[2])
        self.assertEqual((msg['app']['instance'], msg['seq']), ('a' * 32, 1))

    def test_each_new_sequence_is_sent_once_and_duplicates_are_not(self):
        r = self.connected()
        r.tick(n=3)                      # same seq read three more times
        self.assertEqual(r.types(), [(1, 1)])
        r.publish(seq=2)
        r.tick(n=2)
        r.publish(seq=3)
        r.tick()
        self.assertEqual(r.types(), [(1, 1), (1, 2), (1, 3)])

    def test_a_lower_or_equal_sequence_of_the_same_instance_is_never_sent(self):
        r = self.connected()
        r.publish(seq=5)
        r.tick()
        r.publish(seq=4)
        r.tick()
        r.publish(seq=5)
        r.tick()
        self.assertEqual(r.types(), [(1, 1), (1, 5)])

    def test_a_new_application_instance_is_sent_even_with_a_lower_sequence(self):
        r = self.connected()
        r.publish(seq=50)
        r.tick()
        r.publish(seq=1, instance='b' * 32)
        r.tick()
        self.assertEqual(r.types(), [(1, 1), (1, 50), (1, 1)])
        self.assertEqual(json.loads(r.frames()[-1][2])['app']['instance'], 'b' * 32)

    def test_missing_file_is_a_waiting_notice_not_a_status(self):
        r = Rig()
        r.display()
        r.tick(n=2)
        self.assertEqual(r.types(), [(2, 'waiting')])

    def test_notices_repeat_once_a_second_not_every_cycle(self):
        r = Rig()
        r.display()
        r.tick(0.1, 35)
        self.assertEqual(len(r.frames()), 4)

    def test_stale_status_becomes_a_stale_notice_and_is_never_resent_as_fresh(self):
        r = self.connected()
        r.tick(0.5, 8)                   # the file does not advance: 4 s
        kinds = r.types()
        self.assertEqual(kinds[0], (1, 1))
        self.assertIn((2, 'stale'), kinds)
        self.assertEqual([k for k in kinds if k[0] == 1], [(1, 1)])
        self.assertTrue(json.loads(r.frames()[-1][2])['detail'].startswith('no fresh heartbeat'))

    def test_an_old_file_left_by_a_dead_cue_is_stale_on_first_sight(self):
        r = Rig()
        r.display()
        r.raw = status(seq=9, mono=r.clock() - 60)
        r.tick(n=2)
        self.assertEqual(r.types(), [(2, 'stale')])

    def test_recovery_after_stale_sends_the_new_state(self):
        r = self.connected()
        r.tick(0.5, 6)
        r.publish(seq=2)
        r.tick()
        self.assertEqual(r.types()[-1], (1, 2))

    def test_invalid_oversized_and_incompatible_status_are_notices_with_fixed_text(self):
        cases = {'invalid': b'{"schema": "cue.status", garbage', 'incompatible': None, 'oversized': b'{' + b' ' * 40000}
        r = self.connected()
        r.raw = cases['invalid']
        r.tick()
        r.raw = status(seq=2, schema_version=2, mono=r.clock())
        r.tick()
        r.raw = cases['oversized']
        r.tick()
        notices = [json.loads(f[2]) for f in r.frames() if f[1] == protocol.T_NOTICE]
        self.assertEqual([n['link'] for n in notices], ['invalid', 'incompatible', 'invalid'])
        self.assertIn('larger than', notices[2]['detail'])
        self.assertTrue(all('/' not in n['detail'] for n in notices))

    def test_replaying_an_old_message_after_garbage_does_not_revive_the_display(self):
        r = self.connected()
        r.publish(seq=7)
        r.tick()
        r.raw = b'garbage'
        r.tick()
        r.publish(seq=7)
        r.tick()
        r.publish(seq=3)
        r.tick()
        self.assertEqual([k for k in r.types() if k[0] == 1], [(1, 1), (1, 7)])

    def test_unreadable_status_file_is_an_invalid_notice_without_the_path(self):
        r = self.connected()
        r.read_error = PermissionError(13, 'Permission denied', '/run/cue/status.json')
        r.tick()
        last = json.loads(r.frames()[-1][2])
        self.assertEqual(last['link'], 'invalid')
        self.assertNotIn('/run', last['detail'])

    def test_the_shutting_down_message_is_forwarded_once_and_then_nothing_claims_ready(self):
        r = self.connected()
        r.publish('shutdown', seq=2)
        r.tick(0.5, 10)
        statuses = [json.loads(f[2]) for f in r.frames() if f[1] == protocol.T_STATUS]
        self.assertEqual([s['app']['lifecycle'] for s in statuses], ['operational', 'shutting_down'])
        self.assertEqual(len(statuses), 2)

    def test_status_is_read_anew_every_cycle(self):
        r = self.connected()
        n = r.reads
        r.tick(n=4)
        self.assertEqual(r.reads, n + 4)


class FailureAndRecovery(unittest.TestCase):
    def connected(self):
        r = Rig()
        r.display()
        r.publish(seq=1)
        r.tick()
        return r

    def test_partial_writes_are_continued_until_the_frame_is_complete(self):
        r = Rig()
        r.display()
        r.bus.reenumerate_after = 0
        r.publish(seq=1)
        r.adapter._connect()
        r.bus.endpoints[0].max_chunk = 7
        r.tick()
        self.assertEqual(r.types(), [(1, 1)])
        self.assertEqual(r.frames()[0][2], r.raw)

    def test_a_write_that_makes_no_progress_drops_the_link(self):
        r = self.connected()
        ep = r.bus.endpoints[0]
        ep.zero = True
        r.publish(seq=2)
        r.tick()
        self.assertIsNone(r.adapter.endpoint)
        self.assertTrue(ep.closed)

    def test_a_stalled_endpoint_is_dropped_within_the_write_deadline(self):
        r = self.connected()
        r.bus.endpoints[0].stall = 30
        r.publish(seq=2)
        t0 = r.clock()
        r.adapter.tick()
        self.assertLessEqual(r.clock() - t0, ad.WRITE_TIMEOUT + 0.01)
        self.assertIsNone(r.adapter.endpoint)
        self.assertTrue(r.bus.endpoints[0].closed)

    def test_a_stalled_partial_frame_is_never_continued_on_the_next_connection(self):
        r = self.connected()
        ep = r.bus.endpoints[0]
        ep.max_chunk = 5
        ep.stall = None
        orig = ep.write
        calls = []

        def write(data, t):
            calls.append(1)
            if len(calls) > 1:
                r.clock.t += 5
            return orig(data, t)
        ep.write = write
        r.publish(seq=2)
        r.tick()
        self.assertIsNone(r.adapter.endpoint)
        for seq in range(3, 20):                        # reconnect: a NEW endpoint starts with a whole frame
            r.publish(seq=seq)
            r.tick(0.5)
        new = r.bus.endpoints[-1]
        self.assertIsNot(new, ep)
        self.assertEqual(new.frames()[0][1], protocol.T_STATUS)
        self.assertEqual(json.loads(new.frames()[0][2])['app']['instance'], 'a' * 32)
        self.assertEqual(bytes(new.data)[:2], protocol.MAGIC)

    def test_unplug_then_replug_reconnects_and_sends_only_the_latest_state(self):
        r = self.connected()
        ep = r.bus.endpoints[0]
        ep.fail = UsbFailure('gone', 'unplugged')
        r.bus.unplug_port('1-2')
        for seq in range(2, 12):                       # Cue keeps publishing while the display is away
            r.publish(seq=seq)
            r.tick()
        self.assertIsNone(r.adapter.endpoint)
        disp = r.display('1-2')                        # replugged in normal mode (re-enumerated by the phone)
        r.tick(0.5, 30)
        new = r.bus.endpoints[-1]
        self.assertIsNot(new, ep)
        statuses = [f for f in new.frames() if f[1] == protocol.T_STATUS]
        self.assertEqual(len(statuses), 1, 'no history is replayed')
        self.assertEqual(json.loads(statuses[0][2])['seq'], 11)
        self.assertEqual(r.adapter.stats['connects'], 2)

    def test_the_status_sent_after_reconnect_is_checked_for_freshness_at_that_moment(self):
        r = self.connected()
        r.bus.endpoints[0].fail = UsbFailure('gone')
        r.bus.unplug_port('1-2')
        r.publish(seq=2)
        r.tick()
        r.display('1-2')
        r.bus.reenumerate_after = 6.0                  # the wait for re-enumeration outlasts the stale threshold
        r.tick(0.1, 30)
        new = r.bus.endpoints[-1]
        kinds = [(f[1]) for f in new.frames()]
        self.assertEqual(kinds[0], protocol.T_NOTICE)
        self.assertEqual(json.loads(new.frames()[0][2])['link'], 'stale')
        self.assertNotIn(protocol.T_STATUS, kinds)

    def test_retry_delay_is_bounded_and_resets_after_a_working_link(self):
        r = Rig()
        r.tick(0.1, 400)                               # nothing connected for 40 s
        self.assertLessEqual(r.adapter._retry, ad.RETRY_MAX)
        self.assertEqual(r.adapter._retry, ad.RETRY_MAX)
        r.display()
        r.publish(seq=1)
        r.tick(0.5, 40)
        self.assertEqual(r.adapter._retry, ad.RETRY_MIN)

    def test_logging_is_bounded_while_the_display_is_missing(self):
        r = Rig()
        with self.assertLogs('cue', level='DEBUG') as cm:
            logging.getLogger('cue').info('marker')
            r.tick(0.1, 3000)                          # five minutes
        self.assertLessEqual(len(cm.records), 15, [x.getMessage() for x in cm.records])

    def test_cue_state_changes_are_unaffected_by_the_display_state(self):
        r = Rig()                                      # no display at all: the adapter only reads the file
        r.publish(seq=1)
        before = r.raw
        r.tick(n=20)
        self.assertEqual(r.raw, before)

    def test_the_adapter_never_resets_or_unbinds(self):
        r = self.connected()
        self.assertEqual(r.bus.resets, 0)
        for cls in (type(r.bus), type(r.bus.devices[0] if r.bus.devices else r.bus.endpoints[0])):
            self.assertFalse(any(hasattr(cls, n) for n in ('reset', 'detach_kernel_driver')))


class RunLoop(unittest.TestCase):
    def test_clean_shutdown_releases_the_endpoint_and_stops_promptly(self):
        clock = Clock()
        bus = FakeBus(clock)
        bus.reenumerate_after = 0
        bus.add(VID, PID, '1-2')
        raw = status(mono=0)
        a = ad.DisplayAdapter(cfg(interval=0.05), bus, reader=lambda p: raw)   # real clock and sleep
        stop = threading.Event()
        t = threading.Thread(target=a.run, args=(stop,))
        t.start()
        deadline = time.monotonic() + 3
        while a.endpoint is None and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertIsNotNone(a.endpoint)
        ep = bus.endpoints[0]
        stop.set()
        t.join(2)
        self.assertFalse(t.is_alive())
        self.assertTrue(ep.closed)
        self.assertIsNone(a.endpoint)

    def test_an_unexpected_exception_does_not_kill_the_loop(self):
        clock = Clock()
        bus = FakeBus(clock)
        calls = []

        def reader(p):
            calls.append(1)
            if len(calls) < 3:
                raise RuntimeError('boom')
            return None
        a = ad.DisplayAdapter(cfg(interval=0.05), bus, reader=reader)
        stop = threading.Event()
        t = threading.Thread(target=a.run, args=(stop,))
        t.start()
        deadline = time.monotonic() + 3
        while len(calls) < 6 and time.monotonic() < deadline:
            time.sleep(0.01)
        stop.set()
        t.join(2)
        self.assertGreaterEqual(len(calls), 6)


class Shutdown(unittest.TestCase):
    def test_a_stop_request_ends_the_wait_for_reenumeration_at_once(self):
        clock = Clock()
        bus = FakeBus(clock)
        bus.reenumerate_after = None                     # the display never comes back
        bus.add(VID, PID, '1-2')
        a = ad.DisplayAdapter(cfg(interval=0.05), bus, reader=lambda p: None)     # real clock
        stop = threading.Event()
        t = threading.Thread(target=a.run, args=(stop,))
        t0 = time.monotonic()
        t.start()
        time.sleep(0.3)
        stop.set()
        t.join(3)
        self.assertFalse(t.is_alive())
        self.assertLess(time.monotonic() - t0, 3, 'a pending shutdown must not wait out the 8 s bound')
        self.assertLess(len(bus.find_log), 200, 'and must not spin')


class Cli(unittest.TestCase):
    def run_main(self, config_text, *args):
        import contextlib
        import io
        from unittest import mock
        from cue.display import __main__ as m
        clock = Clock()
        bus = FakeBus(clock)
        bus.reenumerate_after = 0                        # the real adapter clock is used by main(); no waiting
        bus.add(VID, PID, '1-2', serial='ABC')
        bus.add(0x046d, 0xc31c, '1-1')
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'display.yaml')
            with open(p, 'w') as f:
                f.write(config_text)
            out = io.StringIO()
            with mock.patch.object(m, 'PyUsbSystem', return_value=bus), contextlib.redirect_stdout(out):
                rc = m.main(['--config', p, *args])
        return rc, out.getvalue(), bus

    CONFIG = 'display:\n  vendor_id: "1234"\n  product_id: "5678"\n  usb_port: "1-2"\n'

    def test_list_shows_the_selection_and_sends_nothing(self):
        rc, out, bus = self.run_main(self.CONFIG, '--list')
        self.assertEqual(rc, 0)
        self.assertIn('1234:5678', out)
        self.assertIn('SELECTED', out)
        self.assertNotIn('046d', out)
        self.assertEqual(bus.control_log, [])

    def test_list_reports_a_display_at_the_wrong_port(self):
        from unittest import mock
        import contextlib
        import io
        from cue.display import __main__ as m
        clock = Clock()
        bus = FakeBus(clock)
        bus.add(VID, PID, '1-3')              # present, but not at the configured port 1-2
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'c.yaml')
            with open(p, 'w') as f:
                f.write(self.CONFIG)
            out = io.StringIO()
            with mock.patch.object(m, 'PyUsbSystem', return_value=bus), contextlib.redirect_stdout(out):
                m.main(['--config', p, '--list'])
        self.assertIn('not at the configured port 1-2', out.getvalue())
        self.assertEqual(bus.control_log, [])

    def test_check_negotiates_once_opens_the_link_and_closes_it(self):
        rc, out, bus = self.run_main(self.CONFIG, '--check')
        self.assertEqual(rc, 0)
        self.assertIn('accessory link opened', out)
        self.assertEqual(len(bus.requests()), 6)
        self.assertTrue(bus.endpoints[0].closed)

    def test_invalid_configuration_exits_2_without_touching_usb(self):
        rc, out, bus = self.run_main('display:\n  vendor_id: "XXXX"\n  product_id: "YYYY"\n', '--check')
        self.assertEqual(rc, 2)
        self.assertEqual(bus.control_log, [])


class StatusFileReader(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__('shutil').rmtree(self.d, ignore_errors=True))

    def test_absent_is_none(self):
        self.assertIsNone(ad.read_status_file(os.path.join(self.d, 'nope.json')))

    def test_reads_at_most_the_limit_plus_one(self):
        p = os.path.join(self.d, 's.json')
        with open(p, 'wb') as f:
            f.write(b'x' * 100000)
        self.assertEqual(len(ad.read_status_file(p)), pr.MAX_BYTES + 1)

    def test_symlink_and_directory_are_refused(self):
        real = os.path.join(self.d, 'real.json')
        with open(real, 'wb') as f:
            f.write(b'{}')
        link = os.path.join(self.d, 'link.json')
        os.symlink(real, link)
        with self.assertRaises(OSError):
            ad.read_status_file(link)
        os.mkdir(os.path.join(self.d, 'dir.json'))
        with self.assertRaises(OSError):
            ad.read_status_file(os.path.join(self.d, 'dir.json'))


class Configuration(unittest.TestCase):
    def test_minimal_and_full(self):
        c = dcfg.parse({'display': {'vendor_id': '0B05', 'product_id': '0x7781', 'usb_port': '1-4'}})
        self.assertEqual((c.vendor_id, c.product_id, c.usb_port, c.status_file, c.interval), (0x0b05, 0x7781, '1-4', '/run/cue/status.json', 0.1))
        c = dcfg.parse({'display': {'vendor_id': 'a', 'product_id': 'b', 'serial': 'X', 'usb_port': '1-4.2',
                                    'status_file': '/tmp/s.json', 'interval_seconds': 0.5}})
        self.assertEqual((c.serial, c.usb_port, c.interval), ('X', '1-4.2', 0.5))

    def test_invalid_values_are_all_reported(self):
        with self.assertRaises(ConfigError) as cm:
            dcfg.parse({'display': {'vendor_id': 1234, 'product_id': 'XXXX', 'usb_port': 'usb1', 'interval_seconds': 5,
                                    'status_file': 'relative', 'bogus': 1}})
        text = str(cm.exception)
        for needle in ('vendor_id', 'product_id', 'usb_port', 'interval_seconds', 'status_file', 'bogus'):
            self.assertIn(needle, text)

    def test_the_example_is_a_template_not_a_working_device(self):
        import yaml
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'examples', 'display.yaml')) as f:
            data = yaml.safe_load(f)
        with self.assertRaises(ConfigError):
            dcfg.parse(data)

    def test_no_display_section_is_an_error(self):
        with self.assertRaises(ConfigError):
            dcfg.parse({})


if __name__ == '__main__':
    unittest.main()
