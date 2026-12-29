"""The shared musical clock: a pure, technology-independent contract driven by SIMULATED timestamped timing evidence (V5T).

ADR 0038, spec 7.5.3 to 7.5.11. This module estimates nothing from audio. Its input is already-interpreted, simulated evidence
(`EstimateReport`: what a later estimator would claim, with separate tempo and phase confidence) and its job is the part that is a
CONTRACT: keep the nine concepts apart, validate and fence evidence, map capture timestamps onto the playback sample timeline through
the declared clock relationship, slew tempo and phase by bounded smooth steps, apply freshness, and run the timing state machine
deterministically. Nothing here ever starts, stops, navigates, changes mode or writes timing knowledge.

The nine concepts and where each lives (spec 7.5.3), never merged into one number:
  1 sample clock          integer frames: `now_frame` and every `capture_frame` (two different counters, related only by `ClockRelationship`)
  2 monotonic time        `mono_ms`, only for freshness and bounds, never for placing a musical event; a regression is refused
  3 estimated tempo       `ClockView.tempo_mbpm` with its `tempo_source` ('live' | 'prior'); a prior is never a measurement
  4 observed pulse        `pulses`, the bounded history of observed pulse frames before any interpretation
  5 estimated beat phase  `BeatMap` pinned by MEASURED evidence only; `phase` is 'measured' | 'provisional' | 'none' | 'untrusted'
  6 authored anchor       the musical positions of the arrangement (`LayerTiming.start_tick`, entries); never inferred here
  7 provisional anchor    operator-declared position at GO (`declare_anchor`); no tempo, no phase confidence of its own
  8 confidence            `tempo_conf_ppt` and `phase_conf_ppt`, separate
  9 evidence freshness    `age_ms` of the latest usable report and `fresh`
Measured evidence (`EstimateReport`, `PulseObservation`, `SignalReport`), prior knowledge (`TimingPrior`), operator declarations
(`declare_anchor`) and derived clock state (`ClockView`) are different types and are never stored in one another's fields.

Bounded: pulse history, findings and pending revisions are fixed-size deques; the map keeps at most `MAX_SEGMENTS` segments. There is
no module-level default policy: every threshold comes from an explicit `TimingPolicy`, and a policy that is not `origin='qualified'`
(none can exist before V6T0 to V6T5) can never be used for PERFORMANCE.
"""
from collections import deque
from dataclasses import dataclass
from enum import Enum

from cue.domain.timing import TEMPO_MBPM

from .beatmap import TEMPO_BOUNDS, BeatMap

PULSE_HISTORY = 16
FINDING_HISTORY = 32
REVISION_QUEUE = 8
PPT = 1000


class TimingMode(str, Enum):
    """The modes in which the bounded rhythmic exception exists (ADR 0038). CREATIVE has none; timing never changes the mode."""
    PERFORMANCE = 'performance'
    REHEARSAL = 'rehearsal'
    CREATIVE = 'creative'


class TimingState(str, Enum):
    """Spec 7.5.6. The clock itself never reports FALLBACK_ACTIVE (that is a per-layer fact summarised by the runtime) nor NOT_READY
    (a refusal before GO, reported by admission)."""
    NOT_REQUIRED = 'not_required'
    ACQUIRING = 'acquiring'
    USING_PRIOR = 'using_prior'
    TRACKING = 'tracking'
    LOW_CONFIDENCE = 'low_confidence'
    REFERENCE_LOST = 'reference_lost'
    FALLBACK_ACTIVE = 'fallback_active'
    RECOVERING = 'recovering'
    NOT_READY = 'not_ready'


class Signal(str, Enum):
    PRESENT = 'present'
    ABSENT = 'absent'
    CLIPPING = 'clipping'
    INSUFFICIENT_LEVEL = 'insufficient_level'


class Ambiguity(str, Enum):
    HALF_TIME = 'half_time'
    DOUBLE_TIME = 'double_time'


# ---- policy: explicit, injected, never defaulted ----------------------------------------------------------------------------------

