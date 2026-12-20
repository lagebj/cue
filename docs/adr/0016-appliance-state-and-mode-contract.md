# ADR 0016: Make the appliance core the single authority for operating mode and command admission

Status: Proposed (V2; owner approval required). Nothing implemented.

Proposal reference: P-state (spec §3, §4). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

## Decision scope

Contract: authoritative state, modes, transitions and command admission. Workload isolation requirements are ADR 0025; the isolation mechanism is a later technology decision.

## Context

Today there is one mode: playback plus bounded import. The specification adds PERFORMANCE, CREATIVE and MANAGEMENT. Conflicts C10, C11 in `docs/specs/reconciliation.md`.

## Proposal

- `CueApp` (ADR 0012) stays the only authority for mode, command arbitration and cue state; the phone, workers and AI hold no state of their own.
- Modes PERFORMANCE (default after every boot, silent), CREATIVE and MANAGEMENT are entered only explicitly while idle. A transition increments a control epoch, discards pending mode-specific commands and requires fresh physical edges.
- Entering PERFORMANCE requires that creative jobs are cancelled and joined; entering another mode requires all audio ended. If a transition cannot quiesce it is refused, never armed uncertainly.
- Existing behaviour is the PERFORMANCE mode; USB import stays bounded and non-interfering.
- The contract is implementable and testable with simulated commands, fake adapters and the existing keyboard mapping.

## Acceptance gates

- **Contract gate (no hardware):** Owner decision on the mode set and transition rules.
- **Technology gate:** None.
- **Qualification (separate, never a contract gate):** None for the contract. Real-pedal edge behaviour across transitions is qualification (A25).

## Alternatives

- A second state machine per mode (rejected: competing authorities)

## Consequences

Mode and epoch must be race-tested; existing deployments see no change until a second mode exists.

## Validation

Deterministic race tests (A04, A25) using fake adapters.

## Explicitly not decided

Process model and IPC (ADR 0025 and a later mechanism ADR); mode names visible in the controller UI.
