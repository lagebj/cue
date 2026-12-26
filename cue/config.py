"""YAML configuration: safe parsing and explicit validation. Unknown keys are errors."""
import os
import re
from dataclasses import dataclass
from typing import NamedTuple

import yaml

from .normalization import NormalizationPolicy
from .setlist import SUPPORTED_FORMATS


class ConfigError(Exception):
    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__('; '.join(problems))


@dataclass(frozen=True)
class AudioConfig:
    backend: str  # 'null_sink' or 'alsa'
    device: str | None = None
    sample_rate: int | None = None
    channels: int | None = None
    selection: str = 'explicit'  # 'explicit' (audio.device) | 'auto_usb' (the sole eligible USB interface)


SOURCE_MODES = ('directory', 'simulated_usb', 'usb')
USB_FILESYSTEMS = ('vfat', 'exfat', 'ntfs')
VERIFY_MODES = ('sizes', 'checksums')
# Directories that must never be adopted as a cache root, however configured.
_FORBIDDEN_CACHE = ('/', '/bin', '/boot', '/dev', '/etc', '/home', '/lib', '/opt', '/proc', '/root', '/run',
                    '/sbin', '/srv', '/sys', '/tmp', '/usr', '/var', '/var/lib', '/var/tmp', '/media', '/mnt')


@dataclass(frozen=True)
class CacheConfig:
    directory: str
    max_total_bytes: int = 21474836480      # 20 GiB ceiling, not an allocation
    max_setlist_bytes: int = 8589934592     # 8 GiB
    min_free_bytes: int = 16106127360       # 15 GiB left free on the filesystem
    retain_previous: int = 1                # 0 or 1; history is never unbounded
    verify_on_start: str = 'sizes'          # 'sizes' | 'checksums'


@dataclass(frozen=True)
class UsbConfig:
    filesystems: tuple[str, ...] = ('vfat', 'exfat')
    poll_interval: float = 2.0
    mount_timeout: float = 30.0
    import_timeout: float = 3600.0


# Commands a physical controller may issue. Administrative commands (reload, activate, quit) are
# deliberately absent and not configurable (ADR 0012).
HID_COMMANDS = ('go', 'stop', 'next', 'previous', 'reset')
NAVIGATION = ('next', 'previous', 'reset')   # the only commands a long-press gesture may involve
KEY_CODE_MAX = 0x2ff  # KEY_MAX of the Linux input subsystem


@dataclass(frozen=True)
class DeviceIdentity:
    vendor_id: int
    product_id: int
    name: str | None = None      # exact input device name (optional narrowing)
    serial: str | None = None    # exact "uniq" value, where the device reports one (optional narrowing)
    interface: int | None = None  # USB interface number (the "/inputN" end of phys): tells apart the several
                                  # event nodes of one composite keyboard; independent of the USB port

    def describe(self) -> str:
        text = f'{self.vendor_id:04x}:{self.product_id:04x}'
        if self.name:
            text += f' name="{self.name}"'
        if self.serial:
            text += ' serial=*'  # never echo a serial number into logs or status
        if self.interface is not None:
            text += f' interface={self.interface}'
        return text


class Mapping(NamedTuple):
    code: int                          # EV_KEY code
    command: str                       # issued on press (immediate) or, with a long mapping, on short release
    label: str                         # as written in the configuration
    long_command: str | None = None    # issued once when the button is held for long_press_seconds


@dataclass(frozen=True)
class ControllerConfig:
    enabled: bool
    device: DeviceIdentity | None = None
    mappings: tuple[Mapping, ...] = ()   # in configuration order
    exclusive: bool = True
    reconnect_interval: float = 1.0
    long_press: float = 1.5            # seconds; used only by mappings that define a long command


@dataclass(frozen=True)
class StatusConfig:
    """Operational status publication (docs/DISPLAY.md). `file` None: publication is off."""
    file: str | None = None
    interval: float = 0.25
    allow_non_volatile: bool = False   # development/test only: the file is rewritten ~4 times a second


