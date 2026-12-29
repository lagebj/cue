# Musical timing: shared clock and simulated adaptive timing (V5T)

Status 2026-12-29: **software evidence only, in review.** Everything here runs against SIMULATED, timestamped evidence and a SIMULATED engine. There is no estimator, no time-stretcher, no capture, no persistence change, no physical input and no hardware evidence. `adaptive_timing` is **not** advertised and `PLAYBACK_CAPABILITIES` is unchanged. Contracts: ADR 0038 (shared clock, bounded reference), ADR 0041 (layer timing behaviour, authored fallback), spec §7.5. Foundational V5 behaviour: [SCHEDULING](SCHEDULING.md). Investigation: [INVESTIGATIONS-I33](INVESTIGATIONS-I33.md).

Modules (`cue/schedule/`, pure stdlib, imported by no runtime module): `beatmap` (tick/frame map and per-layer boundaries), `clock` (the shared clock), `timing_plan` (authored timing and its validation), `degrade` (the failure table), `workload`, `context`, `timed` (admission and the per-layer runtime), plus narrow seams in `scheduler`, `plan` and `sim`. **The scheduler stays the only authority on placement.** Timing reaches it through named seams only (`adopt_layer_map`, `set_layer_map`, `hold_pending_start`, `rejoin_layer_map`, `switch_to_authored_rate`, `omit_layer`, `fail_for_timing`).

## Concepts kept distinct

Sample clock (frames), monotonic time, tempo (integer milli-BPM), pulse, beat phase, authored anchor, provisional GO anchor, tempo and phase confidence, freshness. Musical positions are integer ticks (960 per beat). One floor per mapping from the pinned point, so no cumulative drift. A tempo or phase claim comes from exactly one of: measured evidence (`PulseObservation`, `SignalReport`, `EstimateReport`), a prior (`TimingPrior`, prior knowledge, never phase), or an operator-declared anchor. They are never mixed in the displayed state.

## Clock states (§7.5.6)

`NOT_REQUIRED, ACQUIRING, USING_PRIOR, TRACKING, LOW_CONFIDENCE, REFERENCE_LOST, RECOVERING`. `FALLBACK_ACTIVE` and `NOT_READY` are **not** clock states: the runtime reports FALLBACK_ACTIVE when any layer is in fallback or omitted, and NOT_READY is an admission refusal. Evidence drives every transition (`observe`/`evaluate`); a recovery needs `recover_updates` consecutive reliable reports. Tempo is slewed by at most `max_tempo_step_mbpm` per report and phase by at most `max_phase_step_frames`; a phase error beyond `max_phase_error_frames` is flagged and **not chased**. A revision only affects future ticks and never the past.

## Priors and the three openings

An approved prior in PERFORMANCE needs a matching `PublishedTimingPin`; a candidate prior is usable only in REHEARSAL and only when explicitly selected; CREATIVE has none. Song, passage, provenance, confidence, age and range are checked, and the refusal code is reported. **A: the band is already playing** (evidence acquired from the armed song before GO). **B: an eligible approved prior** (tempo only; never beat phase). **C: the cue starts before the band** (wait, then follow or the authored fallback; no tempo is ever invented). A beat-synchronised layer never starts on tempo alone, a prior alone, or a GO anchor alone; an authorised provisional GO anchor plus an eligible tempo source starts it as *provisional* (never shown as tracking). A provisional anchor converges only through measured phase by bounded correction, expires at its authored frame bound, and follows the fallback if measured phase disagrees beyond its authored bound.

Capture and playback clocks are related only by an explicit `ClockRelationship` (`single_clock`, `unsynchronised` with measured drift within bound, or `unknown`); variable latency is a finding and makes the mapping untrusted. An untrusted mapping refuses phase-dependent operation, never tempo-only operation.

## Per-layer behaviour (§7.5.5, ADR 0041)

