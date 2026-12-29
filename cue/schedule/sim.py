"""SIMULATED playback engine for the production scheduling contract (ADR 0019). NOT a production audio backend.

`SimulatedBackend` renders small synthetic assets deterministically from the scheduler's EVENTS (it never decides timing) so
tests can verify frame positions, loop transitions, routing, gain and release. `SimulatedSession` drives one `CueScheduler`
and one backend; `SimulatedPlayback` binds a session to the ADR 0018 `PreparedCueEngine` through routing admission;
`AuthoredPreview` runs the SAME scheduler and backend for an immutable draft-like arrangement without any performance state.

It touches no ALSA, mpv, USB device, network, file or thread. It is never wired into the application (test_schedule_isolation).
The fade curve of a release is a LINEAR reference ramp: the real curve is an open owner decision (docs/SCHEDULING.md).
"""
from dataclasses import dataclass, field

from cue.domain.prepared import PreparedCueEngine
from cue.state import State
from cue.status import AudioStatus

from . import plan as P
from .devices import Admission, DeviceProfile, Purpose, admit, bound_interface_lost
from .scheduler import CueScheduler


@dataclass(frozen=True)
class AssetData:
    """Synthetic stereo samples, one value per frame and channel (linear, -1..1)."""
    left: tuple
    right: tuple

    @property
    def peak(self) -> float:
        return max(max(abs(x) for x in self.left), max(abs(x) for x in self.right))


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
    def __init__(self, plan: P.CuePlan, data: dict, channel_map: dict):
        self.plan, self.data, self.channel_map = plan, data, channel_map          # channel_map: bus -> (left channel, right channel)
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
        """(left, right) contributed by one layer at one output frame, or None. Pure function of events, plan and data."""
        run = self.runs.get(layer_id)
        if run is None or frame < run.start or (run.end is not None and frame >= run.end):
            return None
        spec = self.plan.layer(layer_id)
        asset = self.data[self.plan.domain_layer(layer_id).asset_id]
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
                ramp = 1.0 - k / spec.fade_frames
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
    """One cue instance: scheduler + backend + the deterministic stepping that connects them."""

    def __init__(self, plan, data, channel_map, generation=0, faults: Faults | None = None, interface=None):
        self.plan, self.faults, self.interface, self.generation = plan, faults or Faults(), interface, generation
        self.backend = SimulatedBackend(plan, data, channel_map)
        self.sched = CueScheduler(plan, generation, starter=self._starter)
        self.now = 0
        self.silence_confirmed = True
        self._ack_at = None

    def _starter(self, kind, layer_id, frame) -> bool:
        return layer_id not in (self.faults.fail_start if kind == 'start' else self.faults.fail_release)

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

    def late_abort_ack(self) -> tuple:
        """The backend finally confirms silence after the bound: only a failed abort can still be confirmed late."""
        self.silence_confirmed = True
        return ()

    def advance(self, frames: int) -> tuple:
        target, out = self.now + frames, []
        while self.now < target:
            nxt = self.sched.next_event_frame
            stops = [target]
            if nxt is not None:
                stops.append(nxt + 1)
            if self._ack_at is not None:
                stops.append(self._ack_at + 1)
            if self.sched.abort_deadline is not None and self.sched.state == 'aborting':
                stops.append(self.sched.abort_deadline + 1)
            step = max(min(stops), self.now + 1)
            events = list(self.sched.run_until(step))
            self.now = step
            self._after(events)
            out += events
            if self._ack_at is not None and self._ack_at < step:
                ack = self.sched.acknowledge_abort(self._ack_at)
                self._ack_at = None
                self.backend.silence(self.now)
                self.silence_confirmed = bool(ack) or self.silence_confirmed
                out += ack
            late = self.sched.expire(step - 1)
            if late:
                self.silence_confirmed = False       # an abort past its bound is unconfirmed, never presumed silent
                out += late
        return tuple(out)

    def _after(self, events) -> None:
        self.backend.apply(events)
        for e in events:
            if e.kind == 'abort_requested':
                self.backend.silence(e.frame)
                self._ack_at = None if self.faults.abort_ack_delay is None else e.frame + self.faults.abort_ack_delay
                self.silence_confirmed = False
            elif e.kind == 'cue_failed' and 'abort' not in (e.detail or ''):
                self.backend.silence(e.frame)
                self.silence_confirmed = not self.faults.stop_all_fails

    def render(self, frames: int):
        a = self.now
        self.advance(frames)
        return self.backend.render(a, self.now)

    @property
    def active(self) -> bool:
        return not self.sched.terminal


# ---- binding to the ADR 0018 state contract --------------------------------------------------------------------------------

@dataclass(frozen=True)
class GoResult:
    started: bool
    reason: str | None = None
    admission: Admission | None = None


