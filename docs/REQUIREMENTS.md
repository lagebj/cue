# Requirements

Behavioural scenarios are specified in [`features/cue.feature`](../features/cue.feature) (each scenario names its verifying tests). This document keeps the product contract and resolved decisions.

## V1 acceptance criteria

| Scenario | Expected result |
|---|---|
| Boot without monitor/keyboard | Service starts, first cached cue armed, no audio |
| Valid USB import | Root-level supported audio files ordered per the setlist contract below, copied locally and validated before activation |
| Invalid/empty import or removal during copy | Previous valid cache retained, error reported; staging removed |
| USB removed after import | Playback unaffected |
| GO while idle | Only armed cue plays |
| GO while playing | Ignored |
| STOP while playing | Stops and re-arms same cue |
| NEXT/PREVIOUS while idle | Move one position, no wrap |
| NEXT/PREVIOUS while playing | Ignored |
| Natural completion | Arm next; after last cue mark complete |
| Playback failure | Explicit error, no advance |
| Controller disconnect/reconnect | Current clip continues; no phantom command |
| Insert a different USB setlist | Imported, validated and activated automatically when idle (deferred during playback); nothing plays |
| Audio interface missing | Explicit error, no fallback |
| Power/service restart | No automatic playback; valid cached set available |
| Network disabled | All live functions work |

## Setlist contract (M1, ADR 0002)

The source (local directory in M1, USB root later) is the setlist. Audio files (WAV, FLAC, MP3; extension case-insensitive) must be directly in its root. Subdirectories, hidden files, symbolic links and other files are ignored. Order: files named `<digits>_<name>` first by numeric value (any padding width), then the rest alphabetically (case-insensitive, original name as tie-break). Duplicate prefixes are allowed with a warning; gaps are fine. Timestamps, metadata and enumeration order never matter. A candidate is activated only if every file passes ffprobe inspection and a full ffmpeg decode; otherwise it is rejected with per-file diagnostics. An empty source yields EMPTY. WAV 24-bit/48 kHz is preferred. Status display beyond the terminal is deferred but required to evaluate stage usability.

## Resolved behaviour (M1) — for owner review

These resolve ambiguities not settled by the table above.

1. **ERROR recovery**: nothing is retried automatically. GO is ignored in ERROR. STOP acknowledges the error and re-arms the same cue; NEXT, PREVIOUS and RESET re-arm (and clear the error).
2. **COMPLETE**: RESET arms cue 1 and PREVIOUS arms the final cue (M3). GO/NEXT/STOP are ignored.
3. **EMPTY**: all commands are ignored.
4. **RESET** is accepted in READY, COMPLETE and ERROR; ignored during STARTING/PLAYING/STOPPING.
5. **STOP** while STOPPING, READY, COMPLETE or EMPTY is ignored.
6. **Failure while stopping**: if the player process is confirmed dead after a STOP request the cue is re-armed (stopped); only a process that cannot be terminated yields ERROR.
7. **Natural end racing with STOP**: STOP wins; the same cue is re-armed and nothing advances.
8. **Invalid or empty setlist at startup**: Cue stays up in EMPTY with diagnostics; it never activates a partial set. The development-only `RELOAD` command rescans while idle; a failed or empty reload keeps the previous valid setlist.
9. **Progress** in snapshots is a wall-clock estimate from confirmed start, not an mpv position.
10. **Shutdown** (QUIT, end of input, SIGINT, SIGTERM) stops playback and releases resources; it does not wait for natural completion.

## USB import and local cache (M2, ADR 0004-0008)

