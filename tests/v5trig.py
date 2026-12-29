"""Shared fixtures for the V5T tests: SYNTHETIC timing and workload policies, adaptive plans, deterministic evidence traces and a
simulated playback harness. Everything is original, immutable and in memory.

THE NUMBERS BELOW ARE SYNTHETIC FIXTURE BOUNDS (`origin='synthetic_fixture'`), chosen only so that scenarios are easy to read at a
sample rate of 8 kHz (4000 frames per beat at 120 BPM). They are NOT qualified limits and not proposals: later qualification (V6T0 to V6T5)
supplies measured values, and no policy of origin 'qualified' can exist before then."""
import dataclasses

from cue.domain.model import ContentDigest
from cue.schedule import plan as P
from cue.schedule.clock import (approved_context, Ambiguity, ClockRelationship, EstimateReport, MusicalClock, PulseObservation, Signal, SignalReport,
                                TimingMode, TimingPolicy, TimingPrior)
from cue.schedule.context import TimingContexts
from cue.schedule.devices import DeviceProfile, Verification
from cue.schedule.sim import AssetData, SimulatedPlayback
from cue.schedule.timed import TimingEnvironment
from cue.schedule.timing_plan import (APPLICABLE, EntryGrid, Fallback, FallbackKind, Importance, LayerTiming, Opening, ProvisionalAnchor, Situation,
                                      TimingSpec)
from cue.schedule.workload import ResourceEvent, Workload, WorkloadPolicy
from tests.schedrig import DIGEST, domain_assets, engine, make, ready

RATE = 8000
BPM120 = 120_000
FPB = RATE * 60_000 // BPM120            # 4000 frames per beat at 120 BPM
PROFILE8K = {'card4': DeviceProfile('card4', (RATE,), 4, (('A', (1, 2)), ('B', (3, 4))), Verification.SIMULATED)}
ALL = frozenset(Situation)
P_, B_, F_ = P.Timing.PULSE_FOLLOWING, P.Timing.BEAT_SYNCHRONISED, P.Timing.FREE_RUNNING

POLICY = TimingPolicy(origin='synthetic_fixture', min_mbpm=60_000, max_mbpm=200_000, min_tempo_conf_ppt=600, min_phase_conf_ppt=600,
                      stale_ms=2000, hold_ms=3000, lost_ms=6000, prior_hold_ms=4000, recover_updates=3, max_tempo_step_mbpm=2000,
                      max_phase_step_frames=100, max_phase_error_frames=3000, disagree_ppt=100, prior_min_conf_ppt=500,
                      prior_max_age_days=365, max_drift_ppm=50, min_correction_interval_frames=1000)
FULL = frozenset({Workload.PLAYBACK, Workload.CONTROL, Workload.OBSERVATION, Workload.CLOCK, Workload.TRANSFORM})
WORKLOAD = WorkloadPolicy('synthetic_fixture', 100, ((Workload.PLAYBACK, 40), (Workload.CONTROL, 10), (Workload.OBSERVATION, 10),
                                                    (Workload.CLOCK, 10), (Workload.TRANSFORM, 5)), (FULL,))
SINGLE_CLOCK = ClockRelationship('single_clock')
SONG, PASSAGE = 'alpha', 'p1'      # 'alpha' is the song of the timing fixtures' real domain library: approved priors are VERIFIED against it


def ticks_frames(ticks, mbpm=BPM120, rate=RATE):
    return ticks * rate * 60_000 // (mbpm * 960)


def data_for(frames, scale=0.00002):
    return AssetData(tuple(scale * (i + 1) for i in range(frames)), tuple(0.5 * scale * (i + 1) for i in range(frames)), DIGEST)


def free(lid='f1', *, frames=4000, bus='A', aid=None, repeat=None, offset=0):
    aid = aid or 'a_' + lid
    if repeat is None:
        spec = P.LayerSpec(lid, offset, P.OneShot(P.Region(0, frames)), P.StopAt.IMMEDIATE, 0, 0.0)
    else:
        spec = P.LayerSpec(lid, offset, P.Loop(P.Region(0, frames), repeat), P.StopAt.IMMEDIATE, 0, 0.0)
    return (lid, bus, aid, spec), None


