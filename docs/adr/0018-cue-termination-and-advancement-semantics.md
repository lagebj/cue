# ADR 0018: Define cue termination, STOP and advancement semantics for prepared cues

Status: Accepted (owner, 2026-12-20). Not implemented; V2 development was authorised on 2026-12-25 (docs/ROADMAP.md), which does not change this status.

Implementation (V1 milestone, 2026-12-26): logical foundations only, see [DOMAIN-MODEL](../DOMAIN-MODEL.md); this does not change the status above and the deployed appliance behaviour is unchanged.

Proposal reference: P01, P02 (spec §6.1, §6.2). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

## Decision scope

Contract: logical GO, STOP, release and advancement behaviour. Physical pedal count, mapping and ergonomics (P03) are a separate qualification concern and not part of this decision.

## Context

Fixed cues end naturally; a loop needs a deliberate end. Accepted behaviour: STOP re-arms the same cue, natural completion arms the next, STOP while STOPPING is ignored (REQUIREMENTS M1 #5). Conflicts C04, C05, C11.

## Proposal

- **Owner decision (2026-12-20): Proposal A.** **Proposal A (specification P01):** for prepared cues with a required indefinite layer, STOP is normal termination: authored release, then arm next; an early STOP of a finite cue re-arms it; a second STOP during STOPPING hard-aborts and re-arms; the policy is explicit per cue and visible in authoring and status.
- **Alternative B:** STOP always re-arms the same cue; NEXT is required to move on, even after a loop.
- **Alternative C:** a cue-level `stop_completion` policy with the default of B.
- Whichever is chosen: existing USB-only semantics are unchanged; GO is ignored while PLAYING/STOPPING (P02, as today); no cross-cue overlap initially; failure never counts as completion; the release is bounded.
- The behaviour is a state-machine contract: implementable and testable with simulated commands and the existing keyboard adapter. A is the accepted decision; B and C are the alternatives not chosen. It applies to **prepared cues only**: existing USB-only semantics (REQUIREMENTS M1) are unchanged, and nothing changes in the running appliance until V1/V5 implement prepared cues.

## Acceptance gates

- **Contract gate (no hardware):** Owner decision A taken and ADR Accepted 2026-12-20.
- **Technology gate:** None.
- **Qualification (separate, never a contract gate):** Whether the chosen semantics feel right on a real pedal and in rehearsal (A05, A08, A09; P03 is separate).

## Alternatives

- Silently adopting A (rejected: undocumented behaviour change)

## Consequences

A adds a policy and one more concept for the operator; B keeps the contract but costs a press at a loop exit.

## Validation

State-machine tests with simulated commands for each admitted policy.

## Explicitly not decided

The choice itself; pedal count and mapping.
