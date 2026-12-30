"""Read-only USB audio device discovery and identity evidence (investigation I02).

It reads ONLY kernel text files (`/proc/asound`, `/sys/class/sound` and the USB device directory they link to). It never opens a
PCM device, never writes, never sounds anything and never uses a sound server. The three classes of capability knowledge stay apart:

* REPORTED  - what the kernel text says (this module produces only this level);
* OPENED    - a stream was successfully opened with these parameters (`output.py`, operator-run);
* VERIFIED  - a person or instrument confirmed the physical output (`mapping.py`, operator-run).

A fact that cannot be read is `None` (UNKNOWN) and stays unknown: it is never defaulted, guessed or filled from a model name.
There is no default device and no fallback: selection is by an exact ALSA card id, refused when absent or ambiguous.
"""
import errno
import os
import re
from dataclasses import dataclass, field

from cue.status import AudioStatus

_CARD = re.compile(r'^card(\d+)$')
_PCM_P = re.compile(r'^pcm(\d+)p$')
_STREAM = re.compile(r'^stream(\d+)$')
_CARDS_HEAD = re.compile(r'^\s*(\d+)\s+\[(.*?)\s*\]:\s*(.*)$')
_AT = re.compile(r'\bat\s+(usb-[^\s,]+)')
_KV = re.compile(r'^\s*([A-Za-z ]+?):\s*(.*)$')

REPORTED = 'reported'


class DiscoveryUnreadable(OSError):
    """A tree could not be read for a reason other than absence: NOT evidence that no device exists."""


def _absent(e: OSError) -> bool:
    return e.errno in (errno.ENOENT, errno.ENOTDIR, errno.ENODEV)


def _read(*parts) -> str | None:
    p = os.path.join(*parts)
    try:
        with open(p, encoding='utf-8', errors='replace') as f:
            return f.read(65536).strip()
    except OSError as e:
        if _absent(e):
            return None
        raise DiscoveryUnreadable(e.errno, f'{e.strerror}: {p}') from e


@dataclass(frozen=True)
class Altset:
    """One REPORTED playback alternate setting of the USB audio stream interface."""
    format: str | None
    channels: int | None
    rates: tuple
    channel_map: str | None
    level: str = REPORTED


@dataclass(frozen=True)
class PcmEndpoint:
    device: int
    name: str | None
    in_use: bool | None            # None = unknown; True = the kernel reports the substream open (the Cue service may hold it)


@dataclass(frozen=True)
class DeviceRecord:
    card_id: str                   # the stable ALSA id the existing Cue discovery uses (ADR 0013)
    card_index: int                # volatile: informational only
    long_name: str | None
    usb_id: str | None             # vendor:product, as reported
    serial: str | None             # None = UNKNOWN (many interfaces report none)
    usb_path: str | None           # the port path the card is plugged into, e.g. usb-0000:00:14.0-1
    pcms: tuple
    altsets: tuple
    warnings: tuple = ()

    @property
    def identity_strength(self) -> str:
        if self.usb_id and self.serial:
            return 'serial'
        if self.usb_id and self.usb_path:
            return 'port'          # stable only while the same port is used
        return 'model-only' if self.usb_id else 'none'

    @property
    def identity_key(self) -> str | None:
        s = self.identity_strength
        if s == 'serial':
            return f'{self.usb_id}/{self.serial}'
        if s == 'port':
            return f'{self.usb_id}@{self.usb_path}'
        return self.usb_id

    @property
    def reported_channels(self) -> tuple:
        return tuple(sorted({a.channels for a in self.altsets if a.channels is not None}))

    @property
    def reported_rates(self) -> tuple:
        return tuple(sorted({r for a in self.altsets for r in a.rates}))

    def to_dict(self) -> dict:
        return {'card_id': self.card_id, 'card_index': self.card_index, 'long_name': self.long_name, 'usb_id': self.usb_id,
                'serial': self.serial, 'usb_path': self.usb_path, 'identity_strength': self.identity_strength,
                'identity_key': self.identity_key,
                'pcms': [{'device': p.device, 'name': p.name, 'in_use': p.in_use} for p in self.pcms],
                'altsets': [{'format': a.format, 'channels': a.channels, 'rates': list(a.rates), 'channel_map': a.channel_map,
                             'level': a.level} for a in self.altsets],
                'reported_channels': list(self.reported_channels), 'reported_rates': list(self.reported_rates),
                'warnings': list(self.warnings)}


