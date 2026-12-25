"""Controller adapter behaviour with SIMULATED evdev devices (no hardware). Real mpv: test_hid_mpv.py."""
import errno
import os
import threading
import time
import unittest

from cue.app import CueApp
from cue.config import ControllerConfig, DeviceIdentity, Mapping
from cue.hid import (EV_KEY, EV_SYN, SYN_DROPPED, SYN_REPORT, Controller, DeviceInfo, EvdevHandle, EvdevSource,
                     PressTracker)
from cue.setlist import Cue, Discovery
from cue.state import State
from tests.helpers import FakePlayer, TempDirCase
from tests.hidrig import GO, MAPPING, NEXT, PID, PREV, STOP, VID, ControllerHarness, FakeSource, make_config, wait_for


def setlist(*names):
    return Discovery('/src', tuple(Cue(n, '/src/' + n, None, 1.0) for n in names), ())


class Base(ControllerHarness, unittest.TestCase):
    names = ('a.wav', 'b.wav', 'c.wav')

    def setUp(self):
        self.player = FakePlayer()
        self.app = CueApp(self.player)
        self.assertTrue(self.app.load_setlist(setlist(*self.names)))
        self.source = FakeSource()

    def settle(self, handle):
        """Wait until the adapter consumed everything queued on the handle."""
        self.assertTrue(wait_for(lambda: handle.q.empty()))
        n = handle.reads
        self.assertTrue(wait_for(lambda: handle.reads > n + 1))

    def commands_seen(self):
        return len(self.player.plays)


class PressTrackerTests(unittest.TestCase):
    def test_edges(self):
        t = PressTracker({1, 2})
        self.assertTrue(t.press(1, 1))
        self.assertFalse(t.press(1, 2))      # auto-repeat
        self.assertFalse(t.press(1, 1))      # duplicate press while held
        self.assertFalse(t.press(1, 0))      # release
        self.assertTrue(t.press(1, 1))       # new press after release
        self.assertFalse(t.press(9, 1))      # unmapped
        self.assertFalse(t.press(2, 5))      # nonsense value

    def test_held_at_sync_is_unarmed_until_release(self):
        t = PressTracker({1, 2})
        t.reset({1, 77})
        self.assertFalse(t.press(1, 1))
        self.assertFalse(t.press(1, 2))
        t.press(1, 0)
        self.assertTrue(t.press(1, 1))
        self.assertTrue(t.press(2, 1))       # a key not held at sync is armed


