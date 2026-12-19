# ADR 0019: Qualify a shared-clock multichannel playback backend and device profiles before composite cues

Status: Proposed (V2; owner approval required). **No backend is chosen.** Depends on investigations I01–I05.

Proposal reference: P05 (spec §7.1). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

## Context

Composite cues need two independent stereo buses started on one sample clock. ADR 0001 (one mpv process per session) and ADR 0013 (`plughw`, sole interface) were designed for one stereo stream. Conflicts: C02, C03.

## Proposal

- The USB-only path (mpv + ALSA, ADR 0001/0013) is retained until parity is demonstrated; nothing may regress it.
- A prepared cue requires a **qualified device profile**: stable identity, verified physical L/R mapping of both buses (SP-20), supported rates and channel count. No `plughw` channel conversion is relied on for multichannel; no silent downmix or alternative output (SP-23).
- The backend, framework and language are selected only after the spike on a real four-output interface; the logical-bus contract is backend-neutral.

## Alternatives

- Two mpv processes (rejected unless I01 proves synchronous start)
- Pre-mixing all layers into one stereo file (rejected as the only path: loses independent buses, kept as a compatibility fallback)

## Consequences

A second playback path means two behaviour contracts to keep equal; hardware qualification is mandatory.

## Validation

I01–I05, A07, A11, A12; null-audio fake adapter for software tests only.

## Explicitly not decided

Backend, framework, process architecture, device list.