def default_status_file(environ=os.environ) -> str | None:
    """Without a `status` section the file lives in the service runtime directory ($XDG_RUNTIME_DIR, which the
    appliance unit sets to /run/cue), so existing configurations need no change. No runtime directory: off."""
    d = environ.get('XDG_RUNTIME_DIR')
    return os.path.join(d, 'status.json') if d and os.path.isabs(d) else None


@dataclass(frozen=True)
class Config:
    source_directory: str | None
    supported_formats: tuple[str, ...]
    audio: AudioConfig
    start_timeout: float = 5.0
    stop_timeout: float = 3.0
    log_level: str = 'INFO'
    log_format: str = 'text'
    source_mode: str = 'directory'
    cache: CacheConfig | None = None
    usb: UsbConfig = UsbConfig()
    controller: ControllerConfig | None = None   # None: no controller section (terminal-only)
    status: StatusConfig = StatusConfig()
    normalization: NormalizationPolicy = NormalizationPolicy()   # disabled: unity gain (ADR 0003, ADR 0022)


def load(path: str) -> Config:
    try:
        with open(path, encoding='utf-8') as f:
            data = yaml.safe_load(f)
    except OSError as e:
        raise ConfigError([f'cannot read configuration {path}: {e.strerror or e}'])
    except yaml.YAMLError as e:
        raise ConfigError([f'invalid YAML in {path}: {e}'])
    return parse(data, base_dir=os.path.dirname(os.path.abspath(path)))


def _section(data: dict, name: str, allowed: set[str], problems: list[str], required: bool = False) -> dict:
    sec = data.get(name)
    if sec is None:
        if required:
            problems.append(f'missing required section "{name}"')
        return {}
    if not isinstance(sec, dict):
        problems.append(f'"{name}" must be a mapping')
        return {}
    for k in sec:
        if k not in allowed:
            problems.append(f'unknown property "{name}.{k}"')
    return sec


def _num(sec: dict, key: str, label: str, default, problems: list[str], integer=False, minimum=0):
    v = sec.get(key, default)
    ok = isinstance(v, int) if integer else isinstance(v, (int, float))
    if not ok or isinstance(v, bool) or v <= minimum:
        problems.append(f'"{label}" must be a positive {"integer" if integer else "number"}')
        return default
    return v