1. **Automatic**: inserting (or booting with) one eligible USB stick imports it without any operator command. Several eligible filesystems at once import nothing (`ambiguous`).
2. **Source contract**: the stick root is the setlist (same rules as above); the source is read-only and never modified; no metadata is written to it.
3. **Local only**: after a successful import Cue plays only from the committed cache; removing the stick (or rebooting without it) changes nothing.
4. **Atomic and validated**: a candidate becomes active only after full copy, integrity check and ffmpeg validation of the staged copy. Any failure, cancellation or removal leaves the active and previous setlists untouched and removes staging.
5. **Identity**: identical content (names, order, bytes) is never copied twice and never resets the current cue; labels and timestamps do not matter.
6. **Bounded storage**: active + at most one previous + one staging candidate, within `cache.max_total_bytes`, `max_setlist_bytes` and `min_free_bytes`; reclaimed automatically (abandoned staging, obsolete, previous; never the active or referenced setlist); an import that cannot fit is rejected with diagnostics.
7. **Activation** (ADR 0008, amended in M3): only while no cue is STARTING/PLAYING/STOPPING. Import work pauses during playback. A validated candidate is activated automatically at the first idle moment (cue 1 armed, nothing plays); a candidate that waited for playback, or lost a race with GO, is `pending` until then. If GO is serialised before activation the cue plays and the candidate waits; if activation is first, GO plays cue 1 of the new setlist. A failed activation keeps the active setlist. Identical content never resets the cue position. Terminal `ACTIVATE` is only a manual fallback. An import never starts audio or interrupts a cue.
8. **Recovery**: restart restores the last committed setlist, falls back to the previous generation if it is damaged, removes abandoned data, reports every recovery action, and never plays.
9. **RELOAD** (cache modes) only rescans sources through the same pipeline; it cannot bypass validation or activation rules. In `directory` mode (development) it works as in M1.
10. **Status**: terminal STATUS shows import state/progress, pending setlist, active id, previous availability, cache usage and capacity, free space, failure reason and recovery/cleanup warnings.

Owner decisions pending: enabling NTFS. (Mid-set insertion auto-activating is decided: ADR 0008, M3.)

## USB HID controller (M3, ADR 0009-0012)

1. **Explicit and optional**: a `controller` section (`enabled`, `device.vendor_id`/`product_id`, optional `name`/`serial`, `mappings`, `exclusive`, `reconnect_interval_seconds`) enables it; without it Cue behaves as in M1/M2. Selection is by identity, never by "first keyboard"; ambiguous matches and unreadable devices accept no input.
2. **Commands**: only `GO`, `STOP`, `NEXT`, `PREVIOUS`, `RESET` may be mapped, from observed Linux key codes; they pass through the same `CueApp.execute()` as the terminal and obey every existing rule. `RELOAD`, `ACTIVATE`, `QUIT` are terminal-only.
3. **Presses only**: one command per intentional press; release, auto-repeat, duplicate presses, unmapped keys and non-key events do nothing (the first press of an unmapped key is only logged, at INFO as `controller_key_unmapped`). The only gesture is the optional long press (`{short: X, long: Y}`, threshold `long_press_seconds`, default 1.5 s) between different NEXT/PREVIOUS/RESET commands: a tap commands `X` once on release, a hold commands `Y` once at the threshold and its release commands nothing; recovery events cancel it. No GO/STOP gestures, double presses, chords or debounce.
4. **Recovery is silent**: connecting, reconnecting, resynchronising (`SYN_DROPPED`) or starting with a button held never commands; a held button is unarmed until released. Disconnect never interrupts playback and reconnect never starts it.
5. **Lifecycle**: discovery never blocks startup or the terminal; a missing, unreadable or ambiguous controller is reported in `STATUS` and logs; shutdown ends the worker and releases the handle and exclusive grab; faults in the worker never end the application.
6. **Privileges**: Cue runs unprivileged; access comes from a udev rule scoped to the controller's USB ids (ADR 0011).
7. **Status**: controller state (`searching`, `ready`, `disconnected`, `permission_denied`, `ambiguous`, `grab_failed`, `sync_lost`, `error`, `disabled`) is independent of cue state.

Real event codes, bounce, long-press feel and cable behaviour of the pedal are unverified. Four-button reference mapping: GO, STOP, NEXT, PREVIOUS (short) / RESET (long).

## Rehearsal navigation (M3)

Rehearsal is a primary use case and needs no terminal. GO plays the armed cue from its beginning; STOP re-arms the same cue; NEXT/PREVIOUS move exactly one cue while idle; RESET arms cue 1 while idle. Navigation never plays, never wraps (PREVIOUS at cue 1 and NEXT at the last cue do nothing) and is ignored during STARTING/PLAYING/STOPPING. Natural completion arms the next cue; completing the final cue enters COMPLETE, where GO, NEXT and STOP are ignored, **PREVIOUS arms the final cue** and RESET arms cue 1. Repeating a cue: STOP then GO, or PREVIOUS after it ended then GO; repeating a song: PREVIOUS back to its first cue. No song grouping or extra metadata.

