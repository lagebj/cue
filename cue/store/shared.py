"""The ONE storage authority of a filesystem shared by the USB cache and the durable store (ADR 0020, V4.2).

Two ledgers over one filesystem would each believe they own the free-space reserve. Here there is one `Ledger`, one
`Sampler`, one usage collector whose scan merges every registered source (each physical byte is reported by exactly one
source, so nothing is counted twice and identical audio held both in the cache and in the store is, correctly, two
physical copies), and one **writers mutex**. Physical writers on this filesystem (a store transaction, and a cache
import when it is attached through `cache_write`) are SERIALISED by that mutex, so their reservations cannot interleave
into an oversubscription; the ledger additionally holds each admitted operation's peak footprint, so a cross-process
writer or any other growth is caught by the recheck against a fresh reading before every large write.

Nothing here runs on GO, STOP, navigation or HID. The deployed appliance does not open a store and does not attach the
cache to this object (no V2 dependency of ordinary playback); its USB-only import path is unchanged."""
import os
import threading
import time

from ..storage import policy as P
from ..storage.ledger import Ledger, Request
from . import errors as E


class Admission:
    """The admission lifecycle of one operation across one or more (category) reservations: initial admission, peak
    recheck while writing, explicit expansion, commit of actual bytes and residue, or failure with residue. All
    reservations are admitted or none is."""

    def __init__(self, shared: 'SharedStorage', requests):
        self.shared, self.requests, self.tokens = shared, list(requests), []
        self.done = False

    def __enter__(self):
        self.shared.sampler.refresh()
        for r in self.requests:
            d = self.shared.ledger.admit(r)
            if not d.ok:
                for t in self.tokens:                       # all or none; nothing was written yet
                    self.shared.ledger.release(t, remaining=0)
                self.tokens = []
                self.done = True
                raise E.StoreError(E.STORAGE_REFUSED, 'storage admission refused: ' + ', '.join(d.reasons),
                                   {'reasons': list(d.reasons), **{k: v for k, v in d.detail.items()}})
            self.tokens.append(d.token)
        return self

    def __exit__(self, et, ev, tb):
        if not self.done and et is not None:
            self.fail()                # an exception that nobody accounted for: the whole footprint may be on disk
        return False

    def recheck(self, index: int, remaining: int) -> None:
        """Re-judge existing admitted work against a fresh reading and ONE accounting (unresolved residue stops it)."""
        # `remaining` is judged as given: a need beyond the admitted footprint is REFUSED by the ledger (growth needs an
        # explicit `expand` before writing), never clamped into the reservation.
        self.shared.sampler.refresh()
        d = self.shared.ledger.recheck(self.tokens[index], remaining)
        if not d.ok:
            raise E.StoreError(E.STORAGE_REFUSED, 'storage can no longer take this write: ' + ', '.join(d.reasons),
                               {'reasons': list(d.reasons)})

    def add(self, request: Request) -> int:
        """Admit one more reservation to this operation (content whose owning category was only discovered while
        ingesting). Refused growth leaves the operation exactly as it was. Returns the new reservation's index."""
        self.shared.sampler.refresh()
        d = self.shared.ledger.admit(request)
        if not d.ok:
            raise E.StoreError(E.STORAGE_REFUSED, 'storage cannot take the category this content belongs to: '
                               + ', '.join(d.reasons), {'reasons': list(d.reasons)})
        self.tokens.append(d.token)
        self.requests.append(request)
        return len(self.tokens) - 1

    def expand(self, index: int, request: Request) -> None:
        self.shared.sampler.refresh()
        d = self.shared.ledger.expand(self.tokens[index], request)
        if not d.ok:
            raise E.StoreError(E.STORAGE_REFUSED, 'storage cannot take the larger footprint: ' + ', '.join(d.reasons),
                               {'reasons': list(d.reasons)})
        self.requests[index] = request

    def finish(self, outcomes) -> bool:
        """`outcomes`: per reservation, (actual final bytes now on disk, staging bytes still on disk). Settles every
        reservation and returns True only when the ledger accepted every report. A refused report (the bytes exceed
        what was reserved) is accounted by the ledger as unresolved residue; a settlement that raises releases the
        remaining reservations with their whole admitted footprint accounted. Never raises: the caller's commit
        already happened and must not be reported as failed because bookkeeping failed."""
        self.done = True
        ok = True
        for k, t in enumerate(self.tokens):
            try:
                actual, residue = outcomes[k]
                ok = bool(self.shared.ledger.commit(t, actual, residue).ok) and ok
            except Exception:
                ok = False
                try:
                    self.shared.ledger.release(t, remaining=None)
                except Exception:
                    pass
        return ok

    def fail(self, residues=None) -> bool:
        """The operation failed. `residues`: per reservation, {category: bytes} left on disk, or None when unknown (the
        whole admitted footprint is then accounted and reconciliation is required). EVERY acquired reservation reaches
        a terminal state whatever their number: a missing entry is unknown (conservative), a malformed or refused
        report is accounted by the ledger as unresolved, and a settlement that raises falls back to the whole footprint
        without stopping the others. TOTAL: it never raises (the caller is propagating the operation's own error).
        Returns True only when every reservation was settled exactly as reported."""
        if self.done:
            return True
        self.done = True
        ok = True
        for k, t in enumerate(self.tokens):
            r = residues[k] if residues is not None and k < len(residues) else None
            try:
                d = self.shared.ledger.release(t, remaining=None) if r is None else self.shared.ledger.release(t, residue=r)
                ok = bool(d.ok) and r is not None and ok
            except Exception:
                ok = False
                try:
                    self.shared.ledger.release(t, remaining=None)
                except Exception:
                    pass
        return ok


