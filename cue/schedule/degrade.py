"""The deterministic per-layer failure decision table (spec 7.5.12) and opening satisfaction (spec 7.5.5), as pure functions.

Nothing here has state or side effects. `situation_of` classifies the evidence a layer sees; `TABLE` is the whole of spec 7.5.12 as data,
one row per situation and class; `resolve` combines the table with the layer's immutable authored fallback and importance. A free-running
layer never appears here: it is never adapted, suppressed or influenced by timing evidence (its decision is always PLAY).

A fallback is a decision of the contract, not a failure. Only `FAIL_CUE` is a failure: an ESSENTIAL layer whose requirement cannot be
met and that has no authored strategy for the situation. No decision invents muting, a substitution, a gain change or an
indefinite hold: HOLD is bounded by the authored `hold_frames`.
"""
from enum import Enum

from . import plan as P
from .clock import Signal, TimingState
from .timing_plan import FallbackKind, Situation


class Action(str, Enum):
    PLAY = 'play'                      # free-running: untouched
    OPEN = 'open'                      # the opening rule of its class decides (satisfied -> follow, else fallback / not ready)
    ADAPT = 'adapt'                    # follow the clock (tempo only for a pulse-following layer)
    LIVE_LEADS = 'live_leads'          # live evidence leads within the bounds; the approved profile is never rewritten
    HOLD = 'hold'                      # bounded hold of the last estimate, then the authored fallback
    FALLBACK = 'fallback'              # the authored fallback applies now
    ENTER = 'enter'                    # re-enter only at the next authored entry point that is still in the future
    RETURN = 'return'                  # gradual return, only where the authored contract allows it


P_, B_ = P.Timing.PULSE_FOLLOWING, P.Timing.BEAT_SYNCHRONISED
S = Situation

# Spec 7.5.12, row by row. The free-running column is not data: it is PLAY in every row (see `resolve`).
TABLE = {
    (S.MISSING_AT_START, P_): Action.OPEN, (S.MISSING_AT_START, B_): Action.OPEN,
    (S.TEMPO_WITHOUT_PHASE, P_): Action.ADAPT, (S.TEMPO_WITHOUT_PHASE, B_): Action.FALLBACK,
    (S.LATE_PHASE, P_): Action.ADAPT, (S.LATE_PHASE, B_): Action.ENTER,
    (S.STALE, P_): Action.HOLD, (S.STALE, B_): Action.FALLBACK,
    (S.PROFILE_DISAGREEMENT, P_): Action.LIVE_LEADS, (S.PROFILE_DISAGREEMENT, B_): Action.LIVE_LEADS,
    (S.AMBIGUITY, P_): Action.HOLD, (S.AMBIGUITY, B_): Action.HOLD,
    (S.UNRELIABLE_REFERENCE, P_): Action.FALLBACK, (S.UNRELIABLE_REFERENCE, B_): Action.FALLBACK,
    (S.RESOURCE_EXHAUSTION, P_): Action.FALLBACK, (S.RESOURCE_EXHAUSTION, B_): Action.FALLBACK,
    (S.REFERENCE_LOST, P_): Action.FALLBACK, (S.REFERENCE_LOST, B_): Action.FALLBACK,
    (S.REACQUIRED, P_): Action.RETURN, (S.REACQUIRED, B_): Action.ENTER,
}


class Outcome(str, Enum):
    PLAY = 'play'
    FOLLOW = 'follow'
    HOLD = 'hold'
    AUTHORED_RATE = 'authored_rate'
    OMIT = 'omit'
    ENTER = 'enter'
    RETURN = 'return'
    OPEN = 'open'
    FAIL_CUE = 'fail_cue'


