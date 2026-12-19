# ADR 0021: Represent stereo placement, width and movement as validated recipe parameters rendered into approved assets

Status: Proposed (V2; owner approval required). **No algorithm, framework or parameter schema is chosen.**

Proposal reference: P13 (spec §7.4). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

## Context

Stereo is a creative dimension (SP-01…SP-41). The performance contract forbids live generation, randomness and analysis, so spatial behaviour must be prepared. REQUIREMENTS Deferred lists no stereo processing; AGENTS.md keeps audio processing external. Conflict: C09.

## Proposal

- Spatial intent is expressed as validated per-layer parameters (position, width, movement type/depth/rate, spatial effects, wet/dry) with bounded ranges and conservative defaults; centred static layers remain valid.
- Rendering produces approved stereo assets; PERFORMANCE plays bytes only (SP-10/11). Seeds and engine versions are recorded; exact reproduction relies on the approved bytes.
- Preparation validates per-channel and combined peaks, discontinuities, loop-seam and release continuity on both channels, mono compatibility and phase cancellation (SP-30…SP-33); mono audition is a CREATIVE tool.
- Bus A is never spatially modified; attenuation-only gain preserves L/R balance (SP-21, SP-22).

## Alternatives

- Real-time spatial processing in PERFORMANCE (rejected: contradicts SP-11)
- Render only mono layers and pan in the engine at play time (rejected: not a deterministic byte-reproducible result)

## Consequences

Larger assets (stereo, per-layer renders) consume the creative budgets; loop seams need movement-period-aware rendering.

## Validation

I08–I11; A33–A38; fixture analysis of per-channel energy and seams.

## Explicitly not decided

Panning law, width algorithm, effect framework, numeric bounds, mono-loss threshold.
