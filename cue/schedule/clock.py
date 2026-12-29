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

from cue.domain.timing import CandidateProfile, TimingError, TEMPO_MBPM, VerifiedApprovedMeaning, VerifiedPublishedPin, document_digest, song_revision_structure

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
    min_correction_interval_frames: int = 1   # a tempo or phase correction is applied at most once per this many CAPTURE frames (no unbounded rate)
    min_entry_lead_frames: int = 0    # a start must lie at least this far in the future

    FIELDS = ('min_mbpm', 'max_mbpm', 'min_tempo_conf_ppt', 'min_phase_conf_ppt', 'stale_ms', 'hold_ms', 'lost_ms', 'prior_hold_ms',
              'recover_updates', 'max_tempo_step_mbpm', 'max_phase_step_frames', 'max_phase_error_frames', 'disagree_ppt',
              'prior_min_conf_ppt', 'prior_max_age_days', 'max_drift_ppm', 'min_correction_interval_frames', 'min_entry_lead_frames')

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
        if not (self.stale_ms < self.lost_ms and self.hold_ms <= self.lost_ms and self.recover_updates >= 1 and self.min_correction_interval_frames >= 1):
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
    candidate) for one song passage. It carries no beat phase and no permission to start anything. An approved prior is a CLAIM about a
    verified revision: `prior_refusal` re-derives what the verified revision says and refuses any difference, so a matching label is
    never accepted as proof of content."""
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
    profile_digest: str | None = None  # the exact immutable profile document the numbers came from


def _passage(profile, passage_key):
    return next((x for x in profile.passages if x.key == passage_key), None)


def _meaning_of(verified):
    """(meaning, pin_or_None) of a result of the existing verification contracts; anything else is not verified."""
    if isinstance(verified, VerifiedPublishedPin):
        return verified.meaning, verified.pin
    if isinstance(verified, VerifiedApprovedMeaning):
        return verified, None
    return None, None


@dataclass(frozen=True)
class ApprovedContext:
    """The ACTUAL song context an approved timing meaning was verified against. A `VerifiedApprovedMeaning` is portable and names no song, and a
    caller's label proves nothing, so this value holds the authoritative immutable inputs (the library, the song, the exact published revision and
    the verified meaning) and DERIVES everything else from them: the cue identities and their order are read from that revision, never stored.
    Its invariant is checked on EVERY construction, `dataclasses.replace` included: the pin's song is this song, and the portable structure of
    this exact song revision is the verified meaning's structure. An inconsistent context therefore cannot exist. Restore-style identity
    remapping stays valid because only the portable structure is compared. No persistence, no management, no cryptography: an internal
    integrity requirement."""
    library: object
    song_id: str
    song_revision_id: str
    verified: object                # the VerifiedPublishedPin or VerifiedApprovedMeaning

    def __post_init__(self):
        meaning, pin = _meaning_of(self.verified)
        if meaning is None:
            raise ValueError('APPROVED_UNVERIFIED: a verified published pin or approved meaning is required')
        if pin is not None and pin.song_id != self.song_id:
            raise ValueError('SONG_CONTEXT_MISMATCH: the pin belongs to another song')
        try:
            structure = song_revision_structure(self.library, self.song_id, self.song_revision_id)
        except TimingError as e:
            raise ValueError(f'SONG_CONTEXT_MISMATCH: the library holds no such song revision ({e})') from e
        if structure != meaning.structure or meaning.revision.context.cue_count != structure.cue_count:
            raise ValueError('SONG_CONTEXT_MISMATCH: the meaning was not verified against this song revision')

    @property
    def cue_ids(self) -> tuple:
        """The cue identities of the exact song revision, in order: the position IN THE SONG REVISION is the cue ordinal."""
        song = next(x for x in self.library.songs if x.song_id == self.song_id)
        rev = next(x for x in song.revisions if x.revision_id == self.song_revision_id)
        return tuple(c.cue_id for c in rev.cues)

    @property
    def meaning(self):
        return _meaning_of(self.verified)[0]

    @property
    def pin(self):
        return _meaning_of(self.verified)[1]

    @property
    def logical(self):
        return getattr(self.verified, 'logical', None)

    @property
    def revision(self):
        return self.meaning.revision

    @property
    def profile(self):
        return self.meaning.profile

    def ordinal_of(self, cue_id):
        ids = self.cue_ids
        return ids.index(cue_id) if ids.count(cue_id) == 1 else None


def approved_context(library, song_id: str, song_revision_id: str, verified) -> ApprovedContext:
    """Bind a verified approved meaning (published pin or unpublished) to a song revision of the library. Refuses (ValueError with a stable
    code first) a meaning that is not verified, a pin of another song, and a meaning whose portable structure is not that revision's."""
    return ApprovedContext(library, song_id, song_revision_id, verified)


