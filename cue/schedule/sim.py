"""SIMULATED playback engine for the production scheduling contract (ADR 0019). NOT a production audio backend.

`SimulatedBackend` renders small synthetic assets deterministically from the scheduler's EVENTS (it never decides timing) so
tests can verify frame positions, loop transitions, routing, gain and release. `SimulatedSession` drives one `CueScheduler`
and one backend; `SimulatedPlayback` binds a session to the ADR 0018 `PreparedCueEngine` through routing admission;
`AuthoredPreview` runs the SAME scheduler and backend for an immutable draft-like arrangement without any performance state.

It touches no ALSA, mpv, USB device, network, file or thread. It is never wired into the application (test_schedule_isolation).
The fade curve of a release is a LINEAR reference ramp: the real curve is an open owner decision (docs/SCHEDULING.md).
"""
import math
from collections import deque
from dataclasses import dataclass, field

from cue.domain.model import ContentDigest, DomainError, Violation
from cue.domain.prepared import PreparedCueEngine
from cue.state import State
from cue.status import AudioStatus

from . import plan as P
from .devices import Admission, DeviceProfile, Purpose, Refusal, admit, bound_interface_lost
from .context import Invalidation
from .scheduler import CueScheduler, Event
from .timed import contain, TimingRuntime, admit_timing


@dataclass(frozen=True)
class AssetData:
    """Synthetic stereo samples, one value per frame and channel (linear, -1..1), bound to the immutable asset it stands for by
    `digest` (a fixture binding: a real backend must verify actual bytes against the digest, see docs/SCHEDULING.md)."""
    left: tuple
    right: tuple
    digest: ContentDigest | None = None

    @property
    def peak(self) -> float:
        return max(max(abs(x) for x in self.left), max(abs(x) for x in self.right))


@dataclass(frozen=True)
class BoundAssets:
    """The immutable snapshot an admitted cue executes: validated payloads copied into tuples, so later changes to the caller's
    mapping or sequences cannot reach playback."""
    items: tuple

    def get(self, asset_id: str) -> AssetData:
        return dict(self.items)[asset_id]


def _samples_ok(seq) -> bool:
    return isinstance(seq, (tuple, list)) and all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in seq)


def bind_assets(plan: P.CuePlan, data, domain_assets=None):
    """Bind the approved plan, the immutable asset identities and the actual execution payload BEFORE any layer starts.
    Returns (BoundAssets or None, refusals). `domain_assets` (the domain Asset values the layers reference) enforces identity and
    digest agreement (`plan.assets_match`); the payload must carry the same digest, cover exactly the prepared frame count in both
    channels with finite samples, and not exceed the peak the headroom admission relied on. No layer is ever silently omitted."""
    out, refusals = [], []
    if domain_assets is not None:
        refusals += [Refusal('ASSET_' + v.code.removeprefix('ASSET_'), v.message) for v in P.assets_match(plan, domain_assets)]
    if not hasattr(data, 'get'):
        return None, refusals + [Refusal('ASSET_MISSING', 'no asset payload mapping')]
    prepared = {a.asset_id: a for a in plan.assets}
    for aid in sorted({l.asset_id for l in plan.cue.layers}):
        pa, d = prepared[aid], data.get(aid)
        if not isinstance(d, AssetData):
            refusals.append(Refusal('ASSET_MISSING', f'no payload for required asset {aid}'))
            continue
        if not (_samples_ok(d.left) and _samples_ok(d.right)):
            refusals.append(Refusal('ASSET_SAMPLE_INVALID', f'{aid} has missing, non-numeric or non-finite samples'))
            continue
        if len(d.left) != len(d.right):
            refusals.append(Refusal('ASSET_CHANNELS_UNEQUAL', f'{aid} left and right differ in length'))
            continue
        if len(d.left) != pa.frames:
            refusals.append(Refusal('ASSET_LENGTH_MISMATCH', f'{aid} has {len(d.left)} frames, the prepared asset {pa.frames}'))
            continue
        if d.digest != pa.digest:
            refusals.append(Refusal('ASSET_UNBOUND', f'{aid} payload is not bound to the prepared asset digest'))
            continue
        if max(max(map(abs, d.left)), max(map(abs, d.right))) > pa.peak * (1 + 1e-9) + 1e-12:
            refusals.append(Refusal('ASSET_PEAK_EXCEEDED', f'{aid} exceeds the peak {pa.peak} on which headroom was admitted'))
            continue
        out.append((aid, AssetData(tuple(map(float, d.left)), tuple(map(float, d.right)), d.digest)))
    return (None if refusals else BoundAssets(tuple(out))), refusals


