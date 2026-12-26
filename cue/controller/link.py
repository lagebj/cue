"""Receiver-side freshness of controller snapshots (ADR 0023; same guarantees as the v1 status contract, ADR 0015).

Mirrors `cue.presentation.StatusLink` for the controller snapshot: freshness is the RECEIVER's monotonic time
since the last snapshot that actually advanced (no wall clock is trusted); a replayed or reordered snapshot
never refreshes anything; a new application instance is recognised; an unsupported version is distinguishable
from a malformed message; stale or lost state is never presented as confirmed READY or PLAYING.
"""
import time
from dataclasses import dataclass

from cue.presentation import INCOMPATIBLE, INVALID, LIVE, STALE, STALE_AFTER, WAITING

from .messages import PROTOCOL, SNAPSHOT, SUPPORTED_VERSIONS, measure

LOST = 'lost'


@dataclass(frozen=True)
class LinkView:
    link: str                 # waiting | live | stale | lost | incompatible | invalid
    snapshot: dict | None     # last accepted snapshot; for stale and lost only the last KNOWN state
    headline: str             # what an operator display may claim
    note: str | None = None


class SnapshotLink:
    def __init__(self, stale_after: float = STALE_AFTER, clock=time.monotonic):
        self.stale_after = stale_after
        self._clock = clock
        self._snap: dict | None = None
        self._stream = None     # (application instance, session): a snapshot sequence is only comparable within one
        self._seq = 0
        self._advanced: float | None = None
        self._lost = False
        self._rejected: tuple[str, str] | None = None   # (link, note) of the last refused message

    def update(self, message) -> LinkView:
        if measure(message, SNAPSHOT):
            self._rejected = (INVALID, 'unreadable snapshot ignored')
            return self.view()
        if (type(message) is not dict or message.get('protocol') != PROTOCOL or message.get('type') != 'snapshot'
                or type(message.get('version')) is not int):
            self._rejected = (INVALID, 'unreadable snapshot ignored')
            return self.view()
        if message['version'] not in SUPPORTED_VERSIONS:
            self._rejected = (INCOMPATIBLE, 'unsupported protocol version')
            return self.view()
        inst, seq = message.get('instance'), message.get('seq')
        if type(inst) is not str or type(seq) is not int or seq < 1 or type(message.get('appliance')) is not dict:
            self._rejected = (INVALID, 'unreadable snapshot ignored')
            return self.view()
        stream = (inst, message.get('session'))
        first = self._stream
        new_instance = stream != self._stream
        if not new_instance and seq <= self._seq:
            return self.view()   # replayed or reordered: accepted state and its age are untouched
        self._snap, self._stream, self._seq = message, stream, seq
        self._advanced, self._lost, self._rejected = self._clock(), False, None
        return self.view(note='new application instance or session' if new_instance and first is not None else None)

    def lost(self) -> LinkView:
        """The connection ended. The last known state is kept only as a record, never as live state."""
        self._lost = True
        return self.view()

    def view(self, note=None) -> LinkView:
        if self._snap is None:
            if self._rejected:
                return LinkView(self._rejected[0], None, 'UNKNOWN', self._rejected[1])
            return LinkView(LOST if self._lost else WAITING, None, 'LINK LOST' if self._lost else 'UNKNOWN',
                            None)
        if self._lost:
            return LinkView(LOST, self._snap, 'LINK LOST', 'connection lost; showing the last known state only')
        if self._clock() - self._advanced > self.stale_after:
            return LinkView(STALE, self._snap, 'UNKNOWN', 'no fresh snapshot; the state is not confirmed')
        return LinkView(LIVE, self._snap, self._snap['appliance'].get('state', 'unknown').upper(),
                        note or (self._rejected[1] if self._rejected else None))