def prior_from_approved(verified, passage_key: str, *, song_id: str | None = None, age_days: int = 0) -> TimingPrior:
    """From a VERIFIED approved revision: a `VerifiedPublishedPin` (the published, authoritative path; its song is the pin's) or a
    `VerifiedApprovedMeaning` (an approved but unpublished revision, REHEARSAL only; the caller names the song). Nothing else is
    accepted: a profile object with a pin label attached is not evidence of anything."""
    ctx = verified if isinstance(verified, ApprovedContext) else None
    meaning, pin = _meaning_of(ctx.verified if ctx else verified)
    if meaning is None:
        raise ValueError('an approved prior is derived only from a verified published pin or a verified approved meaning')
    sid = ctx.song_id if ctx is not None else pin.song_id if pin is not None else song_id
    p = _passage(meaning.profile, passage_key)
    return TimingPrior('approved', sid, passage_key, None if p is None else p.opening.tempo_mbpm,
                       0 if p is None else p.opening.pulse_confidence_ppt, None if pin is None else pin.revision_id,
                       meaning.revision_digest, True, age_days, False, meaning.profile_digest)


@dataclass(frozen=True)
class SelectedCandidate:
    """The operator's explicit selection of ONE candidate profile for a REHEARSAL evaluation run: the authoritative content a candidate prior
    is checked against (the existing immutable `CandidateProfile`, its own lineage and digest). It is never an approved revision, it is
    not persisted and it creates no candidate management: it only says WHICH document, for WHICH song, the operator selected."""
    song_id: str
    profile: CandidateProfile

    def __post_init__(self):
        if not isinstance(self.profile, CandidateProfile) or not isinstance(self.song_id, str):
            raise ValueError('a SelectedCandidate names a song and an existing CandidateProfile')


def prior_from_candidate(selection, passage_key: str, song_id: str | None = None, *, selected: bool = True, age_days: int = 0) -> TimingPrior:
    """From the existing candidate-profile contract. Provenance is the candidate's own lineage (`based_on`, the approved revision it evolved
    from, or None) and the exact document digest; it is never an approved revision. `selection` is a `SelectedCandidate` (or a bare
    CandidateProfile with `song_id`, which `prior_refusal` will still refuse unless the SAME document is selected by the operator)."""
    profile = selection.profile if isinstance(selection, SelectedCandidate) else selection
    song_id = selection.song_id if isinstance(selection, SelectedCandidate) else song_id
    p = _passage(profile, passage_key)
    return TimingPrior('candidate', song_id, passage_key, None if p is None else p.opening.tempo_mbpm,
                       0 if p is None else p.opening.pulse_confidence_ppt, None, profile.lineage.based_on, True, age_days, selected,
                       document_digest(profile))


