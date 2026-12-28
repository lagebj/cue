"""Offline integrated-loudness and true-peak measurement (ADR 0022, investigation I11).

Implementation: the `ebur128` filter (peak=true) of the `ffmpeg` that Cue already requires for validation. One
subprocess decodes the file as a stream to a null sink, so memory is bounded whatever the file length and no
intermediate audio file is ever written. No new dependency; no custom measurement algorithm. See
docs/INVESTIGATIONS-I11.md for the candidates, the reference measurements and the tolerances.

Outcomes are distinct on purpose and none of them is a number: a `Measurement` carries LUFS and dBTP only when
its kind is VALID. A measurement that was interrupted (cancelled, deferred for playback, timed out) is never
valid and is never stored.

Playback always has priority: the analyser runs the decoder under `nice`/`ionice` with CPU and address-space
limits when those tools exist, one measurement at a time, and kills it (and nothing else) the moment a stop
condition or active playback is reported. It never takes the application's arbitration lock.
"""
import json
import logging
import math
import os
import re
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from enum import Enum

from . import logs
from .normalization import MEASURED_LUFS_RANGE, MEASURED_TP_RANGE, is_number

METHOD = 'ebur128-ffmpeg-v3'     # bump when the parameters or the interpretation change: stored results go stale
# v3: records made while verified identity could be lost before measurement (review F07) cannot be told apart
#     from correct ones, so every earlier record is stale and is measured again once. Nothing else changed.
# v2: exactly one audio stream is required (the measured stream is the one played); the printed true peak is
#     treated as 0.1 dB resolution evidence (decisions use an upper bound, see cue.normalization)
GATE_FLOOR_LUFS = -70.0          # BS.1770 absolute gate: no gated block means no integrated loudness
BLOCK_SECONDS = 0.4              # one gating block
FILTER = 'ebur128=peak=true:framelog=quiet'
MAX_TEXT = 65536                 # the most analyser output ever KEPT: readers drop the rest while it streams past
CHUNK = 65536                    # pipe read size; memory held per stream is at most MAX_TEXT + CHUNK
POLL = 0.05                      # seconds between stop-condition checks while the decoder runs

L = logging.INFO


class Kind(str, Enum):
    VALID = 'valid'
    UNMEASURABLE = 'unmeasurable'   # silent, below the gate or too short: no verified result exists
    UNSUPPORTED = 'unsupported'     # no audio stream, or a channel layout this milestone does not measure
    INVALID = 'invalid'             # corrupt or undecodable audio
    FAILED = 'failed'               # the tool could not run, or produced output that cannot be interpreted
    TIMEOUT = 'timeout'
    CANCELLED = 'cancelled'         # stopped on request, or the source went away
    DEFERRED = 'deferred'           # stopped because playback has priority; resume only when idle


PERSISTABLE = frozenset((Kind.VALID, Kind.UNMEASURABLE))   # properties of the content, not of one attempt


@dataclass(frozen=True)
class Measurement:
    kind: Kind
    digest: str                          # SHA-256 of the exact content measured (the cache's asset identity)
    lufs: float | None = None
    true_peak_dbtp: float | None = None
    duration: float | None = None
    method: str = METHOD
    tool: str | None = None              # e.g. "ffmpeg 7.1.6-0+deb13u1"
    reason: str | None = None            # short stable code or bounded text; never a path

    def __post_init__(self):
        if not isinstance(self.kind, Kind):
            raise ValueError('kind must be a Kind')
        if self.kind is Kind.VALID:
            if not (is_number(self.lufs) and MEASURED_LUFS_RANGE[0] < self.lufs <= MEASURED_LUFS_RANGE[1]
                    and is_number(self.true_peak_dbtp)
                    and MEASURED_TP_RANGE[0] <= self.true_peak_dbtp <= MEASURED_TP_RANGE[1]):
                raise ValueError('a valid measurement needs finite loudness and true peak')
        elif self.lufs is not None or self.true_peak_dbtp is not None:
            raise ValueError('only a valid measurement carries numbers; unknown is never a value')

    @property
    def valid(self) -> bool:
        return self.kind is Kind.VALID


# -- parsing ---------------------------------------------------------------------------------------------
_NUM = r'(-?\d+(?:\.\d+)?|-inf)'
_I = re.compile(r'Integrated loudness:\s*\n\s*I:\s*' + _NUM + r'\s+LUFS')
_TP = re.compile(r'True peak:\s*\n\s*Peak:\s*' + _NUM + r'\s+dBFS')


class Malformed(Exception):
    pass