@dataclass(frozen=True)
class TimingPolicy:
    """Every threshold the clock uses. `origin` is 'synthetic_fixture' for the documented synthetic bounds of the tests or 'qualified'
    for values measured on the appliance (V6T0 to V6T5; none exists). No production value is proposed here."""
    origin: str
    min_mbpm: int                     # lowest tempo eligible as evidence or prior
    max_mbpm: int
    min_tempo_conf_ppt: int
    min_phase_conf_ppt: int
    stale_ms: int                     # no usable report for this long: the evidence is not fresh
    hold_ms: int                      # longest time in LOW_CONFIDENCE before the reference counts as lost
    lost_ms: int                      # no usable report for this long: the reference is lost
    prior_hold_ms: int                # longest time a prior alone may serve as the tempo source
    recover_updates: int              # consecutive reliable reports before RECOVERING becomes TRACKING
    max_tempo_step_mbpm: int          # bound of one smooth tempo correction
    max_phase_step_frames: int        # bound of one smooth phase correction
    max_phase_error_frames: int       # a measured phase further than this from the map is not chased (no snapping)
    disagree_ppt: int                 # live tempo differing from the prior by more than this is significant disagreement
    prior_min_conf_ppt: int
    prior_max_age_days: int
    max_drift_ppm: int                # unsynchronised capture/playback: the largest measured drift still accepted for phase
    min_entry_lead_frames: int = 0    # a start must lie at least this far in the future

    FIELDS = ('min_mbpm', 'max_mbpm', 'min_tempo_conf_ppt', 'min_phase_conf_ppt', 'stale_ms', 'hold_ms', 'lost_ms', 'prior_hold_ms',
              'recover_updates', 'max_tempo_step_mbpm', 'max_phase_step_frames', 'max_phase_error_frames', 'disagree_ppt',
              'prior_min_conf_ppt', 'prior_max_age_days', 'max_drift_ppm', 'min_entry_lead_frames')

    def problems(self) -> list:
        out = []
        if self.origin not in ('synthetic_fixture', 'qualified'):
            out.append('origin')
        for f in self.FIELDS:
            v = getattr(self, f)
            if not (isinstance(v, int) and not isinstance(v, bool) and v >= 0):
                out.append(f)
        if out:
            return out
        if not (TEMPO_MBPM[0] <= self.min_mbpm <= self.max_mbpm <= TEMPO_MBPM[1]):
            out.append('tempo range')
        if not (self.stale_ms < self.lost_ms and self.hold_ms <= self.lost_ms and self.recover_updates >= 1):
            out.append('freshness bounds')
        return out


# ---- the three kinds of evidence and the one derived state (distinct types) -----------------------------------------------------

@dataclass(frozen=True)
class PulseObservation:
    """MEASURED: a periodic event heard on the reference, before any interpretation as tempo or phase. `capture_frame` is the
    CAPTURE stream's sample counter (never an arrival time)."""
    capture_frame: int
    strength_ppt: int = PPT


@dataclass(frozen=True)
class SignalReport:
    """MEASURED: presence is not reliable musical timing (spec 7.5.4)."""
    capture_frame: int
    signal: Signal


@dataclass(frozen=True)
class EstimateReport:
    """What a (later, separately qualified) estimator claims, SIMULATED here. Tempo and phase carry separate confidence. A beat is
    claimed only with `beat_capture_frame` (when it was heard, capture counter) AND `beat_tick` (the position of that beat in the
    authored musical timeline): the tracker, not this clock, decides which beat it is."""
    capture_frame: int
    tempo_mbpm: int | None = None
    tempo_conf_ppt: int = 0
    beat_capture_frame: int | None = None
    beat_tick: int | None = None
    phase_conf_ppt: int = 0
    ambiguity: Ambiguity | None = None
    signal: Signal = Signal.PRESENT


