# ADR 0029: Select the physical multichannel playback backend after hardware investigation

Status: Proposed (V2; owner approval required). **No backend is selected.** Investigation preparation and an isolated experimental tool exist (2026-12-29, see "Investigation record"); I01 to I05 are NOT RUN on hardware.

Proposal reference: P05 (spec §7.1). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

Depends on: ADR 0019

## Decision scope

Technology and qualification: the backend that implements ADR 0019 on a real interface, and the verified device profile. Composite scheduling contracts and simulated playback do not wait for this.

## Context

ADR 0001 and ADR 0013 serve one stereo stream. A backend must deliver synchronised playback with verified routing on a real replaceable interface. No technology is presumed or ruled out.

## Proposal

- Run I01-I05 on a qualified four-output interface and select the backend that meets the ADR 0019 contract: synchronised start, one clock, STOP, xrun and device-loss semantics, verified bus-to-channel mapping.
- The USB-only mpv + ALSA path is retained until parity is demonstrated.
- The selection is recorded in this ADR, which may supersede parts of ADR 0001 and ADR 0013 by a later bidirectionally linked ADR.

## Acceptance gates

- **Contract gate (no hardware):** Not applicable: this is not a contract ADR.
- **Technology gate:** Backend selection after I01-I05.
- **Qualification (separate, never a contract gate):** Entire ADR: A07, A10, A11, A12, A35 on the real interface.

## Alternatives

- Two mpv processes (only if I01 proves synchronous start)
- A single mixer or pre-rendered multichannel stream (candidate)

## Consequences

A second playback path means two behaviour contracts to keep equal.

## Validation

I01-I05 evidence notes; physical acceptance rows.

## Investigation record (2026-12-29, V6 preparation; software and null-device evidence only)

Full record: [PHYSICAL-PLAYBACK](../PHYSICAL-PLAYBACK.md); operator procedure: [PHYSICAL-PLAYBACK-RUNBOOK](../PHYSICAL-PLAYBACK-RUNBOOK.md). This section **proposes an investigation direction; it selects nothing, and the existence of an experimental adapter is not a selection.** The ADR stays Proposed pending independent review and explicit owner acceptance.

**Recommended investigation direction.** Candidate B: one multichannel PCM stream opened on an explicit `hw:` target and fed by a bounded block mixer that consumes the existing ADR 0019 scheduler (the experimental path reuses the one scheduler, the one lifecycle and the one place where gain is applied, and adds only an output boundary). Candidate C (pre-rendered multichannel PCM) is a fallback for composite cues whose every start, loop count and release is authored in advance; it cannot honour STOP at an arbitrary frame or an until-stop loop without B. Candidate A (mpv/ALSA, several sessions) is **not** a composite candidate: it has no shared start frame, would need changed ALSA sharing configuration, and an mpv four-channel graph on ALSA `null` was negotiated down to stereo until `--alsa-ignore-chmap` was given (channel order follows mpv's layout mapping, not Cue's bus map). It stays the production baseline for the stereo USB-only workflow until parity is demonstrated.

**What the software evidence shows (classes 1 and 2, not hardware).** The scheduler's decisions can drive a bounded block pump to an explicitly opened output with every ADR 0019 and ADR 0018 safety semantic preserved on a fake device and on ALSA `null` (no default device, no silent conversion, no downmix or mirroring of an unavailable bus, whole-cue failure on underrun or device loss, silence confirmed only by the device's own answer to a drop, GO refused while silence is unconfirmed). The pure-Python reference renderer is a correctness oracle, not a mixer: 11.7 audio seconds per CPU second for two layers falling to 1.5 for sixteen on the devcontainer (not the OptiPlex), so a real backend needs a measured layer budget and probably native or vectorised mixing (which would be a dependency and need its own ADR).

**Findings that change the contract text, not the status.** A routing verification belongs to the device **and the way it is addressed** (a profile must record its backend path; the mpv layout finding shows the same jacks can be reached through different channel orders). Resynchronisation after an xrun is deliberately not implemented: the discontinuity must be measured first (I04).

**Evidence still required before a selection can be proposed for acceptance** (all hardware, none performed): I02 identity and reported versus opened capabilities for each candidate interface on the OptiPlex; I03 jack-by-jack mapping through the backend path under test, including the interface's own mixer; I01 60 minute run with repeated GO and STOP, device disappearance, startup errors and counted xruns; I04 relative start alignment and drift by loopback or external measurement within one block and at most 1 ms (the established target; no new threshold); I05 STOP and release latency including near loop seams and abort; CPU, memory and worst block time on the OptiPlex at the intended layer count with the other appliance paths running; parity of the stereo workflow. Then: A07, A10, A11, A12 and A35 on the real interface.

**Review remediation (PR 43, 2026-12-29; software, fake-device and ALSA `null` evidence only).** An independent review of the first revision found six defects in the experimental tooling, all corrected without changing the contract or this ADR's status: scheduler completion was published as device completion (now the engine hears the end only after the executor read an empty queue and the driver confirmed the stop; failures of the final block are errors with silence owed); the ALSA stream was never prepared for a second execution and a zero-frame write counted as progress; a real run was not bound to routing evidence (now it needs a record bound to device identity, endpoint, access path, stream shape and the operator's mixer note, and reads the negotiated parameters back from the driver); the alignment verdict ignored cross-channel divergence and capture offset; the scratch guard did not resolve links; the marker cue exceeded the declared -20 dBFS ceiling. None of this is selection evidence; it makes the I01 to I05 procedure safe and meaningful to run. **I01 to I05 remain NOT RUN.** The recommendation above is unchanged: an investigation direction, not a selection.

**Second review remediation (PR 43, 2026-12-30; reviewed revision b6449c2; software, fake-device and ALSA `null` evidence only).** Four further defects in the experimental tooling, none changing the contract or this ADR's status: an ALSA underrun was reported as a drained queue (the end of a stream is now an explicit device drain; XRUN, a failed wait or depth query and a refused or endless drain are failures, a dry buffer is never drain evidence and a successful drop afterwards confirms termination but never the playback); a mapping step whose signal was discarded still became an observation and the consumer trusted the record's flags (every step needs its own completed playback; the consumer rebuilds the plan and validates the evidence; what the machine verifies and what only the operator attests are separated, the hardware mixer settings being the operator's attestation before a real run); capture coverage was judged against a zero origin and unmatched markers were dropped (origin first, coverage at both ends, validated expectation and channel map); the STOP-to-silence procedure timed a key press the tool cannot see (a continuous release tone, a recorded scheduler, software and device STOP timeline, and `release-analyse`; the key-press and wall-clock parts stay unmeasured). No backend is selected and no resource budget is claimed. The measurements establish only what [PHYSICAL-PLAYBACK](PHYSICAL-PLAYBACK.md) section 9b states. **I01 to I05 remain NOT RUN; ADR 0029 and ADR 0025 stay Proposed.**

**OD-V5T-7** (optional-layer failure isolation) is **not** implemented by this work. Only candidate B could isolate renderer-local faults of one layer; a device-level fault always affects every layer. The established whole-cue failure applies wherever isolation, per-layer silence confirmation and bounded work cannot be established.

**Consequences for ADR 0025 and V6T0 (both unchanged and Proposed; no isolation was qualified).** The audio executor's block budget (5.3 ms in the measured configuration) means a creative worker sharing its core could cause an underrun; process, priority and affinity isolation and the layer budget are V6T0 prerequisites to verify on the OptiPlex.

## Explicitly not decided

The backend itself. The recommendation above is an investigation direction only.
