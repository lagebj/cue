# Physical multichannel playback investigation (V6 preparation, I01 to I05)

Status 2026-12-29: **investigation and preparation, software and null-device evidence only. No backend is selected. ADR 0029 is Proposed and stays Proposed. No physical investigation has been run: I01 to I05 are NOT RUN on hardware.** V6 is not complete.

Governing documents: [ADR 0029](adr/0029-physical-multichannel-playback-backend.md) (Proposed), [ADR 0019](adr/0019-logical-buses-device-profiles-and-composite-scheduling.md) (Accepted: the contract any backend must satisfy), [ADR 0018](adr/0018-cue-termination-and-advancement-semantics.md), [ADR 0001](adr/0001-one-mpv-process-per-playback-session.md) and [ADR 0013](adr/0013-automatic-usb-audio-interface-selection.md) (the deployed stereo path, unchanged), [ADR 0025](adr/0025-workload-isolation-requirements.md) (Proposed), [SCHEDULING](SCHEDULING.md), [MUSICAL-TIMING](MUSICAL-TIMING.md), [INVESTIGATIONS](INVESTIGATIONS.md) (I01 to I05), [V2-QUALIFICATION](V2-QUALIFICATION.md). Operator procedure: [PHYSICAL-PLAYBACK-RUNBOOK](PHYSICAL-PLAYBACK-RUNBOOK.md).

## 1. What this change is, and is not

It delivers the preparation that lets the owner (or an operator) collect the evidence ADR 0029 needs: a comparison of backend candidates, reproducible investigation tooling, a narrow executor seam on the existing V5 lifecycle, software tests, and a runbook. It **does not** select or enable a backend, does not change the deployed path, `PLAYBACK_CAPABILITIES` (still only `legacy_cue`), any YAML key, the V1 baseline tag or any appliance.

Non-negotiable invariants preserved from PR 41 and PR 42 (and re-tested against the experimental output path in `tests/test_physical_playback.py`): boot, recovery and reconnection never start audio; one GO plays one cue; no silent device or route substitution (no default device, no downmix, no mirroring of an unavailable bus); no autonomous advancement after a failure; STOP does not depend on the timing path; pending starts are cancelled when termination owns the cue; silence is never claimed because a software state says playback ended; unconfirmed silence prevents another GO.

### Evidence classes

Every statement below carries one of these classes. Only classes 4 to 6 can support a hardware qualification, and none has been performed.

| # | Class | Meaning | Status in this change |
|---|---|---|---|
| 1 | Software-only | pure logic on synthetic fixtures | done (tests) |
| 2 | Simulated or null-device | fake device with fault injection; ALSA `null` PCM through the real libasound; the container has no sound hardware | done, labelled |
| 3 | Real device enumeration | `discover` on the OptiPlex with a real interface connected | **NOT RUN** |
| 4 | Physical output verification | an operator or instrument confirms which jack sounded; loopback or external alignment | **NOT RUN** |
| 5 | Long-run physical qualification | 60 minutes and repeated GO/STOP on the real interface | **NOT RUN** |
| 6 | Operator listening and acceptance | by ear, recorded in ACCEPTANCE | **NOT RUN** |

## 2. Integration architecture (what was reused, what was added)

**Reused unchanged:** `CueScheduler` (the one scheduler), `PreparedCueEngine` (ADR 0018 lifecycle), `admit()` and `DeviceProfile` (routing admission before any sound), `bind_assets` (immutable asset snapshot), `SimulatedBackend.render` (the single place where authored and pinned gain is applied, once, and where release ramps and outros are rendered), `AudioStatus` (the four discovery outcomes).

**Two narrow seams added to `cue/schedule/sim.py`** (no new state, no policy): `SimulatedPlayback.report_failure(reason)` (an executor reports a failure it observed; `audio_changed` now uses it) and `SimulatedPlayback.acknowledge_abort()` over `SimulatedSession.acknowledge_abort()` (an executor acknowledges an owed hard abort only when its device confirmed it). `tests/test_schedule_executor_seams.py` (9 tests). Everything else in `cue/schedule/` is unchanged and still imports nothing outside the standard library and the existing pure contracts.

**Isolated experimental package `experiments/physical_playback/`** (standard library plus `ctypes` to the system libasound; never imported by `cue/`, never packaged or deployed; `tests/test_physical_isolation.py`):

| Module | Purpose | Investigation |
|---|---|---|
| `discovery.py` | read-only `/proc/asound` and sysfs reading, identity strength, same-model groups, snapshot comparison, explicit selection, conversion to the existing `AudioStatus` | I02 |
| `signals.py`, `pcm.py` | bounded synthetic test signals with channel identity by burst count; interleaving; no clipping | I03 |
| `mapping.py` | the channel test plan, evaluation of operator observations, candidate profile | I03 |
| `output.py` | `OutputDevice` boundary; `FakeOutput` (fault injection); `AlsaOutput` (ctypes, strict `hw:` targets, non-blocking with a bounded wait) | I01, I05 |
| `playback.py` | `PhysicalPlayback`: block pump over the existing lifecycle; failure, drop and silence confirmation come from the device | I01, I05 |
| `scenario.py`, `runner.py`, `measure.py`, `bench.py` | the two-bus marker cue, scenarios, alignment and drift analysis (digital, loopback, external), CPU benchmark and bounded-memory soak | I01, I04, I05 |
| `safety.py`, `__main__.py` | arming, scratch-only output, the command line | all |

**Why this is not a second scheduler.** The pump calls `SimulatedPlayback.advance` for exactly the block it is about to render; the scheduler alone decides every event frame; `backend.render` produces the samples; the pump interleaves and writes. A physical executor that diverged from the simulated one would be two behaviour contracts (ADR 0029 consequences); here the contract is one code path with a different sink.

