"""Configuration of the display adapter: its own file, never part of the Cue configuration (stdlib + PyYAML).

    display:
      vendor_id: "XXXX"          # required: the display device's USB ids as shown by lsusb (quoted hex)
      product_id: "YYYY"
      serial: "..."              # optional: also require this serial number (checked in every mode that exposes one)
      usb_port: "1-4.2"          # required: the physical port reserved for the display (lsusb -t)
      status_file: /run/cue/status.json
      interval_seconds: 0.1      # sampling period, 0.05 .. 1.0
"""
import os
import re
from dataclasses import dataclass

import yaml


DEFAULT_STATUS_FILE = '/run/cue/status.json'
DEFAULT_CONFIG = '/etc/cue/display.yaml'
class ConfigError(Exception):
    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__('; '.join(problems))


_USB_ID = re.compile(r'(0x)?[0-9a-fA-F]{1,4}')


def usb_id_value(v) -> int | None:
    """A quoted hexadecimal USB id (optional 0x, 1-4 digits), or None. Unquoted YAML would turn 0451 into octal."""
    if not isinstance(v, str) or not _USB_ID.fullmatch(v.strip()):
        return None
    return int(v.strip(), 16)


_KEYS = {'vendor_id', 'product_id', 'serial', 'usb_port', 'status_file', 'interval_seconds'}
_PORT = re.compile(r'[0-9]{1,3}-[0-9]{1,3}(\.[0-9]{1,3}){0,6}')
# The same physical port in every boot: the PCI function of the controller and the port chain (systemd's ID_PATH, copy it
# from `udevadm info -q property -p /sys/bus/usb/devices/<bus-port>`). The kernel's bus number is not stable.
_STABLE_PORT = re.compile(r'pci-([0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7])-usb-0:([0-9]{1,3}(?:\.[0-9]{1,3}){0,6})')
_PLACEHOLDER = {'xxxx', 'yyyy'}


@dataclass(frozen=True)
class DisplayConfig:
    vendor_id: int
    product_id: int
    serial: str | None = None
    usb_port: str = ''
    status_file: str = DEFAULT_STATUS_FILE
    interval: float = 0.1

    @property
    def stable_port(self) -> tuple[str, str] | None:
        """(PCI function, port chain) when usb_port is in the stable form, else None (the bus-numbered form)."""
        found = _STABLE_PORT.fullmatch(self.usb_port)
        return (found.group(1), found.group(2)) if found else None

    def matches_port(self, device) -> bool:
        """Is this device at the configured physical port? The stable form compares the PCI-based name and fails closed when
        the device has none; the bus-numbered form compares the kernel's bus-port name, which can change between boots."""
        if self.stable_port is not None:
            return getattr(device, 'stable_path', None) == self.usb_port
        return device.port_path == self.usb_port

    def describe(self) -> str:
        return f'{self.vendor_id:04x}:{self.product_id:04x}' + (f' serial {self.serial}' if self.serial else '') \
            + f' port {self.usb_port}'


def load(path: str) -> DisplayConfig:
    try:
        with open(path, encoding='utf-8') as f:
            data = yaml.safe_load(f)
    except OSError as e:
        raise ConfigError([f'cannot read display configuration {path}: {e.strerror or e}'])
    except yaml.YAMLError as e:
        raise ConfigError([f'invalid YAML in {path}: {e}'])
    return parse(data)


def parse(data) -> DisplayConfig:
    problems: list[str] = []
    sec = data.get('display') if isinstance(data, dict) else None
    if not isinstance(sec, dict):
        raise ConfigError(['the display configuration needs a "display" mapping'])
    for k in sec:
        if k not in _KEYS:
            problems.append(f'unknown property "display.{k}"')
    ids = []
    for key in ('vendor_id', 'product_id'):
        raw = sec.get(key)
        n = None if (isinstance(raw, str) and raw.strip().lower() in _PLACEHOLDER) else usb_id_value(raw)
        if n is None:
            problems.append(f'"display.{key}" is required: a quoted hexadecimal USB id such as "04b3" (see lsusb); '
                            'the display is never chosen as "the first device"')
        ids.append(n)
    serial = sec.get('serial')
    if serial is not None and not (isinstance(serial, str) and 0 < len(serial) <= 128 and serial.isprintable()):
        problems.append('"display.serial" must be a non-empty printable string')
    port = sec.get('usb_port')
    if not (isinstance(port, str) and (_PORT.fullmatch(port) or _STABLE_PORT.fullmatch(port))):
        problems.append('"display.usb_port" is required: the physical port reserved for the display, either stable across boots, '
                        'like "pci-0000:00:1a.0-usb-0:1.1" (recommended; the installed `cue-display --list` prints it), or the '
                        'kernel\'s bus-port name like "1-4.2" (see lsusb -t), whose bus number can change between boots. '
                        'It is the local pairing boundary; no other port is ever used')
    status_file = sec.get('status_file', DEFAULT_STATUS_FILE)
    if not (isinstance(status_file, str) and os.path.isabs(status_file)):
        problems.append('"display.status_file" must be an absolute path')
    interval = sec.get('interval_seconds', 0.1)
    if isinstance(interval, bool) or not isinstance(interval, (int, float)) or not 0.05 <= interval <= 1.0:
        problems.append('"display.interval_seconds" must be a number from 0.05 to 1.0')
        interval = 0.1
    if problems:
        raise ConfigError(problems)
    return DisplayConfig(ids[0], ids[1], serial, port, status_file, float(interval))