@dataclass(frozen=True)
class Snapshot:
    cards: tuple
    indeterminate: bool = False
    detail: str | None = None

    @property
    def ids(self) -> tuple:
        return tuple(c.card_id for c in self.cards)

    def same_model_groups(self) -> tuple:
        """Groups of two or more cards with the same vendor:product: their ALSA ids carry a suffix that depends on probe order and
        is NOT a stable identity unless a serial is reported."""
        by: dict = {}
        for c in self.cards:
            if c.usb_id:
                by.setdefault(c.usb_id, []).append(c)
        return tuple(tuple(x.card_id for x in g) for g in by.values() if len(g) > 1)

    def to_dict(self) -> dict:
        return {'schema': 'cue-v6-discovery/1', 'indeterminate': self.indeterminate, 'detail': self.detail,
                'cards': [c.to_dict() for c in self.cards], 'same_model_groups': [list(g) for g in self.same_model_groups()]}


def parse_stream(text: str) -> tuple:
    """Playback alternate settings from `/proc/asound/cardN/streamM`. Only the Playback section is read; unknown lines are ignored,
    and an absent field stays None."""
    out, section, cur = [], None, None

    def flush():
        nonlocal cur
        if cur is not None and section == 'Playback':
            out.append(Altset(cur.get('Format'), cur.get('Channels'), tuple(cur.get('Rates', ())), cur.get('Channel map')))
        cur = None

    for line in text.splitlines():
        s = line.strip()
        if s in ('Playback:', 'Capture:'):
            flush()
            section = s[:-1]
            continue
        if section != 'Playback':
            continue
        if re.match(r'^Altset\s+\d+', s):
            flush()
            cur = {}
            continue
        m = _KV.match(line)
        if cur is None or not m:
            continue
        k, v = m.group(1).strip(), m.group(2).strip()
        if k == 'Channels':
            cur[k] = int(v) if v.isdigit() else None
        elif k == 'Rates':
            cur[k] = tuple(int(x) for x in re.findall(r'\d+', v))
        elif k in ('Format', 'Channel map'):
            cur[k] = v or None
    flush()
    return tuple(out)


def _usb_device_dir(sys_sound: str, name: str) -> str | None:
    try:
        link = os.path.realpath(os.path.join(sys_sound, name, 'device'), strict=True)
    except OSError as e:
        if _absent(e):
            return None
        raise DiscoveryUnreadable(e.errno, f'{e.strerror}: {os.path.join(sys_sound, name)}') from e
    return os.path.dirname(link)          # the interface directory's parent is the USB device


def read_snapshot(proc: str = '/proc/asound', sys_sound: str = '/sys/class/sound') -> Snapshot:
    """One read-only snapshot. An unreadable tree is INDETERMINATE (never an empty list)."""
    try:
        return _snapshot(proc, sys_sound)
    except DiscoveryUnreadable as e:
        return Snapshot((), True, f'cannot read the ALSA tree ({e.strerror or e})')


def _snapshot(proc: str, sys_sound: str) -> Snapshot:
    try:
        names = os.listdir(proc)
    except OSError as e:
        if _absent(e):
            return Snapshot(())
        raise DiscoveryUnreadable(e.errno, f'{e.strerror}: {proc}') from e
    long_names: dict = {}
    paths: dict = {}
    cards_text = _read(proc, 'cards') or ''
    cur = None
    for line in cards_text.splitlines():
        m = _CARDS_HEAD.match(line)
        if m:
            cur = int(m.group(1))
            long_names[cur] = m.group(3).strip()
        elif cur is not None:
            at = _AT.search(line)
            if at:
                paths[cur] = at.group(1)
    found = []
    for name in sorted(names):
        m = _CARD.match(name)
        if not m:
            continue
        idx, base, warn = int(m.group(1)), os.path.join(proc, name), []
        card_id = _read(base, 'id')
        if not card_id:
            continue
        usbid = _read(base, 'usbid')
        if usbid is None:
            continue                                  # not a USB audio card (this tool studies replaceable USB interfaces only)
        pcms = []
        for e in sorted(os.listdir(base)):
            pm = _PCM_P.match(e)
            if not pm:
                continue
            info = _read(base, e, 'info') or ''
            kv = dict(x.split(':', 1) for x in info.splitlines() if ':' in x)
            status = _read(base, e, 'sub0', 'status')
            in_use = None if status is None else status.strip() != 'closed'
            pcms.append(PcmEndpoint(int(pm.group(1)), (kv.get('name') or '').strip() or None, in_use))
        if not pcms:
            continue                                  # capture-only or MIDI-only
        altsets = []
        for e in sorted(os.listdir(base)):
            if _STREAM.match(e):
                altsets.extend(parse_stream(_read(base, e) or ''))
        if not altsets:
            warn.append('no playback stream description: channels, formats and rates are UNKNOWN until a stream is opened')
        serial = None
        udir = _usb_device_dir(sys_sound, name)
        if udir:
            serial = _read(udir, 'serial') or None
        else:
            warn.append('no sysfs device entry: serial is UNKNOWN')
        if serial is None:
            warn.append('the device reports no serial: identical models cannot be told apart across ports or reboots')
        found.append(DeviceRecord(card_id, idx, long_names.get(idx), usbid, serial, paths.get(idx), tuple(pcms), tuple(altsets), tuple(warn)))
    snap = Snapshot(tuple(found))
    return snap