def parse_summary(text: str) -> tuple[float, float]:
    """(integrated LUFS, true peak dBTP) from the ebur128 summary; -inf is returned as -inf. Exactly one summary
    is expected: anything else, a missing field or a non-numeric value is `Malformed`."""
    if not isinstance(text, str) or text.count('Summary:') != 1:
        raise Malformed('expected exactly one loudness summary')
    mi, mt = _I.search(text), _TP.search(text)
    if not mi or not mt:
        raise Malformed('summary lacks integrated loudness or true peak')
    out = []
    for m in (mi, mt):
        v = float('-inf') if m.group(1) == '-inf' else float(m.group(1))
        if math.isnan(v):
            raise Malformed('not a number')
        out.append(v)
    if out[1] == float('inf') or out[0] == float('inf'):
        raise Malformed('infinite level')
    return out[0], out[1]


def _tail(text: str, n: int = 160) -> str:
    return ' '.join((text or '')[-n:].split())


# -- the analyser ------------------------------------------------------------------------------------------
_SLOT = threading.BoundedSemaphore(1)    # one measurement at a time in this process, however many callers


@dataclass
class _Run:
    state: str                  # 'ok' | 'timeout' | 'cancelled' | 'deferred' | 'spawn'
    rc: int | None = None
    out: str = ''
    err: str = ''
    detail: str = ''
    dropped: int = 0            # output bytes that streamed past without being retained (bounded memory)


class _Drain(threading.Thread):
    """Reads one pipe to its end keeping only the last MAX_TEXT bytes, so a runaway tool cannot grow our memory."""

    def __init__(self, stream):
        super().__init__(daemon=True)
        self.stream, self.buf, self.dropped = stream, bytearray(), 0

    def run(self):
        try:
            while True:
                chunk = self.stream.read1(CHUNK) if hasattr(self.stream, 'read1') else self.stream.read(CHUNK)
                if not chunk:
                    return
                self.buf += chunk
                if len(self.buf) > MAX_TEXT:
                    self.dropped += len(self.buf) - MAX_TEXT
                    del self.buf[:len(self.buf) - MAX_TEXT]
        except (OSError, ValueError):
            return

    def text(self) -> str:
        return bytes(self.buf).decode('utf-8', errors='replace')