class DiscoveryTests(Base):
    def test_connected_at_startup_is_ready_and_never_plays(self):
        h = self.source.plug()
        self.start_controller(self.app, self.source)
        self.wait_state('ready')
        self.assertEqual(self.app.snapshot().controller.state, 'ready')
        self.assertTrue(h.grabbed)
        self.assertEqual((self.commands_seen(), self.app.snapshot().state), (0, State.READY))

    def test_inserted_after_startup(self):
        self.start_controller(self.app, self.source)
        self.wait_state('searching')
        self.assertEqual(self.app.snapshot().controller.state, 'searching')
        h = self.source.plug()
        self.wait_state('ready')
        h.tap(GO)
        self.assertTrue(wait_for(lambda: self.commands_seen() == 1))

    def test_removal_then_reconnect_on_a_different_event_path(self):
        h = self.source.plug('/dev/input/event3')
        self.start_controller(self.app, self.source)
        self.wait_state('ready')
        self.source.unplug('/dev/input/event3')
        self.wait_state('disconnected')
        self.assertTrue(h.closed and not h.grabbed)
        h2 = self.source.plug('/dev/input/event11')
        self.wait_state('ready')
        h2.tap(GO)
        self.assertTrue(wait_for(lambda: self.commands_seen() == 1))
        self.assertEqual(self.commands_seen(), 1)

    def test_wrong_vendor_or_product_is_never_opened(self):
        self.source.plug('/dev/input/event1', vendor=0x9999)
        self.source.plug('/dev/input/event2', product=0x9999, name='Some Keyboard')
        self.start_controller(self.app, self.source)
        self.wait_state('searching')
        self.assertTrue(wait_for(lambda: self.ctl._seen is False))
        self.assertEqual(self.source.opened, [])

    def test_unrelated_keyboard_and_mouse_alongside_are_ignored(self):
        kb = self.source.plug('/dev/input/event1', vendor=0x046d, product=0xc31c, name='Keyboard')
        pedal = self.source.plug('/dev/input/event2')
        self.start_controller(self.app, self.source)
        self.wait_state('ready')
        kb.tap(GO)
        kb.tap(NEXT)
        pedal.tap(NEXT)
        self.assertTrue(wait_for(lambda: self.app.snapshot().position == 2))
        self.settle(pedal)
        self.assertEqual(self.app.snapshot().position, 2)
        self.assertEqual(self.source.opened, ['/dev/input/event2'])
        self.assertEqual(self.commands_seen(), 0)

    def test_multiple_matching_devices_are_ambiguous_and_read_nothing(self):
        a = self.source.plug('/dev/input/event4')
        b = self.source.plug('/dev/input/event6')
        self.start_controller(self.app, self.source)
        self.wait_state('ambiguous')
        a.tap(GO)
        b.tap(GO)
        self.assertTrue(wait_for(lambda: a.closed and b.closed))
        self.assertFalse(a.grabbed or b.grabbed)
        self.assertEqual((a.reads, b.reads, self.commands_seen()), (0, 0, 0))
        self.assertIn('event4', self.ctl.status.detail)

    def test_name_and_serial_disambiguate(self):
        self.source.plug('/dev/input/event4', name='Pedal A', uniq='111')
        b = self.source.plug('/dev/input/event6', name='Pedal B', uniq='222')
        self.start_controller(self.app, self.source, device=DeviceIdentity(VID, PID, serial='222'))
        self.wait_state('ready')
        b.tap(GO)
        self.assertTrue(wait_for(lambda: self.commands_seen() == 1))
        self.assertEqual(self.source.opened, ['/dev/input/event6'])

    def test_composite_device_node_without_the_mapped_keys_is_not_used(self):
        other = self.source.plug('/dev/input/event7', keys=(115, 114))   # e.g. a consumer-control node
        pedal = self.source.plug('/dev/input/event8')
        self.start_controller(self.app, self.source)
        self.wait_state('ready')
        self.assertTrue(other.closed)
        pedal.tap(GO)
        self.assertTrue(wait_for(lambda: self.commands_seen() == 1))

    def test_only_unusable_node_reports_missing_keys(self):
        self.source.plug(keys=(115,))
        self.start_controller(self.app, self.source)
        # 'searching' is also the initial state published before discovery starts (detail None), so wait for the
        # discovery outcome itself: the published snapshot carrying the diagnostic
        self.assertTrue(wait_for(lambda: 'lacks the mapped keys' in (self.app.snapshot().controller.detail or '')),
                        self.ctl.status)
        self.assertEqual(self.app.snapshot().controller.state, 'searching')
        self.assertIn('lacks the mapped keys', self.ctl.status.detail)

    def test_missing_keys_diagnostic_is_independent_of_discovery_delay(self):
        """Discovery deliberately slow: the initial 'searching' status (no detail) is visible for a while first."""
        self.source.plug(keys=(115,))
        candidates = self.source.candidates

        def slow():
            time.sleep(0.3)
            return candidates()
        self.source.candidates = slow
        self.start_controller(self.app, self.source)
        self.assertIsNone(self.app.snapshot().controller.detail)       # the window the old wait_state('searching') fell into
        self.assertTrue(wait_for(lambda: 'lacks the mapped keys' in (self.app.snapshot().controller.detail or '')))
        self.assertEqual(self.app.snapshot().controller.state, 'searching')

    def test_permission_failure_is_visible_and_recovers(self):
        h = self.source.plug()
        self.source.deny.add(h.info.path)
        self.start_controller(self.app, self.source)
        self.wait_state('permission_denied')
        self.assertIn('udev', self.app.snapshot().controller.detail)
        self.source.deny.clear()
        self.wait_state('ready')

    def test_wait_state_is_independent_of_the_publication_delay(self):
        """Regression for the PR 19/20 intermittent failure: the controller updates its own status first and
        publishes to the application afterwards. Delaying that publication must not let the permission-denied
        assertions see a stale snapshot."""
        publish = self.app.set_controller_status
        delayed = []

        def slow_publish(status):
            if status.state == 'permission_denied':
                delayed.append(status)
                time.sleep(0.3)              # the window between "controller knows" and "app knows"
            publish(status)
        self.app.set_controller_status = slow_publish
        h = self.source.plug()
        self.source.deny.add(h.info.path)
        self.start_controller(self.app, self.source)
        self.wait_state('permission_denied')
        self.assertTrue(delayed)
        self.assertEqual(self.app.snapshot().controller.state, 'permission_denied')
        self.assertIn('udev', self.app.snapshot().controller.detail)
        self.source.deny.clear()
        self.wait_state('ready')

    def test_discovery_failure_is_reported_and_retried(self):
        self.source.fail_candidates = OSError('sysfs unavailable')
        self.start_controller(self.app, self.source)
        self.wait_state('error')
        self.source.fail_candidates = None
        h = self.source.plug()
        self.wait_state('ready')

    def test_grab_failure_does_not_accept_input_and_retries(self):
        h = self.source.plug()
        h.grab_error = OSError(errno.EBUSY, 'Device or resource busy')
        self.start_controller(self.app, self.source)
        self.wait_state('grab_failed')
        h.tap(GO)
        self.assertEqual(self.commands_seen(), 0)
        h.grab_error = None
        self.wait_state('ready')

    def test_non_exclusive_diagnostic_mode_does_not_grab(self):
        h = self.source.plug()
        self.start_controller(self.app, self.source, exclusive=False)
        self.wait_state('ready')
        self.assertFalse(h.grabbed)


