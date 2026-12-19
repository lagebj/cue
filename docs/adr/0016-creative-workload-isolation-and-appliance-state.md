# ADR 0016: Isolate creative workloads from Performance Mode under one authoritative appliance state

Status: Proposed (V2; owner approval required). Nothing implemented.

Proposal reference: P-state (spec §3, §4). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

## Context

The specification adds CREATIVE and MANAGEMENT work (capture, analysis, synthesis, AI) beside the existing playback appliance. Today there is one mode: playback plus bounded import. Conflicts: C09, C10, C11 in `docs/specs/reconciliation.md`.

## Proposal

- `CueApp` (ADR 0012) remains the single authority for mode, command arbitration and cue state; the phone, the AI and workers hold no state of their own.
- Modes PERFORMANCE (default after every boot, silent), CREATIVE and MANAGEMENT are entered only explicitly while idle; a transition bumps a control epoch and requires fresh physical edges.
- Creative work runs in separate, resource-bounded workers (process isolation preferred, to be confirmed by I14); a worker failure cannot affect playback or STOP. PERFORMANCE has no dependency on any creative component being installed.
- Existing behaviour is the PERFORMANCE mode; USB import stays bounded and non-interfering.

## Alternatives

- A second state machine per mode (rejected: competing authorities)
- Threads inside the playback process (rejected: no memory/CPU fault containment; open to I14)

## Consequences

More process management and IPC; mode state and epoch must be tested for races. Existing deployments see no change until creative modules exist.

## Validation

Deterministic race tests (A04, A25); fault-injection of worker crash (A28).

## Explicitly not decided

Process model, IPC mechanism, resource-limit mechanism.
