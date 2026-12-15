# ADR 0001: One mpv process per playback session, controlled over JSON IPC

Status: Accepted (M1; pending owner review of latency on the appliance)

## Context

Cue must distinguish natural completion from stop, failure and process death, reject stale events, never play two cues at once and clean up reliably. mpv owns decoding and output. Observed with mpv 0.40 in the devcontainer: mpv emits `playback-restart` even when audio output initialisation fails, and then reports `end-file` with reason `error`; with `--idle=yes` and an IPC socket it stays alive between files.

## Decision

- Use mpv JSON IPC (Unix socket in an application-owned 0700 directory). No raw mpv arguments are configurable.
- Start one mpv process per playback session (`--idle=yes`, connect, then `loadfile`). The session id is the engine generation. The process, socket and event stream belong to exactly one session, so late events cannot reach another session.
- Playback is confirmed started only when `playback-restart` and a non-null `current-ao` property change (observed via `observe_property`, ordered with other events) have both arrived. Natural completion is only `end-file` reason `eof` after a confirmed start. STOP sends `quit` (killed after `stop_timeout_seconds`).
- The adapter emits `started` at most once and exactly one terminal event (`ended`/`stopped`/`error`) after the process has been reaped. The cue engine decides what each event means.
- Safety options are fixed: `--no-config --no-video --loop-file=no --loop-playlist=no --keep-open=no --audio-fallback-to-null=no`, explicit `--ao`.

## Alternatives

- One long-lived mpv with a playlist: lower start latency, but stale-event isolation, crash recovery and cleanup become the application's problem, and mpv playlist/auto-advance behaviour conflicts with the cue contract.
- `--input-ipc-server` plus polling `time-pos`/`idle-active`: racy for short clips.
- Subprocess exit code only: cannot distinguish stop, failure and completion, nor confirm start.

## Consequences

- Each GO pays mpv process start-up (a few tens of milliseconds in the container; unmeasured on the appliance). If this is unacceptable on the Dell, revisit with a measured design and supersede this ADR.
- A hung mpv during playback is only detected when the operator STOPs (then killed after the timeout); there is no liveness heartbeat during playback.
- Null-output tests prove the lifecycle logic, not ALSA hardware behaviour.

## Validation

`tests/test_mpv_integration.py` (real mpv, null output; bad-ALSA-device failure path) and the physical procedure in `docs/ACCEPTANCE.md`.
