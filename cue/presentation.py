"""Consumer-side interpretation of the status contract: decoding, freshness and operator-facing readiness.

Pure and dependency-free (standard library only; it imports nothing from the application) so the terminal
dashboard, tests and any future display adapter share ONE deterministic interpretation (docs/DISPLAY.md).
Nothing here reads files, opens devices or knows about playback commands.
"""
import json
import math
import time
from dataclasses import dataclass

SCHEMA = 'cue.status'
SUPPORTED_SCHEMA_VERSIONS = (1,)
MAX_BYTES = 32768
STALE_AFTER = 2.0
LIFECYCLES = ('initialising', 'operational', 'shutting_down')

# link: how far the consumer may trust what it last read (distinct from the engine state and from readiness)
WAITING, LIVE, STALE, INCOMPATIBLE, INVALID, SHUTDOWN = 'waiting', 'live', 'stale', 'incompatible', 'invalid', 'shutdown'
# level: operator-facing readiness
READY, ATTENTION, NOT_READY = 'ready', 'attention', 'not_ready'
ACTIVE_STATES = ('starting', 'playing', 'stopping')


@dataclass(frozen=True)
class Issue:
    severity: str    # blocking | warning | info
    area: str        # link | engine | setlist | import | audio | controller | storage
    text: str


@dataclass(frozen=True)
class Assessment:
    level: str
    headline: str
    issues: tuple[Issue, ...]


@dataclass(frozen=True)
class View:
    link: str
    payload: dict | None      # last accepted payload; for STALE it is only the last KNOWN state
    assessment: Assessment
    note: str | None = None   # why the link is not live, or "new application instance"
    age: float | None = None  # seconds since the state last advanced


# -- decoding ---------------------------------------------------------------------------------------
ENGINE_STATES = ('empty', 'ready', 'starting', 'playing', 'stopping', 'complete', 'error')
IMPORT_STATES = ('idle', 'detected', 'waiting', 'scanning', 'fingerprinting', 'reserving', 'copying', 'verifying',
                 'validating', 'pending', 'activated', 'unchanged', 'empty', 'failed', 'cancelled', 'ambiguous', 'removed')
OUTCOME_RESULTS = ('activated', 'unchanged', 'failed', 'cancelled', 'ambiguous', 'empty')
AUDIO_STATES = ('ready', 'unavailable', 'ambiguous', 'null', 'unknown')
CONTROLLER_STATES = ('none', 'disabled', 'searching', 'disconnected', 'connected', 'ready', 'permission_denied',
                     'ambiguous', 'grab_failed', 'sync_lost', 'error')
ORIGINS = ('cache', 'development_source', 'none')
MAX_TEXT, MAX_ITEMS, MAX_COUNT, MAX_SECONDS, MAX_BYTES_VALUE = 1024, 64, 1_000_000, 1e7, 2 ** 62


def _bool(none=False):
    return lambda v: isinstance(v, bool) or (none and v is None)


def _optional(rule):
    """A field added after v1 was published: absent is valid (older producers), present must validate."""
    rule.optional = True
    return rule


def _int(lo, hi, none=False):
    return lambda v: (v is None and none) or (isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi)


def _num(lo, hi, none=False):
    """Bounds are compared first and never convert: Python compares an int of any size with a float exactly, whereas
    math.isfinite(10**400) raises OverflowError. Only real floats need the finiteness check."""
    def check(v):
        if v is None:
            return none
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return False
        if isinstance(v, float) and not math.isfinite(v):
            return False
        return lo <= v <= hi
    return check


def _text(none=False, empty=True, limit=MAX_TEXT):
    return lambda v: (v is None and none) or (isinstance(v, str) and len(v) <= limit and (empty or v != ''))


def _enum(values, none=False):
    return lambda v: (v is None and none) or (isinstance(v, str) and v in values)


def _list(item):
    return lambda v: isinstance(v, list) and len(v) <= MAX_ITEMS and all(item(i) for i in v)


