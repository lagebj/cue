"""HID controller adapter (evdev): configured physical buttons -> existing application commands (ADR 0009-0012).

This module owns device discovery, identity, input synchronisation and press-edge detection. It holds no cue
rules: every press becomes CueApp.execute(<allowlisted command>), the same boundary the terminal uses, and the
outcome is whatever the cue engine decides. It never touches mpv, the setlist or the cache.

Safety properties (each is tested):
  * only a device matching the configured identity AND exposing every mapped key is ever read; unrelated
    keyboards/mice are neither opened nor logged; an ambiguous match reads nothing;
  * a session starts by discarding queued events and snapshotting held keys; a key held at connect, reconnect or
    resynchronisation is ignored until it is released, so recovery is never interpreted as an operator action;
  * only EV_KEY press edges (value 1) command; release, auto-repeat and duplicate presses never do;
  * SYN_DROPPED suppresses input until the next SYN_REPORT, then resynchronises from the kernel key state;
  * disconnect releases the handle and grab, reports status and keeps searching; it never touches playback.
"""
import errno
import logging
import os
import re
import select
import threading
import time
from dataclasses import dataclass, replace

from . import logs
from .app import CueApp
from .config import HID_COMMANDS, ControllerConfig
from .status import ControllerStatus

EV_SYN, EV_KEY = 0, 1
SYN_REPORT, SYN_DROPPED = 0, 3
POLL = 0.25  # seconds a blocked read waits before checking for shutdown


class DeviceGone(Exception):
    """The device was removed or its event stream is unusable."""


@dataclass(frozen=True)
class DeviceInfo:
    path: str
    name: str
    vendor: int
    product: int
    phys: str = ''
    uniq: str = ''

    def describe(self) -> str:
        return f'"{self.name}" {self.vendor:04x}:{self.product:04x}'


def _interface_of(phys: str) -> int | None:
    m = re.search(r'/input(\d+)$', phys or '')
    return int(m.group(1)) if m else None


# -- real evdev source ------------------------------------------------------------------------------------
def _read_attr(*parts: str) -> str | None:
    try:
        with open(os.path.join(*parts), encoding='utf-8', errors='replace') as f:
            return f.read().strip()
    except OSError:
        return None


class EvdevHandle:
    """An open event device. Wraps an evdev.InputDevice-compatible object (fd, read, active_keys, ...)."""

    def __init__(self, dev, info: DeviceInfo):
        self.dev, self.info, self._grabbed = dev, info, False

    def key_codes(self) -> set[int]:
        return set(self.dev.capabilities().get(EV_KEY, ()))

    def grab(self) -> None:
        self.dev.grab()
        self._grabbed = True

    def ungrab(self) -> None:
        if self._grabbed:
            self._grabbed = False
            self.dev.ungrab()

    def held_keys(self) -> set[int]:
        try:
            return set(self.dev.active_keys())
        except OSError as e:
            raise DeviceGone(str(e)) from e

    def read(self, timeout: float) -> list[tuple[int, int, int]]:
        try:
            ready, _, _ = select.select([self.dev.fd], [], [], timeout)
            if not ready:
                return []
            return [(e.type, e.code, e.value) for e in self.dev.read()]
        except BlockingIOError:
            return []
        except (OSError, ValueError) as e:  # ENODEV on removal; ValueError if the fd was closed
            raise DeviceGone(str(e)) from e

    def drain(self) -> None:
        while self.read(0):
            pass

    def close(self) -> None:
        try:
            self.ungrab()
        except OSError:
            pass  # the device may already be gone; closing the fd releases the grab anyway
        try:
            self.dev.close()
        except OSError:
            pass


class EvdevSource:
    """Lists input devices by identity from sysfs (readable by anyone, no device access needed) and opens
    only the ones the caller selects. Paths are injectable so tests run against a fake tree."""

    def __init__(self, sys_input='/sys/class/input', dev_input='/dev/input', factory=None):
        self.sys_input, self.dev_input, self._factory = sys_input, dev_input, factory

    def candidates(self) -> list[DeviceInfo]:
        try:
            entries = sorted(e for e in os.listdir(self.sys_input) if re.fullmatch(r'event\d+', e))
        except OSError:
            return []
        out = []
        for e in entries:
            base = os.path.join(self.sys_input, e, 'device')
            vid, pid = _read_attr(base, 'id', 'vendor'), _read_attr(base, 'id', 'product')
            if vid is None or pid is None:
                continue
            try:
                out.append(DeviceInfo(os.path.join(self.dev_input, e), _read_attr(base, 'name') or '',
                                      int(vid, 16), int(pid, 16), _read_attr(base, 'phys') or '',
                                      _read_attr(base, 'uniq') or ''))
            except ValueError:
                continue
        return out

    def open(self, info: DeviceInfo) -> EvdevHandle:
        if self._factory:
            return EvdevHandle(self._factory(info.path), info)
        import evdev  # deferred: python3-evdev is only needed when a controller is enabled
        return EvdevHandle(evdev.InputDevice(info.path), info)