class Analyser:
    """Measures one file. `stop` returns a reason string ('cancelled', 'timeout', ...) or None; `preempt` returns
    True while playback is active. Both are called from the measuring thread and must be quick and lock-free.
    They are consulted before any process is started, between stages, while a process runs, after it has
    finished and before a result is accepted, so a fast tool cannot slip a result past a cancellation."""

    def __init__(self, ffmpeg: str = 'ffmpeg', ffprobe: str = 'ffprobe', timeout: float = 300.0,
                 cpu_seconds: int = 600, max_address_space: int = 4 << 30, popen=subprocess.Popen):
        self.ffmpeg, self.ffprobe, self.timeout = ffmpeg, ffprobe, timeout
        self.cpu_seconds, self.max_address_space = cpu_seconds, max_address_space
        self._popen = popen
        self._tool: str | None = None
        self.spawned = 0     # subprocesses started (including the version probe)
        self.decodes = 0     # decoder runs started: the work a stored measurement saves

    # -- command lines -----------------------------------------------------------------------------
    def prefix(self) -> list[str]:
        """Priority and resource limits placed in front of every analysis subprocess, from the tools that exist.
        Never empty-handed silently: the absence of a limiter is logged once by `describe`."""
        p = []
        if shutil.which('ionice'):
            p += ['ionice', '-c', '3']
        if shutil.which('nice'):
            p += ['nice', '-n', '19']
        if shutil.which('prlimit'):
            p += ['prlimit', f'--cpu={int(self.cpu_seconds)}', f'--as={int(self.max_address_space)}']
        return p

    def measure_argv(self, path: str) -> list[str]:
        return self.prefix() + [self.ffmpeg, '-nostdin', '-hide_banner', '-nostats', '-v', 'info', '-xerror',
                                '-threads', '1', '-filter_threads', '1', '-i', path, '-map', '0:a:0',
                                '-af', FILTER, '-f', 'null', '-']

    def probe_argv(self, path: str) -> list[str]:
        return self.prefix() + [self.ffprobe, '-v', 'error', '-show_entries',
                                'format=duration,format_name:stream=index,codec_type,channels', '-of', 'json',
                                '-i', path]

    # -- subprocess lifecycle ----------------------------------------------------------------------
    @staticmethod
    def _interruption(stop, preempt, deadline=None):
        """(state, detail) when work must not continue now, else None. Order: cancel, playback priority, time."""
        why = stop() if stop else None
        if why:
            return 'cancelled', why
        if preempt and preempt():
            return 'deferred', ''
        if deadline is not None and time.monotonic() > deadline:
            return 'timeout', 'time budget exhausted'
        return None

    def _run(self, argv, stop, preempt, budget: float) -> _Run:
        """Run one subprocess in its own process group; consult the stop conditions before it starts, while it runs
        and after it has finished; keep only a bounded tail of its output; ALWAYS leave the group killed and reaped
        (also when a callback raises)."""
        deadline = time.monotonic() + budget
        early = self._interruption(stop, preempt)            # nothing is started for work that is already unwanted
        if early:
            return _Run(*early)
        try:
            proc = self._popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               start_new_session=True)
        except OSError as e:
            return _Run('spawn', detail=e.strerror or str(e))
        self.spawned += 1
        drains = [_Drain(proc.stdout), _Drain(proc.stderr)]
        for d in drains:
            d.start()
        try:
            while True:
                try:
                    rc = proc.wait(timeout=POLL)
                except subprocess.TimeoutExpired:
                    rc = None
                late = self._interruption(stop, preempt, deadline)     # also when the process has just finished
                if late:
                    return _Run(*late)
                if rc is not None:
                    break
            self._kill(proc)                                   # stragglers of the group never outlive the run
            for d in drains:
                d.join(5)
            return _Run('ok', rc, drains[0].text(), drains[1].text(), dropped=sum(d.dropped for d in drains))
        finally:
            self._kill(proc)
            for d in drains:
                d.join(5)

    @staticmethod
    def _kill(proc) -> None:
        """Kill the whole group and reap the leader; idempotent. Leaves no zombie and no stray decoder."""
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            if proc.poll() is None:
                try:
                    proc.kill()
                except OSError:
                    pass
        try:
            proc.wait(timeout=5)
        except (subprocess.TimeoutExpired, OSError, ValueError):
            logs.event(logging.ERROR, 'loudness_cleanup_failed', pid=getattr(proc, 'pid', None))
        for pipe in (proc.stdout, proc.stderr):
            try:
                if pipe:
                    pipe.close()
            except (OSError, ValueError):
                pass

    # -- identity ------------------------------------------------------------------------------------
    def tool(self, stop=None, preempt=None) -> str | None:
        """Implementation and version, e.g. "ffmpeg 7.1.6-0+deb13u1" (cached). None: the tool cannot be run (or the
        probe was interrupted: nothing is cached then). The probe follows the same lifecycle and limits."""
        if self._tool is None:
            r = self._run(self.prefix() + [self.ffmpeg, '-version'], stop, preempt, 15.0)
            m = re.match(r'ffmpeg version (\S+)', r.out) if r.state == 'ok' and r.rc == 0 else None
            if not m:
                return None
            self._tool = f'ffmpeg {m.group(1)}'
        return self._tool

    # -- measurement ---------------------------------------------------------------------------------
    def measure(self, path: str, digest: str, stop=None, preempt=None, timeout: float | None = None) -> Measurement:
        """Measure `path`, whose content digest is `digest`. Blocks the calling thread only (never a lock). The
        result is one of the `Kind` outcomes; this method does not raise for an audio or tool problem."""
        def result(kind, reason, **kw):
            return Measurement(kind, digest, reason=reason, tool=self._tool, **kw)

        def interrupted():
            it = self._interruption(stop, preempt)
            return self._interrupted(_Run(*it), result) if it else None
        bad = interrupted()                          # before the tool is even probed
        if bad:
            return bad
        tool = self.tool(stop, preempt)
        if tool is None:
            bad = interrupted()
            return bad or Measurement(Kind.FAILED, digest, reason='analysis tool unavailable')
        if not _SLOT.acquire(blocking=False):
            return result(Kind.FAILED, 'another measurement is already running')   # bounded: never queued
        try:
            bad = interrupted()                      # before this measurement takes the slot's work
            if bad:
                return bad
            t0 = time.monotonic()
            budget = self.timeout if timeout is None else timeout
            r = self._run(self.probe_argv(path), stop, preempt, min(60.0, budget))
            bad = self._interrupted(r, result)
            if bad:
                return bad
            if r.state == 'spawn':
                return result(Kind.FAILED, 'analysis tool could not be started')
            channels, duration = None, None
            if r.rc != 0:
                low = r.err.lower()
                if any(k in low for k in ('no such file', 'permission denied', 'input/output error')):
                    return result(Kind.FAILED, 'file not readable')
                return result(Kind.INVALID, 'not readable as audio')
            try:
                info = json.loads(r.out or '{}')
                aud = [s for s in info.get('streams', []) if s.get('codec_type') == 'audio']
                if not aud:
                    return result(Kind.UNSUPPORTED, 'no audio stream')
                if len(aud) > 1:     # the measured stream must be the one played: no stream selection exists
                    return result(Kind.UNSUPPORTED, f'{len(aud)} audio streams (exactly one is required)')
                channels = int(aud[0].get('channels'))
                d = info.get('format', {}).get('duration')
                duration = float(d) if d is not None else None
                if duration is not None and not math.isfinite(duration):
                    duration = None
            except (ValueError, TypeError, AttributeError):
                return result(Kind.FAILED, 'unparseable probe output')
            if channels not in (1, 2):
                return result(Kind.UNSUPPORTED, f'{channels} channels (only mono and stereo are measured)',
                              duration=duration)
            left = max(1.0, budget - (time.monotonic() - t0))
            self.decodes += 1
            r = self._run(self.measure_argv(path), stop, preempt, left)
            bad = self._interrupted(r, result)
            if bad:
                return bad
            if r.state == 'spawn':
                return result(Kind.FAILED, 'analysis tool could not be started')
            if r.rc is not None and r.rc < 0:      # killed by a signal: the CPU limit (SIGXCPU) or the address space
                return result(Kind.TIMEOUT if -r.rc == signal.SIGXCPU else Kind.FAILED,
                              'resource limit reached' if -r.rc == signal.SIGXCPU else f'analysis killed (signal {-r.rc})',
                              duration=duration)
            if r.rc != 0:
                return self._classify_error(r.err, result, duration)
            try:
                lufs, peak = parse_summary(r.err)
            except Malformed as e:
                return result(Kind.FAILED, f'malformed analyser output: {e}', duration=duration)
            bad = interrupted()                      # last look before a result is accepted as a result
            if bad:
                return bad
            return self._interpret(lufs, peak, duration, result)
        finally:
            _SLOT.release()

    @staticmethod
    def _interrupted(r: _Run, result):
        if r.state == 'timeout':
            return result(Kind.TIMEOUT, 'time budget exhausted')
        if r.state == 'cancelled':
            return result(Kind.CANCELLED, _tail(r.detail, 80) or 'cancelled')
        if r.state == 'deferred':
            return result(Kind.DEFERRED, 'playback is active')
        return None

    @staticmethod
    def _classify_error(err: str, result, duration):
        low = (err or '').lower()
        if 'matches no streams' in low or 'does not contain any stream' in low:
            return result(Kind.UNSUPPORTED, 'no audio stream', duration=duration)
        if 'decoder' in low and ('not found' in low or 'unsupported' in low):
            return result(Kind.UNSUPPORTED, 'codec not supported', duration=duration)
        if any(k in low for k in ('invalid data', 'error while decoding', 'error submitting', 'end of file',
                                  'truncated', 'could not find codec parameters', 'moov atom')):
            return result(Kind.INVALID, 'corrupt or undecodable audio', duration=duration)
        if any(k in low for k in ('permission denied', 'no such file', 'input/output error', 'i/o error')):
            return result(Kind.FAILED, 'file not readable', duration=duration)
        return result(Kind.FAILED, 'analysis failed: ' + _tail(err, 120), duration=duration)

    @staticmethod
    def _interpret(lufs: float, peak: float, duration, result):
        if lufs <= GATE_FLOOR_LUFS or lufs == float('-inf'):
            if peak == float('-inf'):
                why = 'silent'
            elif duration is not None and duration < BLOCK_SECONDS:
                why = 'too short'
            else:
                why = 'below the measurement gate'
            return result(Kind.UNMEASURABLE, why, duration=duration)
        if peak == float('-inf'):
            return result(Kind.FAILED, 'malformed analyser output: loudness without a peak', duration=duration)
        try:
            return result(Kind.VALID, None, lufs=lufs, true_peak_dbtp=peak, duration=duration)
        except ValueError as e:
            return result(Kind.FAILED, f'malformed analyser output: {e}', duration=duration)

    def describe(self) -> dict:
        """Facts for diagnostics (no subprocess is started)."""
        return {'method': METHOD, 'tool': self._tool, 'limiters': [p for p in self.prefix() if p in
                ('ionice', 'nice', 'prlimit')], 'timeout': self.timeout, 'cpu_seconds': self.cpu_seconds,
                'max_address_space': self.max_address_space}
