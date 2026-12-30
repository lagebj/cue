"""The experimental OUTPUT boundary: open an explicitly named device, write synchronised multichannel PCM, report what actually
happened, drop the queue, report diagnostics.

`OutputDevice` is deliberately small. It carries no cue state, timing, gain or routing policy: the V5 scheduler decides, the
renderer applies gain once, this boundary only moves finished frames and reports facts. Two implementations:

* `FakeOutput`  - deterministic, in memory, fault-injectable. SIMULATED evidence.
* `AlsaOutput`  - a ctypes binding to the system libasound (no Python package, no new dependency). It can be exercised against ALSA's
  `null` PCM in the devcontainer (null-device evidence); against hardware only when an operator runs it explicitly.

Stream lifecycle (explicit; the same for the fake and the ALSA binding):

    open -> PREPARED --write--> RUNNING --start_drain--> DRAINING --(device finished)--> SETUP --prepare--> PREPARED ...
    any state --drop--> SETUP (queue discarded; the driver reports it) ; XRUN (buffer ran dry) --drop/prepare--> SETUP/PREPARED

The END of a stream is an explicit device operation, never an inference from an empty queue. After the last frame is submitted the
executor asks the device to DRAIN (`start_drain`, non-blocking `snd_pcm_drain`); the end counts as played out only when the device then
reports the drain finished (`drain_status` True). A buffer that ran dry on its own (XRUN) is an UNDERRUN: it raises `Underrun`, is counted
once, and is never drain evidence. The same holds for a failed wait, a failed delay query, a lost device and a drain that never finishes:
none of them is a successful end. A successful `drop` afterwards can confirm that the stream is stopped (driver-confirmed termination,
silence owed is discharged); it never turns a failed playback into a successful one.

A write in SETUP or XRUN is refused (`ALSA: file descriptor in bad state`); a NEW execution must `prepare()` first, and a failed cue is
never recovered and resumed automatically. A queue depth that cannot be read is UNKNOWN, never zero.

Bounded by construction: one period at a time, a stall timeout (zero frames written is NOT progress) and a total deadline per write; nothing
here retries without limit and nothing grows with playback time (diagnostics are counters).
"""
import ctypes
import ctypes.util
import errno
import re
import time
from dataclasses import dataclass, field

from . import pcm

MAX_WRITE_STALL_S = 0.5           # a write that makes NO progress (zero frames) for this long is a stalled device: an error, never a hang
MAX_WRITE_TOTAL_S = 2.0           # and no single write operation outlasts this, however slowly it progresses
MAX_PERIOD_FRAMES = 8192
MAX_BUFFER_FRAMES = 32768
MIN_PERIOD_FRAMES = 16
_TARGET = re.compile(r'^(?P<path>hw|plughw):CARD=(?P<card>[A-Za-z0-9_\-]+),DEV=(?P<dev>\d{1,2})$')


class OutputError(Exception):
    pass


class DeviceUnavailable(OutputError):
    """The explicitly named device could not be opened as requested (absent, busy, or the format was refused). Nothing else is tried."""


class ParametersMismatch(OutputError):
    """The device granted something other than what the cue needs, or the grant could not be established. No silent conversion."""


class Underrun(OutputError):
    pass


class DeviceLost(OutputError):
    pass


class WriteStalled(OutputError):
    pass


class StreamState(OutputError):
    """The stream is in a state that refuses the operation (for example a write after a drop, before `prepare`)."""


@dataclass(frozen=True)
class OpenParams:
    target: str                   # explicit ALSA name; never a default
    rate: int
    channels: int
    fmt: str
    period_frames: int
    buffer_frames: int


def parse_target(target: str):
    """(access path, card id, device number) of an `hw:`/`plughw:` target, or None for `null`."""
    m = _TARGET.match(target) if isinstance(target, str) else None
    return (m.group('path'), m.group('card'), int(m.group('dev'))) if m else None


