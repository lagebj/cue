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
- **Creative operations (refinement of 2026-12-25).** Layer, instrument, musical-context and instrument-library commands (spec §10.4) are ordinary allow-listed semantic commands in the same envelope: typed payloads naming stable layer, instrument and candidate identities (never filesystem, sampler or MIDI details), expected-revision checks, and admission only in CREATIVE (instrument removal or replacement only in MANAGEMENT). They are admitted exactly as the operation admission matrix of spec §10.4 states (draft and creative operations in CREATIVE; provisioning, removal and replacement of instruments, synthesis engines and assets in MANAGEMENT while idle; playback in PERFORMANCE), and anything not listed is refused. Read-only catalogue and storage inspection authorises no mutation. Every refusal carries a stable reason code and is enforced by the appliance identically for every transport and controller (ZenPad, terminal, keyboard adapter), so no controller or UI offers a path around appliance-side validation. No new pedal combination exists for them.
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
