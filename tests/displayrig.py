"""Fakes for the display adapter tests: a manual clock, a USB bus with devices that re-enumerate on AOA START,
and an accessory endpoint whose behaviour (partial writes, stalls, unplug) the test controls. No real USB."""
import json
import os

from cue.display import protocol
from cue.display.aoa import (ACCESSORY_PIDS, GOOGLE_VID, REQ_GET_PROTOCOL, REQ_SEND_STRING, REQ_START, DeviceRef,
                             Endpoint, UsbFailure, UsbSystem)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(ROOT, 'tests', 'fixtures', 'status')


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def fixture(name) -> dict:
    with open(os.path.join(FIXTURES, name + '.json'), encoding='utf-8') as f:
        return json.load(f)


def status(name='state_ready', seq=1, mono=1000.0, instance='a' * 32, **top) -> bytes:
    msg = fixture(name)
    msg['app']['instance'], msg['seq'], msg['mono'] = instance, seq, mono
    msg.update(top)
    return json.dumps(msg, ensure_ascii=True).encode('ascii')


class FakeEndpoint(Endpoint):
    def __init__(self, bus, clock):
        self.bus, self.clock = bus, clock
        self.data = bytearray()
        self.max_chunk = None        # accept at most this many bytes per write
        self.fail = None             # UsbFailure raised by the next write
        self.stall = None            # seconds a write takes before it fails with a timeout
        self.zero = False            # accept nothing
        self.closed = False
        self.writes = 0

    def write(self, data, timeout_ms):
        self.writes += 1
        if self.fail:
            raise self.fail
        if self.stall is not None:
            self.clock.t += min(self.stall, timeout_ms / 1000)
            raise UsbFailure('timeout', 'stalled')
        if self.zero:
            return 0
        n = len(data) if self.max_chunk is None else min(len(data), self.max_chunk)
        self.data += data[:n]
        return n

    def close(self):
        self.closed = True

    def frames(self):
        return [e for e in protocol.FrameParser().feed(bytes(self.data)) if e[0] == 'frame']


class FakeDevice(DeviceRef):
    def __init__(self, bus, vid, pid, port, serial='S1', name=None, stable=None):
        self.bus, self.vid, self.pid, self.port_path, self._serial = bus, vid, pid, port, serial
        self.stable_path = stable
        self.name = name or f'{vid:04x}:{pid:04x}@{port}'
        self.protocol = 2
        self.fail_control = None
        self.fail_open = None
        self.released = 0

    def serial(self):
        if self._serial is None:
            raise UsbFailure('io', 'no serial')
        return self._serial

    def control_in(self, request, length, timeout_ms):
        self.bus.control_log.append((self.name, request, b''))
        if self.fail_control:
            raise self.fail_control
        return bytes([self.protocol, 0])

    def control_out(self, request, index, data, timeout_ms):
        self.bus.control_log.append((self.name, request, (index, data)))
        if self.fail_control:
            raise self.fail_control
        if request == REQ_START:
            self.bus.started(self)

    def open_accessory(self):
        if self.fail_open:
            raise self.fail_open
        ep = FakeEndpoint(self.bus, self.bus.clock)
        self.bus.endpoints.append(ep)
        return ep

    def release(self):
        self.released += 1


class FakeBus(UsbSystem):
    def __init__(self, clock):
        self.clock = clock
        self.devices: list[FakeDevice] = []
        self.pending: list[tuple[float, FakeDevice]] = []
        self.control_log, self.find_log, self.endpoints = [], [], []
        self.reenumerate_serial = 'same'     # what the accessory-mode device presents: the normal serial, or None / other
        self.reenumerate_after = 1.0       # None: the device never comes back
        self.resets = 0

    def add(self, vid, pid, port, **kw):
        d = FakeDevice(self, vid, pid, port, **kw)
        self.devices.append(d)
        return d

    def started(self, dev):
        self.devices.remove(dev)
        if self.reenumerate_after is not None:
            acc = FakeDevice(self, GOOGLE_VID, ACCESSORY_PIDS[0], dev.port_path, serial=dev._serial if self.reenumerate_serial == 'same' else self.reenumerate_serial, name=f'accessory@{dev.port_path}', stable=dev.stable_path)
            self.pending.append((self.clock() + self.reenumerate_after, acc))

    def find(self, vid, pids):
        self.find_log.append((vid, tuple(pids)))
        for due, d in list(self.pending):
            if self.clock() >= due:
                self.pending.remove((due, d))
                self.devices.append(d)
        return [d for d in self.devices if d.vid == vid and d.pid in pids]

    def unplug_port(self, port):
        self.devices = [d for d in self.devices if d.port_path != port]
        self.pending = [(t, d) for t, d in self.pending if d.port_path != port]

    def unplug(self, dev):
        self.devices = [d for d in self.devices if d is not dev]

    def requests(self, name=None):
        return [(n, r) for n, r, _ in self.control_log if name is None or n == name]