@dataclass(frozen=True)
class Granted:
    """What was OBSERVED after the open. A field is None when it could not be established (a failed query is never treated as the
    requested value). `source`: 'queried' (read back from the driver), 'simulated' (fake device). `hardware_properties` is False when
    the access path may convert (plughw, null): the values then describe the CLIENT stream, not the hardware."""
    rate: int | None
    channels: int | None
    fmt: str | None
    period_frames: int | None
    buffer_frames: int | None
    source: str = 'queried'
    access: str = 'hw'
    hardware_properties: bool = True


def check_params(p: OpenParams) -> None:
    if not isinstance(p.target, str) or not (p.target == 'null' or _TARGET.match(p.target)):
        raise DeviceUnavailable(f'target {p.target!r} refused: only hw:CARD=<id>,DEV=<n> (or plughw:, null) is allowed; never a default or sound-server device')
    if p.fmt not in pcm.FORMATS:
        raise DeviceUnavailable(f'format {p.fmt!r} is not supported by this tool')
    if not (type(p.channels) is int and 1 <= p.channels <= pcm.MAX_CHANNELS):
        raise DeviceUnavailable(f'channel count {p.channels!r} out of range')
    if not (type(p.rate) is int and 8000 <= p.rate <= 192000):
        raise DeviceUnavailable(f'rate {p.rate!r} out of range')
    if not (type(p.period_frames) is int and MIN_PERIOD_FRAMES <= p.period_frames <= MAX_PERIOD_FRAMES):
        raise DeviceUnavailable(f'period of {p.period_frames!r} frames out of range')
    if not (type(p.buffer_frames) is int and p.period_frames <= p.buffer_frames <= MAX_BUFFER_FRAMES):
        raise DeviceUnavailable(f'buffer of {p.buffer_frames!r} frames out of range')


def verify_granted(p: OpenParams, g: Granted) -> None:
    """The cue needs EXACTLY the requested rate, channel count and format, observed (not merely accepted by the API), and a period and
    buffer inside the experimental bounds. Anything else, including an unknown value, is refused: no silent conversion, no guess."""
    unknown = [n for n in ('rate', 'channels', 'fmt', 'period_frames', 'buffer_frames') if getattr(g, n) is None]
    if unknown:
        raise ParametersMismatch(f'could not establish {", ".join(unknown)} from the device: not verified')
    if (g.rate, g.channels, g.fmt) != (p.rate, p.channels, p.fmt):
        raise ParametersMismatch(f'requested {p.channels} ch {p.rate} Hz {p.fmt}, the device granted {g.channels} ch {g.rate} Hz {g.fmt}')
    if not (MIN_PERIOD_FRAMES <= g.period_frames <= MAX_PERIOD_FRAMES and g.period_frames <= g.buffer_frames <= MAX_BUFFER_FRAMES):
        raise ParametersMismatch(f'granted period {g.period_frames} / buffer {g.buffer_frames} frames are outside the experimental bounds')


@dataclass
class Counters:
    """Diagnostics are counters and maxima, never lists: they cannot grow with playback time."""
    frames_written: int = 0
    writes: int = 0
    underruns: int = 0
    stalls: int = 0
    drops: int = 0
    drains: int = 0
    prepares: int = 0
    max_write_s: float = 0.0
    max_delay_frames: int = 0

    def as_dict(self) -> dict:
        return dict(self.__dict__)


