"""Builds the gain plan of one setlist: stored measurements first, analysis only for what is missing (ADR 0022).

Runs on the import worker thread and never under the application's arbitration lock. Analysis waits for idle
through the same `Control.gate()` that import I/O uses, and an analysis already running is killed the moment
playback starts (`preempt`); the interrupted measurement is discarded, never stored, and is repeated after the
next idle gate. Nothing here starts, stops or advances audio.
"""
import logging
from typing import Callable, Sequence

from . import logs
from .importer import Cancelled, Control
from .loudness import METHOD, Analyser, Kind, Measurement
from .measurements import MeasurementStore
from .normalization import Asset, GainPlan, NormalizationPolicy, decide


class GainPlanner:
    def __init__(self, policy: NormalizationPolicy, analyser: Analyser, store: Callable[[], MeasurementStore],
                 on_activity: Callable[[str, str | None], None] | None = None):
        self.policy, self.analyser, self._store = policy, analyser, store
        self.on_activity = on_activity or (lambda state, detail=None: None)

    def plan(self, setlist_id: str | None, assets: Sequence[Asset], control: Control) -> GainPlan:
        """The plan for `assets` under the policy. Raises `Cancelled`/`ImportFailure` (through `control`) when the
        work is cancelled, the source disappears or the deadline passes. Everything else is a decision: a failed
        or unmeasurable asset makes a refusing decision, never a number."""
        policy = self.policy
        store = self._store()
        tool = self.analyser.tool()
        decisions, measured, reused = [], 0, 0
        try:
            for a in assets:
                if a.filename in policy.bypass:
                    decisions.append(decide(a.filename, None, policy))
                    continue
                m = store.load(a.digest, METHOD, tool) if tool else None
                if m is None:
                    m = self._measure(a, control, store)
                    measured += 1
                else:
                    reused += 1
                decisions.append(decide(a.filename, m, policy))
        finally:
            self.on_activity('idle', None)
        plan = GainPlan(setlist_id, policy.revision, tuple(decisions))
        logs.event(logging.INFO, 'normalization_plan', setlist=(setlist_id or '')[:12], revision=policy.revision,
                   assets=len(decisions), measured=measured, reused=reused, satisfied=plan.satisfied,
                   applied=sum(1 for d in decisions if d.state.value == 'applied'))
        return plan

    def _measure(self, a: Asset, control: Control, store: MeasurementStore) -> Measurement:
        self.on_activity('waiting', a.filename)
        while True:
            control.gate()                         # blocks while playback is active; raises when cancelled
            self.on_activity('analyzing', a.filename)
            m = self.analyser.measure(a.path, a.digest, stop=control.stop_reason,
                                      preempt=lambda: not control.idle())
            if m.kind is Kind.DEFERRED:            # playback took priority: nothing is kept, try again when idle
                logs.event(logging.INFO, 'loudness_deferred', digest=a.digest[:12])
                self.on_activity('deferred', a.filename)
                continue
            break
        if m.kind is Kind.CANCELLED:
            control.check()
            raise Cancelled('analysis cancelled')
        if m.kind is Kind.TIMEOUT and control.stop_reason():
            control.check()
        logs.event(logging.INFO if m.valid else logging.WARNING, 'loudness_measured', digest=a.digest[:12],
                   kind=m.kind.value, lufs=m.lufs, true_peak=m.true_peak_dbtp, reason=m.reason, tool=m.tool)
        store.save(m)                              # only VALID and UNMEASURABLE are ever committed
        return m
