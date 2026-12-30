# Composite cue scheduling and simulated playback (foundational V5)

Status: **implemented as pure software contracts and a SIMULATED engine; not a runtime capability.** Governing ADRs: [0019](adr/0019-logical-buses-device-profiles-and-composite-scheduling.md) (Accepted 2026-12-29, owner), [0018](adr/0018-cue-termination-and-advancement-semantics.md), [0038](adr/0038-bounded-rhythmic-reference-and-shared-musical-clock.md) and [0041](adr/0041-layer-timing-behaviour-and-authored-layer-gain.md) (contracts for the V5T seam only). Specification: [§6.4, §7.1, §8.11.9](specs/creative-performance-appliance.md). Evidence: [INVESTIGATIONS-I33](INVESTIGATIONS-I33.md).

Software completion is not hardware qualification, deployment, operational readiness or concert readiness. No audio backend is selected (ADR 0029 stays Proposed); the deployed USB-only mpv and ALSA path is unchanged; `PLAYBACK_CAPABILITIES` still lists only `legacy_cue`, so a build with a composite, multi-bus or indefinite cue is stored and verified but never ready to play. Nothing in `cue/schedule/` is imported by a runtime module (`tests/test_schedule_isolation.py`).

## Executor seams (V6 preparation)

A physical executor reuses this package unchanged and adds only an output boundary (see [PHYSICAL-PLAYBACK](PHYSICAL-PLAYBACK.md)). Two public seams exist for an executor to report what it actually knows: `SimulatedPlayback.report_failure(reason)` (an observed output failure; `audio_changed` uses the same path) and `SimulatedPlayback.acknowledge_abort()` / `SimulatedSession.acknowledge_abort()` (a hard abort acknowledged only when the device confirmed silence). A physical executor must run with `Faults(abort_ack_delay=None, stop_all_fails=True)` so that no silence is presumed. No backend is selected.

**Scheduler completion is not output completion.** With `SimulatedPlayback(executor_completion=True)` (default off: every V5 and V5T behaviour and test is unchanged) the terminal engine event of a natural completion or of a STOP or release settling is **held** when the scheduler finishes, and delivered only by `acknowledge_completion(generation)`, which the executor calls once the DEVICE reported its drain finished (an explicit end-of-stream drain, never an inferred empty queue: a dry buffer or an underrun is a failure, not a drain) and the driver confirmed the stream stopped; a later successful drop can confirm termination after a failure but never turns the playback into a success. `awaiting_executor` says that the scheduler has finished but the output has not; STOP is then the executor's business. `report_failure` is also valid while the completion is held: it turns the held completion into an error with silence owed (`late_silence_ack` confirms it). Stale, duplicate and unowed acknowledgements are rejected by generation and by state. No second scheduler or lifecycle exists.

## Modules

| Module | Responsibility | Reuses |
|---|---|---|
| `cue/schedule/plan.py` | `CuePlan`: the validated scheduler input; units; per-layer timeline mathematics; gain and headroom | domain `Cue`, `Layer`, `Asset`, `ContentDigest`, `Violation`, `DomainError`; `cue.normalization` ceiling and gain limit |
| `cue/schedule/scheduler.py` | `CueScheduler`: the authoritative deterministic scheduler of one cue instance | `Termination` |
| `cue/schedule/devices.py` | `DeviceProfile`, `admit()`, `bound_interface_lost()` | `cue.status.AudioStatus` (the existing discovery outcomes) |
| `cue/schedule/sim.py` | `SimulatedBackend`, `SimulatedSession`, `SimulatedPlayback` (over `PreparedCueEngine`), `AuthoredPreview` | `PreparedCueEngine`, `State` |

No new model of cues, layers, buses, state, gain or timing exists: the plan composes the domain `Cue` and requires identity, asset, bus and extent to agree with the domain `Layer`. The domain model, manifest, store schema and fingerprints are **unchanged**; the scheduling detail (offsets, loops, release, authored gain) is not yet persisted anywhere. Persisting it in a published revision is a later, separately decided step (it changes the store format), and until then no composite cue can be published with its schedule.

## Scheduler input: `CuePlan`

`CuePlan(cue, rate, layers, assets, release_bound_frames, bus_ceiling_dbfs)`; `validate_plan` returns every violation and the scheduler refuses an invalid plan.

