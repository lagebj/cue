# ADR 0012: Shared command boundary and HID command allowlist

Status: Accepted (M3); amended with RESET and the removal of the ACTIVATE dependency.

## Context

The terminal and the controller must behave identically and neither may add playback rules.

## Decision

- The controller calls `CueApp.execute(command)` from its own thread, exactly as the terminal does; `CueApp` serialises it on its lock with playback events. The adapter does not hold that lock, keeps no copy of cue state and does not interpret the outcome beyond recording `last_command`/`accepted` for status.
- The configurable allowlist is `GO`, `STOP`, `NEXT`, `PREVIOUS`, `RESET` (M3 amendment adds `RESET`; the four-button pedal gets it through a gesture). `RELOAD`, `ACTIVATE` and `QUIT` are not available to a controller: `ACTIVATE` is no longer needed because deferred setlists activate automatically when idle (ADR 0008). The configuration validator and the adapter both enforce the allowlist. A controller cannot run shell commands or reach application internals.
- RESET is governed by the engine like every command: accepted only when idle (READY, COMPLETE, ERROR), ignored during STARTING/PLAYING/STOPPING, and it never plays.
- Controller state is a separate `ControllerStatus` on the snapshot (`CueApp.set_controller_status`), independent of the cue state, so a disconnect is never a playback failure and a future display can show both.

## Operator gap (resolved in M3)

The earlier gap (a pending setlist needing a terminal `ACTIVATE`, and `RESET` being terminal-only) is closed: deferred setlists activate automatically at the next idle moment (ADR 0008) and RESET is mappable, on its own button or as the long press of PREVIOUS (ADR 0010).

## Consequences

Controller input cannot weaken any invariant; adding an input transport later means calling `execute` only.

## Validation

`tests/test_hid.py` (PlaybackSafetyTests), `tests/test_hid_m2.py`, `tests/test_hid_config_cli.py`.