def compare(before: Snapshot, after: Snapshot) -> tuple:
    """Plain-language identity differences between two snapshots (reboot, port move, unplug and replug). Returns tuples
    (kind, card_id, detail). A renumbered card index is reported but is never an identity change; a changed port IS reported."""
    out = []
    a = {c.card_id: c for c in before.cards}
    b = {c.card_id: c for c in after.cards}
    if before.indeterminate or after.indeterminate:
        out.append(('indeterminate', '', 'one snapshot could not be read: no conclusion about presence'))
        return tuple(out)
    for cid in sorted(a.keys() - b.keys()):
        out.append(('removed', cid, f'{cid} is no longer present'))
    for cid in sorted(b.keys() - a.keys()):
        out.append(('added', cid, f'{cid} appeared'))
    for cid in sorted(a.keys() & b.keys()):
        x, y = a[cid], b[cid]
        if x.card_index != y.card_index:
            out.append(('renumbered', cid, f'card index {x.card_index} -> {y.card_index} (volatile; never persisted)'))
        if x.usb_id != y.usb_id:
            out.append(('identity_changed', cid, f'usb id {x.usb_id} -> {y.usb_id}: a DIFFERENT device now holds this ALSA id'))
        elif x.serial != y.serial:
            out.append(('identity_changed', cid, f'serial {x.serial} -> {y.serial}'))
        if x.usb_path != y.usb_path:
            out.append(('moved', cid, f'port {x.usb_path} -> {y.usb_path}'))
        if x.reported_channels != y.reported_channels or x.reported_rates != y.reported_rates:
            out.append(('capability_changed', cid, 'reported channels or rates differ between snapshots'))
    return tuple(out)


@dataclass(frozen=True)
class Selection:
    record: DeviceRecord | None
    refusal: str | None = None
    notes: tuple = field(default_factory=tuple)


def select(snapshot: Snapshot, card_id: str, expect_usb_path: str | None = None, expect_serial: str | None = None) -> Selection:
    """Explicit selection by exact ALSA card id. No default, no fallback, no 'the only device' guess. When the id belongs to a group of
    identical models, a port path or serial expectation is REQUIRED (the suffix of the ALSA id is not stable)."""
    if not isinstance(card_id, str) or not card_id:
        return Selection(None, 'no device was selected: name the ALSA card id explicitly')
    if snapshot.indeterminate:
        return Selection(None, f'the devices could not be read ({snapshot.detail}): the output cannot be verified')
    rec = next((c for c in snapshot.cards if c.card_id == card_id), None)
    if rec is None:
        return Selection(None, f'card {card_id!r} is not present: no other device is substituted (present: {", ".join(snapshot.ids) or "none"})')
    notes = []
    group = next((g for g in snapshot.same_model_groups() if card_id in g), None)
    if group:
        if not (expect_usb_path or expect_serial):
            return Selection(None, f'{card_id} shares its model with {", ".join(x for x in group if x != card_id)}: '
                                   'state the expected USB port path or serial to select it')
        notes.append('identical models present: identity rests on the stated port path or serial only')
    if expect_usb_path is not None and rec.usb_path != expect_usb_path:
        return Selection(None, f'{card_id} is on {rec.usb_path}, not the expected {expect_usb_path}')
    if expect_serial is not None and rec.serial != expect_serial:
        return Selection(None, f'{card_id} does not report the expected serial')
    if any(p.in_use for p in rec.pcms):
        notes.append('a playback substream is reported OPEN: another process (possibly the Cue service) holds the device')
    return Selection(rec, None, tuple(notes))


def to_audio_status(snapshot: Snapshot, card_id: str | None) -> AudioStatus:
    """The existing Cue discovery vocabulary (`cue.status.AudioStatus`) for an EXPLICITLY chosen card, so that the V5 admission
    boundary sees exactly the four outcomes it already knows. Never chooses a device itself."""
    if snapshot.indeterminate:
        return AudioStatus('unavailable', 'explicit', snapshot.detail or 'cannot inspect ALSA devices', indeterminate=True)
    if not card_id:
        return AudioStatus('ambiguous' if len(snapshot.cards) > 1 else 'unavailable', 'explicit',
                           'no device selected' if snapshot.cards else 'no USB audio playback interface connected', interfaces=snapshot.ids)
    sel = select(snapshot, card_id)
    if sel.record is None and card_id not in snapshot.ids:
        return AudioStatus('unavailable', 'explicit', sel.refusal or 'device absent')
    if sel.record is None:                       # present but not uniquely identifiable (identical models): ambiguous, never guessed
        return AudioStatus('ambiguous', 'explicit', sel.refusal or 'device identity is ambiguous', interfaces=snapshot.ids)
    return AudioStatus('ready', 'explicit', f'USB interface {card_id}', 'alsa/hw:CARD=' + card_id, card_id, snapshot.ids)
