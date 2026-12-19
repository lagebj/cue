"""The operational state contract: a versioned, bounded, read-only JSON view of one CueApp snapshot.

Pure functions only (no I/O, no locks, no clocks): the publisher passes the snapshot and the runtime fields.
The contract is documented in docs/DISPLAY.md and fixed by the fixtures in tests/fixtures/status/. It is a
projection of the existing Snapshot; it is not a second state machine. Never put absolute paths, serial numbers or
credentials in it: every field is an explicit allowlist entry below.
"""
import json
import re

from .state import State

SCHEMA = 'cue.status'
SCHEMA_VERSION = 1
MAX_BYTES = 32768             # hard bound on the serialized message (a typical message is 2-3 KiB)
STALE_AFTER = 2.0             # seconds without a fresh heartbeat before a consumer must stop trusting a state
LIFECYCLES = ('initialising', 'operational', 'shutting_down')
IMPORT_ACTIVE = ('detected', 'waiting', 'scanning', 'fingerprinting', 'reserving', 'copying', 'verifying',
                 'validating')

_SURROGATES = re.compile('[\ud800-\udfff]')   # undecodable filename bytes (surrogateescape) are not valid text
_NORMAL = {'name': 120, 'text': 200, 'items': 8}
_COMPACT = {'name': 40, 'text': 60, 'items': 2}   # used only if a hostile input made the normal form too large


def _s(v, n: int):
    """Bounded text. Control characters are kept (JSON escapes them losslessly); consumers must sanitise for display."""
    if v is None:
        return None
    v = _SURROGATES.sub('�', str(v))
    return v if len(v) <= n else v[:n - 1] + '…'


def _list(values, caps) -> list:
    return [_s(v, caps['text']) for v in list(values)[:caps['items']]]


def _num(v, digits=3):
    return None if v is None else round(float(v), digits)


def go_availability(snap, lifecycle: str) -> tuple[bool, str | None]:
    """Whether GO would be accepted, as last observed (the authoritative gate runs at command time)."""
    if lifecycle != 'operational':
        return False, 'Cue is starting up' if lifecycle == 'initialising' else 'Cue is shutting down'
    st = snap.state
    if st == State.EMPTY:
        return False, 'no setlist loaded'
    if st == State.READY:
        a = snap.audio
        if a is not None and a.state in ('unavailable', 'ambiguous'):
            return False, f'audio output {a.state}'
        return True, None
    if st == State.COMPLETE:
        return False, 'set complete: RESET or PREVIOUS arms a cue'
    if st == State.ERROR:
        return False, 'playback error: STOP acknowledges it; NEXT, PREVIOUS or RESET navigate'
    return False, f'cue is {st.value}'


def build(snap, *, version: str, instance: str, lifecycle: str, seq: int, mono: float, interval: float,
          compact: bool = False) -> dict:
    caps = _COMPACT if compact else _NORMAL
    name, text = caps['name'], caps['text']
    go, go_reason = go_availability(snap, lifecycle)
    elapsed = remaining = None
    if snap.progress is not None and snap.duration:
        elapsed = min(snap.duration, snap.progress * snap.duration)
        remaining = max(0.0, snap.duration - elapsed)
    complete = snap.state == State.COMPLETE
    playback = {
        'state': snap.state.value,
        'armed': snap.state == State.READY,
        'position': snap.position,
        'total': snap.total,
        'filename': _s(snap.filename, name),
        'previous_filename': _s(snap.previous_filename, name),
        'next_filename': None if complete else _s(snap.next_filename, name),
        'duration': _num(snap.duration),
        'elapsed': _num(elapsed),
        'remaining': _num(remaining),
        'progress': _num(snap.progress, 4),
        'progress_is_estimate': True,   # wall clock since the confirmed start; never sample-accurate
        'session': snap.session,
        'error': _s(snap.error, text),
        'go': {'available': go, 'reason': _s(go_reason, text)},
    }

    st, imp, out = snap.storage, snap.import_status, snap.import_outcome
    setlist = {
        'id': _s(snap.setlist_id, 128),
        'cues': snap.total,
        'valid': snap.total > 0 and snap.state != State.EMPTY,
        'origin': 'none' if not snap.total else ('cache' if snap.setlist_id else 'development_source'),
        'previous_available': bool(st and st.previous_id),
        'confirmed_this_session': bool(out and out.ok),   # False after a restart: a restored cache is not proof
        'warnings': _list(snap.warnings, caps),
    }

    istate = imp.state if imp else 'idle'
    failed_last = bool(out and not out.ok)
    errors = [out.detail] if out and out.result in ('failed', 'cancelled') and out.detail else []
    warnings = [out.detail] if out and out.result in ('ambiguous', 'empty') and out.detail else []
    import_ = {
        'state': istate,
        'phase': istate if istate in IMPORT_ACTIVE else None,
        'in_progress': istate in IMPORT_ACTIVE,
        'progress': _num(imp.done / imp.total, 4) if imp and imp.total and istate in IMPORT_ACTIVE else None,
        'current': _s(imp.current, name) if imp and istate in IMPORT_ACTIVE else None,
        'detail': _s(imp.detail, text) if imp else None,
        'pending': bool(imp and imp.pending_id),
        'last_outcome': None if out is None else {
            'result': out.result, 'ok': out.ok, 'detail': _s(out.detail, text),
            'previous_setlist_retained': bool(failed_last and out.retained)},
        'errors': _list(errors, caps),
        'warnings': _list(warnings, caps),
    }

    a = snap.audio
    audio = {
        'state': a.state if a else 'unknown',
        'selection': a.selection if a else None,
        'missing': bool(a and a.state == 'unavailable'),
        'ambiguous': bool(a and a.state == 'ambiguous'),
        'null_output': bool(a and a.state == 'null'),
        'interface': _s(a.interface, name) if a else None,
        'interfaces': _list(a.interfaces, caps) if a else [],
        'detail': _s(a.detail, text) if a else None,
    }

    c = snap.controller
    controller = {
        'configured': bool(c and c.state != 'disabled'),
        'state': c.state if c else 'none',
        'available': bool(c and c.state in ('connected', 'ready')),
        'device': _s(c.device, name) if c else None,
        'detail': _s(c.detail, text) if c else None,
        'last_command': c.last_command if c else None,
        'last_accepted': c.last_accepted if c and c.last_command else None,
    }

    storage = {
        'known': st is not None,
        'cache_usage_bytes': st.usage if st else None,
        'cache_capacity_bytes': st.max_total if st else None,
        'free_bytes': st.free if st else None,
        'warnings': _list(st.warnings, caps) if st else [],
    }

    return {
        'schema': SCHEMA, 'schema_version': SCHEMA_VERSION,
        'app': {'version': _s(version, 64), 'instance': instance, 'lifecycle': lifecycle},
        'seq': seq, 'mono': round(mono, 3), 'heartbeat_interval': interval,
        'playback': playback, 'setlist': setlist, 'import': import_, 'audio': audio,
        'controller': controller, 'storage': storage,
    }


def encode(payload: dict) -> bytes:
    """ASCII-only compact JSON: valid whatever the filenames contain and safe for any byte transport."""
    return json.dumps(payload, ensure_ascii=True, separators=(',', ':'), allow_nan=False).encode('ascii')


def message(snap, **runtime) -> bytes:
    """The bounded serialized message for one snapshot (compact form if the normal one would exceed MAX_BYTES)."""
    data = encode(build(snap, **runtime))
    if len(data) > MAX_BYTES:
        data = encode(build(snap, compact=True, **runtime))
    return data
