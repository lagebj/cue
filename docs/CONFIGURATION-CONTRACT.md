# Configuration contract (ADR 0023)

Status: **Accepted contract (owner, 2026-12-26), implemented as a simulation.** Code: `cue/controller/config_service.py`. Tests: `tests/test_controller_config.py`. Protocol context: [CONTROLLER-PROTOCOL](CONTROLLER-PROTOCOL.md).

The service is exercised only on isolated temporary YAML files. **It is not wired into the deployed appliance, and no installed configuration is touched.** Settings never go through direct YAML writes by a controller.

## What can be managed

An explicit allow-list of eight **restart-only** settings: `logging.level`, `logging.format`, `playback.start_timeout_seconds`, `playback.stop_timeout_seconds`, `usb.poll_interval_seconds`, `usb.mount_timeout_seconds`, `usb.import_timeout_seconds`, `status.interval_seconds`. A change never affects the running appliance; it takes effect at the next start. An "idle" effect class exists in the model but has no members. Everything else is protected and refused with `SETTING_NOT_MANAGEABLE`: audio, setlist, cache, controller mapping, the free-space reserve, command validation and boot behaviour. The existing YAML model is unchanged and no new setting is added to `cue.config`.

## Flow

1. **Inspect** (any mode): revision, current manageable values, protected areas. Changes nothing.
2. **Stage** (MANAGEMENT, safely idle): the complete resulting document is validated by the existing `cue.config.parse`; an invalid result is refused (`INVALID_CONFIGURATION`) and nothing is written. One staged change per appliance at a time (`STAGED_CHANGE_EXISTS`); a stale base revision is `REVISION_CONFLICT`. The proposal belongs to its session and epoch.
3. **Apply**: needs the proposal id, the matching config revision and the confirmation token. Two fsynced temporary files are written (previous first, then the new live file) and replaced atomically; a failure leaves the live file and the older previous copy intact and can be retried. A malformed current file is refused, never replaced by defaults.
4. **Roll back**: restores the one retained previous valid configuration (`NO_PREVIOUS_CONFIGURATION` if none); it is itself reversible and cannot change protected settings.
5. Reconnecting, a mode change or an intervening file change drops or voids the staged change; it is never applied by another session.

## Limits

- Re-dumping the YAML loses comments and formatting of the managed file. Documented, not hidden.
- Only one previous configuration is retained.
- The service needs a safely idle appliance (not ERROR, no unconfirmed termination); configuration I/O runs outside the application lock.
- Diagnostics never contain paths.
- Not qualified on the appliance: no service restart, installed paths or permissions were exercised.
