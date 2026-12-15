# ADR 0009: HID device identification and selection

Status: Accepted (M3). Physical behaviour unverified until `docs/ACCEPTANCE.md` M3 is run on the OptiPlex.

## Context

The pedal is a replaceable USB HID device that Linux exposes as one or more `/dev/input/eventN` nodes. `eventN` numbers change on every reconnect, a composite device can expose several nodes, and an ordinary keyboard looks the same as a pedal to evdev. Selecting "the first keyboard" would let unrelated input control a live show.

## Decision

- The configuration must name the device (`controller.device.vendor_id` and `product_id`, quoted hexadecimal). Optional `name` (exact input name) and `serial` (exact `uniq`) narrow the match. There is no default and no path-based selection; paths are never configured.
- Discovery reads identity from sysfs (`/sys/class/input/event*/device/{name,uniq,id/vendor,id/product}`), which needs no privileges and opens nothing. Only nodes whose identity matches are opened. Unrelated keyboards and mice are never opened, read or logged.
- A matching node is accepted only if it reports every mapped key code (`EV_KEY` capabilities). This resolves composite devices without configuring USB interface numbers or `phys`, which depends on the USB port.
- Exactly one acceptable node is required. Several (for example identical pedals) report `ambiguous` with the paths; nothing is read from any of them until the owner adds `name` or `serial`. Any matching node that cannot be opened reports `permission_denied` (the uniqueness of the match cannot be proven).
- Discovery is a bounded poll (`reconnect_interval_seconds`, 0.1-30, default 1) in a dedicated thread; no `pyudev` dependency, no reliance on stable paths. `python3-evdev` is the only runtime addition and is imported only when a controller is enabled.
- Serial numbers are never written to logs or status.

## Alternatives

`/dev/input/by-id` symlinks (path-based configuration, still ambiguous for composite devices, absent without serial); pyudev monitoring (new dependency; polling sysfs once per second is sufficient and simpler to test); hidraw (would require per-device report parsing, out of scope).

## Consequences

Hotplug latency is up to one interval. A pedal whose nodes share vendor/product and differ only in capabilities works without `name`. Two identical pedals need `serial`, or only one may be connected.

## Validation

`tests/test_hid.py` (DiscoveryTests, RealEvdevHandleTests), `tests/test_hid_config_cli.py`, `features/cue.feature` "USB HID controller discovery and selection".
