"""Receiver-side freshness of controller snapshots (ADR 0023; same guarantees as the v1 status contract, ADR 0015).

Mirrors `cue.presentation.StatusLink` for the controller snapshot: freshness is the RECEIVER's monotonic time
since the last snapshot that actually advanced (no wall clock is trusted); a replayed or reordered snapshot
never refreshes anything; an unsupported version is distinguishable from a malformed message; stale or lost
state is never presented as confirmed READY or PLAYING.

The authoritative stream is established by the connection lifecycle, never by a snapshot: `establish` takes
the welcome the appliance returned for a NEW connection and makes (instance, session) the one stream this
receiver accepts. Every other snapshot (a disconnected or superseded session, an older application instance,
anything delivered after the connection was lost) is ignored without touching the accepted state or its age.
Only the one current stream is remembered, so nothing grows.

Ownership: an accepted snapshot is stored as a deeply immutable copy; callers can neither change what they
handed over nor what a view returns.
"""
import time
from dataclasses import dataclass

from cue.presentation import INCOMPATIBLE, INVALID, LIVE, STALE, STALE_AFTER, WAITING

from .messages import PROTOCOL, SNAPSHOT, freeze, measure, valid_id, validate_snapshot

LOST = 'lost'


@dataclass(frozen=True)
class LinkView:
    link: str                 # waiting | live | stale | lost | incompatible | invalid
    snapshot: object | None   # deeply immutable; for stale and lost only the last KNOWN state
    headline: str             # what an operator display may claim
    note: str | None = None
    rejected: str | None = None   # invalid | incompatible: what the LAST refused message was; never changes the state


class SnapshotLink:
    def __init__(self, stale_after: float = STALE_AFTER, clock=time.monotonic):
        self.stale_after = stale_after
        self._clock = clock
        self._snap = None
        self._stream = None     # (application instance, session) of the current connection; None: none established
        self._seq = 0
        self._advanced: float | None = None
        self._lost = False
        self._rejected: tuple[str, str] | None = None   # (link, note) of the last refused message

    def establish(self, welcome) -> LinkView:
        """Start the authoritative stream of a genuinely new connection from its welcome message. The welcome's
        own snapshot is the first snapshot of the stream; its sequence may be lower than the old stream's."""
        snap = welcome.get('snapshot') if type(welcome) is dict else None
        problem = self._problem(snap)
        if (type(welcome) is not dict or welcome.get('type') != 'welcome' or problem is not None
                or snap.get('session') != welcome.get('session') or snap.get('instance') != welcome.get('instance')):
            self._rejected = (problem or INVALID, 'unreadable welcome ignored')
            return self.view()
        self._stream = (snap['instance'], snap['session'])
        self._snap, self._seq = freeze(snap), snap['seq']
        self._advanced, self._lost, self._rejected = self._clock(), False, None
        return self.view(note='new connection')

    def _problem(self, message):
        if measure(message, SNAPSHOT):
            return INVALID
        bad = validate_snapshot(message)
        return None if bad is None else (INCOMPATIBLE if bad == 'incompatible' else INVALID)

    def update(self, message) -> LinkView:
        problem = self._problem(message)
        if problem is not None:
            self._rejected = (problem, 'unsupported protocol version' if problem == INCOMPATIBLE
                              else 'unreadable snapshot ignored')
            return self.view()
        if self._stream is None or self._lost or (message['instance'], message['session']) != self._stream:
            return self.view()   # not the current connection's stream: ignored, accepted state and age untouched
        if message['seq'] <= self._seq:
            return self.view()   # replayed or reordered
        self._snap, self._seq = freeze(message), message['seq']
        self._advanced, self._rejected = self._clock(), None
        return self.view()

    def lost(self) -> LinkView:
        """The connection ended. The last known state is kept only as a record, never as live state."""
        self._lost = True
        return self.view()

    def view(self, note=None) -> LinkView:
        if self._snap is None:
            if self._rejected:
                return LinkView(self._rejected[0], None, 'UNKNOWN', self._rejected[1])
            return LinkView(LOST if self._lost else WAITING, None, 'LINK LOST' if self._lost else 'UNKNOWN', None)
        if self._lost:
            return LinkView(LOST, self._snap, 'LINK LOST', 'connection lost; showing the last known state only')
        if self._clock() - self._advanced > self.stale_after:
            return LinkView(STALE, self._snap, 'UNKNOWN', 'no fresh snapshot; the state is not confirmed')
        return LinkView(LIVE, self._snap, self._snap['appliance']['state'].upper(),
                        note or (self._rejected[1] if self._rejected else None),
                        self._rejected[0] if self._rejected else None)
