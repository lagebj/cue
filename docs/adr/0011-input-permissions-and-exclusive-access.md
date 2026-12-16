# ADR 0011: Input device permissions and exclusive access

Status: Accepted (M3). udev behaviour is verified only on the appliance.

## Context

Event nodes are `root:input 0660`. Cue must run unprivileged (ADR 0005), so it needs read access to one node, and a keyboard-like pedal would otherwise also type into the Linux console.

## Decision

- Access is granted by a udev rule matching only the configured USB `idVendor`/`idProduct` and the `event[0-9]*` nodes of that device, setting `GROUP="cue-input"`, `MODE="0660"` (`deployment/udev/70-cue-controller.rules.example`). The Cue user is added to `cue-input` (later, the M4 service account). Cue never changes permissions, never uses `sudo`, setuid helpers or wrappers, and is never run as root for input.
- Cue takes an exclusive evdev grab (`EVIOCGRAB`) on the one positively identified device by default (`controller.exclusive: true`), so pedal keystrokes cannot reach the console or another reader, and a second Cue instance cannot also control the pedal (its grab fails with `grab_failed`, which accepts no input and is retried). The grab is released on disconnect, on a worker fault and on shutdown (closing the descriptor also releases it if the process dies).
- `exclusive: false` exists as an explicit diagnostic mode; it logs a warning and gives no protection against a second reader.
- Never grabs or opens anything that is not the matched node.

## Alternatives

Adding Cue to the `input` group (reads every keyboard on the machine: rejected); `uaccess` tags (need a logged-in seat, absent on a headless appliance); world-readable event nodes (rejected); a root helper (rejected).

## Consequences

Anyone in `cue-input` can read that pedal's events: it is a dedicated device. An unrelated keyboard is unaffected. A permission failure is visible as `permission_denied` with the rule to install; recovery is documented in `docs/CONTROLLER.md`.

## Validation

Simulated: `tests/test_hid.py` (permission, grab failure, cleanup). Real: M3 acceptance steps for permissions and exclusivity.
