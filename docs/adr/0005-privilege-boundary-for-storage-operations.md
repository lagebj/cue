# ADR 0005: Privilege boundary for storage operations

Status: Accepted (M2)

## Context

The playback application must stay suitable for an unprivileged systemd service, while mounting removable media is normally privileged.

## Decision

The Cue process runs unprivileged and owns only its cache directory (`0700`). The sole privileged-adjacent operation, mounting a removable filesystem, is delegated to udisks2 and authorised by a polkit rule limited to the `cue` account and the mount action (example in `deployment/polkit/`). Cue never calls `sudo`, formats, repartitions or touches non-USB devices, and cannot reach a device that is not an eligible USB filesystem. The cache root must carry the `.cue-cache` marker (or be empty) so a misconfigured path can never make Cue delete unrelated data; configuration rejects system directories as the cache root.

## Alternatives

A privileged helper service with its own protocol (more code and attack surface for one operation); running Cue as root (rejected).

## Consequences

Installing the polkit rule is an operator/provisioning step (milestone 5). Without it the mount fails with a visible diagnostic and nothing is imported; a source that the OS already mounted read-only still works.

## Validation

`tests/test_usb.py` (MountTests), `tests/test_cache.py` (LayoutTests), `tests/test_m2_config_cli.py`.
