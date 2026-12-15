# ADR 0010: HID event processing and reconnect safety

Status: Accepted (M3). Event codes of the reference pedal are unverified.

## Context

A controller command starts and stops live audio. Recovering a device (connect, reconnect, event overflow) must never be misread as an operator action.

## Decision

- Only `EV_KEY` events from the selected node are interpreted. Value 1 is a press, 0 a release, 2 an auto-repeat; only a press for a key that is not already considered held produces a command. Release, repeat, duplicate presses, unmapped keys and every other event type produce nothing. Raw values are never used as command names: the key code is looked up in the configured mapping.
- Each device session starts by granting access, discarding queued events (`drain`), then reading the kernel key state (`EVIOCGKEY`). Keys down at that moment are unarmed until their release is seen. Nothing buffered by an earlier session can act because every session opens a fresh file descriptor.
- `SYN_DROPPED` suppresses input (`sync_lost`) until the next `SYN_REPORT`, then resynchronises from the kernel key state exactly as above. Keys pressed and released inside the lost window are lost, never replayed.
- Device removal (`ENODEV`/closed fd) clears input state, releases the grab and handle, reports `disconnected` and keeps searching. It never touches the cue engine or the player.
- No time-based debounce. Held keys and duplicate presses are suppressed by state, and no bounce has been observed on a real pedal; adding a window would also swallow legitimate rapid presses. Revisit only with evidence from the real controller during acceptance.
- No long-press, double-press, chord or multi-function behaviour.
- Worker exceptions are logged and reported as `error`; the worker releases the device and retries. A failure of `CueApp.execute` for one press is logged and the device keeps running.

## Alternatives

Replaying or resolving held keys as presses on reconnect (violates "recovery is not an action"); resynchronising by reconnecting the device (heavier, same result); a fixed debounce interval (unjustified).

## Consequences

A press made while the device is reconnecting or resynchronising is intentionally lost; the operator presses again. Pressing and releasing inside a single read before the session is ready is also ignored.

## Validation

`tests/test_hid.py` (PressTrackerTests, InputTests, HeldButtonTests, PlaybackSafetyTests), `tests/test_hid_mpv.py` (real mpv, null output).