def parse(data, base_dir: str = '.') -> Config:
    problems: list[str] = []
    if not isinstance(data, dict):
        raise ConfigError(['configuration must be a YAML mapping'])
    for k in data:
        if k not in ('setlist', 'audio', 'playback', 'logging', 'cache', 'usb', 'controller', 'status',
                     'normalization'):
            problems.append(f'unknown top-level property "{k}"')
    sl = _section(data, 'setlist', {'source_mode', 'source_directory', 'supported_formats'}, problems, True)
    ca = _section(data, 'cache', {'directory', 'max_total_bytes', 'max_setlist_bytes', 'min_free_bytes',
                                  'retain_previous', 'verify_on_start'}, problems)
    us = _section(data, 'usb', {'filesystems', 'poll_interval_seconds', 'mount_timeout_seconds',
                                'import_timeout_seconds'}, problems)
    au = _section(data, 'audio', {'backend', 'selection', 'device', 'sample_rate', 'channels'}, problems, True)
    pb = _section(data, 'playback', {'start_timeout_seconds', 'stop_timeout_seconds'}, problems)
    lg = _section(data, 'logging', {'level', 'format'}, problems)

    nm = _section(data, 'normalization', {'enabled', 'target_lufs', 'true_peak_ceiling_dbtp', 'bypass'}, problems)
    stt = _section(data, 'status', {'enabled', 'file', 'interval_seconds', 'allow_non_volatile'}, problems)
    status = _status(stt, problems)

    mode = sl.get('source_mode', 'directory')
    if mode not in SOURCE_MODES:
        problems.append(f'"setlist.source_mode" must be one of {list(SOURCE_MODES)}')
        mode = 'directory'
    src = sl.get('source_directory')
    if mode == 'usb':
        if src is not None:
            problems.append('"setlist.source_directory" is not valid with source_mode "usb"')
        src = None
    elif not isinstance(src, str) or not src:
        problems.append('"setlist.source_directory" is required and must be a string')
        src = ''
    else:
        src = os.path.normpath(os.path.join(base_dir, os.path.expanduser(src)))
        if not os.path.isdir(src):
            problems.append(f'"setlist.source_directory" is not a directory: {src}')
    fmts = sl.get('supported_formats', list(SUPPORTED_FORMATS))
    if (not isinstance(fmts, list) or not fmts
            or not all(isinstance(f, str) and f.lower() in SUPPORTED_FORMATS for f in fmts)):
        problems.append(f'"setlist.supported_formats" must be a non-empty list from {list(SUPPORTED_FORMATS)}')
        fmts = []

    backend = au.get('backend')
    device = au.get('device')
    if backend not in ('null_sink', 'alsa'):
        problems.append('"audio.backend" is required and must be "null_sink" or "alsa"')
    selection = au.get('selection', 'explicit')
    if selection not in ('explicit', 'auto_usb'):
        problems.append('"audio.selection" must be "explicit" or "auto_usb"')
    elif backend == 'alsa' and selection == 'auto_usb':
        if device is not None:
            problems.append('"audio.device" must not be set with selection "auto_usb" '
                            '(the USB interface is discovered; use selection "explicit" to name a device)')
    elif backend == 'alsa':
        if not isinstance(device, str) or not device.strip():
            problems.append('"audio.device" must name an ALSA device explicitly when backend is "alsa" '
                            'and selection is "explicit" (there is no default or fallback device)')
    elif device is not None:
        problems.append('"audio.device" is only valid with backend "alsa"')
    elif selection == 'auto_usb':
        problems.append('"audio.selection" "auto_usb" requires backend "alsa"')
    rate = au.get('sample_rate')
    chans = au.get('channels')
    if rate is not None:
        rate = _num(au, 'sample_rate', 'audio.sample_rate', None, problems, integer=True)
    if chans is not None:
        chans = _num(au, 'channels', 'audio.channels', None, problems, integer=True)

    start_t = _num(pb, 'start_timeout_seconds', 'playback.start_timeout_seconds', 5.0, problems)
    stop_t = _num(pb, 'stop_timeout_seconds', 'playback.stop_timeout_seconds', 3.0, problems)
    level = lg.get('level', 'INFO')
    if level not in ('DEBUG', 'INFO', 'WARNING', 'ERROR'):
        problems.append('"logging.level" must be DEBUG, INFO, WARNING or ERROR')
    fmt = lg.get('format', 'text')
    if fmt not in ('text', 'json'):
        problems.append('"logging.format" must be "text" or "json"')
    cache = _cache(ca, mode, src, base_dir, problems)
    usb = _usb(us, mode, problems)
    controller = _controller(data.get('controller'), problems)
    norm = _normalization(nm, mode, problems)
    if problems:
        raise ConfigError(problems)
    return Config(src, tuple(f.lower() for f in fmts),
                  AudioConfig(backend, device.strip() if isinstance(device, str) and device.strip() else None, rate, chans,
                              selection if selection in ('explicit', 'auto_usb') else 'explicit'),
                  float(start_t), float(stop_t), level, fmt, mode, cache, usb, controller, status, norm)


def _normalization(sec: dict, mode: str, problems: list[str]) -> NormalizationPolicy:
    """Optional, attenuation-only loudness policy (ADR 0022). Absent or `enabled: false` means unity playback.
    Validation is the policy's own (finite numbers in range, plain filenames); values are never coerced."""
    d = NormalizationPolicy()
    enabled = sec.get('enabled', d.enabled)
    target = sec.get('target_lufs', d.target_lufs)
    ceiling = sec.get('true_peak_ceiling_dbtp', d.true_peak_ceiling_dbtp)
    bypass = sec.get('bypass', [])
    if not isinstance(bypass, list):
        problems.append('"normalization.bypass" must be a list of filenames')
        bypass = []
    policy = NormalizationPolicy(enabled, target, ceiling, tuple(bypass))
    found = policy.problems()
    problems.extend(found)
    if found:
        return d
    if enabled and mode == 'directory':
        problems.append('"normalization.enabled" requires source_mode "simulated_usb" or "usb": measurements and '
                        'gains belong to the cached setlist')
        return d
    return NormalizationPolicy(enabled, float(target), float(ceiling), tuple(bypass))


