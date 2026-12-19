"""USB audio interface discovery and resolution (ADR 0013).

Reads only kernel-provided ALSA/sysfs information (/proc/asound, /sys/class/sound); no desktop audio
server, vendor SDK or interface-specific logic. The interface is a replaceable component: it is
identified by its stable ALSA card id and resolved to an explicit playback target each time, never by a
volatile card number that is persisted. There is no fallback to onboard, HDMI or any default output.
"""
import errno
import logging
import os
import re
import threading
from dataclasses import dataclass

from . import logs
from .config import AudioConfig
from .status import AudioStatus

_CARD = re.compile(r'^card(\d+)$')
_PCM = re.compile(r'^pcm(\d+)p$')


@dataclass(frozen=True)
class UsbInterface:
    card_id: str       # stable ALSA id, e.g. "iD4" (unique among present cards)
    card: int          # current volatile index (informational only)
    usb_id: str | None
    device: int        # primary playback PCM device number

    @property
    def target(self) -> str:
        # plughw lets ALSA convert rate/format/channels; the card is addressed by id, not index
        return f'plughw:CARD={self.card_id},DEV={self.device}'


class InspectionError(OSError):
    """The ALSA tree could not be read for a reason other than absence (e.g. EIO, EMFILE, ENOMEM, EACCES).
    That is not evidence that any interface was removed."""


def _absent(e: OSError) -> bool:
    return e.errno in (errno.ENOENT, errno.ENOTDIR, errno.ENODEV)


def _read(*parts: str) -> str | None:
    """None only when the entry does not exist; any other failure raises InspectionError."""
    try:
        with open(os.path.join(*parts), encoding='utf-8', errors='replace') as f:
            return f.read().strip()
    except OSError as e:
        if _absent(e):
            return None
        raise InspectionError(e.errno, f'{e.strerror}: {os.path.join(*parts)}') from e


def discover_usb_interfaces(proc: str = '/proc/asound', sys_sound: str = '/sys/class/sound') -> list[UsbInterface]:
    """Best-effort listing for diagnostics: an unreadable tree is reported as no interfaces.
    Playback decisions use AudioResolver, which distinguishes 'absent' from 'cannot inspect'."""
    try:
        return _discover(proc, sys_sound)
    except InspectionError:
        return []


def _discover(proc: str, sys_sound: str) -> list[UsbInterface]:
    """Eligible interfaces: USB-attached cards that expose at least one playback PCM.
    One entry per physical card however many playback endpoints it has (primary = lowest device number).
    Raises InspectionError when the tree cannot be read (as opposed to being empty or missing)."""
    try:
        names = os.listdir(proc)
    except OSError as e:
        if _absent(e):
            return []   # no sound subsystem: genuinely nothing connected
        raise InspectionError(e.errno, f'{e.strerror}: {proc}') from e
    found = []
    for name in sorted(names):
        m = _CARD.match(name)
        if not m:
            continue
        base = os.path.join(proc, name)
        card_id = _read(base, 'id')
        if not card_id:
            continue
        usb_id = _read(base, 'usbid')
        if usb_id is None:  # not the USB-audio driver's proc entry: fall back to the sysfs device path
            try:
                # strict: the default realpath() swallows lstat/readlink errors and returns a guessed path
                real = os.path.realpath(os.path.join(sys_sound, name, 'device'), strict=True)
            except OSError as e:
                if _absent(e):
                    continue    # no sysfs device entry: not demonstrably a USB card
                raise InspectionError(e.errno, f'{e.strerror}: {os.path.join(sys_sound, name)}') from e
            if '/usb' not in real:
                continue
        try:
            pcms = sorted(int(x.group(1)) for x in (_PCM.match(e) for e in os.listdir(base)) if x)
        except OSError as e:
            if _absent(e):
                continue    # card removed while scanning
            raise InspectionError(e.errno, f'{e.strerror}: {base}') from e
        if not pcms:
            continue  # capture-only or MIDI-only
        found.append(UsbInterface(card_id, int(m.group(1)), usb_id, pcms[0]))
    return found


class AudioResolver:
    """Turns the audio configuration into the output to use right now. Cheap enough to call per command."""

    def __init__(self, cfg: AudioConfig, proc: str = '/proc/asound', sys_sound: str = '/sys/class/sound'):
        self.cfg, self.proc, self.sys_sound = cfg, proc, sys_sound

    @property
    def auto(self) -> bool:
        return self.cfg.backend == 'alsa' and self.cfg.selection == 'auto_usb'

    def resolve(self) -> AudioStatus:
        if self.cfg.backend != 'alsa':
            return AudioStatus('null', 'null_sink', 'null audio output (development)')
        if not self.auto:
            dev = self.cfg.device
            return AudioStatus('ready', 'explicit', f'explicit device {dev}',
                               dev if dev.startswith('alsa/') else 'alsa/' + dev)
        try:
            found = _discover(self.proc, self.sys_sound)
        except InspectionError as e:
            # Not proof of removal: GO stays refused (the output cannot be verified) but a running session is
            # left alone; a genuinely lost interface still ends it through its own mpv process or a later
            # successful reading that no longer lists it.
            return AudioStatus('unavailable', 'auto_usb', f'cannot inspect ALSA devices ({e.strerror or e})',
                               indeterminate=True)
        ids = tuple(i.card_id for i in found)
        if not found:
            return AudioStatus('unavailable', 'auto_usb', 'no USB audio playback interface connected')
        if len(found) > 1:
            return AudioStatus('ambiguous', 'auto_usb',
                               'several USB audio interfaces connected (' + ', '.join(ids) +
                               '); connect only one or configure audio.selection explicit',
                               interfaces=ids)
        i = found[0]
        return AudioStatus('ready', 'auto_usb', f'USB interface {i.card_id} ({i.usb_id or "usb"}) -> {i.target}',
                           'alsa/' + i.target, i.card_id, ids)

    def gate(self) -> str | None:
        """None if GO may start; otherwise the reason it is rejected (before any state change)."""
        st = self.resolve()
        return None if st.state in ('ready', 'null') else f'GO rejected: audio output {st.state}: {st.detail}'


class AudioMonitor:
    """Polls the resolver, publishes availability and aborts active playback if its interface disappears.
    Never starts playback."""

    def __init__(self, app, resolver: AudioResolver, player, interval: float = 1.0):
        self.app, self.resolver, self.player, self.interval = app, resolver, player, interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last: tuple | None = None

    def poll(self) -> AudioStatus:
        st = self.resolver.resolve()
        key = (st.state, st.device, st.interfaces, st.indeterminate)
        if key != self._last:
            level = logging.INFO if st.state in ('ready', 'null') else logging.WARNING
            logs.event(level, 'audio_status', state=st.state, selection=st.selection, device=st.device,
                       interface=st.interface, interfaces=','.join(st.interfaces), detail=st.detail)
            self._last = key
            self.app.set_audio_status(st)
        if not st.indeterminate:
            self.player.audio_changed(st)
        return st

    def start(self) -> None:
        self.poll()  # synchronous first reading so the very first status is accurate
        self._thread = threading.Thread(target=self._run, name='audio-monitor', daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self.poll()
            except Exception:
                logging.getLogger('cue').exception('audio monitor failed')

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(2)
