"""Configuration of the display adapter: its own file, never part of the Cue configuration (stdlib + PyYAML).

    display:
      vendor_id: "XXXX"          # required: the display device's USB ids as shown by lsusb (quoted hex)
      product_id: "YYYY"
      serial: "..."              # optional: required to tell apart two devices with the same ids
      usb_port: "1-4.2"          # optional: bus-port path (lsusb -t); pins the physical port
      status_file: /run/cue/status.json
      interval_seconds: 0.1      # sampling period, 0.05 .. 1.0
"""
import os
import re
from dataclasses import dataclass

import yaml

from ..config import ConfigError, usb_id_value

DEFAULT_STATUS_FILE = '/run/cue/status.json'
DEFAULT_CONFIG = '/etc/cue/display.yaml'
_KEYS = {'vendor_id', 'product_id', 'serial', 'usb_port', 'status_file', 'interval_seconds'}
_PORT = re.compile(r'[0-9]{1,3}-[0-9]{1,3}(\.[0-9]{1,3}){0,6}')
_PLACEHOLDER = {'xxxx', 'yyyy'}


@dataclass(frozen=True)
class DisplayConfig:
    vendor_id: int
    product_id: int
    serial: str | None = None
    usb_port: str | None = None
    status_file: str = DEFAULT_STATUS_FILE
    interval: float = 0.1

    def describe(self) -> str:
        return f'{self.vendor_id:04x}:{self.product_id:04x}' + (f' serial {self.serial}' if self.serial else '') \
            + (f' port {self.usb_port}' if self.usb_port else '')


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
    if port is not None and not (isinstance(port, str) and _PORT.fullmatch(port)):
        problems.append('"display.usb_port" must look like "1-4.2" (bus, then port numbers; see lsusb -t)')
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
