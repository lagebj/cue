# Loudness analysis and attenuation-only normalisation (V3)

Contract: [ADR 0022](adr/0022-attenuation-only-loudness-normalisation.md) (Accepted by the owner, 2026-12-26). Technology: [ADR 0035](adr/0035-ffmpeg-ebur128-measurement-and-mpv-volume-gain.md) (**Accepted** by the owner on 2026-12-26 as a software architecture decision only; hardware gain-path validation, OptiPlex performance testing and A13 listening are NOT RUN). Evidence: [INVESTIGATIONS-I11](INVESTIGATIONS-I11.md) (loudness and true-peak part only). Everything here is software evidence from generated signals and the development container. **Listening qualification (A13), the real ALSA and USB gain path, and measurement time on the OptiPlex are NOT RUN.** Nothing is deployed and the feature is disabled unless the operator enables it.

## What it does

When enabled, Cue measures each imported audio file once (integrated loudness in LUFS and true peak in dBTP), derives one gain per file and plays the file with that gain. The gain only attenuates. Original files are never modified, no normalised copy is written, and there is no compression, limiting, ReplayGain, per-channel or dynamic processing.

```
gain_db = min(0, target_lufs - measured_lufs, true_peak_ceiling_dbtp - measured_true_peak_dbtp)
```

The stricter limit wins; the result is rounded on a 0.01 dB grid toward more attenuation, so rounding never moves toward the ceiling. The measured true peak is printed by the analyser at 0.1 dB resolution, so the **ceiling decision uses an upper bound: the printed true peak plus 0.10 dB** (documented in ADR 0035 and I11); loudness uses the printed value. A file printed at exactly the ceiling therefore receives -0.1 dB, and a file at or below ceiling - 0.1 dB keeps unity. The examples below show the bare rule applied to the numbers shown; the inspection reports the raw value, the bound and the resulting gain separately. One gain applies to both channels of a stereo file. With the exploratory values (-18 LUFS, -2 dBTP):

| Measured | Gain | Why |
|---|---|---|
| -12 LUFS, -0.5 dBTP | -6.0 dB | loudness limit (-6 dB) is stricter than the peak limit (-1.5 dB) |
| -23 LUFS, -5 dBTP | 0 dB | already quieter than the target; never amplified |
| -20 LUFS, -0.5 dBTP | -1.5 dB | the peak limit is stricter: a file quieter than the target is still attenuated if it would exceed the ceiling |

Neither limit can ever raise the level: when both are positive the gain is 0 dB.

## Enable and disable

Default: nothing configured, nothing measured, every cue plays at unity (ADR 0003). To enable, add to the YAML configuration (source mode `cache`; an enabled policy is rejected in `directory` mode):

```yaml
normalization:
  enabled: true
  target_lufs: -18.0              # -50 .. 0, finite
  true_peak_ceiling_dbtp: -2.0    # -20 .. 0, finite
  bypass: []                      # plain filenames deliberately left at unity
```

Disable with `enabled: false` or by removing the section: gains return to unity at the next start, stored records are pruned with their generations, and nothing else changes. Values may be edited by hand or staged through the simulated management configuration contract (`normalization.enabled`, `target_lufs`, `true_peak_ceiling_dbtp`; restart-only, confirmed, idle-only, rolled back on failure). `bypass` is YAML-only on purpose. Config never changes what is playing: a new policy is read at the next start.

The target and the ceiling interact through the formula above: a lower target attenuates more material; a lower ceiling attenuates material with high peaks. Both are exploratory values pending listening with the band and FOH, not a standard.

## Quiet, silent, short and invalid material

| Situation | Outcome | Effect with an enabled policy |
|---|---|---|
| quieter than the target, peaks under the ceiling | valid | 0 dB (unity) |
| digital silence, below the measurement gate (-70 LUFS), shorter than 400 ms | unmeasurable | refused (activation fails; GO refused) unless the file is in `bypass` |
| more than two channels, no audio stream, **more than one audio stream** | unsupported | refused (a normalised asset has exactly one audio stream; no stream selection exists) |
| not decodable, truncated, **content that does not match its recorded identity or changed during analysis** | invalid | refused; the manifest is never rewritten and no record is stored |
| tool missing, killed, unreadable file | failed | refused |
| exceeded the time budget | timeout | refused |
| stopped by shutdown or removal | cancelled | nothing stored |
| playback started | deferred | analysis resumes when idle |