@dataclass(frozen=True)
class TimingPrior:
    """PRIOR KNOWLEDGE, never a measurement: a tempo and a pulse confidence of an approved profile (or, in REHEARSAL only, a selected
    candidate) for one song passage. It carries no beat phase and no permission to start anything."""
    source: str                       # 'approved' | 'candidate'
    song_id: str
    passage_key: str
    tempo_mbpm: int | None
    pulse_confidence_ppt: int
    revision_id: str | None = None
    revision_digest: str | None = None
    provenance_known: bool = False
    age_days: int = 0
    selected: bool = False            # a candidate is used only when the operator explicitly selected it for this evaluation run


def prior_from_approved(profile, passage_key: str, pin, *, age_days: int = 0) -> TimingPrior:
    """From the existing approved-profile contract (cue.domain.timing) and the published pin that selects its revision."""
    p = next((x for x in profile.passages if x.key == passage_key), None)
    return TimingPrior('approved', pin.song_id, passage_key, None if p is None else p.opening.tempo_mbpm,
                       0 if p is None else p.opening.pulse_confidence_ppt, pin.revision_id, pin.revision_digest, True, age_days, False)


def prior_from_candidate(profile, passage_key: str, song_id: str, *, selected: bool, age_days: int = 0) -> TimingPrior:
    """From the existing candidate-profile contract. Provenance is the candidate's own lineage; it is never an approved revision."""
    p = next((x for x in profile.passages if x.key == passage_key), None)
    return TimingPrior('candidate', song_id, passage_key, None if p is None else p.opening.tempo_mbpm,
                       0 if p is None else p.opening.pulse_confidence_ppt, None, None, True, age_days, selected)


def prior_refusal(prior, *, mode, song_id, passage_key, pin, policy) -> str | None:
    """None when the prior is ELIGIBLE (spec 7.5.5a), else the stable refusal code. No bound is ever lowered for a candidate."""
    if not isinstance(prior, TimingPrior) or prior.source not in ('approved', 'candidate'):
        return 'PRIOR_MALFORMED'
    if mode is TimingMode.CREATIVE:
        return 'PRIOR_MODE_FORBIDDEN'
    if prior.song_id != song_id:
        return 'PRIOR_WRONG_SONG'
    if prior.passage_key != passage_key:
        return 'PRIOR_WRONG_PASSAGE'
    if prior.tempo_mbpm is None:
        return 'PRIOR_ABSENT'
    if prior.source == 'candidate':
        if mode is not TimingMode.REHEARSAL:
            return 'PRIOR_CANDIDATE_FORBIDDEN'      # an unapproved candidate never influences PERFORMANCE
        if not prior.selected:
            return 'PRIOR_NOT_SELECTED'
        if not prior.provenance_known:
            return 'PRIOR_PROVENANCE_UNKNOWN'
    else:
        if not (prior.provenance_known and prior.revision_id and prior.revision_digest):
            return 'PRIOR_PROVENANCE_UNKNOWN'
        if pin is None:
            if mode is TimingMode.PERFORMANCE:
                return 'PRIOR_NOT_PINNED'            # in PERFORMANCE only the prior pinned to the selected published revision
        elif (pin.song_id, pin.revision_id, pin.revision_digest) != (song_id, prior.revision_id, prior.revision_digest):
            return 'PRIOR_REVISION_MISMATCH'
    if prior.pulse_confidence_ppt < policy.prior_min_conf_ppt:
        return 'PRIOR_LOW_CONFIDENCE'
    if prior.age_days > policy.prior_max_age_days:
        return 'PRIOR_STALE'
    if not policy.min_mbpm <= prior.tempo_mbpm <= policy.max_mbpm:
        return 'PRIOR_OUT_OF_RANGE'
    return None


# ---- the declared relationship between the capture and the playback sample clocks ---------------------------------------------------