def _status(sec: dict, problems: list[str]) -> StatusConfig:
    enabled = sec.get('enabled', True)
    if not isinstance(enabled, bool):
        problems.append('"status.enabled" must be true or false')
    interval = sec.get('interval_seconds', 0.25)
    if not isinstance(interval, (int, float)) or isinstance(interval, bool) or not 0.1 <= interval <= 1.0:
        problems.append('"status.interval_seconds" must be between 0.1 and 1.0 '
                        '(consumers treat 2 s without a heartbeat as stale)')
        interval = 0.25
    allow = sec.get('allow_non_volatile', False)
    if not isinstance(allow, bool):
        problems.append('"status.allow_non_volatile" must be true or false (development and tests only)')
        allow = False
    path = sec.get('file')
    if path is not None and (not isinstance(path, str) or not os.path.isabs(path)):
        problems.append('"status.file" must be an absolute path (in volatile storage such as /run/cue)')
        path = None
    if enabled is not True:
        return StatusConfig(None, float(interval), allow)
    return StatusConfig(path or default_status_file(), float(interval), allow)


def _int(sec, key, default, problems, minimum=0):
    v = sec.get(key, default)
    if not isinstance(v, int) or isinstance(v, bool) or v < minimum:
        problems.append(f'"cache.{key}" must be an integer >= {minimum}')
        return default
    return v


def _cache(ca: dict, mode: str, src, base_dir: str, problems: list[str]):
    if mode == 'directory':
        if ca:
            problems.append('"cache" is only valid with source_mode "simulated_usb" or "usb"')
        return None
    d = ca.get('directory')
    if not isinstance(d, str) or not d:
        problems.append('"cache.directory" is required for source_mode "%s"' % mode)
        return None
    d = os.path.normpath(os.path.join(base_dir, os.path.expanduser(d)))
    if d in _FORBIDDEN_CACHE or len([p for p in d.split(os.sep) if p]) < 2:
        problems.append(f'"cache.directory" {d} is a system directory; use a dedicated directory such as '
                        '/var/lib/cue/setlists')
    if src and (d == src or d.startswith(src + os.sep) or src.startswith(d + os.sep)):
        problems.append('"cache.directory" and "setlist.source_directory" must not overlap')
    defaults = CacheConfig(d)
    total = _int(ca, 'max_total_bytes', defaults.max_total_bytes, problems, 1)
    one = _int(ca, 'max_setlist_bytes', defaults.max_setlist_bytes, problems, 1)
    free = _int(ca, 'min_free_bytes', defaults.min_free_bytes, problems, 0)
    keep = _int(ca, 'retain_previous', defaults.retain_previous, problems, 0)
    if keep > 1:
        problems.append('"cache.retain_previous" must be 0 or 1 (history is bounded)')
    if one * 2 > total:
        problems.append('"cache.max_total_bytes" must be at least twice "cache.max_setlist_bytes" so a '
                        'replacement can be staged beside the active setlist')
    verify = ca.get('verify_on_start', defaults.verify_on_start)
    if verify not in VERIFY_MODES:
        problems.append(f'"cache.verify_on_start" must be one of {list(VERIFY_MODES)}')
    return CacheConfig(d, total, one, free, keep, verify)


def _usb(us: dict, mode: str, problems: list[str]) -> UsbConfig:
    if us and mode == 'directory':
        problems.append('"usb" is only valid with source_mode "simulated_usb" or "usb"')
    fs = us.get('filesystems', list(UsbConfig().filesystems))
    if not isinstance(fs, list) or not fs or not all(isinstance(f, str) and f in USB_FILESYSTEMS for f in fs):
        problems.append(f'"usb.filesystems" must be a non-empty list from {list(USB_FILESYSTEMS)}')
        fs = []
    poll = _num(us, 'poll_interval_seconds', 'usb.poll_interval_seconds', 2.0, problems)
    mount = _num(us, 'mount_timeout_seconds', 'usb.mount_timeout_seconds', 30.0, problems)
    imp = _num(us, 'import_timeout_seconds', 'usb.import_timeout_seconds', 3600.0, problems)
    return UsbConfig(tuple(fs), float(poll), float(mount), float(imp))


