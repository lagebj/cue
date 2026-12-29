"""Simulated workload protection (V5T; spec 7.5.9, ADR 0038). A CONTRACT exercised with deterministic fixtures, not resource control.

Nine workload classes with their priority. Playback and STOP (class 1) are never degraded for another class, and nothing in this
module is on the playback command path: the scheduler's STOP, abort and release never consult a `WorkloadGate`. Shedding order under
shortage is fixed (lowest priority first), a combination that is not listed as supported is REFUSED rather than optimistically
admitted, and a shortfall is reported as a situation (`RESOURCE_EXHAUSTION`) that the authored fallback answers: it is never turned
into an unapproved musical fallback.

No production CPU, memory, latency or layer-count limit exists here. `WorkloadPolicy` is explicit, injected and synthetic in tests
(`origin='synthetic_fixture'`); the absence of a qualified policy is never implicit permission (a PERFORMANCE admission needs
`origin='qualified'`, which nothing can produce before V6T0 to V6T5).
"""
from dataclasses import dataclass
from enum import IntEnum


class Workload(IntEnum):
    PLAYBACK = 1            # real-time audio playback including STOP: highest, never degraded
    OBSERVATION = 2         # lightweight rhythmic observation: suspendable
    CLOCK = 3               # musical clock estimation: suspendable
    TRANSFORM = 4           # approved layer timing transformation: bounded per adaptive layer
    CONTROL = 5             # controller and health functions: bounded
    REHEARSAL_ACCUM = 6     # rehearsal observation accumulation: REHEARSAL only, never during a write window
    OFFLINE = 7             # offline analysis: never while playback is active
    CREATIVE = 8            # creative generation: CREATIVE only
    STORAGE = 9             # persistent storage operations: under shared admission


SHED_ORDER = (Workload.OFFLINE, Workload.CREATIVE, Workload.STORAGE, Workload.REHEARSAL_ACCUM,
              Workload.OBSERVATION, Workload.CLOCK, Workload.TRANSFORM)     # PLAYBACK and CONTROL are never shed
NEVER_SHED = (Workload.PLAYBACK, Workload.CONTROL)
NOT_WITH_PLAYBACK = (Workload.OFFLINE, Workload.CREATIVE)       # never while playback is active


@dataclass(frozen=True)
class WorkloadPolicy:
    origin: str
    capacity: int                     # abstract synthetic units; not CPU, not milliseconds
    cost: tuple                       # ((Workload, units), ...) for every class that costs anything
    supported: tuple                  # tuple of frozensets of Workload: the ONLY combinations listed as supported

    def cost_of(self, w) -> int:
        return dict(self.cost).get(w, 0)

    def problems(self) -> list:
        out = []
        if self.origin not in ('synthetic_fixture', 'qualified'):
            out.append('origin')
        if not (isinstance(self.capacity, int) and not isinstance(self.capacity, bool) and self.capacity >= 0):
            out.append('capacity')
        if not all(isinstance(w, Workload) and isinstance(n, int) and n >= 0 for w, n in self.cost):
            out.append('cost')
        if not all(isinstance(c, frozenset) and all(isinstance(w, Workload) for w in c) and Workload.PLAYBACK in c for c in self.supported):
            out.append('supported')
        return out


def admit_combination(policy: WorkloadPolicy, requested) -> str | None:
    """None when the combination of workload classes is listed as supported, else the refusal code. Never optimistic."""
    req = frozenset(requested)
    if policy.problems():
        return 'WORKLOAD_POLICY_INVALID'
    if Workload.PLAYBACK not in req:
        return 'WORKLOAD_NO_PLAYBACK'
    if req & set(NOT_WITH_PLAYBACK):
        return 'WORKLOAD_FORBIDDEN_DURING_PLAYBACK'
    if req not in policy.supported:
        return 'WORKLOAD_UNSUPPORTED'
    return None


class WorkerState:
    RUNNING, FAILED, HUNG, UNAVAILABLE = 'running', 'failed', 'hung', 'unavailable'


@dataclass(frozen=True)
class ResourceEvent:
    """A scripted fact of the simulated environment at a playback frame: the available capacity, or the timing worker's state."""
    frame: int
    capacity: int | None = None
    worker: str | None = None


class WorkloadGate:
    """Decides, from the ADMITTED policy and the scripted resource facts, which classes still run. Pure bookkeeping: it can only ever
    say 'degraded'; it can neither stop playback nor delay a command."""

    def __init__(self, policy: WorkloadPolicy, active: frozenset, adaptive_layers: int):
        self.policy = policy
        self.active, self.n = frozenset(active), adaptive_layers
        self.capacity = policy.capacity
        self.worker = WorkerState.RUNNING
        self.shed: frozenset = frozenset()
        self.playback_at_risk = False
        self._recompute()

    def apply(self, ev: ResourceEvent) -> None:
        if ev.capacity is not None:
            self.capacity = ev.capacity
        if ev.worker is not None:
            self.worker = ev.worker
        self._recompute()

    def _units(self, w) -> int:
        return self.policy.cost_of(w) * (self.n if w is Workload.TRANSFORM else 1)

    def _recompute(self) -> None:
        pol = self.policy
        need = sum(self._units(w) for w in self.active)
        shed = set()
        for w in SHED_ORDER:
            if need <= self.capacity:
                break
            if w in self.active:
                shed.add(w)
                need -= self._units(w)
        self.playback_at_risk = need > self.capacity       # even playback and control alone do not fit: reported, never 'fixed' by degrading playback
        if self.worker != WorkerState.RUNNING:
            shed |= {Workload.OBSERVATION, Workload.CLOCK, Workload.TRANSFORM} & self.active
        self.shed = frozenset(shed)

    @property
    def timing_degraded(self) -> bool:
        """Observation, estimation or transformation is shed or the worker is not running: adaptive layers follow their authored fallback."""
        return bool(self.shed & {Workload.OBSERVATION, Workload.CLOCK, Workload.TRANSFORM}) and self.n > 0

    @property
    def observation_suspended(self) -> bool:
        return bool(self.shed & {Workload.OBSERVATION, Workload.CLOCK}) or (self.worker != WorkerState.RUNNING and self.n > 0)
