"""The display adapter: sample the status file, validate it, forward the latest valid state over the accessory link.

One synchronous loop, no queue and no history: each cycle reads the file anew, feeds the same `StatusLink` the
terminal dashboard uses (same-host mode: the adapter and Cue share a clock) and sends at most ONE frame. A write
that cannot complete within its deadline ends the connection; the next connection starts from the then-current
state, so a slow or dead display can never make the adapter accumulate anything.

What is sent:
* STATUS: the publisher's own bytes, only when the link is live (or the final shutting_down message) and the
  (instance, seq) is new. Nothing is re-stamped; a stale or replayed file is never sent as if it were fresh.
* NOTICE: a short fixed text when there is nothing valid to send (waiting, stale, invalid, incompatible), when the
  reason changes and then once a second, so a display that attaches late learns why.
"""
import logging
import os
import stat
import threading
import time

from .. import logs
from ..presentation import INCOMPATIBLE, INVALID, LIVE, MAX_BYTES, SHUTDOWN, STALE, WAITING, StatusLink, View, decode
from . import protocol
from .aoa import ACCESSORY_PIDS, GOOGLE_VID, DeviceRef, Endpoint, UsbFailure, UsbSystem, negotiate
from .config import DisplayConfig

RETRY_MIN, RETRY_MAX = 0.5, 5.0          # seconds between connection attempts (doubling, bounded)
WRITE_TIMEOUT = 1.0                      # a frame must be fully written within this
CONTROL_TIMEOUT_MS = 1000
REENUMERATION_TIMEOUT = 8.0              # after START the accessory-mode device must appear at the same port
NOTICE_PERIOD = 1.0
LOG_REPEAT = 30.0                        # the same condition is logged at most this often
_NOTICE_DETAIL = {WAITING: 'no status from Cue yet', STALE: 'no fresh heartbeat from Cue'}