@dataclass
class Faults:
    """Deterministic fault injection. `fail_start` / `fail_release`: layer ids the executor refuses. `abort_ack_delay`: frames
    after the abort request at which silence is acknowledged; None means never. `stop_all_fails`: the failure-time silence
    cannot be confirmed."""
    fail_start: set = field(default_factory=set)
    fail_release: set = field(default_factory=set)
    abort_ack_delay: int | None = 0
    stop_all_fails: bool = False


class _Run:
    __slots__ = ('start', 'release_at', 'how', 'end')

    def __init__(self, start):
        self.start, self.release_at, self.how, self.end = start, None, None, None


class SimulatedBackend:
    def __init__(self, plan: P.CuePlan, assets: BoundAssets, channel_map: dict):
        self.plan, self.assets, self.channel_map = plan, assets, channel_map      # channel_map: bus -> (left channel, right channel)
        self.gain = {s.layer_id: plan.effective_gain(s.layer_id) for s in plan.layers}   # computed ONCE per layer
        self.runs: dict = {}

    def apply(self, events) -> None:
        for e in events:
            run = self.runs.get(e.layer_id)
            if e.kind == 'layer_start':
                self.runs[e.layer_id] = _Run(e.frame)
            elif e.kind == 'release_begin' and run:
                run.release_at, run.how = e.frame, e.detail
            elif e.kind in ('layer_end', 'layer_released', 'layer_silenced', 'layer_cancelled') and run:
                run.end = e.frame

    def silence(self, frame: int) -> None:
        for run in self.runs.values():
            run.end = frame if run.end is None else min(run.end, frame)

    def sample(self, layer_id: str, frame: int):
        """(left, right) contributed by one layer at one output frame, or None. Pure function of events, plan and bound assets."""
        run = self.runs.get(layer_id)
        if run is None or frame < run.start or (run.end is not None and frame >= run.end):
            return None
        spec = self.plan.layer(layer_id)
        asset = self.assets.get(self.plan.domain_layer(layer_id).asset_id)
        ramp = 1.0
        if run.release_at is not None and frame >= run.release_at:
            outro = P.parts(spec)[3]
            k = frame - run.release_at
            if k >= (outro.length if outro else spec.fade_frames):
                return None                      # the release window is over, whether or not its end event has arrived yet
            if outro:
                src = outro.start + k
            else:
                src = P.source_frame(spec, frame - run.start)
                ramp = 1.0 - k / spec.fade_frames          # LINEAR reference ramp (OD-V5-1)
        else:
            src = P.source_frame(spec, frame - run.start)
        if src is None:
            return None
        g = self.gain[layer_id] * ramp
        return asset.left[src] * g, asset.right[src] * g

    def render(self, a: int, b: int) -> dict:
        """Frames [a, b) of every mapped physical channel (1-based), summing only layers of the SAME bus."""
        out = {ch: [0.0] * (b - a) for pair in self.channel_map.values() for ch in pair}
        for lid in self.runs:
            lch, rch = self.channel_map[self.plan.domain_layer(lid).bus]
            for f in range(a, b):
                s = self.sample(lid, f)
                if s:
                    out[lch][f - a] += s[0]
                    out[rch][f - a] += s[1]
        return out