* **Layer** (`LayerSpec`): `layer_id` (must be a domain layer), `offset_frames`, `playback` (`OneShot(region)`, `Loop(region, repeat)`, `IntroLoopOutro(loop, repeat, intro, outro)`), `stop_at` (`IMMEDIATE` or `NEXT_BOUNDARY`, **authored, no default**), `fade_frames`, `gain_db`, `timing` (`FREE_RUNNING` only), `required` (always true).
* **Repeat**: `Times(n)` (n >= 2: the loop region is played exactly n times), `ForFrames(n)` (the loop phase lasts exactly n output frames, n greater than the region so something loops; the last cycle may be cut), `UntilStop()` (indefinite; never expanded). A loop played once is a one-shot (`LOOP_COUNT_AMBIGUOUS`); a duration not exceeding the region is contradictory (`LOOP_DURATION_CONTRADICTORY`).
* **Regions** are half-open source ranges `[start, end)` inside the asset. The playback is indefinite exactly when the domain `Layer.extent` is `INDEFINITE` (`EXTENT_MISMATCH`), so the cue's `Termination` and the layer extents stay consistent with the domain model.
* **Units**: every time is an integer number of sample frames at `plan.rate` (8 to 192 kHz) and at most `MAX_FRAMES` (2^40); bool, float, negative and oversize values are refused. Milliseconds exist only at `ms_to_frames`, which refuses an inexact conversion (no rounding policy is invented). Assets must be stereo at the plan rate: conversion happens off the performance path.
* **Bounds**: at most 64 layers per cue; every layer is required (an optional or degradable layer is refused: `OPTIONAL_LAYER_UNSUPPORTED`); `release_bound_frames` is at most 10 s and must cover every layer's worst case (wait for a boundary plus its release) or the plan is refused (`RELEASE_BOUND_EXCEEDED`); the hard-abort acknowledgement bound is 500 ms. These are provisional validation bounds, not qualified values.
* **Not supported, refused explicitly**: `PULSE_FOLLOWING` and `BEAT_SYNCHRONISED` layers (`TIMING_UNSUPPORTED`; V5T), legacy cues (`LEGACY_NOT_COMPOSITE`: a legacy cue plays through the deployed path only), loop crossfade (a seam must be pre-rendered; there is no field to request one), any bus other than `A` and `B`.

## Sample-frame timeline and event ordering (normative)

Frame 0 is the instant of GO for the instance. All starts are frames of this one timeline; there is no wall clock, per-layer timer, per-bus scheduler or thread.

* `run_until(t)` processes and returns exactly the events with `frame < t`. An event at frame f therefore belongs to the one block `[t0, t1)` with `t0 <= f < t1`: no boundary event is lost or duplicated by any partition into blocks (tested for block sizes 1 to 1000).
* A layer starting at frame s occupies `[s, s + length)`: first sounding frame s, `layer_end` at `s + length`, the first silent frame.
* Same-frame order: **END** (natural end, release end, empty-cue completion), then **COMMAND** (STOP, abort, failure), then **SEAM** (intro end, loop seam, release at a boundary), then **START**; ties by plan layer order, then submission order. Consequences: a layer ending at f has ended before a STOP at f (the cue completed naturally); a STOP at f cancels a start due at f; a STOP at f pre-empts a seam at f (the release begins at the seam frame, the new cycle never starts).
* A command carries its effective frame `at >= position`; an earlier frame raises `LateCommand`. Identical plans and command traces give identical event streams.
* **Bounded work**: one live event per layer (plus pending commands), so the queue never exceeds layers + commands whatever the cue duration; an indefinite loop is never expanded; the scheduler keeps no history (events are returned to the caller); terminal states clear the queue. Source positions are closed-form (`source_frame`).

Event kinds: `layer_start`, `seam` (`intro_end`, `loop:k`), `layer_end`, `stop_requested`, `release_begin` (`immediate`, `boundary`), `layer_released`, `layer_cancelled`, `layer_silenced`, `abort_requested`, `abort_acknowledged`, `cue_complete`, `cue_settled` (`stopped` or `released`), `cue_failed`.

### A representative trace (`tests/test_schedule_scheduler.py`)

Intro-loop-outro layer (intro 4 frames, loop 6 frames, fade 3, `NEXT_BOUNDARY`), STOP at frame 7 (inside the loop):

```
0 layer_start l3 | 4 seam l3 intro_end | 7 stop_requested | 10 release_begin l3 boundary | 13 layer_released l3 | 13 cue_settled released
```

STOP at frame 4 (exactly the intro-to-loop boundary) releases at 4 with no `intro_end` seam; STOP at frame 10 (on a seam) releases at 10 with no `loop:1` seam; STOP at 2 (inside the intro) releases at 4.

## Layer lifecycle

