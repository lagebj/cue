# USB HID controller (M3)

Cue reads a foot controller through Linux evdev and turns **presses** into the commands `GO`, `STOP`, `NEXT`, `PREVIOUS` and `RESET` through the same application boundary as the terminal. It starts nothing by itself: connecting, reconnecting, or holding a button never plays audio (ADR 0009-0012). The Olympus RS31H is a reference only; its real event codes are **not verified** and nothing here hardcodes a model.

Runtime dependency (Debian 13): `sudo apt install -y python3-evdev` (included in `deployment/bootstrap.sh`; diagnostics also use `usbutils evtest`). Nothing else is added; no network is needed.

## 1. Identify the controller (no privileges needed)

```sh
lsusb                                   # Bus .. ID 04b3:3108 ...  -> vendor_id "04b3", product_id "3108"
python3 -m cue.hid_diag list            # event nodes, name, vendor/product, serial (uniq)
udevadm info -a -n /dev/input/event5 | grep -E 'ATTRS\{(idVendor|idProduct|serial|name)\}'   # alternative
ls -l /dev/input/by-id/                 # informational only: Cue never uses these paths
```

Plug and unplug the controller and watch which entries appear. Use the ids of **your controller only**. If two nodes appear (composite device) note both; Cue picks the one that reports the mapped keys, or you narrow with `device.name`.

## 2. Find the event codes (diagnostics never issue cue commands)

Permission is needed to read the node (section 3). For a first look you may use `sudo`:

```sh
sudo python3 -m cue.hid_diag watch /dev/input/event5 --grab     # prints e.g. "KEY_A (code 30) press"
sudo evtest /dev/input/event5                                    # alternative; shows every event type
```

While the service runs, the first press of any key that is not mapped is logged at INFO as `controller_key_unmapped` (key name and code; auto-repeat and releases are not logged), so a working keyboard sending an unexpected key is distinguishable from a keyboard sending nothing. It never issues a command.

`hid_diag` never creates the application and cannot play. `--grab` keeps the keystrokes from typing into the console. Press every pedal several times and write down the name for each. If a pedal produces no `KEY_*`/`BTN_*` events (for example only `EV_REL`/`EV_ABS`/`EV_MSC`), stop: M3 supports `EV_KEY` only; document the observation and the adapter extension needed, do not guess.

## 3. Permissions (never run Cue as root)

Event nodes are readable only by root and group `input`. Do **not** add Cue to `input` or loosen `/dev/input`. Install the narrow rule from `deployment/udev/70-cue-controller.rules.example`:

```sh
sudo groupadd --system cue-input
sudo usermod -aG cue-input "$USER"       # log out/in; later the dedicated service account
sudo sed -e 's/XXXX/04b3/' -e 's/YYYY/3108/' deployment/udev/70-cue-controller.rules.example \
     | sudo tee /etc/udev/rules.d/70-cue-controller.rules
sudo udevadm control --reload && sudo udevadm trigger --subsystem-match=input --action=change
```

Verify: `ls -l /dev/input/event*` shows `root cue-input crw-rw----` for your controller's node **only**; `id` shows `cue-input`; `udevadm test $(udevadm info -q path -n /dev/input/event5) 2>&1 | grep -i cue-input`. Security: members of `cue-input` can read that device's events; no other input device is affected; the rule grants no write access beyond the group and nothing is world-readable. Recovery from `permission_denied`: re-check the ids in the rule, `groups` of the running account (a new login is required after `usermod`), then replug or re-run the `udevadm trigger`. Cue only reports the failure and keeps retrying; it never changes permissions. Remove the rule and group to revoke. `deployment/install.sh` manages this rule through `deployment/controller-rule.sh`: it reads the ids with the application's own parser (quoted, optional `0x`, 1-4 hex digits, normalised to four lowercase digits) and installs or replaces `70-cue-controller.rules` for exactly that id; it removes the rule when the controller is disabled, has no section or still has the documented `XXXX`/`YYYY` placeholders; and it leaves the rule unchanged, changes nothing in udev and fails the installer run (exit 2, reported at the end) when the controller configuration is invalid, so a typo can never silently revoke a working controller or grant a wrong one. It reloads and re-triggers udev on every run, even when the file is unchanged, so a failed or interrupted run converges when the installer is run again (a failed reload or trigger is reported and fails the run). It never touches other rule files. Removing the rule does not revert a node that is already open or already has its group: reconnect the controller (or reboot) for the tighter permissions to apply.

## 4. Configure

Append to your Cue config (see `examples/controller.yaml`):

```yaml
controller:
  enabled: true
  backend: evdev
  device: {vendor_id: "04b3", product_id: "3108"}   # quoted hex; optional: name, serial
  mappings:                        # YOUR observed names or numeric codes
    KEY_A: GO
    KEY_B: STOP
    KEY_D: NEXT
    KEY_C: {short: PREVIOUS, long: RESET}   # tap = PREVIOUS, hold 1.5 s = RESET
  long_press_seconds: 1.5          # optional, 0.3 to 10
  exclusive: true                  # default
  reconnect_interval_seconds: 1    # 0.1 to 30
```

The section is optional; without it (or with `enabled: false`) nothing is opened. Only GO, STOP, NEXT, PREVIOUS and RESET are accepted, the same code may not be mapped twice, ids must be quoted, unknown keys are rejected. Logical reference layout: main = GO, secondary = STOP, right = NEXT, left = PREVIOUS (short) / RESET (long), but the physical mapping is whatever you observed. `exclusive: true` (default) takes an exclusive grab so the pedal cannot type into the console and a second Cue cannot share it; use `false` only for diagnostics.

## 5. Status and logs

`STATUS` shows `controller: <state> (configured vid:pid) device=... ; last GO`. States: `searching`, `connected`, `ready`, `disconnected`, `permission_denied`, `ambiguous`, `grab_failed`, `sync_lost`, `error`, `disabled`. They are independent of the cue state. Structured events on stderr: `controller_searching|connected|ready|disconnected|permission_denied|ambiguous|grab_failed|sync_lost|error`, `controller_command` (key, command, accepted), `controller_resynchronised`, `controller_lost`, `controller_released`, `controller_stopped`. Raw key events from the configured device appear only at `logging.level: DEBUG` (`controller_raw`); other devices are never read. The first `STATUS` after start may briefly show `searching`.

## 6. Behaviour guarantees (simulated-tested; physical behaviour unverified)

Only a press edge commands, once; releases, auto-repeats and duplicate presses do not. Keys held at connect, reconnect or after `SYN_DROPPED` are ignored until released. Queued events from before a session are discarded. Disconnect never stops playback and reconnect never starts it. `RELOAD`, `ACTIVATE` and `QUIT` are terminal-only; a newly inserted setlist activates by itself when idle, so no terminal is needed (ADR 0008, 0012). A gesture button's tap acts on release (not press); holding it for the threshold issues the long command once and its release issues nothing; disconnect, resync or a button held at connect cancel/prevent gestures (ADR 0010). With five or more buttons map RESET directly and skip gestures. No debounce is implemented.

## 7. Temporary spare keyboard (not pedal acceptance)

If the pedal is unavailable, use a **dedicated spare USB keyboard**: find its ids (section 1), map four keys you will not otherwise type (e.g. `KEY_F1`..`KEY_F4`), keep `exclusive: true`, and apply the udev rule for **its** ids. Never configure your everyday keyboard. A passing keyboard test says nothing about the pedal's event codes, bounce or long-cable behaviour.