# Every field a v1 message must carry; unknown additional fields are ignored (additive compatibility).
_SPEC = {
    'app': {'version': _text(), 'instance': _text(empty=False, limit=64), 'lifecycle': _enum(LIFECYCLES)},
    'seq': _int(0, 2 ** 53), 'mono': _num(0, 1e10), 'heartbeat_interval': _num(0.01, 60),
    'playback': {
        'state': _enum(ENGINE_STATES), 'armed': _bool(), 'position': _int(1, MAX_COUNT, True), 'total': _int(0, MAX_COUNT),
        'filename': _text(True), 'previous_filename': _text(True), 'next_filename': _text(True),
        'duration': _num(0, MAX_SECONDS, True), 'elapsed': _num(0, MAX_SECONDS, True), 'remaining': _num(0, MAX_SECONDS, True),
        'progress': _num(0, 1, True), 'progress_is_estimate': _bool(), 'session': _int(0, 2 ** 53, True), 'error': _text(True),
        'go': {'available': _bool(), 'reason': _text(True)}},
    'setlist': {'id': _text(True), 'cues': _int(0, MAX_COUNT), 'valid': _bool(), 'origin': _enum(ORIGINS),
                'previous_available': _bool(), 'confirmed_this_session': _bool(), 'warnings': _list(_text())},
    'import': {
        'state': _enum(IMPORT_STATES), 'phase': _text(True), 'in_progress': _bool(), 'progress': _num(0, 1, True),
        'current': _text(True), 'detail': _text(True), 'pending': _bool(),
        'last_outcome': {'result': _enum(OUTCOME_RESULTS), 'ok': _bool(), 'detail': _text(True),
                         'previous_setlist_retained': _bool(), '_nullable': True},
        'errors': _list(_text()), 'warnings': _list(_text())},
    'audio': {'state': _enum(AUDIO_STATES), 'selection': _text(True), 'missing': _bool(), 'ambiguous': _bool(),
              'indeterminate': _optional(_bool()), 'null_output': _bool(), 'interface': _text(True), 'interfaces': _list(_text()), 'detail': _text(True)},
    'controller': {'configured': _bool(), 'state': _enum(CONTROLLER_STATES), 'available': _bool(), 'device': _text(True),
                   'detail': _text(True), 'last_command': _text(True), 'last_accepted': _bool(True)},
    'storage': {'known': _bool(), 'cache_usage_bytes': _int(0, MAX_BYTES_VALUE, True),
                'cache_capacity_bytes': _int(0, MAX_BYTES_VALUE, True), 'free_bytes': _int(0, MAX_BYTES_VALUE, True),
                'warnings': _list(_text())},
}


def _check(obj, spec, path: str) -> str | None:
    if spec.get('_nullable') and obj is None:
        return None
    if not isinstance(obj, dict):
        return f'{path} must be an object'
    for key, rule in spec.items():
        if key == '_nullable':
            continue
        if key not in obj:
            if getattr(rule, 'optional', False):
                continue
            return f'{path}.{key} missing'
        if isinstance(rule, dict):
            problem = _check(obj[key], rule, f'{path}.{key}')
            if problem:
                return problem
        elif not rule(obj[key]):
            return f'{path}.{key} invalid'
    return None


def _structure(p: dict) -> str | None:
    problem = _check(p, _SPEC, 'status')
    if problem:
        return problem
    pb = p['playback']
    if pb['position'] is not None and pb['position'] > pb['total']:
        return 'playback.position beyond total'
    return None


def _reject_constant(name):
    raise ValueError(f'{name} is not valid JSON')


def decode(raw: bytes) -> tuple[dict | None, str | None, str | None]:
    """-> (payload, None, None) or (None, link, reason) with link INVALID or INCOMPATIBLE.
    Everything the readiness model and the renderer consume is validated here."""
    if len(raw) > MAX_BYTES:
        return None, INVALID, f'payload larger than {MAX_BYTES} bytes'
    try:
        p = json.loads(raw.decode('utf-8'), parse_constant=_reject_constant)
    except (UnicodeDecodeError, ValueError, RecursionError) as e:
        return None, INVALID, f'not valid JSON: {type(e).__name__}'
    if not isinstance(p, dict) or p.get('schema') != SCHEMA:
        return None, INVALID, 'not a cue.status message'
    v = p.get('schema_version')
    if isinstance(v, bool) or not isinstance(v, int):
        return None, INVALID, 'schema_version missing'
    if v not in SUPPORTED_SCHEMA_VERSIONS:
        return None, INCOMPATIBLE, f'schema version {v} is not supported (supported: {list(SUPPORTED_SCHEMA_VERSIONS)})'
    try:
        problem = _structure(p)
    except Exception as e:   # the decoding boundary must never raise, whatever a hostile message contains
        problem = f'validation failed unexpectedly ({type(e).__name__})'
    return (None, INVALID, problem) if problem else (p, None, None)


