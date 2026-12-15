# ADR 0006: Transactional cache publication and power-loss recovery

Status: Accepted (M2). Crash behaviour verified by simulated fault injection only; real power-loss testing is owner-operated.

## Context

The appliance can lose power at any time. A complete, validated setlist must be available after any interruption, and a half-copied one must never be played.

## Decision

Layout (`cue/cache.py`): `state.json` (the only committed truth), `generations/<id>/{audio/,manifest.json}`, `staging/<tx>/{audio/,manifest.json}`, `.cue-cache`, `.lock`. Audio lives in its own subdirectory, so metadata never affects discovery (the same `discover()` is used on the cache).

Import (`cue/importer.py`): 1 discover and order (M1 code) -> 2 inspect sizes -> 3 fingerprint (SHA-256 read pass) -> 4 duplicate check -> 5 capacity assessment and reclamation -> 6 stage -> 7 copy (hash while copying, fsync each file) -> 8 verify (re-hash staged files, page cache dropped where possible) -> 9 validate staged audio with ffprobe and full ffmpeg decode -> 10 ready (stays in `staging/`, still counted in the budget). A ready candidate changes nothing durable.

Activation (`CacheStore.commit`, called only from `CueApp.activate_setlist` under the app lock while idle): write manifest (fsync) -> `rename(staging/<tx>, generations/<id>)` + fsync directory -> write `state.json.tmp`, fsync, `rename` over `state.json`, fsync directory (the **commit point**) -> cleanup. The previous active generation stays intact and referenced until the commit point.

Recovery (`CacheStore.open`) trusts only `state.json`: abandoned staging and unreferenced generations are removed; active (and previous) are checked (manifest, each file present, regular, exact size; optionally SHA-256 with `cache.verify_on_start: checksums`); an unusable active falls back to previous, an unusable previous is dropped, and with nothing usable Cue starts EMPTY with diagnostics. A newest-looking directory is never selected. A corrupt `state.json` restores nothing and deletes nothing until a later successful import commits fresh state.

| Interruption | After restart |
|---|---|
| before/during staging, copy, validation | old active; staging removed |
| after publish, before state commit | old active; orphan generation removed |
| after state commit, before cleanup | new active; old is previous; leftovers removed |
| during cleanup | committed state unchanged; cleanup repeats |

## Alternatives

A journal or database (more machinery than one atomic file); in-place replacement (breaks "previous remains usable"); a "newest generation wins" scan (unsafe).

## Consequences / limits

Durability relies on fsync and the filesystem honouring it; a lying SSD/controller can defeat it. Default startup verification detects missing/truncated files but not same-size corruption (documented trade-off; `checksums` mode rehashes at start). Startup does not re-decode audio. A pending (validated but not activated) candidate is not persisted: after a restart it is re-imported when the stick is still present.

## Validation

`tests/test_cache.py` (FaultInjectionTests at 9 boundaries, RecoveryTests), `tests/test_importer.py`.