def situation_of(view, cls, *, resource_degraded: bool = False, anchor_ok: bool = True, anchor_violated: bool = False) -> Situation | None:
    """The dominating situation a layer of class `cls` sees, or None when nothing is wrong. Severity order: resource, loss, unreliable
    reference, ambiguity, stale, disagreement with the profile, unusable phase, return. `anchor_ok` is False when this layer's
    provisional anchor expired or disagrees beyond its authored bound; `anchor_violated` is True when this layer relied on the anchor and the
    disagreement seen while it was provisional exceeded ITS bound (the shared clock having become measured does not erase that)."""
    if resource_degraded or view.suspended:
        return S.RESOURCE_EXHAUSTION
    if view.state is TimingState.REFERENCE_LOST:
        return S.REFERENCE_LOST
    # A beat-synchronised layer's PHASE requirement is a prerequisite of every outcome that has it follow, lead, enter or return: when the
    # phase is not usable (historical, unreliable, untrusted, an exceeded per-layer anchor bound...) no favourable situation may stand in
    # for it. The rows of the table are unchanged; only which row applies to the composition is decided here.
    phase_missing = cls is B_ and not phase_usable(view, anchor_ok, anchor_violated)
    if view.state in (TimingState.LOW_CONFIDENCE, TimingState.RECOVERING, TimingState.TRACKING, TimingState.USING_PRIOR, TimingState.ACQUIRING):
        if view.degraded:
            if view.reason in ('unreliable', 'low_confidence'):
                return S.UNRELIABLE_REFERENCE
            return S.AMBIGUITY                      # silence, a pause, a fill, half-time or double-time: temporary, bounded
        if view.live_ever and not view.fresh and view.state in (TimingState.LOW_CONFIDENCE, TimingState.TRACKING):
            return S.STALE
        if view.state is TimingState.RECOVERING:
            return S.TEMPO_WITHOUT_PHASE if phase_missing else S.REACQUIRED     # re-entry is only ever on usable phase
    if view.profile_disagreement and view.tempo_source == 'live' and not phase_missing:
        return S.PROFILE_DISAGREEMENT               # live leads only while the layer's other prerequisites hold
    if phase_missing:
        return S.TEMPO_WITHOUT_PHASE
    return None


def tempo_source_ok(view, prior_allowed: bool) -> bool:
    """An eligible tempo source: a reliable, fresh live estimate, or (only where the opening authorises it) the installed eligible
    prior. A prior is never a measurement and never supplies phase."""
    if view.tempo_mbpm is None:
        return False
    live = (view.tempo_source == 'live' and view.fresh and not view.degraded and view.state is TimingState.TRACKING)
    prior = prior_allowed and view.prior_active and view.tempo_source == 'prior'
    return bool(live or prior)


def phase_usable(view, anchor_ok: bool, anchor_violated: bool = False) -> bool:
    """Beat phase a beat-synchronised layer may use: measured and trusted (never disagreeing beyond the clock bound), or an authored
    provisional anchor that is still valid. The capture/playback relationship must be trusted for any phase-dependent operation."""
    if not view.phase_trusted or view.map is None:
        return False
    if view.phase == 'measured':
        return not view.phase_disagreement and not anchor_violated
    return view.phase == 'provisional' and view.anchor_declared and anchor_ok


def resolve(lt, cls, situation, *, held_frames: int = 0, anchor: bool = False) -> Outcome:
    """The outcome for ONE layer, from the table, its class, its immutable authored fallback and its importance. Pure.
    `held_frames` is how long the layer has already been holding for this situation."""
    if cls is P.Timing.FREE_RUNNING or situation is None:
        return Outcome.PLAY if cls is P.Timing.FREE_RUNNING else Outcome.FOLLOW
    action = TABLE[(situation, cls)]
    fb = lt.fallback
    if action is Action.OPEN:
        return Outcome.OPEN
    if action in (Action.ADAPT, Action.LIVE_LEADS):
        return Outcome.FOLLOW
    if action is Action.ENTER:
        return Outcome.ENTER
    if action is Action.RETURN:
        return Outcome.RETURN if lt.allow_return else Outcome.FOLLOW
    if action is Action.HOLD and held_frames <= fb.hold_frames and fb.hold_frames > 0:
        return Outcome.HOLD
    return _fallback(lt, situation)


def _fallback(lt, situation) -> Outcome:
    fb = lt.fallback
    if fb.kind is FallbackKind.NONE or situation not in fb.covers:
        return Outcome.FAIL_CUE      # an optional layer is validated to cover every situation, so only an essential layer reaches this
    return Outcome.AUTHORED_RATE if fb.kind is FallbackKind.AUTHORED_RATE else Outcome.OMIT