def prior_refusal(prior, *, mode, song_id, passage_key, verified, policy, cue_id=None) -> str | None:
    """None when the prior is ELIGIBLE (spec 7.5.5a), else the stable refusal code. No bound is ever lowered for a candidate. For an
    approved prior, `verified` is the result of the existing verification contracts and every number and identity of the prior is
    compared with it: PERFORMANCE needs a verified PUBLISHED pin (an approved revision that is not published never serves a performance)."""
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
        if not prior.selected or not isinstance(verified, SelectedCandidate):
            return 'PRIOR_NOT_SELECTED'             # a caller-supplied flag is a claim: only the operator's selection of the document is proof
        if not (prior.provenance_known and prior.profile_digest):
            return 'PRIOR_PROVENANCE_UNKNOWN'
        if verified.song_id != song_id or prior.profile_digest != document_digest(verified.profile) \
                or prior.revision_digest != verified.profile.lineage.based_on:
            return 'PRIOR_CANDIDATE_MISMATCH'       # not the selected candidate: other document, other song or contradictory lineage
        p = _passage(verified.profile, passage_key)
        if p is None:
            return 'PRIOR_ABSENT'
        if (p.opening.tempo_mbpm, p.opening.pulse_confidence_ppt) != (prior.tempo_mbpm, prior.pulse_confidence_ppt):
            return 'PRIOR_CONTENT_MISMATCH'         # same digest label, different numbers: re-derived from the selected content
    else:
        if not (prior.provenance_known and prior.revision_digest and prior.profile_digest):
            return 'PRIOR_PROVENANCE_UNKNOWN'
        ctx = verified if isinstance(verified, ApprovedContext) else None
        meaning, pin = _meaning_of(ctx.verified if ctx else verified)
        if meaning is None:
            return 'PRIOR_NOT_PINNED' if mode is TimingMode.PERFORMANCE else 'PRIOR_UNVERIFIED'
        if mode is TimingMode.PERFORMANCE and pin is None:
            return 'PRIOR_NOT_PINNED'                # in PERFORMANCE only the prior pinned to the selected published revision
        # WHOSE knowledge is this? A song label is a claim: the song is proven by the pin's own song or by the library-bound context.
        if ctx is not None:
            if ctx.song_id != song_id or (pin is not None and pin.song_id != ctx.song_id):
                return 'PRIOR_WRONG_SONG'
        elif pin is None:
            return 'PRIOR_SONG_UNVERIFIED'           # a bare approved meaning names no song: only an ApprovedContext proves it
        if pin is not None and (pin.song_id != song_id or pin.revision_id != prior.revision_id):
            return 'PRIOR_REVISION_MISMATCH'
        if (meaning.revision_digest, meaning.profile_digest) != (prior.revision_digest, prior.profile_digest):
            return 'PRIOR_REVISION_MISMATCH'
        p = _passage(meaning.profile, passage_key)
        if p is None:
            return 'PRIOR_ABSENT'
        assoc = next((a for a in meaning.revision.associations if a.key == passage_key), None)
        if assoc is None:
            return 'PRIOR_PASSAGE_UNASSOCIATED'      # the revision does not associate this passage with anything
        if assoc.cue_ordinal is not None:            # cue-specific knowledge: the association must be ESTABLISHED, never assumed
            if ctx is None:
                return 'PRIOR_ASSOCIATION_UNVERIFIED'
            if len(ctx.cue_ids) != meaning.structure.cue_count or len(set(ctx.cue_ids)) != len(ctx.cue_ids):
                return 'PRIOR_ASSOCIATION_CONTRADICTORY'
            ordinal = ctx.ordinal_of(cue_id)
            if ordinal is None:
                return 'PRIOR_CUE_UNKNOWN'           # this cue is not a cue of the verified song revision
            if assoc.cue_ordinal != ordinal:
                return 'PRIOR_PASSAGE_UNASSOCIATED'
        # a whole-song passage (p0, no cue ordinal) is whole-song knowledge as authored: it is never a fallback for a cue-specific one
        if (p.opening.tempo_mbpm, p.opening.pulse_confidence_ppt) != (prior.tempo_mbpm, prior.pulse_confidence_ppt):
            return 'PRIOR_CONTENT_MISMATCH'          # same label, different profile content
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

    def _scale(self) -> int:
        """Capture frames per 10**6 playback frames: a constant, measured drift, honoured by the mapping (single clock: no drift)."""
        return 1_000_000 + (self.drift_ppm or 0) if self.kind == 'unsynchronised' else 1_000_000

    def to_playback(self, capture_frame: int) -> int:
        """The playback frame at which Cue must schedule to coincide with an event heard at capture counter `capture_frame`. A declared,
        measured constant drift is applied to the elapsed capture time (floor division: one rounding, no accumulation)."""
        return ((capture_frame - self.offset_frames) * 1_000_000 // self._scale()
                - self.capture_latency_frames - self.output_latency_frames)

    def capture_at(self, playback_frame: int) -> int:
        """The capture counter value that coincides with `playback_frame` (inverse of the offset and drift, latencies excluded: this is the
        arrival instant, used to age a report, not the instant its sound is to be matched)."""
        return self.offset_frames + playback_frame * self._scale() // 1_000_000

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
    phase: str                        # 'measured' (current) | 'historical' (measured once, no longer current) | 'provisional' | 'none' | 'untrusted'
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
    phase_age_ms: int | None = None   # age of the latest report that carried RELIABLE phase evidence (a tempo-only report never refreshes it)
    anchor_error_frames: int = 0      # the LARGEST disagreement (frames) between measured phase and the provisional anchor's map while it was provisional


