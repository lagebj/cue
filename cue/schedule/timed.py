"""The V5T timing runtime: admission and the deterministic per-layer driver of one cue instance's adaptive layers.

The `CueScheduler` stays the SOLE authority on where events fall on the sample-frame timeline. This module owns no timeline, no timer,
no thread and no second queue: between scheduler steps it (1) delivers due SIMULATED evidence to the shared `MusicalClock`, (2) asks the
pure decision table what each adaptive layer must do, and (3) expresses the answer ONLY through the scheduler's public timing seams
(`retime_pending_start`, `adopt_layer_map`, `set_layer_map`, `switch_to_authored_rate`, `rejoin_layer_map`, `omit_layer`,
`fail_for_timing`). A free-running layer is never touched. STOP, abort and release never pass through this module: once the scheduler
leaves `running`, the driver changes nothing but its own bookkeeping.

Admission (`admit_timing`) is the only place the timing configuration is read; it copies what execution needs into immutable values
(`TimingEnvironment` is frozen and `TimingRuntime` keeps no reference to caller-owned mutable configuration). Every refusal leaves the
caller's lifecycle untouched. Nothing is ever started, advanced, navigated or re-moded by a timing state change.

Wakes are exact: `next_wake` is the earliest frame at which a decision can change by evidence arrival, freshness, hold or anchor expiry,
wait deadline or a scripted resource event, so the event trace does not depend on the size of the blocks the caller advances in.
"""
from dataclasses import dataclass

from . import plan as P
from . import degrade as D
from .beatmap import BeatMap, LayerMap, TICKS_PER_BEAT
from .clock import ClockRelationship, MusicalClock, TimingMode, TimingPolicy, TimingPrior, TimingState, prior_refusal
from .devices import Purpose, Refusal
from .scheduler import Event, LateCommand
from .timing_plan import Importance, Situation
from .workload import ResourceEvent, Workload, WorkloadGate, WorkloadPolicy, WorkerState, admit_combination


@dataclass(frozen=True)
class TimingEnvironment:
    """Everything the timing runtime may read, frozen at admission. Nothing in it can be a default: a policy, a relationship, a mode and a
    workload policy are required (an absent qualified policy is never implicit permission)."""
    mode: TimingMode
    policy: TimingPolicy
    relationship: ClockRelationship
    workload: WorkloadPolicy
    feed: object = None                                    # () -> iterable of (arrival_frame, observation[, scope]); the SIMULATED evidence, consumed lazily
    resource_events: tuple = ()
    prior: TimingPrior | None = None
    verified: object = None                   # the result of the existing verification contracts (VerifiedPublishedPin; REHEARSAL may use VerifiedApprovedMeaning) an approved prior is checked against
    contexts: object = None                   # TimingContexts holding the shared clock (evidence gathered before GO); None = a fresh clock. Bound to song, passage, mode, rate and relationship
    requested: frozenset = frozenset()        # further workload classes requested alongside playback and timing
    capability_available: bool = True         # the timing capability exists on this (simulated) configuration
    cue_ordinal: int | None = None            # the zero-based ordinal of this cue in its song's cue list, when known: an approved passage must be associated with it
    mono_at_go_ms: int = 0                    # the monotonic time of frame 0 of the instance (evidence gathered earlier is older)


@dataclass(frozen=True)
class TimingAdmission:
    ok: bool
    refusals: tuple = ()
    prior_refusal: str | None = None
    openings: tuple = ()                      # ((layer_id, outcome, situation), ...) decided at GO: diagnostics of the opening situations

    @property
    def codes(self) -> tuple:
        return tuple(r.code for r in self.refusals)


