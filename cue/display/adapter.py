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
        self._acc_serial: str | None = None      # serial the accessory-mode device presented when we opened it (if any)
        self._acc_key: tuple[str, int] | None = None   # (instance, seq) of the snapshot the status link last ACCEPTED
        self._acc_raw: bytes | None = None             # exactly the bytes of that accepted snapshot
        self._last_sent: tuple[str, int] | None = None
        self._last_notice: tuple[str, str] | None = None
        self._last_notice_at = 0.0
        self._retry = RETRY_MIN
        self._next_attempt = 0.0
        self._verified_here = False              # this process negotiated with a device that passed the configured checks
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
        self._remember_accepted(view, raw)
        if self.endpoint is not None:
            self._deliver(view)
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
    def _remember_accepted(self, view: View, raw: bytes | None) -> None:
        """Keep the bytes of the snapshot the link ACCEPTED, and only those. An accepted snapshot is the first message of a
        new (instance, seq); a later file with the same identifiers but other content is not accepted by the link (a
        duplicate changes nothing), so it can never replace these bytes."""
        if view.payload is None or raw is None:
            return
        key = (view.payload['app']['instance'], view.payload['seq'])
        if key == self._acc_key:
            return
        msg = decode(raw)[0]
        if msg == view.payload:              # this very read is what the link just accepted
            self._acc_key, self._acc_raw = key, raw

    def _deliver(self, view: View) -> None:
        frame = sent = None
        now = self.clock()
        if view.link in (LIVE, SHUTDOWN) and self._acc_raw is not None and self._acc_key != self._last_sent:
            # the accepted snapshot is sent while the link still judges it fresh, also after a reconnect or a failed
            # write: what is forwarded is always a genuinely accepted message, never a different file with equal ids
            if view.payload is not None and (view.payload['app']['instance'], view.payload['seq']) == self._acc_key:
                frame, sent = protocol.encode(protocol.T_STATUS, self._acc_raw), ('status', self._acc_key)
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

    def _accessories_at_port(self) -> list[DeviceRef]:
        """Accessory-mode devices at THE configured port; everything elsewhere is released unopened and ignored."""
        found = self.usb.find(GOOGLE_VID, ACCESSORY_PIDS)
        mine = [d for d in found if d.port_path == self.cfg.usb_port]
        for d in found:
            if d not in mine:
                d.release()
        return mine

    def _candidates(self) -> list[DeviceRef]:
        """Normal-mode devices matching the configured ids, AT the configured port, and the serial when one is
        configured. Only these may receive AOA requests."""
        out = []
        for d in self.usb.find(self.cfg.vendor_id, (self.cfg.product_id,)):
            if d.port_path != self.cfg.usb_port:
                d.release()
                continue
            if self.cfg.serial is not None:
                try:
                    ok = d.serial() == self.cfg.serial
                except UsbFailure as e:
                    self._note('serial', logging.WARNING, 'display_serial_unreadable', e.kind, kind=e.kind)
                    ok = False
                if not ok:
                    self._note('serial', logging.WARNING, 'display_serial_mismatch', d.port_path, port=d.port_path)
                    d.release()
                    continue
            out.append(d)
        return out

    def _accessory_identity_ok(self, dev: DeviceRef) -> tuple[bool, str | None]:
        """Trust in accessory mode. Android need not present the same serial as in normal mode, so the physical port is
        the pairing boundary; a serial is checked whenever one can be read: the configured one, else the one seen when
        this process last opened the display. A configured serial that cannot be read in accessory mode fails closed
        unless this process itself negotiated with a device that passed the serial check in normal mode."""
        try:
            seen = dev.serial()
        except UsbFailure:
            seen = None
        expected = self.cfg.serial or self._acc_serial
        if seen is not None and expected is not None and seen != expected:
            return False, seen
        if seen is None and self.cfg.serial is not None and not self._verified_here:
            return False, None
        return True, seen

    def _connect_unchecked(self) -> None:
        # 1. a device already in accessory mode at the configured port
        acc = self._accessories_at_port()
        if len(acc) == 1:
            return self._adopt(acc[0])
        for d in acc:
            d.release()
        if acc:
            return self._wait_later(('ambiguous-acc',), 'display_ambiguous', port=self.cfg.usb_port,
                                    reason='several accessory-mode devices at one port')
        if self._verified_here:                      # the display we negotiated with is gone: a replacement must start over
            self._verified_here, self._acc_serial = False, None
        # 2. a configured device in normal mode at the configured port: the only kind that may be negotiated with
        cands = self._candidates()
        if not cands:
            return self._wait_later('absent', 'display_absent', device=self.cfg.describe())
        if len(cands) > 1:                           # cannot happen at one port; fail closed if it somehow does
            for d in cands:
                d.release()
            return self._wait_later('ambiguous', 'display_ambiguous', matches=len(cands), reason='several devices match; nothing was sent')
        dev = cands[0]
        try:
            version = negotiate(dev, CONTROL_TIMEOUT_MS)
        finally:
            dev.release()
        self._verified_here = True
        self._note('negotiated', logging.INFO, 'display_aoa_started', version, protocol=version, port=self.cfg.usb_port)
        # 3. wait (bounded) for the same port to show the accessory-mode device
        deadline = self.clock() + REENUMERATION_TIMEOUT
        while True:
            acc = self._accessories_at_port()
            if len(acc) == 1:
                return self._adopt(acc[0])
            for d in acc:
                d.release()
            if self.should_stop():
                raise UsbFailure('io', 'shutting down')
            if acc or self.clock() >= deadline:
                raise UsbFailure('timeout', 'the display did not re-enumerate in accessory mode at its port')
            self.sleep(0.2)

    def _adopt(self, dev: DeviceRef) -> None:
        ok, seen = self._accessory_identity_ok(dev)
        if not ok:
            dev.release()
            self._wait_later(('identity', seen), 'display_accessory_identity_mismatch', port=self.cfg.usb_port,
                             reason='the accessory-mode device at the display port does not match the configured serial; '
                                    'it was not opened')
            return
        self._open(dev, seen)

    def _open(self, dev: DeviceRef, seen: str | None) -> None:
        """On success the endpoint owns the claimed interface and the device handle; on failure everything is released."""
        try:
            self.endpoint = dev.open_accessory()
        except BaseException:
            dev.release()
            raise
        self._acc_serial = seen if seen is not None else self._acc_serial
        self.stats['connects'] += 1
        self._last_sent = self._last_notice = None
        self._note('link', logging.INFO, 'display_connected', 'up', port=self.cfg.usb_port)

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