class FakeOutput:
    """Deterministic in-memory device with ALSA's stream lifecycle. `faults` (all optional, all deterministic):
    open_fails, grant (a Granted to return instead of the request), underrun_at_write n, lost_at_write n, stall_at_write n, drop_fails,
    prepare_fails, queue_frames (steady queue depth reported after a write), drain_per_wait (frames the queue shrinks by on every
    `wait_writable`), delay_unknown (the depth cannot be read). Captured frames are bounded by `capture_limit_frames`."""

    def __init__(self, *, open_fails=None, grant=None, underrun_at_write=None, lost_at_write=None, stall_at_write=None,
                 drop_fails=False, prepare_fails=False, queue_frames=0, drain_per_wait=0, delay_unknown=False,
                 capture_limit_frames=1 << 20, sink=None, xrun_when_empty=False, underrun_at_drain_start=False,
                 underrun_while_draining=False, drain_start_fails=False, drain_never_finishes=False, delay_underrun=False, wait_fails=None):
        self.open_fails, self.grant, self.underrun_at_write = open_fails, grant, underrun_at_write
        self.lost_at_write, self.stall_at_write, self.drop_fails = lost_at_write, stall_at_write, drop_fails
        self.prepare_fails, self.drain_per_wait, self.delay_unknown = prepare_fails, drain_per_wait, delay_unknown
        self.queue_frames, self.capture_limit = queue_frames, capture_limit_frames
        self.xrun_when_empty, self.underrun_at_drain_start, self.underrun_while_draining = xrun_when_empty, underrun_at_drain_start, underrun_while_draining
        self.drain_start_fails, self.drain_never_finishes, self.delay_underrun, self.wait_fails = drain_start_fails, drain_never_finishes, delay_underrun, wait_fails
        self._xrun_counted = False
        self.sink = sink                       # a callable receiving each block INSTEAD of retaining it (bounded long runs)
        self.params: OpenParams | None = None
        self.captured = bytearray()
        self.counters = Counters()
        self.opened = False
        self.dropped = False
        self.lost = False
        self._queued = 0
        self._state = 'CLOSED'

    def open(self, p: OpenParams) -> Granted:
        check_params(p)
        if self.open_fails:
            raise DeviceUnavailable(self.open_fails)
        self.params, self.opened, self._state, self._xrun_counted = p, True, 'PREPARED', False
        return self.grant or Granted(p.rate, p.channels, p.fmt, p.period_frames, p.buffer_frames, 'simulated', 'fake', False)

    def state(self) -> str:
        return 'DISCONNECTED' if self.lost else self._state

    def prepare(self) -> bool:
        self.counters.prepares += 1
        if self.lost or self.prepare_fails or not self.opened:
            return False
        self._state, self._xrun_counted = 'PREPARED', False
        return True

    def _underrun(self, why: str = 'buffer underrun (xrun)'):
        """One XRUN event is counted once, however many operations observe it."""
        self._state = 'XRUN'
        if not self._xrun_counted:
            self._xrun_counted = True
            self.counters.underruns += 1
        raise Underrun(why)

    def write(self, data: bytes) -> int:
        p = self.params
        bpf = pcm.bytes_per_frame(p.fmt, p.channels)
        frames = len(data) // bpf
        n = self.counters.writes
        if self.lost or (self.lost_at_write is not None and n >= self.lost_at_write):
            self.lost = True
            raise DeviceLost('device disappeared')
        if self._state not in ('PREPARED', 'RUNNING'):
            raise StreamState(f'write failed: stream is {self._state}: File descriptor in bad state (prepare it first)')
        if self.stall_at_write is not None and n == self.stall_at_write:
            self.counters.stalls += 1
            raise WriteStalled(f'no progress for {MAX_WRITE_STALL_S} s')
        if self._state == 'XRUN':
            self._underrun()
        if self.underrun_at_write is not None and n == self.underrun_at_write:
            self.counters.writes += 1
            self._underrun()
        if self.sink is not None:
            self.sink(data)
        elif len(self.captured) + len(data) > self.capture_limit * bpf:
            raise OutputError('fake capture limit reached')     # a bounded fake: never an unbounded buffer in a test either
        else:
            self.captured += data
        self._state = 'RUNNING'
        self.dropped = False
        self._queued = self.queue_frames          # a configured steady queue depth: reported once something was written, until a drop
        self.counters.writes += 1
        self.counters.frames_written += frames
        self.counters.max_delay_frames = max(self.counters.max_delay_frames, self._queued)
        return frames

    def wait_writable(self, timeout_s: float) -> bool:
        if self.lost:
            raise DeviceLost('device disappeared')
        if self.wait_fails:
            raise OutputError(f'wait failed: {self.wait_fails}')
        if self._state == 'XRUN':
            self._underrun()
        self._queued = max(0, self._queued - self.drain_per_wait)
        if self._state == 'RUNNING' and self.xrun_when_empty and self._queued == 0:
            self._state = 'XRUN'                       # the buffer ran dry on its own: observed by the NEXT operation, like a driver
        return not self.lost

    def delay_frames(self) -> int | None:
        """Frames queued; None when unknown. An XRUN raises `Underrun` (an empty queue because the buffer ran dry is not an empty queue
        because it was played out)."""
        if self.lost or self.delay_unknown:
            return None
        if self._state == 'XRUN' or (self.delay_underrun and self._state in ('RUNNING', 'DRAINING')):
            self._underrun()
        return self._queued

    def start_drain(self) -> None:
        """Ask the device to play out what is queued and then stop (non-blocking). An already-dry buffer is an underrun, not a drain."""
        self.counters.drains += 1
        if self.lost:
            raise DeviceLost('device disappeared')
        if self._state == 'XRUN' or self.underrun_at_drain_start:
            self._underrun('buffer underrun (xrun) before the drain could start')
        if self.drain_start_fails:
            raise OutputError('drain failed: not accepted by the device')
        if self._state not in ('PREPARED', 'RUNNING'):
            raise StreamState(f'drain failed: stream is {self._state}')
        self._state = 'DRAINING'

    def drain_status(self) -> bool:
        """True only when the device reports the started drain FINISHED; False while it is still playing out. Raises Underrun/DeviceLost/
        StreamState for anything else."""
        if self.lost:
            raise DeviceLost('device disappeared')
        if self._state == 'XRUN' or (self.underrun_while_draining and self._state == 'DRAINING'):
            self._underrun('buffer underrun (xrun) while draining')
        if self._state != 'DRAINING':
            raise StreamState(f'drain status asked while the stream is {self._state}')
        if self.drain_never_finishes or self._queued > 0:
            return False
        self._state = 'SETUP'
        return True

    def drop(self) -> bool:
        """True only when the device itself reports the queue discarded and the stream stopped. A lost device cannot say so."""
        self.counters.drops += 1
        if self.lost or self.drop_fails:
            return False
        self.dropped, self._queued, self._state, self._xrun_counted = True, 0, 'SETUP', False
        return True

    def close(self) -> None:
        self.opened, self._state = False, 'CLOSED'

    def frames(self, channel: int) -> list:
        """Captured samples of 1-based `channel` as linear floats (test and analysis helper)."""
        p = self.params
        return pcm.deinterleave(bytes(self.captured), p.channels, p.fmt)[channel - 1]

    def diagnostics(self) -> dict:
        return {'device': 'fake', 'state': self.state(), **self.counters.as_dict()}


