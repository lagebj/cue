# ADR 0021: Represent static stereo placement, balance and width as validated recipe parameters rendered into approved assets

Status: Proposed (V2; owner approval required). Nothing implemented.

Proposal reference: P13 (spec §7.4: SP-01, SP-02, SP-06..SP-08, SP-10, SP-11, SP-14, SP-20..SP-23, SP-30, SP-35). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

## Decision scope

Contract: static placement, balance and width, rendering into approved stereo assets, per-channel and combined peak validation, Bus A preservation. Movement, stereo effects, loop-seam continuity and phase analysis are ADR 0028 and do not block this ADR.

## Context

Stereo is a creative dimension. The performance contract forbids live generation, randomness and analysis, so spatial behaviour is prepared. AGENTS.md keeps audio processing external for V1. Conflict C09.

## Proposal

- Per-layer validated parameters for position, width and balance with bounded ranges and conservative defaults; centred, narrow, static layers remain valid. Panning a mono source and adjusting a stereo source are distinct operations.
- Rendering produces approved stereo assets; PERFORMANCE plays bytes only. Seeds and engine versions are recorded; reproduction relies on the approved bytes.
- Preparation validates per-channel and combined peaks; approval binds exact bytes and settings after audition.
- Bus A is never spatially modified; attenuation-only gain preserves L/R balance (SP-21, SP-22). Stereo-required material is never silently reduced to mono; mono FOH needs an explicit verified route or a prepared compatible version (SP-23).

## Acceptance gates

- **Contract gate (no hardware):** Owner decision; I08 (software) on the panning/width law.
- **Technology gate:** Rendering implementation and panning law after I08.
- **Qualification (separate, never a contract gate):** Listening on the rehearsal PA and verified physical channel mapping (A35, A38).

## Alternatives

- Real-time spatial processing in PERFORMANCE (rejected: contradicts SP-11)

## Consequences

Stereo and per-layer renders consume the creative budgets.

## Validation

Per-channel render analysis on fixtures (A33, A35, A36); no hardware needed.

## Explicitly not decided

Panning law, width algorithm, parameter names and numeric bounds.
