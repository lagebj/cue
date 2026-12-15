# ADR 0008: Activation boundaries for imported setlists

Status: Accepted (M2). Owner may revisit the "mid-set" choice (see Consequences).

## Context

Import is a separate concern from the cue state machine. A setlist swap during a performance could change what GO plays.

## Decision

- Import state (`ImportStatus`) is separate from cue state. `CueApp.activate_setlist` is the single activation point; it runs the cache commit and the engine load atomically under the app lock and refuses while any cue is STARTING/PLAYING/STOPPING. `RELOAD` in cache modes only rescans; it cannot activate anything itself.
- Import work (hashing, copy, verify, ffmpeg decode) pauses while playback is active so it cannot compete for disk or CPU with a live cue (not measurable here; stricter than proven necessary).
- A candidate that completes while idle and never had to wait is activated automatically (cue 1 armed, nothing plays). If playback was active at any time during the import, or a GO wins the race for the lock, the candidate becomes `pending` and is applied only by the explicit `ACTIVATE` command when idle. Natural completion, STOP or elapsed time never activate it. A newer insertion supersedes a pending candidate.
- An unchanged setlist (same fingerprint as active) is a no-op; it never resets the cue.

## Alternatives

Auto-activate at the next idle moment (could swap the set between two songs without the operator noticing); never auto-activate (extra step at every setup).

## Consequences

An insertion while idle but mid-set (cue 5 armed, no cue playing) still activates the new setlist and arms cue 1. This is the intended "insert a stick and it loads" workflow; it is an owner decision whether mid-set insertion should instead require ACTIVATE.

## Validation

`tests/test_ingest.py` (ActivationBoundaryTests), `features/cue.feature` "Activation boundaries".
