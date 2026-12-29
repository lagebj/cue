"""The authored, validated scheduler INPUT for one prepared composite cue (ADR 0019, spec 6.4).

A `CuePlan` composes the existing domain `Cue` (identity, bus names, extents, termination) with the scheduling detail the
domain model deliberately does not carry: per-layer offset, playback shape, authored gain and release, plus the prepared
format of each referenced asset. It is not a second model of cues or layers: layer identity, asset identity, logical bus and
finite/indefinite extent are read from the domain `Layer` and must agree with this plan.

Every time value is an integer number of sample frames at `plan.rate`. Milliseconds exist only at the explicit conversion
boundary `ms_to_frames`, which refuses an inexact conversion. Bool, float and non-finite values are refused as frames.
"""
import math
from dataclasses import dataclass
from enum import Enum

from cue.domain.model import Asset, ContentDigest, Cue, DomainError, Extent, Layer, Library, Termination, Violation
from cue.normalization import CEILING_RANGE, DEFAULT_CEILING_DBTP, MAX_GAIN_DB

LOGICAL_BUSES = ('A', 'B')           # A = samples, B = atmosphere (ADR 0019); the names the domain model already uses
BUS_NAMES = {'A': 'samples', 'B': 'atmosphere'}
RATES = (8000, 192000)               # accepted range of a plan's sample rate (a device profile narrows it)
MAX_FRAMES = 1 << 40                 # any frame value above this is refused as overflow (about 6.3 years at 48 kHz)
MAX_LAYERS = 64                      # bounded work and memory per cue instance
MAX_RELEASE_SECONDS = 10             # spec 6.4 proposed maximum release; a provisional validation bound, not a qualified value
ABORT_BOUND_MS = 500                 # provisional bound within which a hard abort must be acknowledged


class Timing(str, Enum):
    """ADR 0041 layer timing behaviour classes. V5 implements FREE_RUNNING only; the others are refused, never degraded."""
    FREE_RUNNING = 'free_running'
    PULSE_FOLLOWING = 'pulse_following'
    BEAT_SYNCHRONISED = 'beat_synchronised'


class StopAt(str, Enum):
    """Authored, never defaulted: where a layer's release begins after STOP."""
    IMMEDIATE = 'immediate'          # at the STOP frame, from wherever the layer is
    NEXT_BOUNDARY = 'next_boundary'  # at the first intro end or loop seam at or after the STOP frame (equal frame counts)


@dataclass(frozen=True)
class Region:
    """Half-open source range [start, end) in frames of the prepared asset."""
    start: int
    end: int

    @property
    def length(self) -> int:
        return self.end - self.start


@dataclass(frozen=True)
class Times:
    """The loop region is played exactly `n` times in total (n >= 2; one play is a one-shot)."""
    n: int


@dataclass(frozen=True)
class ForFrames:
    """The loop phase lasts exactly `n` output frames, cycling the region; the last cycle may be cut at frame n
    (n must exceed the region length, otherwise nothing loops)."""
    n: int


@dataclass(frozen=True)
class UntilStop:
    """Indefinite: the layer sounds until deliberate termination. Never expanded into a timeline."""


@dataclass(frozen=True)
class OneShot:
    region: Region


@dataclass(frozen=True)
class Loop:
    region: Region
    repeat: object                    # Times | ForFrames | UntilStop


@dataclass(frozen=True)
class IntroLoopOutro:
    """Optional intro played once, a loop region repeated per `repeat`, then (only on release) an optional outro region.
    A finite repeat ends naturally after the last loop cycle WITHOUT the outro; the outro is the authored release."""
    loop: Region
    repeat: object
    intro: Region | None = None
    outro: Region | None = None


@dataclass(frozen=True)
class LayerSpec:
    layer_id: str
    offset_frames: int
    playback: object                  # OneShot | Loop | IntroLoopOutro
    stop_at: StopAt
    fade_frames: int = 0              # release by fade when there is no outro; must be 0 with an outro
    gain_db: float = 0.0              # authored layer balance, attenuation-only (ADR 0041, O6)
    timing: Timing = Timing.FREE_RUNNING
    required: bool = True


