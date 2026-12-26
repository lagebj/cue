# ADR 0023: Add a separately versioned, transport-independent controller protocol

Status: Accepted (owner, 2026-12-26). Contract only: the logical protocol and staged configuration are implemented as a simulation (V2 milestone); the wire encoding, the physical transport and ADR 0026 remain undecided. V2 development was authorised on 2026-12-25 (docs/ROADMAP.md), which accepted no ADR; this acceptance changes no other ADR's status.

Acceptance history:

- **2026-12-26, owner:** accepted on these terms. (1) The logical protocol and configuration contract are implemented with simulated controllers. (2) Cue Core remains the single authoritative source of operational state. (3) The existing read-only status protocol (`cue.status` v1) remains compatible. (4) PERFORMANCE remains the only enabled operational mode; CREATIVE and MANAGEMENT may be exercised only through explicitly enabled isolated simulations and test fixtures, and no operational creative or management capability is enabled. (5) Wire encoding and physical transport implementation remain deferred. (6) ADR 0026 remains Proposed. (7) No networking dependency is introduced. Accepting this contract accepts no other Proposed ADR.

What this acceptance is not: it is not a technology selection, not physical qualification, not operational readiness and not concert readiness. The contract being accepted and implemented does not mark any unperformed physical test as passed, does not make the ZenPad a management application and does not enable any creative capability.

Implementation (V2 milestone, 2026-12-26): [CONTROLLER-PROTOCOL](../CONTROLLER-PROTOCOL.md) and [CONFIGURATION-CONTRACT](../CONFIGURATION-CONTRACT.md) describe `cue/controller/` and its tests. It is a simulated, in-process protocol boundary in front of the one `CueApp`; the deployed runtime does not import it and the deployed appliance behaviour is unchanged. Choices the implementation had to make that the owner may revise are listed under "Open decisions" in CONTROLLER-PROTOCOL.

Proposal reference: P03 (software part), P10 (protocol part) (spec §10.3). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

## Decision scope

Contract: message model, validation, command admission, sessions, revisions, reconnection and configuration management, exercised with a simulated controller. The physical smartphone, transport and lifecycle are ADR 0026. No network transport is an option.

## Context

ADR 0015 deliberately made status a read-only file with no inbound path. A controller needs typed commands, sessions and revisions. Conflict C08.

## Proposal

- `cue.status` v1 and its consumers are unchanged; the protocol is versioned separately and specified without reference to a transport.
- Allow-listed semantic commands with typed payloads, size limits, mode admission (ADR 0016), session and epoch, request IDs and revision checks, enforced by the appliance; no shell, file or ADB access; reconnect invalidates old sessions; no GO retries or offline queue.
- GO and STOP never depend on the controller; heartbeat and freshness follow ADR 0015. Settings go through the appliance configuration service, never direct YAML writes.
- **Creative and instrument-management operations (refinement of 2026-12-25).** Layer, instrument, synthesis-profile, musical-context and instrument and synthesis-asset commands are ordinary allow-listed semantic commands in the same envelope: typed payloads naming stable layer, instrument, profile and candidate identities (never filesystem, sampler, engine or MIDI details), expected-revision checks, confirmation where the operation is destructive, and the same session, epoch and mode-admission rules as every other command. **Which operation is admitted in which mode and state is defined only by the operation admission matrix of spec §10.4, which is authoritative and is not restated here.** Default deny applies within the scope of that matrix (creative, instrument-management and synthesis-asset operations); it does not alter or invalidate operations authorised elsewhere (GO, STOP and navigation, import, export, restore and archival, settings, diagnostics), which keep their own admission rules. Read-only inspection authorises no mutation. Every refusal carries a stable reason code and is enforced by the appliance identically for every transport and controller (ZenPad, terminal, keyboard adapter), so no controller or UI offers a path around appliance-side validation. No new pedal combination exists for these operations. **Foreground STOP (OD-03, 2026-12-25):** the controller state exposes the foreground operation, background generation, pending jobs and cancellation in progress; STOP is admitted against the foreground operation only and has no effect when only background or pending work exists; cancelling a selected pending or background job, or a selected set of pending jobs, is an explicit management-device command, never a pedal gesture. **Audition routes (OD-04):** selecting an audition route and requesting a stereo composite preview are commands, admitted only as the matrix of spec §10.4 says, that start no audio and are refused with `AUDITION_ROUTE_UNSAFE` when the route is unqualified or invalid. **Session, capture, generation and audition commands (2026-12-25)** are semantic commands in the same envelope and are listed in the same §10.4 matrix: the physical GO and STOP and the semantic capture commands pass the same serialised admission, fresh-edge, mode and control-epoch validation, so a display or transport failure cannot start a capture, advance a slot or start audio; STOP acts only on the active foreground operation; controller disconnection during a capture leaves the bounded capture stoppable from the physical controller.
- Everything is implementable and testable with an in-process fake controller. Wi-Fi, IP over USB and other network transports are excluded.

## Acceptance gates

- **Contract gate (no hardware):** Owner decision on the protocol scope. Taken and ADR Accepted 2026-12-26.
- **Technology gate:** None.
- **Qualification (separate, never a contract gate):** Real device behaviour is ADR 0026 and A26/A27.

## Alternatives

- Extend the status file with commands (rejected: mixes read-only and mutating authority)
- Network transport (rejected: offline principle)

## Consequences

A new authority surface; the contract is a compatibility surface for any future controller application.

## Validation

Protocol, admission, session and race tests with a fake transport (A24, A26): `tests/test_controller_*.py`. Simulated evidence only; the real cable is A26/A27 (ADR 0026).

## Explicitly not decided

Wire encoding and transport.
