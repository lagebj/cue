# ADR 0008: Activation boundaries for imported setlists

Status: Accepted (M2); amended in M3 (automatic activation when idle).

## Context

Import is a separate concern from the cue state machine. A setlist swap during a performance could change what GO plays.

## Decision

- Import state (`ImportStatus`) is separate from cue state. `CueApp.activate_setlist` is the single activation point; it runs the cache commit and the engine load atomically under the app lock and refuses while any cue is STARTING/PLAYING/STOPPING. `RELOAD` in cache modes only rescans; it cannot activate anything itself.
- Import work (hashing, copy, verify, ffmpeg decode) pauses while playback is active so it cannot compete for disk or CPU with a live cue (not measurable here; stricter than proven necessary).
- **Amended (M3):** inserting a different setlist is operator intent to replace the current one. A validated candidate is activated automatically as soon as playback is idle: immediately if the import finished while idle, or at the first idle moment (natural completion, STOP, error, or when the import that waited finishes) if playback was active. Activation never starts audio, never interrupts a cue and arms cue 1 of the new setlist. Originally (M2) a candidate that had waited stayed `pending` until a terminal `ACTIVATE`; that required a terminal and was removed from ordinary operation.
- **GO versus activation** is decided by the application lock, deterministically: if GO is serialised first, the cue plays untouched and the candidate stays `pending` until the next idle moment; if activation is serialised first, a subsequent GO plays cue 1 of the new setlist (the status shows the switch). `activate_setlist` refuses while STARTING/PLAYING/STOPPING.
- Idle is signalled to the ingest worker by an app-change listener that only queues a marker; the activation itself runs on the worker, never under the app lock. A candidate whose activation fails while idle (commit error) is reported `failed`, the active setlist is kept, and it is not retried automatically (no retry loop); a newer insertion supersedes it.
- Terminal `ACTIVATE` remains as a manual fallback with the same idle-only rule.
- An unchanged setlist (same fingerprint as active) is a no-op; it never resets the cue.

## Alternatives

Auto-activate at the next idle moment (could swap the set between two songs without the operator noticing); never auto-activate (extra step at every setup).

## Consequences

An insertion while idle but mid-set (cue 5 armed, no cue playing) activates the new setlist and arms cue 1; the same now holds for an insertion during playback once it ends. Owner decision (M3): this is the intended workflow, no terminal needed. A cue that ends while a different setlist is pending arms cue 1 of the new setlist instead of the next old cue.

## Validation

`tests/test_ingest.py` (ActivationBoundaryTests), `features/cue.feature` "Activation boundaries".
