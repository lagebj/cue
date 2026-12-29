"""The experimental OUTPUT boundary: open an explicitly named device, write synchronised multichannel PCM, report what actually
happened, drop the queue, report diagnostics.

`OutputDevice` is deliberately small. It carries no cue state, timing, gain or routing policy: the V5 scheduler decides, the
renderer applies gain once, this boundary only moves finished frames and reports facts. Two implementations:

* `FakeOutput`  - deterministic, in memory, fault-injectable. SIMULATED evidence.
* `AlsaOutput`  - a ctypes binding to the system libasound (no Python package, no new dependency). It can be exercised against ALSA's
  `null` PCM in the devcontainer (null-device evidence); against hardware only when an operator runs it explicitly.

Bounded by construction: one period at a time, a fixed maximum write wait, a fixed device queue; nothing here retries without limit
and nothing grows with playback time (diagnostics are counters).
"""
import ctypes
import ctypes.util
import errno
import re
import time
from dataclasses import dataclass, field

from . import pcm

MAX_WRITE_WAIT_S = 0.5            # a write that makes no progress for this long is a stalled device: an error, never a hang
MAX_PERIOD_FRAMES = 8192
MAX_BUFFER_FRAMES = 32768
_TARGET = re.compile(r'^(hw|plughw):CARD=[A-Za-z0-9_\-]+,DEV=\d{1,2}$')


class OutputError(Exception):
    pass


class DeviceUnavailable(OutputError):
    """The explicitly named device could not be opened as requested (absent, busy, or the format was refused). Nothing else is tried."""


class ParametersMismatch(OutputError):
    """The device granted something other than what the cue needs: rate, channel count or format. No silent conversion."""


class Underrun(OutputError):
    pass


class DeviceLost(OutputError):
    pass


class WriteStalled(OutputError):
    pass


@dataclass(frozen=True)
class OpenParams:
    target: str                   # explicit ALSA name; never a default
    rate: int
    channels: int
    fmt: str
    period_frames: int
    buffer_frames: int


@dataclass(frozen=True)
class Granted:
    """What the device ACTUALLY granted: an 'opened' fact (not 'reported', not 'verified')."""
    rate: int
    channels: int
    fmt: str
    period_frames: int
    buffer_frames: int


def check_params(p: OpenParams) -> None:
    if not isinstance(p.target, str) or not (p.target == 'null' or _TARGET.match(p.target)):
        raise DeviceUnavailable(f'target {p.target!r} refused: only hw:CARD=<id>,DEV=<n> (or plughw:, null) is allowed; never a default or sound-server device')
    if p.fmt not in pcm.FORMATS:
        raise DeviceUnavailable(f'format {p.fmt!r} is not supported by this tool')
    if not (isinstance(p.channels, int) and 1 <= p.channels <= pcm.MAX_CHANNELS):
        raise DeviceUnavailable(f'channel count {p.channels!r} out of range')
    if not (isinstance(p.rate, int) and 8000 <= p.rate <= 192000):
        raise DeviceUnavailable(f'rate {p.rate!r} out of range')
    if not (isinstance(p.period_frames, int) and 16 <= p.period_frames <= MAX_PERIOD_FRAMES):
        raise DeviceUnavailable(f'period of {p.period_frames!r} frames out of range')
    if not (isinstance(p.buffer_frames, int) and p.period_frames <= p.buffer_frames <= MAX_BUFFER_FRAMES):
        raise DeviceUnavailable(f'buffer of {p.buffer_frames!r} frames out of range')


@dataclass
class Counters:
    """Diagnostics are counters and maxima, never lists: they cannot grow with playback time."""
    frames_written: int = 0
    writes: int = 0
    underruns: int = 0
    stalls: int = 0
    drops: int = 0
    max_write_s: float = 0.0
    max_delay_frames: int = 0

    def as_dict(self) -> dict:
        return dict(self.__dict__)


