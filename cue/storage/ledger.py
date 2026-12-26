"""Storage accounting and admission (ADR 0020, V4.1): one in-memory ledger, no I/O.

Admission is decided against: a FRESH filesystem reading, the global reserve, the category ceiling, the per-item
ceiling and the peak footprint of work already admitted (reservations), so concurrent requests cannot oversubscribe
the disk. A shared asset is stored and counted once (`novel_bytes`); usage is physical bytes by stored object, never
the sum of logical references. A missing, failed or stale reading refuses new work and never disturbs playback: the
ledger only answers questions, it never deletes, evicts or starts anything.
"""
import itertools
import threading
from dataclasses import dataclass, field
from typing import Mapping

from . import policy as P

MAX_PENDING = 64


@dataclass(frozen=True)
class Request:
    category: str
    final_bytes: int      # physical bytes that remain once the work is published (already de-duplicated)
    peak_bytes: int       # the most the work occupies at once: final plus staging, temporary and scratch copies


@dataclass(frozen=True)
class Decision:
    ok: bool
    reasons: tuple = ()          # stable codes (policy.REFUSAL_REASONS); empty when admitted
    detail: Mapping = field(default_factory=dict)   # bounded numbers that explain the refusal
    token: int | None = None     # the reservation, when admitted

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
        self._pending: dict[int, tuple[str, int, int]] = {}
        self._ids = itertools.count(1)
        self._max_pending = max_pending

    # -- inputs, pushed by the collector; in-memory only ------------------------------------------------
    def set_usage(self, usage: Mapping[str, int]) -> None:
        """Physical bytes by category as last measured (shared assets already counted once)."""
        clean = {k: v for k, v in usage.items() if k in self.policy.categories and _natural(v)}
        with self._lock:
            self._usage = clean

    def usage(self) -> dict[str, int]:
        with self._lock:
            return dict(self._usage)

    def pending(self) -> tuple[int, dict[str, int]]:
        """(total peak bytes held for admitted work, final bytes by category)."""
        with self._lock:
            return self._pending_locked()

    def _pending_locked(self, skip: int | None = None):
        peak, final = 0, {}
        for t, (cat, f, pk) in self._pending.items():
            if t != skip:
                peak += pk
                final[cat] = final.get(cat, 0) + f
        return peak, final

    def health(self) -> P.Health:
        peak, _ = self.pending()
        return P.evaluate(self.sampler.current(), self.policy, peak, self.sampler.age())

    # -- decisions ---------------------------------------------------------------------------------------
    def admit(self, req: Request) -> Decision:
        """Admit and RESERVE, or refuse with stable reasons. All checks are independent and all failing reasons are
        listed (the first is the most fundamental); nothing is reclaimed to make room."""
        if not isinstance(req, Request) or not _natural(req.final_bytes) or not _natural(req.peak_bytes) \
                or req.peak_bytes < req.final_bytes:
            return Decision(False, (P.REQUEST_INVALID,))
        cat = self.policy.categories.get(req.category)
        if cat is None:
            return Decision(False, (P.CATEGORY_UNKNOWN,))
        sample = self.sampler.current()
        if sample is None:
            return Decision(False, (P.STORAGE_STATE_UNKNOWN,))
        with self._lock:
            if len(self._pending) >= self._max_pending:
                return Decision(False, (P.TOO_MANY_PENDING,), {'pending': len(self._pending)})
            peak, final = self._pending_locked()
            reasons, detail = [], {}
            if cat.item_ceiling is not None and req.final_bytes > cat.item_ceiling:
                reasons.append(P.ITEM_CEILING_EXCEEDED)
                detail['item_ceiling'] = cat.item_ceiling
            held = self._usage.get(cat.id, 0) + final.get(cat.id, 0)
            if cat.ceiling is not None and held + req.final_bytes > cat.ceiling:
                reasons.append(P.CATEGORY_CEILING_EXCEEDED)
                detail.update(ceiling=cat.ceiling, category_held=held)
            room = sample.available - peak - req.peak_bytes
            if room < self.policy.reserve_bytes:
                reasons.append(P.RESERVE_WOULD_BE_BREACHED)
                detail.update(reserve=self.policy.reserve_bytes, would_remain=room)
            if reasons:
                return Decision(False, tuple(reasons), detail)
            token = next(self._ids)
            self._pending[token] = (cat.id, req.final_bytes, req.peak_bytes)
            return Decision(True, (), {}, token)

    def recheck(self, token: int, remaining: int) -> Decision:
        """While writing: the reserve must still hold for what is left to write, against a FRESH reading (external
        growth of the filesystem, or a failed measurement, stops the work safely)."""
        sample = self.sampler.current()
        if sample is None:
            return Decision(False, (P.STORAGE_STATE_UNKNOWN,))
        with self._lock:
            if token not in self._pending or not _natural(remaining):
                return Decision(False, (P.REQUEST_INVALID,))
            others, _ = self._pending_locked(skip=token)
            room = sample.available - others - remaining
            if room < self.policy.reserve_bytes:
                return Decision(False, (P.RESERVE_WOULD_BE_BREACHED,),
                                {'reserve': self.policy.reserve_bytes, 'would_remain': room})
            return Decision(True, (), {}, token)

    def release(self, token: int) -> bool:
        """Abandon a reservation (failure, cancellation, completion). Idempotent."""
        with self._lock:
            return self._pending.pop(token, None) is not None

    def commit(self, token: int, actual_bytes: int | None = None) -> bool:
        """The work is published: its reservation becomes resident usage (`actual_bytes`, else the reserved final)
        until the next measurement replaces the usage figures."""
        with self._lock:
            held = self._pending.pop(token, None)
            if held is None:
                return False
            cat, final, _ = held
            n = final if actual_bytes is None or not _natural(actual_bytes) else actual_bytes
            self._usage[cat] = self._usage.get(cat, 0) + n
            return True