_USB_ID = re.compile(r'(0x)?[0-9a-fA-F]{1,4}')


def usb_id_value(v) -> int | None:
    """The one reading of a configured USB id (quoted string, optional 0x, 1-4 hex digits), or None if invalid.
    Unquoted YAML would turn 1234 into decimal and 0451 into octal, so only strings are accepted."""
    if not isinstance(v, str) or not _USB_ID.fullmatch(v.strip()):
        return None
    return int(v.strip(), 16)


def _hex_id(dev: dict, key: str, problems: list[str]) -> int | None:
    n = usb_id_value(dev.get(key))
    if n is None:
        problems.append(f'"controller.device.{key}" is required: a quoted hexadecimal USB id such as "04b3" (see lsusb)')
    return n


def controller_permission(data) -> tuple[str, str, str, str]:
    """What the installer's udev rule should do for this (already YAML-decoded) configuration, using the same id
    reading as the application but without validating anything unrelated to controller permissions.
    -> (kind, vendor, product, problem); kind is 'grant' (vendor/product are normalised 4-digit lowercase hex),
    'none' (no controller section, controller disabled, or the documented XXXX/YYYY placeholders) or 'invalid'."""
    if not isinstance(data, dict):
        return 'invalid', '', '', 'configuration must be a YAML mapping'
    sec = data.get('controller')
    if sec is None:
        return 'none', '', '', ''
    if not isinstance(sec, dict):
        return 'invalid', '', '', '"controller" must be a mapping'
    enabled = sec.get('enabled')
    if not isinstance(enabled, bool):
        return 'invalid', '', '', '"controller.enabled" is required and must be true or false'
    if not enabled:
        return 'none', '', '', ''
    dev = sec.get('device')
    if not isinstance(dev, dict):
        return 'invalid', '', '', '"controller.device" is required when the controller is enabled'
    raw = [dev.get('vendor_id'), dev.get('product_id')]
    if all(isinstance(v, str) and v.strip().lower() == w for v, w in zip(raw, ('xxxx', 'yyyy'))):
        return 'none', '', '', ''     # documented placeholders: not configured yet
    problems: list[str] = []
    vid, pid = _hex_id(dev, 'vendor_id', problems), _hex_id(dev, 'product_id', problems)
    if problems:
        return 'invalid', '', '', '; '.join(problems)
    return 'grant', f'{vid:04x}', f'{pid:04x}', ''


def _cmd(v) -> str | None:
    return v.strip().lower() if isinstance(v, str) else None


def _key_code(key, problems: list[str]) -> int | None:
    if isinstance(key, int) and not isinstance(key, bool):
        if 1 <= key <= KEY_CODE_MAX:
            return key
        problems.append(f'"controller.mappings": key code {key} is outside 1..{KEY_CODE_MAX}')
        return None
    if isinstance(key, str) and re.fullmatch(r'(KEY|BTN)_[A-Z0-9_]+', key):
        try:
            from evdev import ecodes
        except ImportError:
            problems.append(f'"controller.mappings": cannot resolve {key}: python3-evdev is not installed '
                            '(use numeric codes or install it)')
            return None
        code = ecodes.ecodes.get(key)
        if isinstance(code, int) and 1 <= code <= KEY_CODE_MAX:
            return code
    problems.append(f'"controller.mappings": {key!r} is not a Linux key/button name (KEY_*, BTN_*) or code; '
                    'find the real codes with the diagnostic procedure (docs/CONTROLLER.md)')
    return None


