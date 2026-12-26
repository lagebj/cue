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
from dataclasses import replace
from typing import Callable, Sequence

from . import logs
from .importer import Cancelled, Control
from .loudness import METHOD, Analyser, Kind, Measurement
from .measurements import MeasurementStore, signature
from .normalization import Asset, GainPlan, NormalizationPolicy, decide

MEMORY_LIMIT = 256          # measurements kept in memory when they could not be persisted (a few KiB in total)
VERIFIED_LIMIT = 1024       # files remembered as verified in this process
HASH_CHUNK = 1 << 20
NOT_PERSISTED = 'measurement not persisted (storage limit); it may be measured again later'


class GainPlanner:
    def __init__(self, policy: NormalizationPolicy, analyser: Analyser, store: Callable[[], MeasurementStore],
                 on_activity: Callable[[str, str | None], None] | None = None):
        self.policy, self.analyser, self._store = policy, analyser, store
        self.on_activity = on_activity or (lambda state, detail=None: None)
        self._memory: OrderedDict[str, Measurement] = OrderedDict()     # valid but not persisted
        self._seen: OrderedDict[str, tuple] = OrderedDict()             # path -> (signature, digest) verified
        self.hashed: list[str] = []                                      # filenames hashed here (diagnostics)

    # -- identity ----------------------------------------------------------------------------------------
    def _verify(self, a: Asset, control: Control) -> str | None:
        """None when `a.path` holds exactly the content `a.digest` names; else a short reason."""
        sig = signature(a.path)
        if sig is None:
            return 'file not readable'
        if a.verified and sig == a.signature:
            return None                                  # hashed by this import moments ago, and untouched since
        if self._seen.get(a.path) == (sig, a.digest):
            return None                                  # hashed by this process; same inode, size and mtime
        h = hashlib.sha256()
        try:
            with open(a.path, 'rb') as f:
                while True:
                    control.gate()                       # yields to playback; raises when cancelled or timed out
                    block = f.read(HASH_CHUNK)
                    if not block:
                        break
                    h.update(block)
        except OSError:
            return 'file not readable'
        self.hashed.append(a.filename)
        if h.hexdigest() != a.digest or signature(a.path) != sig:
            logs.event(logging.ERROR, 'content_identity_mismatch', filename=a.filename, digest=a.digest[:12])
            return 'content does not match its recorded identity'
        self._seen[a.path] = (sig, a.digest)
        while len(self._seen) > VERIFIED_LIMIT:
            self._seen.popitem(last=False)
        return None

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
                why = self._verify(a, control)             # hashes (yielding to playback) only when it must
                if why:
                    decisions.append(decide(a.filename, Measurement(Kind.INVALID, a.digest, tool=tool, reason=why),
                                            policy))
                    continue
                m = self._known(a.digest, store, tool)
                note = None
                if m is None:
                    m, persisted = self._measure(a, control, store)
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

    def _measure(self, a: Asset, control: Control, store: MeasurementStore) -> tuple[Measurement, bool]:
        """(measurement, persisted). Only a result of exactly the content that was verified is ever returned as
        a measurement of it; an interrupted or inconsistent attempt is never stored."""
        self.on_activity('waiting', a.filename)
        while True:
            control.gate()                         # blocks while playback is active; raises when cancelled
            self.on_activity('analyzing', a.filename)
            before = signature(a.path)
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
        if m.kind in (Kind.VALID, Kind.UNMEASURABLE) and signature(a.path) != before:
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