class InputTests(Base):
    def setUp(self):
        super().setUp()
        self.h = self.source.plug()
        self.start_controller(self.app, self.source)
        self.wait_state('ready')

    def idle(self):
        self.settle(self.h)

    def test_press_commands_exactly_once_and_release_repeat_duplicates_do_not(self):
        h = self.h
        h.key(GO, 1)
        h.key(GO, 2)
        h.key(GO, 2)
        h.key(GO, 1)      # duplicate press without release
        self.assertTrue(wait_for(lambda: self.commands_seen() == 1))
        h.key(GO, 0)
        self.idle()
        self.assertEqual(self.commands_seen(), 1)

    def test_release_then_new_press_commands_again(self):
        self.h.tap(NEXT)
        self.h.tap(NEXT)
        self.assertTrue(wait_for(lambda: self.app.snapshot().position == 3))

    def test_unmapped_and_unsupported_events_do_nothing(self):
        self.h.tap(57)                       # KEY_SPACE: exposed by the device but not mapped
        self.h.raw(2, 0, 5)                  # EV_REL
        self.h.raw(3, 0, 100)                # EV_ABS
        self.h.raw(4, 4, 30)                 # EV_MSC scan code
        self.idle()
        self.assertEqual((self.commands_seen(), self.app.snapshot().position), (0, 1))

    def test_four_buttons_map_to_existing_commands(self):
        h = self.h
        h.tap(NEXT)
        self.assertTrue(wait_for(lambda: self.app.snapshot().position == 2))
        h.tap(PREV)
        self.assertTrue(wait_for(lambda: self.app.snapshot().position == 1))
        h.tap(GO)
        self.assertTrue(wait_for(lambda: self.app.snapshot().state == State.STARTING))
        h.tap(STOP)
        self.assertTrue(wait_for(lambda: self.player.stops))
        c = self.app.snapshot().controller
        self.assertEqual((c.last_command, c.last_accepted), ('STOP', True))

    def test_ignored_command_is_reported_not_forced(self):
        self.h.tap(STOP)                     # nothing playing: the engine ignores it
        self.assertTrue(wait_for(lambda: self.app.snapshot().controller.last_command == 'STOP'))
        self.assertFalse(self.app.snapshot().controller.last_accepted)

    def test_syn_dropped_suppresses_input_until_resync_and_never_commands(self):
        h = self.h
        h.raw(EV_SYN, SYN_DROPPED, 0)
        self.wait_state('sync_lost')
        h.key(NEXT, 1)                        # lost-sync events are discarded
        h.key(NEXT, 0)
        h.key(GO, 1)                          # GO stays physically held across the resync
        h.raw(EV_SYN, SYN_REPORT, 0)
        self.wait_state('ready')
        h.key(GO, 2)
        h.key(GO, 1)
        self.idle()
        self.assertEqual((self.commands_seen(), self.app.snapshot().position), (0, 1))
        h.key(GO, 0)
        h.tap(NEXT)                           # input works again
        self.assertTrue(wait_for(lambda: self.app.snapshot().position == 2))
        self.assertEqual(self.commands_seen(), 0)


class HeldButtonTests(Base):
    def test_button_held_at_startup_does_not_command_until_released_and_pressed_again(self):
        h = self.source.plug()
        h.held.add(GO)
        self.start_controller(self.app, self.source)
        self.wait_state('ready')
        h.key(GO, 2)
        h.key(GO, 1)                          # stray duplicate while still held
        self.settle(h)
        self.assertEqual(self.commands_seen(), 0)
        h.key(GO, 0)
        h.tap(GO)
        self.assertTrue(wait_for(lambda: self.commands_seen() == 1))

    def test_button_held_during_reconnect_does_not_command(self):
        h = self.source.plug('/dev/input/event3')
        self.start_controller(self.app, self.source)
        self.wait_state('ready')
        self.source.unplug('/dev/input/event3')
        self.wait_state('disconnected')
        h2 = self.source.plug('/dev/input/event4')
        h2.held.add(NEXT)
        self.wait_state('ready')
        h2.key(NEXT, 2)
        self.settle(h2)
        self.assertEqual(self.app.snapshot().position, 1)
        h2.key(NEXT, 0)
        h2.tap(NEXT)
        self.assertTrue(wait_for(lambda: self.app.snapshot().position == 2))

    def test_events_queued_before_the_session_attaches_are_discarded_not_replayed(self):
        h = self.source.plug()
        h.tap(GO)                             # buffered by the device before Cue attaches
        h.tap(NEXT)
        self.start_controller(self.app, self.source)
        self.wait_state('ready')
        self.settle(h)
        self.assertEqual((self.commands_seen(), self.app.snapshot().position), (0, 1))

    def test_press_arriving_before_snapshot_but_still_held_does_not_double_fire(self):
        h = self.source.plug()
        h.held.add(GO)
        h.q.put((EV_KEY, GO, 1))              # same press, queued and also visible in the kernel key state
        self.start_controller(self.app, self.source)
        self.wait_state('ready')
        self.settle(h)
        self.assertEqual(self.commands_seen(), 0)


