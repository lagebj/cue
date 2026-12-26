"""Storage accounting and admission (ADR 0020, V4.1): one in-memory ledger, no I/O.

One accounting authority serves admission, `recheck`, health and the displayed available space. A filesystem reading
is only a snapshot: it reflects a committed write only if the measurement began after that commit (the logical
counter of `Sampler`). The ledger therefore keeps every committed write, and every residue left behind by a failed
operation, as **unobserved consumption** until a reading AND a usage scan that began after it have been published; it
is subtracted from both, so capacity that a finished operation consumed never reappears merely because the pending
table forgot it, and is never counted twice once a later reading includes it. Reservations hold the peak footprint
(final plus staging, temporary and extraction bytes) until commit, release or expansion.

Synchronisation boundary: the ledger's own lock covers every decision and reads the sampler under it (order: ledger,
then sampler; the sampler never calls the ledger). The collector calls `Sampler.refresh` and `set_usage` outside any
application lock; GO, STOP, navigation and HID never call this module. Limit: no userspace mechanism prevents an
unrelated process from writing between a check and a write. A writer must `recheck` before each large write against a
freshly refreshed reading and must treat ENOSPC as a normal failure that releases its reservation with the staging it
left behind (`release(token, remaining=...)`).
"""
import itertools
import threading
from dataclasses import dataclass, field
from typing import Mapping

from . import policy as P

MAX_PENDING = 64
MAX_UNOBSERVED = 256


@dataclass(frozen=True)
class Request:
    category: str
    final_bytes: int      # physical bytes that remain once the work is published (already de-duplicated)
    peak_bytes: int       # the most the work occupies at once: final plus staging, temporary and scratch copies
    staging_category: str | None = None   # where the (peak - final) bytes are accounted; None: the same category


@dataclass(frozen=True)
class Decision:
    ok: bool
    reasons: tuple = ()          # stable codes (policy.REFUSAL_REASONS); empty when admitted
    detail: Mapping = field(default_factory=dict)   # bounded numbers that explain the refusal
    token: int | None = None     # the reservation, when admitted

    def __bool__(self) -> bool:
        return self.ok

    @property
    def reason(self) -> str | None:
        return self.reasons[0] if self.reasons else None


def novel_bytes(assets: Mapping[str, int], known) -> int:
    """Bytes a new piece of work really adds: assets by content identity not already stored. A digest already held
    (by any song, build or category) costs nothing, and a digest named twice is counted once."""
    return sum(int(n) for d, n in assets.items() if d not in known)


def _natural(n) -> bool:
    return type(n) is int and n >= 0