class FakeOutput:
    """Deterministic in-memory device. `faults` (all optional, all deterministic):
    open_fails, grant (a Granted to return instead of the request), underrun_at_write n, lost_at_write n, stall_at_write n,
    drop_fails, queue_frames (what `delay_frames` reports). Captured frames are bounded by `capture_limit_frames`."""

    def __init__(self, *, open_fails=None, grant=None, underrun_at_write=None, lost_at_write=None, stall_at_write=None,
                 drop_fails=False, queue_frames=0, capture_limit_frames=1 << 20, sink=None):
        self.open_fails, self.grant, self.underrun_at_write = open_fails, grant, underrun_at_write
        self.lost_at_write, self.stall_at_write, self.drop_fails = lost_at_write, stall_at_write, drop_fails
        self.queue_frames, self.capture_limit = queue_frames, capture_limit_frames
        self.sink = sink                       # a callable receiving each block INSTEAD of retaining it (bounded long runs)
        self.params: OpenParams | None = None
        self.captured = bytearray()
        self.counters = Counters()
        self.opened = False
        self.dropped = False
        self.lost = False
        self._queued = 0

    def open(self, p: OpenParams) -> Granted:
        check_params(p)
        if self.open_fails:
            raise DeviceUnavailable(self.open_fails)
        self.params, self.opened = p, True
        return self.grant or Granted(p.rate, p.channels, p.fmt, p.period_frames, p.buffer_frames)

    def write(self, data: bytes) -> int:
        p = self.params
        bpf = pcm.bytes_per_frame(p.fmt, p.channels)
        frames = len(data) // bpf
        n = self.counters.writes
        if self.lost or (self.lost_at_write is not None and n >= self.lost_at_write):
            self.lost = True
            raise DeviceLost('device disappeared')
        if self.stall_at_write is not None and n == self.stall_at_write:
            self.counters.stalls += 1
            raise WriteStalled(f'no progress for {MAX_WRITE_WAIT_S} s')
        if self.underrun_at_write is not None and n == self.underrun_at_write:
            self.counters.underruns += 1
            self.counters.writes += 1
            raise Underrun('buffer underrun (xrun)')
        if self.sink is not None:
            self.sink(data)
        elif len(self.captured) + len(data) > self.capture_limit * bpf:
            raise OutputError('fake capture limit reached')     # a bounded fake: never an unbounded buffer in a test either
        else:
            self.captured += data
        self.dropped = False
        self._queued = self.queue_frames          # a configured steady queue depth: reported once something was written, until a drop
        self.counters.writes += 1
        self.counters.frames_written += frames
        self.counters.max_delay_frames = max(self.counters.max_delay_frames, self._queued)
        return frames

    def wait_writable(self, timeout_s: float) -> bool:
        return not self.lost

    def delay_frames(self) -> int | None:
        return None if self.lost else self._queued

    def drop(self) -> bool:
        """True only when the device itself reports the queue discarded. A lost device cannot say so."""
        self.counters.drops += 1
        if self.lost or self.drop_fails:
            return False
        self.dropped = True
        self._queued = 0
        return True

    def recover(self) -> bool:
        """Re-arm the stream after an xrun (it does NOT resynchronise the timeline; see docs/PHYSICAL-PLAYBACK.md)."""
        return not self.lost

    def close(self) -> None:
        self.opened = False

    def frames(self, channel: int) -> list:
        """Captured samples of 1-based `channel` as linear floats (test and analysis helper)."""
        p = self.params
        return pcm.deinterleave(bytes(self.captured), p.channels, p.fmt)[channel - 1]

    def diagnostics(self) -> dict:
        return {'device': 'fake', **self.counters.as_dict()}


# ---- ALSA through ctypes ----------------------------------------------------------------------------------------------------

_ALSA_FORMAT = {'S16_LE': 2, 'S32_LE': 10, 'FLOAT_LE': 14}
_ACCESS_RW_INTERLEAVED = 3
_NONBLOCK = 1
_STATE_NAMES = {0: 'OPEN', 1: 'SETUP', 2: 'PREPARED', 3: 'RUNNING', 4: 'XRUN', 5: 'DRAINING', 6: 'PAUSED', 7: 'SUSPENDED', 8: 'DISCONNECTED'}


def load_alsa():
    """The system libasound, or None. No package is installed and nothing is probed beyond loading the shared library."""
    name = ctypes.util.find_library('asound')
    if not name:
        return None
    try:
        lib = ctypes.CDLL(name)
    except OSError:
        return None
    lib.snd_pcm_open.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_char_p, ctypes.c_int, ctypes.c_int]
    lib.snd_pcm_set_params.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_uint, ctypes.c_uint, ctypes.c_int, ctypes.c_uint]
    lib.snd_pcm_get_params.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong)]
    lib.snd_pcm_writei.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
    lib.snd_pcm_writei.restype = ctypes.c_long
    lib.snd_pcm_delay.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_long)]
    lib.snd_pcm_wait.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.snd_pcm_state.argtypes = [ctypes.c_void_p]
    lib.snd_pcm_drop.argtypes = [ctypes.c_void_p]
    lib.snd_pcm_prepare.argtypes = [ctypes.c_void_p]
    lib.snd_pcm_close.argtypes = [ctypes.c_void_p]
    lib.snd_strerror.restype = ctypes.c_char_p
    lib.snd_strerror.argtypes = [ctypes.c_int]
    return lib