**Required configuration of the lifecycle for a physical executor.** The simulated engine presumes silence (`Faults.abort_ack_delay=0`, `stop_all_fails=False`). `PhysicalPlayback` refuses to run unless those presumptions are off (`abort_ack_delay=None`, `stop_all_fails=True`): every abort acknowledgement and every late confirmation of silence then comes from the device's own answer to `drop()`.

**Seams that remain for a real V6 implementation (recorded in ROADMAP):** per-layer start/release failure reporting from a real executor (the simulated `Faults.fail_start/fail_release` hooks); an executor-neutral name for the reference renderer (it is named `Simulated*` today); persistence of the verified device profile and its backend identity (no schema was introduced); prepared-show activation of composite cues (V4/V5 integration, outside this work).

## 3. Backend candidates

Evaluated against the existing contract. Cell legend: **A** analysed (reasoned from documented behaviour, not demonstrated here); **S** software-measured in the container; **N** null-device evidence; **H** needs hardware (NOT RUN).

| Criterion | A. mpv/ALSA, one process per layer or stream | B. One multichannel PCM stream, bounded software mixer driven by the scheduler (the experimental path) | C. Pre-rendered multichannel PCM through one stream |
|---|---|---|---|
| Synchronised playback across channels | Separate processes cannot share a start frame; two `hw:` opens of one USB device are expected to be exclusive (ALSA `hw` is not shared), so separate sessions would need a sharing plugin (dmix/route), i.e. changed ALSA configuration. **A, H** | One `snd_pcm_writei` stream: every channel is in the same frame. Alignment is by construction; the interface's own converters are the remaining unknown. **S, N, H** | Same as B. **A** |
| One authoritative sample-frame timeline | No: each process has its own clock and start latency, controlled by JSON IPC over milliseconds. **A** | Yes: the scheduler's frame counter; the device's `delay` gives the audible offset. **S** | Yes, but fixed at render time. **A** |
| Independent logical stereo buses | Only through one mpv holding all channels (`--lavfi-complex` pan graph). A trial on ALSA `null`: three 4-channel graph attempts were negotiated down to **stereo** by mpv; 4 channels appeared only with `--alsa-ignore-chmap`. 4-channel mpv output cannot be assumed; its channel order follows mpv's layout mapping, not Cue's bus map. **N** | Yes: the admitted route places each bus on its own device channels; unrouted channels are exact digital zero. **S** | Yes (baked in). **A** |
| Independent layer starts, offsets, gain, release | Start offsets only by filter delay baked into a graph; release at an arbitrary scheduler frame is not available (volume/IPC commands). **A** | Yes: every event frame comes from the scheduler; gain applied once; release ramp or authored outro rendered by the same backend. **S** | Only if all start frames and releases are known when rendering; STOP-triggered release at an arbitrary frame is not possible without cutting. **A** |
| Deterministic loop seams, intro-loop-outro | mpv gapless looping is not frame-contracted. **A** | Seams are scheduler frames (existing V5 tests); the pump adds nothing. **S** | Exact for finite known loops; an until-stop loop must be rendered to a length or looped in software, so it needs B anyway. **A** |
| Natural completion, operator-ended cues | End-of-file events by IPC, not tied to a frame. **A** | Scheduler completion; the queue depth is then drained and checked (`finish`). **S** | Completion at the rendered length. **A** |
| STOP latency and acknowledgement | Process kill or IPC: ms to tens of ms, no frame accuracy; silence by process exit (the deployed path). **A** | Release starts at the render head; the audible offset is the device queue depth (block size times queue blocks, plus the driver buffer). Hard abort drops the device queue and is acknowledged only if the driver reports it. **S, N, H** for the real numbers | Cut-and-fade of the rendered stream; the queue still plays out unless dropped. **A** |
| Device disconnect, failure, recovery | Process exit is the signal (current behaviour). **A** | `write` errors (`ENODEV`, `EIO`, stall) are whole-cue failures; silence is confirmed only by a device that answers `drop()`; a lost device cannot, so silence stays unconfirmed and GO stays refused. Reconnection starts nothing. **S** | Same executor logic. **A** |
| Buffering, underrun and xrun | Hidden inside mpv/ALSA. **A** | Explicit, counted. An underrun is a controlled whole-cue failure (policy `fail`); resynchronising after an xrun is **not** implemented because the discontinuity it introduces is exactly what I04 must measure first. **S, H** | A prepared buffer needs a similar guard. **A** |
| Format conversion and resampling | `plughw` converts silently (current stereo path relies on it). **A** | `hw:` strict by default; rate, channels and format are requested exactly and compared with the grant; a differing grant is refused, never converted. Resampling stays offline (assets are prepared at the cue rate). **N** | Offline. **A** |
| Bounded memory and CPU | One process per layer. **A** | One block in flight, fixed queue; state is counters. CPU: the pure-Python reference renderer measured below. **S, H** | Memory proportional to cue length (a 60 minute 4-channel S32 file is 2.7 GB): needs a bound. **A** |
| Debian 13 / OptiPlex | In use today. | libasound is already a dependency of mpv; no new package (`ctypes` binding). **N, H** | Same. |
| Headless, offline | Yes. | Yes. | Yes. |
| Dependencies and licence | none new | none new in the experimental binding; a native mixing helper or numpy would be a new dependency and needs an ADR | none new |
| Future qualified adaptive playback | Cannot do bounded time-varying adaptation per layer. | The block pump is where a bounded stretcher could sit later (V6T4c), under the same scheduler. | Cannot adapt. |

