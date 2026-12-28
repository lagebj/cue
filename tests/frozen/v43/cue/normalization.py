"""Opt-in, attenuation-only loudness normalisation: policy, gain calculation and per-setlist gain plan (ADR 0022).

This module is PURE (no I/O, no subprocess, no clock). It keeps three things apart on purpose:

* a `Measurement` (cue.loudness): what an asset's content measures, independent of any policy;
* a `NormalizationPolicy`: the operator's target loudness and true-peak ceiling (and the explicit bypass list);
* a `GainDecision`: the result of applying a policy to a measurement (using the true peak's conservative upper
  bound, never the bare printed value). Changing the policy therefore re-derives
  decisions from stored measurements and never re-decodes audio.

The rule (spec 7.3), with no additional authored gain:

    gain_db = min(0, target_lufs - measured_lufs, true_peak_ceiling_dbtp - measured_true_peak_dbtp)

It is never positive: quiet material is left at unity, never amplified. Rounding is toward more attenuation, so
rounding can never push the result above the ceiling. One gain applies to both channels (SP-22).
"""
import hashlib
import json
import math
from dataclasses import dataclass
from enum import Enum

# Exploratory operating values (owner decision, ADR 0022): pending listening qualification, not a standard.
DEFAULT_TARGET_LUFS = -18.0
DEFAULT_CEILING_DBTP = -2.0
TARGET_RANGE = (-50.0, 0.0)       # LUFS; a positive target is meaningless for an attenuation-only policy
CEILING_RANGE = (-20.0, 0.0)      # dBTP; a positive ceiling would permit clipping
MEASURED_LUFS_RANGE = (-70.0, 30.0)   # strictly above the -70 LUFS absolute gate; ISP-heavy material can exceed 0
MEASURED_TP_RANGE = (-200.0, 30.0)
MAX_GAIN_DB = -60.0               # a decision more negative than this is refused rather than applied
MAX_BYPASS = 256
GAIN_STEP = 0.01                  # dB resolution of an applied gain


# Measurement uncertainty (I11, ADR 0035). The analyser prints true peak at 0.1 dB resolution, so a printed value can
# stand for a real peak up to 0.05 dB higher. A further 0.05 dB covers the largest divergence from the reference
# library seen on the generated fixtures (0.03 dB). The true peak is therefore used as an UPPER BOUND, raw + 0.1 dB,
# whenever a ceiling decision is made. No such bound is applied to loudness: the target is an operating value, not a
# safety limit. These are the demonstrated limits of the evidence, not a guarantee of exactness beyond it.
TRUE_PEAK_RESOLUTION_DB = 0.1
TRUE_PEAK_ALLOWANCE_DB = 0.05
TRUE_PEAK_UNCERTAINTY_DB = TRUE_PEAK_RESOLUTION_DB / 2 + TRUE_PEAK_ALLOWANCE_DB     # 0.10 dB


