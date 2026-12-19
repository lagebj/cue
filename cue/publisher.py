"""Operational status publisher: one daemon thread, one atomically replaced file (ADR 0015).

Design rules (docs/DISPLAY.md): it only READS immutable snapshots, takes the application lock for the snapshot
copy alone (bounded wait; serialization and every filesystem call happen outside it), never queues, never waits
for or hears from a consumer, and can fail or stall without touching playback. If the application cannot deliver
a snapshot, nothing is written, so the file goes stale instead of showing an old state as fresh.
"""
import logging
import os
import stat
import threading
import time
import uuid

from . import contract, logs


class StatusPublisher:
    LOCK_WAIT = 0.5        # longest the application lock is awaited for one snapshot
    LOG_EVERY = 30.0       # failures are logged at most this often (first one immediately)

    def __init__(self, app, path: str, version: str, interval: float = 0.25, clock=time.monotonic, preflight=None):
        self.app, self.path, self.version, self.interval, self.clock = app, path, version, interval, clock
        self.preflight = preflight                # callable -> None | reason; runs on the worker, never on the caller
        self.instance = uuid.uuid4().hex          # new on every application start
        self.lifecycle = 'initialising'
        self.seq = 0
        self.failures = 0                         # consecutive failed publications
        self._tmp = path + '.tmp'                 # one fixed name: a failed write can never accumulate files
        self._gate = threading.Lock()
        self._lifecycle_lock = threading.Lock()
        self._wake = threading.Event()
        self._first = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_log = float('-inf')
        self._suppressed = 0

    # -- lifecycle ------------------------------------------------------------------------
    # Every filesystem operation happens on the worker thread. start(), set_lifecycle() and stop() only set flags
    # and wake it, so none of them can wait for publisher I/O, and a stalled filesystem can delay neither the
    # startup nor the shutdown of the appliance.
    START_WAIT = 0.5       # start() waits at most this long for the first publication; it is never required

    def start(self) -> None:
        """Start the worker; the initial snapshot (lifecycle initialising) is published at once. Startup
        continues after START_WAIT even if nothing could be written."""
        self._thread = threading.Thread(target=self._run, name='status-publisher', daemon=True)
        self._thread.start()
        self._first.wait(self.START_WAIT)

    def set_lifecycle(self, lifecycle: str) -> None:
        """Non-blocking. shutting_down is final: nothing can follow it, so an operational state is never
        published after a shutting-down one."""
        assert lifecycle in contract.LIFECYCLES
        with self._lifecycle_lock:
            if self.lifecycle != 'shutting_down':
                self.lifecycle = lifecycle
        self._wake.set()   # visible at the next worker turn, not at the next heartbeat

    def stop(self, timeout: float = 1.0) -> None:
        """Ask the worker for a final shutting_down snapshot and wait at most `timeout` seconds. A stalled worker
        is abandoned (it is a daemon thread); consumers then fall back on stale-state detection."""
        self.set_lifecycle('shutting_down')
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout)

    def _preflight_ok(self) -> bool:
        """Status-specific filesystem checks, on the worker so that a stalled or failing filesystem cannot delay the
        appliance. Any doubt (an exception included) disables publication; nothing is written before this succeeds."""
        if self.preflight is None:
            return True
        try:
            problem = self.preflight()
        except Exception as e:
            problem = f'preflight failed ({type(e).__name__}); publication disabled'
        if problem:
            logs.event(logging.ERROR, 'status_publication_disabled', file=self.path, reason=problem)
            return False
        return True

    def _run(self) -> None:
        if not self._preflight_ok():
            self._first.set()
            self._stop.wait()                      # disabled: idle until stop(); never writes, not even a final snapshot
            return
        while not self._stop.is_set():
            self._turn()
            self._first.set()
            self._wake.wait(self.interval)
            self._wake.clear()
        if self.lifecycle == 'shutting_down':      # best effort; not published when only _stop was set (a crash)
            self._turn()

    def _turn(self) -> None:
        try:
            self.publish_once()
        except Exception:                          # nothing may end the heartbeat thread
            logging.getLogger('cue').exception('status publication crashed')

    # -- one publication ---------------------------------------------------------------------
    def publish_once(self) -> bool:
        with self._gate:                           # heartbeat thread, lifecycle changes and stop() never interleave
            return self._publish()

    def _publish(self) -> bool:
        try:
            snap = self.app.try_snapshot(self.LOCK_WAIT)
            if snap is None:
                self._failed('application did not deliver a snapshot (stalled?); status left to go stale')
                return False
            seq = self.seq + 1
            data = contract.message(snap, version=self.version, instance=self.instance, lifecycle=self.lifecycle,
                                    seq=seq, mono=self.clock(), interval=self.interval)
            self._write(data)
        except Exception as e:                     # permission, full tmpfs, vanished directory, anything
            self._failed(f'{type(e).__name__}: {e}')
            return False
        self.seq = seq
        if self.failures:
            logs.event(logging.INFO, 'status_publication_recovered', failures=self.failures, file=self.path)
            self.failures = self._suppressed = 0
            self._last_log = float('-inf')
        return True

    def _write(self, data: bytes) -> None:
        fd = os.open(self._tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
        try:
            try:
                os.fchmod(fd, 0o644)               # the service umask is 077; readers are other local users
                view = memoryview(data)
                while view:
                    view = view[os.write(fd, view):]
            finally:
                os.close(fd)
            os.replace(self._tmp, self.path)       # atomic: readers see the old or the new file, never a mix
        except BaseException:
            try:
                os.unlink(self._tmp)
            except OSError:
                pass
            raise

    def _failed(self, why: str) -> None:
        self.failures += 1
        now = self.clock()
        if now - self._last_log >= self.LOG_EVERY:
            logs.event(logging.WARNING, 'status_publication_failed', file=self.path, reason=why,
                       consecutive=self.failures, suppressed=self._suppressed)
            self._last_log, self._suppressed = now, 0
        else:
            self._suppressed += 1


_OWN_PREFIX = b'{"schema":"cue.status"'


def _foreign(path: str) -> str | None:
    """Why `path` must not be overwritten (anything but a missing file or one of our own status messages)."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError as e:
        return f'cannot inspect {os.path.basename(path)}: {e.strerror or e}'
    if not stat.S_ISREG(st.st_mode):
        return f'{os.path.basename(path)} exists and is not a regular file'
    try:
        with open(path, 'rb') as f:
            head = f.read(len(_OWN_PREFIX))
    except OSError as e:
        return f'cannot read {os.path.basename(path)}: {e.strerror or e}'
    if head and head != _OWN_PREFIX[:len(head)]:
        return f'{os.path.basename(path)} exists and is not a Cue status file'
    return None


def target_problem(path: str, allow_non_volatile: bool = False, mounts: str = '/proc/mounts') -> str | None:
    """Why publication to `path` must be disabled, or None. The status file is rewritten several times a second, so it
    must be on volatile storage and must never replace an unrelated file. A filesystem that cannot be determined
    is NOT a reason to disable: publication is optional, so it proceeds (the caller logs the uncertainty)."""
    if not allow_non_volatile and is_volatile(path, mounts) is False:
        return 'not on volatile storage (tmpfs); use /run/cue or set status.allow_non_volatile for development only'
    return _foreign(path) or _foreign(path + '.tmp')


def preflight(path: str, allow_non_volatile: bool = False) -> str | None:
    """The complete status-specific preflight: None if publication may begin, otherwise the reason it must not."""
    problem = target_problem(path, allow_non_volatile)
    if problem is None and not allow_non_volatile and is_volatile(path) is None:
        logs.event(logging.WARNING, 'status_path_volatility_unknown', file=path,
                   detail='cannot tell whether the filesystem is volatile; publishing anyway')
    return problem


def is_volatile(path: str, mounts: str = '/proc/mounts') -> bool | None:
    """True if `path` lies on tmpfs/ramfs (nothing persistent is written), None if that cannot be determined."""
    try:
        target = os.path.realpath(os.path.dirname(path))
        best, fstype = '', None
        with open(mounts, encoding='utf-8', errors='replace') as f:
            for line in f:
                parts = line.split()
                if len(parts) < 3:
                    continue
                mp = parts[1].replace('\\040', ' ')
                if (target == mp or target.startswith(mp.rstrip('/') + '/')) and len(mp) >= len(best):
                    best, fstype = mp, parts[2]
        return None if fstype is None else fstype in ('tmpfs', 'ramfs')
    except OSError:
        return None
