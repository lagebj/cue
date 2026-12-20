# ADR 0026: Qualify the dedicated wired smartphone transport and lifecycle independently of the controller protocol

Status: Proposed (V2; owner approval required). Nothing implemented.

Proposal reference: P10 (spec §10.1). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

Depends on: ADR 0023

## Decision scope

Technology and qualification: the physical phone, wired transport, power, cabling, kiosk behaviour and recovery after storage. The protocol is ADR 0023 and does not wait for this.

## Context

The Galaxy S10 is the primary candidate display. Transport, charging at 2-10 m, kiosk provisioning and lifecycle are unqualified.

## Proposal

- Investigate Android Open Accessory, a tested serial alternative or another wired transport (I12) and the phone lifecycle (I13); no network transport (Wi-Fi, Bluetooth, IP over USB) is an option.
- No rooting or custom ROM unless evidence justifies it; no promise of unattended power-on from a depleted phone; if automatic recovery fails, a documented operator action is an owner decision.
- The phone is never a prerequisite for GO, STOP or boot.

## Acceptance gates

- **Contract gate (no hardware):** Owner decision to pursue the S10.
- **Technology gate:** Transport selection after I12, I13.
- **Qualification (separate, never a contract gate):** Entire ADR: A27 on the real phone, cables and time.

## Alternatives

- Android over Wi-Fi (rejected: offline principle)
- Alternative display hardware (owner decision if the S10 fails)

## Consequences

Qualification may require a powered hub or different cabling.

## Validation

Physical qualification only; protocol behaviour is tested via ADR 0023.

## Explicitly not decided

Transport implementation, phone OS or ROM.