class PlaybackSafetyTests(Base):
    def setUp(self):
        super().setUp()
        self.h = self.source.plug('/dev/input/event3')
        self.start_controller(self.app, self.source)
        self.wait_state('ready')

    def start_playing(self):
        self.h.tap(GO)
        self.assertTrue(wait_for(lambda: self.commands_seen() == 1))
        self.app.on_playback_event('started', self.app.snapshot().session)
        self.assertEqual(self.app.snapshot().state, State.PLAYING)

    def test_repeated_go_never_creates_concurrent_playback(self):
        self.start_playing()
        for _ in range(5):
            self.h.tap(GO)
        self.settle(self.h)
        self.assertEqual(self.commands_seen(), 1)

    def test_navigation_ignored_while_playing(self):
        self.start_playing()
        self.h.tap(NEXT)
        self.h.tap(PREV)
        self.settle(self.h)
        self.assertEqual((self.app.snapshot().position, self.app.snapshot().state), (1, State.PLAYING))

    def test_disconnect_during_playback_does_not_interrupt_it(self):
        self.start_playing()
        self.source.unplug('/dev/input/event3')
        self.wait_state('disconnected')
        s = self.app.snapshot()
        self.assertEqual((s.state, self.player.stops), (State.PLAYING, []))
        self.assertEqual(s.controller.state, 'disconnected')
        # the terminal path still works and playback ends naturally, arming (not playing) the next cue
        self.app.on_playback_event('ended', s.session)
        self.assertEqual((self.app.snapshot().state, self.app.snapshot().position), (State.READY, 2))
        self.assertEqual(self.commands_seen(), 1)

    def test_reconnect_after_disconnect_never_starts_playback_and_works_afterwards(self):
        self.start_playing()
        self.source.unplug('/dev/input/event3')
        self.wait_state('disconnected')
        h2 = self.source.plug('/dev/input/event6')
        self.wait_state('ready')
        self.settle(h2)
        self.assertEqual(self.commands_seen(), 1)
        h2.tap(STOP)
        self.assertTrue(wait_for(lambda: self.player.stops))

    def test_playback_failure_does_not_advance_and_hid_cannot_retry_implicitly(self):
        self.player.fail_play = RuntimeError('no audio device')
        self.h.tap(GO)
        self.assertTrue(wait_for(lambda: self.app.snapshot().state == State.ERROR))
        self.h.tap(GO)                        # GO is ignored in ERROR (existing rule)
        self.settle(self.h)
        s = self.app.snapshot()
        self.assertEqual((s.state, s.position), (State.ERROR, 1))

    def test_terminal_and_hid_commands_share_state_and_stay_serialised(self):
        results = []
        def terminal():
            for _ in range(50):
                results.append(self.app.execute('go').accepted)
        t = threading.Thread(target=terminal)
        t.start()
        for _ in range(50):
            self.h.tap(GO)
        t.join()
        self.settle(self.h)
        self.assertEqual(self.commands_seen(), 1)             # exactly one GO won, whoever sent it
        self.assertLessEqual(sum(results), 1)


