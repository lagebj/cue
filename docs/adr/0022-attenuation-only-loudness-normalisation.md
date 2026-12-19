# ADR 0022: Allow opt-in attenuation-only loudness normalisation without changing the default unity level

Status: Proposed (V2; owner approval required). Would amend or supersede ADR 0003 for the opt-in policy only.

Proposal reference: P07 (spec §7.3). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

## Context

ADR 0003 pins unity gain and rejected normalisation as out of scope. The specification wants measured, never-amplifying attenuation for USB samples. Conflict: C01.

## Proposal

- Default stays unity; existing installations are unaffected until configured (YAML).
- When enabled: gain = min(0, target LUFS − measured, ceiling dBTP − measured true peak), always non-positive; unmeasurable material (silence, too short) is flagged, never amplified; one gain applies to both channels so L/R balance is preserved (SP-22). Source files are never rewritten.
- Measured values, algorithm version and the effective gain are stored with the asset and pinned in a published build; policy changes apply only through idle staged activation.
- Target −18 LUFS and −2 dBTP are exploratory values for band/FOH approval.

## Alternatives

- Keep ADR 0003 and never normalise (valid; retained as the default)
- Always-on normalisation or ReplayGain (rejected: hidden level change, can amplify)

## Consequences

Gain is applied by the player or in a derived render; either path alters the ADR 0003 mpv flag set and needs a test update.

## Validation

Known-wave fixtures (A13; I11); ADR 0003 test `test_level_is_pinned_at_unity_gain` stays for the default.

## Explicitly not decided

Measurement implementation, where gain is applied.