def adaptive(lid, cls, *, loop_ticks=1920, intro_ticks=0, repeat=None, offset=0, importance=Importance.ESSENTIAL, kind=FallbackKind.AUTHORED_RATE,
             covers=None, hold=0, opening=None, anchor=None, entries=None, start_tick=0, group=None, stop=P.StopAt.IMMEDIATE, fade=0,
             bus='B', peak=0.2, allow_return=False, source_mbpm=BPM120, sustained=True):
    """One adaptive layer: (schedrig layer tuple, LayerTiming). `repeat` None = until stop."""
    aid = 'a_' + lid
    n = ticks_frames(loop_ticks, source_mbpm)
    intro = ticks_frames(intro_ticks, source_mbpm) if intro_ticks else 0
    rep = repeat or P.UntilStop()
    if intro:
        pb = P.IntroLoopOutro(P.Region(intro, intro + n), rep, P.Region(0, intro))
    else:
        pb = P.Loop(P.Region(0, n), rep)
    spec = P.LayerSpec(lid, offset, pb, stop, fade, 0.0, cls, importance is Importance.ESSENTIAL)
    covers = APPLICABLE[cls] if covers is None else frozenset(covers)
    fb = Fallback(kind, frozenset() if kind is FallbackKind.NONE else covers, hold, sustained and kind is FallbackKind.AUTHORED_RATE)
    lt = LayerTiming(lid, importance, fb, opening or Opening(), start_tick, intro_ticks, loop_ticks, source_mbpm, anchor, entries, group, peak,
                     allow_return)
    return (lid, bus, aid, spec), lt


def timed_plan(items, *, cue_id='c1', bound=40000, song=SONG, passage=PASSAGE, ceiling=-2.0, peaks=None):
    """items: iterable of (layer tuple, LayerTiming | None, ...) from `free` / `adaptive`. Returns (plan, data)."""
    layers = [i[0] for i in items]
    lts = [i[1] for i in items if i[1] is not None]
    data = {}
    for (lid, bus, aid, spec) in layers:
        pb = spec.playback
        n = pb.region.end if isinstance(pb, (P.OneShot, P.Loop)) else pb.loop.end
        data[aid] = data_for(n, (peaks[lid] / n) if peaks and lid in peaks else 0.00002)
    plan, data = make(layers, data=data, bound=bound, cue_id=cue_id, rate=RATE, ceiling=ceiling)
    return dataclasses.replace(plan, timing=TimingSpec(song, passage, tuple(lts)) if lts else None), data


# ---- evidence ---------------------------------------------------------------------------------------------------------------------

def est(cf, mbpm=BPM120, conf=900, *, beat=None, tick=None, pconf=900, amb=None, sig=Signal.PRESENT):
    return EstimateReport(cf, mbpm, conf, beat, tick, pconf, amb, sig)


def steady(start, stop, every, mbpm=BPM120, *, phase=True, origin=0, conf=900, pconf=900, cap=0):
    """Reports ARRIVING every `every` playback frames from `start` (exclusive `stop`), at constant tempo, each naming the latest beat.
    Timestamps are on the CAPTURE counter (`cap` = capture counter value at playback frame 0); the beat grid has beat 0 at capture `origin`."""
    fpb = RATE * 60_000 // mbpm
    out = []
    for f in range(start, stop, every):
        cf = f + cap
        k = (cf - origin) // fpb
        out.append((f, est(cf, mbpm, conf, beat=origin + k * fpb if phase else None, tick=k * 960 if phase else None, pconf=pconf)))
    return out