No outcome other than valid carries a number; there are no placeholder zeros. A bypassed file plays at unity, is not measured, and is reported as bypassed. It is never described as peak-verified. A gain beyond -60 dB is refused.

## Lifecycle

1. A USB setlist is staged and validated as before. If the policy is enabled, each file's SHA-256 (the cache identity) is looked up in the measurement store; missing ones are measured, one at a time, while the appliance is idle.
2. The result is stored as one small JSON record per content digest under `<cache>/measurements/`, tagged with the method and tool version. A different tool version or method (now `ebur128-ffmpeg-v3`) makes a record stale (re-measured once). Only valid and unmeasurable results are stored.
3. If every file has a playable decision (applied, unity or bypassed), the candidate activates with its gain plan. Otherwise the candidate is refused, the last valid setlist stays active and the reason is visible. The same applies to a changed policy: gains are re-derived from the stored records without decoding.
4. At startup with an enabled policy the active setlist is planned in the background; GO for a cue without a pinned decision is refused (the cue stays armed, nothing advances). Boot, recovery and reconnection never start audio.
5. GO reads the pinned gain under the arbitration lock, passes it to mpv as one `--volume-gain=<dB>` and keeps it for the session. A new plan is applied to the active setlist only while idle.
6. Cache cleanup removes records of evicted generations; records of the active, protected or pending generations are never removed, and nothing is pruned if a retained manifest cannot be read.

## Content identity before reuse