## Appliance operation (M4, ADR 0013-0014)

1. **Headless**: `--headless` needs no stdin/TTY, survives stdin EOF and the absence of every peripheral, and stops only on SIGTERM/SIGINT with the normal clean shutdown. Interactive mode remains.
2. **Service**: `cue.service` starts at boot as the unprivileged `cue` user without network, login or device dependencies, restarts on failure with delay and rate limit, logs to the journal and is enabled only by the operator. Boot and restart never play.
3. **Audio selection**: `audio.selection: auto_usb` uses the sole eligible USB playback interface, resolved by stable ALSA card id to an explicit target; none or several reject GO with the cue still armed; never any fallback output. `explicit` and `null_sink` are unchanged. Loss of the session's own interface during playback stops the session as an error (cue retained, no advance); another USB audio device appearing meanwhile does not interrupt it (GO is then rejected as ambiguous until only one remains); reconnection or replacement restores availability only and never plays. A failure to *read* the ALSA tree (as opposed to an interface being absent) is indeterminate: GO is refused, a running session is not interrupted, no other interface is selected from incomplete discovery, the status says "cannot inspect USB audio interfaces" rather than "disconnected", and recovery never plays.
4. **Offline**: no runtime dependency on network, DNS, NTP or remote services. **Power**: a short power-button press shuts down cleanly; sleep and idle actions are disabled.
5. **Diagnostics**: `python3 -m cue --config PATH --diagnose` prints version, audio selection, matching controller nodes and cache state and exits. It is read-only: it never creates the application, opens audio, grabs or reads a controller, mounts media or locks the cache, so it is safe while the service plays. `audio: ready` means discovery only, not that the device opens or sounds.
6. **Status**: import failures that leave an older cached setlist active are reported by the operational status (M5, below) and the journal.

## Operational status (M5, ADR 0015, docs/DISPLAY.md)