def read_status_file(path: str) -> bytes | None:
    """Fresh read of the file: at most MAX_BYTES + 1 bytes; None if absent; OSError for anything unreadable.
    A symlink or non-regular file is refused rather than followed (the publisher never creates one)."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except (FileNotFoundError, NotADirectoryError):
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError('not a regular file')
        return os.read(fd, MAX_BYTES + 1)
    finally:
        os.close(fd)


class DisplayAdapter:
    def __init__(self, cfg: DisplayConfig, usb: UsbSystem, *, clock=time.monotonic, sleep=time.sleep,
                 reader=read_status_file):
        self.cfg, self.usb, self.clock, self.sleep, self.reader = cfg, usb, clock, sleep, reader
        self.link = StatusLink(same_host=True, clock=clock)
        self.endpoint: Endpoint | None = None
        self.locked_port: str | None = None      # physical port of the device we negotiated with (this process)
        self._last_sent: tuple[str, int] | None = None
        self._last_notice: tuple[str, str] | None = None
        self._last_notice_at = 0.0
        self._retry = RETRY_MIN
        self._next_attempt = 0.0
        self.should_stop = lambda: False         # set by run(): a pending shutdown ends any bounded wait at once
        self._logged: dict[str, tuple[tuple, float]] = {}
        self.stats = {'status': 0, 'notice': 0, 'connects': 0, 'failures': 0}

    # -- the loop ------------------------------------------------------------------------------------
    def tick(self) -> float:
        """One cycle: read, validate, connect if needed, send at most one frame. -> seconds until the next cycle."""
        if self.endpoint is None and self.clock() >= self._next_attempt:
            self._connect()          # may wait (bounded) for re-enumeration, so the status is sampled only afterwards
        try:
            raw = self.reader(self.cfg.status_file)
            view = self.link.update(raw, self.clock())
        except OSError:
            raw = None
            view = self.link.unreadable('status file cannot be read')
        if self.endpoint is not None:
            self._deliver(view, raw)
        return self.cfg.interval

    def run(self, stop: threading.Event) -> None:
        """Until `stop` is set. Everything except a missing USB backend is retried with bounded delays."""
        self.sleep, self.should_stop = stop.wait, stop.is_set
        try:
            while not stop.is_set():
                try:
                    self.tick()
                except UsbFailure as e:
                    if e.kind == 'nobackend':
                        raise
                    self._drop(e)
                except Exception as e:     # the adapter keeps running; Cue is unaffected by anything here
                    self._drop(UsbFailure('io', f'internal error {type(e).__name__}'))
                stop.wait(self.cfg.interval)
        finally:
            self.close()

    def close(self) -> None:
        """Release only what this process opened. Nothing is reset, unbound or detached."""
        if self.endpoint is not None:
            self.endpoint.close()
            self.endpoint = None

    # -- delivery ------------------------------------------------------------------------------------
    def _deliver(self, view: View, raw: bytes | None) -> None:
        frame = sent = None
        now = self.clock()
        if view.link in (LIVE, SHUTDOWN) and view.payload is not None and raw is not None:
            msg = decode(raw)[0]
            key = (view.payload['app']['instance'], view.payload['seq'])
            # only the message the link just accepted: a duplicate, reordered or replayed file never matches
            if msg is not None and (msg['app']['instance'], msg['seq']) == key and key != self._last_sent:
                frame, sent = protocol.encode(protocol.T_STATUS, raw), ('status', key)
        elif view.link in (WAITING, STALE, INVALID, INCOMPATIBLE):
            detail = _NOTICE_DETAIL.get(view.link) or (view.note or view.link)
            nkey = (view.link, detail)
            if nkey != self._last_notice or now - self._last_notice_at >= NOTICE_PERIOD:
                frame, sent = protocol.notice(view.link, detail), ('notice', nkey)
        if frame is None:
            return
        try:
            self._write_all(frame)
        except UsbFailure as e:
            self._drop(e)
            return
        if sent[0] == 'status':
            self._last_sent = sent[1]
            self.stats['status'] += 1
        else:
            self._last_notice, self._last_notice_at = sent[1], now
            self.stats['notice'] += 1
        self._retry = RETRY_MIN          # a completed write proves the link; the next failure starts from the minimum

    def _write_all(self, frame: bytes) -> None:
        """Partial writes continue; the whole frame must be out within WRITE_TIMEOUT or the connection is dropped
        (a frame cut short would corrupt the stream, so it is never continued on a later cycle)."""
        deadline = self.clock() + WRITE_TIMEOUT
        offset = 0
        while offset < len(frame):
            remaining = deadline - self.clock()
            if remaining <= 0:
                raise UsbFailure('timeout', 'write deadline exceeded')
            written = self.endpoint.write(frame[offset:], max(1, int(remaining * 1000)))
            if written <= 0:
                raise UsbFailure('io', 'the link accepted no data')
            offset += written

    def _drop(self, failure: UsbFailure) -> None:
        self.stats['failures'] += 1
        self.close()
        self._last_sent = self._last_notice = None
        self._next_attempt = self.clock() + self._retry
        self._note('link', logging.WARNING, 'display_disconnected', failure.kind, kind=failure.kind,
                   detail=failure.detail, retry_in=self._retry)
        self._retry = min(RETRY_MAX, self._retry * 2)

    # -- device selection ----------------------------------------------------------------------------
    def _connect(self) -> None:
        try:
            self._connect_unchecked()
        except UsbFailure as e:
            if e.kind == 'nobackend':
                raise
            self.stats['failures'] += 1
            self._next_attempt = self.clock() + self._retry
            self._note('connect', logging.WARNING, 'display_connect_failed', e.kind, kind=e.kind, detail=e.detail,
                       retry_in=self._retry)
            self._retry = min(RETRY_MAX, self._retry * 2)

    def _wait_later(self, key, name: str, **fields) -> None:
        """Nothing safe to connect to yet: not a failure; retried with the same bounded delays."""
        self._next_attempt = self.clock() + self._retry
        self._retry = min(RETRY_MAX, self._retry * 2)
        self._note('connect', logging.INFO, name, key, **fields)

    def _accessories_at(self, port: str) -> list[DeviceRef]:
        found = self.usb.find(GOOGLE_VID, ACCESSORY_PIDS)
        mine = [d for d in found if d.port_path == port]
        for d in found:
            if d not in mine:
                d.release()
        return mine

    def _candidates(self) -> list[DeviceRef]:
        """Normal-mode devices matching the configured ids AND serial / port. Only these may receive AOA requests."""
        out = []
        for d in self.usb.find(self.cfg.vendor_id, (self.cfg.product_id,)):
            if self.cfg.usb_port is not None and d.port_path != self.cfg.usb_port:
                d.release()
                continue
            if self.cfg.serial is not None:
                try:
                    ok = d.serial() == self.cfg.serial
                except UsbFailure as e:
                    self._note('serial', logging.WARNING, 'display_serial_unreadable', e.kind, kind=e.kind)
                    ok = False
                if not ok:
                    d.release()
                    continue
            out.append(d)
        return out

    def _connect_unchecked(self) -> None:
        # 1. a device already in accessory mode at the port we know (configured, or negotiated in this process)
        target = self.cfg.usb_port or self.locked_port
        if target is not None:
            acc = self._accessories_at(target)
            if len(acc) == 1:
                return self._open(acc[0])
            for d in acc:
                d.release()
            if acc:
                return self._wait_later(('ambiguous-acc', target), 'display_ambiguous', port=target,
                                        reason='several accessory-mode devices at one port')
        # 2. a configured device in normal mode: the only kind that may be negotiated with
        cands = self._candidates()
        if not cands:
            others = self.usb.find(GOOGLE_VID, ACCESSORY_PIDS) if target is None else []
            for d in others:
                d.release()
            if others:
                return self._wait_later('uncorrelated', 'display_accessory_uncorrelated',
                                        hint='an accessory-mode device is present but cannot be tied to the configured '
                                             'display; set display.usb_port or replug the display')
            return self._wait_later('absent', 'display_absent', device=self.cfg.describe())
        if len(cands) > 1:
            ports = sorted(str(d.port_path) for d in cands)
            for d in cands:
                d.release()
            return self._wait_later(('ambiguous', tuple(ports)), 'display_ambiguous', matches=len(ports), ports=ports,
                                    reason='several devices match; set display.serial or display.usb_port. Nothing was sent')
        dev = cands[0]
        try:
            if dev.port_path is None:
                raise UsbFailure('protocol', 'the selected device has no stable port path to correlate its re-enumeration')
            version = negotiate(dev, CONTROL_TIMEOUT_MS)
            self.locked_port = dev.port_path
        finally:
            dev.release()
        self._note('negotiated', logging.INFO, 'display_aoa_started', version, protocol=version, port=self.locked_port)
        # 3. wait (bounded) for the same port to show the accessory-mode device
        deadline = self.clock() + REENUMERATION_TIMEOUT
        while True:
            acc = self._accessories_at(self.locked_port)
            if len(acc) == 1:
                return self._open(acc[0])
            for d in acc:
                d.release()
            if self.should_stop():
                raise UsbFailure('io', 'shutting down')
            if acc or self.clock() >= deadline:
                raise UsbFailure('timeout', 'the display did not re-enumerate in accessory mode at its port')
            self.sleep(0.2)

    def _open(self, dev: DeviceRef) -> None:
        try:
            self.endpoint = dev.open_accessory()
        finally:
            dev.release()
        self.stats['connects'] += 1
        self._last_sent = self._last_notice = None
        self._note('link', logging.INFO, 'display_connected', 'up', port=self.locked_port or self.cfg.usb_port)

    # -- bounded logging -----------------------------------------------------------------------------
    def _note(self, channel: str, level: int, name: str, key=None, **fields) -> None:
        """Log when the condition on this channel changes, otherwise at most every LOG_REPEAT seconds."""
        now = self.clock()
        ident = (name, str(key))
        last = self._logged.get(channel)
        if last is not None and last[0] == ident and now - last[1] < LOG_REPEAT:
            return
        self._logged[channel] = (ident, now)
        logs.event(level, name, **fields)
