# ADR 0019: Define logical stereo buses, device profiles and deterministic composite cue scheduling independently of the playback technology

Status: Accepted (owner, 2026-12-29, V5 milestone prompt). Contract as written below; foundational V5 implements the logical buses, device-profile admission and deterministic scheduling against a SIMULATED engine only. The physical playback backend (ADR 0029) remains Proposed and nothing here selects or authorises one.

## Acceptance history

- **2026-12-29, owner (V5 milestone prompt):** accepted "as currently written": logical stereo buses, device profiles and deterministic composite cue scheduling independently of the playback technology. This authorises **foundational V5 implementation**. It does **not** select, install or authorise a physical playback backend (ADR 0029 stays Proposed), qualify any interface or channel mapping (A07, A11, A12, A35 stay NOT RUN), accept ADR 0024 or ADR 0025, or declare the appliance operationally or concert ready.

Proposal reference: P05 (spec §7.1, §6.4). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

## Decision scope

Contract: logical buses, device-profile requirements and a sample-frame scheduling model that is testable with a simulated engine. The physical playback backend is ADR 0029.

## Context

Composite cues need two independent stereo buses started on one timeline with verified routing. ADR 0001 (one mpv per session) and ADR 0013 (`plughw`) were designed for one stereo stream. Conflicts C02, C03. The requirement is deterministic synchronised playback with verified routing; the technology is an investigation outcome.

## Proposal

- Logical buses (`samples` Bus A, `atmosphere` Bus B) are stereo and independent; cues name buses, never ALSA devices.
- A **device profile** records stable identity, supported rates, channel count and a verified bus-to-channel map. A cue requiring buses the profile cannot supply is refused before any audio starts; no downmix, mixing or alternative output (SP-23). `plughw` channel conversion is not relied on for multichannel.
- Layer offsets, loops, releases and cancellation are defined on one sample-frame timeline and exercised against a simulated engine that uses immutable test fixtures; this does not activate a persistent show (ADR 0017, 0020).
- The USB-only mpv + ALSA path is unchanged until another backend demonstrates parity.

**Authored creative preview (owner decision OD-02, 2026-12-25).** Creative preview of a draft arrangement reuses this scheduling contract, integrated at ROADMAP checkpoint IC1 once the V5 scheduling contract and V7 creative arrangements exist; no second scheduler is built, and V5 does not depend on V7. A stereo audition route (spec §8.11.8) is an audition-only representation: it never relaxes the rejection of a prepared cue whose independent buses the physical configuration cannot provide.

## Acceptance gates

- **Contract gate (no hardware):** Owner decision on the bus and profile model.
- **Technology gate:** None for the contract.
- **Qualification (separate, never a contract gate):** Physical L/R mapping of both buses and clock alignment on a real interface (A07, A11, A12, A35).

## Alternatives

- Fix the backend now (rejected: needs hardware evidence, ADR 0029)
- Pre-mixing everything to one stereo file as the only path (rejected: loses independent buses; kept as a compatibility fallback)

## Consequences

A second playback path eventually means two behaviour contracts to keep equal.

## Validation

Simulated-engine tests of scheduling, STOP, cancellation and refusal; hardware rows via ADR 0029.

## Explicitly not decided

Backend, framework, process architecture, device list.

## Implementation record (foundational V5, 2026-12-29; software evidence only)

Implemented in `cue/schedule/` as pure, stdlib-only code that no runtime module imports; the normative contracts are in [SCHEDULING](../SCHEDULING.md). The USB-only mpv and ALSA path is unchanged, `PLAYBACK_CAPABILITIES` still lists only `legacy_cue`, and no persistent show is activated (ADR 0017, 0020).

- **Logical buses.** Bus names are the ones the domain model already uses: `A` (samples) and `B` (atmosphere). Any other name is refused; a cue never names a device, ALSA identifier or connector.
- **Device profiles and admission.** `DeviceProfile` (stable identity, supported rates, channel count, bus-to-channel map, verification status) and `admit()` validate the COMPLETE routing of a cue before any sound: unavailable, ambiguous, indeterminate, unknown, conflicting, rate-incompatible or unverified routing refuses the whole cue with every reason. The existing `AudioStatus` discovery outcomes are reused unchanged. `Verification.SIMULATED` is never physical qualification: a PERFORMANCE admission needs `Verification.PHYSICAL`, which nothing in V5 can produce.
- **Scheduler.** One `CueScheduler` per cue instance on one sample-frame timeline, with one live event per layer, a documented same-frame ordering, no wall clock and no history.
- **Simulated engine.** `SimulatedBackend`, `SimulatedSession`, `SimulatedPlayback` (bound to the ADR 0018 `PreparedCueEngine`) and `AuthoredPreview` (OD-02: the same scheduler for an immutable draft-like arrangement; IC1 is not complete).
- **Edge behaviours that needed a product decision.** No musical policy was invented: where release begins (`StopAt.IMMEDIATE` or `NEXT_BOUNDARY`) and whether a layer releases by fade or by an authored outro are explicit authored fields with no default; loop crossfade is not supported (the seam must be pre-rendered); the fade CURVE of the simulated release is a linear reference ramp, **approved by the owner on 2026-12-29 as the deterministic simulated reference only** (OD-V5-1: not a production curve, no hidden loop-boundary default, listening qualification at A10 separate).

**Not decided here, still open:** the playback backend and process architecture (ADR 0029), the release fade curve, the numerical authored-gain floor (the existing -60 dB validation limit is reused, not a product bound), optional layers, cross-cue overlap, and adaptive timing (V5T; ADR 0038 and 0041 contracts, I33 evidence in [INVESTIGATIONS-I33](../INVESTIGATIONS-I33.md)).
