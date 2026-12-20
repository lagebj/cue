# ADR 0022: Allow opt-in attenuation-only loudness normalisation without changing the default unity level

Status: Proposed (V2; owner approval required). Nothing implemented.

Proposal reference: P07 (spec §7.3). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

## Decision scope

Contract: the gain rule, opt-in policy and recording of measurements. The measurement implementation is a technology choice (I11). Pinning gains into builds integrates with ADR 0020 when it exists. Would amend or supersede ADR 0003 for the opt-in policy only.

## Context

ADR 0003 pins unity gain and rejected normalisation. The specification wants measured, never-amplifying attenuation. Conflict C01.

## Proposal

- Default stays unity; existing installations are unaffected until configured (YAML).
- When enabled: gain = min(0, target LUFS − measured, ceiling dBTP − measured true peak), always non-positive; unmeasurable material (silence, too short) is flagged, never amplified; one gain applies to both channels so L/R balance is preserved (SP-22). Source files are never rewritten.
- Measured values, algorithm version and effective gain are stored with the asset; once publication exists they are pinned in a build, and policy changes apply only through idle staged activation.
- Target −18 LUFS and ceiling −2 dBTP are exploratory values for band and FOH approval.

## Acceptance gates

- **Contract gate (no hardware):** Owner decision and values; I11 (software) on measurement.
- **Technology gate:** Measurement library and where the gain is applied.
- **Qualification (separate, never a contract gate):** Listening comparison with FOH (A13).

## Alternatives

- Keep ADR 0003 and never normalise (valid; retained as the default)
- Always-on normalisation or ReplayGain (rejected: hidden level change, can amplify)

## Consequences

Applying the gain changes the ADR 0003 flag set and needs a test update; the unity default test remains.

## Validation

Known-wave fixtures (A13; I11); `test_level_is_pinned_at_unity_gain` stays for the default.

## Explicitly not decided

Measurement implementation, where gain is applied.
