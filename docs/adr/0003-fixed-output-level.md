# ADR 0003: Fixed output level; volume is managed outside Cue

Status: Accepted

Amended by ADR 0022 (V3, 2026-12-26) for explicitly enabled normalisation only: the decision below is unchanged for every configuration without an enabled policy, and this text is kept as the historical record.

## Context

Cue feeds FOH or a recording rig. An accidental software volume or loudness change would alter what the rig receives without the operator noticing, and processing belongs outside the appliance.

## Decision

- mpv is started with `--volume=100 --volume-max=100 --mute=no --replaygain=no --audio-normalize-downmix=no` and no filters, in addition to `--no-config`. There is no volume command or configuration option.
- Cue never reads or writes ALSA mixer state. Level is set on the interface or downstream rig; provisioning may later set onboard mixer levels once.
- Files are expected to be mastered consistently. Using `hw:` devices avoids ALSA conversion; configuring `audio.sample_rate` makes mpv resample and is a deliberate exception.

## Alternatives

A per-setlist or global gain option: adds a hidden level dependency. Loudness normalisation: audio processing, out of scope. App-managed ALSA mixer: device-specific, many USB interfaces have none.

## Consequences

Too-loud or too-quiet files must be fixed at the source. Gain staging is an operator task; the acceptance procedure records mixer state.

## Validation

`test_level_is_pinned_at_unity_gain`; real-mpv tests prove mpv accepts the flags. Audible level behaviour is unverified on hardware.
