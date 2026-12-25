"""SIMULATED evdev devices and discovery for controller tests (no hardware, no /dev/input access)."""
import queue
import threading
import time

from cue.config import ControllerConfig, DeviceIdentity, Mapping
from cue.hid import EV_KEY, EV_SYN, SYN_DROPPED, SYN_REPORT, Controller, DeviceGone, DeviceInfo

VID, PID = 0x1234, 0x5678
GO, STOP, PREV, NEXT = 30, 48, 46, 32          # arbitrary KEY_A, KEY_B, KEY_C, KEY_D codes (not real pedal codes)
MAPPING = (Mapping(GO, "go", "KEY_A"), Mapping(STOP, "stop", "KEY_B"), Mapping(PREV, "previous", "KEY_C"),
           Mapping(NEXT, "next", "KEY_D"))


def wait_for(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.005)
    return False


class FakeHandle:
    def __init__(self, info, keys=(GO, STOP, PREV, NEXT, 57)):
        self.info, self.keys = info, set(keys)
        self.q = queue.Queue()
        self.held = set()
        self.gone = False
        self.grabbed = False
        self.closed = False
        self.grab_error = None
        self.reads = 0

    def key_codes(self):
        return set(self.keys)

    def grab(self):
        if self.grab_error:
            raise self.grab_error
        self.grabbed = True

    def ungrab(self):
        self.grabbed = False

    def held_keys(self):
        if self.gone:
            raise DeviceGone('gone')
        return set(self.held)

    def drain(self):
        while True:
            try:
                self.q.get_nowait()
            except queue.Empty:
                return

    def read(self, timeout):
        self.reads += 1
        if self.gone:
            raise DeviceGone('ENODEV')
        try:
            ev = self.q.get(timeout=min(timeout, 0.02))
        except queue.Empty:
            return []
        if ev is None:
            raise DeviceGone('ENODEV')
        return [ev]

    def close(self):
        self.ungrab()
        self.closed = True

    # -- test side --
    def key(self, code, value):
        if value == 1:
            self.held.add(code)
        elif value == 0:
            self.held.discard(code)
        self.q.put((EV_KEY, code, value))

    def tap(self, code):
        self.key(code, 1)
        self.key(code, 0)

    def raw(self, etype, code, value):
        self.q.put((etype, code, value))

    def unplug(self):
        self.gone = True
        self.q.put(None)


class FakeSource:
    """Plays the role of /sys/class/input + /dev/input. `plug()` adds a node, `unplug()` removes it."""

    def __init__(self):
        self.nodes = {}        # path -> (DeviceInfo, FakeHandle)
        self.opened = []       # every open() ever made (paths)
        self.deny = set()
        self.fail_candidates = None
        self.handles = []

    def plug(self, path='/dev/input/event5', vendor=VID, product=PID, name='Test Pedal', uniq='', keys=None):
        info = DeviceInfo(path, name, vendor, product, 'usb-test/input0', uniq)
        h = FakeHandle(info, **({} if keys is None else {'keys': keys}))
        self.nodes[path] = (info, h)
        return h

    def unplug(self, path):
        _, h = self.nodes.pop(path)
        h.unplug()

    def candidates(self):
        if self.fail_candidates:
            raise self.fail_candidates
        return [i for i, _ in self.nodes.values()]

    def open(self, info):
        self.opened.append(info.path)
        if info.path in self.deny:
            raise PermissionError(13, 'Permission denied')
        if info.path not in self.nodes:
            raise FileNotFoundError(2, 'gone')
        h = self.nodes[info.path][1]
        h.closed = False
        self.handles.append(h)
        return h


def make_config(**kw):
    kw.setdefault('device', DeviceIdentity(VID, PID))
    return ControllerConfig(True, mappings=kw.pop('mappings', MAPPING), reconnect_interval=kw.pop('interval', 0.02),
                            **kw)


class ControllerHarness:
    """Mixin for TestCases: self.app, self.source, self.player, self.ctl."""

    def start_controller(self, app, source, **kw):
        self.ctl = Controller(app, make_config(**kw), source)
        self.addCleanup(self.ctl.stop)
        self.ctl.start()
        return self.ctl

    def state(self):
        return self.ctl.status.state

    def wait_state(self, state, timeout=5.0):
        """Wait until the application snapshot shows controller state `state`.

        The controller updates its own status first and publishes it to the application afterwards
        (`Controller._set`), so `ctl.status` can lead `app.snapshot().controller`; the two are not updated
        atomically. Tests assert against the snapshot, so this waits for the published state. It does not make the
        state unique: a state such as 'searching' can also be the initial or a later status, so a test that needs a
        particular outcome (for example its detail) must wait for that condition itself.
        """
        def published():
            c = self.app.snapshot().controller
            return c is not None and c.state == state
        ok = wait_for(published, timeout)
        self.assertTrue(ok, f'controller state {self.ctl.status.state!r}, published '
                            f'{getattr(self.app.snapshot().controller, "state", None)!r} (wanted {state!r}): '
                            f'{self.ctl.status}')