class SimulatedPlayback:
    """GO/STOP over the ADR 0018 `PreparedCueEngine`, with routing admission BEFORE any state change or sound."""

    def __init__(self, engine: PreparedCueEngine, plans: dict, data: dict, profiles: dict, status, purpose=Purpose.SIMULATION, faults=None):
        self.engine, self.plans, self.data, self.profiles, self.status = engine, plans, data, profiles, status   # status: () -> AudioStatus
        self.purpose, self.faults = purpose, faults or Faults()
        self.session: SimulatedSession | None = None
        self.last_admission: Admission | None = None
        self.log: list = []              # every event of the CURRENT instance, reset at each GO (the older instance is not retained)

    @property
    def silence_confirmed(self) -> bool:
        return self.session is None or self.session.silence_confirmed

    def late_abort_ack(self) -> bool:
        """The backend finally confirms silence of an instance whose abort overran its bound."""
        s = self.session
        if s is None or s.sched.state != 'failed':
            return False
        s.late_abort_ack()
        return self.engine.event('aborted', s.generation)

    def _cue_id(self):
        return self.engine.cues[self.engine.index].cue_id

    def go(self) -> GoResult:
        if self.engine.state != State.READY or self.engine.termination_unconfirmed:
            return GoResult(False, f'ignored: {self.engine.state.name}')       # nothing starts and nothing is queued
        if not self.silence_confirmed:
            return GoResult(False, 'refused: silence of the previous instance is unconfirmed')
        plan = self.plans.get(self._cue_id())
        if plan is None:
            return GoResult(False, 'refused: no scheduling plan for the cue')
        adm = self.last_admission = admit(plan, self.status(), self.profiles, self.purpose)
        if not adm.ok:
            return GoResult(False, 'refused before audio: ' + ', '.join(adm.codes), adm)
        if self.engine.command('go') != 'play':
            return GoResult(False, 'refused: the engine did not accept GO')
        gen = self.engine.generation
        cmap = dict(adm.profile.bus_map)
        self.session = SimulatedSession(plan, self.data, cmap, gen, Faults(set(self.faults.fail_start), set(self.faults.fail_release),
                                                                       self.faults.abort_ack_delay, self.faults.stop_all_fails), adm.interface)
        self.log = []
        self.engine.event('started', gen)
        self._deliver(self.session.advance(1), gen)          # frame 0: every layer due at the start
        return GoResult(True, None, adm)

    def advance(self, frames: int) -> tuple:
        if self.session is None:
            return ()
        ev = self.session.advance(frames)
        self._deliver(ev, self.session.generation)
        return ev

    def stop(self) -> str | None:
        intent = self.engine.command('stop')
        s = self.session
        if s is None or intent is None:
            return intent
        if intent in ('stop', 'release'):
            self._deliver(s.stop(), s.generation)
        elif intent == 'abort':
            self._deliver(s.abort(), s.generation)
        return intent

    def audio_changed(self) -> None:
        """The existing semantics: only a successful reading that no longer lists the bound interface is a loss. It ends the
        session with an error; recovery never starts audio."""
        s = self.session
        if s is not None and s.active and bound_interface_lost(s.interface, self.status()):
            self._deliver(s.fail('audio interface lost'), s.generation)

    def inject_late(self, generation: int, event: str) -> bool:
        """A delayed completion from some older instance: the engine fences it by generation."""
        return self.engine.event(event, generation)

    def _deliver(self, events, gen) -> None:
        self.log += events
        for e in events:
            if e.kind == 'cue_complete':
                self.engine.event('ended', gen)
            elif e.kind == 'cue_settled':
                self.engine.event(e.detail, gen)
            elif e.kind == 'abort_acknowledged':
                self.engine.event('aborted', gen)
            elif e.kind == 'cue_failed':
                self.engine.event('error', gen, e.detail)


class AuthoredPreview:
    """Simulated preview of an immutable draft-like arrangement on the PERFORMANCE scheduler and backend. It holds no engine,
    store, setlist, queue cursor or build: selecting does nothing, and sound (here: samples) exists only after `play()`."""

    def __init__(self, plan: P.CuePlan, data: dict, profile: DeviceProfile, status: AudioStatus):
        self.plan, self.data, self.profile, self.status = plan, data, profile, status
        self.session: SimulatedSession | None = None
        self.admission: Admission | None = None
        self.log: list = []              # the events of frame 0, produced by play()

    def play(self) -> Admission:
        self.admission = admit(self.plan, self.status, {self.profile.stable_id: self.profile}, Purpose.SIMULATION)
        if self.admission.ok:
            self.session = SimulatedSession(self.plan, self.data, dict(self.profile.bus_map), 0, None, self.admission.interface)
            self.log = list(self.session.advance(1))
        return self.admission
