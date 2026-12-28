# Operational status and display integration (M5, ADR 0015)

Cue publishes a read-only, versioned JSON snapshot of its operational state. The terminal dashboard (`python3 -m cue.status_view`) and the optional wired Android display (below) consume the **same** contract. A display is never a prerequisite for playback and can neither control nor block Cue.

```
Cue Core (CueApp, authoritative state)
    |  immutable snapshot (read only, bounded lock wait)
StatusPublisher  --->  /run/cue/status.json   (one atomically replaced file on tmpfs)
                              |
              +---------------+----------------------+
        status_view (reference)         optional USB display adapter (cue.display, ADR 0030)  ->  display device
```

Nothing flows back. There is no network, socket, callback, acknowledgement or command path. Fixtures for development without an appliance are in `tests/fixtures/status/` (see [Fixtures](#fixtures)).

## Publication

| Property | Value |
|---|---|
| Location | `$XDG_RUNTIME_DIR/status.json`; on the appliance `/run/cue/status.json` (`RuntimeDirectory=cue`, mode 0755, created and removed by systemd). Optional `status:` section: `enabled`, `file` (absolute), `interval_seconds` (0.1 to 1.0). No section needs no migration. |
| Replacement | Written to `status.json.tmp` (fixed name, so a failure cannot accumulate files) and `rename(2)`d over `status.json`. A reader sees the old or the new complete message, never a mixture. File mode 0644. Readers must open the path each time (not keep one descriptor) to see updates. |
| Rate | Every 0.25 s by default (four per second), changed or not. The publisher polls; it keeps no queue and no history. |
| Volatility | **Enforced.** At start Cue checks the destination's filesystem (`/proc/mounts`). Confirmed non-volatile storage (anything but tmpfs/ramfs) **disables publication** and logs `status_publication_disabled` once; Cue starts, plays and stops normally. A filesystem that cannot be determined does not disable it (publication is optional and the check is not evidence); Cue logs `status_path_volatility_unknown`. `status.allow_non_volatile: true` is a development and test override only; never set it on the appliance. Nothing is written to `/var/lib/cue`. |
| Target safety | Publication is also disabled (same log) if the destination or its `.tmp` already exists and is a directory, a symlink, or a file that is not a Cue status message, so a misconfigured path cannot overwrite unrelated files. A previous Cue status file (or an empty or truncated leftover of ours) is replaced. |
| Size | At most 32768 bytes (typically 2-3 KiB). Text is ASCII-only JSON (`\uXXXX` escapes); over-long names and details are truncated with `…`; lists are capped. |
| Stalled application | The publisher waits at most 0.5 s for the application lock. If none is available it writes **nothing**, so the file goes stale rather than re-stamping an old state as fresh. |
| Failures | A write failure (missing directory, permission, full tmpfs) is logged as `status_publication_failed` at most every 30 s, retried on every tick and logged as `status_publication_recovered` when it works again. Cue and playback are never affected. |
| Lifecycle | `initialising` (first snapshot, before the setlist is restored), `operational`, `shutting_down` (set before teardown; final snapshot on exit). This is separate from the cue engine states. `shutting_down` is final: nothing is published after it that says `operational`. |
| Isolation of the application lifecycle | All status I/O happens on the publisher's worker thread, **including the start-up preflight** (the volatility check and the inspection of the destination and its `.tmp`): `__main__` only starts the worker and runs no status filesystem call itself. Nothing is written until the preflight has succeeded; if it finds the destination unsafe or raises, publication is disabled (logged once, never a final snapshot), and if it stalls the appliance still starts, accepts commands, plays and shuts down. `start()`, `set_lifecycle()` and `stop()` only set a flag and wake it, so none can wait for a stalled filesystem. Startup waits at most 0.5 s for the first message and continues regardless; shutdown stops playback and releases everything first, then asks the worker for a best-effort final `shutting_down` snapshot and waits at most 1 s. If that final write cannot be made, the last file simply goes stale and consumers detect it (see Freshness). |

## Contract (`schema` = `cue.status`, `schema_version` = 1)

Top level: `schema`, `schema_version`, `app{version,instance,lifecycle}`, `seq`, `mono`, `heartbeat_interval`, `playback`, `setlist`, `import`, `audio`, `controller`, `storage`.

* `app.instance`: random 128-bit hex string, new at every Cue start.
* `seq`: integer, +1 per published message within an instance (a failed write consumes none). Some messages may be skipped in the file (the worker publishes the newest state, not every one).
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

**audio**: `state` (`ready` `unavailable` `ambiguous` `null` `unknown`), `selection`, `missing`, `ambiguous`, `null_output`, `interface` (ALSA card id), `interfaces`, `detail`, and the optional `indeterminate` (added in M7A, absent means false). `missing` means "no verified usable output": it is true both when no interface is connected and when Cue cannot read the ALSA tree (`indeterminate` true, `detail` "cannot inspect USB audio interfaces"), so a consumer that predates `indeterminate` stays blocking. Treat `indeterminate` as "unknown, not disconnected": do not tell the operator the interface was unplugged, and do not imply that a playing cue stopped. `ready` means a USB playback interface was found; it does **not** prove that sound reaches a mixer, speaker or recording rig.

**controller**: `configured`, `state` (`none` `disabled` `searching` `disconnected` `connected` `ready` `permission_denied` `ambiguous` `grab_failed` `sync_lost` `error`), `available`, `device` (name and USB ids, no serial number), `detail`, `last_command` (`GO` `STOP` `NEXT` `PREVIOUS` `RESET` or null), `last_accepted`. Independent of playback. **`available` is true only in `ready`**: `connected` is the transitional state before the exclusive grab, event drain and held-key initialisation have finished, and is not reported as operational. `detail` is a fixed summary chosen by `state` (for example "no permission to read the configured controller (install the udev rule)" or "several devices match the configured controller"), never the original exception text.

**storage**: `known`, `cache_usage_bytes`, `cache_capacity_bytes` (configured ceiling, not an allocation), `free_bytes`, `warnings` (cleanup and recovery notices).

### What the contract exposes (privacy)

Every field is an explicit allowlist entry in `cue/contract.py`; nothing is copied wholesale from a subsystem. File names (bare names of cues), the cue count, the cache fingerprint, card ids such as `iD4`, and controller/device descriptions of the form `"name" vid:pid` are exposed. Absolute paths, device nodes (`/dev/...`), serial numbers, credentials and network or maintenance information are not.

Free text follows three rules, none of which relies on cleaning arbitrary strings:

1. **Derived summaries** where the source has structure: `controller.detail` and `audio.detail` come from the state (and the card id), `playback.error` from a fixed table of known message families (anything unknown becomes "playback failed (see the journal)"), and storage notices from a table of cache-notice families (unknown: "cache notice (see the journal)").
2. **Import failures** carry bare file names: a validation failure is published as "audio validation failed: 03_Outro.mp3 (details in the journal)"; the decoder's own text, which can name staging paths, is logged to the journal only (`audio_invalid` with the full detail).
3. **Guard**: any remaining diagnostic text that contains `/` or `\\` (file names on Linux cannot) is replaced by "details withheld; see the journal" rather than published.

The journal keeps the original diagnostics in every case (`playback_finished`, `state_transition`, `import_failed`, `audio_invalid`, controller status events).

### Consumer validation

A consumer must validate before use; `cue.presentation.decode()` is the reference. v1 requires every documented field with the documented type: enumerations (`playback.state`, `import.state`, `audio.state`, `controller.state`, `setlist.origin`, `app.lifecycle`, `last_outcome.result`), booleans that really are booleans, finite numbers within range (`progress` 0..1, durations 0..10^7 s, counts 0..10^6, `seq` and byte counts non-negative integers, `mono` 0..10^10, `heartbeat_interval` 0.01..60; no NaN or Infinity; booleans are not numbers). Bounds are compared before any float conversion, so an integer of any size (for example 10^400) is simply out of range and is INVALID STATUS, never an exception; `decode()` cannot raise, `position` between 1 and `total`, lists of at most 64 strings, text of at most 1024 characters, and a message of at most 32 KiB. Anything else is **INVALID STATUS**, never READY, and never leaves an earlier state on screen. Unknown additional fields are ignored.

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
| Same instance, `seq` equal or lower | Changes nothing: not the accepted payload, not the freshness time. A reordered older message therefore never replaces a newer state (READY, PLAYING, then a late READY still shows PLAYING). After a malformed message the verdict stays **INVALID STATUS** for any equal or lower `seq` (a replay cannot revive the picture, stale or not); only a strictly newer `seq` of the same instance, or a new instance, restores live. The accepted instance, sequence and advance time are history that garbage cannot erase. |
| `app.lifecycle` = `shutting_down` | **Shutting down**; never an operational-ready indication |
| `app.lifecycle` = `initialising` | **Starting up**, not ready |
| Cue killed (SIGKILL, crash) leaving the file | Stale within 2 s (the heartbeat stops) |

The reference consumer runs on the same host and boot, so it also compares `mono` with its own `time.monotonic()` (an old file left by a killed process is stale on first sight). **A remote display must not do this**: independently booted devices share no clock. It must use its own local monotonic time, measured since it last *received* a message whose `seq` advanced (`StatusLink(same_host=False)`), and treat 2 s without one (eight missed heartbeats at the default rate) as stale. `heartbeat_interval` tells it the publication period.

## Readiness

The engine state is not operational readiness. `cue.presentation.assess()` is a pure function that turns a live payload into `{level, headline, issues}` so that no consumer re-implements it:

* **Blocking** (level `not_ready`): no valid setlist; audio interface missing, ambiguous or (when no cue is running) not inspectable; engine `error`; lifecycle not operational; link not live.
* **Warning** (level `attention`): a configured controller that is not available; the last import failed/cancelled/ambiguous/empty (with "previous setlist is still active" where retained); a pending activation; storage, cleanup or setlist warnings; null output; `complete`.
* **Info**: import in progress; cached setlist restored with no import confirming it this session.

The headline is the engine state while a cue is active (`STARTING`, `PLAYING`, `STOPPING`), otherwise `READY`, `READY: CHECK WARNINGS`, `NOT READY`, `NO SETLIST`, `SET COMPLETE`, `ERROR`, or a link headline (`WAITING FOR CUE`, `CONNECTION LOST`, `INCOMPATIBLE STATUS VERSION`, `INVALID STATUS`, `CUE SHUTTING DOWN`, `STARTING UP`). Readiness never restricts GO; it only informs the operator.

## Setlist and import: what the operator can rely on

`cue.presentation.setlist_status()` gives one plain line per fact, so five situations are never confused: *active setlist confirmed by an import in this run* (it stays confirmed if a later replacement fails); *restored from the cache at start, not confirmed in this run* (also the whole story after a restart); *import in progress* (the older setlist stays in use; nothing is activated); *a validated setlist PENDING* (not active yet); and *last import REJECTED while the previous setlist is STILL ACTIVE*. None of them restricts GO.

## Consumer responsibilities

* Read only. Never write, lock, delete or rename the status file; never send anything to Cue.
* Sanitise before drawing: names may contain control characters, escape sequences, bidi marks or U+2028 (valid JSON, preserved losslessly). `status_view.clean()` is the reference.
* Show the readiness headline, the engine state and every non-info issue; never infer "healthy" from the engine state alone.
* Apply the freshness table; validate as above; treat any parse or size problem as invalid and never as the previous state, and keep the freshness history across invalid messages.
* Tolerate starting before or after Cue, restarts and a missing file.

## Terminal reference consumer

```
python3 -m cue.status_view [--file /run/cue/status.json] [--once] [--interval 0.25] [--no-color]
```

Full-screen on a TTY (alternate screen, restored on exit), otherwise plain blocks printed only when the picture changes. `--once` prints one plain-text snapshot and exits 0 if the status is fresh and compatible, 3 otherwise. It imports only `cue.presentation` and the standard library, so it never creates the application, opens audio or a controller, mounts media or takes the cache lock, and it has no key commands. It is independent of `python3 -m cue --diagnose`, which stays the on-demand hardware and cache check.

## Wired display adapter and Android display (V1, ADR 0030)

Implemented in PR 12 and verified with simulated USB and the JVM; on 2026-12-20 it was also run against the physical display (results in ACCEPTANCE M8; defect D1, a reader blocked after some cable pulls, is contained by `ReaderWatchdog` and was retested). The V2 implementation hold was unchanged at the time (lifted on 2026-12-25 by PR 20) and this is V1 hardware-integration work.

```
Cue Core -> /run/cue/status.json -> cue.display (adapter, own service) -> USB bulk (Android Open Accessory) -> Cue Display app
 (owner)        read-only            validates, forwards latest only          host to display only               renders, never replies
```

No network, Wi-Fi, Bluetooth, HTTP/WebSocket server or ADB in normal operation; nothing is sent from the display; Cue Core has no knowledge of the adapter and runs identically without it. The display is a consumer of state, never its owner.

### Dedicated tablet operation (V1, ADR 0032)

Optionally the tablet can be made a sole-purpose part of the appliance: Device Owner, a lock-task kiosk entered only when dedicated mode is deliberately enabled, a PIN-protected local maintenance mode and reversible hiding of listed packages. It is entirely on the Android side: it adds no message to the link, no control path to Cue and no dependency of Cue on the display. An unmanaged tablet behaves as described here. The maintenance screen shows whether dedicated mode is off, requested, operational or degraded (with the problems) and every privileged action re-checks the maintenance session when it runs; a forgotten PIN is recovered over ADB with a receiver that is disabled by default, requires `android.permission.DUMP` (not ADB-only on Android 5.0) and clears only the PIN, otherwise by a factory reset. Procedure, recovery contract and what an expired session does on API 21: [DISPLAY-PROVISIONING](DISPLAY-PROVISIONING.md); run on the ZenPad on 2026-12-20 except ownership removal and operation without ADB (ACCEPTANCE M8b).

### Device compatibility

The design is device-agnostic: any Android device with `android.hardware.usb.accessory` and API 21 or newer that can run the app. The **current candidate** is an ASUS ZenPad P01Z (Android 5.0.2, API 21, 32-bit x86, 1024 x 600, micro-USB), not a permanent requirement. The APK has no native code, so the CPU architecture does not matter. Operator-reported manual evidence for the candidate (enumeration, ADB, AOA protocol 2, `18d1:2d01`/`18d1:2d00` enumerations through PyUSB) is recorded in ACCEPTANCE M8; it was not itself evidence of application-level communication. Application-level communication was shown on 2026-12-20 (ACCEPTANCE M8); sustained charging beyond a 31-minute preliminary observation, cable reach, unattended start, reliable recovery after a cable pull (defect D1) and kiosk operation stay unqualified. Provisioning, rooting, kiosk lock, launcher replacement and battery management are deliberately not part of this work.

### Link protocol (version 1)

Each frame: `"CD"`, link version `1`, type, payload length (4 bytes, big endian, 1 to 32768), payload, CRC-32 over version, type, length and payload. Types: **STATUS** (1), whose payload is the publisher's **unmodified** `status.json` bytes; **NOTICE** (2), a small JSON `{"link": "waiting|stale|invalid|incompatible", "detail": "..."}` (detail at most 200 characters, fixed text, never paths). A parser that finds damage drops one byte and scans for the next magic, reports the error and continues; a frame of an unknown type is skipped; an unknown link version is reported as incompatible. A reconnect starts a new parser. `cue/display/protocol.py` and `FrameParser.java` implement the same algorithm and are tested against `tests/fixtures/display/frames.json`.

### What the adapter sends

| Host situation (same-host `StatusLink`) | Sent |
|---|---|
| Live (or the final `shutting_down` message) and `(instance, seq)` is new | One STATUS frame with the file's bytes, exactly as published |
| Live but nothing new (duplicate), or an equal, lower or reordered `seq` of the same instance | Nothing (a duplicate never refreshes freshness; a reordered message is never sent) |
| New `app.instance`, even with a lower `seq` | STATUS at once |
| No file yet | NOTICE `waiting` |
| `seq` stopped advancing for 2 s, the file vanished, or an old file left by a dead Cue (its `mono` is far from the host clock) | NOTICE `stale`; the old state is **never** re-sent as fresh |
| Malformed, oversize (over 32768 bytes), unreadable, symlink or non-regular file | NOTICE `invalid` (fixed text; the path is never sent) |
| Unsupported `schema_version` | NOTICE `incompatible` |

Notices are sent when the reason changes and then once a second; STATUS follows the publisher (four per second). After a USB reconnect the adapter starts again from the **current** state, so no history is replayed. The adapter samples every 0.1 s (configurable 0.05 to 1.0) and opens the file anew each time.

### Failure, retry and bounds

One frame per cycle, no queue. A frame must be fully written within 1 s (partial writes continue within that deadline); otherwise the connection is dropped and the half-sent frame is never continued. Connection attempts back off 0.5 s, 1, 2, 4, then every 5 s. After AOA START the accessory-mode device must appear at the same physical port within 8 s. A missing USB library is the only fatal condition (exit 3, visible in `systemctl status`). The same condition is logged at most every 30 s and the unit limits journal rate, memory (64 MiB), tasks and CPU. SIGTERM closes only the interface the adapter opened; nothing is reset, unbound or detached.

### Device selection and isolation

`/etc/cue/display.yaml` (example: `examples/display.yaml`; separate from the Cue configuration, which is not touched) names the display by `vendor_id` and `product_id` (placeholders are rejected), `usb_port` (**required**: the physical port reserved for the display, **preferably** in the stable form `pci-0000:00:1a.0-usb-0:1.1` that `--list` prints, which names the controller by its PCI function and does not change between boots; the kernel's bus-port path from `lsusb -t`, e.g. `1-4.2`, is still accepted but its bus number can change from boot to boot, see ACCEPTANCE D3; a stable name is available only for a controller attached directly to a PCI function) and optionally `serial`. Only a device matching all configured values **and sitting at that port** may receive AOA control requests; a matching device elsewhere is reported by `--list` as present but not used and is never touched. Keyboards, the foot controller, audio interfaces and storage are never queried by id, probed or touched. After START the adapter finds the accessory-mode device (`18d1:2d00`/`2d01`) **at the same port**; an accessory-mode device elsewhere is ignored and never opened, and a device already in accessory mode at the port (for example after an adapter-only restart) is re-adopted. **What is and is not verified:** in normal mode the ids, the port and, if configured, the serial; in accessory mode only the port (Android need not expose the same serial there), plus the serial the running process saw when it opened the display, and a configured serial an accessory cannot present fails closed unless this process negotiated with that device. The port reservation is the pairing boundary, not a cryptographic identity; the udev rule is pinned to the same port. **A hub or extension cable that contains a hub adds a hop to the port chain** (observed: `1.1` became `1.1.3`): the configured `usb_port` and the installed udev rule must both follow it. The rule is generated from the configuration by the installer; after changing `usb_port`, rerun `install-display.sh` (or `python3 -m cue.display --check-rule` reports whether the installed `/etc/udev/rules.d/71-cue-display.rules` still matches: exit 0 equal, 20 differs, 21 unreadable; it reads only). `python3 -m cue.display --list` shows what is selected without sending anything; `--check` negotiates once and opens the link. The ZenPad's serial number is never in the repository.

### Service, permissions and rollback

`deployment/display/cue-display.service` is optional and **disabled by default**; `install-display.sh` stages and validates everything **before** changing anything (configuration, compatibility of the installed core's status contract, PyUSB/libusb), then installs an isolated root-owned tree `/opt/cue-display` (the imported `cue` modules, the `cue-display` launcher that runs under `python3 -I` with its own directory on `sys.path`, and the bring-up fixtures), the unit, a generated narrow udev rule (`GROUP="cue-display", MODE="0660"`, pinned to the configured port, for the configured display and accessory-mode devices only) and the `cue-display` account. It never enables or starts anything, never replaces `/opt/cue`, and never touches `cue.service`, `/etc/cue/config.yaml`, `/var/lib/cue`, the controller rules or the login policy. `CUE_DISPLAY_PREFLIGHT=1` runs all checks and changes nothing. The paths are fixed (no overrides); an existing `/opt/cue-display` that is a symlink or lacks the installer's marker is refused; udev rules are reloaded but **no events are triggered**, so the tablet must be replugged to gain (install) or lose (removal) its permissions, and no other USB device is touched. The status check (`--check-status`) reads the configured `display.status_file` and distinguishes fresh (0), absent (10), stale (11), invalid (12), incompatible (13) and unreadable (14) with the adapter's own presentation contract; only invalid or incompatible status stops an install, never an absent or stopped Cue, and never readiness. The unit runs as `cue-display` with no capabilities, `AF_UNIX AF_NETLINK` only, `DevicePolicy=closed` with USB device nodes, and no ordering or dependency on `cue.service`. `remove-display.sh [--purge]` returns the host to its prior configuration; Cue keeps running throughout. Procedures: [DISPLAY-HARDWARE-VALIDATION](DISPLAY-HARDWARE-VALIDATION.md).

### The Android application

`android/` (package `local.cue.display`, API 21, no permissions, no network, no Google services, no WebView, no native code). It declares the accessory filter `Cue` / `Cue Display` / `1.0` (the strings the adapter sends), handles attach, permission and detach, reads on a background thread (16 KiB reads, bounded frame parser). **Every parsed message is applied in arrival order to one state machine (`Receiver`, which owns the `StatusLink`)**: sequence 12 followed by 11 in one read leaves 12 accepted, an invalid notice between messages is honoured, and the result never depends on USB read boundaries. Only the resulting view is coalesced for the screen (a single "refresh" flag, no queue). Each connection has a generation: a reader of an obsolete connection can neither deliver data nor end the current one; the descriptor has one owner and at most one old reader can still be closing beside a new one. **A reader that cannot be stopped is contained by ending the process (`ReaderWatchdog`, hardware defect D1):** on the ZenPad the kernel's `acc_read` can stay blocked after a cable pull, closing the descriptor does not wake it, and the accessory device then stays busy so Android cannot hand over the next accessory. If a reader told to stop is still alive after 2 s, the app schedules its own relaunch (`AlarmManager`, no permission needed; only while the screen is the app's) and ends its process; after the user left the app it just ends the process, and the next attach starts the app as usual. The screen is dark for about a second and the state is re-learned from the next message, never replayed. The app renders a 7-inch landscape screen with large type: readiness headline, armed or playing cue, next and previous cue, position, engine state, progress and time (marked as an estimate), whether GO would be accepted (a separate fact from readiness, shown only while live), four tiles (audio, controller, setlist, import) each with a word (OK, CHECK, FAIL) in addition to its colour, and a fixed three-line warning area (the worst warnings first, the remainder counted as "+ N more"). Text sizes are fixed in dip (not scaled by the system font size), long names are ellipsised on fixed rows, and the warning area has a fixed height, so growing warnings cannot displace the headline, the cue or the GO line; this is reasoned from the layout code and **not yet seen on the 1024 x 600 panel**. Freshness uses `SystemClock.elapsedRealtime` since the last advancing `seq`, with the contract's 2 s threshold; duplicate, replayed or reordered messages never refresh it; a new `app.instance` is adopted at once; an unsupported `schema_version` is refused; USB detach marks the state not current immediately. A state that is not current is dimmed, labelled "LAST KNOWN STATE - NOT CURRENT", and shows no readiness tiles and no GO line. Status logic is a line-for-line counterpart of `cue.presentation`: `tests/fixtures/display/parity.json` records the Python reference's link, headline, level, note, age, issues and setlist lines for 171 scenarios (every fixture and its freshness steps, every contract field absent or mistyped, sizes, versions, reordering, instance changes, readiness cases) and the Java tests must reproduce all of them. Build and install: [android/README](../android/README.md). The screen stays awake while the app is in the foreground (this integration phase only). Not implemented, by design: any button, configuration, creative mode or other V2 capability.

### Remaining physical qualification (not done)

Real AOA negotiation and bulk transfer to the ZenPad; the accessory permission flow on Android 5.0.2; behaviour with the cable at the intended length and with ADB disabled; sustained charging and battery balance with the screen on; replug, host reboot and phone reboot recovery; unattended start; legibility at stage distance; mounting. Until ACCEPTANCE M8 rows have dated evidence the display milestone is **not** complete.

## Fixtures

`tests/fixtures/status/*.json` (the v1 contract as of M5; v1 was finalised before its first release, so the review corrections to `controller.available` and the diagnostic text are part of v1, not a version change) are real `contract.build()` output for scenarios driven through the real `CueApp`: `normal_operation`, `state_empty`, `state_ready`, `state_ready_middle_cue`, `state_starting`, `state_playing`, `state_stopping`, `state_complete`, `state_error`, `audio_missing`, `audio_ambiguous`, `audio_indeterminate`, `audio_indeterminate_playing`, `controller_missing`, `import_in_progress`, `pending_setlist`, `failed_import_retained`, `failed_import_cleared`, `restored_after_restart`, `startup`, `shutdown`, `unicode_filenames`. They use `seq` 42 and `mono` 1000.0, so a consumer that compares `mono` with its own clock will rightly call them stale; replay them with `StatusLink(same_host=False)` or advance `seq` yourself. `tests/test_contract.py` fails if a fixture drifts from the live contract; regenerate deliberately with `CUE_UPDATE_FIXTURES=1 python3 -m unittest tests.test_contract`.
