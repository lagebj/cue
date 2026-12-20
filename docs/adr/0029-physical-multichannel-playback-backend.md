# ADR 0029: Select the physical multichannel playback backend after hardware investigation

Status: Proposed (V2; owner approval required). Nothing implemented.

Proposal reference: P05 (spec §7.1). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

Depends on: ADR 0019

## Decision scope

Technology and qualification: the backend that implements ADR 0019 on a real interface, and the verified device profile. Composite scheduling contracts and simulated playback do not wait for this.

## Context

ADR 0001 and ADR 0013 serve one stereo stream. A backend must deliver synchronised playback with verified routing on a real replaceable interface. No technology is presumed or ruled out.

## Proposal

- Run I01-I05 on a qualified four-output interface and select the backend that meets the ADR 0019 contract: synchronised start, one clock, STOP, xrun and device-loss semantics, verified bus-to-channel mapping.
- The USB-only mpv + ALSA path is retained until parity is demonstrated.
- The selection is recorded in this ADR, which may supersede parts of ADR 0001 and ADR 0013 by a later bidirectionally linked ADR.

## Acceptance gates

- **Contract gate (no hardware):** Not applicable: this is not a contract ADR.
- **Technology gate:** Backend selection after I01-I05.
- **Qualification (separate, never a contract gate):** Entire ADR: A07, A10, A11, A12, A35 on the real interface.

## Alternatives

- Two mpv processes (only if I01 proves synchronous start)
- A single mixer or pre-rendered multichannel stream (candidate)

## Consequences

A second playback path means two behaviour contracts to keep equal.

## Validation

I01-I05 evidence notes; physical acceptance rows.

## Explicitly not decided

The backend itself.
