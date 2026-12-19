# Operational status and display integration (M5, ADR 0015)

Cue publishes a read-only, versioned JSON snapshot of its operational state. The terminal dashboard (`python3 -m cue.status_view`) and any future display (for example a USB-connected smartphone) consume the **same** contract. A display is never a prerequisite for playback and can neither control nor block Cue.

```
Cue Core (CueApp, authoritative state)
    |  immutable snapshot (read only, bounded lock wait)
StatusPublisher  --->  /run/cue/status.json   (one atomically replaced file on tmpfs)
                              |
              +---------------+----------------------+
        status_view (reference)         future USB display adapter  ->  dedicated display device
```

Nothing flows back. There is no network, socket, callback, acknowledgement or command path. Fixtures for development without an appliance are in `tests/fixtures/status/` (see [Fixtures](#fixtures)).

## Publication

| Property | Value |
|---|---|
| Location | `$XDG_RUNTIME_DIR/status.json`; on the appliance `/run/cue/status.json` (`RuntimeDirectory=cue`, mode 0755, created and removed by systemd). Optional `status:` section: `enabled`, `file` (absolute), `interval_seconds` (0.1 to 1.0). No section needs no migration. |
| Replacement | Written to `status.json.tmp` (fixed name, so a failure cannot accumulate files) and `rename(2)`d over `status.json`. A reader sees the old or the new complete message, never a mixture. File mode 0644. Readers must open the path each time (not keep one descriptor) to see updates. |
| Rate | Every 0.25 s by default (four per second), changed or not. The publisher polls; it keeps no queue and no history. |
| Volatility | Only tmpfs is intended. Cue logs `status_path_not_volatile` at start if the file is on another filesystem. Nothing is written to `/var/lib/cue`. |
| Size | At most 32768 bytes (typically 2-3 KiB). Text is ASCII-only JSON (`\uXXXX` escapes); over-long names and details are truncated with `…`; lists are capped. |
| Stalled application | The publisher waits at most 0.5 s for the application lock. If none is available it writes **nothing**, so the file goes stale rather than re-stamping an old state as fresh. |
| Failures | A write failure (missing directory, permission, full tmpfs) is logged as `status_publication_failed` at most every 30 s, retried on every tick and logged as `status_publication_recovered` when it works again. Cue and playback are never affected. |
| Lifecycle | `initialising` (first snapshot, before the setlist is restored), `operational`, `shutting_down` (set before teardown; final snapshot on exit). This is separate from the cue engine states. |

## Contract (`schema` = `cue.status`, `schema_version` = 1)

Top level: `schema`, `schema_version`, `app{version,instance,lifecycle}`, `seq`, `mono`, `heartbeat_interval`, `playback`, `setlist`, `import`, `audio`, `controller`, `storage`.

* `app.instance`: random 128-bit hex string, new at every Cue start.
* `seq`: integer, +1 per published message within an instance (a failed write consumes none).
* `mono`: the publisher's `time.monotonic()` in seconds. Only meaningful on the same host and boot; see [Freshness](#freshness).

**playback** (the cue engine, unchanged semantics; STOP re-arms the same cue and there is **no paused state**)

| Field | Meaning |
|---|---|
| `state` | `empty` `ready` `starting` `playing` `stopping` `complete` `error` |
| `armed` | true only in `ready`. In `complete` the final cue is **not** armed. |
| `position`, `total` | 1-based cue position (the last played cue in `complete`) and cue count; `position` is null when empty |
| `filename`, `previous_filename`, `next_filename` | Bare file names only. `next_filename` is null in `complete`. |
| `duration`, `elapsed`, `remaining` | Seconds, null unless known. `elapsed` and `remaining` are non-null only while `playing`. |
| `progress`, `progress_is_estimate` | 0..1 from wall-clock time since the *confirmed* start; always an estimate, never sample-accurate |
| `session` | Playback session id while starting/playing/stopping, else null |
| `error` | Current playback error text, else null |
| `go.available`, `go.reason` | Whether GO would be accepted when last observed, with the reason if not. The authoritative check runs when GO is pressed. |

**setlist**: `id` (cache fingerprint or null), `cues`, `valid`, `origin` (`cache` | `development_source` | `none`), `previous_available` (a previous cache generation exists), `confirmed_this_session` (an import in *this* run activated or confirmed it; **false after every restart**, because a restored cache is not proof that a newly intended setlist was imported), `warnings`.

**import**: `state` (the importer's current state: `idle detected waiting scanning fingerprinting reserving copying verifying validating pending activated unchanged empty failed cancelled ambiguous`), `phase`/`in_progress`/`progress`/`current` while running, `detail`, `pending` (a validated candidate waits for playback to be idle), `errors`, `warnings`, and

`last_outcome`: `{result, ok, detail, previous_setlist_retained}` or null. It is the most recent import **result** of this application run and, unlike `state`, is not replaced by `idle`, `detected` or by removing the stick. `result` is `activated` or `unchanged` (success) or `failed`, `cancelled`, `ambiguous`, `empty` (nothing imported). A later success, or a valid identical setlist (`unchanged`), replaces a failure. When `ok` is false and `previous_setlist_retained` is true, **an older cached setlist is still the one in use**: the operator must treat this as "the new stick was not imported". After a restart `last_outcome` is null and nothing is known about earlier imports.

**audio**: `state` (`ready` `unavailable` `ambiguous` `null` `unknown`), `selection`, `missing`, `ambiguous`, `null_output`, `interface` (ALSA card id), `interfaces`, `detail`. `ready` means a USB playback interface was found; it does **not** prove that sound reaches a mixer, speaker or recording rig.

**controller**: `configured`, `state` (`none` `disabled` `searching` `disconnected` `connected` `ready` `permission_denied` `ambiguous` `grab_failed` `sync_lost` `error`), `available`, `device` (name and USB ids, no serial number), `detail`, `last_command`, `last_accepted`. Independent of playback.

**storage**: `known`, `cache_usage_bytes`, `cache_capacity_bytes` (configured ceiling, not an allocation), `free_bytes`, `warnings` (cleanup and recovery notices).

Privacy: absolute paths, device paths, serial numbers, credentials and network information are never included; every field is an explicit allowlist entry in `cue/contract.py`.

### Compatibility

`schema_version` is an integer. Adding optional fields keeps the version; renaming, removing or re-typing a field, or changing a meaning, increments it. A consumer **must ignore unknown fields** and **must refuse** (`incompatible`) a version it does not list. `cue.presentation.SUPPORTED_SCHEMA_VERSIONS` is the reference.

## Freshness

A consumer must never keep showing READY or PLAYING from its last message. Required behaviour, implemented in `cue.presentation.StatusLink`:

| Situation | Consumer shows |
|---|---|
| No message yet or no file | **Waiting for Cue** |
| Valid message, `seq` advancing | The current state |
| `seq` has not advanced for 2 s (also: file gone after being live) | **Connection lost**; the last state may be shown only as "last known, not current" |
| `schema_version` not supported | **Incompatible status version** |
| Not JSON, oversize, wrong schema or missing fields | **Invalid status**; any earlier state is discarded |
| New `app.instance` | Adopt it at once, even with a lower `seq`; reset tracking |
| Same instance, `seq` equal or lower | Not an advance (replay or reorder does not refresh) |
| `app.lifecycle` = `shutting_down` | **Shutting down**; never an operational-ready indication |
| `app.lifecycle` = `initialising` | **Starting up**, not ready |
| Cue killed (SIGKILL, crash) leaving the file | Stale within 2 s (the heartbeat stops) |

The reference consumer runs on the same host and boot, so it also compares `mono` with its own `time.monotonic()` (an old file left by a killed process is stale on first sight). **A remote display must not do this**: independently booted devices share no clock. It must use its own local monotonic time, measured since it last *received* a message whose `seq` advanced (`StatusLink(same_host=False)`), and treat 2 s without one (eight missed heartbeats at the default rate) as stale. `heartbeat_interval` tells it the publication period.

## Readiness

The engine state is not operational readiness. `cue.presentation.assess()` is a pure function that turns a live payload into `{level, headline, issues}` so that no consumer re-implements it:

* **Blocking** (level `not_ready`): no valid setlist; audio interface missing or ambiguous; engine `error`; lifecycle not operational; link not live.
* **Warning** (level `attention`): a configured controller that is not available; the last import failed/cancelled/ambiguous/empty (with "previous setlist is still active" where retained); a pending activation; storage, cleanup or setlist warnings; null output; `complete`.
* **Info**: import in progress; cached setlist restored with no import confirming it this session.

The headline is the engine state while a cue is active (`STARTING`, `PLAYING`, `STOPPING`), otherwise `READY`, `READY: CHECK WARNINGS`, `NOT READY`, `NO SETLIST`, `SET COMPLETE`, `ERROR`, or a link headline (`WAITING FOR CUE`, `CONNECTION LOST`, `INCOMPATIBLE STATUS VERSION`, `INVALID STATUS`, `CUE SHUTTING DOWN`, `STARTING UP`). Readiness never restricts GO; it only informs the operator.

## Consumer responsibilities

* Read only. Never write, lock, delete or rename the status file; never send anything to Cue.
* Sanitise before drawing: names may contain control characters, escape sequences, bidi marks or U+2028 (valid JSON, preserved losslessly). `status_view.clean()` is the reference.
* Show the readiness headline, the engine state and every non-info issue; never infer "healthy" from the engine state alone.
* Apply the freshness table; treat any parse or size problem as invalid and never as the previous state.
* Tolerate starting before or after Cue, restarts and a missing file.

## Terminal reference consumer

```
python3 -m cue.status_view [--file /run/cue/status.json] [--once] [--interval 0.25] [--no-color]
```

Full-screen on a TTY (alternate screen, restored on exit), otherwise plain blocks printed only when the picture changes. `--once` prints one plain-text snapshot and exits 0 if the status is fresh and compatible, 3 otherwise. It imports only `cue.presentation` and the standard library, so it never creates the application, opens audio or a controller, mounts media or takes the cache lock, and it has no key commands. It is independent of `python3 -m cue --diagnose`, which stays the on-demand hardware and cache check.

## Prospective smartphone display (not implemented)

The first physical display is expected to be a dedicated USB-connected phone (for example a Samsung Galaxy S10) using Android Open Accessory; a custom Linux display speaking USB serial is the alternative. **Neither transport, nor any Android or Samsung code, is part of Cue Core or this milestone.** A future adapter is an independent process (own service, own failure domain) that reads `status.json` and forwards messages.

Transport requirements: no IP networking (no USB networking, Wi-Fi or Bluetooth); read-only delivery; versioned, bounded messages (the 32 KiB cap, or a smaller framed form of the same JSON); heartbeat with local freshness detection; automatic reconnection; **latest-state delivery** (a slow link drops intermediate states and sends the newest; no history is queued); no control commands from the display; the adapter's failure or absence must not affect Cue.

Still needed to integrate a Galaxy S10 (all outside this repository's current scope): choosing and testing AOA versus serial on the real device; the host-side adapter service and its udev/permissions; an Android application that renders the contract with local-clock freshness; power and charging decisions; Knox/provisioning and kiosk behaviour; physical mounting and legibility under stage conditions; and acceptance on hardware.

## Fixtures

`tests/fixtures/status/*.json` are real `contract.build()` output for scenarios driven through the real `CueApp`: `normal_operation`, `state_empty`, `state_ready`, `state_ready_middle_cue`, `state_starting`, `state_playing`, `state_stopping`, `state_complete`, `state_error`, `audio_missing`, `audio_ambiguous`, `controller_missing`, `import_in_progress`, `pending_setlist`, `failed_import_retained`, `failed_import_cleared`, `restored_after_restart`, `startup`, `shutdown`, `unicode_filenames`. They use `seq` 42 and `mono` 1000.0, so a consumer that compares `mono` with its own clock will rightly call them stale; replay them with `StatusLink(same_host=False)` or advance `seq` yourself. `tests/test_contract.py` fails if a fixture drifts from the live contract; regenerate deliberately with `CUE_UPDATE_FIXTURES=1 python3 -m unittest tests.test_contract`.