class LifecycleTests(Base):
    def test_start_does_not_block_without_a_controller_and_terminal_still_works(self):
        self.start_controller(self.app, self.source)
        self.wait_state('searching')
        self.assertTrue(self.app.execute('next').accepted)

    def test_shutdown_while_waiting_for_input_releases_handle_and_grab(self):
        h = self.source.plug()
        self.start_controller(self.app, self.source)
        self.wait_state('ready')
        self.assertTrue(h.grabbed)
        self.ctl.stop()
        self.assertFalse(self.ctl._thread.is_alive())
        self.assertTrue(h.closed and not h.grabbed)

    def test_shutdown_during_discovery(self):
        self.start_controller(self.app, self.source)
        self.ctl.stop()
        self.assertFalse(self.ctl._thread.is_alive())

    def test_shutdown_stops_commands(self):
        h = self.source.plug()
        self.start_controller(self.app, self.source)
        self.wait_state('ready')
        self.ctl.stop()
        h.tap(GO)
        self.assertEqual(self.commands_seen(), 0)

    def test_worker_failure_is_contained_and_retried(self):
        h = self.source.plug()
        boom = [True]
        orig = h.held_keys

        def flaky():
            if boom[0]:
                boom[0] = False
                raise RuntimeError('unexpected')
            return orig()
        h.held_keys = flaky
        self.start_controller(self.app, self.source)
        self.wait_state('error')
        self.assertEqual(self.app.snapshot().controller.state, 'error')
        self.wait_state('ready')              # the worker survived, released the handle and reconnected
        self.assertGreaterEqual(len(self.source.handles), 2)

    def test_exception_from_the_app_is_contained(self):
        h = self.source.plug()
        self.start_controller(self.app, self.source)
        self.wait_state('ready')
        real = self.app.execute
        calls = []

        def broken(cmd):
            calls.append(cmd)
            raise RuntimeError('boom')
        self.app.execute = broken
        h.tap(GO)
        self.assertTrue(wait_for(lambda: calls))
        self.app.execute = real
        h.tap(NEXT)
        self.assertTrue(wait_for(lambda: self.app.snapshot().position == 2))

    def test_repeated_connect_disconnect_cycles_leak_no_threads_or_handles(self):
        before = threading.active_count()
        self.start_controller(self.app, self.source)
        for i in range(15):
            self.source.plug(f'/dev/input/event{i}')
            self.wait_state('ready')
            self.source.unplug(f'/dev/input/event{i}')
            self.wait_state('disconnected')
        self.assertEqual(threading.active_count(), before + 1)
        self.assertTrue(all(h.closed and not h.grabbed for h in self.source.handles))
        self.assertEqual(len(self.source.handles), 15)
        self.assertEqual(self.commands_seen(), 0)

    def test_status_changes_reach_terminal_listener_independently_of_playback(self):
        seen = []
        self.app.subscribe(lambda s: seen.append((s.state, s.controller and s.controller.state)))
        self.start_controller(self.app, self.source)
        self.source.plug()
        self.wait_state('ready')
        states = {c for _, c in seen}
        self.assertTrue({'searching', 'connected', 'ready'} <= states)
        self.assertEqual({s for s, _ in seen}, {State.READY})


class RealEvdevHandleTests(TempDirCase):
    """EvdevHandle/EvdevSource against fake sysfs and a pipe-backed stand-in for evdev.InputDevice."""

    class Ev:
        def __init__(self, t, c, v):
            self.type, self.code, self.value = t, c, v

    class Dev:
        def __init__(self):
            self.r, self.w = os.pipe()
            os.set_blocking(self.r, False)
            self.fd = self.r
            self.pending, self.grabbed, self.closed = [], False, False
            self.removed = False

        def put(self, *evs):
            self.pending += evs
            os.write(self.w, b'x')

        def read(self):
            if self.removed:
                raise OSError(errno.ENODEV, 'No such device')
            os.read(self.r, 100)
            out, self.pending = self.pending, []
            return iter(out)

        def capabilities(self):
            return {EV_KEY: [GO, STOP], 0: [0, 1]}

        def active_keys(self):
            return [GO]

        def grab(self):
            self.grabbed = True

        def ungrab(self):
            self.grabbed = False

        def close(self):
            self.closed = True
            os.close(self.r)
            os.close(self.w)

    def make_tree(self):
        sysroot = os.path.join(self.tmp, 'sys')
        for ev, (name, vid, pid, uniq) in {'event3': ('Test Pedal', '1234', '5678', 'S1'),
                                           'event4': ('Keyboard', '046d', 'c31c', ''),
                                           'mouse0': ('Mouse', '1', '2', '')}.items():
            base = os.path.join(sysroot, ev, 'device')
            os.makedirs(os.path.join(base, 'id'))
            for rel, val in (('name', name), ('id/vendor', vid), ('id/product', pid), ('uniq', uniq),
                             ('phys', 'usb-x/input0')):
                with open(os.path.join(base, rel), 'w') as f:
                    f.write(val + '\n')
        return sysroot

    def test_sysfs_listing_reads_identity_without_opening_anything(self):
        opened = []
        src = EvdevSource(self.make_tree(), '/dev/input', factory=opened.append)
        found = {d.path: d for d in src.candidates()}
        self.assertEqual(set(found), {'/dev/input/event3', '/dev/input/event4'})
        d = found['/dev/input/event3']
        self.assertEqual((d.vendor, d.product, d.name, d.uniq), (0x1234, 0x5678, 'Test Pedal', 'S1'))
        self.assertEqual(opened, [])
        self.assertEqual(EvdevSource('/nonexistent').candidates(), [])

    def test_handle_reads_events_syncs_state_and_closes_cleanly(self):
        dev = self.Dev()
        h = EvdevHandle(dev, DeviceInfo('/dev/input/event3', 'x', 1, 2))
        self.assertEqual(h.key_codes(), {GO, STOP})
        self.assertEqual(h.held_keys(), {GO})
        self.assertEqual(h.read(0), [])
        dev.put(self.Ev(EV_KEY, GO, 1), self.Ev(EV_SYN, 0, 0))
        self.assertEqual(h.read(1), [(EV_KEY, GO, 1), (EV_SYN, 0, 0)])
        dev.put(self.Ev(EV_KEY, GO, 0))
        h.drain()
        self.assertEqual(h.read(0), [])
        h.grab()
        self.assertTrue(dev.grabbed)
        h.close()
        self.assertTrue(dev.closed and not dev.grabbed)

    def test_removal_is_reported_as_device_gone(self):
        from cue.hid import DeviceGone
        dev = self.Dev()
        h = EvdevHandle(dev, DeviceInfo('/dev/input/event3', 'x', 1, 2))
        dev.removed = True
        os.write(dev.w, b'x')
        with self.assertRaises(DeviceGone):
            h.read(1)
        h.close()

    def test_full_adapter_over_real_handle_and_fd_balance(self):
        devs = []

        def factory(path):
            d = self.Dev()
            devs.append(d)
            return d
        app = CueApp(FakePlayer())
        app.load_setlist(setlist('a.wav', 'b.wav'))
        ctl = Controller(app, make_config(mappings=(Mapping(GO, 'go', 'KEY_A'),)),
                         EvdevSource(self.make_tree(), '/dev/input', factory=factory))
        ctl.start()
        try:
            self.assertTrue(wait_for(lambda: ctl.status.state == 'ready'))
            # GO is reported held by active_keys(): unarmed until released
            devs[0].put(self.Ev(EV_KEY, GO, 1))
            self.assertTrue(wait_for(lambda: not devs[0].pending))
            self.assertEqual(app.snapshot().state, State.READY)
            devs[0].put(self.Ev(EV_KEY, GO, 0), self.Ev(EV_KEY, GO, 1))
            self.assertTrue(wait_for(lambda: app.snapshot().state == State.STARTING))
        finally:
            ctl.stop()
        self.assertTrue(all(d.closed for d in devs))
        self.assertEqual(len(devs), 1)