def _controller(sec, problems: list[str]) -> ControllerConfig | None:
    if sec is None:
        return None
    if not isinstance(sec, dict):
        problems.append('"controller" must be a mapping')
        return None
    for k in sec:
        if k not in ('enabled', 'backend', 'device', 'mappings', 'exclusive', 'reconnect_interval_seconds',
                     'long_press_seconds'):
            problems.append(f'unknown property "controller.{k}"')
    enabled = sec.get('enabled')
    if not isinstance(enabled, bool):
        problems.append('"controller.enabled" is required and must be true or false')
        enabled = False
    if sec.get('backend', 'evdev') != 'evdev':
        problems.append('"controller.backend" must be "evdev"')
    exclusive = sec.get('exclusive', True)
    if not isinstance(exclusive, bool):
        problems.append('"controller.exclusive" must be true or false')
        exclusive = True
    interval = sec.get('reconnect_interval_seconds', 1.0)
    if (not isinstance(interval, (int, float)) or isinstance(interval, bool)
            or not 0.1 <= interval <= 30):
        problems.append('"controller.reconnect_interval_seconds" must be a number from 0.1 to 30')
        interval = 1.0
    long_press = sec.get('long_press_seconds', 1.5)
    if (not isinstance(long_press, (int, float)) or isinstance(long_press, bool)
            or not 0.3 <= long_press <= 10):
        problems.append('"controller.long_press_seconds" must be a number from 0.3 to 10')
        long_press = 1.5
    if not enabled:
        return ControllerConfig(False, exclusive=exclusive, reconnect_interval=float(interval))

    identity = None
    dev = sec.get('device')
    if not isinstance(dev, dict):
        problems.append('"controller.device" is required when the controller is enabled '
                        '(vendor_id and product_id; a controller is never selected by "first keyboard")')
    else:
        for k in dev:
            if k not in ('vendor_id', 'product_id', 'name', 'serial', 'interface'):
                problems.append(f'unknown property "controller.device.{k}"')
        vid, pid = _hex_id(dev, 'vendor_id', problems), _hex_id(dev, 'product_id', problems)
        extras = {}
        for k in ('name', 'serial'):
            v = dev.get(k)
            if v is not None and (not isinstance(v, str) or not v.strip()):
                problems.append(f'"controller.device.{k}" must be a non-empty string')
            elif v is not None:
                extras[k] = v
        iface = dev.get('interface')
        if iface is not None and (not isinstance(iface, int) or isinstance(iface, bool) or not 0 <= iface <= 255):
            problems.append('"controller.device.interface" must be a small non-negative integer')
            iface = None
        if vid is not None and pid is not None:
            identity = DeviceIdentity(vid, pid, extras.get('name'), extras.get('serial'), iface)

    maps = sec.get('mappings')
    resolved: list[Mapping] = []
    if not isinstance(maps, dict) or not maps:
        problems.append('"controller.mappings" is required: a mapping such as KEY_A: GO')
    else:
        seen: dict[int, str] = {}
        for key, cmd in maps.items():
            code = _key_code(key, problems)
            long_cmd = None
            if isinstance(cmd, dict):   # {short: PREVIOUS, long: RESET}: the long-press gesture
                if set(cmd) != {'short', 'long'}:
                    problems.append(f'"controller.mappings": {key}: a gesture mapping needs exactly "short" and "long"')
                    continue
                c, long_cmd = (_cmd(cmd['short']), _cmd(cmd['long']))
                if c not in NAVIGATION or long_cmd not in NAVIGATION or c == long_cmd:
                    problems.append(f'"controller.mappings": {key}: long-press gestures are only for different '
                                    f'{"/".join(x.upper() for x in NAVIGATION)} commands (never GO or STOP)')
                    continue
            else:
                c = _cmd(cmd)
            if c not in HID_COMMANDS:
                problems.append(f'"controller.mappings": {key}: {cmd!r} is not allowed; a controller may only '
                                f'issue {", ".join(x.upper() for x in HID_COMMANDS)}')
                continue
            if code is None:
                continue
            if code in seen:
                problems.append(f'"controller.mappings": {key} duplicates another entry for key code {code}')
                continue
            seen[code] = c
            resolved.append(Mapping(code, c, str(key), long_cmd))
    return ControllerConfig(True, identity, tuple(resolved), exclusive, float(interval), float(long_press))