# -- freshness --------------------------------------------------------------------------------------
class StatusLink:
    """Tracks one status source. Feed it each read (raw bytes, or None if there is no file) with update().

    Four things are kept apart: the last ACCEPTED (instance, seq) and when it advanced (freshness history, never
    erased by garbage), the payload currently fit to display, and the verdict for this read. A malformed read
    invalidates the picture but cannot be used to make an old message look new.

    same_host=True (the local reference consumer) also compares the publisher's monotonic timestamp with its own
    clock. A remote display has no shared clock: it uses same_host=False and judges only by when, on ITS OWN
    monotonic clock, the sequence number last advanced."""

    def __init__(self, stale_after: float = STALE_AFTER, same_host: bool = True, clock=time.monotonic):
        self.stale_after, self.same_host, self.clock = stale_after, same_host, clock
        # last ACCEPTED message: it only ever moves forward (higher seq) or to a new instance
        self._instance: str | None = None
        self._seq = -1
        self._mono = 0.0
        self._lifecycle: str | None = None
        self._advanced = 0.0            # consumer-clock time of the last advance: the only freshness input
        self._payload: dict | None = None
        # verdict of the latest read: set by a malformed read, cleared only by a genuine advance
        self._invalid: tuple[str, str | None] | None = None

    def update(self, raw: bytes | None, now: float | None = None) -> View:
        now = self.clock() if now is None else now
        if raw is None:
            if self._instance is None:
                return _view(WAITING, None, 'no status from Cue yet')
            return self._judge(now, 'status file disappeared')
        payload, link, why = decode(raw)
        if payload is None:
            self._invalid = (link, why)
            return _view(link, None, why)
        note = None
        instance, seq = payload['app']['instance'], payload['seq']
        if instance != self._instance or seq > self._seq:
            if self._instance is not None and instance != self._instance:
                note = 'new application instance'
            self._instance, self._seq, self._mono = instance, seq, payload['mono']
            self._lifecycle, self._advanced, self._payload = payload['app']['lifecycle'], now, payload
            self._invalid = None
        elif self._invalid is not None:
            # equal or lower sequence after a malformed message: a replay cannot restore the picture
            return _view(self._invalid[0], None, self._invalid[1])
        # otherwise an equal or lower sequence changes nothing: neither the accepted payload nor the freshness
        return self._judge(now, note)

    def unreadable(self, reason: str) -> View:
        """The source exists but cannot be read (permissions, I/O error): invalid; history is kept."""
        self._invalid = (INVALID, reason)
        return _view(INVALID, None, reason)

    def _judge(self, now: float, note: str | None) -> View:
        age = now - self._advanced
        if self._invalid is not None:       # only reachable with no file: nothing valid is on show
            return _view(STALE, None, note, age)
        if self._lifecycle == 'shutting_down':
            return _view(SHUTDOWN, self._payload, note or 'Cue is shutting down', age)
        stale = age > self.stale_after
        if self.same_host:
            behind = now - self._mono
            stale = stale or behind > self.stale_after or behind < -self.stale_after
        if stale:
            return _view(STALE, self._payload, note or f'no fresh heartbeat for {max(age, 0):.1f} s', age)
        return _view(LIVE, self._payload, note, age)


def _view(link: str, payload: dict | None, note: str | None, age: float | None = None) -> View:
    return View(link, payload, assess(link, payload, note), note, age)


# -- readiness --------------------------------------------------------------------------------------
_LINK_HEADLINES = {WAITING: 'WAITING FOR CUE', STALE: 'CONNECTION LOST', INCOMPATIBLE: 'INCOMPATIBLE STATUS VERSION',
                   INVALID: 'INVALID STATUS', SHUTDOWN: 'CUE SHUTTING DOWN'}


def assess(link: str, payload: dict | None, note: str | None = None) -> Assessment:
    """Deterministic operator-facing readiness. Never reports READY unless the link is live and fresh."""
    if link != LIVE or payload is None:
        text = _LINK_HEADLINES.get(link, link.upper()) + (f': {note}' if note else '')
        return Assessment(NOT_READY, _LINK_HEADLINES.get(link, link.upper()), (Issue('blocking', 'link', text),))
    try:
        return _assess_live(payload)
    except (KeyError, TypeError, AttributeError, ValueError):
        return Assessment(NOT_READY, _LINK_HEADLINES[INVALID], (Issue('blocking', 'link', 'status fields malformed'),))


