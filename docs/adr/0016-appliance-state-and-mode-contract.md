# ADR 0016: Make the appliance core the single authority for operating mode and command admission

Status: Accepted (owner, 2026-12-20). Not implemented; V2 development was authorised on 2026-12-25 (docs/ROADMAP.md), which does not change this status.

Implementation (V1 milestone, 2026-12-26): logical foundations only, see [DOMAIN-MODEL](../DOMAIN-MODEL.md); this does not change the status above and the deployed appliance behaviour is unchanged.

Refinement: [ADR 0039](0039-rehearsal-mode.md) (Accepted, 2026-12-27) adds a REHEARSAL mode to the mode set below as a contract; it is not implemented. The decision text below is unchanged and stays in force; this line is a pointer only.

Proposal reference: P-state (spec §3, §4). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

## Decision scope

Contract: authoritative state, modes, transitions and command admission. Workload isolation requirements are ADR 0025; the isolation mechanism is a later technology decision.

## Context

Today there is one mode: playback plus bounded import. The specification adds PERFORMANCE, CREATIVE and MANAGEMENT. Conflicts C10, C11 in `docs/specs/reconciliation.md`.

## Proposal

- `CueApp` (ADR 0012) stays the only authority for mode, command arbitration and cue state; the phone, workers and AI hold no state of their own.
- Modes PERFORMANCE (default after every boot, silent), CREATIVE and MANAGEMENT are entered only explicitly while idle. A transition increments a control epoch, discards pending mode-specific commands and requires fresh physical edges.
- Entering PERFORMANCE requires that creative jobs are cancelled and joined; entering another mode requires all audio ended. If a transition cannot quiesce it is refused, never armed uncertainly.
- Existing behaviour is the PERFORMANCE mode.
- **Owner decision (2026-12-20):** the mode mechanism (epoch, admission, quiescence) is implemented first with PERFORMANCE only; the mode set is extensible and CREATIVE and MANAGEMENT arrive with the milestones that need them. PERFORMANCE serves practice and live shows; CREATIVE and MANAGEMENT are rehearsal-time modes.
- **Import is allowed in every mode** as today: bounded, silent, paused during playback, never interrupting a cue. Import only copies, validates and stages. Whether a staged setlist goes live is a profile rule (ADR 0017): automatically when idle in USB-only, by explicit apply in prepared show. Modes and profiles are different things: a mode is transient, a profile is a rarely changed persistent setting.
- The contract is implementable and testable with simulated commands, fake adapters and the existing keyboard mapping.

## Acceptance gates

- **Contract gate (no hardware):** Owner decision taken and ADR Accepted 2026-12-20.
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