`pending` → `sounding` → `releasing` → `ended`, or `cancelled` (start never occurs), or `silenced` (hard abort or failure). A cue is **active** until every layer has ended: a pending delayed start keeps it active in deliberate silence (`phase == 'silent'`), and an indefinite layer keeps it active until STOP. The cue's `Termination` is the existing ADR 0018 classification.

Release (STOP): pending starts are cancelled permanently; each sounding layer releases per its authored `stop_at`: `IMMEDIATE` at the STOP frame, `NEXT_BOUNDARY` at the first intro end or loop seam at or after it (an equal frame counts); a one-shot has no boundary (`IMMEDIATE` only); if there is no boundary before a finite layer's natural end it simply ends naturally. A release is either an authored **outro** (the outro region replaces the loop from the release frame) or a **fade** of `fade_frames` over continuing content (never both). A finite loop ends naturally without playing its outro: the outro is the release. The cue settles when every layer is silent, never later than STOP frame + `release_bound_frames` (proved by validation and tested for every STOP frame).

## Logical routing and device admission

Buses `A` (samples) and `B` (atmosphere) are the names the domain model already uses; each is stereo and independent. A cue names buses; a `DeviceProfile` (stable identity, rates, channel count, bus-to-channel map, verification status) says what one device supplies. `admit(plan, status, profiles, purpose)` validates the **complete** routing before any state change or sound and reports every refusal:

| Refusal | Cause |
|---|---|
| `PLAN_*` | the plan is invalid |
| `INDETERMINATE_INSPECTION`, `NO_DEVICE`, `AMBIGUOUS_DEVICE`, `NO_VERIFIABLE_DEVICE` | the existing `AudioStatus` outcomes; none picks a device for you |
| `PROFILE_UNKNOWN`, `PROFILE_INVALID`, `MAPPING_CONFLICT` | no profile, malformed profile, a bus mapped twice, channels shared by two buses or out of range |
| `RATE_UNSUPPORTED` | the plan rate is not supported (no silent resampling) |
| `BUS_UNAVAILABLE` | a bus the cue uses cannot be supplied (no downmix, no mixing into another bus, no other output) |
| `MAPPING_UNVERIFIED` | verification is below what the purpose needs |

`Verification.SIMULATED` satisfies only `Purpose.SIMULATION` (the simulated engine and authored preview). `Purpose.PERFORMANCE` needs `Verification.PHYSICAL`, a status reserved for a dated acceptance record (A07, A11, A12, A35) that nothing in V5 can produce; **simulated verification is never represented as physical channel-to-jack qualification**. While playing, `bound_interface_lost` keeps the deployed semantics: only a successful reading that no longer lists the bound interface is a loss (the cue ends as an error); an indeterminate reading and an additional unrelated device are not (but an ambiguous reading still blocks the NEXT GO). Recovery never starts audio. An explicit stereo audition route (spec §8.11.8, ADR 0024 Proposed) is not implemented and never relaxes this rejection.

## Gain and headroom