**Additional alternatives, considered and not pursued.** (D) A sound server (PipeWire or JACK): would give a shared graph clock but adds a resident daemon and configuration surface to an appliance that has none, and puts a second routing authority between the profile and the jacks. Only worth reopening if B fails I01 for a reason a server fixes. (E) GStreamer or ffmpeg as a mixer: powerful, but a process-and-pipeline model whose frame-exact STOP and per-layer failure semantics would again have to be adapted to the scheduler.

### CPU of the reference renderer (software evidence, class 2; **not** an OptiPlex measurement)

The reference renderer is a correctness oracle written for clarity. Measured in the devcontainer (aarch64 Linux, Python 3.13.5; fake output; two buses; 256-frame blocks at 48 kHz; one run each):

| Layers | Audio seconds produced per CPU second | Longest block | Block budget | Deadline misses |
|---|---|---|---|---|
| 1 | 20.3 | 0.32 ms | 5.33 ms | 0 |
| 2 | 11.7 | 0.52 ms | 5.33 ms | 0 |
| 4 | 6.3 | 0.95 ms | 5.33 ms | 0 |
| 8 | 3.1 | 2.97 ms | 5.33 ms | 0 |
| 16 | 1.5 | 4.85 ms | 5.33 ms | 0 |

Cost grows linearly with layers. By extrapolation (not measured) the V5 plan limit of 64 layers would run at about 0.4 times real time in this renderer. **Finding:** a real backend needs an explicit, qualified layer budget (and likely native or vectorised mixing for more than a handful of layers); the figures must be re-measured on the OptiPlex (`python3 -m experiments.physical_playback bench`). Single-core saturation is a real risk and belongs in V6T0 (section 9).

A 600 s **digital** soak on the fake device (`soak --seconds 600`, bounded memory, 57 s of CPU): 6000 marker pulses on each of the four channels, every onset at exactly its authored frame (maximum deviation 0 frames, drift 0 ppm), no deadline miss, clean STOP, silence confirmed by the (fake) device. This proves scheduler, renderer and pump over a long span and nothing about any interface (evidence class `digital`).

## 4. Recommendation (investigation direction, not a selection)

