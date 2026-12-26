# ADR 0035: Measure with the ffmpeg ebur128 filter and apply attenuation with mpv's volume gain

Status: Proposed (owner approval required). Implemented as software behind the opt-in policy of ADR 0022, which is Accepted; this selection is not accepted, no hardware evidence exists, and nothing is enabled on the appliance.

Depends on: ADR 0022

Proposal reference: P07 technology (spec §7.3, investigation I11). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

## Decision scope

Technology: which existing tool measures integrated loudness and true peak, how it is run, and where the gain is applied. The contract (gain rule, opt-in, activation) is ADR 0022 and does not wait for this ADR.

## Context

ADR 0022 requires a qualified, offline, bounded measurement and a playback attenuation through the existing backend. The owner asked for the evaluation of existing tools and not a custom algorithm. The evidence is in [INVESTIGATIONS-I11](../INVESTIGATIONS-I11.md).

## Proposal

- **Measurement:** one `ffmpeg` subprocess per asset running the `ebur128` filter with `peak=true`, decoding the stream to a null sink (`ffmpeg` is already a runtime package, used by import validation; no new dependency). The result is read from the filter's summary with a strict parser; any other shape is a failure, never a guess. The implementation and version (`ffmpeg 7.1.6-0+deb13u1` on the development image), the method revision and the parameters are stored with each result.
- **Bounding:** one measurement at a time; `ionice -c 3`, `nice -n 19`, `prlimit` CPU and address-space limits when those tools exist; one decoder thread; a per-asset wall-clock budget; the whole process group is killed on cancel, deferral or timeout.
- **Gain application:** mpv's `--volume-gain=<dB>` on the per-session mpv command line, only when the effective gain is negative; the unity command line is unchanged. The gain is a property of the process, so it cannot carry over to another cue.
- **Resolution:** the filter prints 0.1 LU and 0.1 dB; the documented tolerance is ±0.15.

## Alternatives

- **libebur128** (Debian `libebur128-1`, MIT) through `ctypes` with an ffmpeg decode pipe: matches the reference true peak more closely on one pathological fixture, but adds a binding, a pipe and a package dependency for no contract benefit. A viable fallback if a later qualification needs 0.01 dB resolution.
- **ffmpeg `loudnorm` analysis pass** (JSON output): finer print resolution but a different, normaliser-oriented implementation and a 0.05 LU offset on a reference tone.
- **mpv with the lavfi `ebur128` filter:** no extra binary, but the result is only available through the log stream.
- **A pure-Python algorithm (numpy or hand written):** rejected by the owner's preference for mature implementations.
- **A lavfi `volume` filter for the gain:** works, but adds a filter chain to a path ADR 0003 keeps filterless; `--volume-gain` is a single scalar.

## Acceptance gates

- **Owner decision** on this selection (not given).
- **Hardware qualification:** `--volume-gain` through the real ALSA path and USB interface on the OptiPlex, measured at the interface output (NOT RUN). Software evidence measured mpv's decoded PCM output, not the hardware.
- **Listening qualification** (A13, via ADR 0022): NOT RUN.

## Consequences

The appliance needs nothing new. A Debian update of ffmpeg changes the tool identity, which invalidates stored measurements and re-measures once while idle. mpv before 0.38 has no `--volume-gain`; Debian 13 ships 0.40.

## Validation

Reference-signal tests and scripted failure tests (`tests/test_loudness.py`), real-mpv amplitude tests (`tests/test_normalization_playback.py`).

## Explicitly not decided

Anything beyond this selection; 0.01 dB measurement resolution; the real-hardware gain path.