# ---- ALSA through ctypes ----------------------------------------------------------------------------------------------------

_ALSA_FORMAT = {'S16_LE': 2, 'S32_LE': 10, 'FLOAT_LE': 14}
_ALSA_FORMAT_NAME = {v: k for k, v in _ALSA_FORMAT.items()}
_ACCESS_RW_INTERLEAVED = 3
_NONBLOCK = 1
_STATE_NAMES = {0: 'OPEN', 1: 'SETUP', 2: 'PREPARED', 3: 'RUNNING', 4: 'XRUN', 5: 'DRAINING', 6: 'PAUSED', 7: 'SUSPENDED', 8: 'DISCONNECTED'}
_LOST = (errno.ENODEV, errno.EIO, errno.ESHUTDOWN, errno.ENOTTY, errno.ESTRPIPE)


def load_alsa():
    """The system libasound, or None. No package is installed and nothing is probed beyond loading the shared library."""
    name = ctypes.util.find_library('asound')
    if not name:
        return None
    try:
        lib = ctypes.CDLL(name)
    except OSError:
        return None
    vp, ul, ui, i, pl = ctypes.c_void_p, ctypes.c_ulong, ctypes.c_uint, ctypes.c_int, ctypes.POINTER
    sig = {
        'snd_pcm_open': ([pl(vp), ctypes.c_char_p, i, i], i), 'snd_pcm_set_params': ([vp, i, i, ui, ui, i, ui], i),
        'snd_pcm_writei': ([vp, vp, ul], ctypes.c_long), 'snd_pcm_delay': ([vp, pl(ctypes.c_long)], i), 'snd_pcm_wait': ([vp, i], i),
        'snd_pcm_state': ([vp], i), 'snd_pcm_drop': ([vp], i), 'snd_pcm_drain': ([vp], i), 'snd_pcm_prepare': ([vp], i), 'snd_pcm_close': ([vp], i),
        'snd_strerror': ([i], ctypes.c_char_p),
        'snd_pcm_hw_params_malloc': ([pl(vp)], i), 'snd_pcm_hw_params_free': ([vp], None), 'snd_pcm_hw_params_current': ([vp, vp], i),
        'snd_pcm_hw_params_get_rate': ([vp, pl(ui), pl(i)], i), 'snd_pcm_hw_params_get_channels': ([vp, pl(ui)], i),
        'snd_pcm_hw_params_get_format': ([vp, pl(i)], i), 'snd_pcm_hw_params_get_period_size': ([vp, pl(ul), pl(i)], i),
        'snd_pcm_hw_params_get_buffer_size': ([vp, pl(ul)], i),
    }
    for fn, (args, res) in sig.items():
        f = getattr(lib, fn)
        f.argtypes, f.restype = args, res
    return lib