# -- press-edge detection -----------------------------------------------------------------------------------
class PressTracker:
    """Turns raw EV_KEY values into intentional actions. `down` is every mapped key believed held, whether or
    not it produced a command: a key stays unarmed until its release is seen.

    press() returns None or one of
      'press'  an immediate button went down;
      'short'  a gesture button was released before `long_press` seconds;
      'long'   a gesture button was held `long_press` seconds (also returned by due(), exactly once per hold).
    Gesture timing uses a monotonic clock. A gesture can only start from a fresh press edge observed in a
    synchronised session, so a key held at connect/resync never starts one, and reset()/clear() cancel any
    gesture in progress."""

    def __init__(self, codes, gesture_codes=(), long_press: float = 1.5, clock=time.monotonic):
        self.codes = frozenset(codes)
        self.gestures = frozenset(gesture_codes) & self.codes
        self.long_press, self.clock = long_press, clock
        self.down: set[int] = set()
        self.started: dict[int, float] = {}   # gesture buttons down whose long press has not fired

    def reset(self, held) -> None:
        """(Re)synchronise: keys held right now are unarmed until released. Never yields a command."""
        self.down = set(held) & self.codes
        self.started.clear()

    def clear(self) -> None:
        self.down.clear()
        self.started.clear()

    def press(self, code: int, value: int) -> str | None:
        if code not in self.codes:
            return None
        if value == 0:
            self.down.discard(code)
            t = self.started.pop(code, None)
            if t is not None:
                return 'long' if self.clock() - t >= self.long_press else 'short'
        elif value == 1 and code not in self.down:
            self.down.add(code)
            if code in self.gestures:
                self.started[code] = self.clock()
            else:
                return 'press'
        return None  # auto-repeat (2), duplicate press, or a release of a button that is not mid-gesture

    def due(self) -> list[int]:
        """Gesture buttons whose long press threshold has just been reached (each reported once)."""
        now = self.clock()
        out = [c for c, t in self.started.items() if now - t >= self.long_press]
        for c in out:
            del self.started[c]
        return out

    def timeout(self, default: float) -> float:
        """How long a blocking read may wait before a long press falls due."""
        if not self.started:
            return default
        return min(default, max(0.001, min(self.started.values()) + self.long_press - self.clock()))


# -- the adapter ----------------------------------------------------------------------------------------------
def matches(i, d: DeviceInfo) -> bool:
    """Does the configured identity `i` select the input node `d`?"""
    return (d.vendor == i.vendor_id and d.product == i.product_id
            and (i.name is None or d.name == i.name) and (i.serial is None or d.uniq == i.serial)
            and (i.interface is None or _interface_of(d.phys) == i.interface))


def _key_name(code: int) -> str:
    try:
        from evdev import ecodes
        n = ecodes.KEY.get(code) or ecodes.BTN.get(code)
        return (n[0] if isinstance(n, list) else n) or f'code {code}'
    except Exception:
        return f'code {code}'


