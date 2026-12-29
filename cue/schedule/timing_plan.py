"""The AUTHORED, immutable timing contract of one cue (V5T; ADR 0038, 0041; spec 7.5.5 to 7.5.12).

A `TimingSpec` is part of the approved arrangement that a `CuePlan` carries. It says, per timing-sensitive layer and never per
instrument: how the layer opens, what it falls back to, how important it is, where it may enter, and (for a beat-synchronised
layer) whether an operator-declared provisional GO anchor is authorised. Everything here is data: nothing estimates, tracks or
plays. The class itself (`LayerSpec.timing`) is immutable for the admitted execution; this spec is frozen and the runtime copies
what it needs at admission, so later caller-owned changes cannot reach a running cue.

Importance and fallback (spec 7.5.12). A fallback is an authored, approved behaviour, never a failure:
  * `AUTHORED_RATE`  continue on the original sample-frame timeline at the authored rate (a layer not yet started starts at its
                     authored offset, which must still lie in the future);
  * `OMIT`           the authored omission of this layer: a pending layer never starts, a sounding layer releases by its authored
                     release (never an abrupt mute);
  * `NONE`           no approved strategy. An ESSENTIAL layer needing it stops the whole cue safely (a required-layer failure, never a
                     completion, nothing advances). An OPTIONAL layer may not have `NONE`: its fallback must cover every
                     situation applicable to its class, so an unapproved muting can never arise.
`covers` names the situations the authored strategy applies to; a situation outside it has no approved strategy.
"""
import math
from dataclasses import dataclass
from enum import Enum

from cue.domain.model import ID_PATTERN, Violation

from . import plan as P
from .beatmap import TEMPO_BOUNDS, TICKS_PER_BEAT

MAX_ENTRIES = 4096
MAX_TICKS = 1 << 32


class Importance(str, Enum):
    ESSENTIAL = 'essential'
    OPTIONAL = 'optional'


class Situation(str, Enum):
    """The rows of the failure table (spec 7.5.12), plus the opening and the return."""
    MISSING_AT_START = 'missing_at_start'            # no rhythmic input / no eligible tempo source at the opening
    TEMPO_WITHOUT_PHASE = 'tempo_without_phase'      # reliable tempo, unreliable (or untrusted) beat phase
    LATE_PHASE = 'late_phase'                        # phase acquired after the layer's opening
    STALE = 'stale'                                  # observations older than the qualified freshness
    PROFILE_DISAGREEMENT = 'profile_disagreement'    # live evidence disagrees significantly with the approved prior
    AMBIGUITY = 'ambiguity'                          # half-time, double-time, a fill or a pause
    UNRELIABLE_REFERENCE = 'unreliable_reference'    # clipping, insufficient level, insufficient confidence
    RESOURCE_EXHAUSTION = 'resource_exhaustion'      # observation degraded or suspended, worker failed, capacity exhausted
    REFERENCE_LOST = 'reference_lost'                # no usable reference
    REACQUIRED = 'reacquired'                        # confidence returned after a loss


class FallbackKind(str, Enum):
    AUTHORED_RATE = 'authored_rate'
    OMIT = 'omit'
    NONE = 'none'


APPLICABLE = {   # the situations that can concern a layer of each adaptive class
    P.Timing.PULSE_FOLLOWING: frozenset(s for s in Situation if s is not Situation.TEMPO_WITHOUT_PHASE and s is not Situation.LATE_PHASE),
    P.Timing.BEAT_SYNCHRONISED: frozenset(Situation),
}


@dataclass(frozen=True)
class Fallback:
    kind: FallbackKind
    covers: frozenset = frozenset()
    hold_frames: int = 0           # bounded hold of the last estimate on ambiguity (both classes) and on stale evidence (pulse only), then the fallback
    sustained: bool = False        # AUTHORED_RATE only: the author approves continuing an INDEFINITE layer at its authored rate for as long as the cue runs

    def __post_init__(self):
        if isinstance(self.covers, (set, list, tuple)):
            object.__setattr__(self, 'covers', frozenset(self.covers))


