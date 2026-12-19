"""Consumer-side interpretation of the status contract: decoding, freshness and operator-facing readiness.

Pure and dependency-free (standard library only; it imports nothing from the application) so the terminal
dashboard, tests and any future display adapter share ONE deterministic interpretation (docs/DISPLAY.md).
Nothing here reads files, opens devices or knows about playback commands.
"""
import json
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
def decode(raw: bytes) -> tuple[dict | None, str | None, str | None]:
    """-> (payload, None, None) or (None, link, reason) with link INVALID or INCOMPATIBLE."""
    if len(raw) > MAX_BYTES:
        return None, INVALID, f'payload larger than {MAX_BYTES} bytes'
    try:
        p = json.loads(raw.decode('utf-8'))
    except (UnicodeDecodeError, ValueError) as e:
        return None, INVALID, f'not valid JSON: {e}'
    if not isinstance(p, dict) or p.get('schema') != SCHEMA:
        return None, INVALID, 'not a cue.status message'
    v = p.get('schema_version')
    if isinstance(v, bool) or not isinstance(v, int):
        return None, INVALID, 'schema_version missing'
    if v not in SUPPORTED_SCHEMA_VERSIONS:
        return None, INCOMPATIBLE, f'schema version {v} is not supported (supported: {list(SUPPORTED_SCHEMA_VERSIONS)})'
    problem = _structure(p)
    return (None, INVALID, problem) if problem else (p, None, None)


def _structure(p: dict) -> str | None:
    for k in ('app', 'playback', 'setlist', 'import', 'audio', 'controller', 'storage'):
        if not isinstance(p.get(k), dict):
            return f'section "{k}" missing'
    app = p['app']
    if not isinstance(app.get('instance'), str) or app.get('lifecycle') not in LIFECYCLES:
        return 'invalid app section'
    if isinstance(p.get('seq'), bool) or not isinstance(p.get('seq'), int):
        return 'seq missing'
    if isinstance(p.get('mono'), bool) or not isinstance(p.get('mono'), (int, float)):
        return 'mono missing'
    if not isinstance(p['playback'].get('state'), str):
        return 'playback.state missing'
    return None


# -- freshness --------------------------------------------------------------------------------------
class StatusLink:
    """Tracks one status source. Feed it each read (raw bytes, or None if there is no file) with update().

    same_host=True (the local reference consumer) also compares the publisher's monotonic timestamp with its own
    clock. A remote display has no shared clock: it uses same_host=False and judges only by when, on ITS OWN
    monotonic clock, the sequence number last advanced."""

    def __init__(self, stale_after: float = STALE_AFTER, same_host: bool = True, clock=time.monotonic):
        self.stale_after, self.same_host, self.clock = stale_after, same_host, clock
        self._payload: dict | None = None
        self._advanced = 0.0
        self._synced = False

    def update(self, raw: bytes | None, now: float | None = None) -> View:
        now = self.clock() if now is None else now
        if raw is None:
            if self._payload is None:
                return _view(WAITING, None, 'no status from Cue yet')
            return self._judge(now, 'status file disappeared')
        payload, link, why = decode(raw)
        if payload is None:
            self._payload = None      # an unreadable message must never leave the last state on display
            return _view(link, None, why)
        note = None
        old = self._payload
        if old is None or old['app']['instance'] != payload['app']['instance']:
            note = 'new application instance' if old is not None else None
            self._payload, self._advanced = payload, now
        elif payload['seq'] > old['seq']:
            self._payload, self._advanced = payload, now
        # equal or lower sequence: not an advance (a replayed or reordered message does not refresh the state)
        return self._judge(now, note)

    def unreadable(self, reason: str) -> View:
        """The source exists but cannot be read (permissions, I/O error): invalid, and no old state stays on display."""
        self._payload = None
        return _view(INVALID, None, reason)

    def _judge(self, now: float, note: str | None) -> View:
        p = self._payload
        age = now - self._advanced
        if p['app']['lifecycle'] == 'shutting_down':
            return _view(SHUTDOWN, p, note or 'Cue is shutting down', age)
        stale = age > self.stale_after
        if self.same_host:
            behind = now - p['mono']
            stale = stale or behind > self.stale_after or behind < -self.stale_after
        if stale:
            return _view(STALE, p, note or f'no fresh heartbeat for {max(age, 0):.1f} s', age)
        return _view(LIVE, p, note, age)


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

    if au.get('missing'):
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
        add('warning', 'import', 'validated setlist pending: activates automatically when playback is idle')
    if imp.get('in_progress'):
        add('info', 'import', 'import in progress: ' + str(imp.get('phase')))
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
