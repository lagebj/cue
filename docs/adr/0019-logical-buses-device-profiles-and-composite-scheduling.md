# ADR 0019: Define logical stereo buses, device profiles and deterministic composite cue scheduling independently of the playback technology

Status: Proposed (V2; owner approval required). Nothing implemented.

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
