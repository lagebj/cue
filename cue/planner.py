"""Builds the gain plan of one setlist: verified content first, stored measurements next, analysis last (ADR 0022).

Runs on the import worker thread and never under the application's arbitration lock; no hashing, no subprocess
and no file I/O happens in the GO path. Everything waits for idle through the same `Control.gate()` that import I/O
uses, and an analysis already running is killed the moment playback starts (`preempt`); the interrupted
measurement is discarded, never stored, and is repeated after the next idle gate. Nothing here starts, stops or
advances audio.

Identity before reuse (F01). A measurement belongs to CONTENT, and a manifest digest is only a claim about the
file that was imported. Before a stored or remembered result may be used, the planner establishes that the file
now in the cache really has that digest: freshly staged files were hashed by the import itself (`Asset.verified`,
bound to a stat signature so a later change is noticed); every other asset is hashed here, once per process while
its signature stays the same. A file that does not match is refused (never measured as the old content, never
stored under the old digest, never reported as verified). The cache stays managed storage that only Cue writes:
after preparation a file could still be changed by a process with write access to the cache directory (root, a
maintainer); that is the existing immutability boundary and is detected by `verify_on_start: checksums` and by
the next preparation, not prevented.
"""
import hashlib
import logging
import os
from collections import OrderedDict
from dataclasses import dataclass, replace
from typing import Callable, Sequence

from . import logs
from .importer import Cancelled, Control
from .loudness import METHOD, Analyser, Kind, Measurement
from .measurements import MeasurementStore, settled_signature, signature
from .normalization import Asset, GainPlan, NormalizationPolicy, decide

MEMORY_LIMIT = 256          # measurements kept in memory when they could not be persisted (a few KiB in total)
VERIFIED_LIMIT = 1024       # files remembered as verified in this process
HASH_CHUNK = 1 << 20
MAX_REVERIFY = 3           # re-verifications of one asset in one preparation before it is refused as unstable
NOT_PERSISTED = 'measurement not persisted (storage limit); it may be measured again later'


@dataclass(frozen=True)
class Verified:
    """The authoritative identity of the content of ONE preparation attempt: these exact bytes (as identified by
    `signature`) were hashed and have this SHA-256. A measurement may be made, stored, reused or turned into a
    decision only while the file still has this signature; any change invalidates it. `trusted` is False when the
    file's timestamps could not be related to the clock (a future change time, a file still changing): the signature
    then proves nothing by itself and every later check is backed by hashing the content again."""
    digest: str
    signature: tuple
    trusted: bool = True


