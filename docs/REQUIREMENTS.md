# Requirements

Behavioural scenarios are specified in [`features/cue.feature`](../features/cue.feature) (each scenario names its verifying tests). This document keeps the product contract and resolved decisions.

## V1 acceptance criteria

| Scenario | Expected result |
|---|---|
| Boot without monitor/keyboard | Service starts, first cached cue armed, no audio |
| Valid USB import | Root-level supported audio files ordered per the setlist contract below, copied locally and validated before activation |
| Invalid/empty import or removal during copy | Previous valid cache retained, error reported |
| USB removed after import | Playback unaffected |
| GO while idle | Only armed cue plays |
| GO while playing | Ignored |
| STOP while playing | Stops and re-arms same cue |
| NEXT/PREVIOUS while idle | Move one position, no wrap |
| NEXT/PREVIOUS while playing | Ignored |
| Natural completion | Arm next; after last cue mark complete |
| Playback failure | Explicit error, no advance |
| Controller disconnect/reconnect | Current clip continues; no phantom command |
| Audio interface missing | Explicit error, no fallback |
| Power/service restart | No automatic playback; valid cached set available |
| Network disabled | All live functions work |

## Setlist contract (M1, ADR 0002)

The source (local directory in M1, USB root later) is the setlist. Audio files (WAV, FLAC, MP3; extension case-insensitive) must be directly in its root. Subdirectories, hidden files, symbolic links and other files are ignored. Order: files named `<digits>_<name>` first by numeric value (any padding width), then the rest alphabetically (case-insensitive, original name as tie-break). Duplicate prefixes are allowed with a warning; gaps are fine. Timestamps, metadata and enumeration order never matter. A candidate is activated only if every file passes ffprobe inspection and a full ffmpeg decode; otherwise it is rejected with per-file diagnostics. An empty source yields EMPTY. WAV 24-bit/48 kHz is preferred. Status display beyond the terminal is deferred but required to evaluate stage usability.

## Resolved behaviour (M1) — for owner review

These resolve ambiguities not settled by the table above.

1. **ERROR recovery**: nothing is retried automatically. GO is ignored in ERROR. STOP acknowledges the error and re-arms the same cue; NEXT, PREVIOUS and RESET re-arm (and clear the error).
2. **COMPLETE**: only RESET leaves it (arms cue 1). GO/NEXT/PREVIOUS/STOP are ignored.
3. **EMPTY**: all commands are ignored.
4. **RESET** is accepted in READY, COMPLETE and ERROR; ignored during STARTING/PLAYING/STOPPING.
5. **STOP** while STOPPING, READY, COMPLETE or EMPTY is ignored.
6. **Failure while stopping**: if the player process is confirmed dead after a STOP request the cue is re-armed (stopped); only a process that cannot be terminated yields ERROR.
7. **Natural end racing with STOP**: STOP wins; the same cue is re-armed and nothing advances.
8. **Invalid or empty setlist at startup**: Cue stays up in EMPTY with diagnostics; it never activates a partial set. The development-only `RELOAD` command rescans while idle; a failed or empty reload keeps the previous valid setlist.
9. **Progress** in snapshots is a wall-clock estimate from confirmed start, not an mpv position.
10. **Shutdown** (QUIT, end of input, SIGINT, SIGTERM) stops playback and releases resources; it does not wait for natural completion.

## Output level (ADR 0003)

Cue plays every file at fixed unity gain: no volume control, ReplayGain, normalisation or filters. Output level is managed on the analog side (interface control, ALSA mixer, FOH or recording rig). Files should be mastered to a consistent level, for example peaks at or below -1 dBFS. Cue never changes mixer state.

## Deferred

MIDI, custom controller, remote USB display, long USB extension choice, multichannel routing, rack construction, physical effects bypass and dry/wet capture. These are not requirements for the first software prototype; physical bypass and feedback should be assessed before live use.