def _assess_live(p: dict) -> Assessment:
    pb, sl, imp, au, co, st = p['playback'], p['setlist'], p['import'], p['audio'], p['controller'], p['storage']
    state = pb['state']
    issues: list[Issue] = []

    def add(sev, area, text):
        if text:
            issues.append(Issue(sev, area, str(text)))

    if p['app']['lifecycle'] == 'initialising':
        return Assessment(NOT_READY, 'STARTING UP', (Issue('blocking', 'engine', 'Cue is starting up'),))

    if state == 'empty' or not sl.get('valid'):
        add('blocking', 'setlist', 'no valid setlist loaded')
    if state == 'error':
        add('blocking', 'engine', 'playback error: ' + str(pb.get('error') or 'unknown'))
    if state == 'complete':
        add('warning', 'engine', 'set complete: RESET or PREVIOUS arms a cue')

    if au.get('indeterminate'):
        # uncertainty is not "disconnected"; a running cue is not affected, so it is only a warning then
        add('warning' if state in ACTIVE_STATES else 'blocking', 'audio',
            'cannot inspect USB audio interfaces' + ('' if state in ACTIVE_STATES else '; GO is refused until they can be read'))
    elif au.get('missing'):
        add('blocking', 'audio', 'no USB audio interface connected')
    elif au.get('ambiguous'):
        add('blocking', 'audio', 'several USB audio interfaces connected; GO is refused until one remains')
    elif au.get('state') == 'unknown':
        add('warning', 'audio', 'audio output not yet determined')
    elif au.get('null_output'):
        add('warning', 'audio', 'null output (development): no sound is produced')

    if co.get('configured') and not co.get('available'):
        add('warning', 'controller', f"controller {co.get('state')}: " + str(co.get('detail') or 'not available'))

    out = imp.get('last_outcome')
    if out and not out.get('ok'):
        kept = ('; the previous setlist is still active' if out.get('previous_setlist_retained') else '')
        add('warning', 'import', f"last import {out.get('result')}{kept}: " + str(out.get('detail') or 'see log'))
    if imp.get('pending'):
        add('warning', 'import', 'a validated setlist is PENDING and not active yet; it activates automatically when playback is idle')
    if imp.get('in_progress'):
        add('info', 'import', f"import in progress ({imp.get('phase')}); the current setlist stays in use until a new one is activated")
    for w in list(imp.get('warnings') or []) + list(sl.get('warnings') or []):
        add('warning', 'setlist', w)
    for e in imp.get('errors') or []:
        add('warning', 'import', e)
    for w in st.get('warnings') or []:
        add('warning', 'storage', w)
    if sl.get('valid') and sl.get('origin') == 'cache' and not sl.get('confirmed_this_session'):
        add('info', 'setlist', 'cached setlist restored at start; no import has confirmed it this session')

    # a duplicate of the same text (e.g. outcome detail repeated in errors) is shown once
    seen, unique = set(), []
    for i in issues:
        if (i.area, i.text) not in seen:
            seen.add((i.area, i.text))
            unique.append(i)
    sev = {i.severity for i in unique}
    level = NOT_READY if 'blocking' in sev else ATTENTION if 'warning' in sev else READY
    if state in ACTIVE_STATES:
        headline = state.upper()
    elif state == 'complete':
        headline = 'SET COMPLETE'
    elif state == 'empty' or not sl.get('valid'):
        headline = 'NO SETLIST'
    elif state == 'error':
        headline = 'ERROR'
    else:
        headline = {READY: 'READY', ATTENTION: 'READY: CHECK WARNINGS', NOT_READY: 'NOT READY'}[level]
    return Assessment(level, headline, tuple(unique))


def setlist_status(p: dict) -> list[str]:
    """What the operator can rely on about the setlist, one plain line per fact (shared by every consumer).
    An import in progress, a pending candidate and a rejected replacement are never presented as an activation."""
    sl, imp = p['setlist'], p['import']
    if not sl['valid']:
        lines = ['no active setlist']
    elif sl['confirmed_this_session']:
        lines = ['active setlist confirmed by an import in this run']
    elif sl['origin'] == 'cache':
        lines = ['active setlist restored from the cache at start; no import has confirmed it in this run']
    else:
        lines = ['active setlist from the development source (no cache)']
    if imp['in_progress']:
        lines.append(f"import in progress ({imp['phase']}); the {'current' if sl['valid'] else 'new'} setlist is not active until activation")
    if imp['pending']:
        lines.append('a validated setlist is PENDING; it is not active yet')
    out = imp['last_outcome']
    if out and not out['ok']:
        lines.append(f"last import {out['result'].upper()}: "
                     + ('the previous setlist is STILL ACTIVE' if out['previous_setlist_retained'] else 'no setlist is active'))
    return lines