class GainPlanner:
    def __init__(self, policy: NormalizationPolicy, analyser: Analyser, store: Callable[[], MeasurementStore],
                 on_activity: Callable[[str, str | None], None] | None = None, clock=None):
        self.policy, self.analyser, self._store = policy, analyser, store
        self.on_activity = on_activity or (lambda state, detail=None: None)
        self._clock = clock or {}                  # {'pause': fn, 'now_ns': fn}: injectable time (tests only)
        self._memory: OrderedDict[str, Measurement] = OrderedDict()     # valid but not persisted
        self._seen: OrderedDict[str, tuple] = OrderedDict()             # path -> (signature, digest) verified
        self.hashed: list[str] = []                                      # filenames hashed here (diagnostics)

    # -- identity ----------------------------------------------------------------------------------------
    def _settle(self, a: Asset, control: Control):
        """(signature, trusted) of `a.path`, settled for at most a few tens of milliseconds whatever the clock says;
        cancellation and the import deadline end the wait."""
        pause = self._clock.get('pause') or (lambda secs: control.cancel.wait(secs))
        sig, trusted = settled_signature(a.path, pause, self._clock.get('now_ns'))
        control.check()
        return sig, trusted

    def _hash(self, a: Asset, sig: tuple, control: Control) -> str | None:
        """None when the bytes at `a.path` hash to `a.digest` and the file did not move while it was read (one open
        descriptor; descriptor, path and `sig` must agree before and after); else a short refusal reason."""
        h = hashlib.sha256()
        try:
            with open(a.path, 'rb') as f:
                st = os.fstat(f.fileno())
                if (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_mode) != sig:
                    return 'content changed during verification'
                while True:
                    control.gate()                       # yields to playback; raises when cancelled or timed out
                    block = f.read(HASH_CHUNK)
                    if not block:
                        break
                    h.update(block)
                st2 = os.fstat(f.fileno())
        except OSError:
            return 'file not readable'
        self.hashed.append(a.filename)
        if signature(a.path) != sig or (st2.st_size, st2.st_mtime_ns, st2.st_ctime_ns) != (sig[2], sig[3], sig[4]):
            logs.event(logging.ERROR, 'content_changed_during_verification', filename=a.filename, digest=a.digest[:12])
            return 'content changed during verification'
        if h.hexdigest() != a.digest:
            logs.event(logging.ERROR, 'content_identity_mismatch', filename=a.filename, digest=a.digest[:12])
            return 'content does not match its recorded identity'
        return None

    def _verify(self, a: Asset, control: Control) -> Verified | str:
        """`Verified` when the bytes now at `a.path` hash to `a.digest`, bound to the signature they had while they
        were read; else a short refusal reason."""
        sig = signature(a.path)
        if sig is None:
            return 'file not readable'
        if a.verified and sig == a.signature:
            return Verified(a.digest, sig)               # hashed by this import moments ago (its signature trusted)
        if self._seen.get(a.path) == (sig, a.digest):
            return Verified(a.digest, sig)               # hashed by this process; the signature is unchanged
        sig, trusted = self._settle(a, control)          # a baseline that a later write cannot collide with
        if sig is None:
            return 'file not readable'
        why = self._hash(a, sig, control)
        if why:
            return why
        if trusted:
            self._seen[a.path] = (sig, a.digest)
            while len(self._seen) > VERIFIED_LIMIT:
                self._seen.popitem(last=False)
        return Verified(a.digest, sig, trusted)

    def _unchanged(self, a: Asset, v: Verified, control: Control) -> str | None:
        """None while the file is still what `v` verified; else why not. A trusted signature is enough; an untrusted
        one (timestamps that cannot be related to the clock) is backed by hashing the content again."""
        if signature(a.path) != v.signature:
            return 'content changed since verification'
        return None if v.trusted else self._hash(a, v.signature, control)

    def _current(self, a: Asset, v: Verified, control: Control, budget: list) -> Verified | str:
        """`v` while the file is still what it verified; otherwise the verification is void and the expected digest is
        verified again against the file as it is now (bounded by `budget`), never assumed."""
        why = self._unchanged(a, v, control)
        if why is None:
            return v
        if signature(a.path) == v.signature:             # untrusted baseline and the hash disagrees: the content differs
            return why
        logs.event(logging.WARNING, 'content_changed_since_verification', filename=a.filename, digest=a.digest[:12])
        self._seen.pop(a.path, None)
        if budget[0] <= 0:
            return 'content kept changing during preparation'
        budget[0] -= 1
        return self._verify(replace(a, verified=False, signature=None), control)

    def _known(self, digest: str, store: MeasurementStore, tool) -> Measurement | None:
        m = store.load(digest, METHOD, tool) if tool else None
        if m is None:
            r = self._memory.get(digest)
            if r is not None and r.method == METHOD and r.tool == tool:
                self._memory.move_to_end(digest)
                return r
        return m

    # -- planning ----------------------------------------------------------------------------------------
    def plan(self, setlist_id: str | None, assets: Sequence[Asset], control: Control) -> GainPlan:
        """The plan for `assets` under the policy. Raises `Cancelled`/`ImportFailure` (through `control`) when the
        work is cancelled, the source disappears or the deadline passes. Everything else is a decision: a failed
        or unmeasurable asset makes a refusing decision, never a number."""
        policy = self.policy
        store = self._store()
        decisions, measured, reused, unpersisted = [], 0, 0, 0
        try:
            control.check()
            preempt = lambda: not control.idle()
            tool = self.analyser.tool(control.stop_reason, preempt)
            if tool is None and not control.idle():       # the probe yielded to playback: wait for idle, then probe
                control.gate()
                tool = self.analyser.tool(control.stop_reason, preempt)
            control.check()
            for a in assets:
                if a.filename in policy.bypass:
                    decisions.append(decide(a.filename, None, policy))
                    continue
                budget = [MAX_REVERIFY]
                v = self._verify(a, control)               # hashes (yielding to playback) only when it must
                if isinstance(v, str):
                    decisions.append(decide(a.filename, Measurement(Kind.INVALID, a.digest, tool=tool, reason=v),
                                            policy))
                    continue
                m = self._known(a.digest, store, tool)
                note = None
                if m is not None:                          # a stored result is used only for the content verified NOW
                    v = self._current(a, v, control, budget)
                    if isinstance(v, str):
                        decisions.append(decide(a.filename, Measurement(Kind.INVALID, a.digest, tool=tool, reason=v),
                                                policy))
                        continue
                if m is None:
                    m, persisted = self._measure(a, v, control, store, budget)
                    measured += 1
                    if m.kind in (Kind.VALID, Kind.UNMEASURABLE) and not persisted:
                        unpersisted += 1
                        note = NOT_PERSISTED
                else:
                    reused += 1
                d = decide(a.filename, m, policy)
                decisions.append(replace(d, note=note) if note else d)
        finally:
            self.on_activity('idle', None)
        plan = GainPlan(setlist_id, policy.revision, tuple(decisions))
        logs.event(logging.INFO, 'normalization_plan', setlist=(setlist_id or '')[:12], revision=policy.revision,
                   assets=len(decisions), measured=measured, reused=reused, unpersisted=unpersisted,
                   satisfied=plan.satisfied, applied=sum(1 for d in decisions if d.state.value == 'applied'))
        return plan

    def _measure(self, a: Asset, v: Verified, control: Control, store: MeasurementStore,
                 budget: list) -> tuple[Measurement, bool]:
        """(measurement, persisted). The measurement is attached to `a.digest` only if the file still has the
        signature of the verification when the analysis starts and when its result is accepted; an interrupted or
        inconsistent attempt is never stored, never remembered and never becomes a decision."""
        self.on_activity('waiting', a.filename)
        while True:
            control.gate()                         # blocks while playback is active; raises when cancelled
            self.on_activity('analyzing', a.filename)
            v = self._current(a, v, control, budget)    # the identity verified EARLIER, not a fresh baseline
            if isinstance(v, str):
                return Measurement(Kind.INVALID, a.digest, tool=self.analyser._tool, reason=v), False
            m = self.analyser.measure(a.path, a.digest, stop=control.stop_reason,
                                      preempt=lambda: not control.idle())
            if m.kind is Kind.CANCELLED:
                control.check()
                raise Cancelled('analysis cancelled')
            if m.kind is Kind.DEFERRED or (m.kind in (Kind.VALID, Kind.UNMEASURABLE) and not control.idle()):
                # playback took priority (also if it began just as the tool finished): nothing is kept
                logs.event(logging.INFO, 'loudness_deferred', digest=a.digest[:12])
                self.on_activity('deferred', a.filename)
                continue
            break
        control.check()                            # cancelled or timed out meanwhile: never commit
        if m.kind is Kind.TIMEOUT and control.stop_reason():
            control.check()
        if m.kind in (Kind.VALID, Kind.UNMEASURABLE) and self._unchanged(a, v, control) is not None:
            logs.event(logging.ERROR, 'content_changed_during_analysis', filename=a.filename, digest=a.digest[:12])
            return Measurement(Kind.INVALID, a.digest, tool=m.tool, reason='content changed during analysis'), False
        logs.event(logging.INFO if m.valid else logging.WARNING, 'loudness_measured', digest=a.digest[:12],
                   kind=m.kind.value, lufs=m.lufs, true_peak=m.true_peak_dbtp, reason=m.reason, tool=m.tool)
        persisted = store.save(m)                  # only VALID and UNMEASURABLE are ever committed
        if not persisted and m.kind in (Kind.VALID, Kind.UNMEASURABLE) and m.tool:
            self._memory[a.digest] = m             # bounded, per process: the result is valid, only the file is not
            while len(self._memory) > MEMORY_LIMIT:
                self._memory.popitem(last=False)
        return m, persisted
