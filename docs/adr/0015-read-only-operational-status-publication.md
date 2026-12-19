# ADR 0015: Read-only operational status publication

Status: Accepted (M5). Behaviour is verified with simulated devices and the real headless process; display hardware and the appliance's systemd runtime directory are verified only by the steps in `docs/ACCEPTANCE.md`.

## Context

The appliance is headless (ADR 0014): an operator cannot see that an invalid USB setlist was rejected and an older cache is still active, that the audio interface or controller is missing while the cue is armed, or that Cue has died. A dedicated display at the musician's position, most likely a USB-connected smartphone, is planned. Cue must stay offline and independent of any display.

## Decision

1. **A read-only projection, not a second state machine.** `CueApp.snapshot()` stays the only source of state. `cue/contract.py` projects an immutable `Snapshot` into a versioned JSON message (schema `cue.status`, version 1; `docs/DISPLAY.md`). Two narrow additions feed it: `Snapshot.previous_filename` and `ImportOutcome` (the last import *result* of this run, kept when the importer's own state moves on, so a rejected stick stays visible after removal; success or an identical valid setlist clears it; a restart forgets it and the contract says so).
2. **Volatile single-file transport.** `StatusPublisher` rewrites one file, `/run/cue/status.json` (`$XDG_RUNTIME_DIR/status.json` by default, so existing configurations need no change), through a fixed-name temporary file and `rename(2)`, four times a second including heartbeats. `RuntimeDirectory=cue` stays systemd's: it is created for the `cue` user at start and removed at stop; its mode becomes 0755 so local read-only consumers can traverse it (the file is 0644, holds no secrets or absolute paths; mpv's IPC directories remain 0700). Persistent state stays in `/var/lib/cue`.
3. **Failure isolation by construction.** The publisher is a poller on its own thread: it takes the application lock only for `try_snapshot` (0.5 s bound), serialises and writes outside it, has no queue, callback or acknowledgement, and cannot wait for a consumer (consumers open and read a file; a hung or killed one holds only an old inode). Write failures are caught, logged at most every 30 s and retried every tick. If the application cannot deliver a snapshot nothing is written, so the file goes stale.
4. **Freshness is the consumer's job and is defined once.** Consumers treat 2 s without an advancing `seq` as lost. A same-host consumer also compares the publisher's monotonic timestamp with its own clock; a remote display uses only its own receipt time. Graceful shutdown publishes `shutting_down` before teardown; SIGKILL leaves the file, which goes stale.
5. **One interpretation.** `cue/presentation.py` (stdlib only) holds decoding, freshness and the pure readiness model (engine state, audio, controller, setlist/import outcome and link are separate inputs; readiness never restricts GO). `cue/status_view.py`, the reference terminal dashboard, imports only it, so it cannot create the application, open devices, mount media or lock the cache.
6. **No network service.** No HTTP, REST, WebSocket, MQTT, TCP, UDP, USB networking, Bluetooth or Wi-Fi.

## Amendment (PR #8 review, before first release)

The v1 contract is finalised with these corrections; none changes the architecture.

* **Lifecycle isolation.** The first implementation published synchronously from `start`, `set_lifecycle` and `stop`, so a stalled write could block startup or shutdown. All status I/O now runs on the worker; lifecycle calls only set a flag; start waits at most 0.5 s and stop at most 1 s; the final `shutting_down` snapshot is best effort and `shutting_down` is final. A failed final write is covered by stale-state detection.
* **Strict decoding.** `decode()` validates every field the readiness model and renderer use (types, enumerations, finite ranges, sizes; NaN/Infinity and pathological nesting rejected). `StatusLink` keeps the accepted instance/sequence and its advance time as history that malformed messages cannot erase.
* **Privacy by construction.** Free text is derived from structure (state, card id, known message families) or bare file names, with a path-separator guard and generic fallbacks; the journal keeps the originals. Considered and rejected: regex sanitising of arbitrary exception text (unreliable) and removing diagnostics entirely (operators need the failing file name and the controller action).
* **Volatility enforced.** Confirmed non-volatile destinations, and destinations that would overwrite a foreign file, disable publication (logged, Cue unaffected). Indeterminate filesystems do not disable it: publication is optional, the uncertainty is logged, and refusing on missing evidence would turn a diagnostic aid into an outage of the aid. `status.allow_non_volatile` is a documented development override.
* **Readiness.** `controller.available` is true only in `ready` (`connected` precedes the grab and drain). `setlist.confirmed_this_session` is set by an import in this run and stays set if a later replacement fails; `setlist_status()` separates confirmed, restored, importing, pending and rejected.