Three gains are distinct and never merged: the pinned normalisation gain (`PreparedAsset.pinned_gain_db`, the store's attenuation-only `PinnedGain`), the authored layer gain (`LayerSpec.gain_db`, attenuation-only, -60 dB validation limit reused from `cue.normalization`) and any temporary audition level (not stored; not part of V5). The **effective gain is their sum, applied once** (`CuePlan.effective_gain`; the simulated backend computes the multiplier once per layer). Nothing amplifies. Channel placement already encoded in a rendered stem is preserved: left and right are never swapped, summed or panned. Headroom: for each bus the worst-case combined peak of every set of layers that can sound together (peaks add arithmetically, an indefinite layer never ends, an end precedes a start on one frame) must not exceed the bus ceiling (`-2 dBTP`, the accepted normalisation ceiling); an unmeasured peak is `HEADROOM_UNVERIFIED`. No limiter, compressor, normalisation or makeup gain exists.

## STOP, abort, failure and acknowledgements

`SimulatedPlayback` maps the scheduler to the unchanged `PreparedCueEngine`: GO is admitted first (refusal leaves the engine untouched; GO while PLAYING, STOPPING, ERROR or with unconfirmed silence is ignored and nothing is queued), `started` follows the frame-0 starts, natural completion sends `ended` (armed, never played), settlement after STOP sends `stopped` (finite: re-arm) or `released` (operator-ended: arm next). A second STOP returns the engine's `abort` intent: the scheduler cancels every pending start and marks every sounding layer for silencing at once, but **termination is reported only on the backend acknowledgement** (`abort_acknowledged` → `aborted` → the interrupted cue is re-armed). An acknowledgement missing past the bound (`expire`) is `cue_failed`: the engine is in ERROR with `termination_unconfirmed`, GO, navigation and sequence replacement stay refused, and only a late acknowledgement confirms silence. A required layer that fails to start or release (`fail`, or the executor refusing) fails the **whole** cue: every layer is silenced, nothing advances, nothing restarts. If the failure-time silence cannot be confirmed, the next GO is refused. Late events from an older instance are fenced by the engine's generation and the older instance is not retained.

## Integrity contracts (PR #41 remediation F01 to F06)

**Ordering authority (F01).** The documented same-frame order is END < COMMAND < SEAM < START, defined once by the scheduler. Before any operator-facing action (STOP, GO, navigation, device change) the driver calls `settle_ends(now)`, which processes everything before `now` and the END-phase events at `now`, and delivers those events to the engine first. A STOP that coincides with a natural end or a release end therefore finds the cue already complete or settled: the engine is armed, never stopped, and the command is not applied to the newly armed next cue. A command for an instance the scheduler considers finished while the engine is still active is a visible lifecycle error with unconfirmed silence, never a silent deadlock. Terminal events are not blindly accepted in STOPPING; generation fencing, abort acknowledgement and normal release are unchanged.

**Silence invariant (F02).** One authority: the engine's `termination_unconfirmed`. Any error reported with `unconfirmed=True` (start failure, release failure, device loss, abort timeout, whenever silence cannot be established) carries the protection of a failed abort: no GO, no sequence replacement, no navigation or reset, the unresolved generation retained, and an ordinary error acknowledgement (STOP) does nothing. Only an `aborted` acknowledgement for that exact generation, accepted by the engine, confirms silence; a stale, duplicate, wrongly typed or unowed acknowledgement changes nothing in engine or simulator. The simulator keeps no competing flag (`silence_confirmed` reads the engine). An error with confirmed silence is unchanged and acknowledged by STOP. The legacy single-file path never passes `unconfirmed`.

**Cue identity and termination (F03).** `validate_plan` reuses the domain invariants (`Library._cue_violations`, including termination against layer extents) rather than restating them, plus duplicate prepared assets, unknown or malformed extents and a controlled MALFORMED violation for any other malformed structure (never a Python exception). `go()` additionally requires the plan's cue id, termination and STOP completion policy to equal the engine's armed cue, so a plan stored under the wrong key cannot play. The explicit authored STOP completion policy of spec 6.2 is carried by `SimCue.stop_completion` and `CuePlan.stop_completion` (`rearm_same`, `arm_next`, or `None` for the kind's default); a hard abort always re-arms the interrupted cue. **No persistence-format change**: persisting the policy and the layer schedules remains a later deliverable (the same one that lets a composite cue be published ready to play).

**Device identity (F04).** `admit` requires `profile.stable_id` to equal the selected interface (`PROFILE_IDENTITY_MISMATCH`), a selected interface that is among the discovered ones, and then the bus, rate, channel and verification checks. A profile supplied under another interface's key is never borrowed. No hardware-selection mechanism exists or was invented.

**Assets and headroom (F05).** `bind_assets` is the admission boundary for execution material, applied by `go()` and `AuthoredPreview.play()` before any state change and by `SimulatedSession` itself: `assets_match` (identity and digest of the immutable domain assets), a payload present for every layer's asset and bound to the prepared asset's digest, equal finite left and right sample sequences of exactly the prepared frame count, and an actual peak not above the declared peak on which headroom was admitted. It returns an immutable `BoundAssets` copy; playback reads only that copy, so later mutation or removal in the caller's mapping cannot reach it. A failure refuses GO with no state change, no session and no partial sound; no layer is omitted and no limiter is added. A physical backend's admission must guarantee the same: verify the real bytes against the digest, decode to the prepared format and check measured peak against the declared peak. The synthetic digest binding here is a fixture binding, not hashing.

**Bounds (F06).** At most one live command per kind (stop, abort, fail) exists, the earliest standing; superseded commands and retimed starts are compacted when the queue exceeds `2 x layers + 8`, so the queue is bounded by the layer count whatever the retiming or flooding, and STOP or abort can never be starved. `run_until(..., sink=)` and `SimulatedPlayback.advance(collect=False)` stream events so a large advance builds no list. `SimulatedPlayback.log` keeps every operational event of the current instance plus the most recent 256 seams (`seams_dropped` counts the rest); a caller needing a complete trace collects the returned events (test-only). No meaningful operational event is dropped. `retime_pending_start` is unchanged (the V5T seam).

## Final admission boundary (PR #41 F07 to F10)

The integrated boundary is one sequence in `SimulatedPlayback.go`: resolve the armed cue; validate the plan's identity, termination and STOP policy against it; `admit_execution` validates the plan, the device identity and route, and the execution material, returning the **admitted route** (`Admission.route`) and the **admitted `BoundAssets` snapshot**; prepare the session from exactly those two objects (the caller's mapping and the profile are never read again); only then commit the lifecycle transition (`engine.command('go')`), attach the committed generation, and execute through the scheduler. A refusal or a preparation failure leaves the engine, generation and session untouched. A failure after the commit (a delivery or an executor advance failing) is handled by `SimulatedSession.abandon`, which finishes the instance as failed without re-running anything that may have failed, silences the simulated output and leaves silence **owed in both authorities** (`session.unconfirmed` and the engine's `termination_unconfirmed`, the error text keeps the original failure); only the generation-matched late acknowledgement clears it, after which the explicit error acknowledgement and a deliberate GO behave as for any error. A preparation failure before the commit (any exception) refuses GO and changes neither lifecycle, generation nor an existing session; authored preview likewise reports `EXECUTION_PREPARATION_FAILED` and holds no session. Nothing is half-started and silence is never manufactured. `AuthoredPreview.play` follows the same sequence.

**Command boundary (F07).** `SimulatedPlayback.command` is the operator boundary: `go` and `stop` are the integrated `go` and `stop` (admission, scheduler and lifecycle together; STOP and abort always reach the session), `next`, `previous` and `reset` run after the END-before-COMMAND ordering step, and any other name mutates nothing. No method commands the engine around it (a test pins the three engine call sites). The engine object itself remains a public lifecycle value used directly by tests; a production integration must hand operators only this boundary.

**Immutable route (F09).** A profile's bus mapping must be strictly nested tuples of integers: a list or other mutable or malformed nesting is `PROFILE_INVALID` (not trusted, not silently copied). The backend uses only the canonical route in the admission.

**Structured failure (F10).** `Event.cause` on `cue_failed` is `failure`, `abort_failure` or `abort_timeout`; the simulator decides silence from the cause and the fault facts, never from the `detail` wording, which is diagnostics only. A plain failure is confirmed silent unless the backend cannot stop; a failure while aborting or an abort timeout stays unconfirmed until the engine accepts the acknowledgement for that generation.

## Remaining limitations

Persistence of layer schedules and the STOP completion policy; the late-start policy, per-layer time map and seam rounding (V5T); any physical backend, real asset hashing or decoding, and every physical row (A07, A10, A11, A12, A35, A13) remain open and NOT RUN.

## Simulation boundaries

The simulated backend renders only small synthetic stereo assets deterministically from the scheduler's events. It uses no ALSA, mpv, USB device, network, file, thread, music library or synthesis engine (`tests/test_schedule_isolation.py`), is not a production backend and proves nothing about a real device. The fade curve is a **linear reference ramp**, approved by the owner as the simulated reference only (OD-V5-1; no production curve is selected, listening qualification A10 is separate and NOT RUN). Development-container measurements (`tests` plus the figures in the pull request) are not OptiPlex qualification: 64 simulated layers over ten simulated hours produced about 2.3 x 10^5 events in about 1.5 s of container CPU with a queue of 64 and under 100 KiB of traced allocation; this says the algorithm is bounded, not that any workload is safe on the appliance.

## Seams for later waves (no code beyond the V5 contract)

* **V5T (adaptive timing).** The timeline stays the physical sample clock. A musically relative start is a frame resolved by a later timing layer; `CueScheduler.retime_pending_start` is the one seam the scheduler offers (no production caller; I33 prototype only). Open for V5T: the late-start policy when a revised clock has already passed a start, the per-layer time map for adaptive loops (the analytic seam helpers assume ratio 1) and the rounding rule for non-integral stretched seams. See [INVESTIGATIONS-I33](INVESTIGATIONS-I33.md).
* **V6 (physical backend).** A backend consumes the scheduler's events and the admitted profile's channel map, executes starts, releases and the hard abort on one device clock, and must report `started`, release completion and the abort acknowledgement within the plan's bounds. It must demonstrate parity with this contract and the legacy path, and produce physical verification only through a dated acceptance record. Choosing it is ADR 0029.
* **IC1 (authored preview).** `AuthoredPreview` already runs a draft-like immutable arrangement on this scheduler and backend without engine, store, setlist or build; V7 supplies the real draft arrangements and sessions, after which IC1 integrates them. IC1 is **not** complete.

## V5T timing seams

The adaptive timing extension (shared clock, per-layer time maps, failure table) is documented in [MUSICAL-TIMING](MUSICAL-TIMING.md). It reaches this scheduler only through named seams; free-running traces are unchanged.