class ControllerConfigObjectTests(unittest.TestCase):
    def test_describe_never_exposes_serial(self):
        self.assertNotIn('S123', DeviceIdentity(1, 2, 'n', 'S123').describe())


class FakeClock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class GestureTrackerTests(unittest.TestCase):
    def make(self, threshold=1.5):
        self.clock = FakeClock()
        return PressTracker({1, 2}, {1}, threshold, self.clock)

    def test_short_press_issues_one_short_on_release_not_on_press(self):
        t = self.make()
        self.assertIsNone(t.press(1, 1))
        self.clock.t += 0.2
        self.assertEqual(t.press(1, 0), 'short')
        self.assertIsNone(t.press(1, 0))

    def test_threshold_boundary_is_inclusive(self):
        t = self.make()
        t.press(1, 1)
        self.clock.t += 1.4999
        self.assertEqual((t.due(), t.press(1, 0)), ([], 'short'))
        t.press(1, 1)
        self.clock.t += 1.5
        self.assertEqual(t.due(), [1])
        self.assertEqual(t.due(), [])                       # exactly once
        self.assertIsNone(t.press(1, 0))                    # release after a long press commands nothing
        t.press(1, 1)
        self.clock.t += 1.5
        self.assertEqual(t.press(1, 0), 'long')             # threshold reached but the timer has not run yet

    def test_repeats_and_duplicates_do_nothing_during_a_gesture(self):
        t = self.make()
        t.press(1, 1)
        for _ in range(5):
            self.assertIsNone(t.press(1, 2))
            self.assertIsNone(t.press(1, 1))
        self.clock.t += 2
        self.assertEqual(t.due(), [1])
        self.assertIsNone(t.press(1, 2))
        self.assertIsNone(t.press(1, 0))

    def test_held_at_sync_never_starts_a_gesture_and_cancel_clears_one(self):
        t = self.make()
        t.reset({1})
        self.clock.t += 5
        self.assertEqual((t.due(), t.press(1, 2), t.press(1, 0)), ([], None, None))
        t.press(1, 1)
        t.reset(set())                                      # resync mid-gesture cancels it
        self.clock.t += 5
        self.assertEqual((t.due(), t.press(1, 0)), ([], None))
        t.press(1, 1)
        t.clear()
        self.assertEqual(t.timeout(0.25), 0.25)

    def test_timeout_shrinks_to_the_deadline_and_other_buttons_stay_immediate(self):
        t = self.make()
        self.assertEqual(t.press(2, 1), 'press')
        t.press(1, 1)
        self.clock.t += 1.4
        self.assertAlmostEqual(t.timeout(0.25), 0.1, places=3)


