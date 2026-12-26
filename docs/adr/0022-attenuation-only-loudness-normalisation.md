# ADR 0022: Allow opt-in attenuation-only loudness normalisation without changing the default unity level

Status: Accepted (owner, 2026-12-26). Contract only, implemented as the opt-in V3 milestone. The measurement and gain-application technology is recorded separately in [ADR 0035](0035-ffmpeg-ebur128-measurement-and-mpv-volume-gain.md), which the owner accepted on 2026-12-26 as a software architecture decision (V4 prompt); hardware gain-path validation and listening qualification (A13) have not been performed.

Amends: ADR 0003, for explicitly enabled normalisation only (see "Relationship to ADR 0003").

Proposal reference: P07 (spec §7.3). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

## Acceptance history

- **2026-12-26, owner (milestone V3 prompt):** accepted on these terms. (1) Loudness normalisation is optional and disabled by default. (2) Existing installations and USB-only playback keep unity gain unless normalisation is explicitly enabled. (3) Normalisation may attenuate source audio and must never amplify it. (4) The initial configurable policy values are an integrated loudness target of -18 LUFS and a maximum true peak of -2 dBTP. (5) These are exploratory operating values pending listening qualification with the band and FOH, not a universal performance loudness standard. (6) One effective gain applies to both channels of a stereo asset. (7) Original audio files are never modified. (8) No additional normalised full-file copy is permitted. (9) Analysis is bounded, offline and deferred during active playback. (10) The effective gain stays fixed throughout a playback session. (11) Policy changes follow the existing idle-only, staged configuration and activation contracts. (12) Future published builds will pin their gain decisions and policy revisions; publication integration belongs to V4 and ADR 0020, not this milestone. (13) Software evidence and physical listening qualification remain separate.
- What this acceptance is not: it is not a technology selection at that date (ADR 0035 was Proposed then and was accepted later the same day by the V4 prompt as a software architecture decision only), not listening qualification, not operational or concert readiness, and it accepts no other ADR (in particular not ADR 0019, 0020, 0025, 0026 or 0028).

Implementation (V3 milestone, 2026-12-26): [LOUDNESS](../LOUDNESS.md). The deployed default is unchanged: with no `normalization` section, or `enabled: false`, nothing is measured and every cue plays at unity.

## Decision scope

Contract: the gain rule, the opt-in policy, the recording of measurements and the activation rules. The measurement implementation and the place where the gain is applied are technology choices (I11, ADR 0035). Pinning gains into builds integrates with ADR 0020 when it exists (V4).

## Context

ADR 0003 pins unity gain and rejected normalisation. The specification wants measured, never-amplifying attenuation. Conflict C01.

## Decision

- **Default stays unity.** The policy is optional YAML (`normalization.enabled`, default false). Existing installations are unaffected until it is configured; a disabled policy measures nothing, stores nothing and adds nothing to the playback command line.
- **Gain rule.** With valid measurements and no additional authored gain, `gain_db = min(0, target_lufs - measured_lufs, true_peak_ceiling_dbtp - measured_true_peak_dbtp)`. It is never positive, the stricter limit wins, rounding is toward more attenuation, and one gain applies to both channels (SP-22). Quiet material stays at unity. There is no compression, limiting, ReplayGain or per-channel or mid/side correction, and stems are not independently normalised.
- **Policy values.** Target -18 LUFS and ceiling -2 dBTP are the exploratory defaults; configuration accepts a target from -50 to 0 LUFS and a ceiling from -20 to 0 dBTP (finite numbers only), so no configuration can express positive gain.
- **Measurement is separate from policy.** A measurement belongs to content (its SHA-256, the asset identity the cache already uses) and to the analysis method and tool version; the policy and the effective gain are derived from it. A policy change re-derives gains from stored measurements and decodes nothing; changed content or a changed analysis implementation invalidates the stored result.
- **Outcomes are distinct and carry no invented numbers:** valid, unmeasurable (silent, below the gate, too short), unsupported, invalid, failed, timeout, cancelled and deferred. Only valid and unmeasurable results are stored; an interrupted attempt is never committed.
- **Activation.** When the policy is enabled, a staged setlist is activated only if every asset has a playable decision (applied, unity or deliberately bypassed). Anything else refuses the candidate, visibly, and the current valid setlist stays active. A cue of the active setlist whose decision is missing or refusing refuses GO and stays armed; it is never played at silent unity.
- **Bypass.** `normalization.bypass` lists filenames deliberately left at unity. A bypassed asset is reported as bypassed, is not measured, carries no loudness or peak value and is never described as peak-verified. The list is a deliberate YAML edit and is not manageable through the controller protocol.
- **Idle-only and pinned.** Measurement of a newly staged import happens while safely idle (the import's existing playback gate), and a running measurement is given up the moment playback starts. The gain of a session is fixed when it starts. The policy is read at start; a new plan for the active setlist is applied only while idle, never to a running cue. Policy values are changed through the existing staged, confirmed, idle-only configuration transaction and take effect at the next start.
- **Storage.** No normalised copy and no intermediate audio file exist. Metadata is one small record per distinct asset content, under the cache root, counted by the existing usage accounting and removed with the generations that reference it.
- **Inspection.** Per-asset state, measured loudness and true peak, effective gain, validity and policy revision are available through a read-only controller inspection and the diagnostic report. The `cue.status` v1 contract is unchanged.

## Relationship to ADR 0003

ADR 0003 stays Accepted and its text is not edited; its history is preserved. This ADR **amends it for explicitly enabled normalisation only**. ADR 0003's guarantees remain true for every configuration without an enabled policy: the mpv flags `--volume=100 --volume-max=100 --mute=no --replaygain=no --audio-normalize-downmix=no` and no filters are unchanged, Cue still never reads or writes ALSA mixer state, and there is no operator volume command. For an asset with a negative effective gain the player command line additionally carries exactly one `--volume-gain=<dB>`; it never carries an audio filter, ReplayGain or a positive gain. This is an amendment, not a supersession: ADR 0003 is not superseded and its unity-gain test is unchanged.

## Acceptance gates

- **Contract gate (no hardware): satisfied.** Owner decision and values (2026-12-26); I11 (software) loudness and true-peak measurement part, with generated reference signals ([INVESTIGATIONS-I11](../INVESTIGATIONS-I11.md)).
- **Technology gate:** measurement library and where the gain is applied: proposed in ADR 0035, not accepted.
- **Qualification (separate, never a contract gate):** listening comparison with FOH (A13): **NOT RUN**.

## Alternatives

- Keep ADR 0003 and never normalise (valid; retained as the default)
- Always-on normalisation or ReplayGain (rejected: hidden level change, can amplify)
- Normalised full-file copies (rejected by the owner: storage and duplicate assets)

## Consequences

With an enabled policy the player command line gains one flag; the default command line and its test are unchanged. An enabled policy makes GO depend on a pinned decision, so an unanalysed or unmeasurable asset is refused rather than played unverified. The operator edits the bypass list in YAML.

## Validation

Known-wave fixtures and the reference table in [INVESTIGATIONS-I11](../INVESTIGATIONS-I11.md); `test_level_is_pinned_at_unity_gain` stays for the default; amplitude of the real mpv output is measured for attenuated, unity and alternating cues. Listening qualification is a separate, unperformed record.

## Explicitly not decided

Publication of pinned gains in a build (ADR 0020, V4); combined bus peak budgets (A14); multichannel routing; the technology ADR 0035; listening qualification and the final operating values.
