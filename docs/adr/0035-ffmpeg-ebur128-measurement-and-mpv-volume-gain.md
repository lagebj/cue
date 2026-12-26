# ADR 0035: Measure with the ffmpeg ebur128 filter and apply attenuation with mpv's volume gain

Status: Accepted (owner, 2026-12-26, milestone V4 prompt) as a **software architecture decision**. Implemented as software behind the opt-in policy of ADR 0022; hardware gain-path validation, OptiPlex performance testing and the A13 listening qualification are outstanding (NOT RUN) and nothing is enabled on the appliance.

Depends on: ADR 0022

Proposal reference: P07 technology (spec §7.3, investigation I11). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

## Acceptance history

- **2026-12-26, owner (V4 milestone prompt):** accepted the selection of the FFmpeg EBU R128 (`ebur128`) measurement and mpv `volume` gain as the software architecture. This is **not** hardware gain-path validation, not OptiPlex performance testing, not A13 listening qualification, not operational or concert readiness and not deployment; the exploratory -18 LUFS / -2 dBTP values of ADR 0022 remain pending listening. The measurement's persistence and the pinning of the approved gain into published builds follow ADR 0020 (V4.2).

## Decision scope

Technology: which existing tool measures integrated loudness and true peak, how it is run, and where the gain is applied. The contract (gain rule, opt-in, activation) is ADR 0022 and does not wait for this ADR.

## Context

ADR 0022 requires a qualified, offline, bounded measurement and a playback attenuation through the existing backend. The owner asked for the evaluation of existing tools and not a custom algorithm. The evidence is in [INVESTIGATIONS-I11](../INVESTIGATIONS-I11.md).

## Proposal