class GestureControllerTests(Base):
    names = ('a.wav', 'b.wav', 'c.wav', 'd.wav')
    LONG = 0.25

    def setUp(self):
        super().setUp()
        self.app.engine.index = 0
        self.maps = (Mapping(GO, 'go', 'KEY_A'), Mapping(STOP, 'stop', 'KEY_B'), Mapping(NEXT, 'next', 'KEY_D'),
                     Mapping(PREV, 'previous', 'KEY_C', 'reset'))
        self.h = self.source.plug('/dev/input/event3')

    def start(self):
        self.start_controller(self.app, self.source, mappings=self.maps, long_press=self.LONG)
        self.wait_state('ready')

    def pos(self):
        return self.app.snapshot().position

    def go_to(self, n):
        for _ in range(n - 1):
            self.assertTrue(self.app.execute('next').accepted)

    def test_short_press_is_exactly_one_previous_on_release(self):
        self.start()
        self.go_to(3)
        self.h.key(PREV, 1)
        self.h.key(PREV, 2)
        self.settle(self.h)
        self.assertEqual(self.pos(), 3)                     # nothing yet: the gesture is undecided
        self.h.key(PREV, 0)
        self.assertTrue(wait_for(lambda: self.pos() == 2))
        self.settle(self.h)
        self.assertEqual(self.pos(), 2)

    def test_long_press_issues_exactly_one_reset_at_the_threshold_and_release_is_silent(self):
        self.start()
        self.go_to(4)
        self.h.key(PREV, 1)
        self.assertTrue(wait_for(lambda: self.pos() == 1))  # RESET fires while the button is still held
        for _ in range(5):
            self.h.key(PREV, 2)                             # auto-repeat adds nothing
        time.sleep(self.LONG * 2)
        self.h.key(PREV, 0)
        self.settle(self.h)
        self.assertEqual(self.pos(), 1)                     # release did not issue PREVIOUS (or anything)
        self.assertEqual(self.app.snapshot().controller.last_command, 'RESET')
        self.h.tap(NEXT)
        self.assertTrue(wait_for(lambda: self.pos() == 2))

    def test_reset_by_long_press_is_ignored_while_playing_and_never_starts_playback(self):
        self.start()
        self.go_to(2)
        self.h.tap(GO)
        self.assertTrue(wait_for(lambda: self.commands_seen() == 1))
        self.app.on_playback_event('started', self.app.snapshot().session)
        self.h.key(PREV, 1)
        time.sleep(self.LONG * 2)
        self.h.key(PREV, 0)
        self.settle(self.h)
        self.assertEqual((self.pos(), self.app.snapshot().state, self.commands_seen()), (2, State.PLAYING, 1))

    def test_disconnect_during_a_gesture_cancels_it(self):
        self.start()
        self.go_to(3)
        self.h.key(PREV, 1)
        self.source.unplug('/dev/input/event3')
        self.wait_state('disconnected')
        time.sleep(self.LONG * 2)
        self.assertEqual(self.pos(), 3)                     # the threshold passing while disconnected did nothing
        h2 = self.source.plug('/dev/input/event4')
        self.wait_state('ready')
        h2.key(PREV, 0)                                     # a stray release from the old gesture is harmless
        self.settle(h2)
        self.assertEqual(self.pos(), 3)

    def test_button_held_through_reconnect_or_startup_starts_no_gesture(self):
        self.h.held.add(PREV)
        self.start()
        self.go_to(3)
        time.sleep(self.LONG * 2)
        self.h.key(PREV, 2)
        self.h.key(PREV, 0)
        self.settle(self.h)
        self.assertEqual(self.pos(), 3)                     # held at startup: no RESET, no PREVIOUS
        self.source.unplug('/dev/input/event3')
        self.wait_state('disconnected')
        h2 = self.source.plug('/dev/input/event4')
        h2.held.add(PREV)
        self.wait_state('ready')
        h2.key(PREV, 1)                                     # duplicate press for a button already down
        time.sleep(self.LONG * 2)
        h2.key(PREV, 0)
        self.settle(h2)
        self.assertEqual(self.pos(), 3)
        h2.tap(PREV)                                        # a fresh press afterwards is a normal short press
        self.assertTrue(wait_for(lambda: self.pos() == 2))

    def test_syn_dropped_during_a_gesture_cancels_it(self):
        self.start()
        self.go_to(3)
        self.h.key(PREV, 1)
        self.h.raw(EV_SYN, SYN_DROPPED, 0)
        self.wait_state('sync_lost')
        self.h.raw(EV_SYN, SYN_REPORT, 0)
        self.wait_state('ready')
        time.sleep(self.LONG * 2)
        self.h.key(PREV, 0)
        self.settle(self.h)
        self.assertEqual(self.pos(), 3)

    def test_other_buttons_stay_immediate_and_gesture_free(self):
        self.start()
        self.h.key(NEXT, 1)
        self.assertTrue(wait_for(lambda: self.pos() == 2))  # NEXT acts on press, no waiting
        time.sleep(self.LONG * 2)
        self.h.key(NEXT, 0)
        self.settle(self.h)
        self.assertEqual(self.pos(), 2)