@dataclass(frozen=True)
class Revision:
    """A tempo or phase revision of the shared map, to be applied by every consumer at the same frame."""
    frame: int
    mbpm: int
    shift_frames: int
    reanchor: bool = False            # the phase was re-established after being lost: a NEW map, never a correction of the old one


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
        self.last_capture = {}           # per kind of evidence: strictly increasing capture counters (a duplicate or delayed report is refused)
        self.last_beat = None            # (capture_frame, tick) of the latest ACCEPTED beat claim: a repeated beat is not new phase evidence
        self.phase_good = None           # mono_ms at which the latest NEW beat with reliable phase evidence was CAPTURED
        self.phase_low = False           # the latest report that claimed a beat said its phase confidence is below the bound
        self.last_correction = None      # capture frame of the latest applied tempo or phase correction
        self.live_ever = False
        self.ambiguity = None
        self.map = None
        self.phase = 'none'
        self.anchor = None               # (position_tick, go_frame) while provisional
        self.profile_disagreement = self.phase_disagreement = False
        self.phase_error = None
        self.anchor_err_max = 0          # largest |phase error| seen while the phase was provisional: a global conversion to measured does not erase it
        self.good_streak = 0
        self.state = TimingState.ACQUIRING if self.required else TimingState.NOT_REQUIRED
        self.state_since = 0
        self.last_tick = 0
        self._trusted = self.rel.phase_trusted(self.policy)
        if self.rel.latency_variable:
            self.finding('LATENCY_VARIABLE', 0)

    def fork(self) -> 'MusicalClock':
        """An independent copy: admission asks its questions of a copy, so a refused or merely examined GO leaves the caller's clock as it was."""
        c = object.__new__(MusicalClock)
        c.__dict__.update(self.__dict__)
        c.pulses, c.findings, c.revisions = (deque(self.pulses, maxlen=PULSE_HISTORY), deque(self.findings, maxlen=FINDING_HISTORY),
                                             deque(self.revisions, maxlen=REVISION_QUEUE))
        c.last_capture = dict(self.last_capture)
        return c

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

    def release_execution(self) -> None:
        """The execution that installed a prior or declared an anchor ended: neither outlives it (a candidate prior in particular never leaks into
        a later cue or mode). Measured evidence is not erased: the band does not stop playing because a cue ended."""
        self.prior = self.prior_since = None
        if self.tempo_source == 'prior':
            self.tempo, self.tempo_source, self.tempo_conf = None, None, 0
        if self.phase == 'provisional':
            self.map, self.phase, self.phase_error = None, 'none', None
        self.anchor = None
        self.profile_disagreement = False
        self.revisions.clear()

    def declare_anchor(self, position_tick: int, go_frame: int) -> None:
        """OPERATOR-DECLARED: musical position `position_tick` is at `go_frame`. Position only: no tempo, no phase confidence, and it
        never becomes 'measured' by waiting. It places nothing unless a tempo source exists."""
        if self.anchor is None and self.phase != 'measured':
            self.anchor = (position_tick, go_frame)
            self.anchor_err_max = 0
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
        kind = type(obs)
        last = self.last_capture.get(kind)
        if last is not None and cf <= last:
            self.finding('DUPLICATE' if cf == last else 'OUT_OF_ORDER', now_frame)
            return 'DUPLICATE' if cf == last else 'OUT_OF_ORDER'      # a repeat never refreshes freshness or corrects again
        age_frames = self.rel.capture_at(now_frame) - cf
        if age_frames < 0:
            self.finding('FUTURE_CAPTURE', now_frame)
            return 'FUTURE_CAPTURE'                                  # evidence cannot come from after the instant it arrives
        age_ms = age_frames * 1000 // self.rate
        if age_ms > self.policy.stale_ms:
            self.finding('DELAYED', now_frame)
            return 'DELAYED'                                         # a late arrival is never fresh: it manufactures no freshness and no watermark
        if isinstance(obs, EstimateReport):
            bad = self._invalid_estimate(obs)                        # COMPLETE validation first: a rejected report changes NOTHING
            if bad is not None:
                self.finding(bad, now_frame)
                return bad
        self.last_capture[kind] = cf
        at = mono_ms - age_ms                                        # the instant the evidence was CAPTURED, on the monotonic scale
        if isinstance(obs, PulseObservation):
            self.pulses.append(self.rel.to_playback(cf))
            return 'accepted'
        if isinstance(obs, SignalReport):
            return self._signal(obs.signal, at)
        if isinstance(obs, EstimateReport):
            return self._estimate(obs, now_frame, at)
        return 'MALFORMED'

    def _signal(self, sig, mono_ms):
        if not isinstance(sig, Signal):
            return 'MALFORMED'
        self.signal = sig
        if sig is not Signal.PRESENT:
            self.last_unusable, self.good_streak = mono_ms, 0
            self.reason = 'silence' if sig is Signal.ABSENT else 'unreliable'
        return 'accepted'

    def _invalid_estimate(self, r: EstimateReport) -> str | None:
        """Why a report is refused as a whole (None when it is acceptable). Pure: no state is read for update, none is written."""
        if not isinstance(r.signal, Signal) or not (isinstance(r.tempo_conf_ppt, int) and isinstance(r.phase_conf_ppt, int)
                                                    and 0 <= r.tempo_conf_ppt <= PPT and 0 <= r.phase_conf_ppt <= PPT):
            return 'MALFORMED'
        if r.tempo_mbpm is not None and not (isinstance(r.tempo_mbpm, int) and not isinstance(r.tempo_mbpm, bool)
                                             and TEMPO_BOUNDS[0] <= r.tempo_mbpm <= TEMPO_BOUNDS[1]):
            return 'MALFORMED'
        bcf, bt = r.beat_capture_frame, r.beat_tick
        if (bcf is None) != (bt is None):
            return 'MALFORMED'                                       # a beat claim is a capture frame AND a position, or nothing
        if bcf is not None:
            if not (type(bcf) is int and type(bt) is int and 0 <= bcf <= r.capture_frame):
                return 'MALFORMED'                                   # a beat is heard before (or at) the report that claims it
            if self.last_beat is not None:
                if bcf < self.last_beat[0]:
                    return 'OUT_OF_ORDER'                            # phase evidence never goes backwards in capture time
                if bcf == self.last_beat[0] and bt != self.last_beat[1]:
                    return 'MALFORMED'                               # the same heard beat cannot be two musical positions
        return None

    def _estimate(self, r: EstimateReport, now_frame: int, mono_ms: int) -> str:
        p = self.policy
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
        claimed = r.beat_capture_frame is not None
        fresh_beat, beat_mono = False, None
        if claimed:
            repeated = self.last_beat is not None and r.beat_capture_frame == self.last_beat[0]
            # PHASE evidence is as old as the BEAT, not as the report that names it: the age at ARRIVAL is the interval from the beat to the
            # report plus the report's own delivery delay, both on the declared capture clock (independently acceptable delays cannot combine
            # into evidence beyond the bound). The beat's own capture instant on the monotonic scale is what freshness is measured from.
            arrival_age_ms = (self.rel.capture_at(now_frame) - r.beat_capture_frame) * 1000 // self.rate
            beat_mono = mono_ms - (r.capture_frame - r.beat_capture_frame) * 1000 // self.rate
            # A repeat of the latest beat is information, not NEW phase evidence (it refreshes nothing and can never restore phase); a beat
            # older than the bound on arrival is history. Reports need not carry a new beat: beats are as far apart as the music is.
            fresh_beat = not repeated and arrival_age_ms <= p.stale_ms
            if not repeated:
                self.last_beat = (r.beat_capture_frame, r.beat_tick)
            if r.phase_conf_ppt < p.min_phase_conf_ppt and (fresh_beat or repeated):
                self.phase_low = True                                # explicit deterioration, even when naming an old beat: only a NEW reliable beat clears it
        phase_ok = fresh_beat and r.phase_conf_ppt >= p.min_phase_conf_ppt
        if phase_ok and not self._trusted:
            self.phase = 'untrusted' if self.phase != 'measured' else self.phase
            self.finding('PHASE_MAPPING_UNTRUSTED', now_frame)
            phase_ok = False
        allowed = self.last_correction is None or r.capture_frame - self.last_correction >= p.min_correction_interval_frames
        if phase_ok:
            was_current = self.phase_current(mono_ms)
            bf = self.rel.to_playback(r.beat_capture_frame)
            self.phase_good, self.phase_low = beat_mono, False
            if self.map is None or (self.phase == 'measured' and not was_current):
                # the first measured phase, or the phase re-established after it had stopped being current: a NEW map from this beat
                # (the old one was extrapolated history). Started beat layers have already left it; pending ones re-plan from it.
                self.map = BeatMap.anchored(self.rate, r.beat_tick, bf, new)
                self.phase, self.phase_error, self.phase_disagreement = 'measured', 0, False
                self.anchor = None
                self.tempo = new
                self.last_correction = r.capture_frame
                self.revisions.append(Revision(now_frame, new, 0, True))
                return 'accepted'
            err = bf - self.map.frame_of(r.beat_tick)
            self.phase_error = err
            if self.phase == 'provisional':
                self.anchor_err_max = max(self.anchor_err_max, abs(err))
            if abs(err) > p.max_phase_error_frames:
                self.phase_disagreement = True        # never chased and never snapped: the map is left as it is
            elif allowed:
                self.phase_disagreement = False
                shift = _clamp(err, p.max_phase_step_frames)
                if self.phase == 'provisional' and shift == err:
                    self.phase, self.anchor = 'measured', None      # converged within one bounded step: only now is it measured
        if not allowed:
            self.finding('CORRECTION_RATE_LIMITED', now_frame)
            new, shift = (self.map.mbpm if self.map is not None else new), 0
            self.tempo = self.tempo if self.map is None else new
            self._maybe_anchor_map(now_frame)
            return 'accepted'
        if self.map is not None and (new != self.map.mbpm or shift):
            self._emit(now_frame, new, shift)
            self.last_correction = r.capture_frame
        self.tempo = new
        self._maybe_anchor_map(now_frame)
        return 'accepted'

    def phase_current(self, mono_ms: int) -> bool:
        """Beat phase is CURRENT only while a recent report carried reliable phase evidence. A tempo-only report refreshes tempo and
        nothing else; a map built from older phase evidence is history (it may extrapolate, it proves nothing about now)."""
        return (self.phase_good is not None and not self.phase_low and mono_ms - self.phase_good <= self.policy.stale_ms)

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
        if phase == 'measured' and not self.phase_current(mono_ms):
            phase = 'historical'
        phase_age = None if self.phase_good is None else mono_ms - self.phase_good
        pos = None if self.map is None else self.map.tick_at(now_frame)
        return ClockView(self.state, self.tempo, self.tempo_source, None if self.prior is None else self.prior.source, self.tempo_conf,
                         phase, self.phase_conf, self.map, age, fresh, degraded, self.ambiguity, self.profile_disagreement,
                         self.phase_disagreement, self.phase_error, self.suspended, mono_ms - self.state_since, self.live_ever,
                         prior_active, self.anchor is not None, self.reason if degraded else None, self._trusted, pos, phase_age, self.anchor_err_max)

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
        if self.phase_good is not None and not self.phase_low:
            c.append(self.phase_good + p.stale_ms + 1)          # the instant the measured phase stops being current
        if self.state is TimingState.LOW_CONFIDENCE:
            c.append(self.state_since + p.hold_ms)
        if self.prior is not None and not self.live_ever:
            c.append(self.prior_since + p.prior_hold_ms + 1)
        c = [x for x in c if x > mono_ms]
        return min(c) if c else None
