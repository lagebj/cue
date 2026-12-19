"""Operational status publisher: one daemon thread, one atomically replaced file (ADR 0015).

Design rules (docs/DISPLAY.md): it only READS immutable snapshots, takes the application lock for the snapshot
copy alone (bounded wait; serialization and every filesystem call happen outside it), never queues, never waits
for or hears from a consumer, and can fail or stall without touching playback. If the application cannot deliver
a snapshot, nothing is written, so the file goes stale instead of showing an old state as fresh.
"""
import logging
import os
import threading
import time
import uuid

from . import contract, logs


class StatusPublisher:
    LOCK_WAIT = 0.5        # longest the application lock is awaited for one snapshot
    LOG_EVERY = 30.0       # failures are logged at most this often (first one immediately)

    def __init__(self, app, path: str, version: str, interval: float = 0.25, clock=time.monotonic):
        self.app, self.path, self.version, self.interval, self.clock = app, path, version, interval, clock
        self.instance = uuid.uuid4().hex          # new on every application start
        self.lifecycle = 'initialising'
        self.seq = 0
        self.failures = 0                         # consecutive failed publications
        self._tmp = path + '.tmp'                 # one fixed name: a failed write can never accumulate files
        self._gate = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_log = float('-inf')
        self._suppressed = 0

    # -- lifecycle ------------------------------------------------------------------------
    def start(self) -> None:
        """Publish the initial snapshot synchronously (so it exists as soon as startup begins), then heartbeat."""
        self.publish_once()
        self._thread = threading.Thread(target=self._run, name='status-publisher', daemon=True)
        self._thread.start()

    def set_lifecycle(self, lifecycle: str) -> None:
        assert lifecycle in contract.LIFECYCLES
        self.lifecycle = lifecycle
        self.publish_once()   # a lifecycle change is visible at once, not at the next heartbeat

    def stop(self) -> None:
        """Final snapshot with lifecycle shutting_down (never operational), then stop the thread."""
        self._stop.set()
        if self._thread:
            self._thread.join(2)
        self.lifecycle = 'shutting_down'
        self.publish_once()

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self.publish_once()
            except Exception:                      # nothing may end the heartbeat thread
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