## Amendment 2 (PR #8 final review)

* **Numeric validation** compares bounds before any float conversion (`math.isfinite` raised `OverflowError` for integers beyond float range) and `decode()` contains any unexpected validation exception, so the shared boundary returns INVALID STATUS for every malformed message.
* **Accepted state moves forward only.** `StatusLink` replaces the accepted payload and freshness only for a higher sequence or a new instance; after a malformed message the verdict persists until such an advance, so duplicates, replays and reordered messages can neither change nor revive the display.
* **Preflight on the worker.** The volatility and destination checks moved from `__main__` into the publisher worker (`preflight=`); a stalled or failing check delays only the status feature (start waits at most 0.5 s), and nothing is written before it succeeds.

## Alternatives

* **A local network service** (HTTP/WebSocket on loopback or USB networking): rejected. It adds a listening surface, an authentication question, client lifecycle and a runtime dependency to an appliance whose rule is no networking; slow clients need back-pressure policy; a display would need IP.
* **A Unix socket with subscribers, or push callbacks from `CueApp._changed`:** rejected. Listeners run under the application lock (a slow consumer would sit on the playback path), and subscriber bookkeeping and queues are exactly the unbounded state the requirements forbid.
* **Event-driven writes only:** rejected. Without heartbeats a consumer cannot tell "unchanged" from "dead".
* **Persistent status file (`/var/lib/cue`):** rejected. Four writes a second to the 128 GB SSD, and a stale "ready" would survive a reboot.
* **systemd `sd_notify` or journald as the status channel:** rejected. Not structured state, not readable by a display without journal access, and it would couple the display to systemd.
* **Mode 0750 `cue` group instead of 0755:** a valid tightening if the operator prefers it; it requires every reader (operator account, display adapter) to join the group. Not chosen as the default because the contents are non-sensitive.

## Consequences

* Operators and displays can see failed imports, missing audio or controller and dead processes without logging in to the journal; it remains informational: audio "ready" is discovery only and no status proves sound at the mixer.
* A consumer can be one stale heartbeat (about 2 s) behind a crash; displays must implement freshness or they are wrong.
* The state is lost on restart by design; after a restart `setlist.confirmed_this_session` is false and no failed import is remembered. Persisting the last import outcome was considered and left out (it would need persistent writes and a lifecycle for clearing).
* `Snapshot` and `ImportOutcome` gain fields; adding contract fields is backwards compatible, removing or retyping one needs `schema_version` 2.
* A consumer cannot learn an import failure that happened before the last Cue restart; that is deliberate (see above) and stated by the contract.
* The unit's `RuntimeDirectoryMode` changes from 0700 to 0755 (applied at the next service start).
* `XDG_RUNTIME_DIR` doubles as the status directory. That is a deliberate shortcut for zero-migration defaults; `status.file` can point elsewhere.

## Validation

`tests/test_contract.py` (contract and golden fixtures), `test_publisher.py` (atomicity, bounds, failure and stall isolation, recovery, no growth), `test_presentation.py` (decoding, freshness, readiness), `test_status_view.py` (dashboard, real headless process, SIGTERM, SIGKILL, restart), `test_ingest.py` (failed import visibility), `test_config.py`, `test_deploy.py` (`systemd-analyze verify`). Physical acceptance: `docs/ACCEPTANCE.md` M5.

## Amendment (M7A): indeterminate audio

The v1 `audio` object gains the optional boolean `indeterminate` (additive; schema version stays 1). It is true when Cue could not read the ALSA tree and therefore does not know whether an interface is connected. `state` stays `unavailable` and `missing` stays `true` on purpose: a consumer written before this field only knows `missing`, so it remains blocking instead of reporting ready, and the only thing it cannot express is the reason. `audio.detail` is the fixed text "cannot inspect USB audio interfaces". A consumer that understands the field says so (blocking when idle) and, while a cue is starting, playing or stopping, shows the unchanged playback state with a warning only, because the uncertainty does not affect a session that is already running. A producer that does not send the field is valid (absent means false); a present non-boolean is invalid status.