A stored measurement is used only for the exact content it was made from. The restored active setlist, an identical reinsertion and a policy change after a restart are hashed (SHA-256, the cache's asset identity) by the import worker while idle, outside the arbitration lock, yielding to playback, once per process for a file whose inode, size and modification time do not change; files staged by the same import were hashed by that import and are not hashed again. A mismatch (for example a same-size replacement) refuses the asset, stores nothing under the old digest and leaves the last valid setlist active; recovery is the existing one (`verify_on_start: checksums` at startup, then re-import from the USB stick). Cue cannot prevent a process with write access to the cache directory from altering a file after preparation; the cache is managed storage that only Cue writes. With normalisation disabled none of this applies and `verify_on_start` is unchanged.

### How the verified identity stays bound (review finding F07)

Verifying a file yields one small immutable result: the expected SHA-256 and the **signature of the exact bytes that were read** (device, inode, size, modification time, change time, mode; the read uses one open descriptor that must agree with the path before and after). That result is carried, not re-derived: after any wait (the playback gate, a deferral), before a stored measurement is used, when a decode ends and just before a record is written, the file's current signature is compared with the verified one. If it differs, the verification is void: the expected digest is verified again against the file as it is now (at most three times per asset in one preparation, no open-ended retry); if the digest still matches, preparation continues with the new signature, otherwise the asset is refused, and nothing measured from the replacement is stored, remembered or turned into a decision. Restoring the genuine file therefore needs only a new preparation, which verifies it afresh and measures it correctly; no contaminated record survives because none is ever written. Because the kernel's coarse timestamps can leave two writes inside one tick indistinguishable, a baseline is only taken once the file's last change is at least 50 ms old. The settling wait is **strictly bounded**: at most 50 ms per pass and three passes per call (150 ms), whatever the system clock or the file timestamps say, it ends at once on cancellation or an expired import deadline, and it never runs under the arbitration lock or in GO. Correctness does not depend on an accurate wall clock (the appliance is offline and its clock may be wrong or reset): a change time in the future, or a clock that moved while settling, says nothing about the file's age, so that baseline is marked **untrusted** and is never waited for; every later check of an untrusted baseline (before the analysis, after it) is backed by hashing the content again instead of comparing signatures alone, so timestamp uncertainty can slow a preparation down but can never establish a false verification. With normalization disabled none of this exists: the importer performs exactly its V1 hashing and checksum checks, takes no signatures and reads no clock. The importer hands the planner a signature only if it was identical before and after hashing the staged file (or the checksum pass over a retained generation); otherwise the planner hashes the file itself. Measurement-record method is now `ebur128-ffmpeg-v3`: records made under the earlier lifecycle cannot be told apart from correct ones, so they are measured again once (audio is never touched or copied). GO, STOP and the arbitration lock never perform any of this; all of it runs on the import worker and yields to playback.

The boundary is unchanged: Cue owns the managed cache, verifies during preparation and binds measurements to the verified content. A write made by another process after preparation (root, a maintainer) is outside the guarantee and is not monitored.

## Playback independence and resource limits

Analysis, hashing and file reads never run in the GO path or under the arbitration lock. One measurement runs at a time in one `ffmpeg` process (own process group, `ionice -c 3`, `nice -n 19`, `prlimit` CPU 600 s and address space 4 GiB, one thread), with a per-asset budget of 300 s and the import's own timeout. Cancellation and playback priority are checked before any process starts (version probe included), between the probe and the decode, while it runs, after it finishes and before its result is accepted, persisted or admitted, so even a fast tool cannot slip a result past them. Tool output is read through bounded drains (the last 64 KiB per stream is kept; the rest is counted and dropped as it streams past). When playback starts, a running measurement is killed (group included) and deferred; nothing partial is stored, and it restarts when idle. Reference footprint (development container, 10-minute stereo FLAC): 1.9 s wall, 57 MB resident. The OptiPlex is not measured. Extra storage: one record of at most 4 KiB per distinct file, counted in the cache usage. A record write is admitted only if three allocation blocks fit under the configured cache maximum and the free-space reserve, and nothing is evicted for it; if it is refused (or the write fails, for example ENOSPC) the valid result stays in a bounded per-process memory (256 results), the inspection shows the note "measurement not persisted", and the file may be measured again after a restart. Playback is not prevented by a failure to persist.

## Dependencies (all offline, no new packages)

`ffmpeg` and `ffprobe` (already required), `mpv` 0.38 or later for `--volume-gain` (Debian 13 ships 0.40), `ionice` and `prlimit` (util-linux), `nice` (coreutils). If the priority tools are missing the measurement still runs without them. If `ffmpeg` is missing with an enabled policy, measurement fails and the candidate is refused; nothing is substituted.

## Failure behaviour

Every failure refuses visibly and never advances, silently plays at unity or falls back. A refused import uses the existing failed import status with detail text; a refused GO is reported as a refusal and leaves the cue armed.

## Inspection and controller contracts

- `inspect.normalization` (simulated controller, read-only, permission `inspect`, every mode, served from memory): policy values and revision, activity (disabled, waiting, analyzing, deferred, idle, refused), per-asset state (applied, unity, bypassed, unmeasurable, missing, failed), LUFS, dBTP, gain, validity, digest prefix, tool, and policy revision; at most 64 assets with a truncation flag; text sanitised.
- `cue diagnose` prints a "level policy" section with the same facts from the stored records.
- `cue.status` v1 is unchanged: no new field, state or value.
- Managed settings: see [CONFIGURATION-CONTRACT](CONFIGURATION-CONTRACT.md).

## Not in this milestone

Publication and pinning of gains in builds (V4, ADR 0020), combined bus budgets, multichannel and Bus A/B, new engines, ZenPad features, normalised copies, compression and limiting, dynamic normalisation.

## Operator qualification procedure (future rehearsal) — NOT PERFORMED

This procedure has **not** been performed. Automated tests do not satisfy it. Run it only on the operator's decision, on the OptiPlex with the real interface, PA and band and FOH.

1. Record the baseline: policy disabled, play the representative songs at the usual interface level and note FOH's impression of relative levels.
2. Enable the policy with the exploratory values; import the same setlist and wait for analysis to complete while idle (`cue diagnose`; check every file is applied, unity or deliberately bypassed).
3. Record each file's measured LUFS, dBTP and gain from the inspection or diagnostics.
4. Play the same songs in the same order and compare perceived levels with FOH, noting where the target or ceiling should differ.
5. Press GO while a second USB setlist is being imported and confirm playback starts without delay and analysis resumes only after the cue ends.
6. Confirm a silent or corrupt file is refused and that a deliberate bypass is visible.
7. Measure the output at the interface if equipment allows, to confirm the attenuation through ALSA matches the recorded gain.
8. Record the outcome, any proposed values and the date in [ACCEPTANCE](ACCEPTANCE.md); only then may A13 be reviewed by the owner.