`FREE_RUNNING` layers are byte-for-byte the foundational V5 trace whatever the timing path does (tested with steady, speeding, lost, flapping, resource-exhausted and dead-worker evidence). `PULSE_FOLLOWING` layers follow tempo; `BEAT_SYNCHRONISED` layers need tempo **and** phase. Each layer carries its own importance (`ESSENTIAL`/`OPTIONAL`), fallback kind (`AUTHORED_RATE`, `OMIT`, `NONE`), the situations it covers, an optional bounded hold, and an optional gradual return (pulse only).

### Logical time mapping, rounding and late events (I33 resolved)

- **Per-layer time map:** boundary `k` is at `start + intro + k*loop` ticks; the frame is `BeatMap.frame_of(tick)`, one floor. Seams are a statement of WHEN, not a time-stretcher: no audio is resampled or stretched.
- **Late events:** no event is placed before the frame at which it was decided (`+1` lead). A start with no remaining authored entry is omitted (optional) or fails the cue (essential); it is never played late or retroactively. A pending musically-relative start follows a revised clock but never moves into the past.
- **Coupled layers:** layers sharing a `group` use one map, so their authored tick delta is their frame delta.
- **Non-integral seams:** the floor at each seam is independent of the previous one; an adaptive loop seam may be a frame earlier or later than `n*loop` without drift.
- **Block size:** `TimingRuntime.next_wake` gives the exact next decision frame, so a trace is independent of how the caller steps time.
- **STOP during timing changes:** once the scheduler leaves `running`, timing seams refuse; a revision cannot extend a release. Evidence after STOP changes nothing.

## Failure table (§7.5.12) and fallback

`degrade.TABLE[(Situation, class)]` is checked against a literal copy of the specification in `tests/test_timing_degradation.py` (every situation x class x importance x fallback kind x hold). Situations: missing at start, tempo without phase, late phase, stale, profile disagreement, ambiguity, unreliable reference, resource exhaustion, reference lost, reacquired. An optional layer must cover every applicable situation (no unapproved muting); an essential layer with no covering strategy fails the **cue** safely: authored release (`_do_stop(failure=...)`), then `cue_failed` with cause `timing_loss`, engine ERROR with silence confirmed. It is never a completion and never advances; STOP re-arms the same cue. A fallback in one layer never alters another layer. Recovery never starts audio.

## Contexts (A114)

`TimingContexts` keeps song, cue, passage, generation and tracking scope separate. REPETITION, RESET, NAVIGATION, SONG_SELECTED, MODE_TRANSITION, RUN_END and RESTART each start a new tracking scope; evidence of an older scope is fenced. Observation between cues requires an explicitly armed timing-sensitive song. Silence between cues is not a completion and triggers nothing; contexts have no way to command the engine.

## Workload protection (A119, simulated)

Nine workload classes, a fixed shed order (observation, then clock, then transform shed first; playback and controller never), listed combinations only (an empty list supports nothing), offline and creative work forbidden during playback. A failed, hung or unavailable worker, or an exception in the timing path, becomes authored fallback for RESOURCE_EXHAUSTION; the scheduler never consults the clock or the gate to STOP. Capacities and costs in tests are **synthetic fixture units, not qualified limits**. A synthetic policy can never serve `Purpose.PERFORMANCE` (`TIMING_POLICY_UNQUALIFIED`).

## Headroom (A116)

`TimingSpec.admission_violations` bounds each adaptive layer's worst window (slowest permitted tempo, declared `adapted_peak`, release bound); `headroom_db(plan, windows)` combines them. Gains stay attenuation-only; an undeclared adapted peak or an exceeded bound is refused at admission.

## Not done / limitations

No estimator (V6T3a supplies `beat_tick` reports), no stretching or DSP, no hardware, no persistence or archive change, no wire fields, no UI. Design choices made without owner input, reported in the PR: optional layers need complete fallback coverage; an authored-rate fallback whose offset has passed is omitted (or fails an essential cue); a started beat layer is never re-aligned (return is pulse-only); `ForFrames` loops are refused for adaptive layers; one shared anchor position per cue; optional-layer executor failure still fails the cue. Physical rows A108 to A127 stay **NOT RUN** for real clocks, reference capture and workload isolation.