**Pursue candidate B as the primary candidate for the I01 to I05 hardware run**: one multichannel PCM stream opened on an explicit `hw:` target, fed by a bounded block mixer that consumes the existing scheduler; **C** only as a fallback shape for composite cues whose every start, loop count and release is authored in advance (it cannot honour STOP at an arbitrary frame without cutting, nor until-stop loops without B's looping); **A** is retained as the production baseline for the stereo USB-only workflow ("The USB-only mpv + ALSA path is retained until parity is demonstrated", ADR 0029) and is not a composite candidate.

This is a direction because the decisive facts are physical: that one `hw:` stream on a real class-compliant interface starts all channels together and keeps them aligned for 60 minutes (I01, I04); that the device profile maps buses to jacks as verified for **this backend path** (I03; see the mpv channel-map finding: a mapping is verified for a device **and** the way it is addressed, so the profile must record the backend identity); that xrun and device-loss behave as the failure semantics require (I01); and that mixing fits the CPU budget on the OptiPlex (section 3). Until those exist ADR 0029 cannot be accepted, and an experimental adapter's existence selects nothing.

### Evidence still needed before a selection can be made

1. I02 on the OptiPlex with each candidate interface: identity stable across reboot and port, reported versus opened capabilities.
2. I03 for the four-output interface through the backend path under test: every channel individually on exactly one jack, no mirroring, silence elsewhere, including the interface's own mixer and headphone routing.
3. I01: 60 minutes, repeated GO and STOP, device disappearance during playback, backend startup errors and underrun behaviour with counted xruns.
4. I04: relative start alignment and drift between buses by loopback or external measurement, within one block and at most 1 ms (the established target, no new threshold), including after underrun or recovery and across loop boundaries.
5. I05: STOP-to-silence and release latency, STOP at and around loop seams, abort acknowledgement, with listening confirmation of the release curve (the A13-style listening stays separate).
6. CPU, memory and worst block time on the OptiPlex at the intended layer count with USB playback and the HID and display paths running (V6T0 input).
7. Parity: that the production stereo workflow behaves identically on the new path before it could replace mpv (never decided here).

## 5. Investigation records

Fields per investigation: Question, Candidate, Environment, Procedure, Actual observations, Evidence, Conclusion, Remaining unknowns, Hardware still required. "Actual observations" lists only what was run.

### I02 Device discovery and identity

- **Question.** How are the capabilities (channels, rates, formats) and a stable identity of a replaceable USB interface discovered reliably without opening or sounding it?
- **Candidate.** `discovery.py` (kernel text only), compared with the existing `cue.audio` ADR 0013 discovery, whose card-id vocabulary it reuses.
- **Environment.** Devcontainer: no `/proc/asound`. Fixture trees written in the layout of the kernel's USB audio driver. The OptiPlex was not accessed.
- **Procedure.** `python3 -m experiments.physical_playback discover --out <scratch file>` (silent, opens no stream); `compare` for reboot, port and replug differences. The runbook gives the on-appliance procedure.
- **Actual observations.** Fixture results only (class 1): reported channels, rates, formats and channel map are read from the playback section only; a missing stream description leaves everything UNKNOWN and says so; a missing serial weakens identity from `serial` to `port` and is reported; identical models are reported as a same-model group and refuse selection without a stated port path or serial; an unreadable tree is INDETERMINATE (never an empty list); a substream reported open is shown as contention; the reader writes nothing; a different device under the same ALSA id is an identity change. Cards, hardware identities and kernel text were synthetic.
- **Evidence.** `tests/test_physical_discovery.py` (21 tests, SIMULATED).
- **Conclusion.** The tooling is ready to run. Nothing is concluded about any interface.
- **Remaining unknowns.** Whether the candidate interfaces report a serial; whether their ALSA id is stable across ports and reboots; what the kernel text reports for each (the iD4 historically reported 4 channels S32_LE at 44.1 to 96 kHz on raw `hw:`, see ACCEPTANCE row 4; the UMC1820 is unrecorded); capabilities that only a stream open reveals stay unknown until opened.
- **Hardware.** Required (class 3).

### I03 Physical channel mapping

- **Question.** What is the channel-to-jack mapping, and can both buses be verified independently, without mirroring?
- **Candidate.** `signals.py`, `mapping.py`, `mapping-run` (interactive, operator-armed) and `mapping-evaluate` (silent).
- **Environment.** Software only so far.
- **Procedure.** Safety text, then one step per stream channel: a quiet (default -40 dBFS, never above -20 dBFS), short (at most 4 s) signal on exactly one channel, identified by its number of bursts; all other channels are exact digital zero; a final all-silent step. The operator types `SOUND` per step and names the jacks they heard in their own labels, and notes the interface mixer, monitor and phones settings. The evaluation names OK, MIRRORED, NOT_HEARD, WRONG_JACK, SILENCE_VIOLATED and INCOMPLETE and finds one jack answering two channels across steps.
- **Evidence that a record carries (second review, R02).** Each step records its own playback result, and a step is an observation only if its whole signal was submitted, the **device reported the drain finished**, there was no underrun, the stop was confirmed, and it was not skipped or interrupted: a discarded, failed or incomplete signal is never an observation, and the run stops at the first unexpected failure and keeps it in the record (exit 1; interrupted 130; incomplete 2). The interface mixer / monitor / phones note is **required**: a run without it is `not-verified`. A real two-bus run does not trust the record's summary flags: it reconstructs the plan from the stream and the bus map and refuses a record whose step identities are missing, duplicated or out of order, whose jacks are not exactly one per channel and distinct, whose silence step was not silent, whose playback results are missing or incomplete, whose flags contradict each other, whose stream provenance is not read back from a driver, or whose device identity, endpoint, access path or stream differ from what is observed now (the ALSA card number is never compared). Every reason is listed. What the machine can verify and what only the operator can attest are separated in the record and in the report: the **machine verifies** identity, endpoint, access path, stream, per-step playback and consistency; the **operator attests** which jack carried each channel and that the hardware mixer, monitor and phones settings are **still** as recorded (the tool cannot read them, so a real run shows the recorded note and requires the typed phrase `SETTINGS UNCHANGED`). The record remains an operator-observed candidate (`Verification.SIMULATED` profile), never physical qualification.
- **Actual observations.** Class 1 only (`tests/test_physical_signals_mapping.py`, 25 tests; `tests/test_physical_mapping_evidence.py`, 30): the signals are bounded and shaped; the plan and the evaluation behave as described; a complete record yields only an experiment-scope profile (`Verification.SIMULATED`) that PERFORMANCE admission still refuses (`MAPPING_UNVERIFIED`); an incomplete record yields `UNVERIFIED`; no code path produces `Verification.PHYSICAL`; a stereo-only profile refuses the second bus without mixing.
- **Conclusion.** Ready to run. `Verification.PHYSICAL` remains reserved for a dated acceptance record decided by the owner.
- **Remaining unknowns.** All physical facts. The mapping is only valid for the way the device was addressed (`hw:` stream of N channels at a stated format).
- **Hardware.** Required (class 4).

### I01 Synchronous multichannel playback

- **Question.** Can one process drive two stereo buses from one synchronised multichannel stream, with correct STOP, xrun and error behaviour?
- **Candidate.** B (section 3) through `PhysicalPlayback` and `AlsaOutput`; A and C are analysed, not exercised.
- **Environment.** Devcontainer: fake device and ALSA `null` PCM through libasound (unpaced, so timing means nothing). No hardware.
- **Procedure.** `play-test --scenario start-stop|abort|natural|underrun|device-loss --cycles N` on `null` (silent). On hardware the same command with `--device hw:CARD=<id>,DEV=<n> --operator-armed`; the 60-minute procedure is in the runbook (repeated GO and STOP, device disappearance, underrun) with the digital `soak` as the software control run.
- **Actual observations.** Software and null-device (classes 1 and 2): two buses on separate channels; offsets exact to the frame; repeated GO and STOP stay consistent and bounded; startup failure, device loss (silence unconfirmed, GO refused, reconnection starts nothing, only a device that answers `drop()` can confirm), underrun and stalled write (whole-cue failure), a differing grant (refused) and out-of-range samples (refused, not clipped) are handled as described; the ctypes binding opens, writes, reports delay and drops on ALSA `null`; a nonexistent card is refused with nothing else tried; `default` is refused before libasound is called. mpv trial on `null` as recorded in section 3. Digital soak 600 s as in section 3.
- **Evidence.** `tests/test_physical_playback.py` (37), `tests/test_physical_output.py` (11), `tests/test_physical_cli.py` (16), `tests/test_schedule_executor_seams.py` (9).
- **Conclusion.** The executor is correct against the simulated contract and bounded. Synchronisation and failure behaviour on a real interface are unknown.
- **Remaining unknowns.** Everything physical: start alignment, xrun count, real error codes on USB unplug (`ENODEV`/`EIO`/`ESHUTDOWN` mapping is by documented ALSA behaviour), whether a USB device that disappears makes `drop()` fail or hang, and whether two opens of one `hw:` device are refused as expected.
- **Hardware.** Required (class 5).

### I04 Alignment and drift

- **Question.** Does one shared playback clock keep layer offsets aligned (target within one block and no more than 1 ms) over long loops without drift?
- **Candidate.** B.
- **Environment.** Digital only so far.
- **Procedure.** The marker cue (`scenario.py`) has pulses at authored arithmetic positions on all four channels, bus B offset by a fixed frame count. `analyse` reads a capture (WAV, streamed in bounded chunks, so an hour is fine) and reports per channel: onsets, deviation from the authored frame, maximum deviation, drift in frames per second and ppm, relative start in frames and ms, and whether everything is within `min(block, 1 ms)`. The caller declares the evidence class (`digital`, `loopback`, `external`); the cue start in the capture is an explicit calibrated `--offset-frames` or an estimate that makes the absolute test not assessed. Channels must agree with each other at every marker; missing or extra onsets, a truncated capture, one channel or one marker make the result inconclusive (section 9a). Second review (R03): the **effective cue origin is determined first** (stated, or estimated from the first markers) and **coverage is judged against it at both ends** for either kind of origin (the origin may not precede the start of the capture, and the capture must hold `origin + intended duration`); an impossible stated offset (negative, non-integer, at or beyond the end of the capture) is refused; without the capture length and the intended duration there is no verdict. Channels with different authored offsets can hold different numbers of markers: marker *k* of each channel is compared with marker *k* of the others (the same authored cycle), a marker with no partner is **listed** (`unpaired_markers`) and still held to the stability and absolute tests, and the report states the compared pair count. The expectation file is validated completely (schema, rate, duration, layout, block size, canonical channel identities inside the layout, strictly increasing markers inside the span, bounded count) and a capture-channel map must be one-to-one and complete. An estimated origin is reported as `relative alignment and stability ONLY`: absolute alignment is never claimed from an offset estimated from the observations it judges.
- **Actual observations.** Digital only: exact (0 frames, 0 ppm) over 600 s and in every scenario; the analysis itself is tested for tolerance edges, drift detection (+100 ppm detected within 8), relative offsets, inconclusive captures, streaming equal to batch for any chunking, and bounded memory.
- **Conclusion.** A correctly aligned generated buffer is not proof of physical alignment (it does not include the interface, its converters, the cable or the loopback path); this stays an explicit hardware gate.
- **Remaining unknowns.** Physical start alignment, drift against the device clock, behaviour across loop boundaries and after underrun or recovery on the real stream. Whether the USB device clock and the process clock drift apart is exactly what a long write loop measures through the device's `delay`; the tooling counts `max_delay_frames` and deadline misses but a drift estimate from `delay` was not implemented.
- **Hardware.** Required (classes 4 and 5): loopback or an external measurement.

### I05 Looping, release and STOP

- **Question.** Can looping and release be deterministic: seam, intro-loop-outro, STOP near a seam, bounded release? And how long after a STOP does the output actually fall silent?
- **Candidate.** B reusing the V5 scheduler unchanged.
- **Environment.** Software and null-device. **NOT RUN on hardware.**
- **Procedure.** The V5 suites (`test_schedule_*`) cover one-shot, finite and until-stop loops, intro-loop-outro, authored release, pending starts, natural completion, failure during release and abort; the physical tests drive the same lifecycle through the output path and check the rendered result: linear release ramp (the OD-V5-1 reference) arriving at the device sample for sample from the release frame; pending layers cancelled when STOP owns the cue and never sounding; abort acknowledged only on a device-confirmed drop and failing unconfirmed at the abort bound otherwise; natural completion arming without starting the next cue and without writing more; GO refused while the previous instance is still draining.
- **Measurement method (second review, R04).** The sparse **marker** cue is right for alignment and drift and wrong for the end of a sound (its own silences look like a release), so release uses a separate, original, **continuous tone** (`scenario.release_cue`: 1 kHz on bus A, 1.5 kHz on bus B, a whole number of cycles per loop so there is no seam artefact, about -26 dBFS after the authored -6 dB gain, operator-ended; selected with `play-test --signal tone`, start-stop and abort scenarios). Every STOP is recorded in the play-test report on the **scheduler / stream timeline** and the facts are kept in three groups: *scheduler* (cue frame of the STOP command, of release initiation, of the end of the release, the final submitted frame), *software* (host monotonic time of the STOP call and of the first block carrying the release: the **command processing latency**) and *device* (queue frames at STOP as the driver reports them: the **buffered output latency**; when the drain finished and when the driver confirmed termination: the **driver-confirmed termination**). The model `predicted_stop_to_silence_frames` is the queued frames plus the authored release (an abort: zero). The **physical STOP-to-silence** is measured by `release-analyse` from a loopback or external capture of the same run: the tone's own onset in the capture anchors cue frame 0 (so the converter and path latency, which is the same at the onset and at the end, cancels), the STOP is placed at `submitted - queued` frames after it, and the last frame above each of -30, -40, -50 and -60 dBFS gives the audible end per channel in frames and ms, with its difference from the model. No acceptance threshold is applied.
- **What this establishes and what it does not.** *Establishes:* how long after the stream timeline's STOP the tone stayed audible above each level; whether that agrees with the driver-reported queue plus the authored release; whether an abort silences the output where the driver claimed. *Does not establish (and stays NOT RUN):* the delay between a physical key press (or any controller event) and the software receiving the command, because the tool issues the command itself; wall-clock STOP-to-silence independent of the stream timeline, because the capture clock and the host clock are not correlated (it needs a STOP indicator recorded by the capture itself, for example the key contact on a spare capture channel, which this tooling and the planned equipment do not provide); any judgement of how the release sounds (the listening acceptance is separate); any device other than the one in the loop.
- **Actual observations.** Class 1 and 2 as above. **Latency, measured only digitally and structurally:** a STOP takes effect at the render head; the audible start of the release is later by the frames already queued: at most `queue_blocks * block` frames in the pump (768 frames, 16 ms at 48 kHz with the defaults) plus the driver buffer; the report records the device's queue depth at each STOP and the timeline above (`tests/test_physical_release.py`, 24: the tone is continuous, seamless and below the ceiling; the timeline's scheduler, software and device facts; `release-analyse` on synthetic captures built from the run's own timeline gives zero difference at the end of the ramp, a positive difference when the device holds the sound longer, the same result for any capture lead, and inconclusive results with their reason).
- **Conclusion.** Semantics are preserved with no backend-specific replacement of the accepted state machine. Worst-case STOP-to-silence on real hardware is unknown.
- **Remaining unknowns.** Real queue depth and USB buffering, drop latency, release confirmed by listening, behaviour of STOP exactly at a seam on the real clock, the release curve (OD-V5-1: linear reference only), and the key-press-to-command and wall-clock parts named above.
- **Hardware.** Required (classes 4 to 6).

## 7. Physical failure and safety semantics (summary)

| Situation | Behaviour (all tested on fake or null devices) |
|---|---|
| Open fails, device absent, busy or format refused | `DeviceUnavailable`; nothing starts; GO refused `OUTPUT_NOT_OPEN` |
| Granted rate, channels or format differ | closed and refused (`ParametersMismatch`); no conversion |
| Unverified or unadmittable routing | refused before audio with the V5 stable codes |
| Underrun, stalled write, write error, out-of-range sample | whole-cue failure; device `drop()`; silence confirmed only if the device reports the drop |
| Device lost | whole-cue failure; `drop()` cannot be confirmed; silence stays owed; GO refused; reconnection starts nothing. A later confirmation is made on the reopened device by an explicit operator call; the tool cannot prove it is the same hardware, so the operator attests identity (I02 `compare`) first |
| Abort | acknowledged only by a confirmed drop; otherwise fails unconfirmed at the bound |
| Natural completion | distinct facts, never conflated (`end_facts()`): the scheduler is exhausted; the final block was submitted; the device **drain** was started; the device **reported the drain finished**; an underrun was seen; the driver confirmed the stop; the executor acknowledged the end. The engine hears `ended` (or `stopped`/`released` after STOP) only at the last, when the device reported the drain finished **and** the driver confirmed the stop. A failure of the final block, an XRUN, a failed wait or delay query, a drain the device refuses, a drain that never finishes and a refused stop are an **error with silence owed**, never a completion; GO is refused meanwhile (`OUTPUT_STILL_DRAINING`, `OUTPUT_QUEUE_UNKNOWN`) |
| Underrun at any point (write, wait, depth query, drain start, drain) | `Underrun`, counted **once per XRUN event** whichever operation saw it; whole-cue failure; **a dry buffer is never drain evidence**; a later successful `drop()` can confirm that the stream is stopped (driver-confirmed termination, silence owed discharged) but never makes the playback successful: the engine stays in `ERROR` and `played_out` stays false |
| STOP / release while the output only drains | STOP discards the queue; the end is acknowledged only if the device confirms the drop, otherwise error with silence owed |
| Late or stale acknowledgement | accepted only for the current generation and only when owed (`acknowledge_completion`, `late_silence_ack`, `acknowledge_abort`); stale, duplicate or unowed ones change nothing |
| Rendering, conversion or output exception (including an unexpected type) | one controlled whole-cue failure boundary; `KeyboardInterrupt` goes through `shutdown()` (termination requested, acknowledgement recorded, stream closed) |
| Write that makes no progress, persistent EAGAIN, trickle | zero frames written is **not** progress: a stall timeout (0.5 s) and a total deadline (2 s) per write; wait failures are device errors; nothing loops without bound |
| Write after a drop | refused by ALSA (`SETUP`); the stream lifecycle is explicit (below) and a new execution `prepare()`s first |
| Layer failure | the established whole-cue failure (OD-V5T-7 not implemented, section 8) |

## 8. Optional-layer failure isolation (OD-V5T-7)

OD-V5T-7 requires that an optional-layer executor failure not terminate the cue only where safe isolation of that layer is established, within admitted bounds, with the required silence acknowledgements known. **It is not implemented and is not claimed.** `LAYER_ISOLATION_SUPPORTED` is `False` and every layer failure is the controlled whole-cue failure (tested).

What a physical backend would have to provide to establish isolation: (1) a per-layer **mute that takes effect at a known frame** and is reported, which the single mixed stream can provide only for faults local to the mixer (a layer's source or renderer failing), because the layer's samples are produced inside the process; a device-level fault affects every layer and can never be isolated; (2) a **per-layer silence confirmation** (the next written block contains digital zero from that layer: digital evidence only, the device queue still holds earlier frames, so the layer is silent only after the queue depth has played out); (3) a plan whose fallback for the omitted layer is authored (OD-V5T-1); (4) a bound on the failing layer's work so the remaining layers still meet the block deadline. Candidate B can satisfy (1) to (4) for renderer-local faults; A and C cannot isolate a layer at all. Where isolation cannot be established the whole cue fails, as now.

## 9. Resource protection, V6T0 and ADR 0025

Bounded by construction in the experimental path: one block rendered and written at a time; a fixed device queue; counters and maxima instead of lists (`PumpStats`, `Counters`; failure reasons capped at 8); the lifecycle's own bounded diagnostics; a write that makes no progress for 0.5 s is an error, not a wait; nothing retries; the soak and the analysis use bounded memory. No creative worker, AI, synthesis, timing estimation or stretching was introduced.

Implications recorded for **V6T0** and **ADR 0025** (both unchanged and unaccepted; no physical workload isolation was qualified):

- The audio executor must run where a stalled or slow neighbour cannot delay a block: the 5.3 ms block budget of the measured configuration shows that a creative worker sharing a core could cause an underrun. Isolation by process, priority and CPU affinity is ADR 0025's mechanism question and must be verified on the OptiPlex under load and worker crash (A28, I14, I27).
- A layer budget is needed (section 3): the number of simultaneous layers an admitted cue may use must be derived from a measured per-layer cost on the OptiPlex, with headroom, and refused beyond it.
- STOP must not wait for the timing or any worker path (preserved); the pump has no dependency on one.
- Single-core saturation, worker stalls and underrun counts should become qualification measurements in V6T0, collected with the same `PumpStats` fields.

### Stream lifecycle (explicit)

`open → PREPARED → write → RUNNING → start_drain → DRAINING → (device finished) → SETUP → prepare → PREPARED …`; `drop` takes any state to `SETUP`; an underrun leaves `XRUN` (needs `drop` or `prepare`). The **end of a stream is an explicit device operation**: right after the final block is submitted the executor asks the device to drain (non-blocking `snd_pcm_drain`, `-EAGAIN` meaning under way) and the end counts as played out only when the device then reports the drain finished (state `SETUP`). A buffer that ran dry on its own (`XRUN`, `-EPIPE`) is an underrun, not a drain: a drain requested on a dry stream raises `Underrun`, the same `-EPIPE` from a write, a wait or a depth query raises `Underrun`, a failed wait raises (it is never a quiet false), a depth that cannot be read is unknown (never zero) and a lost device raises `DeviceLost`. After a finished drain the depth is read once more as a cross-check (a positive depth contradicts the drain and fails; an unreadable one is recorded as `unknown` and is not evidence either way). `go()` prepares the stream for a new execution only when the previous instance ended with confirmed termination and the depth read empty; a failed cue is never recovered and resumed. The mapping signals use the same discipline (`play_blocks`): prepare, submit every block (compared with the exact expected frame count), start the drain, wait (bounded) for the device to report it finished, then stop; the result reports `frames`, `submitted_all`, `drain_started`, `drained`, `underrun`, `stopped`, `interrupted`, `error` and `completed` (all of them true/false as they happened), and Ctrl-C drops and records a discarded signal.

## 9a. Remediation after the independent review of 2aca394 (PR 43)

| Finding | Root cause | Correction |
|---|---|---|
| F01 | the scheduler finishing was published as the cue finishing; the failure seam refused a failure after the scheduler was inactive; unknown queue depth and failed drop were treated as empty and confirmed | `SimulatedPlayback(executor_completion=True)` holds the terminal engine event until `acknowledge_completion`; `report_failure` is valid while the completion is held; the executor acknowledges only after a **read** empty queue and a **confirmed** stop; go refused while awaiting or unknown |
| F02 | the stream was dropped but never prepared; the CLI returned 0 after an unexpected failure; a zero-frame write refreshed the progress deadline | explicit lifecycle and `prepare()`; mapping signals played to their end; exit status 1/130 and no further cycles after a failure; stall and total deadlines |
| F03 | the real-device run built a synthetic default profile; `Granted` echoed the request | routing record bound to device identity, endpoint, access path, stream shape and mixer note; profile reused from the record; parameters read back with checked return values; unknown means not verified; client versus hardware properties labelled |
| F04 | the verdict judged each channel against the absolute tolerance only; the first marker only; an empty expectation or a truncated capture was not an error; capture frame 0 was taken as cue frame 0 | relative alignment at every marker, stability against the channel's first marker, stated or estimated cue offset, coverage and compatibility checks (below) |
| F05 | `abspath` instead of the resolved path | explicit operator scratch root, resolved containment, exclusive no-follow writes, early validation, free-space check |
| F06 | the marker cue peaked at -18.04 dBFS against a -20 dBFS promise; no consistent limits | amplitude lowered (-22.5 dBFS post gain), post-gain per-channel ceiling checked before GO and on every block (refused, never clipped), `limits.py` |

Before and after evidence (same reproductions; fake device, ALSA `null`, arithmetic; **no physical evidence**):

| | Revision 2aca394 | After remediation |
|---|---|---|
| F01 final-block loss, `lost_at_write=65, drop_fails` | engine `COMPLETE`, silence confirmed, output failed, 16640 frames | engine `ERROR`, silence **not** confirmed, termination unconfirmed |
| F01 `queue_frames=256, drop_fails` | `COMPLETE`, silence confirmed, device still holds 256 frames | `ERROR`, silence not confirmed, GO refused |
| F02 `play-test --device null --cycles 2` | cycle 1 `OutputError: write failed: File descriptor in bad state`, exit status 0 | both cycles complete with confirmed termination, exit 0; an injected unexpected failure exits 1 and stops further cycles |
| F03 real-style run with no mapping evidence | admitted with the synthetic profile | refused unless a consistent record matches the device, endpoint, access path and stream |
| F04 `[[52],[148]]` against `[100]` | relative start 96 frames (2 ms), verdict **True** | inconclusive (one marker); with four markers per channel at 48 frames either way: relative divergence 96 frames, verdict **False** |
| F05 symlink inside scratch to a protected directory | accepted | refused (resolves outside the scratch root) |
| F06 marker peak | -18.04 dBFS | -22.48 dBFS; a cue above -20 dBFS is refused before audio |

Alignment analysis (I04), as implemented: a verdict needs at least two channels with at least two markers each (what is needed to express relative alignment and drift at all, **not** an acceptance threshold), exactly the expected number of markers on every channel, the channels within the I04 tolerance (`min(block, 1 ms)`) of each other at every marker, each channel within that tolerance of its own first marker, a capture covering the intended span, and a matching rate and layout. The cue start in the capture is either **stated** (`--offset-frames`, calibrated, including the path latency; then the absolute deviation is also judged) or **estimated** from the first markers (then absolute alignment is reported as not assessed). No replacement acceptance threshold was invented.

## 9b. Second remediation after the independent review of b6449c2 (PR 43)

Scope: the experimental tooling must produce trustworthy evidence for I01 to I05. Nothing here selects a backend, accepts an ADR, qualifies hardware or runs a physical investigation; all evidence below is class 1 (fake device, synthetic captures, arithmetic) or class 2 (the fault-injected libasound and the real ALSA `null` PCM), kept apart in the tests.

| Finding | Root cause | Correction | Before (b6449c2) | After |
|---|---|---|---|---|
| R01 (P1) | an ALSA XRUN (`-EPIPE`) was reported as a queue depth of 0, and the end of the output was inferred from "depth reads 0" | the end is an explicit device **drain** (`start_drain`, `drain_status`); XRUN, a failed wait or depth query, a refused or endless drain and a lost device are distinct failures reaching the one failure boundary; underruns counted once per event; `end_facts()` keeps the facts apart | XRUN while completion pending: `finish()` True, `COMPLETE`, silence confirmed, 0 underruns | `finish()` False, `ERROR`, underruns 1, `played_out` false; a successful drop confirms termination only |
| R02 (P1) | `mapping-run` took a successful drop as proof the signal played, and `play-test` trusted `complete_and_consistent` | per-step playback evidence (exact frames, device-reported drain, no underrun, confirmed stop); required mixer note; the consumer reconstructs the plan and the evidence and lists every refusal; operator attestation of the physical settings | `queue_frames=256` with a working drop: every step `drained: false`, exit 0, `operator-observed-candidate`, accepted by `play-test` | exit 1, `not-verified`, the run stops after the first step, the record keeps the problem, `play-test` refuses it |
| R03 (P1) | coverage was judged against a zero origin; relative alignment zipped channels and dropped unmatched markers; the specification and the channel map were not validated | origin first, coverage at both ends for stated and estimated origins, impossible offsets refused, unpaired markers reported, complete specification and one-to-one map validation, bounded onset count | `analyse_onsets([[1100,1200],[1100,1200]], ..., capture_frames=2000, expected_frames=2000)`: origin 1000, needs 3000, verdict **True** | verdict **False**: capture truncated (2000 captured, 3000 needed) |
| R04 (P2) | the runbook described STOP-to-silence from a key press, the CLI records no command timestamp, and the sparse markers cannot show the end of a sound | continuous tone, recorded STOP timeline (scheduler, software, device), `release-analyse`, explicit list of what is not measured | the stop frame and the queue depth only: no timeline, no release signal, a procedure that timed a key press the tool cannot see | method above; key-press and wall-clock parts stay NOT RUN |

Remaining limitations (not claimed): no physical interface was used; the real-ALSA-null PCM does not pace, queue or underrun, so its drain evidence is the lifecycle only; `snd_pcm_drain` non-blocking semantics on a USB driver, the delay reading in `SETUP`, and whether a disappearing device makes `drop()` fail or hang are exactly what I01 measures; the machine-checked provenance of a record is self-declared by the tool that wrote it (a hand-made record claiming `queried` parameters is refused for the inconsistencies this check can see, not for forgery), so the operator remains the authority for what was heard; marker pairing by index assumes the authored cycles line up; the release measurement places the STOP from the driver-reported queue depth, so an inaccurate depth shows up as a difference from the model, not as a corrected figure.

## 10. Software evidence summary

New in this change: `tests/test_schedule_executor_seams.py` (9), `test_physical_discovery.py` (21), `test_physical_signals_mapping.py` (25), `test_physical_output.py` (11, of which 4 need libasound), `test_physical_measure.py` (37), `test_physical_playback.py` (37), `test_physical_cli.py` (26 with the ones moved in remediation), `test_physical_isolation.py` (8). Remediation of PR 43 adds `test_physical_completion.py` (18, F01), `test_physical_alsa_lifecycle.py` (25, F02, of which 7 use the real ALSA `null` PCM), `test_physical_routing_binding.py` (25, F03) and `test_physical_scratch_limits.py` (31, F05 and F06). The second remediation adds `test_physical_drain.py` (28, R01, of which 3 use the real ALSA `null` PCM), `test_physical_mapping_evidence.py` (30, R02), `test_physical_alignment_validity.py` (36, R03) and `test_physical_release.py` (24, R04), and extends `test_physical_cli.py` (18), `test_physical_measure.py` (37), `test_physical_playback.py` (37) and `test_physical_signals_mapping.py` (25). The physical suite is 374 tests. Fake-device and ALSA `null` results are reported separately and neither is evidence about any physical interface. The full repository suite and the feature validation are recorded in the pull request. All of it is evidence of classes 1 and 2.

## 11. Subsequent implementation plan (proposal; none of it started)

1. **Owner:** review this recommendation; decide whether to authorise the hardware investigation runs and provide a four-output interface (a retest of the UMC1820 or another).
2. **Operator:** run I02, then I03, then I01, I04, I05 from the runbook on the OptiPlex; record results in a dated note and ACCEPTANCE rows.
3. **Then, if the evidence supports B:** an ADR 0029 update proposing the selection (still needing the owner's acceptance); a native or vectorised mixing decision if the CPU budget requires it (its own ADR, since it adds a dependency); the layer budget; a persisted, backend-bound device profile and the profile-activation seam; production wiring behind an explicit capability, without touching the mpv path; parity evidence for the stereo workflow; then V6T0.
4. **If the evidence does not support B:** fall back to C for authored composite cues, or reopen D with its costs.

None of this is authorised by this document.