class Ledger:
    def __init__(self, policy: P.Policy, sampler: P.Sampler, max_pending: int = MAX_PENDING):
        self.policy = policy
        self.sampler = sampler
        self._lock = threading.Lock()
        self._usage: dict[str, int] = {}
        self._usage_k = 0
        self._pending: dict[int, tuple] = {}      # token -> (category, final, peak, staging_category)
        self._unobserved: list[tuple] = []        # (category, bytes, commit counter)
        self._ids = itertools.count(1)
        self._max_pending = max_pending

    # -- inputs, pushed by the collector; in-memory only ------------------------------------------------
    def begin_scan(self) -> int:
        """The collector calls this immediately BEFORE it measures usage and passes the number to `set_usage`."""
        return self.sampler.tick()

    def set_usage(self, usage: Mapping[str, int], scan: int | None = None) -> bool:
        """Physical bytes by category as measured by a scan that began at `scan`. A scan that began before the one
        already published is ignored, and committed writes the scan cannot have seen stay counted."""
        clean = {k: v for k, v in usage.items() if k in self.policy.categories and _natural(v)}
        with self._lock:
            if scan is None:
                scan = self.sampler.tick()
            if scan <= self._usage_k:
                return False
            self._usage, self._usage_k = clean, scan
            self._prune()
            return True

    def _prune(self):
        _, sk = self.sampler.observed()
        floor = min(sk, self._usage_k)
        self._unobserved = [e for e in self._unobserved if e[2] >= floor]

    def _unreflected(self, k: int, cat: str | None = None) -> int:
        return sum(b for c, b, at in self._unobserved if at >= k and (cat is None or c == cat))

    def usage(self) -> dict[str, int]:
        """Resident bytes by category: the last scan plus committed writes it cannot have seen."""
        with self._lock:
            return self._effective_usage()

    def _effective_usage(self):
        out = dict(self._usage)
        for c, b, at in self._unobserved:
            if at >= self._usage_k:
                out[c] = out.get(c, 0) + b
        return out

    def pending(self) -> tuple[int, dict[str, int]]:
        """(total peak bytes held for admitted work, charged bytes by category)."""
        with self._lock:
            return self._pending_locked()

    def _pending_locked(self, skip: int | None = None):
        peak, by_cat = 0, {}
        for t, (cat, f, pk, st) in self._pending.items():
            if t == skip:
                continue
            peak += pk
            by_cat[cat] = by_cat.get(cat, 0) + f + (0 if st else pk - f)
            if st:
                by_cat[st] = by_cat.get(st, 0) + pk - f
        return peak, by_cat

    def _view(self):
        """The one reading every decision uses: the fresh sample minus consumption it cannot have seen. Under lock."""
        s, k = self.sampler.observed()
        if s is None:
            return None
        u = self._unreflected(k)
        return P.Sample(s.total, max(0, s.free - u), max(0, s.available - u), s.taken)

    def health(self) -> P.Health:
        with self._lock:
            peak, _ = self._pending_locked()
            view = self._view()
        return P.evaluate(view, self.policy, peak, self.sampler.age())

    # -- decisions ---------------------------------------------------------------------------------------
    def _decide(self, req: Request, skip: int | None = None) -> Decision:
        """Under the lock. `skip` excludes the caller's own reservation (expansion)."""
        if not isinstance(req, Request) or not _natural(req.final_bytes) or not _natural(req.peak_bytes) \
                or req.peak_bytes < req.final_bytes:
            return Decision(False, (P.REQUEST_INVALID,))
        cat = self.policy.categories.get(req.category)
        st = self.policy.categories.get(req.staging_category) if req.staging_category else None
        if cat is None or (req.staging_category and st is None):
            return Decision(False, (P.CATEGORY_UNKNOWN,))
        view = self._view()
        if view is None:
            return Decision(False, (P.STORAGE_STATE_UNKNOWN,))
        if skip is None and len(self._pending) >= self._max_pending:
            return Decision(False, (P.TOO_MANY_PENDING,), {'pending': len(self._pending)})
        peak, charged = self._pending_locked(skip)
        usage = self._effective_usage()
        reasons, detail = [], {}
        if cat.item_ceiling is not None and req.final_bytes > cat.item_ceiling:
            reasons.append(P.ITEM_CEILING_EXCEEDED)
            detail['item_ceiling'] = cat.item_ceiling
        extra = req.peak_bytes - req.final_bytes
        charges = {cat.id: req.final_bytes + (0 if st else extra)}
        if st:
            charges[st.id] = charges.get(st.id, 0) + extra
        for cid, add in charges.items():
            c = self.policy.categories[cid]
            held = usage.get(cid, 0) + charged.get(cid, 0)
            if c.ceiling is not None and held + add > c.ceiling:     # the PEAK footprint counts against the ceiling
                reasons.append(P.CATEGORY_CEILING_EXCEEDED)
                detail.update(category=cid, ceiling=c.ceiling, category_held=held)
        room = view.available - peak - req.peak_bytes
        if room < self.policy.reserve_bytes:
            reasons.append(P.RESERVE_WOULD_BE_BREACHED)
            detail.update(reserve=self.policy.reserve_bytes, would_remain=room)
        return Decision(False, tuple(dict.fromkeys(reasons)), detail) if reasons else Decision(True)

    def admit(self, req: Request) -> Decision:
        """Admit and RESERVE, or refuse with stable reasons. All checks are independent and all failing reasons are
        listed; nothing is reclaimed to make room."""
        with self._lock:
            d = self._decide(req)
            if not d.ok:
                return d
            token = next(self._ids)
            self._pending[token] = (req.category, req.final_bytes, req.peak_bytes, req.staging_category)
            return Decision(True, (), {}, token)

    def expand(self, token: int, req: Request) -> Decision:
        """Grow an admitted reservation (an operation that turned out to need more). Admitted like new work, the
        old reservation excluded; refused growth leaves the old reservation untouched."""
        with self._lock:
            if token not in self._pending:
                return Decision(False, (P.RESERVATION_UNKNOWN,))
            d = self._decide(req, skip=token)
            if d.ok:
                self._pending[token] = (req.category, req.final_bytes, req.peak_bytes, req.staging_category)
                return Decision(True, (), {}, token)
            return d

    def recheck(self, token: int, remaining: int) -> Decision:
        """While writing: the reserve must still hold for what is left to write, against the current view (fresh
        reading minus unobserved consumption). Callers refresh the sampler first; external growth, an unknown
        state or a failed measurement stops the work safely."""
        with self._lock:
            view = self._view()
            if view is None:
                return Decision(False, (P.STORAGE_STATE_UNKNOWN,))
            if token not in self._pending or not _natural(remaining):
                return Decision(False, (P.REQUEST_INVALID,))
            others, _ = self._pending_locked(skip=token)
            room = view.available - others - remaining
            if room < self.policy.reserve_bytes:
                return Decision(False, (P.RESERVE_WOULD_BE_BREACHED,),
                                {'reserve': self.policy.reserve_bytes, 'would_remain': room})
            return Decision(True, (), {}, token)

    def _note(self, cat: str, n: int):
        if n > 0:
            self._unobserved.append((cat, n, self.sampler.count()))
            del self._unobserved[:-MAX_UNOBSERVED]      # bounded; the oldest are long since reflected

    def release(self, token: int, remaining: int = 0) -> bool:
        """The work failed or was cancelled. `remaining` is the number of bytes it left on disk (staging that was not
        reclaimed); they stay counted as unobserved consumption until a reading after this call includes them. Only
        bytes actually reclaimed are given back. Idempotent."""
        with self._lock:
            held = self._pending.pop(token, None)
            if held is None:
                return False
            cat, final, peak, st = held
            if _natural(remaining) and remaining:
                self._note(st or ('temporary' if 'temporary' in self.policy.categories else cat), min(remaining, peak))
            return True

    def commit(self, token: int, actual_bytes: int | None = None, residue: int = 0) -> Decision:
        """The work is published. `actual_bytes` (default: the reserved final) is what now stays on disk and may not
        exceed the reservation: growing needs `expand` first. `residue` is staging left behind. Both stay counted
        as unobserved consumption until a reading and a scan that began after this call exist."""
        with self._lock:
            held = self._pending.get(token)
            if held is None:
                return Decision(False, (P.RESERVATION_UNKNOWN,))
            cat, final, peak, st = held
            n = final if actual_bytes is None else actual_bytes
            if not _natural(n) or not _natural(residue):
                return Decision(False, (P.REQUEST_INVALID,))
            if n > final or n + residue > peak:
                return Decision(False, (P.COMMIT_EXCEEDS_RESERVATION,), {'reserved': final, 'actual': n})
            del self._pending[token]
            self._note(cat, n)
            self._note(st or cat, residue)
            return Decision(True, (), {}, token)