class SimulatedSession:
    """One cue instance: scheduler + backend + the deterministic stepping that connects them. Raises DomainError (nothing started)
    when the plan or the asset binding is refused."""

    def __init__(self, plan, data, channel_map, generation=0, faults: Faults | None = None, interface=None, domain_assets=None, *,
                 bound: BoundAssets | None = None, timing=None):
        """`bound` is the snapshot an admission boundary already validated: it is executed as is and `data` is never read again.
        Without it (standalone construction) the material is validated here, once, from `data`."""
        v = P.validate_plan(plan)
        if v:
            raise DomainError(v)
        if bound is None:
            bound, refusals = bind_assets(plan, data, domain_assets)
            if refusals:
                raise DomainError([Violation(r.code, 'assets', r.detail) for r in refusals])
        elif not isinstance(bound, BoundAssets):
            raise DomainError([Violation('ASSET_UNBOUND', 'assets', 'execution material is not an admitted snapshot')])
        adaptive = any(l.timing is not P.Timing.FREE_RUNNING for l in plan.layers)
        if adaptive and not (isinstance(timing, TimingRuntime) and timing.plan is plan and timing.sched is None):
            # THE execution-admission boundary for timed scheduling: adaptive material never runs without an admitted timing contract,
            # whoever constructs the session, and a session never silently executes adaptive layers as free-running.
            raise DomainError([Violation('TIMING_NOT_ADMITTED', 'plan.timing', 'adaptive layers execute only under a timing runtime admitted for this plan (admit_timing)')])
        if timing is not None and not adaptive:
            raise DomainError([Violation('TIMING_NOT_APPLICABLE', 'plan.timing', 'a cue without adaptive layers has no timing runtime')])
        self.plan, self.faults, self.interface, self.generation = plan, faults or Faults(), interface, generation
        self.backend = SimulatedBackend(plan, bound, {b: (int(c[0]), int(c[1])) for b, c in dict(channel_map).items()})
        self.sched = CueScheduler(plan, generation, starter=self._starter)
        self.timing = timing                 # V5T: an admitted TimingRuntime or None (a cue with no adaptive layer has none)
        if timing is not None:
            timing.bind(self.sched)
        self._timed = False
        self.now = 0
        self.unconfirmed = False          # backend fact: sound may still be present; the LIFECYCLE authority is the engine
        self._ack_at = None

    def _starter(self, kind, layer_id, frame) -> bool:
        return layer_id not in (self.faults.fail_start if kind == 'start' else self.faults.fail_release)

    @property
    def active(self) -> bool:
        return not self.sched.terminal

    def bind_generation(self, generation: int) -> None:
        """The instance is prepared BEFORE the lifecycle commits; the committed generation is attached to it afterwards."""
        self.generation = self.sched.generation = generation

    def sync(self) -> tuple:
        """Apply the documented ordering (END before COMMAND) at the current frame: a completion or release end that coincides with
        the next command is processed first, so the caller sees the true state before it commands."""
        if self.sched.terminal:
            return ()
        events = list(self.sched.settle_ends(self.now))
        self._after(events)
        return tuple(events)

    # commands apply at the current frame; the clock then moves one frame so the command's frame is processed
    def stop(self) -> tuple:
        self.sched.stop(self.now)
        return self.advance(1)

    def abort(self) -> tuple:
        self.sched.abort(self.now)
        return self.advance(1)

    def fail(self, reason: str, layer_id=None) -> tuple:
        self.sched.fail(layer_id, self.now, reason)
        return self.advance(1)

    def abandon(self) -> None:
        """Controlled end of an instance whose executor failed (never re-runs the operation that failed). Silence is NOT presumed:
        it stays owed until the backend's acknowledgement is accepted."""
        self.sched.abandon(self.now)
        self.backend.silence(self.now)
        self._ack_at = None
        self.unconfirmed = True

    def acknowledge_abort(self) -> tuple:
        """The executor's REAL acknowledgement that an aborted instance is silent (V6 seam: a physical path acknowledges only what its
        device confirmed, never a fault-injected delay). Accepted only while an abort is owed; anything else changes nothing."""
        if self.sched.state != 'aborting':
            return ()
        ack = tuple(self.sched.acknowledge_abort(self.now))
        if ack:
            self._ack_at = None
            self.unconfirmed = False
            self.backend.silence(self.now)
        return ack

    def confirm_silence(self) -> bool:
        """The backend's late confirmation. Accepted only while silence is genuinely owed; anything else changes nothing."""
        if not self.unconfirmed:
            return False
        self.unconfirmed = False
        self.backend.silence(self.now)
        return True

    def advance(self, frames: int, sink=None) -> tuple:
        """Advance the clock. Events are returned (caller-owned) unless a `sink` is given, in which case each is streamed to it and
        nothing is collected: a very long advance of an indefinite cue holds no event list."""
        target, out = self.now + frames, []
        emit = sink or out.append
        if self.timing is not None and not self._timed:
            self._timed = True
            self._timing_step(emit)
        while self.now < target:
            wake = self._wake(emit)               # first: a contained failure may change what the scheduler must do next
            nxt = self.sched.next_event_frame
            stops = [target]
            if nxt is not None:
                stops.append(nxt + 1)
            if wake is not None:
                stops.append(wake)
            if self._ack_at is not None:
                stops.append(self._ack_at + 1)
            if self.sched.state == 'aborting':
                stops.append(self.sched.abort_deadline + 1)
            step = max(min(stops), self.now + 1)
            events = list(self.sched.run_until(step))
            self.now = step
            self._after(events)
            for e in events:
                emit(e)
            self._timing_step(emit)
            if self._ack_at is not None and self._ack_at < step:
                ack = self.sched.acknowledge_abort(self._ack_at)
                self._ack_at = None
                if ack:
                    self.unconfirmed = False
                    self.backend.silence(self.now)
                for e in ack:
                    emit(e)
            late = self.sched.expire(step - 1)
            if late:
                self.unconfirmed = True       # an abort past its bound is unconfirmed, never presumed silent
            for e in late:
                emit(e)
        return tuple(out)

    def _wake(self, emit):
        """The timing driver's next decision frame. Only while the cue is `running`: once STOP, abort or failure owns the cue the release path
        depends on no timing computation. A failing wake calculation is a failed timing worker: it is contained (never left as a dead
        runtime with unresolved layers) and never a failed STOP."""
        t = self.timing
        if t is None or t.dead or self.sched.state != 'running' or self.sched.command_pending:
            return None
        try:
            return t.next_wake(self.now)
        except Exception as e:                         # noqa: BLE001 - containment is the point
            self._contain(e, emit)
            return None

    def _contain(self, exc, emit) -> None:
        """A timing worker failure (evaluation, wake calculation or its own fault handler). Resolution does not depend on the failed worker:
        the runtime's `fault` first, then the module-level bounded `contain`, then the controlled cue failure. Runs at most once."""
        t = self.timing
        if t.dead:
            return
        try:
            evs = t.fault(self.now, exc)
        except Exception:                              # noqa: BLE001 - the fault handler failed too
            try:
                evs = contain(t, self.now, exc)
            except Exception:                          # noqa: BLE001 - last resort: the established controlled failure
                t.dead = True
                evs = (Event(self.now, 'timing_worker_failed', None, type(exc).__name__),)
                try:
                    self.sched.fail(None, self.now, 'timing failed and could not be contained')
                except Exception:                      # noqa: BLE001
                    pass
        t.dead = True
        self._after(evs)
        for e in evs:
            emit(e)

    def _timing_step(self, emit) -> None:
        """The timing driver runs between scheduler steps, and only while the scheduler is `running`. Any failure inside it is contained as a
        failed timing worker (`_contain`) and can never reach the STOP, abort or release path."""
        t = self.timing
        if t is None or t.dead or self.sched.state != 'running' or self.sched.command_pending:
            return
        try:
            evs = t.at(self.now)
        except Exception as e:                       # noqa: BLE001 - containment is the point
            self._contain(e, emit)
            return
        self._after(evs)
        for e in evs:
            emit(e)

    def _after(self, events) -> None:
        self.backend.apply(events)
        for e in events:
            if e.kind == 'abort_requested':
                self.backend.silence(e.frame)
                self._ack_at = None if self.faults.abort_ack_delay is None else e.frame + self.faults.abort_ack_delay
                self.unconfirmed = True
            elif e.kind == 'cue_failed':
                # decided by the structured cause, never by the wording of the description
                if e.cause == 'timing_loss':
                    self.unconfirmed = False       # the authored release ran to its end: silence is positively established
                elif e.cause == 'failure':
                    self.backend.silence(e.frame)
                    self.unconfirmed = self.faults.stop_all_fails
                else:                          # abort_failure / abort_timeout: the abort was still owed an acknowledgement
                    self.unconfirmed = True

    def render(self, frames: int):
        a = self.now
        self.advance(frames)
        return self.backend.render(a, self.now)


