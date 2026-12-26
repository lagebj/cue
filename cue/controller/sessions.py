"""Controller sessions: bounded identity, ordering and duplicate protection (ADR 0023).

A session is the logical lifetime of one admitted connection. It is created by `open`, ends at `close`, and is
never resumed: a reconnect is a new session with a new identity, an empty history and no queued commands.
Everything here is bounded: at most MAX_LIVE sessions, HISTORY remembered request identities and
MAX_OUTSTANDING in-flight requests per session; closed sessions leave nothing behind. Pure, in-memory and
thread-safe under one short lock; nothing blocks inside it.
"""
import secrets
import threading
from collections import OrderedDict
from dataclasses import dataclass, field

MAX_LIVE = 4
HISTORY = 64
MAX_OUTSTANDING = 4


@dataclass
class Session:
    id: str
    label: str
    grants: frozenset
    last_seq: int = 0            # highest sequence number RESERVED (replay and flood protection)
    admitted_seq: int = 0        # highest sequence number that reached the admission point (ordering of effects)
    pending_confirmation: int | None = None   # nonce of the one outstanding confirmation, single use
    confirm_nonce: int = 0
    outstanding: int = 0
    snapshot_seq: int = 0
    history: OrderedDict = field(default_factory=OrderedDict)   # request id -> (outcome, reason)


@dataclass(frozen=True)
class Refusal:
    reason: str
    duplicate_of: str | None = None


class SessionTable:
    def __init__(self, rng=None):
        self._lock = threading.Lock()
        self._live: dict[str, Session] = {}
        self._rng = rng or (lambda: secrets.token_hex(8))
        self._opened = 0     # monotonic: a session identity is never reused during the life of the process

    def __len__(self):
        with self._lock:
            return len(self._live)

    def open(self, label: str, grants) -> Session | None:
        """A fresh session, or None when MAX_LIVE sessions already exist (a connection never evicts another)."""
        with self._lock:
            if len(self._live) >= MAX_LIVE:
                return None
            self._opened += 1
            sid = f's-{self._opened:x}-{self._rng()}'
            s = Session(sid, label, frozenset(grants))
            self._live[sid] = s
            return s

    def close(self, sid: str) -> bool:
        with self._lock:
            return self._live.pop(sid, None) is not None

    def get(self, sid: str) -> Session | None:
        with self._lock:
            return self._live.get(sid)

    def live(self) -> list[Session]:
        with self._lock:
            return list(self._live.values())

    def reserve(self, sid: str, request: str, seq: int) -> Session | Refusal:
        """Admit the request's identity and position, atomically, before anything executes. The sequence number
        is consumed even if a later check refuses the request, so a refused request can never be re-judged
        or replayed; a duplicate or older request is refused without effect, whatever its content."""
        with self._lock:
            s = self._live.get(sid)
            if s is None:
                return Refusal('SESSION_INVALID')
            if request in s.history:
                return Refusal('DUPLICATE_REQUEST', s.history[request][0])
            if seq <= s.last_seq:
                return Refusal('OUT_OF_ORDER_REQUEST')
            if s.outstanding >= MAX_OUTSTANDING:
                return Refusal('OUTSTANDING_LIMIT')
            s.last_seq = seq
            s.outstanding += 1
            s.history[request] = ('in_progress', None)
            while len(s.history) > HISTORY:
                s.history.popitem(last=False)
            return s

    def admit(self, sess: Session, seq: int) -> Refusal | None:
        """The ordering and ownership decision at the admission point, taken by the caller under the appliance
        arbitration lock. Reservation of a request's identity does NOT authorise execution: the request must still
        belong to a LIVE session (the very object that reserved it, so a reused identity could never match) and no
        later request of the session may already have been admitted. A superseded request is refused, never
        executed late and out of order."""
        with self._lock:
            if self._live.get(sess.id) is not sess:
                return Refusal('SESSION_INVALID')
            if seq < sess.admitted_seq:
                return Refusal('OUT_OF_ORDER_REQUEST')
            sess.admitted_seq = seq
            return None

    def issue_confirmation(self, sess: Session) -> int | None:
        """The single outstanding confirmation of a session (a newer one supersedes the older). Returns its nonce."""
        with self._lock:
            if self._live.get(sess.id) is not sess:
                return None
            sess.confirm_nonce += 1
            sess.pending_confirmation = sess.confirm_nonce
            return sess.pending_confirmation

    def consume_confirmation(self, sess: Session, nonce: int) -> bool:
        """Single use: a confirmation is valid once, for the nonce currently outstanding, and is spent even when a
        later check refuses the request."""
        with self._lock:
            if self._live.get(sess.id) is not sess or sess.pending_confirmation != nonce:
                return False
            sess.pending_confirmation = None
            return True

    def complete(self, sid: str, request: str, outcome: str, reason: str | None) -> None:
        with self._lock:
            s = self._live.get(sid)
            if s is None:
                return   # the session ended meanwhile: the answer has nowhere to go and nothing is invented
            s.outstanding = max(0, s.outstanding - 1)
            if request in s.history:
                s.history[request] = (outcome, reason)

    def next_snapshot_seq(self, sid: str) -> int | None:
        with self._lock:
            s = self._live.get(sid)
            if s is None:
                return None
            s.snapshot_seq += 1
            return s.snapshot_seq