- **Measurement:** one `ffmpeg` subprocess per asset running the `ebur128` filter with `peak=true`, decoding the stream to a null sink (`ffmpeg` is already a runtime package, used by import validation; no new dependency). The result is read from the filter's summary with a strict parser; any other shape is a failure, never a guess. The implementation and version (`ffmpeg 7.1.6-0+deb13u1` on the development image), the method revision and the parameters are stored with each result.
- **Bounding:** one measurement at a time; `ionice -c 3`, `nice -n 19`, `prlimit` CPU and address-space limits when those tools exist; one decoder thread; a per-asset wall-clock budget; the whole process group is killed on cancel, deferral or timeout.
- **Gain application:** mpv's `--volume-gain=<dB>` on the per-session mpv command line, only when the effective gain is negative; the unity command line is unchanged. The gain is a property of the process, so it cannot carry over to another cue.
- **Resolution and conservative ceiling (review finding F03):** the filter prints 0.1 LU and 0.1 dB, so a printed true peak stands for a real peak up to 0.05 dB higher. A ceiling decision therefore uses an **upper bound, the printed true peak plus 0.10 dB** (0.05 dB print half-step plus a 0.05 dB allowance that covers the 0.03 dB largest divergence from libebur128 seen on the generated fixtures). The bound is applied when the gain is derived, never stored: a stored record keeps the raw printed values, the decision keeps both the raw value and the bound, and the effective attenuation is derived from the bound. No bound is applied to loudness (the target is an operating value, not a safety limit). Gain rounding is toward more attenuation. This is the demonstrated limit of the evidence, not a guarantee of exactness beyond it; a source whose printed peak is exactly on the ceiling receives -0.1 dB, and material at or below ceiling - 0.1 dB keeps unity.
- **Content identity (F01):** a measurement is a property of content. Before a stored or remembered result is used, the planner establishes that the cached file really has the recorded SHA-256: files staged by the same import were hashed by that import (the planner trusts that only while the file's inode, size and modification time are unchanged); every other asset (the restored active setlist, an identical reinsertion, a policy change after a restart) is hashed by the planner while idle, outside the arbitration lock and yielding to playback, once per process for an unchanged file. A mismatch refuses the asset ("content does not match its recorded identity"): it is not measured as the old content, nothing is stored under the old digest, the manifest is not rewritten, and the last valid setlist stays active. A file whose signature changes while it is being measured is refused the same way. The GO path never hashes or measures. With normalisation disabled nothing changes: `verify_on_start` keeps its existing meaning. The cache is managed storage that only Cue writes; the planner does not (and cannot) prevent a process with write access (root, a maintainer) from altering a file after preparation, which `verify_on_start: checksums` and the next preparation detect.
- **Verified identity stays bound (F07):** verification returns an immutable result (expected digest plus the signature of the bytes actually read: device, inode, size, mtime, ctime, mode; one descriptor, checked before and after the read). The analysis lifecycle (playback gate, deferral, stored-measurement lookup, decode end, record write) compares the file's current signature with it and never takes a fresh baseline in place of the verified one; a difference voids the verification, the digest is verified again (at most three times per asset per preparation) or the asset is refused, and nothing measured from the replacement is stored or remembered. A baseline is taken only after the file's last change is 50 ms old (coarse kernel timestamps); the settling is strictly bounded (50 ms per pass, three passes) and independent of the wall clock: an unrelatable timestamp (future change time, clock step) makes the baseline untrusted, never waited for, and backed by content hashing at each later check. The importer takes these signatures only when a level policy is enabled; disabled, its V1 verification is untouched. The importer's hand-over signature is accepted only if identical before and after hashing. The trust boundary is unchanged: Cue-owned managed cache, verified during preparation; later external writes are outside the guarantee and are not monitored. Records of the earlier method revision are stale (`ebur128-ffmpeg-v3`).
- **Stream identity (F02):** a normalised asset must contain exactly one audio stream, mono or stereo. Two or more audio streams, none, or more than two channels are **unsupported** and refuse the asset (explicit reason) because no stream selection exists and the measured stream (`-map 0:a:0`) could differ from the one mpv plays. The probe reads the content (`ffprobe`), not the file extension. An explicit `bypass` entry remains a deliberate, unverified unity-gain choice and is the only way such an asset can play with normalisation enabled; it is reported as bypassed, never as normalised or peak-verified.
- **Lifecycle (F04):** cancellation and playback priority are consulted before a process is started (including the version probe), between the probe and the decode, while a process runs, after it has finished and before a result is accepted; the planner again before a result is persisted and before a candidate is admitted. A fast tool therefore cannot slip a result past a cancellation. Analyser output is read by bounded drains that keep only the last 64 KiB of each stream (memory per stream is at most that plus one 64 KiB read) while the rest streams past and is counted, and the process group is killed and reaped on every exit, also when a callback raises.
- **Storage admission (F05):** a record write is admitted only if three allocation blocks (temporary file, replaced record, directory block) fit under both the configured cache maximum and the free-space reserve; nothing is evicted to make room for optional metadata. A valid result that cannot be persisted is kept in a bounded per-process memory (256 results) and reported with the note "measurement not persisted"; it is never confused with an invalid measurement and may be measured again after a restart.
- **Method revision:** `ebur128-ffmpeg-v3` (single-stream policy and resolution interpretation); records made under v1 are stale and measured again once.

## Alternatives

- **libebur128** (Debian `libebur128-1`, MIT) through `ctypes` with an ffmpeg decode pipe: matches the reference true peak more closely on one pathological fixture, but adds a binding, a pipe and a package dependency for no contract benefit. A viable fallback if a later qualification needs 0.01 dB resolution.
- **ffmpeg `loudnorm` analysis pass** (JSON output): finer print resolution but a different, normaliser-oriented implementation and a 0.05 LU offset on a reference tone.
- **mpv with the lavfi `ebur128` filter:** no extra binary, but the result is only available through the log stream.
- **A pure-Python algorithm (numpy or hand written):** rejected by the owner's preference for mature implementations.
- **A lavfi `volume` filter for the gain:** works, but adds a filter chain to a path ADR 0003 keeps filterless; `--volume-gain` is a single scalar.

## Acceptance gates

- **Owner decision** on this selection (not given).
- **Decision-readiness (2026-12-26, after review remediation):** software evidence is complete for what software can show (reference signals, conservative ceiling, identity, stream policy, lifecycle, storage admission, real mpv amplitude). The owner can decide on the selection now; nothing in this ADR depends on hardware to be decided, but production use should wait for the two qualifications below.
- **Hardware qualification:** `--volume-gain` through the real ALSA path and USB interface on the OptiPlex, measured at the interface output (NOT RUN). Software evidence measured mpv's decoded PCM output, not the hardware.
- **Listening qualification** (A13, via ADR 0022): NOT RUN.

## Consequences

The appliance needs nothing new. A Debian update of ffmpeg changes the tool identity, which invalidates stored measurements and re-measures once while idle. mpv before 0.38 has no `--volume-gain`; Debian 13 ships 0.40.

## Validation

Reference-signal tests and scripted failure tests (`tests/test_loudness.py`), real-mpv amplitude tests (`tests/test_normalization_playback.py`).

## Explicitly not decided

Anything beyond this selection; 0.01 dB measurement resolution; the real-hardware gain path.
