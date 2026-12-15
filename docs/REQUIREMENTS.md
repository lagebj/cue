# Requirements

## V1 acceptance criteria

| Scenario | Expected result |
|---|---|
| Boot without monitor/keyboard | Service starts, first cached cue armed, no audio |
| Valid USB import | Root-level supported audio files sorted alphabetically by filename, copied locally and validated before activation |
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

WAV is preferred (24-bit/48 kHz); FLAC and MP3 are planned supported formats. Use zero-padded names such as 01_Intro.wav. A fixed case-insensitive sort with deterministic tie-break is proposed. Validate and document reset/recovery behaviour. Status display is deferred for initial prototype but required to evaluate stage usability.

## Deferred

MIDI, custom controller, remote USB display, long USB extension choice, multichannel routing, rack construction, physical effects bypass and dry/wet capture. These are not requirements for the first software prototype; physical bypass and feedback should be assessed before live use.