@dataclass(frozen=True)
class PreparedAsset:
    """What the scheduler needs to know of an immutable approved asset. `pinned_gain_db` is the build's pinned
    normalisation gain (store PinnedGain.gain_db, attenuation-only); `peak` the linear true peak of the asset (None = not measured)."""
    asset_id: str
    digest: ContentDigest
    frames: int
    rate: int
    channels: int = 2
    peak: float | None = None
    pinned_gain_db: float = 0.0


@dataclass(frozen=True)
class CuePlan:
    cue: Cue
    rate: int
    layers: tuple
    assets: tuple
    release_bound_frames: int         # authored bound on STOP to full silence; validated against every layer's worst case
    bus_ceiling_dbfs: float = DEFAULT_CEILING_DBTP
    stop_completion: str | None = None   # explicit authored normal-STOP completion (spec 6.2): None, 'rearm_same' or 'arm_next'
    timing: object = None             # V5T: the authored `timing_plan.TimingSpec`; None = foundational V5 (adaptive classes are refused)

    def __post_init__(self):
        for n in ('layers', 'assets'):
            if isinstance(getattr(self, n), list):
                object.__setattr__(self, n, tuple(getattr(self, n)))

    def layer(self, layer_id: str) -> LayerSpec:
        return next(l for l in self.layers if l.layer_id == layer_id)

    def domain_layer(self, layer_id: str) -> Layer:
        return next(l for l in self.cue.layers if l.layer_id == layer_id)

    def asset(self, asset_id: str) -> PreparedAsset:
        return next(a for a in self.assets if a.asset_id == asset_id)

    @property
    def buses(self) -> tuple:
        return tuple(sorted({l.bus for l in self.cue.layers}))

    @property
    def abort_bound_frames(self) -> int:
        return self.rate * ABORT_BOUND_MS // 1000

    def effective_gain_db(self, layer_id: str) -> float:
        """Authored layer gain plus the asset's pinned normalisation gain: the ONE value applied to the layer, once."""
        return self.layer(layer_id).gain_db + self.asset(self.domain_layer(layer_id).asset_id).pinned_gain_db

    def effective_gain(self, layer_id: str) -> float:
        return 10.0 ** (self.effective_gain_db(layer_id) / 20.0)


def ms_to_frames(ms: int, rate: int) -> int:
    """The explicit milliseconds-to-frames boundary: exact or refused (no rounding policy is invented)."""
    if not _is_int(ms) or not _is_int(rate) or ms < 0 or rate <= 0 or (ms * rate) % 1000:
        raise DomainError([Violation('INEXACT_CONVERSION', 'ms', f'{ms!r} ms at {rate!r} Hz is not a whole number of frames')])
    return ms * rate // 1000


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _frames_ok(v, lo: int = 0) -> bool:
    return _is_int(v) and lo <= v <= MAX_FRAMES


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


# ---- pure per-layer timeline mathematics (relative frame t = frame - layer start) ---------------------------------------------

def parts(spec: LayerSpec):
    """(intro_len, loop_len, repeat, outro_region, looping) of a playback shape; OneShot has loop_len == its whole length."""
    p = spec.playback
    if isinstance(p, OneShot):
        return 0, p.region.length, Times(1), None, False
    intro = p.intro.length if isinstance(p, IntroLoopOutro) and p.intro else 0
    outro = p.outro if isinstance(p, IntroLoopOutro) else None
    return intro, p.region.length if isinstance(p, Loop) else p.loop.length, p.repeat, outro, True


def body_end(spec: LayerSpec) -> int | None:
    """Relative frame at which the layer ends naturally; None for an indefinite layer."""
    intro, plen, repeat, _, looping = parts(spec)
    if isinstance(repeat, UntilStop):
        return None
    return intro + (plen * repeat.n if isinstance(repeat, Times) else repeat.n)