@dataclass(frozen=True)
class ClockRelationship:
    """Declared (never discovered here, spec 7.5.11). `kind`: 'single_clock' (one full-duplex interface, one hardware clock),
    'unsynchronised' (capture and playback devices drift) or 'unknown'. All offsets and latencies are integer frames, declared by a
    qualified interface profile; a latency that varies is a finding and makes the mapping untrusted."""
    kind: str = 'unknown'
    offset_frames: int = 0              # capture counter value that coincides with playback frame 0
    capture_latency_frames: int = 0
    output_latency_frames: int = 0
    drift_ppm: int | None = None        # measured and bounded, only for 'unsynchronised'
    latency_variable: bool = False

    def to_playback(self, capture_frame: int) -> int:
        """The playback frame at which Cue must schedule to coincide with an event heard at capture counter `capture_frame`."""
        return capture_frame - self.offset_frames - self.capture_latency_frames - self.output_latency_frames

    def phase_trusted(self, policy) -> bool:
        if self.latency_variable:
            return False
        if self.kind == 'single_clock':
            return True
        return self.kind == 'unsynchronised' and self.drift_ppm is not None and abs(self.drift_ppm) <= policy.max_drift_ppm


# ---- derived state -----------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class ClockView:
    """An immutable snapshot of the DERIVED clock state: what every timing-sensitive layer of the cue consumes."""
    state: TimingState
    tempo_mbpm: int | None
    tempo_source: str | None          # 'live' | 'prior' | None
    prior_kind: str | None            # 'approved' | 'candidate' | None
    tempo_conf_ppt: int
    phase: str                        # 'measured' | 'provisional' | 'none' | 'untrusted'
    phase_conf_ppt: int
    map: BeatMap | None
    age_ms: int | None
    fresh: bool
    degraded: bool                    # the latest evidence says the reference is unreliable
    ambiguity: Ambiguity | None
    profile_disagreement: bool
    phase_disagreement: bool
    phase_error_frames: int | None
    suspended: bool
    state_age_ms: int
    live_ever: bool
    prior_active: bool
    anchor_declared: bool
    reason: str | None                # the latest unusable evidence: 'silence' | 'unreliable' | 'ambiguity' | 'low_confidence'
    phase_trusted: bool
    position_ticks: int | None        # the shared musical position of this frame (None until a phase reference exists)


@dataclass(frozen=True)
class Revision:
    """A tempo or phase revision of the shared map, to be applied by every consumer at the same frame."""
    frame: int
    mbpm: int
    shift_frames: int


def _clamp(v, step):
    return max(-step, min(step, v))