1. **Read-only projection**: Cue publishes a versioned JSON snapshot (`schema` `cue.status`, `schema_version` 1) derived from `CueApp.snapshot()`; it adds no state machine and accepts nothing back. No HTTP, socket, MQTT, USB networking, Bluetooth, Wi-Fi or database. A display or consumer is never a prerequisite for playback.
2. **Transport**: one file, atomically replaced, in volatile storage (`/run/cue/status.json`; default `$XDG_RUNTIME_DIR/status.json`; optional `status:` section with `enabled`, `file`, `interval_seconds`). An initial snapshot at start, then four per second including heartbeats and playback progress; a unique application instance id, a strictly increasing sequence number, a monotonic timestamp and the schema version in every message; at most 32 KiB; Unicode and control characters valid; no absolute paths, serials, credentials or network data; nothing accumulates and nothing is written to persistent storage: publication is **disabled** (logged once; Cue otherwise unaffected) if the destination is confirmed non-volatile or would overwrite an unrelated file, with `status.allow_non_volatile` as a development-only override.
3. **Isolation**: publication never holds the application lock while serialising or writing, has no queue, callback or acknowledgement, never waits for a consumer, performs all status I/O, including the destination preflight, on its own worker so that startup and shutdown never wait for it (bounded waits only; a failed final snapshot is covered by stale-state detection), logs failures at a bounded rate, recovers without a restart and can never end Cue or interrupt audio. A stalled application produces no new heartbeats.
4. **Content**: engine state, armed/current/previous/next cue, duration, estimated elapsed/remaining/progress, session, error and GO availability with reason; setlist, origin (cache or development source), previous generation, import state, phase and progress, pending activation, and the **last import outcome of this run**; audio, controller (independent of playback) and storage status; lifecycle `initialising`, `operational` or `shutting_down`. STOP is not PAUSE: no paused state exists. COMPLETE does not present the final cue as armed. Progress is an estimate from the confirmed start.
5. **Rejected import**: when an import fails (or is cancelled, ambiguous or empty) while an older cached setlist stays active, the status says so for the rest of the run, also after the stick is removed or the importer returns to idle. A successful import or a valid identical setlist clears it. After a restart nothing is claimed: `setlist.confirmed_this_session` is false and a restored cache is not proof that a newly intended setlist was imported. Activation, cache, retention and playback semantics are unchanged.
6. **Diagnostics are summaries, not copies**: the published text contains no absolute path, device node, serial number, credential or network information. Subsystem diagnostics are replaced by derived summaries or bare file names (a failing audio file is still named), unknown text is generic, any remaining text containing a path separator is withheld, and the journal keeps the original.
7. **Readiness**: operator readiness is a pure, deterministic interpretation separate from the engine state, audio, controller, setlist/import outcome and link freshness. An armed cue with a missing or ambiguous audio interface, no valid setlist or an engine error is NOT READY; a missing configured controller, a failed import, a pending activation or storage warnings are warnings. It adds no GO restriction. Audio "ready" is discovery only.
8. **Freshness**: a consumer validates every field it uses (types, enumerations, finite ranges, sizes; invalid is never READY and never crashes the dashboard) and shows waiting (no data), the live state (advancing sequence), connection lost (no advance for 2 s, including after SIGKILL), incompatible version, invalid or oversized status, a new instance and shutdown (never ready). The accepted payload moves only forward (a higher sequence or a new instance): older, equal or reordered messages change neither it nor the freshness; after a malformed message only a strictly newer sequence (or a new instance) restores live, so a replay never revives a connection. A remote display must use its own monotonic receipt time, not the publisher's timestamp. The controller is reported available only in `ready`, not in the transitional `connected`.
10. **Wired display (M8, optional, ADR 0030)**: an independent adapter may forward the validated status bytes over a USB accessory link to a dedicated Android display. It is disabled by default, has no dependency on or from Cue Core, sends no command in either direction, never re-stamps or replays stale state as fresh, keeps no queue, selects only the explicitly configured device at its explicitly configured physical USB port (a device elsewhere is never touched), is deployed beside the running Cue without replacing it,, and its absence, failure or malfunction never affects playback, import, the controller or the status file. A display must show a state as current only while it is fresh by its own monotonic clock; a connected cable never implies a healthy appliance. It is not a control surface.
9. **Reference consumer**: `python3 -m cue.status_view` is read-only: no application, audio, controller, storage or cache access and no commands; it starts before or after Cue, survives restarts and reconnects; `--once` prints a plain-text snapshot (exit 0 if fresh, 3 otherwise). `--diagnose` is unchanged.

## Output level (ADR 0003)

By default Cue plays every file at fixed unity gain: no volume control, ReplayGain, normalisation or filters. The one exception is the opt-in attenuation-only normalisation of ADR 0022 (amends ADR 0003; disabled unless the YAML `normalization` section enables it; see [LOUDNESS](LOUDNESS.md)): it may only attenuate, one gain per file, with no filter, ReplayGain or volume control. Output level is managed on the analog side (interface control, ALSA mixer, FOH or recording rig). Files should be mastered to a consistent level, for example peaks at or below -1 dBFS. Cue never changes mixer state.

## V2 direction

The proposed V2 contract lives in [`docs/specs/creative-performance-appliance.md`](specs/creative-performance-appliance.md); conflicts with this document are listed in [`docs/specs/reconciliation.md`](specs/reconciliation.md). Nothing in this document changes until a V2 ADR is accepted **and implemented**. ADR 0016, 0017 and 0018 are Accepted (2026-12-20); only their logical foundations exist (V1 milestone: domain model, mode mechanism with PERFORMANCE only, simulated prepared-cue contract; see [DOMAIN-MODEL](DOMAIN-MODEL.md)) and none of it changes the deployed appliance: the STOP rule in M1 #5 and the re-arm behaviour above remain the shipped contract, and ADR 0018 will apply only to prepared cues, never to raw USB cues.

## Deferred

MIDI, custom controller, remote USB display, long USB extension choice, multichannel routing, rack construction, physical effects bypass and dry/wet capture. These are not requirements for the first software prototype; physical bypass and feedback should be assessed before live use.