class AlsaOutput:
    """libasound through ctypes. Non-blocking with a bounded wait. Strict by default: `hw:` addressing means no plugin converts rate,
    channels or format behind the cue's back; the rate, channel count and format are requested EXACTLY (soft resampling off) and
    compared with what the driver reports back."""

    def __init__(self, lib=None):
        self.lib = lib or load_alsa()
        if self.lib is None:
            raise DeviceUnavailable('libasound is not available')
        self.pcm_handle = None
        self.params: OpenParams | None = None
        self.granted: Granted | None = None
        self.counters = Counters()
        self._bpf = 0

    def _err(self, n: int) -> str:
        return (self.lib.snd_strerror(n) or b'?').decode(errors='replace')

    def open(self, p: OpenParams) -> Granted:
        check_params(p)
        h = ctypes.c_void_p()
        r = self.lib.snd_pcm_open(ctypes.byref(h), p.target.encode(), 0, _NONBLOCK)
        if r < 0:
            raise DeviceUnavailable(f'cannot open {p.target}: {self._err(r)}')
        # latency in microseconds for the requested buffer; soft_resample = 0: no resampling inside ALSA
        latency_us = max(1, p.buffer_frames * 1_000_000 // p.rate)
        r = self.lib.snd_pcm_set_params(h, _ALSA_FORMAT[p.fmt], _ACCESS_RW_INTERLEAVED, p.channels, p.rate, 0, latency_us)
        if r < 0:
            self.lib.snd_pcm_close(h)
            raise DeviceUnavailable(f'{p.target} refused {p.channels} ch {p.rate} Hz {p.fmt}: {self._err(r)}')
        buf, per = ctypes.c_ulong(), ctypes.c_ulong()
        self.lib.snd_pcm_get_params(h, ctypes.byref(buf), ctypes.byref(per))
        self.pcm_handle, self.params = h, p
        self._bpf = pcm.bytes_per_frame(p.fmt, p.channels)
        self.granted = Granted(p.rate, p.channels, p.fmt, int(per.value), int(buf.value))
        return self.granted

    def write(self, data: bytes) -> int:
        h, total, deadline = self.pcm_handle, len(data) // self._bpf, time.monotonic() + MAX_WRITE_WAIT_S
        done, t0 = 0, time.monotonic()
        buf = ctypes.create_string_buffer(bytes(data), len(data))
        while done < total:
            n = self.lib.snd_pcm_writei(h, ctypes.byref(buf, done * self._bpf), total - done)
            if n >= 0:
                done += n
                deadline = time.monotonic() + MAX_WRITE_WAIT_S
                continue
            if n == -errno.EAGAIN:
                if time.monotonic() >= deadline:
                    self.counters.stalls += 1
                    raise WriteStalled(f'no progress for {MAX_WRITE_WAIT_S} s')
                self.lib.snd_pcm_wait(h, 50)
                continue
            if n == -errno.EPIPE:
                self.counters.underruns += 1
                raise Underrun('buffer underrun (xrun)')
            if n in (-errno.ENODEV, -errno.EIO, -errno.ESHUTDOWN, -errno.ENOTTY):
                raise DeviceLost(self._err(int(n)))
            if n == -errno.ESTRPIPE:
                raise DeviceLost('stream suspended')
            raise OutputError(f'write failed: {self._err(int(n))}')
        self.counters.writes += 1
        self.counters.frames_written += done
        self.counters.max_write_s = max(self.counters.max_write_s, time.monotonic() - t0)
        d = self.delay_frames()
        if d is not None:
            self.counters.max_delay_frames = max(self.counters.max_delay_frames, d)
        return done

    def wait_writable(self, timeout_s: float) -> bool:
        r = self.lib.snd_pcm_wait(self.pcm_handle, int(min(timeout_s, MAX_WRITE_WAIT_S) * 1000))
        return r > 0

    def delay_frames(self) -> int | None:
        d = ctypes.c_long()
        return int(d.value) if self.lib.snd_pcm_delay(self.pcm_handle, ctypes.byref(d)) >= 0 else None

    def state(self) -> str:
        return _STATE_NAMES.get(self.lib.snd_pcm_state(self.pcm_handle), 'UNKNOWN')

    def drop(self) -> bool:
        """True only when the driver accepted the drop and reports a stopped stream. This is DRIVER evidence; analogue silence is a
        physical measurement (docs/PHYSICAL-PLAYBACK.md, evidence class 4)."""
        self.counters.drops += 1
        if self.lib.snd_pcm_drop(self.pcm_handle) < 0:
            return False
        return self.state() in ('SETUP', 'PREPARED', 'OPEN')

    def recover(self) -> bool:
        return self.lib.snd_pcm_prepare(self.pcm_handle) >= 0

    def close(self) -> None:
        if self.pcm_handle is not None:
            self.lib.snd_pcm_close(self.pcm_handle)
            self.pcm_handle = None

    def diagnostics(self) -> dict:
        return {'device': 'alsa', 'target': self.params.target if self.params else None,
                'granted': self.granted.__dict__ if self.granted else None, **self.counters.as_dict()}


def verify_granted(p: OpenParams, g: Granted) -> None:
    """The cue needs EXACTLY the requested rate, channel count and format. Anything else is refused: no silent conversion."""
    if (g.rate, g.channels, g.fmt) != (p.rate, p.channels, p.fmt):
        raise ParametersMismatch(f'requested {p.channels} ch {p.rate} Hz {p.fmt}, the device granted {g.channels} ch {g.rate} Hz {g.fmt}')
