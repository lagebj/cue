# ADR 0014: Headless mode and systemd service

Status: Accepted (M4). systemd, udisks2 and boot behaviour are verified only on the appliance.

## Context

The appliance has no display, login or terminal and no network at rehearsal. The interactive terminal reads stdin, which a service does not have.

## Decision

- `python3 -m cue --headless --config PATH` runs the same application, adapters and state machine without ever touching stdin or a TTY; stdin EOF cannot end it. It runs in every cue state and with no peripherals until SIGTERM/SIGINT, then performs the normal shutdown (stop playback, reap mpv, remove the runtime directory, stop ingest, release the controller grab). Interactive mode is unchanged.
- `cue.service` (`deployment/systemd/`): `User=cue`, `After=local-fs.target sound.target udisks2.service`, no network or device dependencies, `Restart=on-failure` with `RestartSec=3` and a start-rate limit, logs to the journal, `RuntimeDirectory=cue` (`XDG_RUNTIME_DIR` for mpv IPC), `StateDirectory=cue`. Hardening that is compatible with `/dev/snd`, `/dev/input` and D-Bus (`NoNewPrivileges`, `ProtectSystem=full`, `ProtectHome`, `PrivateTmp`, kernel protections); no `PrivateDevices`. The cache `flock` and the exclusive evdev grab prevent concurrent instances.
- `deployment/install.sh`: idempotent, root-only; installs `/opt/cue` (root-owned, no previous copy kept), creates `cue` (groups `audio`, `cue-input`; never `input`), preserves `/etc/cue/config.yaml` and `/var/lib/cue`, installs the polkit mount rule for `cue`, generates the udev rule from the controller ids in the local config (ids never in Git), installs logind/sleep drop-ins (power button powers off; no suspend/idle sleep), reloads systemd. Enabling, starting and rebooting stay operator actions.

## Alternatives

A separate headless program or a TTY emulation (rejected: duplicates behaviour); `network-online.target` ordering (rejected: offline appliance); a Debian package (deferred).

## Consequences

Without a display the operator cannot see import failures (see `docs/QUICKSTART.md`); diagnostics are journal and `systemctl` based. *Amended by ADR 0015 (M5): Cue now publishes a read-only status file that `python3 -m cue.status_view` and a future display read; `RuntimeDirectoryMode` is 0755 so local readers can traverse `/run/cue`.*

## Validation

`tests/test_headless.py`; `systemd-analyze verify`; physical acceptance in `docs/ACCEPTANCE.md` M4.
