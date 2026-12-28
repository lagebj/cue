# Configuration contract (ADR 0023)

Status: **Accepted contract (owner, 2026-12-26), implemented as a simulation.** Code: `cue/controller/config_service.py`. Tests: `tests/test_controller_config.py`. Protocol context: [CONTROLLER-PROTOCOL](CONTROLLER-PROTOCOL.md).

The service is exercised only on isolated temporary YAML files. **It is not wired into the deployed appliance, and no installed configuration is touched.** Settings never go through direct YAML writes by a controller.

## What can be managed

An explicit allow-list of **restart-only** settings (eight operational ones, plus the three V3 level-policy settings `normalization.enabled`, `normalization.target_lufs` and `normalization.true_peak_ceiling_dbtp`, bounded to -50..0 LUFS and -20..0 dBTP; `normalization.bypass` is deliberately not manageable). The eight operational ones are: `logging.level`, `logging.format`, `playback.start_timeout_seconds`, `playback.stop_timeout_seconds`, `usb.poll_interval_seconds`, `usb.mount_timeout_seconds`, `usb.import_timeout_seconds`, `status.interval_seconds`. A change never affects the running appliance; it takes effect at the next start. An "idle" effect class exists in the model but has no members. Everything else is protected and refused with `SETTING_NOT_MANAGEABLE`: audio, setlist, cache, controller mapping, the free-space reserve, command validation and boot behaviour. The existing YAML model is unchanged and no new setting is added to `cue.config`.

## Flow

Every mutating step is an **admitted transaction**: the controller core decides admission under the appliance arbitration lock (session still live and the owner, ordering, epoch, MANAGEMENT, safely idle, revision, confirmation), registers the transaction with `CueApp` (so the mode cannot change until it ends), and only then does file I/O outside the lock. The registration is released on every completion path. A mode transition that occurs before admission makes the request fail admission; one attempted while a transaction is outstanding is refused (`NOT_IDLE`). Other idle-only operations, including a second configuration request, are refused the same way while it runs. Disconnecting after admission does not cancel it; disconnecting before admission means it never runs. For an apply, ownership of the exact validated proposal passes to the transaction at the admission step (`begin_apply`): from then on the transaction, not the session, holds it, so a disconnect, a discard or another session cannot remove or substitute it, and the pin is released on every completion path. **After a terminal failure** the proposal follows its owner: while the owning session is still connected it is retained (the owner may retry or discard it); when that session ended during the transaction it is dropped at the terminal outcome, so no proposal is ever left under a closed session, none is transferred to another session and nothing is retried or applied on reconnection. This applies to recoverable failures (the detail states that the files were verified unchanged or restored); `CONFIG_RECOVERY_REQUIRED` is different and stays fail-closed: stage, apply and rollback are refused for every session until `reconcile()` or a restart. **Execution boundary:** under the arbitration lock admission is bounded in-memory work only (validation, reservation, pinning); a refusal is decided there and its answer, which reads the configuration revision from the file, is built after the lock is released; an exception during admission releases the reservation and the pin.

1. **Inspect** (any mode): revision, current manageable values, protected areas, whether recovery is required. Changes nothing.
2. **Stage** (MANAGEMENT, safely idle): the complete resulting document is validated by the existing `cue.config.parse`; an invalid result is refused (`INVALID_CONFIGURATION`) and nothing is written. One proposal at a time (`STAGED_CHANGE_EXISTS`); a stale base revision is `REVISION_CONFLICT`. A proposal belongs to **its session and control epoch**: another session can neither apply, replace nor discard it (it sees `NO_STAGED_CHANGE`), a delayed read with another epoch sees nothing and clears nothing (read-only views never change the lifecycle; a mode transition ends the proposal explicitly), and a session that ends while staging keeps no proposal.
3. **Apply**: needs the proposal id, the matching config revision and the single-use confirmation, whose token binds the current revision, the proposal's base revision and its digest. At execution the service re-reads the live file, re-verifies the revision and digest against the bytes it is about to replace, re-validates the target and re-checks that only manageable settings differ, then commits exactly the validated bytes.
4. **Roll back**: restores the previous valid configuration **that was confirmed**: the confirmation pins the previous file's revision and the service refuses (`REVISION_CONFLICT`) when the bytes it reads at execution differ. It cannot change protected settings and is itself reversible.
5. Reconnecting, a mode change or an intervening file change drops or voids the staged change.

## Transaction integrity and failure

Writing order: new live and rollback-copy temporaries, each fully written and synced; replace the rollback copy; replace the live file; read both back. Success is reported only when the live file equals the validated bytes and the rollback copy equals the former live file. After **any** failure, at **any** step, including an exception after a replacement or a directory sync that failed after `os.replace`, the service restores the original live file and rollback copy and verifies by reading:

| Verified outcome | Result |
|---|---|
| Nothing was changed | `CONFIG_APPLY_FAILED`, "nothing was changed (verified)" |
| Original restored | `CONFIG_APPLY_FAILED`, "previous configuration was restored and verified" |
| Live file verified, rollback copy not restorable | `CONFIG_APPLY_FAILED`, states that the rollback copy could not be restored; it does not claim the rollback history is intact |
| Live file cannot be verified (restoration failed or reading failed) | `CONFIG_RECOVERY_REQUIRED` |

After `CONFIG_RECOVERY_REQUIRED` every further stage, apply and rollback is refused with the same code and nothing falls back to defaults; `ConfigService.reconcile()` (the maintainer's explicit step, not a controller operation) or a new service instance after a restart clears it once the live file reads and validates. The recovery flag is in memory only.

## Optional creative storage (ADR 0044): a separate file

`/etc/cue/config.yaml` is **unchanged**: it gains no storage setting, and a `storage:` key there is still an unknown property (the deployed runtime and the V1 guardrails stay as they are). Creative storage is configured in its own optional file, like `display.yaml`; **absent file = single-SSD installation**:

```yaml
# /etc/cue/storage.yaml (optional; read only by the collector-side storage code, never by the playback path)
creative:
  directory: /srv/cue/creative               # normalised absolute path; must not overlap the cache or setlist source
  filesystem_uuid: 3f1c2d4e-5a6b-4c7d-8e9f-0a1b2c3d4e5f   # required unless shared: true; the expected ext4 UUID, never a device name
  reserve_bytes: 10737418240                 # optional, at least 1 GiB; initial default 10 GiB (ADR 0044 I2)
  shared: false                              # true: an explicit single-filesystem configuration (one ledger, one reserve); a stable setting, never a fallback
```

Unknown keys are errors; no block-device name or capacity can be expressed. The deployed runtime (`a37908f`) does not read this file, and nothing in the playback path will: a missing or invalid file never affects playback. An independent creative path whose filesystem is absent or different makes creative storage unavailable, never primary storage; `shared: true` is the only way to put the creative domain on the performance filesystem. Provisioned on the appliance only by an owner action ([APPLIANCE-STORAGE](APPLIANCE-STORAGE.md) section 7).

## Assumptions and limits

- The file is written by this service only. An external writer racing a transaction is **not** coordinated: a change between the read and the replace is possible. Revisions detect a change that happened before the read.
- Fault injection covers each boundary on an ordinary filesystem fixture. Directory-sync behaviour and power-loss durability are **not** proved and are not qualified; that is separate physical evidence.
- Re-dumping the YAML loses comments and formatting of the managed file.
- One previous configuration is retained, so rollback history is bounded.
- Restart-only: no setting is hot-reloaded, and the running appliance is never touched.
- Diagnostics never contain paths; the service is isolated fixture-only and not wired to the installed appliance.