class AlsaOutput:
    """libasound through ctypes. Non-blocking, bounded. Strict by default: `hw:` addressing means no plugin converts rate, channels or
    format behind the cue's back; the parameters are requested EXACTLY (soft resampling off) and then READ BACK from the driver
    (`snd_pcm_hw_params_current`); an unreadable value stays None and is never treated as verified. `lib` is injectable so the error paths
    can be tested with a fault-injecting stand-in (no hardware)."""

    def __init__(self, lib=None, stall_s: float = MAX_WRITE_STALL_S, total_s: float = MAX_WRITE_TOTAL_S):
        self.lib = lib or load_alsa()
        if self.lib is None:
            raise DeviceUnavailable('libasound is not available')
        self.stall_s, self.total_s = stall_s, total_s
        self.pcm_handle = None
        self.params: OpenParams | None = None
        self.granted: Granted | None = None
        self.counters = Counters()
        self._bpf = 0
        self._xrun_counted = False
        self._drain_started = False

    def _err(self, n: int) -> str:
        return (self.lib.snd_strerror(int(n)) or b'?').decode(errors='replace')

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
        self.pcm_handle, self.params = h, p
        self._bpf = pcm.bytes_per_frame(p.fmt, p.channels)
        path = parse_target(p.target)
        access = path[0] if path else 'null'
        self.granted = self._query(access)
        return self.granted

    def _query(self, access: str) -> Granted:
        """Read the negotiated parameters back. Every call is checked; a failed query leaves its field None."""
        lib, hp = self.lib, ctypes.c_void_p()
        none = Granted(None, None, None, None, None, 'queried', access, access == 'hw')
        if lib.snd_pcm_hw_params_malloc(ctypes.byref(hp)) < 0:
            return none
        try:
            if lib.snd_pcm_hw_params_current(self.pcm_handle, hp) < 0:
                return none
            rate, ch, fmt, per, buf, d = ctypes.c_uint(), ctypes.c_uint(), ctypes.c_int(), ctypes.c_ulong(), ctypes.c_ulong(), ctypes.c_int()
            ok = lambda r: r >= 0
            rate_v = int(rate.value) if ok(lib.snd_pcm_hw_params_get_rate(hp, ctypes.byref(rate), ctypes.byref(d))) else None
            ch_v = int(ch.value) if ok(lib.snd_pcm_hw_params_get_channels(hp, ctypes.byref(ch))) else None
            fmt_v = _ALSA_FORMAT_NAME.get(int(fmt.value)) if ok(lib.snd_pcm_hw_params_get_format(hp, ctypes.byref(fmt))) else None
            per_v = int(per.value) if ok(lib.snd_pcm_hw_params_get_period_size(hp, ctypes.byref(per), ctypes.byref(d))) else None
            buf_v = int(buf.value) if ok(lib.snd_pcm_hw_params_get_buffer_size(hp, ctypes.byref(buf))) else None
            return Granted(rate_v, ch_v, fmt_v, per_v, buf_v, 'queried', access, access == 'hw')
        finally:
            lib.snd_pcm_hw_params_free(hp)

    def _fail(self, n: int, what: str):
        """The one place a negative libasound result becomes an error. An XRUN (EPIPE) is counted ONCE per event, whichever operation
        (write, wait, delay, drain) observed it."""
        n = -int(n)
        if n == errno.EPIPE:
            if not self._xrun_counted:
                self._xrun_counted = True
                self.counters.underruns += 1
            raise Underrun(f'buffer underrun (xrun) during: {what}')
        if n in _LOST:
            raise DeviceLost(self._err(-n))
        if n == errno.EBADFD:
            raise StreamState(f'{what}: stream is {self.state()}: {self._err(-n)} (prepare it first)')
        raise OutputError(f'{what}: {self._err(-n)}')

    def write(self, data: bytes) -> int:
        h, total = self.pcm_handle, len(data) // self._bpf
        buf = ctypes.create_string_buffer(bytes(data), len(data))
        t0 = time.monotonic()
        last_progress, done = t0, 0
        while done < total:
            now = time.monotonic()
            if now - t0 >= self.total_s or now - last_progress >= self.stall_s:
                self.counters.stalls += 1
                raise WriteStalled(f'{done}/{total} frames written; no progress for {now - last_progress:.2f} s (stall {self.stall_s} s, total {self.total_s} s)')
            n = self.lib.snd_pcm_writei(h, ctypes.byref(buf, done * self._bpf), total - done)
            if n > 0:
                done += int(n)
                last_progress = time.monotonic()         # ONLY frames actually written count as progress
                continue
            if n == 0 or n == -errno.EAGAIN or n == -errno.EINTR:
                r = self.lib.snd_pcm_wait(h, 20)         # zero frames is no progress: wait (bounded) and re-check the deadlines
                if r < 0:
                    self._fail(r, 'wait failed')
                continue
            self._fail(n, 'write failed')
        self.counters.writes += 1
        self.counters.frames_written += done
        self.counters.max_write_s = max(self.counters.max_write_s, time.monotonic() - t0)
        self._drain_started = False
        d = self.delay_frames()
        if d is not None:
            self.counters.max_delay_frames = max(self.counters.max_delay_frames, d)
        return done

    def wait_writable(self, timeout_s: float) -> bool:
        """True when the stream can take data. A FAILED wait (xrun, lost device, any error) raises; it is never a quiet False."""
        r = self.lib.snd_pcm_wait(self.pcm_handle, int(min(timeout_s, self.stall_s) * 1000))
        if r < 0:
            self._fail(r, 'wait failed')
        return r > 0

    def delay_frames(self) -> int | None:
        """Frames queued, or None when the driver cannot say (never zero). An XRUN raises `Underrun`: a dry buffer is not a drained one.
        A lost device raises `DeviceLost`."""
        d = ctypes.c_long()
        r = self.lib.snd_pcm_delay(self.pcm_handle, ctypes.byref(d))
        if r >= 0:
            return int(d.value)
        if r == -errno.EPIPE or -r in _LOST:
            self._fail(r, 'delay query failed')
        return None

    def start_drain(self) -> None:
        """Non-blocking `snd_pcm_drain`: the stream plays out what is queued and then stops. -EAGAIN means the drain is under way. A
        stream that already ran dry (XRUN, -EPIPE) cannot drain: that is an underrun."""
        self.counters.drains += 1
        r = self.lib.snd_pcm_drain(self.pcm_handle)
        if r < 0 and r != -errno.EAGAIN:
            self._fail(r, 'drain failed')
        self._drain_started = True
        if self.state() == 'XRUN':
            self._fail(-errno.EPIPE, 'drain found the stream dry')

    def drain_status(self) -> bool:
        """True only when the device reports the drain FINISHED (stream stopped normally, in SETUP) after `start_drain`; False while it is
        still DRAINING. XRUN is an underrun; a vanished device is `DeviceLost`; any other state is an error, never success."""
        if not self._drain_started:
            raise StreamState('drain status asked before a drain was started')
        st = self.state()
        if st == 'DRAINING' or st == 'RUNNING':
            return False
        if st == 'SETUP' or st == 'PREPARED':
            return True
        if st == 'XRUN':
            self._fail(-errno.EPIPE, 'stream ran dry while draining')
        if st in ('DISCONNECTED', 'SUSPENDED'):
            raise DeviceLost(f'stream is {st}')
        raise OutputError(f'the stream is {st} after a drain was started')

    def state(self) -> str:
        return _STATE_NAMES.get(self.lib.snd_pcm_state(self.pcm_handle), 'UNKNOWN')

    def prepare(self) -> bool:
        """Make the stream ready for a NEW execution (after a drop or a drain). It never resumes anything."""
        self.counters.prepares += 1
        ok = self.lib.snd_pcm_prepare(self.pcm_handle) >= 0 and self.state() == 'PREPARED'
        if ok:
            self._xrun_counted = self._drain_started = False
        return ok

    def drop(self) -> bool:
        """True only when the driver accepted the drop and reports a stopped stream. This is DRIVER evidence; analogue silence is a
        physical measurement (docs/PHYSICAL-PLAYBACK.md, evidence class 4)."""
        self.counters.drops += 1
        if self.lib.snd_pcm_drop(self.pcm_handle) < 0:
            return False
        self._xrun_counted = self._drain_started = False
        return self.state() in ('SETUP', 'PREPARED', 'OPEN')

    def close(self) -> None:
        if self.pcm_handle is not None:
            self.lib.snd_pcm_close(self.pcm_handle)
            self.pcm_handle = None

    def diagnostics(self) -> dict:
        return {'device': 'alsa', 'target': self.params.target if self.params else None,
                'granted': self.granted.__dict__ if self.granted else None, **self.counters.as_dict()}


