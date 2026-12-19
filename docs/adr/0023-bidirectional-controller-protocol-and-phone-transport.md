# ADR 0023: Add a separately versioned bidirectional controller protocol and a dedicated wired smartphone transport

Status: Proposed (V2; owner approval required). **No transport, OS or ROM is chosen.**

Proposal reference: P03, P10 (spec §10). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

## Context

ADR 0015 deliberately made status a read-only file with no inbound path. A smartphone controller needs typed commands, session handling and power. Conflict: C08.

## Proposal

- `cue.status` v1 and its consumers are unchanged; a new protocol is versioned separately and first specified transport-independently with a fake adapter.
- Allow-listed semantic commands with typed payloads, size limits, mode admission, session/epoch, request IDs and revision checks, enforced by the appliance; no shell, file or ADB access; reconnect invalidates old sessions; no GO retries or offline queue.
- GO and STOP never depend on the phone; heartbeat and freshness follow ADR 0015.
- Android Open Accessory, USB serial and any alternative are investigated (I12, I13); lifecycle after storage or battery depletion is an owner decision if it cannot be automatic.

## Alternatives

- Extend the status file with commands (rejected: mixes read-only and mutating authority)
- Network (Wi-Fi, IP over USB) (rejected: contradicts offline principle)

## Consequences

A new attack surface; the contract is a compatibility surface for the phone application.

## Validation

Protocol tests with a fake transport (A26); physical S10 qualification (A27).

## Explicitly not decided

Transport, phone OS/ROM, encoding.