def varying(segments, start, stop, every, *, cap=0, phase=True, conf=900, pconf=900):
    """Reports whose beat numbering stays CONTINUOUS across tempo changes, generated from a true beat map (what a real tracker would keep
    consistent). `segments`: ((capture_frame, mbpm), ...) ascending, the first at capture frame 0 = beat 0."""
    from cue.schedule.beatmap import BeatMap
    truth = BeatMap.anchored(RATE, 0, 0, segments[0][1])
    for f, mb in segments[1:]:
        truth = truth.revise(f, mb)
    out = []
    for f in range(start, stop, every):
        cf = f + cap
        tempo = [mb for sf, mb in segments if sf <= cf][-1]
        tick = (truth.tick_at(cf) // 960) * 960
        out.append((f, est(cf, tempo, conf, beat=truth.frame_of(tick) if phase else None, tick=tick if phase else None, pconf=pconf)))
    return out


def armed_contexts(*, relationship=SINGLE_CLOCK, policy=POLICY, pre=(), cap=0, song=SONG, mode=TimingMode.PERFORMANCE):
    """A TimingContexts holding a shared clock that has already listened to the band (situation A) before GO. `pre` are
    (capture_frame, observation) pairs of the SAME capture counter; the instance's frame 0 is capture frame `cap`."""
    clock = MusicalClock(policy, RATE, relationship)
    ctx = TimingContexts(clock, mode)
    ctx.select_song(song, True)
    for cf, obs in pre:
        assert ctx.observe(obs, ctx.scope, cf - cap, cf * 1000 // RATE) == 'accepted'
    return ctx


def verified(tempo=120_000, conf=800, *, passage=PASSAGE, revision_id=None, raw=False):
    """A REAL `VerifiedPublishedPin` (the existing verification contracts, not a label): an approved profile whose `passage` opens at `tempo`.
    Returns it; derive the prior with `prior_from_approved(verified(...), PASSAGE)`."""
    from cue.domain import timing as T
    from tests import timingrig as R
    lib = R.library()
    passages = tuple(R.passage(i, **({'opening': T.OpeningPrior(tempo, conf), 'tempo': T.TempoRange(tempo - 10_000, tempo, tempo + 10_000)} if f'p{i}' == passage else {})) for i in range(3))
    prof = R.profile(passages=passages)
    pbytes = T.encode_document(prof)
    pdigest = T.content_digest(pbytes)
    st = T.song_revision_structure(lib, 'alpha', 'r1')
    rbytes = T.encode_document(R.revision(pdigest, st.digest, st.cue_count))
    rdigest = T.content_digest(rbytes)
    rid = revision_id or R.REVISION_ID
    logical = T.LogicalRevision('alpha', rid, rdigest, pdigest)
    pin = T.PublishedTimingPin('alpha', rid, rdigest)
    pinned = T.verify_published_pin(pin=pin, logical=logical, revision_bytes=rbytes, profile_lookup={pdigest: pbytes}.get, library=lib,
                                    song_revision_id='r1')
    return raw and pinned or approved_context(lib, 'alpha', 'r1', pinned)       # bound to the library's song revision: cue ordinals come from there


def feed(items):
    items = tuple(items)
    return lambda: iter(items)


def env(mode=TimingMode.PERFORMANCE, items=(), *, relationship=SINGLE_CLOCK, policy=POLICY, workload=WORKLOAD, **kw):
    return TimingEnvironment(mode, policy, relationship, workload, feed(items), **kw)


def harness(items, *, kinds=None, environment=None, contexts=None, plan_pair=None, **plan_kw):
    """A SimulatedPlayback over one timed cue. Returns (playback, engine, plan)."""
    from cue.domain.model import Termination
    plan, data = plan_pair or timed_plan(items, **plan_kw)
    eng = engine(*(kinds or [plan.cue.termination]))
    pb = SimulatedPlayback(eng, {plan.cue.cue_id: plan}, data, PROFILE8K, lambda: ready('card4'), domain_assets=domain_assets(plan),
                           timing_env=environment)
    return pb, eng, plan


def kinds_of(events, *names):
    return [(e.frame, e.kind, e.layer_id, e.detail) for e in events if not names or e.kind in names]
