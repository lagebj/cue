# ADR 0012: Shared command boundary and HID command allowlist

Status: Accepted (M3). One operator-visible gap is recorded below and left to the owner.

## Context

The terminal and the controller must behave identically and neither may add playback rules.

## Decision

- The controller calls `CueApp.execute(command)` from its own thread, exactly as the terminal does; `CueApp` serialises it on its lock with playback events. The adapter does not hold that lock, keeps no copy of cue state and does not interpret the outcome beyond recording `last_command`/`accepted` for status.
- The configurable allowlist is `GO`, `STOP`, `NEXT`, `PREVIOUS`; the configuration validator and the adapter both enforce it. `RESET`, `RELOAD`, `ACTIVATE` and `QUIT` are not available to a controller. A controller cannot run shell commands or reach application internals.
- Controller state is a separate `ControllerStatus` on the snapshot (`CueApp.set_controller_status`), independent of the cue state, so a disconnect is never a playback failure and a future display can show both.

## Operator gap (not changed here)

`ACTIVATE` applies a validated setlist that was deferred because playback was active or a GO won the race (ADR 0008). It is idle-only, replaces what the next GO plays and changes the armed cue, so it is not exposed through a pedal. With only four pedal buttons such a **pending** setlist can be activated only from the terminal (`ACTIVATE`). Pending setlists are rare (an insertion during playback). Owner decision pending: leave as is, or add an explicit, idle-only ACTIVATE mapping (possibly requiring a distinct button).
Also `RESET` (first cue) is terminal-only; after the last cue (COMPLETE) the set can be re-armed only from the terminal; whether a pedal should offer this is likewise an owner decision.

## Consequences

Controller input cannot weaken any invariant; adding an input transport later means calling `execute` only.

## Validation

`tests/test_hid.py` (PlaybackSafetyTests), `tests/test_hid_m2.py`, `tests/test_hid_config_cli.py`.
