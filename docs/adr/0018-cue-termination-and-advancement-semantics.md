# ADR 0018: Define cue termination, STOP and advancement semantics for prepared cues

Status: Proposed (V2; **owner decision required**). Nothing implemented. Existing USB-only semantics are unchanged by any option.

Proposal reference: P01, P02 (spec §6.1, §6.2). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

## Context

Fixed cues end naturally; a loop needs a deliberate end. Accepted behaviour: STOP re-arms the same cue, natural completion arms the next, STOP while STOPPING is ignored (REQUIREMENTS M1 #5). Conflicts: C04, C05, C11.

## Proposal

- **Proposal A (specification P01):** for prepared cues containing a required indefinite layer, STOP is normal termination: authored release, then arm next; an early STOP of a finite cue re-arms it; a second STOP during STOPPING hard-aborts and re-arms; the policy is explicit per cue and visible in authoring and status.
- **Alternative B:** STOP always re-arms the same cue; NEXT is required to move on, even after a loop (one contract, one extra action live).
- **Alternative C:** a cue-level `stop_completion` policy with the default of B.
- Whichever is chosen: GO ignored while PLAYING/STOPPING (P02); no cross-cue overlap initially; failure never counts as completion; the release is bounded.

## Alternatives

- Silently adopting A (rejected: undocumented behaviour change)

## Consequences

A adds a state-visible policy and one more concept for the operator; B keeps the contract but costs a press at a loop exit.

## Validation

Rehearsal trial with the real pedal; A05, A08, A09.

## Explicitly not decided

The choice itself.