class MusicalClock:
    def __init__(self, policy: TimingPolicy, rate: int, relationship: ClockRelationship, required: bool = True):
        if not isinstance(policy, TimingPolicy) or policy.problems():
            raise ValueError('an explicit, valid TimingPolicy is required; there is no default policy')
        if not isinstance(relationship, ClockRelationship):
            raise ValueError('a ClockRelationship is required (it may declare "unknown")')
        self.policy, self.rate, self.rel, self.required = policy, rate, relationship, required
        self.scope = 0
        self.pulses: deque = deque(maxlen=PULSE_HISTORY)
        self.findings: deque = deque(maxlen=FINDING_HISTORY)
        self.revisions: deque = deque(maxlen=REVISION_QUEUE)
        self.suspended = False
        self._reset()

    # ---- lifecycle -------------------------------------------------------------------------------------------------------------
    def _reset(self):
        self.pulses.clear()
        self.revisions.clear()
        self.prior = None
        self.prior_since = None
        self.tempo = None                # smoothed output tempo (mbpm)
        self.tempo_source = None
        self.tempo_conf = self.phase_conf = 0
        self.last_usable = self.last_unusable = None      # mono_ms
        self.signal = None               # the latest reported signal status
        self.reason = None               # why the latest evidence was unusable: 'silence' | 'unreliable' | 'ambiguity' | 'low_confidence'
        self.last_capture = None
        self.live_ever = False
        self.ambiguity = None
        self.map = None
        self.phase = 'none'
        self.anchor = None               # (position_tick, go_frame) while provisional
        self.profile_disagreement = self.phase_disagreement = False
        self.phase_error = None
        self.good_streak = 0
        self.state = TimingState.ACQUIRING if self.required else TimingState.NOT_REQUIRED
        self.state_since = 0
        self.last_tick = 0
        self._trusted = self.rel.phase_trusted(self.policy)
        if self.rel.latency_variable:
            self.finding('LATENCY_VARIABLE', 0)

    def finding(self, code: str, frame: int) -> None:
        self.findings.append((code, frame))

    def invalidate(self, mono_ms: int = 0) -> int:
        """Drop ALL volatile tracking state and move to a new evidence scope: evidence of the old scope is refused from now on."""
        self.scope += 1
        self._reset()
        self.state_since = mono_ms
        return self.scope

    def suspend(self, flag: bool) -> None:
        """Workload protection: while suspended no observation is accepted (freshness then decays on its own)."""
        self.suspended = flag

    def install_prior(self, prior: TimingPrior, mono_ms: int) -> None:
        """The runtime installs only an ELIGIBLE prior (see `prior_refusal`). It supplies a tempo and never a phase."""
        self.prior, self.prior_since = prior, mono_ms
        if self.tempo is None:
            self.tempo, self.tempo_source, self.tempo_conf = prior.tempo_mbpm, 'prior', prior.pulse_confidence_ppt
            self._maybe_anchor_map(0)

    def declare_anchor(self, position_tick: int, go_frame: int) -> None:
        """OPERATOR-DECLARED: musical position `position_tick` is at `go_frame`. Position only: no tempo, no phase confidence, and it
        never becomes 'measured' by waiting. It places nothing unless a tempo source exists."""
        if self.anchor is None and self.phase != 'measured':
            self.anchor = (position_tick, go_frame)
            self._maybe_anchor_map(go_frame)

    def _maybe_anchor_map(self, now_frame):
        if self.anchor is not None and self.map is None and self.tempo is not None:
            self.map = BeatMap.anchored(self.rate, self.anchor[0], self.anchor[1], self.tempo)
            self.phase = 'provisional'

    # ---- evidence --------------------------------------------------------------------------------------------------------------
    def observe(self, obs, scope: int, now_frame: int, mono_ms: int) -> str:
        """Accept (or refuse, with a stable code) one piece of MEASURED evidence. Returns 'accepted' or a refusal code."""
        if scope != self.scope:
            return 'STALE_SCOPE'
        if self.suspended:
            return 'OBSERVATION_SUSPENDED'
        mono_ms = self._tick(now_frame, mono_ms)          # time-driven transitions up to this instant come first, so the machine is
        try:                                              # driven by the evidence and the clock, never by how often someone looked
            return self._observe(obs, now_frame, mono_ms)
        finally:
            self._tick(now_frame, mono_ms)

    def _observe(self, obs, now_frame, mono_ms) -> str:
        cf = getattr(obs, 'capture_frame', None)
        if not (isinstance(cf, int) and not isinstance(cf, bool) and cf >= 0):
            return 'MALFORMED'
        if self.last_capture is not None and cf < self.last_capture:
            self.finding('OUT_OF_ORDER', now_frame)
            return 'OUT_OF_ORDER'
        self.last_capture = cf
        if isinstance(obs, PulseObservation):
            self.pulses.append(self.rel.to_playback(cf))
            return 'accepted'
        if isinstance(obs, SignalReport):
            return self._signal(obs.signal, mono_ms)
        if isinstance(obs, EstimateReport):
            return self._estimate(obs, now_frame, mono_ms)
        return 'MALFORMED'

    def _signal(self, sig, mono_ms):
        if not isinstance(sig, Signal):
            return 'MALFORMED'
        self.signal = sig
        if sig is not Signal.PRESENT:
            self.last_unusable, self.good_streak = mono_ms, 0
            self.reason = 'silence' if sig is Signal.ABSENT else 'unreliable'
        return 'accepted'

    def _estimate(self, r: EstimateReport, now_frame: int, mono_ms: int) -> str:
        p = self.policy
        if not isinstance(r.signal, Signal) or not (0 <= r.tempo_conf_ppt <= PPT and 0 <= r.phase_conf_ppt <= PPT):
            return 'MALFORMED'
        if r.tempo_mbpm is not None and not (isinstance(r.tempo_mbpm, int) and TEMPO_BOUNDS[0] <= r.tempo_mbpm <= TEMPO_BOUNDS[1]):
            return 'MALFORMED'
        self.ambiguity, self.signal = r.ambiguity, r.signal
        usable = (r.signal is Signal.PRESENT and r.ambiguity is None and r.tempo_mbpm is not None
                  and r.tempo_conf_ppt >= p.min_tempo_conf_ppt and p.min_mbpm <= r.tempo_mbpm <= p.max_mbpm)
        if not usable:
            self.last_unusable, self.good_streak = mono_ms, 0
            self.reason = ('ambiguity' if r.ambiguity is not None else 'silence' if r.signal is Signal.ABSENT
                           else 'unreliable' if r.signal is not Signal.PRESENT else 'low_confidence')
            return 'accepted'
        self.last_usable, self.live_ever = mono_ms, True
        self.good_streak += 1
        self.tempo_conf = r.tempo_conf_ppt
        if self.prior is not None:
            gap = abs(r.tempo_mbpm - self.prior.tempo_mbpm) * PPT // self.prior.tempo_mbpm
            self.profile_disagreement = gap > p.disagree_ppt
        new = r.tempo_mbpm if self.tempo is None else self.tempo + _clamp(r.tempo_mbpm - self.tempo, p.max_tempo_step_mbpm)
        self.tempo_source = 'live'
        shift = 0
        self.phase_conf = r.phase_conf_ppt
        phase_ok = (r.beat_capture_frame is not None and r.beat_tick is not None and r.phase_conf_ppt >= p.min_phase_conf_ppt)
        if phase_ok and not self._trusted:
            self.phase = 'untrusted' if self.phase != 'measured' else self.phase
            self.finding('PHASE_MAPPING_UNTRUSTED', now_frame)
            phase_ok = False
        if phase_ok:
            bf = self.rel.to_playback(r.beat_capture_frame)
            if self.map is None:
                self.map = BeatMap.anchored(self.rate, r.beat_tick, bf, new)
                self.phase, self.phase_error, self.phase_disagreement = 'measured', 0, False
                self.anchor = None
                self.tempo = new
                return 'accepted'
            err = bf - self.map.frame_of(r.beat_tick)
            self.phase_error = err
            if abs(err) > p.max_phase_error_frames:
                self.phase_disagreement = True        # never chased and never snapped: the map is left as it is
            else:
                self.phase_disagreement = False
                shift = _clamp(err, p.max_phase_step_frames)
                if self.phase == 'provisional' and shift == err:
                    self.phase, self.anchor = 'measured', None      # converged within one bounded step: only now is it measured
                elif self.phase == 'provisional':
                    pass                                          # still converging: provisional, never reported as measured
        if self.map is not None and (new != self.map.mbpm or shift):
            self._emit(now_frame, new, shift)
        self.tempo = new
        self._maybe_anchor_map(now_frame)
        return 'accepted'

    def _emit(self, frame, mbpm, shift):
        frame = max(frame, self.map.segments[0].frame)
        self.map = self.map.revise(frame, mbpm, shift)
        self.revisions.append(Revision(frame, mbpm, shift))

    def take_revisions(self) -> tuple:
        out = tuple(self.revisions)
        self.revisions.clear()
        return out

    # ---- derived state ---------------------------------------------------------------------------------------------------------
    def age_ms(self, mono_ms):
        return None if self.last_usable is None else mono_ms - self.last_usable

    def evaluate(self, now_frame: int, mono_ms: int) -> ClockView:
        """Advance the deterministic state machine to (now_frame, mono_ms) and return the immutable view. Pure in its inputs: the
        same evidence at the same times gives the same states, whatever the block size of the caller."""
        p = self.policy
        mono_ms = self._tick(now_frame, mono_ms)
        age = self.age_ms(mono_ms)
        fresh = age is not None and age <= p.stale_ms
        degraded = self.last_unusable is not None and (self.last_usable is None or self.last_unusable > self.last_usable)
        prior_active = self.prior is not None and not self.live_ever and mono_ms - self.prior_since <= p.prior_hold_ms
        phase = self.phase if self.phase != 'none' or self.anchor is None else 'provisional'
        pos = None if self.map is None else self.map.tick_at(now_frame)
        return ClockView(self.state, self.tempo, self.tempo_source, None if self.prior is None else self.prior.source, self.tempo_conf,
                         phase, self.phase_conf, self.map, age, fresh, degraded, self.ambiguity, self.profile_disagreement,
                         self.phase_disagreement, self.phase_error, self.suspended, mono_ms - self.state_since, self.live_ever,
                         prior_active, self.anchor is not None, self.reason if degraded else None, self._trusted, pos)

    def _tick(self, now_frame, mono_ms) -> int:
        """Advance the state machine to `mono_ms` (monotonic: a step backwards is refused and reported). Returns the clamped time."""
        p = self.policy
        floor = max(self.state_since, self.last_usable or 0, self.last_unusable or 0, self.last_tick)
        if mono_ms < floor:
            self.finding('MONO_REGRESSION', now_frame)
            mono_ms = floor                                # monotonic time never steps backwards
        self.last_tick = mono_ms
        age = self.age_ms(mono_ms)
        fresh = age is not None and age <= p.stale_ms
        degraded = self.last_unusable is not None and (self.last_usable is None or self.last_unusable > self.last_usable)
        prior_active = self.prior is not None and not self.live_ever and mono_ms - self.prior_since <= p.prior_hold_ms
        for _ in range(4):                                 # a chain of immediate transitions (e.g. LOW -> LOST) settles within a few steps
            new = self._next_state(age, fresh, degraded, prior_active, mono_ms)
            if new is self.state:
                break
            self.state, self.state_since = new, mono_ms
            if new in (TimingState.LOW_CONFIDENCE, TimingState.REFERENCE_LOST):
                self.good_streak = 0      # recovery is counted from the first reliable report AFTER the loss of confidence
        return mono_ms

    def _next_state(self, age, fresh, degraded, prior_active, mono_ms):
        p, s = self.policy, self.state
        if not self.required:
            return TimingState.NOT_REQUIRED
        lost = age is not None and age > p.lost_ms
        good = fresh and not degraded and self.live_ever
        if s in (TimingState.NOT_REQUIRED, TimingState.ACQUIRING):
            if good:
                return TimingState.TRACKING
            return TimingState.USING_PRIOR if prior_active else TimingState.ACQUIRING
        if s is TimingState.USING_PRIOR:
            if good:
                return TimingState.TRACKING
            return s if prior_active else TimingState.REFERENCE_LOST
        if s is TimingState.TRACKING:
            if lost:
                return TimingState.REFERENCE_LOST
            return TimingState.LOW_CONFIDENCE if (degraded or not fresh) else s
        if s is TimingState.LOW_CONFIDENCE:
            if lost or mono_ms - self.state_since >= p.hold_ms:
                return TimingState.REFERENCE_LOST
            return TimingState.RECOVERING if good else s
        if s is TimingState.RECOVERING:
            if lost:
                return TimingState.REFERENCE_LOST
            if not good:
                return TimingState.LOW_CONFIDENCE
            return TimingState.TRACKING if self.good_streak >= p.recover_updates else s
        if s is TimingState.REFERENCE_LOST:
            return TimingState.RECOVERING if good else s
        return s

    def next_deadline(self, mono_ms: int) -> int | None:
        """The earliest mono_ms (> now) at which the state can change by the passage of time alone, or None. A driver wakes there,
        so a block-size-independent trace needs no polling."""
        p, c = self.policy, []
        if self.last_usable is not None:
            c += [self.last_usable + p.stale_ms + 1, self.last_usable + p.lost_ms + 1]
        if self.state is TimingState.LOW_CONFIDENCE:
            c.append(self.state_since + p.hold_ms)
        if self.prior is not None and not self.live_ever:
            c.append(self.prior_since + p.prior_hold_ms + 1)
        c = [x for x in c if x > mono_ms]
        return min(c) if c else None