class Controller:
    def __init__(self, app: CueApp, cfg: ControllerConfig, source=None):
        assert cfg.enabled and cfg.device
        self.app, self.cfg, self.source = app, cfg, source or EvdevSource()
        self.commands = {m.code: m.command for m in cfg.mappings if m.command in HID_COMMANDS}
        self.long_commands = {m.code: m.long_command for m in cfg.mappings if m.long_command in HID_COMMANDS}
        self.labels = {m.code: m.label for m in cfg.mappings}
        self.tracker = PressTracker(self.commands, self.long_commands, cfg.long_press)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._status = ControllerStatus('searching', identity=cfg.device.describe())
        self._seen = False  # a device has been connected in this run
        self._lock = threading.Lock()

    # -- lifecycle ---------------------------------------------------------------------------------------------
    def start(self) -> None:
        logs.event(logging.INFO, 'controller_searching', identity=self._status.identity,
                   exclusive=self.cfg.exclusive, keys=len(self.commands))
        self.app.set_controller_status(self._status)
        self._thread = threading.Thread(target=self._run, name='cue-controller', daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        """Ends discovery and input. Never called with the app lock held; the worker releases the device."""
        self._stop.set()
        t = self._thread
        if t and t is not threading.current_thread():
            t.join(timeout)
            if t.is_alive():
                logs.event(logging.ERROR, 'controller_stop_timeout')

    @property
    def status(self) -> ControllerStatus:
        with self._lock:
            return self._status

    def _set(self, state: str, detail: str | None = None, device: str | None = None, **extra) -> None:
        with self._lock:
            new = replace(self._status, state=state, detail=detail, device=device, **extra)
            changed = (new.state, new.detail, new.device) != (self._status.state, self._status.detail,
                                                              self._status.device)
            self._status = new
        if changed:
            bad = state in ('permission_denied', 'ambiguous', 'grab_failed', 'sync_lost', 'error')
            logs.event(logging.WARNING if bad else logging.INFO, 'controller_' + state, detail=detail,
                       device=device, identity=new.identity)
        self.app.set_controller_status(new)

    # -- worker --------------------------------------------------------------------------------------------------
    def _run(self) -> None:
        while not self._stop.is_set():
            handle = None
            try:
                handle = self._attach()
                if handle:
                    self._serve(handle)
            except Exception as ex:  # a worker fault must never end the application
                logging.getLogger('cue').exception('controller worker failed')
                self._set('error', f'controller worker failed: {ex}')
            finally:
                if handle:
                    self._release(handle)
            self._stop.wait(self.cfg.reconnect_interval)
        logs.event(logging.INFO, 'controller_stopped')

    def _matches(self, d: DeviceInfo) -> bool:
        return matches(self.cfg.device, d)

    def _absent(self, detail: str | None = None) -> None:
        self._set('disconnected' if self._seen else 'searching', detail)

    def _attach(self):
        """Select exactly one device or none. Unrelated devices are never opened."""
        try:
            matched = [d for d in self.source.candidates() if self._matches(d)]
        except Exception as ex:
            self._set('error', f'device discovery failed: {ex}')
            return None
        if not matched:
            self._absent()
            return None
        opened, denied = [], []
        for d in matched:
            try:
                h = self.source.open(d)
            except PermissionError:
                denied.append(d)
                continue
            except OSError as ex:
                if ex.errno != errno.ENOENT:
                    logs.event(logging.WARNING, 'controller_open_failed', device=d.describe(), reason=str(ex))
                continue  # vanished between listing and opening
            try:
                ok = set(self.commands) <= h.key_codes()
            except Exception:
                ok = False
            if ok:
                opened.append(h)
            else:
                h.close()
        if not denied and len(opened) == 1:
            return opened[0]
        for h in opened:
            h.close()
        if denied:
            self._set('permission_denied', f'no permission to read {denied[0].path}; install the udev rule '
                      '(docs/CONTROLLER.md)', denied[0].describe())
        elif opened:
            self._set('ambiguous', f'{len(opened)} devices match the configured identity '
                      f'({", ".join(h.info.path for h in opened)}); add device.interface, device.name or device.serial')
        else:
            self._absent('a device with the configured id is present but lacks the mapped keys')
        return None

    def _serve(self, h) -> None:
        desc = h.info.describe()
        self._seen = True
        self._set('connected', device=desc)
        if self.cfg.exclusive:
            try:
                h.grab()
            except OSError as ex:
                self._set('grab_failed', f'cannot take exclusive access ({ex.strerror or ex}); '
                          'another process or Cue instance may hold it', desc)
                return
        else:
            logs.event(logging.WARNING, 'controller_not_exclusive', device=desc)
        try:
            h.drain()                     # nothing queued before this point may act
            self.tracker.reset(h.held_keys())  # buttons already down are unarmed until released
        except DeviceGone as ex:
            self._lost(desc, ex)
            return
        self._set('ready', device=desc)
        dropping = False
        while not self._stop.is_set():
            try:
                for code in self.tracker.due():
                    self._issue(code, 'long')
                events = h.read(self.tracker.timeout(POLL))
                for etype, code, value in events:
                    if etype == EV_SYN:
                        if code == SYN_DROPPED:
                            dropping = True
                            self.tracker.clear()
                            self._set('sync_lost', 'input events were dropped; ignoring input until resynchronised',
                                      desc)
                        elif code == SYN_REPORT and dropping:
                            dropping = False
                            self.tracker.reset(h.held_keys())
                            self._set('ready', device=desc)
                            logs.event(logging.INFO, 'controller_resynchronised', device=desc)
                    elif etype == EV_KEY and not dropping:
                        self._key(code, value)
            except DeviceGone as ex:
                self._lost(desc, ex)
                return

    def _lost(self, desc: str, ex: Exception) -> None:
        self.tracker.clear()
        self._set('disconnected', 'device removed or unreadable', None)
        logs.event(logging.INFO, 'controller_lost', device=desc, reason=str(ex))

    def _key(self, code: int, value: int) -> None:
        logs.event(logging.DEBUG, 'controller_raw', code=code, value=value)
        if value == 1 and code not in self.labels:
            # Visible at INFO so "keyboard sends nothing" differs from "wrong key"; never issues a command.
            logs.event(logging.INFO, 'controller_key_unmapped', code=code, key=_key_name(code))
        kind = self.tracker.press(code, value)
        if kind:
            self._issue(code, kind)

    def _issue(self, code: int, kind: str) -> None:
        command = self.long_commands[code] if kind == 'long' else self.commands[code]
        if command not in HID_COMMANDS:  # defence in depth; config validation already guarantees this
            logs.event(logging.ERROR, 'controller_command_refused', command=command)
            return
        try:
            out = self.app.execute(command)
        except Exception:
            logging.getLogger('cue').exception('command failed')
            return
        logs.event(logging.INFO, 'controller_command', key=self.labels[code], gesture=kind, command=command.upper(),
                   accepted=out.accepted, message=out.message)
        with self._lock:
            self._status = replace(self._status, last_command=command.upper(), last_accepted=out.accepted)
            st = self._status
        self.app.set_controller_status(st)

    def _release(self, h) -> None:
        self.tracker.clear()
        try:
            h.close()
        finally:
            logs.event(logging.INFO, 'controller_released', device=h.info.describe())