class RehearsalOverHidTests(Base):
    """A terminal-free rehearsal session with dedicated RESET (no gestures)."""
    names = ('1.wav', '2.wav', '3.wav', '4.wav')
    RESET_KEY = 99

    def setUp(self):
        super().setUp()
        self.h = self.source.plug(keys=(GO, STOP, PREV, NEXT, self.RESET_KEY))
        maps = MAPPING + (Mapping(self.RESET_KEY, 'reset', 'KEY_X'),)
        self.start_controller(self.app, self.source, mappings=maps)
        self.wait_state('ready')

    def tap_to(self, key, pos):
        self.h.tap(key)
        self.assertTrue(wait_for(lambda: self.app.snapshot().position == pos), self.app.snapshot())

    def finish(self):
        self.app.on_playback_event('ended', self.app.snapshot().session)

    def test_navigate_repeat_a_cue_and_a_sequence_and_reset(self):
        self.tap_to(NEXT, 2)
        self.tap_to(NEXT, 3)
        self.tap_to(PREV, 2)
        self.tap_to(PREV, 1)
        self.h.tap(PREV)                                    # boundary: no wrap
        self.settle(self.h)
        self.assertEqual(self.app.snapshot().position, 1)
        self.tap_to(NEXT, 2)
        for _ in range(2):                                  # repeat cue 2 twice
            self.h.tap(GO)
            self.assertTrue(wait_for(lambda: self.app.snapshot().state == State.STARTING))
            self.h.tap(STOP)
            self.assertTrue(wait_for(lambda: self.player.stops))
            self.app.on_playback_event('stopped', self.app.snapshot().session)
            self.assertTrue(wait_for(lambda: self.app.snapshot().state == State.READY))
            self.player.stops.clear()
            self.assertEqual(self.app.snapshot().position, 2)
        for song in range(2):                               # repeat the sequence 2..3 twice
            self.h.tap(GO)
            self.assertTrue(wait_for(lambda: self.app.snapshot().state == State.STARTING))
            self.app.on_playback_event('started', self.app.snapshot().session)
            self.finish()
            self.assertEqual(self.app.snapshot().position, 3)
            self.h.tap(GO)
            self.assertTrue(wait_for(lambda: self.app.snapshot().state == State.STARTING))
            self.app.on_playback_event('started', self.app.snapshot().session)
            self.finish()
            self.assertEqual(self.app.snapshot().position, 4)
            self.tap_to(PREV, 3)
            self.tap_to(PREV, 2)
        self.tap_to(self.RESET_KEY, 1)
        self.assertEqual(self.app.snapshot().state, State.READY)

    def test_complete_then_previous_replays_the_final_cue_and_reset_returns_to_start(self):
        self.app.execute('next'); self.app.execute('next'); self.app.execute('next')
        self.h.tap(GO)
        self.assertTrue(wait_for(lambda: self.app.snapshot().state == State.STARTING))
        self.app.on_playback_event('started', self.app.snapshot().session)
        self.finish()
        self.assertEqual(self.app.snapshot().state, State.COMPLETE)
        self.h.tap(GO)
        self.h.tap(NEXT)
        self.settle(self.h)
        self.assertEqual((self.app.snapshot().state, self.commands_seen()), (State.COMPLETE, 1))
        self.h.tap(PREV)
        self.assertTrue(wait_for(lambda: self.app.snapshot().state == State.READY))
        self.assertEqual((self.app.snapshot().position, self.commands_seen()), (4, 1))
        self.h.tap(GO)
        self.assertTrue(wait_for(lambda: self.commands_seen() == 2))
        self.app.on_playback_event('started', self.app.snapshot().session)
        self.finish()
        self.tap_to(self.RESET_KEY, 1)

    def test_navigation_buttons_cannot_interrupt_playback(self):
        self.h.tap(GO)
        self.assertTrue(wait_for(lambda: self.app.snapshot().state == State.STARTING))
        for k in (NEXT, PREV, self.RESET_KEY):
            self.h.tap(k)
        self.settle(self.h)
        s = self.app.snapshot()
        self.assertEqual((s.state, s.position, self.player.stops), (State.STARTING, 1, []))


if __name__ == '__main__':
    unittest.main()