def is_number(v) -> bool:
    """A finite real number that is not a boolean. NaN, infinities and integers too large for a float are rejected
    everywhere (never an exception)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    try:
        return math.isfinite(v)
    except OverflowError:
        return False


@dataclass(frozen=True)
class NormalizationPolicy:
    """Disabled by default: omitted configuration means unity playback (ADR 0003 default is preserved)."""
    enabled: bool = False
    target_lufs: float = DEFAULT_TARGET_LUFS
    true_peak_ceiling_dbtp: float = DEFAULT_CEILING_DBTP
    bypass: tuple[str, ...] = ()      # filenames deliberately left at unity; their ceiling is NOT verified

    def problems(self) -> list[str]:
        out = []
        if not isinstance(self.enabled, bool):
            out.append('"normalization.enabled" must be true or false')
        if not is_number(self.target_lufs) or not TARGET_RANGE[0] <= self.target_lufs <= TARGET_RANGE[1]:
            out.append(f'"normalization.target_lufs" must be a finite number from {TARGET_RANGE[0]:g} to '
                       f'{TARGET_RANGE[1]:g} LUFS')
        if (not is_number(self.true_peak_ceiling_dbtp)
                or not CEILING_RANGE[0] <= self.true_peak_ceiling_dbtp <= CEILING_RANGE[1]):
            out.append(f'"normalization.true_peak_ceiling_dbtp" must be a finite number from {CEILING_RANGE[0]:g} '
                       f'to {CEILING_RANGE[1]:g} dBTP')
        b = self.bypass
        if not isinstance(b, tuple) or len(b) > MAX_BYPASS:
            out.append(f'"normalization.bypass" must be a list of at most {MAX_BYPASS} filenames')
        else:
            # every entry is type-checked BEFORE anything hashes, compares or sorts it (a list or dict is unhashable)
            bad = [n for n in b if not isinstance(n, str) or not n or n != n.strip() or '/' in n or '\\' in n
                   or '\x00' in n or len(n) > 255 or n in ('.', '..')]
            if bad:
                out.append('"normalization.bypass" entries must be plain filenames (no path, no surrounding spaces)')
            elif len(set(b)) != len(b):
                out.append('"normalization.bypass" must not repeat a filename')
        return out

    @property
    def revision(self) -> str:
        """Identity of everything that can change a decision. A disabled policy has the constant revision "off",
        so toggling unrelated values while disabled changes nothing."""
        if self.enabled is not True:
            return 'off'
        blob = json.dumps(['cue-normalization-v1', round(float(self.target_lufs), 4),
                           round(float(self.true_peak_ceiling_dbtp), 4), sorted(self.bypass)],
                          separators=(',', ':'), ensure_ascii=True)
        return 'n1-' + hashlib.sha256(blob.encode('ascii')).hexdigest()[:12]


class GainState(str, Enum):
    DISABLED = 'disabled'          # policy off: unity, nothing measured or claimed
    APPLIED = 'applied'            # measured; a negative gain applies
    UNITY = 'unity'                # measured and already within both limits: 0 dB
    BYPASSED = 'bypassed'          # explicitly left at unity; the ceiling is NOT verified
    UNMEASURABLE = 'unmeasurable'  # silent, near-silent or too short: no verified result exists
    MISSING = 'missing'            # no valid measurement yet (waiting for analysis)
    FAILED = 'failed'              # the measurement failed, timed out or the input is invalid or unsupported


PLAYABLE = frozenset((GainState.DISABLED, GainState.APPLIED, GainState.UNITY, GainState.BYPASSED))


def compute_gain(measured_lufs: float, measured_tp_dbtp: float, policy: NormalizationPolicy,
                 tp_margin_db: float = 0.0) -> float:
    """The effective gain in dB (zero or negative) for finite, valid measurements. `tp_margin_db` is added to the
    measured true peak before the ceiling is applied (the measurement uncertainty, see TRUE_PEAK_UNCERTAINTY_DB);
    the bare rule is the default. Raises ValueError for anything else; there is no code path that returns a
    positive value."""
    if not is_number(tp_margin_db) or not 0.0 <= tp_margin_db <= 1.0:
        raise ValueError('the true-peak margin must be between 0 and 1 dB')
    if not is_number(measured_lufs) or not MEASURED_LUFS_RANGE[0] < measured_lufs <= MEASURED_LUFS_RANGE[1]:
        raise ValueError('measured loudness is not a valid finite value')
    if not is_number(measured_tp_dbtp) or not MEASURED_TP_RANGE[0] <= measured_tp_dbtp <= MEASURED_TP_RANGE[1]:
        raise ValueError('measured true peak is not a valid finite value')
    problems = policy.problems()
    if problems:
        raise ValueError(problems[0])
    raw = min(0.0, policy.target_lufs - measured_lufs,
              policy.true_peak_ceiling_dbtp - (measured_tp_dbtp + tp_margin_db))
    # toward more attenuation, on a 0.01 dB grid; the inner round absorbs binary floating-point noise
    stepped = math.floor(round(raw / GAIN_STEP, 6)) * GAIN_STEP
    gain = min(0.0, round(stepped, 2)) + 0.0     # + 0.0 normalises -0.0
    if gain < MAX_GAIN_DB:
        raise ValueError(f'required attenuation {gain:.2f} dB exceeds the {-MAX_GAIN_DB:g} dB limit')
    return gain


@dataclass(frozen=True)
class GainDecision:
    filename: str
    state: GainState
    gain_db: float = 0.0
    policy_revision: str = 'off'
    reason: str | None = None            # stable short code or text; never a path
    digest: str | None = None            # content identity of the measured asset
    lufs: float | None = None
    true_peak_dbtp: float | None = None
    method: str | None = None            # analysis revision
    tool: str | None = None              # analysis implementation and version
    true_peak_bound_dbtp: float | None = None   # conservative upper bound used for the ceiling decision (raw + margin)
    note: str | None = None              # bounded operational note (for example "measurement not persisted")

    @property
    def playable(self) -> bool:
        return self.state in PLAYABLE

    @property
    def ceiling_verified(self) -> bool:
        """True only when a valid measurement stands behind the decision. Bypass and disabled never claim it."""
        return self.state in (GainState.APPLIED, GainState.UNITY)

    def __post_init__(self):
        if not isinstance(self.state, GainState) or not is_number(self.gain_db) or self.gain_db > 0:
            raise ValueError('a gain decision is never positive')
        if self.state is not GainState.APPLIED and self.gain_db != 0:
            raise ValueError('only an applied decision carries attenuation')


def decide(filename: str, measurement, policy: NormalizationPolicy) -> GainDecision:
    """Apply `policy` to the measurement of one asset (None: not measured yet). Never raises for a bad
    measurement: an unusable one yields a refusing decision, never unity and never a number."""
    rev = policy.revision
    if not policy.enabled:
        return GainDecision(filename, GainState.DISABLED, 0.0, rev)
    if filename in policy.bypass:
        return GainDecision(filename, GainState.BYPASSED, 0.0, rev, reason='bypassed by configuration')
    if measurement is None:
        return GainDecision(filename, GainState.MISSING, 0.0, rev, reason='not analysed yet')
    common = dict(policy_revision=rev, digest=measurement.digest, method=measurement.method, tool=measurement.tool)
    kind = measurement.kind.value
    if kind == 'unmeasurable':
        return GainDecision(filename, GainState.UNMEASURABLE, 0.0, reason=measurement.reason or 'unmeasurable', **common)
    if kind != 'valid':
        return GainDecision(filename, GainState.FAILED, 0.0, reason=f'{kind}: {measurement.reason or "no result"}',
                            **common)
    try:
        gain = compute_gain(measurement.lufs, measurement.true_peak_dbtp, policy, TRUE_PEAK_UNCERTAINTY_DB)
    except ValueError as e:
        return GainDecision(filename, GainState.FAILED, 0.0, reason=f'invalid measurement: {e}', **common)
    state = GainState.APPLIED if gain < 0 else GainState.UNITY
    return GainDecision(filename, state, gain, lufs=measurement.lufs, true_peak_dbtp=measurement.true_peak_dbtp,
                        true_peak_bound_dbtp=round(measurement.true_peak_dbtp + TRUE_PEAK_UNCERTAINTY_DB, 2), **common)


@dataclass(frozen=True)
class GainPlan:
    """The gains pinned to one setlist under one policy revision. Immutable: playback reads it, never edits it."""
    setlist_id: str | None
    policy_revision: str
    decisions: tuple[GainDecision, ...]

    @property
    def complete(self) -> bool:
        """No asset is still waiting for analysis (a refusing outcome is complete: it was analysed)."""
        return all(d.state is not GainState.MISSING for d in self.decisions)

    @property
    def satisfied(self) -> bool:
        """Every asset may play under the policy that produced this plan."""
        return all(d.playable for d in self.decisions)

    def for_file(self, filename: str) -> GainDecision | None:
        for d in self.decisions:
            if d.filename == filename:
                return d
        return None

    def blocked(self) -> tuple[GainDecision, ...]:
        return tuple(d for d in self.decisions if not d.playable)

    def refusal(self) -> str:
        """Short operator text naming the first few assets that keep the setlist from satisfying the policy."""
        bad = self.blocked()
        shown = '; '.join(f'{d.filename}: {d.state.value}' + (f' ({d.reason})' if d.reason else '') for d in bad[:3])
        return shown + (f'; and {len(bad) - 3} more' if len(bad) > 3 else '')


@dataclass(frozen=True)
class Asset:
    """One file to plan: its name in the setlist, the cached or staged copy, and the content digest that is the
    asset's identity (the SHA-256 the cache manifest already records)."""
    filename: str
    path: str
    digest: str
    verified: bool = False     # True only when THIS lifecycle has just hashed these exact bytes against `digest`
    signature: tuple | None = None   # stat signature taken right after that hashing (None: not verified)


def plan_disabled(setlist_id: str | None, filenames) -> GainPlan:
    return GainPlan(setlist_id, 'off', tuple(GainDecision(n, GainState.DISABLED) for n in filenames))