def seam_at_or_after(spec: LayerSpec, t: int) -> int | None:
    """First intro end or loop seam at relative frame >= t that lies strictly before the natural end, else None."""
    intro, plen, _, _, looping = parts(spec)
    if not looping:
        return None
    end = body_end(spec)
    if intro and t <= intro:
        cand = intro
    else:
        k = max(1, -(-(t - intro) // plen))
        cand = intro + k * plen
    return cand if end is None or cand < end else None


def source_frame(spec: LayerSpec, t: int) -> int | None:
    """Source frame sounding at relative frame t of the normal body (before any release); None outside it."""
    if t < 0:
        return None
    end = body_end(spec)
    if end is not None and t >= end:
        return None
    p = spec.playback
    if isinstance(p, OneShot):
        return p.region.start + t
    if isinstance(p, IntroLoopOutro) and p.intro and t < p.intro.length:
        return p.intro.start + t
    intro = p.intro.length if isinstance(p, IntroLoopOutro) and p.intro else 0
    region = p.region if isinstance(p, Loop) else p.loop
    return region.start + (t - intro) % region.length


def release_length(spec: LayerSpec) -> int:
    outro = parts(spec)[3]
    return outro.length if outro else spec.fade_frames


def worst_release_frames(spec: LayerSpec) -> int:
    """Longest possible time from STOP to this layer being silent: the wait for a boundary plus the release."""
    intro, plen, _, _, looping = parts(spec)
    wait = max(intro, plen) if spec.stop_at is StopAt.NEXT_BOUNDARY else 0
    return wait + release_length(spec)


# ---- validation ---------------------------------------------------------------------------------------------------------------

def _region_violations(r, path, limit, out):
    if not isinstance(r, Region) or not _frames_ok(r.start) or not _frames_ok(r.end):
        out.append(Violation('BAD_REGION', path, 'a region needs integer frame bounds'))
    elif r.end <= r.start:
        out.append(Violation('BAD_REGION', path, 'a region must be non-empty with end after start'))
    elif r.end > limit:
        out.append(Violation('REGION_OUTSIDE_ASSET', path, f'region ends at {r.end}, beyond the asset length {limit}'))
    else:
        return True
    return False


def _repeat_violations(repeat, plen, path, out):
    if isinstance(repeat, UntilStop):
        return
    if isinstance(repeat, Times):
        if not _frames_ok(repeat.n, 1):
            out.append(Violation('BAD_LOOP', path, 'a loop count must be a positive integer'))
        elif repeat.n < 2:
            out.append(Violation('LOOP_COUNT_AMBIGUOUS', path, 'a loop played once is a one-shot: use OneShot'))
    elif isinstance(repeat, ForFrames):
        if not _frames_ok(repeat.n, 1):
            out.append(Violation('BAD_LOOP', path, 'a loop duration must be a positive integer number of frames'))
        elif plen and repeat.n <= plen:
            out.append(Violation('LOOP_DURATION_CONTRADICTORY', path,
                                 f'duration {repeat.n} does not exceed the region length {plen}: nothing would loop'))
    else:
        out.append(Violation('BAD_LOOP', path, 'repeat must be Times, ForFrames or UntilStop'))


def _layer_violations(plan: CuePlan, spec, i: int, dl: Layer | None, out: list) -> None:
    p = f'plan.layers[{i}]'
    if not isinstance(spec, LayerSpec):
        out.append(Violation('MALFORMED', p, 'not a layer spec'))
        return
    if dl is None:
        out.append(Violation('UNKNOWN_LAYER', p, f'{spec.layer_id!r} is not a layer of the cue'))
        return
    if not isinstance(spec.timing, Timing):
        out.append(Violation('MALFORMED', p, 'unknown timing class'))
    elif spec.timing is not Timing.FREE_RUNNING and plan.timing is None:
        out.append(Violation('TIMING_UNSUPPORTED', p, f'{spec.timing.value} layers need an authored timing contract (V5T); never degraded silently'))
    if not isinstance(spec.required, bool):
        out.append(Violation('MALFORMED', p, 'required must be a boolean'))
    elif spec.required is not True and not (plan.timing is not None and spec.timing is not Timing.FREE_RUNNING):
        out.append(Violation('OPTIONAL_LAYER_UNSUPPORTED', p, 'every layer is required; only an adaptive layer with an authored complete fallback may be optional (V5T)'))
    if not _frames_ok(spec.offset_frames):
        out.append(Violation('BAD_OFFSET', p, 'offset must be a non-negative integer number of frames within the bound'))
    if not _num(spec.gain_db) or spec.gain_db > 0 or spec.gain_db < MAX_GAIN_DB:
        out.append(Violation('BAD_GAIN', p, f'authored gain must be a finite attenuation between {MAX_GAIN_DB:g} dB and 0 dB'))
    if not isinstance(spec.stop_at, StopAt):
        out.append(Violation('BAD_STOP', p, 'stop_at must be authored explicitly'))
    if not _frames_ok(spec.fade_frames):
        out.append(Violation('BAD_RELEASE', p, 'fade must be a non-negative integer number of frames'))
    pb = spec.playback
    if not isinstance(pb, (OneShot, Loop, IntroLoopOutro)):
        out.append(Violation('MALFORMED', p, 'playback must be OneShot, Loop or IntroLoopOutro'))
        return
    asset = next((a for a in plan.assets if isinstance(a, PreparedAsset) and a.asset_id == dl.asset_id), None)
    if asset is None:
        out.append(Violation('MISSING_ASSET', p, f'no prepared asset {dl.asset_id!r}'))
        return
    n = asset.frames if _frames_ok(asset.frames, 1) else 0
    main = pb.region if isinstance(pb, (OneShot, Loop)) else pb.loop
    ok = _region_violations(main, p + '.region', n, out)
    plen = main.length if ok else 0
    looping = not isinstance(pb, OneShot)
    if isinstance(pb, IntroLoopOutro):
        if pb.intro is not None:
            _region_violations(pb.intro, p + '.intro', n, out)
        if pb.outro is not None:
            _region_violations(pb.outro, p + '.outro', n, out)
            if _frames_ok(spec.fade_frames, 1):
                out.append(Violation('RELEASE_AMBIGUOUS', p, 'a layer with an outro releases by the outro: fade_frames must be 0'))
    if looping:
        _repeat_violations(pb.repeat, plen, p + '.repeat', out)
    indefinite = looping and isinstance(pb.repeat, UntilStop)
    if indefinite != (dl.extent is Extent.INDEFINITE):
        out.append(Violation('EXTENT_MISMATCH', p, 'the playback is indefinite exactly when the domain layer extent is indefinite'))
    if isinstance(pb, OneShot) and spec.stop_at is StopAt.NEXT_BOUNDARY:
        out.append(Violation('BOUNDARY_NOT_APPLICABLE', p, 'a one-shot has no boundary: use IMMEDIATE'))
    if not any(v.path.startswith(p) for v in out):
        end = body_end(spec)
        if end is not None and spec.offset_frames + end > MAX_FRAMES:
            out.append(Violation('FRAME_OVERFLOW', p, 'offset plus length exceeds the frame bound'))
    if asset.rate != plan.rate:
        out.append(Violation('RATE_MISMATCH', p, f'asset {asset.asset_id} is {asset.rate} Hz, the plan {plan.rate} Hz: convert off the performance path'))
    if asset.channels != 2:
        out.append(Violation('NOT_STEREO', p, f'asset {asset.asset_id} has {asset.channels} channels; every layer is stereo'))


def headroom_db(plan: CuePlan, windows: dict | None = None) -> dict:
    """Worst-case combined linear peak per bus, over every set of layers that can sound together, as dB re full scale.
    Conservative: concurrent layers add arithmetically at their peaks. An indefinite layer sounds for ever.
    `windows` (V5T admission only) overrides a layer's (earliest start, latest end, amplitude) with its conservative extent under
    adaptation; a layer absent from it keeps its authored fixed timeline."""
    worst = {}
    for bus in plan.buses:
        pts = []
        for spec in plan.layers:
            dl = plan.domain_layer(spec.layer_id)
            if dl.bus != bus:
                continue
            amp = (plan.asset(dl.asset_id).peak or 0.0) * plan.effective_gain(spec.layer_id)   # an unmeasured peak is refused separately
            end = body_end(spec)
            tail = parts(spec)[3].length if parts(spec)[3] else 0    # an authored outro may sound past the natural end
            first, last = spec.offset_frames, math.inf if end is None else spec.offset_frames + end + tail
            if windows and spec.layer_id in windows:
                first, last, amp = windows[spec.layer_id]
            pts.append((first, 1, amp))
            pts.append((last, 0, -amp))
        level = peak = 0.0
        for _, _, d in sorted(pts, key=lambda x: (x[0], x[1])):   # ends sort before starts at one frame
            level += d
            peak = max(peak, level)
        worst[bus] = 20.0 * math.log10(peak) if peak > 0 else -math.inf
    return worst


STOP_COMPLETIONS = ('rearm_same', 'arm_next')


def validate_plan(plan) -> list:
    """The single validator of scheduler input. Returns every violation; an empty list means the plan may be scheduled.
    Structure that is malformed in a way no specific check anticipated is still a controlled MALFORMED refusal."""
    try:
        return _validate_plan(plan)
    except Exception as e:        # a safety net, not the mechanism: the specific checks below handle the known shapes
        return [Violation('MALFORMED', 'plan', f'unexpected structure ({type(e).__name__})')]


def _validate_plan(plan) -> list:
    if not isinstance(plan, CuePlan) or not isinstance(plan.cue, Cue):
        return [Violation('MALFORMED', 'plan', 'not a cue plan')]
    out: list = []
    if not isinstance(plan.cue.termination, Termination) or plan.cue.termination is Termination.LEGACY:
        out.append(Violation('LEGACY_NOT_COMPOSITE', 'plan.cue', 'a legacy cue plays through the deployed USB-only path, never this scheduler'))
    if not _is_int(plan.rate) or not RATES[0] <= plan.rate <= RATES[1]:
        return out + [Violation('BAD_RATE', 'plan.rate', f'sample rate must be an integer between {RATES[0]} and {RATES[1]}')]
    if not isinstance(plan.layers, tuple) or not isinstance(plan.assets, tuple) or not isinstance(plan.cue.layers, tuple):
        return out + [Violation('MALFORMED', 'plan', 'layers and assets must be sequences')]
    if len(plan.layers) > MAX_LAYERS:
        return out + [Violation('TOO_MANY_LAYERS', 'plan.layers', f'at most {MAX_LAYERS} layers per cue')]
    if plan.stop_completion is not None and plan.stop_completion not in STOP_COMPLETIONS:
        out.append(Violation('BAD_STOP_COMPLETION', 'plan.stop_completion', f'must be None or one of {", ".join(STOP_COMPLETIONS)}'))
    names, dup = set(), set()
    for a in plan.assets:
        aid = getattr(a, 'asset_id', None)
        (dup if aid in names else names).add(aid)
    for aid in sorted(map(str, dup)):
        out.append(Violation('DUPLICATE_ASSET', 'plan.assets', f'prepared asset {aid} is declared twice'))
    # the authoritative domain invariants (identities, bus, extent, termination against extents, asset references): never restated here
    out += Library._cue_violations((plan.cue,), 'plan', {n for n in names if isinstance(n, str)}, {}, 'plan', False)
    by_id = {l.layer_id: l for l in plan.cue.layers if isinstance(l, Layer)}
    if len(by_id) != sum(isinstance(l, Layer) for l in plan.cue.layers):
        out.append(Violation('DUPLICATE_ID', 'plan.cue', 'the cue repeats a layer id'))
    seen = set()
    for i, spec in enumerate(plan.layers):
        lid = getattr(spec, 'layer_id', None)
        if lid in seen:
            out.append(Violation('DUPLICATE_ID', f'plan.layers[{i}]', f'layer {lid!r} is scheduled twice'))
        seen.add(lid)
        _layer_violations(plan, spec, i, by_id.get(lid) if isinstance(lid, str) else None, out)
    for lid in sorted(set(by_id) - seen):
        out.append(Violation('UNSCHEDULED_LAYER', 'plan.layers', f'layer {lid} has no schedule (a required layer is never silently omitted)'))
    for l in plan.cue.layers:
        if isinstance(l, Layer) and l.bus not in LOGICAL_BUSES:
            out.append(Violation('INVALID_BUS', 'plan.cue', f'layer {l.layer_id} names unknown bus {l.bus!r}; the buses are {", ".join(LOGICAL_BUSES)}'))
    for i, a in enumerate(plan.assets):
        p = f'plan.assets[{i}]'
        if not isinstance(a, PreparedAsset):
            out.append(Violation('MALFORMED', p, 'not a prepared asset'))
            continue
        if not _frames_ok(a.frames, 1):
            out.append(Violation('BAD_ASSET_LENGTH', p, 'asset length must be a positive integer number of frames'))
        if not _num(a.pinned_gain_db) or a.pinned_gain_db > 0 or a.pinned_gain_db < MAX_GAIN_DB:
            out.append(Violation('BAD_GAIN', p, 'pinned gain must be a finite attenuation (never amplification)'))
        if a.peak is not None and (not _num(a.peak) or a.peak < 0):
            out.append(Violation('BAD_PEAK', p, 'peak must be a finite non-negative linear value'))
    if not _frames_ok(plan.release_bound_frames):
        out.append(Violation('BAD_RELEASE_BOUND', 'plan.release_bound_frames', 'release bound must be a non-negative integer number of frames'))
    elif plan.release_bound_frames > MAX_RELEASE_SECONDS * plan.rate:
        out.append(Violation('RELEASE_UNBOUNDED', 'plan.release_bound_frames', f'release is bounded to {MAX_RELEASE_SECONDS} s (no indefinite tail)'))
    if not _num(plan.bus_ceiling_dbfs) or not CEILING_RANGE[0] <= plan.bus_ceiling_dbfs <= CEILING_RANGE[1]:
        out.append(Violation('BAD_CEILING', 'plan.bus_ceiling_dbfs', 'bus ceiling must be within the accepted ceiling range'))
    if plan.timing is not None:
        out += plan.timing.validate(plan)
    if out:
        return out
    for spec in plan.layers:
        if worst_release_frames(spec) > plan.release_bound_frames:
            out.append(Violation('RELEASE_BOUND_EXCEEDED', f'plan.layers[{spec.layer_id}]',
                                 f'worst-case release {worst_release_frames(spec)} frames exceeds the cue bound {plan.release_bound_frames}'))
    if out:
        return out
    for bus, level in headroom_db(plan).items():
        missing = [l.layer_id for l in plan.cue.layers if l.bus == bus and plan.asset(l.asset_id).peak is None]
        if missing:
            out.append(Violation('HEADROOM_UNVERIFIED', f'plan.bus.{bus}', f'peak of {", ".join(missing)} was not measured: headroom is never assumed'))
        elif level > plan.bus_ceiling_dbfs + 1e-9:
            out.append(Violation('HEADROOM_EXCEEDED', f'plan.bus.{bus}',
                                 f'worst-case combined peak {level:.2f} dBFS exceeds the {plan.bus_ceiling_dbfs:g} dB ceiling; no limiter is applied'))
    return out


def checked_plan(*args, **kw) -> CuePlan:
    """Build a CuePlan and raise DomainError with every violation unless it is valid."""
    plan = CuePlan(*args, **kw)
    v = validate_plan(plan)
    if v:
        raise DomainError(v)
    return plan


def assets_match(plan: CuePlan, assets) -> list:
    """The prepared assets must be the immutable assets the domain layers reference: same identity and same content digest."""
    known = {a.asset_id: a for a in assets if isinstance(a, Asset)}
    out = []
    for dl in plan.cue.layers:
        a, pa = known.get(dl.asset_id), next((x for x in plan.assets if x.asset_id == dl.asset_id), None)
        if a is None or pa is None or a.digest != pa.digest:
            out.append(Violation('ASSET_MISMATCH', f'plan.layers[{dl.layer_id}]', f'asset {dl.asset_id} does not match the immutable asset it names'))
    return out