# ---- binding to the ADR 0018 state contract --------------------------------------------------------------------------------

@dataclass(frozen=True)
class GoResult:
    started: bool
    reason: str | None = None
    admission: Admission | None = None


TIMING_KINDS = ('timing_state', 'layer_timing', 'timing_worker_failed')
LOG_SEAM_LIMIT = 256       # most recent loop-seam events kept for diagnostics; operational (non-seam) events of an instance are all kept


def _refused(purpose, *refusals, profile=None, interface=None) -> Admission:
    return Admission(False, tuple(refusals), purpose, profile, interface)


def admit_execution(plan, status, profiles, purpose, data, domain_assets):
    """The whole admission boundary for one cue: plan, routing, device identity and the asset binding. Returns (Admission, BoundAssets)."""
    adm = admit(plan, status, profiles, purpose)
    if not adm.ok:
        return adm, None
    bound, refusals = bind_assets(plan, data, domain_assets)
    if refusals:
        return _refused(purpose, *refusals, profile=adm.profile, interface=adm.interface), None
    return adm, bound


class SimulatedPlayback:
    """GO/STOP over the ADR 0018 `PreparedCueEngine`, with routing, identity and asset admission BEFORE any state change or sound.
    The engine is the single lifecycle authority: this controller keeps no silence or completion state of its own."""

    def __init__(self, engine: PreparedCueEngine, plans: dict, data: dict, profiles: dict, status, purpose=Purpose.SIMULATION,
                 faults=None, *, domain_assets, timing_env=None, executor_completion=False):
        self.engine, self.plans, self.data, self.profiles, self.status = engine, plans, data, profiles, status   # status: () -> AudioStatus
        self.domain_assets, self.purpose, self.faults = tuple(domain_assets), purpose, faults or Faults()
        self.session: SimulatedSession | None = None
        self.last_admission: Admission | None = None
        self._milestones: list = []
        self._seams: deque = deque(maxlen=LOG_SEAM_LIMIT)
        self._count = 0
        self.seams_dropped = 0
        self.timing_env = timing_env           # V5T: the frozen timing environment (None = no adaptive capability configured)
        self._tlog: deque = deque(maxlen=LOG_SEAM_LIMIT)
        self.timing_dropped = 0
        self.last_timing_admission = None
        # V6 seam: when an EXECUTOR owns the output, the scheduler finishing is not the cue finishing. The terminal engine event of a
        # natural completion or a STOP/release settling is HELD until the executor acknowledges that its output actually ended
        # (`acknowledge_completion`); an executor failure in between is an error with silence owed, never a completion.
        self.executor_completion = bool(executor_completion)
        self._held: tuple | None = None            # (engine event, generation) awaiting the executor's acknowledgement
        self._held_failed = False                  # the held instance failed before the acknowledgement: silence is owed

    # -- diagnostics: bounded; events themselves are returned to (or streamed for) the caller ---------------------------------
    @property
    def log(self) -> list:
        """Events of the CURRENT instance: every operational event plus the most recent seams (`seams_dropped` counts the rest)."""
        return [e for _, e in sorted(self._milestones + list(self._seams) + list(self._tlog), key=lambda x: x[0])]

    def _record(self, e) -> None:
        self._count += 1
        if e.kind in TIMING_KINDS:                      # timing transitions are diagnostics: bounded like seams
            if len(self._tlog) == self._tlog.maxlen:
                self.timing_dropped += 1
            self._tlog.append((self._count, e))
        elif e.kind == 'seam':
            if len(self._seams) == self._seams.maxlen:
                self.seams_dropped += 1
            self._seams.append((self._count, e))
        else:
            self._milestones.append((self._count, e))

    @property
    def silence_confirmed(self) -> bool:
        return not self.engine.termination_unconfirmed

    def _cue(self):
        return self.engine.cues[self.engine.index]

    def sync(self) -> None:
        """Order authority before every operator-facing action: completions that precede it in the documented order happen first."""
        s = self.session
        if s is not None and s.active:
            self._deliver(s.sync(), s.generation)

    def go(self) -> GoResult:
        self.sync()
        if self.engine.state != State.READY or self.engine.termination_unconfirmed:
            return GoResult(False, f'ignored: {self.engine.state.name}')       # nothing starts and nothing is queued
        cue = self._cue()
        plan = self.plans.get(cue.cue_id) if hasattr(self.plans, 'get') else None
        if plan is None:
            return GoResult(False, 'refused: no scheduling plan for the cue')
        ident = []
        if getattr(getattr(plan, 'cue', None), 'cue_id', None) != cue.cue_id:
            ident.append(Refusal('CUE_IDENTITY_MISMATCH', f'the plan is for another cue than the armed {cue.cue_id}'))
        elif plan.cue.termination != cue.termination:
            ident.append(Refusal('CUE_TERMINATION_MISMATCH', 'the plan and the armed cue disagree on the termination policy'))
        elif getattr(plan, 'stop_completion', None) != cue.stop_completion:
            ident.append(Refusal('CUE_STOP_POLICY_MISMATCH', 'the plan and the armed cue disagree on the STOP completion policy'))
        if ident:
            adm = self.last_admission = _refused(self.purpose, *ident)
            return GoResult(False, 'refused before audio: ' + ', '.join(adm.codes), adm)
        adm, bound = admit_execution(plan, self.status(), self.profiles, self.purpose, self.data, self.domain_assets)
        self.last_admission = adm
        if not adm.ok:
            return GoResult(False, 'refused before audio: ' + ', '.join(adm.codes), adm)
        try:
            tadm, runtime = admit_timing(plan, self.timing_env, self.purpose)
        except Exception as e:                                # a timing admission failure is a refusal, never a half start
            tadm, runtime = None, None
            adm = self.last_admission = _refused(self.purpose, Refusal('TIMING_ADMISSION_FAILED', f'{type(e).__name__}: {e}'))
            return GoResult(False, 'refused before audio: TIMING_ADMISSION_FAILED', adm)
        self.last_timing_admission = tadm
        if not tadm.ok:
            adm = self.last_admission = _refused(self.purpose, *tadm.refusals)
            return GoResult(False, 'refused before audio: ' + ', '.join(adm.codes), adm)
        f = self.faults
        try:                                                  # prepare execution from the ADMITTED snapshot and route, before committing
            session = SimulatedSession(plan, None, adm.route, 0,
                                       Faults(set(f.fail_start), set(f.fail_release), f.abort_ack_delay, f.stop_all_fails), adm.interface,
                                       bound=bound, timing=runtime)
        except Exception as e:                                # nothing is committed: lifecycle, generation and session are untouched
            adm = self.last_admission = _refused(self.purpose, Refusal('EXECUTION_PREPARATION_FAILED', f'{type(e).__name__}: {e}'))
            return GoResult(False, 'refused before audio: EXECUTION_PREPARATION_FAILED', adm)
        if self.engine.command('go') != 'play':
            return GoResult(False, 'refused: the engine did not accept GO')
        gen = self.engine.generation
        session.bind_generation(gen)
        self.session = session
        self._held, self._held_failed = None, False
        self._milestones, self._seams, self._count, self.seams_dropped = [], deque(maxlen=LOG_SEAM_LIMIT), 0, 0
        self._tlog, self.timing_dropped = deque(maxlen=LOG_SEAM_LIMIT), 0
        try:
            if runtime is not None:
                runtime.own(cue.cue_id, gen)                  # ownership of the ADMITTED context, inside the startup containment
            self.engine.event('started', gen)
            self._deliver(session.advance(1), gen)           # frame 0: every layer due at the start
        except Exception as e:                                # startup failed after the commit: controlled, never half-started
            session.abandon()                                 # no re-execution of what failed; silence stays owed, in BOTH authorities;
            # the context stays owned by this generation until silence is positively established (late acknowledgement)
            self.engine.event('error', gen, f'execution startup failed ({type(e).__name__}: {e})', unconfirmed=True)
        return GoResult(True, None, adm)

    def advance(self, frames: int, collect: bool = True) -> tuple:
        """Advance the simulated clock. With collect=False events are delivered and recorded but not returned (no list)."""
        s = self.session
        if s is None:
            return ()
        got = []
        def sink(e):
            self._deliver((e,), s.generation)
            if collect:
                got.append(e)
        s.advance(frames, sink)
        return tuple(got)

    NAVIGATION = ('next', 'previous', 'reset')

    def command(self, name: str):
        """THE operator command boundary. GO and STOP are the integrated `go` and `stop` (admission, scheduler and lifecycle together);
        navigation runs after the ordering authority; anything else mutates nothing. The engine is never commanded directly from
        here, so no operator route bypasses admission or the execution session."""
        if name == 'go':
            return 'play' if self.go().started else None
        if name == 'stop':
            return self.stop()
        if name in self.NAVIGATION:
            self.sync()
            before = (self.engine.index, self.engine.state)
            try:
                return self.engine.command(name)
            finally:
                self._navigated(name, before)
        return None

    def _navigated(self, name, before) -> None:
        """Only a navigation that TOOK EFFECT invalidates the timing context (one ignored during playback never disturbs tracking)."""
        ctx = getattr(self.timing_env, 'contexts', None)
        if self.engine.termination_unconfirmed:
            return                       # silence is still owed: tracking ownership is not disturbed
        took = {'reset': (State.READY, State.COMPLETE, State.ERROR), 'next': (State.READY, State.ERROR),
                'previous': (State.READY, State.ERROR, State.COMPLETE)}[name]
        if ctx is not None and before[1] in took:
            ctx.invalidate(Invalidation.RESET if name == 'reset' else Invalidation.NAVIGATION)

    def stop(self) -> str | None:
        self.sync()
        if self._held is not None:
            return None            # the scheduler is finished; the EXECUTOR is draining and owns what happens to its output
        intent = self.engine.command('stop')
        s = self.session
        if s is None or intent is None:
            return intent
        if not s.active:                       # the two state machines would disagree: fail loudly, never deadlock quietly
            self.engine.event('error', s.generation, 'lifecycle mismatch: command for a finished instance', unconfirmed=True)
            return intent
        if intent in ('stop', 'release'):
            self._deliver(s.stop(), s.generation)
        elif intent == 'abort':
            self._deliver(s.abort(), s.generation)
        return intent

    def audio_changed(self) -> None:
        """The existing semantics: only a successful reading that no longer lists the bound interface is a loss. It ends the
        session with an error; recovery never starts audio."""
        self.sync()
        s = self.session
        if s is not None and (s.active or self._held is not None) and bound_interface_lost(s.interface, self.status()):
            self.report_failure('audio interface lost')

    @property
    def awaiting_executor(self) -> bool:
        """The scheduler has finished but the executor has not yet acknowledged that its output ended."""
        return self._held is not None

    def report_failure(self, reason: str) -> bool:
        """The EXECUTOR reports a failure it observed (an output error, an underrun, a lost device): the whole cue fails with an error and
        silence stays owed until the executor's confirmation is accepted (`late_silence_ack`). Also valid after the scheduler finished
        but before the executor acknowledged the end (the held completion becomes this error, never a completion). Ignored otherwise."""
        self.sync()
        s = self.session
        if s is None:
            return False
        if s.active:
            self._deliver(s.fail(reason), s.generation)
            return True
        if self._held is not None and self._held[1] == s.generation:
            _, gen = self._held
            self._held, self._held_failed = None, True
            s.unconfirmed = True                  # the output may still sound: owed until the executor's acknowledgement is accepted
            self._record(Event(s.now, 'cue_failed', None, reason, 'failure'))
            return self.engine.event('error', gen, reason, unconfirmed=True)
        return False

    def acknowledge_completion(self, generation: int | None = None) -> bool:
        """The executor acknowledges that its output of the finished instance has ended (drained and stopped). The engine then receives
        the held terminal event. A stale generation, a duplicate, or nothing held changes nothing."""
        h = self._held
        s = self.session
        if h is None or s is None or h[1] != s.generation or (generation is not None and generation != h[1]):
            return False
        name, gen = h
        self._held = None
        ok = self.engine.event(name, gen)
        self._release_context(s)
        return ok

    def acknowledge_abort(self) -> bool:
        """The executor confirms an owed hard-abort silence. The engine decides: only a genuinely owed acknowledgement of the
        current generation is accepted; anything else changes nothing."""
        s = self.session
        if s is None or s.sched.state != 'aborting':
            return False
        events = s.acknowledge_abort()
        if not events:
            return False
        self._deliver(events, s.generation)
        return True

    def inject_late(self, generation: int, event: str) -> bool:
        """A delayed completion from some older instance: the engine fences it by generation."""
        return self.engine.event(event, generation)

    def late_silence_ack(self, generation: int | None = None) -> bool:
        """The backend's late confirmation of silence for an instance whose termination could not be confirmed. The engine decides:
        a stale, duplicate, wrongly timed or unowed acknowledgement is rejected and changes nothing, here or in the engine."""
        s = self.session
        if s is None or not s.unconfirmed or not (s.sched.state == 'failed' or self._held_failed):
            return False
        if not self.engine.event('aborted', s.generation if generation is None else generation):
            return False
        s.confirm_silence()
        self._held_failed = False
        self._release_context(s)                    # termination is now positively established
        return True

    late_abort_ack = late_silence_ack

    def _release_context(self, session) -> None:
        """Resolve ownership of the context ADMITTED for this session's own generation (a stale callback never touches a newer one)."""
        t = session.timing
        if t is not None:
            t.release(session.generation)

    def _complete(self, name, gen) -> None:
        if self.executor_completion:
            self._held = (name, gen)
        else:
            self.engine.event(name, gen)

    def _deliver(self, events, gen) -> None:
        s = self.session
        for e in events:
            self._record(e)
            held = self.executor_completion and e.kind in ('cue_complete', 'cue_settled')
            if s is not None and s.generation == gen and not held and (e.kind in ('cue_complete', 'cue_settled', 'abort_acknowledged') or
                                                                       (e.kind == 'cue_failed' and not s.unconfirmed)):
                self._release_context(s)       # positively ended; an uncertain failure keeps ownership until silence is confirmed
            if e.kind == 'cue_complete':
                self._complete('ended', gen)
            elif e.kind == 'cue_settled':
                self._complete(e.detail, gen)
            elif e.kind == 'abort_acknowledged':
                self.engine.event('aborted', gen)
            elif e.kind == 'cue_failed':
                self.engine.event('error', gen, e.detail, unconfirmed=bool(self.session and self.session.unconfirmed))