def play_blocks(dev, blocks, drain_timeout_s: float = 2.0, expected_frames: int | None = None) -> dict:
    """Play one bounded signal to its END and report, as separate facts, what actually happened. The stream is prepared; every block is
    submitted (`frames`, compared with `expected_frames` when given); the DEVICE is then asked to drain and its own report of a finished
    drain is awaited (bounded); only then is the stream stopped (`stopped`: the driver confirmed it). A discarded, incomplete,
    underrun, failed or interrupted signal is never `completed`: that needs every frame submitted, a drain the device reported finished,
    no underrun, a confirmed stop and no error. An error or Ctrl-C drops the stream, is reported and never swallowed."""
    res = {'expected_frames': expected_frames, 'frames': 0, 'submitted_all': False, 'drain_started': False, 'drained': False,
           'underrun': False, 'stopped': False, 'error': None, 'interrupted': False, 'completed': False}
    try:
        if not dev.prepare():
            raise OutputError('the stream could not be prepared')
        for b in blocks:
            res['frames'] += dev.write(b)
        res['submitted_all'] = expected_frames is None or res['frames'] == expected_frames
        if not res['submitted_all']:
            raise OutputError(f'only {res["frames"]} of the {expected_frames} frames of the signal were submitted')
        dev.start_drain()
        res['drain_started'] = True
        end = time.monotonic() + drain_timeout_s
        while True:
            if dev.drain_status():
                res['drained'] = True
                break
            if time.monotonic() >= end:
                raise OutputError('the device did not finish draining in time')
            dev.wait_writable(0.01)
    except Underrun as e:
        res['underrun'], res['error'] = True, f'Underrun: {e}'
    except OutputError as e:
        res['error'] = f'{type(e).__name__}: {e}'
    except BaseException as e:                              # Ctrl-C and anything unexpected: request termination, record, re-raise
        res['error'], res['interrupted'] = f'{type(e).__name__}', isinstance(e, KeyboardInterrupt)
        res['stopped'] = dev.drop()
        raise
    res['stopped'] = dev.drop()
    res['completed'] = bool(res['error'] is None and res['submitted_all'] and res['drained'] and not res['underrun'] and res['stopped'])
    return res
