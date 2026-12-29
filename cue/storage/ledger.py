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
MAX_UNOBSERVED = 64     # a bound on entries; reaching it CONSOLIDATES (never discards): see `_note`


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
        self._unobserved: list[tuple] = []        # (category, bytes, tick, unresolved)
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

    def _unresolved(self) -> bool:
        """True while physical bytes beyond an authorisation are not yet reflected by a reading and a scan."""
        _, sk = self.sampler.observed()
        floor = min(sk, self._usage_k)
        return any(u and at >= floor for _, _, at, u in self._unobserved)

    def _unreflected(self, k: int, cat: str | None = None) -> int:
        return sum(b for c, b, at, _ in self._unobserved if at >= k and (cat is None or c == cat))

    def unresolved(self) -> bool:
        """Public form of the unresolved test: True while bytes beyond an authorisation await a reading and a scan."""
        with self._lock:
            return self._unresolved()

    def usage(self) -> dict[str, int]:
        """Resident bytes by category: the last scan plus committed writes it cannot have seen."""
        with self._lock:
            return self._effective_usage()

    def _effective_usage(self):
        out = dict(self._usage)
        for c, b, at, _ in self._unobserved:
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
            unresolved = self._unresolved()
        return P.evaluate(view, self.policy, peak, self.sampler.age(), unresolved)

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
        if self._unresolved():
            return Decision(False, (P.RECONCILIATION_REQUIRED,))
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

    def probe(self, requests) -> Decision:
        """Would these requests be admitted TOGETHER, in order, right now? The very decision `admit` makes for each (one `_decide`), judged against
        what the earlier ones would hold, with nothing left reserved afterwards: planning asks, execution reserves (PR 39 F05)."""
        with self._lock:
            added = []
            try:
                for req in requests:
                    d = self._decide(req)
                    if not d.ok:
                        return d
                    token = next(self._ids)
                    self._pending[token] = (req.category, req.final_bytes, req.peak_bytes, req.staging_category)
                    added.append(token)
                return Decision(True)
            finally:
                for t in added:
                    self._pending.pop(t, None)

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
        """Validation of EXISTING admitted work while it writes; never an implicit expansion. `remaining` is what the
        operation may still write: at most its admitted peak footprint (growth needs `expand`), within the category
        and staging allocations it was admitted under and the global reserve, judged against the current view (fresh
        reading minus unobserved consumption). Callers refresh the sampler first; external growth, an unknown state
        or a failed measurement stops the work safely."""
        with self._lock:
            held = self._pending.get(token)
            if held is None:
                return Decision(False, (P.RESERVATION_UNKNOWN,))
            if not _natural(remaining):
                return Decision(False, (P.REQUEST_INVALID,))
            view = self._view()
            if view is None:
                return Decision(False, (P.STORAGE_STATE_UNKNOWN,))
            if self._unresolved():
                # Existing writers and new admissions use ONE accounting (V4.2, PR 27 final review): a fresh filesystem
                # reading alone does not make category usage trustworthy, so an admitted write may not continue
                # until a reading AND a usage scan that began after the residue have been published.
                return Decision(False, (P.RECONCILIATION_REQUIRED,), {'unresolved': True})
            cat, final, peak, st = held
            if remaining > peak:
                return Decision(False, (P.RECHECK_EXCEEDS_RESERVATION,), {'admitted': peak, 'requested': remaining})
            reasons, detail = [], {}
            others, charged = self._pending_locked(skip=token)
            usage = self._effective_usage()
            main = min(remaining, final)
            charges = {cat: main}
            extra = remaining - main
            if extra:
                charges[st or cat] = charges.get(st or cat, 0) + extra
            for cid, add in charges.items():
                c = self.policy.categories[cid]
                held_c = usage.get(cid, 0) + charged.get(cid, 0)
                if c.ceiling is not None and held_c + add > c.ceiling:
                    reasons.append(P.CATEGORY_CEILING_EXCEEDED)
                    detail.update(category=cid, ceiling=c.ceiling)
            room = view.available - others - remaining
            if room < self.policy.reserve_bytes:
                reasons.append(P.RESERVE_WOULD_BE_BREACHED)
                detail.update(reserve=self.policy.reserve_bytes, would_remain=room)
            return Decision(False, tuple(dict.fromkeys(reasons)), detail) if reasons else Decision(True, (), {}, token)

    def _note(self, cat: str, n: int, unresolved: bool = False):
        """Record physical bytes a finished or failed operation left on disk, until a reading AND a scan that began
        later include them. Never discards: past the bound, entries of one category and flag are CONSOLIDATED into
        one whose tick is the latest of them, so they leave accounting only when the newest is reconciled (always
        conservative, never lossy). The bound is entries, and the consolidated size is at most categories x 2."""
        if n <= 0:
            return
        self._unobserved.append((cat, n, self.sampler.count(), unresolved))
        self._prune()
        if len(self._unobserved) > MAX_UNOBSERVED:
            merged: dict[tuple, list] = {}
            for c, b, at, u in self._unobserved:
                m = merged.setdefault((c, u), [0, 0])
                m[0] += b
                m[1] = max(m[1], at)
            self._unobserved = [(c, b, at, u) for (c, u), (b, at) in merged.items()]

    def _spend(self, token: int, held: tuple, actual, residue, outcome: str) -> Decision:
        """Remove the reservation and account what is physically there, under the lock. `actual` stays (the final
        bytes), `residue` is staging left behind. Anything beyond what was authorised is still accounted (a refusal
        never erases bytes that exist), flagged unresolved, and restricts admission until reconciled."""
        cat, final, peak, st = held
        del self._pending[token]
        stage_cat = st or cat
        stage_allow = peak - final
        if not (_natural(actual) and _natural(residue)):
            # unknown or invalid: conservatively the whole admitted footprint may be on disk
            self._note(cat, final, True)
            self._note(stage_cat, stage_allow, True)
            return Decision(False, (P.REQUEST_INVALID,), {'accounted_bytes': peak, 'unresolved': True})
        if outcome == 'release':       # a failed operation may have left anything up to its whole admitted footprint
            over = residue > peak
        else:
            over = actual > final or residue > stage_allow or actual + residue > peak
        self._note(cat, actual, over and actual > final)
        self._note(stage_cat, residue, over)
        if over:
            return Decision(False, (P.COMMIT_EXCEEDS_RESERVATION if outcome == 'commit' else P.RELEASE_EXCEEDS_RESERVATION,),
                            {'reserved_final': final, 'reserved_staging': stage_allow, 'actual': actual,
                             'residue': residue, 'accounted_bytes': actual + residue, 'unresolved': True})
        return Decision(True, (), {'accounted_bytes': actual + residue}, token)

    def _spend_split(self, token: int, held: tuple, residue) -> Decision:
        """Release with residue stated PER CATEGORY: the bytes are accounted where they are. A category beyond what
        the reservation allowed it, an unknown category or a malformed report is still accounted in full and flagged
        unresolved (admission and every admitted writer wait for a reading and a scan that began later)."""
        cat, final, peak, st = held
        del self._pending[token]
        stage = st or cat
        allow = {cat: final + (peak - final if stage == cat else 0)}
        if stage != cat:
            allow[stage] = peak - final
        ok = isinstance(residue, Mapping) and all(type(v) is int and v >= 0 for v in residue.values())
        if not ok or any(c not in self.policy.categories for c in residue):
            self._note(cat, final, True)
            self._note(stage, peak - final, True)
            known = {c: v for c, v in (residue.items() if isinstance(residue, Mapping) else ())
                     if c in self.policy.categories and type(v) is int and v > 0}
            for c, v in known.items():
                self._note(c, v, True)
            return Decision(False, (P.REQUEST_INVALID,), {'accounted_bytes': peak, 'unresolved': True})
        over = False
        for c, n in residue.items():
            bad = n > allow.get(c, 0)
            over = over or bad
            self._note(c, n, bad)
        total = sum(residue.values())
        if over:
            return Decision(False, (P.RELEASE_EXCEEDS_RESERVATION,),
                            {'reserved_final': final, 'reserved_staging': peak - final, 'residue': total,
                             'accounted_bytes': total, 'unresolved': True})
        return Decision(True, (), {'accounted_bytes': total}, token)

    def release(self, token: int, remaining=0, residue=None) -> Decision:
        """The work failed or was cancelled. `residue` ({category: bytes}) states exactly what it left on disk and where;
        it is the form real writers use. The scalar `remaining` states only a total (0: everything confirmed
        reclaimed). A total is accounted in full even if it exceeds the reservation (the decision then reports the
        violation and admission is restricted until a later reading and scan reconcile it); when the reservation has a
        separate staging category a non-zero total cannot say which category holds the bytes, so it is accounted
        (staging allowance first, the rest in the main category) and flagged unresolved until reconciled. An unknown
        or invalid report is accounted as the whole admitted footprint. Unknown tokens are refused, so a repeated
        release is safe."""
        with self._lock:
            held = self._pending.get(token)
            if held is None:
                return Decision(False, (P.RESERVATION_UNKNOWN,))
            if residue is not None:
                return self._spend_split(token, held, residue)
            cat, final, peak, st = held
            if st and st != cat and _natural(remaining) and 0 < remaining <= peak:
                del self._pending[token]
                in_stage = min(remaining, peak - final)
                self._note(st, in_stage, True)
                self._note(cat, remaining - in_stage, True)
                return Decision(True, (), {'accounted_bytes': remaining, 'unresolved': True}, token)
            return self._spend(token, held, 0, remaining, 'release')

    def commit(self, token: int, actual_bytes: int | None = None, residue=0) -> Decision:
        """The work is published. `actual_bytes` (default: the reserved final) stays on disk and may not exceed the
        reservation's final bytes; `residue` is staging left behind and may not exceed the reserved staging bytes
        (growth needs `expand` BEFORE writing). A report beyond that is refused AND accounted: the reservation ends
        as a failed, unresolved operation, because the bytes exist. Repeating a commit is refused."""
        with self._lock:
            held = self._pending.get(token)
            if held is None:
                return Decision(False, (P.RESERVATION_UNKNOWN,))
            return self._spend(token, held, held[1] if actual_bytes is None else actual_bytes, residue, 'commit')