@dataclass(frozen=True)
class Opening:
    prior_allowed: bool = False    # situation B: an eligible timing prior may serve as the tempo source at the opening
    wait_frames: int = 0           # situation C: how long after GO the layer may wait for evidence (0 = do not wait)


@dataclass(frozen=True)
class ProvisionalAnchor:
    """An authorised GO-derived provisional anchor of a beat-synchronised layer: the operator's GO declares that musical position
    `position_tick` is at frame 0. It supplies position only: no tempo, no phase confidence."""
    position_tick: int
    expire_frames: int             # after this many frames without reliable measured phase the anchor expires (never held for ever)
    max_disagreement_frames: int   # measured phase further than this from the anchor is not chased: authored fallback


@dataclass(frozen=True)
class EntryGrid:
    """Authorised entry points: first + n * step for n in [0, count). In TICKS for a beat-synchronised layer, in cue-timeline FRAMES
    for a pulse-following layer. A start that is already late may only use an entry that is still in the future."""
    first: int
    step: int
    count: int

    def entries(self):
        return (self.first + n * self.step for n in range(self.count))


@dataclass(frozen=True)
class LayerTiming:
    layer_id: str
    importance: Importance
    fallback: Fallback
    opening: Opening = Opening()
    start_tick: int = 0            # the musical position at which the layer's source offset 0 sounds
    intro_ticks: int = 0           # the intro's length in beats*960 (0 = no intro)
    loop_ticks: int = TICKS_PER_BEAT   # the loop region's length (a one-shot: its whole length)
    source_mbpm: int = 120_000     # the tempo the source material was prepared at
    anchor: ProvisionalAnchor | None = None
    entries: EntryGrid | None = None
    group: str | None = None       # layers of one group are resolved from one map and keep their authored tick deltas
    adapted_peak: float | None = None   # declared linear peak bound of the transformed layer (None: headroom is unverified, refused)
    allow_return: bool = False     # a layer in fallback may rejoin the clock when the authored contract allows (spec 7.5.6)