class SharedStorage:
    def __init__(self, path: str, policy: P.Policy, measure=None, clock=time.monotonic):
        self.path = path
        self.sampler = P.Sampler(path, measure, clock)
        self.ledger = Ledger(policy, self.sampler)
        self.writers = threading.RLock()
        self._sources: dict = {}
        self._claimed: dict = {}
        self.collect_failure: str | None = None

    # -- registry --------------------------------------------------------------------------------------------
    def claim(self, name: str, root: str) -> None:
        """A managed root belongs to exactly one participant; nested or overlapping roots would count bytes twice."""
        real = os.path.realpath(root)
        for other, r in self._claimed.items():
            if other != name and (real == r or real.startswith(r + os.sep) or r.startswith(real + os.sep)):
                raise E.StoreError(E.UNSAFE_PATH, f'{name} overlaps the managed root of {other}')
        self._claimed[name] = real

    def register(self, name: str, source) -> None:
        """`source()` returns {category: physical bytes} for the root it owns. Collector-side, may block."""
        self._sources[name] = source

    def register_cache(self, cache, root: str | None = None) -> None:
        """The legacy USB cache reports everything under its root as `usb_cache` (ADR 0007: its ceiling counts
        staging and measurements too). Read-only: the cache itself is not modified or coupled."""
        self.claim('cache', root or cache.root)
        self.register('cache', lambda: {'usb_cache': cache.usage()})

    # -- collector ---------------------------------------------------------------------------------------------
    def collect(self) -> bool:
        """Refresh the reading, then begin a scan BEFORE measuring usage, then publish. A failing source leaves the
        previous usage in place (stale usage stays conservative: unobserved consumption is still held). Collector
        side only: never from GO, STOP, navigation, HID or a request handler."""
        self.sampler.refresh()
        scan = self.ledger.begin_scan()
        usage: dict = {}
        try:
            for src in list(self._sources.values()):
                for c, n in src().items():
                    usage[c] = usage.get(c, 0) + n
        except OSError as e:
            self.collect_failure = type(e).__name__
            return False
        self.collect_failure = None
        return self.ledger.set_usage(usage, scan)

    # -- serialised cache writer ---------------------------------------------------------------------------------
    def cache_write(self, need: int):
        """Context for the legacy cache's writer when it is attached (not done on the deployed appliance): holds the
        writers mutex, so a store transaction and a cache import never run together, and admits `need` allocated
        bytes against the same ledger. Use `with shared.cache_write(n) as adm:` then `adm.finish([(n, 0)])`."""
        outer = self

        class _Ctx(Admission):
            def __enter__(self_inner):
                outer.writers.acquire()
                try:
                    return super().__enter__()
                except BaseException:
                    outer.writers.release()
                    raise

            def __exit__(self_inner, et, ev, tb):
                try:
                    return super().__exit__(et, ev, tb)
                finally:
                    outer.writers.release()
        return _Ctx(self, [Request('usb_cache', need, need)])