class AuthoredPreview:
    """Simulated preview of an immutable draft-like arrangement on the PERFORMANCE scheduler and backend, with the same routing,
    identity, asset and TIMING admission. It holds no engine, store, setlist, queue cursor or build: selecting does nothing, and sound
    (here: samples) exists only after `play()`. An arrangement with adaptive layers is previewed only under an explicit timing environment
    (an authored fallback is a decision of the contract; having no environment is not one) and never through a caller-owned timing
    context: a preview does not touch tracking state."""

    def __init__(self, plan: P.CuePlan, data: dict, profile: DeviceProfile, status: AudioStatus, domain_assets=None, *, timing_env=None):
        self.plan, self.data, self.profile, self.status = plan, data, profile, status
        self.domain_assets = None if domain_assets is None else tuple(domain_assets)
        self.timing_env = timing_env
        self.session: SimulatedSession | None = None
        self.admission: Admission | None = None
        self.timing_admission = None
        self.log: list = []              # the events of frame 0, produced by play()

    def play(self) -> Admission:
        adm, bound = admit_execution(self.plan, self.status, {self.profile.stable_id: self.profile}, Purpose.SIMULATION, self.data,
                                     self.domain_assets)
        runtime = None
        if adm.ok:
            if getattr(self.timing_env, 'contexts', None) is not None:
                adm = _refused(Purpose.SIMULATION, Refusal('PREVIEW_CONTEXT_FORBIDDEN', 'a preview never uses or changes a timing context'))
            else:
                try:
                    tadm, runtime = admit_timing(self.plan, self.timing_env, Purpose.SIMULATION)
                except Exception as e:                       # a timing admission failure is a refusal, never a half start
                    tadm, runtime = None, None
                    adm = _refused(Purpose.SIMULATION, Refusal('TIMING_ADMISSION_FAILED', f'{type(e).__name__}: {e}'))
                else:
                    self.timing_admission = tadm
                    if not tadm.ok:
                        adm = _refused(Purpose.SIMULATION, *tadm.refusals)
        if adm.ok:
            try:
                self.session = SimulatedSession(self.plan, None, adm.route, 0, None, adm.interface, bound=bound, timing=runtime)
                self.log = list(self.session.advance(1))
            except Exception as e:                            # preview never reports a started session it could not start
                adm = _refused(Purpose.SIMULATION, Refusal('EXECUTION_PREPARATION_FAILED', f'{type(e).__name__}: {e}'))
                self.session = None
        self.admission = adm
        return adm