@dataclass(frozen=True)
class TimingSpec:
    song_id: str
    passage_key: str
    layers: tuple

    def __post_init__(self):
        if isinstance(self.layers, list):
            object.__setattr__(self, 'layers', tuple(self.layers))

    def for_layer(self, layer_id):
        return next((l for l in self.layers if l.layer_id == layer_id), None)

    # ---- validation (called by plan.validate_plan; returns every violation) ----------------------------------------------------
    def validate(self, plan) -> list:
        try:
            return self._validate(plan)
        except Exception as e:
            return [Violation('MALFORMED', 'plan.timing', f'unexpected structure ({type(e).__name__})')]

    def _validate(self, plan) -> list:
        out: list = []
        if not (isinstance(self.song_id, str) and ID_PATTERN.fullmatch(self.song_id)) or not (isinstance(self.passage_key, str) and self.passage_key):
            out.append(Violation('TIMING_CONTEXT', 'plan.timing', 'a timing spec names its song and passage'))
        seen = set()
        for i, lt in enumerate(self.layers):
            p = f'plan.timing.layers[{i}]'
            if not isinstance(lt, LayerTiming):
                out.append(Violation('MALFORMED', p, 'not a layer timing'))
                continue
            if lt.layer_id in seen:
                out.append(Violation('DUPLICATE_ID', p, f'layer {lt.layer_id!r} has two timing contracts'))
            seen.add(lt.layer_id)
            spec = next((s for s in plan.layers if s.layer_id == lt.layer_id), None)
            if spec is None:
                out.append(Violation('UNKNOWN_LAYER', p, f'{lt.layer_id!r} is not a scheduled layer'))
                continue
            if spec.timing is P.Timing.FREE_RUNNING:
                out.append(Violation('TIMING_CLASS_MISMATCH', p, 'a free-running layer has no timing contract: it never uses the musical clock'))
                continue
            out += self._layer(plan, spec, lt, p)
        anchors = {lt.anchor.position_tick for lt in self.layers if isinstance(lt, LayerTiming) and isinstance(lt.anchor, ProvisionalAnchor)}
        if len(anchors) > 1:
            out.append(Violation('ANCHOR_POSITIONS_DIFFER', 'plan.timing', 'one cue has one shared musical clock: every provisional anchor declares the same position'))
        for s in plan.layers:
            if s.timing is not P.Timing.FREE_RUNNING and s.layer_id not in seen:
                out.append(Violation('TIMING_MISSING', 'plan.timing', f'adaptive layer {s.layer_id!r} has no authored timing contract and fallback'))
        return out

    @staticmethod
    def _layer(plan, spec, lt, p) -> list:
        out: list = []
        cls = spec.timing
        bad = lambda code, msg: out.append(Violation(code, p, msg))
        nn = lambda v, hi=P.MAX_FRAMES: P._is_int(v) and 0 <= v <= hi
        if not isinstance(lt.importance, Importance):
            bad('MALFORMED', 'importance is essential or optional')
        elif (lt.importance is Importance.ESSENTIAL) != (spec.required is True):
            bad('IMPORTANCE_MISMATCH', 'the layer is required exactly when its timing contract is essential')
        fb = lt.fallback
        if not isinstance(fb, Fallback) or not isinstance(fb.kind, FallbackKind) or not all(isinstance(c, Situation) for c in fb.covers):
            bad('FALLBACK_MALFORMED', 'a fallback names its kind and the situations it covers')
            return out
        if not nn(fb.hold_frames):
            bad('FALLBACK_MALFORMED', 'hold must be a non-negative integer number of frames')
        if fb.kind is FallbackKind.AUTHORED_RATE and isinstance(spec.playback, (P.Loop, P.IntroLoopOutro)) and isinstance(spec.playback.repeat, P.UntilStop) \
                and not fb.sustained:
            bad('INDEFINITE_FALLBACK_UNAPPROVED', 'an indefinite adaptive layer must not continue for ever at an incorrect fixed rate through a generic fallback: '
                'the author must explicitly approve a sustained authored rate, or choose OMIT')
        if fb.sustained and fb.kind is not FallbackKind.AUTHORED_RATE:
            bad('FALLBACK_CONTRADICTORY', 'only an authored-rate fallback can be sustained')
        if lt.allow_return and fb.kind is not FallbackKind.AUTHORED_RATE and cls is not P.Timing.BEAT_SYNCHRONISED:
            bad('RETURN_UNSUPPORTED', 'a gradual return needs an authored-rate fallback to return from: an unsupported return strategy is refused, never ignored')
        if lt.allow_return and cls is P.Timing.BEAT_SYNCHRONISED:
            bad('BEAT_RETURN_UNSUPPORTED', 'a started beat-synchronised layer is never re-aligned in V5T: it re-enters only before it starts, at an authored entry')
        if not fb.covers <= APPLICABLE[cls]:
            bad('FALLBACK_NOT_APPLICABLE', 'the fallback covers a situation that cannot concern this class')
        if fb.kind is FallbackKind.NONE and fb.covers:
            bad('FALLBACK_CONTRADICTORY', 'no strategy cannot cover a situation')
        if fb.kind is not FallbackKind.NONE and not fb.covers:
            bad('FALLBACK_CONTRADICTORY', 'a strategy that covers nothing is no strategy: say NONE')
        if lt.importance is Importance.OPTIONAL and (fb.kind is FallbackKind.NONE or fb.covers != APPLICABLE[cls]):
            bad('OPTIONAL_FALLBACK_INCOMPLETE', 'an optional layer must have an authored strategy for every situation (no unapproved muting)')
        if not isinstance(lt.opening, Opening) or not nn(lt.opening.wait_frames) or not isinstance(lt.opening.prior_allowed, bool):
            bad('OPENING_MALFORMED', 'an opening names whether a prior may serve and how long to wait')
        elif fb.kind is FallbackKind.AUTHORED_RATE and spec.offset_frames < lt.opening.wait_frames:
            bad('FALLBACK_BEFORE_WAIT_END', 'the authored-rate fallback starts at the authored offset, which must not precede the end of the wait')
        if not (nn(lt.start_tick, MAX_TICKS) and nn(lt.intro_ticks, MAX_TICKS) and nn(lt.loop_ticks, MAX_TICKS) and lt.loop_ticks > 0):
            bad('TICKS_MALFORMED', 'musical positions are non-negative integer ticks and the loop is non-empty')
        pb = spec.playback
        has_intro = isinstance(pb, P.IntroLoopOutro) and pb.intro is not None
        if (lt.intro_ticks > 0) != has_intro:
            bad('INTRO_MISMATCH', 'the authored intro length is positive exactly when the playback has an intro')
        if isinstance(pb, (P.Loop, P.IntroLoopOutro)) and isinstance(pb.repeat, P.ForFrames):
            bad('ADAPTIVE_FOR_FRAMES', 'a duration in sample frames has no musical meaning: use a count or until-stop for an adaptive loop')
        if not (P._is_int(lt.source_mbpm) and TEMPO_BOUNDS[0] <= lt.source_mbpm <= TEMPO_BOUNDS[1]):
            bad('TEMPO_MALFORMED', 'the source tempo is an integer in milli-beats per minute within the representable range')
        if isinstance(pb, (P.OneShot, P.Loop, P.IntroLoopOutro)) and P._is_int(lt.source_mbpm) and lt.source_mbpm > 0 and not out:
            src = lambda ticks: ticks * plan.rate * 60_000 // (lt.source_mbpm * TICKS_PER_BEAT)
            main = pb.region if isinstance(pb, (P.OneShot, P.Loop)) else pb.loop
            if abs(main.length - src(lt.loop_ticks)) > 1:
                bad('TICKS_REGION_MISMATCH', f'the authored loop of {lt.loop_ticks} ticks at the source tempo is {src(lt.loop_ticks)} frames, the region is {main.length}')
            if has_intro and abs(pb.intro.length - src(lt.intro_ticks)) > 1:
                bad('TICKS_REGION_MISMATCH', 'the authored intro length does not match its region at the source tempo')
        if lt.anchor is not None:
            a = lt.anchor
            if cls is not P.Timing.BEAT_SYNCHRONISED:
                bad('ANCHOR_NOT_APPLICABLE', 'only a beat-synchronised layer may author a provisional GO anchor')
            elif not (isinstance(a, ProvisionalAnchor) and nn(a.position_tick, MAX_TICKS) and nn(a.expire_frames) and a.expire_frames > 0
                      and nn(a.max_disagreement_frames)):
                bad('ANCHOR_MALFORMED', 'an anchor declares a position, a positive expiry and a disagreement bound')
        if lt.entries is not None:
            g = lt.entries
            if not (isinstance(g, EntryGrid) and nn(g.first, MAX_TICKS) and P._is_int(g.step) and 0 < g.step <= MAX_TICKS
                    and P._is_int(g.count) and 1 <= g.count <= MAX_ENTRIES):
                bad('ENTRIES_MALFORMED', 'an entry grid has a first entry, a positive step and a bounded count')
        if lt.group is not None and not (isinstance(lt.group, str) and ID_PATTERN.fullmatch(lt.group)):
            bad('GROUP_MALFORMED', 'a coupling group is named by a valid identifier')
        if lt.adapted_peak is not None and not (P._num(lt.adapted_peak) and lt.adapted_peak >= 0):
            bad('BAD_PEAK', 'a declared adapted peak is a finite non-negative linear value')
        if not isinstance(lt.allow_return, bool):
            bad('MALFORMED', 'allow_return is a boolean')
        if lt.adapted_peak is None:
            bad('ADAPTED_PEAK_UNDECLARED', 'the peak of a transformed layer is not known from the stem alone: declare a bound or the layer is refused')
        return out

    # ---- worst-case windows (admission, with an explicit policy) ----------------------------------------------------------------
    def worst_frames(self, plan, lt: LayerTiming, policy) -> dict:
        """The conservative extent of an adaptive layer under the policy's slowest tempo: the longest boundary interval, the latest start
        and the latest end, always compared with the original (ratio 1) timeline so a fallback is covered too."""
        spec = plan.layer(lt.layer_id)
        slow = max(policy.min_mbpm, TEMPO_BOUNDS[0])
        fr = lambda ticks: -(-ticks * plan.rate * 60_000 // (slow * TICKS_PER_BEAT))      # ceiling, at the slowest tempo
        intro, plen, repeat, outro, looping = P.parts(spec)
        wait = max(fr(lt.intro_ticks), fr(lt.loop_ticks), intro, plen) if looping else 0
        g = lt.entries
        last_g = None if g is None else g.first + (g.count - 1) * g.step
        last_entry = max(lt.start_tick, last_g or 0)
        if g is not None and spec.timing is P.Timing.PULSE_FOLLOWING:
            latest = max(spec.offset_frames, lt.opening.wait_frames, last_g)
        else:
            latest = max(spec.offset_frames, lt.opening.wait_frames) + (fr(last_entry) if spec.timing is P.Timing.BEAT_SYNCHRONISED else 0)
        body = None
        if not isinstance(repeat, P.UntilStop):
            n = repeat.n if isinstance(repeat, P.Times) else 1
            body = max(fr(lt.intro_ticks + lt.loop_ticks * n), P.body_end(spec))
        tail = outro.length if outro else spec.fade_frames
        if spec.timing is P.Timing.BEAT_SYNCHRONISED:
            # The start of a beat-synchronised layer is wherever the SHARED MAP places an authorised entry: the map's anchor, tempo and every
            # later phase correction are evidence-dependent, and a pending start follows the map until it sounds. No safe bound on WHEN it
            # sounds can be established from the authored data, so the conservative window assumption is that it may overlap anything on its
            # bus from the first frame to the end of the cue; a combination that does not fit under that assumption is refused.
            return {'release_wait': wait + P.release_length(spec) + max(0, policy.max_phase_error_frames), 'earliest': 0, 'latest_start': None,
                    'latest_end': None}
        return {'release_wait': wait + P.release_length(spec), 'earliest': spec.offset_frames, 'latest_start': latest,
                'latest_end': None if body is None else latest + body + tail}

    def windows(self, plan, policy) -> dict:
        """The conservative sounding window of every adaptive layer, `(earliest, latest end, amplitude)`: every executed start and end of the
        layer, under ANY admitted evidence, lies inside it. A beat-synchronised layer's start follows the shared map, which no authored datum
        bounds, so its window is open-ended. The amplitude is the larger of the stem's measured peak and the declared adapted peak."""
        out = {}
        for lt in self.layers:
            w = self.worst_frames(plan, lt, policy)
            orig = plan.asset(plan.domain_layer(lt.layer_id).asset_id).peak or 0.0
            out[lt.layer_id] = (w['earliest'], math.inf if w['latest_end'] is None else w['latest_end'],
                                max(lt.adapted_peak or 0.0, orig) * plan.effective_gain(lt.layer_id))
        return out

    def admission_violations(self, plan, policy) -> list:
        """Policy-dependent validation: the release bound and the combined headroom with every adaptive layer at its conservative extent."""
        out: list = []
        for lt in self.layers:
            w = self.worst_frames(plan, lt, policy)
            if w['release_wait'] > plan.release_bound_frames:
                out.append(Violation('RELEASE_BOUND_EXCEEDED', f'plan.timing[{lt.layer_id}]',
                                     f"worst-case release {w['release_wait']} frames at the slowest admitted tempo exceeds the cue bound {plan.release_bound_frames}"))
        if out:
            return out
        windows = self.windows(plan, policy)
        for bus, level in P.headroom_db(plan, windows).items():
            if level > plan.bus_ceiling_dbfs + 1e-9:
                out.append(Violation('TIMING_HEADROOM_EXCEEDED', f'plan.bus.{bus}',
                                     f'worst-case combined peak {level:.2f} dBFS with adaptive layers at their extremes exceeds the {plan.bus_ceiling_dbfs:g} dB ceiling; no limiter is applied'))
        return out