def _ceil_frame(ms: int, rate: int) -> int:
    return -(-ms * rate // 1000)


class _L:
    """Per-layer execution record (volatile)."""
    __slots__ = ('lt', 'spec', 'cls', 'state', 'since', 'reason', 'lmap', 'planned', 'reliant', 'anchor_released')

    def __init__(self, lt, spec):
        self.lt, self.spec, self.cls = lt, spec, spec.timing
        self.state, self.since, self.reason, self.lmap, self.planned = 'waiting', 0, None, None, None
        self.reliant = self.anchor_released = False      # per-layer: has it relied on the provisional anchor, and has it converged within its own bound


def _geometry(spec, lt):
    p = spec.playback
    looping = not isinstance(p, P.OneShot)
    repeat = None if looping and isinstance(p.repeat, P.UntilStop) else (p.repeat.n if looping else 1)
    return lt.start_tick, lt.intro_ticks, lt.loop_ticks, repeat, looping


def _opening(view, lt, cls, *, anchor_ok: bool, hypothetical_anchor: bool, resource: bool, anchor_violated: bool = False):
    """(decision, situation): 'start' when the layer's class is satisfied, else 'wait' / the fallback outcome. Pure.
    `hypothetical_anchor` is True only at admission, where the GO that would declare an authorised anchor has not happened yet."""
    sit = D.situation_of(view, cls, resource_degraded=resource, anchor_ok=anchor_ok, anchor_violated=anchor_violated)
    tempo = D.tempo_source_ok(view, lt.opening.prior_allowed) and not resource
    if cls is P.Timing.PULSE_FOLLOWING:
        ok = tempo
    else:
        phase = D.phase_usable(view, anchor_ok, anchor_violated) or (hypothetical_anchor and lt.anchor is not None and view.phase_trusted)
        ok = tempo and phase
    if ok:
        return 'start', None
    if resource:
        sit = Situation.RESOURCE_EXHAUSTION
    elif sit in (None, Situation.TEMPO_WITHOUT_PHASE) and cls is P.Timing.BEAT_SYNCHRONISED and tempo:
        sit = Situation.TEMPO_WITHOUT_PHASE
    elif sit is None or sit is Situation.REACQUIRED:
        sit = Situation.MISSING_AT_START
    if lt.opening.wait_frames > 0:
        return 'wait', sit
    return D._fallback(lt, sit).value, sit


def admit_timing(plan, env, purpose=Purpose.SIMULATION, *, contexts=None):
    """Validate the whole timing contract of one cue BEFORE any state change or sound. Returns `(TimingAdmission, TimingRuntime | None)`.
    A cue without adaptive layers needs no environment (`NOT_REQUIRED`, playback unchanged). A cue with adaptive layers is refused
    unless every prerequisite is explicit: nothing is assumed, defaulted or optimistically admitted."""
    adaptive = [s for s in plan.layers if s.timing is not P.Timing.FREE_RUNNING]
    if not adaptive:
        return TimingAdmission(True), None
    refuse = []
    bad = lambda code, detail: refuse.append(Refusal(code, detail))
    if plan.timing is None:
        bad('TIMING_PLAN_MISSING', 'adaptive layers without an authored timing contract')
        return TimingAdmission(False, tuple(refuse)), None
    if not isinstance(env, TimingEnvironment):
        bad('NO_TIMING_ENVIRONMENT', 'adaptive timing needs an explicit policy and clock relationship; none is assumed')
        return TimingAdmission(False, tuple(refuse)), None
    if not isinstance(env.mode, TimingMode) or env.mode is TimingMode.CREATIVE:
        bad('MODE_NOT_PERMITTED', 'the bounded rhythmic exception exists in PERFORMANCE and REHEARSAL only')
    if not isinstance(env.policy, TimingPolicy) or env.policy.problems():
        bad('TIMING_POLICY_INVALID', 'an explicit valid timing policy is required')
    if not isinstance(env.workload, WorkloadPolicy) or env.workload.problems():
        bad('WORKLOAD_POLICY_INVALID', 'an explicit valid workload policy is required')
    if not isinstance(env.relationship, ClockRelationship):
        bad('NO_CLOCK_RELATIONSHIP', 'the capture/playback clock relationship must be declared (it may be declared unknown)')
    if refuse:
        return TimingAdmission(False, tuple(refuse)), None
    if purpose is Purpose.PERFORMANCE and (env.policy.origin != 'qualified' or env.workload.origin != 'qualified'):
        bad('TIMING_POLICY_UNQUALIFIED', 'adaptive timing is not supported on a configuration without qualified bounds (O7)')
    if not env.capability_available:
        bad('TIMING_CAPABILITY_UNAVAILABLE', 'the timing capability is not available on this configuration')
    asked = frozenset({Workload.PLAYBACK, Workload.CONTROL, Workload.OBSERVATION, Workload.CLOCK, Workload.TRANSFORM}) | frozenset(env.requested)
    why = admit_combination(env.workload, asked)
    if why:
        bad(why, 'the combination of workload classes is not listed as supported: it is refused, never optimistically admitted')
    for v in plan.timing.admission_violations(plan, env.policy):
        bad('TIMING_' + v.code if not v.code.startswith('TIMING_') else v.code, v.message)
    if refuse:
        return TimingAdmission(False, tuple(refuse)), None
    ctx = env.contexts if env.contexts is not None else contexts
    cue_id = plan.cue.cue_id
    if ctx is not None:
        why = ctx.binding_refusal(song_id=plan.timing.song_id, passage_key=plan.timing.passage_key, cue_id=cue_id, mode=env.mode,
                                  rate=plan.rate, relationship=env.relationship, policy=env.policy)
        if why:
            bad(why, 'the timing context handed to this execution does not belong to it: evidence is never carried across songs, passages, modes, rates or clock relationships')
            return TimingAdmission(False, tuple(refuse)), None
    prior, prior_why = None, None
    if env.prior is not None:
        prior_why = prior_refusal(env.prior, mode=env.mode, song_id=plan.timing.song_id, passage_key=plan.timing.passage_key,
                                  verified=env.verified, policy=env.policy, cue_ordinal=env.cue_ordinal)
        prior = env.prior if prior_why is None else None
    gate = WorkloadGate(env.workload, asked, len(adaptive))
    resource = gate.timing_degraded
    # Every question below is put to a COPY: a refused (or merely examined) GO never changes the caller-owned clock or context. A repetition
    # invalidates the earlier tracking context at GO, so readiness never relies on it: the copy is fresh.
    stale = ctx is None or ctx.would_repeat(cue_id)
    probe = MusicalClock(env.policy, plan.rate, env.relationship) if stale else ctx.clock.fork()
    if prior is not None and probe.tempo is None:                          # the prior is evaluated as it would be installed at GO
        probe.install_prior(prior, env.mono_at_go_ms)
    view = probe.evaluate(0, env.mono_at_go_ms)
    openings = []
    for s_ in adaptive:
        lt = plan.timing.for_layer(s_.layer_id)
        dec, sit = _opening(view, lt, s_.timing, anchor_ok=lt.anchor is not None, hypothetical_anchor=True, resource=resource)
        openings.append((s_.layer_id, dec, None if sit is None else sit.value))
        if dec == 'fail_cue':
            bad('NOT_READY', f'layer {s_.layer_id}: {sit.value} and no authored strategy: GO is refused and nothing starts')
    if refuse:
        return TimingAdmission(False, tuple(refuse), prior_why, tuple(openings)), None
    rt = TimingRuntime(plan, env, ctx, gate, prior)
    return TimingAdmission(True, (), prior_why, tuple(openings)), rt


class TimingRuntime:
    """The per-instance driver. Built by `admit_timing` only and INERT until `activate`: construction and binding touch nothing the caller owns
    (no clock, no context, no feed), so a GO that is refused after admission leaves everything as it was."""

    def __init__(self, plan, env: TimingEnvironment, ctx, gate: WorkloadGate, prior):
        self.plan, self.policy, self.mode, self.env = plan, env.policy, env.mode, env
        self.rate = plan.rate
        self.ctx, self.gate, self.prior = ctx, gate, prior
        self.clock = None                  # the shared clock: the context's once activated, else a private one
        self._resources = sorted(env.resource_events, key=lambda e: e.frame)
        self._ri = 0
        self._feed = iter(())
        self._next_item = None
        self.layers = [_L(plan.timing.for_layer(s.layer_id), s) for s in plan.layers if s.timing is not P.Timing.FREE_RUNNING]
        self.sched = None
        self.active = False
        self.cue_state = TimingState.NOT_REQUIRED
        self.failing = False
        self.dead = False                  # the timing path has failed: no further timing work, authored fallbacks already applied
        self.go_frame = 0
        self.generation = None             # the execution generation that owns the admitted context
        self.last_event = None
        self.refused = 0                   # observations refused (scope, suspension, order): a bounded counter, not a history
        self.late_omitted = 0
        self.scope = None
        self.mono0 = env.mono_at_go_ms
        self.mono = lambda f: self.mono0 + f * 1000 // self.rate

    # ---- ownership of the admitted timing context ------------------------------------------------------------------------------
    def own(self, cue_id: str, generation: int) -> None:
        """The committed execution takes ownership of the context ADMITTED with this runtime (never one looked up in a replaceable environment)."""
        self.generation = generation
        if self.ctx is not None:
            self.ctx.begin_execution(cue_id, generation)

    def release(self, generation: int) -> bool:
        """Ownership ends for THIS execution's generation only, and only once its termination has been positively established."""
        if self.ctx is None or generation != self.generation:
            return False
        return self.ctx.end_execution(generation)

    # ---- binding and activation --------------------------------------------------------------------------------------------------
    def bind(self, sched) -> None:
        """Attach to this instance's own scheduler (never to anything the caller owns) and take the adaptive starts from the default offset."""
        self.sched = sched
        for l in self.layers:
            sched.hold_pending_start(l.spec.layer_id)          # adaptive starts are decided here, never by the default offset

    def activate(self) -> None:
        """At the first frame of the committed execution: attach the shared clock and install what the execution is authorised to install.
        Evidence without a scope of its own is bound to THIS activation's scope, never relabelled with a later one."""
        if self.active:
            return
        self.active = True
        ctx, env = self.ctx, self.env
        self.clock = ctx.clock if ctx is not None else MusicalClock(env.policy, self.plan.rate, env.relationship)
        self.scope = self.clock.scope
        if self.prior is not None:
            self.clock.install_prior(self.prior, self.mono0)
        anchors = [l.lt.anchor for l in self.layers if l.lt.anchor is not None]
        if anchors:
            self.clock.declare_anchor(anchors[0].position_tick, 0)        # one shared POSITION; each layer's use of it is authorised separately
        self._feed = iter(env.feed() if env.feed else ())
        self._advance_feed()

    # ---- feed -----------------------------------------------------------------------------------------------------------------
    def _advance_feed(self):
        self._next_item = next(self._feed, None)

    def _deliver(self, now):
        while self._next_item is not None and self._next_item[0] <= now:
            item = self._next_item
            self._advance_feed()
            scope = item[2] if len(item) > 2 else self.scope
            r = self.clock.observe(item[1], scope, item[0], self.mono(item[0]))
            if r != 'accepted':
                self.refused += 1
        while self._ri < len(self._resources) and self._resources[self._ri].frame <= now:
            self.gate.apply(self._resources[self._ri])
            self._ri += 1
        self.clock.suspend(self.gate.observation_suspended)

    # ---- the wake contract ------------------------------------------------------------------------------------------------------
    def next_wake(self, now: int) -> int | None:
        if self.dead or not self.active or self.sched is None or self.sched.state != 'running':
            return None                        # once STOP, abort or failure owns the cue the timing path is not consulted at all
        c = []
        if self._next_item is not None:
            c.append(self._next_item[0])
        if self._ri < len(self._resources):
            c.append(self._resources[self._ri].frame)
        d = self.clock.next_deadline(self.mono(now))
        if d is not None:
            c.append(_ceil_frame(d - self.mono0, self.rate))      # d is on the MONOTONIC scale: frame 0 of this instance is mono0
        for l in self.layers:
            if l.state == 'waiting' and l.lt.opening.wait_frames > now:
                c.append(l.lt.opening.wait_frames)
            if l.state == 'holding':
                c.append(l.since + l.lt.fallback.hold_frames + 1)
            if l.lt.anchor is not None and l.state in ('waiting', 'ready', 'following', 'holding'):
                c.append(self.go_frame + l.lt.anchor.expire_frames)
        c = [x for x in c if x > now]
        return min(c) if c else None

    # ---- the driver step ---------------------------------------------------------------------------------------------------------
    def at(self, now: int) -> tuple:
        """Evaluate at frame `now` == the scheduler's position, BEFORE the events of `now` are processed. Returns timing events."""
        out: list = []
        sched = self.sched
        if self.dead or sched.state != 'running':
            return ()
        self.activate()
        self._deliver(now)
        view = self.clock.evaluate(now, self.mono(now))
        if sched.state == 'running' and not self.failing:      # STOP, abort and failure own the cue: timing changes nothing from here on
            revisions = self.clock.take_revisions()
            resource = self.gate.timing_degraded
            for l in self.layers:
                if sched.terminal or self.failing or sched.state != 'running':
                    break
                self._layer(l, view, now, revisions, resource, out)
        self._cue_state(view, now, out)         # AFTER the layers: the summary names this frame's decisions, whatever the caller's block size
        return tuple(out)

    def fault(self, now: int, exc) -> tuple:
        """The timing path itself failed. It can never reach the playback command path: the worker is treated as failed and `contain` resolves
        every adaptive layer by its authored fallback (RESOURCE_EXHAUSTION). Public so a caller can name the failure; `contain` is the logic."""
        return contain(self, now, exc)

    # ---- per-layer decisions ----------------------------------------------------------------------------------------------------
    def _anchor_ok(self, l, view, now) -> bool:
        """May THIS layer rely on the phase now? Per layer: a layer that relied on the provisional anchor keeps ITS OWN disagreement bound
        even after the shared clock converged to measured phase (the conversion does not erase a violation of its policy); a layer that never
        relied on an anchor needs only reliable measured phase and borrows nothing from another layer's anchor."""
        a = l.lt.anchor
        if a is not None and view.phase == 'provisional':
            l.reliant = True                      # from now on this layer's own authorisation is part of its start or continuation
        if a is not None and l.reliant and not l.anchor_released and view.phase == 'measured' and not self._violated(l, view):
            l.anchor_released = True              # converged within its own bound: from here it follows measured phase on its merits
        if view.phase == 'measured':
            return True                           # reliable measured phase may satisfy every independently eligible layer
        if a is None:
            return False                          # a layer that did not author a provisional anchor never borrows another layer's
        if now - self.go_frame >= a.expire_frames:
            return False
        return not (view.phase_error_frames is not None and abs(view.phase_error_frames) > a.max_disagreement_frames)

    def _violated(self, l, view) -> bool:
        """True when this layer relied on its provisional anchor and the disagreement seen meanwhile exceeded ITS OWN authored bound,
        whether or not the shared phase has since become measured. Sticky until the layer leaves its reliance (it falls back)."""
        a = l.lt.anchor
        return a is not None and l.reliant and not l.anchor_released and abs(view.anchor_error_frames) > a.max_disagreement_frames

    def _layer(self, l, view, now, revisions, resource, out):
        sched, lid = self.sched, l.spec.layer_id
        ls = sched.layer_state(lid)
        if l.state in ('omitted', 'failing') or ls in ('ended', 'cancelled', 'silenced', 'releasing'):
            return
        if ls == 'sounding' and l.state in ('waiting', 'ready'):
            self._set(l, 'following', now, None, out)
        anchor_ok = self._anchor_ok(l, view, now)
        if l.state in ('waiting', 'ready'):
            self._pending(l, view, now, resource, anchor_ok, out)
            return
        if l.state == 'fallback':
            self._maybe_return(l, view, now, resource, out)
            return
        sit = D.situation_of(view, l.cls, resource_degraded=resource, anchor_ok=anchor_ok, anchor_violated=self._violated(l, view))
        held = now - l.since if l.state == 'holding' else 0
        outcome = D.resolve(l.lt, l.cls, sit, held_frames=held)
        if outcome in (D.Outcome.FOLLOW, D.Outcome.RETURN, D.Outcome.ENTER):
            if l.state == 'holding':
                self._set(l, 'following', now, None, out)
            self._retempo(l, view, now, revisions, out)
        elif outcome is D.Outcome.HOLD:
            if l.state != 'holding':
                self._set(l, 'holding', now, sit.value, out)
        else:
            self._apply(outcome, l, view, now, sit.value if sit else None, out)

    def _pending(self, l, view, now, resource, anchor_ok, out):
        sched, lid, lt = self.sched, l.spec.layer_id, l.lt
        dec, sit = _opening(view, lt, l.cls, anchor_ok=anchor_ok, hypothetical_anchor=False, resource=resource, anchor_violated=self._violated(l, view))
        if dec == 'start':
            chosen = self._start_frame(l, view, now)
            frame, tick = (None, None) if chosen is None else chosen
            if frame is None:
                self._apply(D._fallback(lt, Situation.LATE_PHASE if l.cls is P.Timing.BEAT_SYNCHRONISED else Situation.MISSING_AT_START),
                            l, view, now, 'late_no_entry', out)
                return
            lm = self._pending_map(l, view, frame, tick)
            try:
                sched.adopt_layer_map(lid, lm)
                if l.planned != frame:
                    sched.retime_pending_start(lid, frame)
            except LateCommand:
                self._apply(D._fallback(lt, Situation.RESOURCE_EXHAUSTION), l, view, now, 'late_start', out)
                return
            l.planned, l.lmap = frame, lm
            if l.state != 'ready':
                self._set(l, 'ready', now, None, out)
        elif dec == 'wait':
            if l.state == 'ready':                     # evidence was withdrawn before the start: it is not started on stale evidence
                sched.hold_pending_start(lid)
                l.planned = None
                self._set(l, 'waiting', now, sit.value if sit else None, out)
            elif now >= lt.opening.wait_frames and lt.opening.wait_frames > 0:
                self._apply(D._fallback(lt, sit or Situation.MISSING_AT_START), l, view, now, (sit or Situation.MISSING_AT_START).value, out)
        else:
            self._apply(D.Outcome(dec), l, view, now, sit.value if sit else None, out)

    def _start_frame(self, l, view, now):
        """(frame, tick) of the earliest authorised start that is still in the future, or None (a missed event is never played late)."""
        spec, lt = l.spec, l.lt
        floor = now + self.policy.min_entry_lead_frames
        if l.cls is P.Timing.PULSE_FOLLOWING:
            floor = max(floor, spec.offset_frames)       # a pulse-following layer is a fixed-offset layer until it follows; a beat layer is placed musically
            cands = [spec.offset_frames] + ([] if lt.entries is None else list(lt.entries.entries()))
            return next(((c, lt.start_tick) for c in cands if c >= floor), None)
        cands = [lt.start_tick] + ([] if lt.entries is None else list(lt.entries.entries()))
        for c in cands:
            f = view.map.frame_of(c)
            if f >= floor:
                return f, c                       # the entry actually used is where the source's offset 0 sounds
        return None

    def _pending_map(self, l, view, frame, tick):
        _, intro, loop, repeat, looping = _geometry(l.spec, l.lt)
        start = tick
        bm = view.map if l.cls is P.Timing.BEAT_SYNCHRONISED else BeatMap.anchored(self.rate, start, frame, view.tempo_mbpm)
        return LayerMap(bm, start, intro, loop, repeat, looping)

    def _retempo(self, l, view, now, revisions, out):
        """Apply the shared clock's revisions to a started layer: the SAME revisions, at the SAME frames, for every adaptive layer."""
        lm = l.lmap
        if lm is None or not revisions:
            return
        try:
            if l.cls is P.Timing.BEAT_SYNCHRONISED:
                nm = lm.with_map(view.map)
            else:
                bm = lm.beat_map
                for r in revisions:
                    bm = bm.revise(max(r.frame, bm.segments[0].frame, now), r.mbpm, 0)
                nm = lm.with_map(bm)
            if self.sched.set_layer_map(l.spec.layer_id, nm, now):
                l.lmap = nm
        except (LateCommand, ValueError):
            self._apply(D._fallback(l.lt, Situation.UNRELIABLE_REFERENCE), l, view, now, 'revision_rejected', out)

    def _maybe_return(self, l, view, now, resource, out):
        if not l.lt.allow_return or l.cls is not P.Timing.PULSE_FOLLOWING or resource:
            return
        if not (view.state is TimingState.TRACKING and view.tempo_source == 'live' and view.fresh and not view.degraded):
            return
        lt, spec = l.lt, l.spec
        sf = now - self._origin(l)
        cur = sf * lt.source_mbpm * TICKS_PER_BEAT // (self.rate * 60_000)
        start, intro, loop, repeat, looping = _geometry(spec, lt)
        k = max(0 if intro else 1, -(-(cur - intro) // loop) if loop else 1)
        lm = LayerMap(BeatMap.anchored(self.rate, cur, now, view.tempo_mbpm), 0, intro, loop, repeat, looping)
        try:
            if self.sched.rejoin_layer_map(spec.layer_id, lm, now, k):
                l.lmap = lm
                self._set(l, 'following', now, 'returned', out)
        except LateCommand:
            pass

    def _origin(self, l):
        return self.sched._layers[l.spec.layer_id].origin

    # ---- applying an authored outcome -------------------------------------------------------------------------------------------
    def _apply(self, outcome, l, view, now, reason, out):
        sched, lid, lt = self.sched, l.spec.layer_id, l.lt
        if outcome is D.Outcome.FAIL_CUE:
            self.failing = True
            l.state = 'failing'
            out += sched.fail_for_timing(now, f'timing: layer {lid} cannot be satisfied ({reason}) and has no authored strategy')
            out.append(Event(now, 'layer_timing', lid, f'failing:{reason}'))
            return
        if outcome is D.Outcome.OMIT:
            out += sched.omit_layer(lid, now)
            self._set(l, 'omitted', now, reason, out)
            return
        if outcome is D.Outcome.AUTHORED_RATE:
            ls = sched.layer_state(lid)
            if ls == 'sounding':
                lm = l.lmap
                off = lm.source_offset(now, lt.source_mbpm) if lm is not None else now - self._origin(l)
                sched.switch_to_authored_rate(lid, now, off)
                l.lmap = None
            elif ls == 'pending':
                if l.spec.offset_frames >= now:
                    sched.adopt_layer_map(lid, None)
                    sched.retime_pending_start(lid, l.spec.offset_frames)
                    l.planned = l.spec.offset_frames
                else:                              # the authored offset has passed: a missed event is omitted, never played late
                    self.late_omitted += 1
                    if lt.importance is Importance.ESSENTIAL:
                        self._apply(D.Outcome.FAIL_CUE, l, view, now, 'authored offset passed', out)
                        return
                    out += sched.omit_layer(lid, now)
                    self._set(l, 'omitted', now, 'authored offset passed', out)
                    return
            self._set(l, 'fallback', now, reason, out)

    def _set(self, l, state, now, reason, out):
        l.state, l.since, l.reason = state, now, reason
        out.append(Event(now, 'layer_timing', l.spec.layer_id, state if reason is None else f'{state}:{reason}'))

    def _cue_state(self, view, now, out):
        st = view.state
        if any(l.state in ('fallback', 'omitted') for l in self.layers):
            st = TimingState.FALLBACK_ACTIVE
        if st is not self.cue_state:
            self.cue_state = st
            out.append(Event(now, 'timing_state', None, st.value))

    def layer_states(self) -> dict:
        return {l.spec.layer_id: l.state for l in self.layers}


def contain(rt: TimingRuntime, now: int, exc) -> tuple:
    """Bounded containment of a failed timing worker (F09). Depends on NOTHING the worker owns (no clock, feed, wake calculation or fault
    handler): only the plan's authored fallbacks and the scheduler's public seams. Runs at most once per instance (`dead` is set first, so
    there is no retry loop). Every adaptive layer not already degraded resolves by its authored fallback for RESOURCE_EXHAUSTION: authored
    rate, omission, or, for an essential layer with no authorised strategy, the established controlled timing failure. A seam that itself
    fails escalates to the controlled failure; it is never ignored and never leaves a layer following a frozen timing map. Free-running
    layers are not touched by the degradation (a cue failure ends the whole cue by its authored release, as for any required-layer failure)."""
    already = rt.dead
    rt.dead = True
    out: list = [] if already else [Event(now, 'timing_worker_failed', None, type(exc).__name__)]
    try:
        rt.gate.apply(ResourceEvent(now, worker=WorkerState.FAILED))
    except Exception:                                  # noqa: BLE001 - the gate is diagnostic here, never a precondition
        pass
    sched = rt.sched
    if sched is None or sched.terminal or sched.state != 'running':
        return tuple(out)
    for l in rt.layers:
        if l.state in ('fallback', 'omitted', 'failing'):
            continue
        if sched.terminal or sched.state != 'running':
            break
        try:
            rt._apply(D._fallback(l.lt, Situation.RESOURCE_EXHAUSTION), l, None, now, 'resource_exhaustion', out)
        except Exception:                              # noqa: BLE001 - escalate: the layer cannot be degraded safely
            rt.failing = True
            l.state = 'failing'
            try:
                out += sched.fail_for_timing(now, f'timing: layer {l.spec.layer_id} could not be degraded after a timing failure')
            except Exception:                          # noqa: BLE001
                sched.fail(None, now, 'timing containment failed')
    return tuple(out)
