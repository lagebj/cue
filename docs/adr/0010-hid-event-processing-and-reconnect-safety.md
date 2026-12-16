# ADR 0010: HID event processing and reconnect safety

Status: Accepted (M3); amended with the optional long-press gesture. Event codes and button feel of the reference pedal are unverified.

## Context

A controller command starts and stops live audio. Recovering a device (connect, reconnect, event overflow) must never be misread as an operator action.

## Decision

- Only `EV_KEY` events from the selected node are interpreted. Value 1 is a press, 0 a release, 2 an auto-repeat; only a press for a key that is not already considered held produces a command. Release, repeat, duplicate presses, unmapped keys and every other event type produce nothing. Raw values are never used as command names: the key code is looked up in the configured mapping.
- Each device session starts by granting access, discarding queued events (`drain`), then reading the kernel key state (`EVIOCGKEY`). Keys down at that moment are unarmed until their release is seen. Nothing buffered by an earlier session can act because every session opens a fresh file descriptor.
- `SYN_DROPPED` suppresses input (`sync_lost`) until the next `SYN_REPORT`, then resynchronises from the kernel key state exactly as above. Keys pressed and released inside the lost window are lost, never replayed.
- Device removal (`ENODEV`/closed fd) clears input state, releases the grab and handle, reports `disconnected` and keeps searching. It never touches the cue engine or the player.
- No time-based debounce. Held keys and duplicate presses are suppressed by state, and no bounce has been observed on a real pedal; adding a window would also swallow legitimate rapid presses. Revisit only with evidence from the real controller during acceptance.
- Long press (optional, M3 amendment): a button mapped as `{short: X, long: Y}` is a gesture button. Its press only starts a monotonic-clock timer; releasing before `long_press_seconds` (default 1.5, bounded 0.3-10) issues `X` once, on release; reaching the threshold issues `Y` once, while the button is still held, and the later release issues nothing. A release arriving at or after the threshold also counts as long. Auto-repeats and duplicate presses never add commands. The reader wakes at the deadline (read timeout shrinks to it). A gesture starts only from a fresh press edge in a synchronised session: a key held at connect, reconnect or resync never starts one, and disconnect, reconnect, resync and `SYN_DROPPED` cancel any gesture in progress without a command. Gestures are limited to different `NEXT`/`PREVIOUS`/`RESET` commands (never GO or STOP, which stay immediate), and every other button keeps acting on press. Buttons without a `long` mapping have no gesture and no delay. Short press on a gesture button is therefore delayed until release; that is intended.
- No double-press, chord, or other multi-function behaviour.
- Worker exceptions are logged and reported as `error`; the worker releases the device and retries. A failure of `CueApp.execute` for one press is logged and the device keeps running.

## Alternatives

Replaying or resolving held keys as presses on reconnect (violates "recovery is not an action"); resynchronising by reconnecting the device (heavier, same result); a fixed debounce interval (unjustified).

## Consequences

A short press on a gesture button acts on release, not on press. A press made while the device is reconnecting or resynchronising is intentionally lost; the operator presses again. Pressing and releasing inside a single read before the session is ready is also ignored.

## Validation

`tests/test_hid.py` (PressTrackerTests, InputTests, HeldButtonTests, PlaybackSafetyTests), `tests/test_hid_mpv.py` (real mpv, null output).
