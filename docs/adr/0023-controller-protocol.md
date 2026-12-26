# ADR 0023: Add a separately versioned, transport-independent controller protocol

Status: Proposed (V2; owner approval required). Nothing implemented.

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

- **Contract gate (no hardware):** Owner decision on the protocol scope.
- **Technology gate:** None.
- **Qualification (separate, never a contract gate):** Real device behaviour is ADR 0026 and A26/A27.

## Alternatives

- Extend the status file with commands (rejected: mixes read-only and mutating authority)
- Network transport (rejected: offline principle)

## Consequences

A new authority surface; the contract is a compatibility surface for any future controller application.

## Validation

Protocol, admission, session and race tests with a fake transport (A24, A26).

## Explicitly not decided

Wire encoding and transport.
