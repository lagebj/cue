# ADR 0028: Add bounded stereo movement, spatial effects and loop-seam validation after basic placement

Status: Proposed (V2; owner approval required). Nothing implemented.

Proposal reference: P13 (spec §7.4: SP-03..SP-05, SP-12, SP-13, SP-31..SP-34, SP-36). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

Depends on: ADR 0021

## Decision scope

Contract: movement, event-dependent placement, stereo delay, reverb and ping-pong, seam and release continuity, mono audition and phase validation. Basic placement (ADR 0021) neither depends on nor waits for this.

## Context

Advanced spatial behaviour needs investigation of smooth movement, effect rendering and loop continuity before parameters and bounds are fixed.

## Proposal

- Movement, effects and placement rules are optional, bounded and off by default; randomness is deterministic from a recorded seed and only where selected.
- Looping assets preserve coherent movement across the seam; release tails end on both channels; discontinuities, per-channel and combined peaks and mono-sum loss are reported before approval.
- Controlled mono audition never changes the stored asset or performance routing.

## Acceptance gates

- **Contract gate (no hardware):** Owner decision; I09, I10, I11 (software).
- **Technology gate:** Effect framework and algorithms after I09-I11.
- **Qualification (separate, never a contract gate):** Listening from different positions and in mono on the rehearsal PA (A38).

## Alternatives

- Fold everything into ADR 0021 (rejected: would block basic placement on these investigations)

## Consequences

Larger assets and more validation work.

## Validation

Fixture analysis of seams, tails, peaks and phase (A34, A37).

## Explicitly not decided

Effect framework, movement algorithms, numeric bounds, mono-loss threshold.
