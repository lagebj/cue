"""YAML configuration: safe parsing and explicit validation. Unknown keys are errors."""
import os
from dataclasses import dataclass

import yaml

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
        if k not in ('setlist', 'audio', 'playback', 'logging', 'cache', 'usb'):
            problems.append(f'unknown top-level property "{k}"')
    sl = _section(data, 'setlist', {'source_mode', 'source_directory', 'supported_formats'}, problems, True)
    ca = _section(data, 'cache', {'directory', 'max_total_bytes', 'max_setlist_bytes', 'min_free_bytes',
                                  'retain_previous', 'verify_on_start'}, problems)
    us = _section(data, 'usb', {'filesystems', 'poll_interval_seconds', 'mount_timeout_seconds',
                                'import_timeout_seconds'}, problems)
    au = _section(data, 'audio', {'backend', 'device', 'sample_rate', 'channels'}, problems, True)
    pb = _section(data, 'playback', {'start_timeout_seconds', 'stop_timeout_seconds'}, problems)
    lg = _section(data, 'logging', {'level', 'format'}, problems)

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
    elif backend == 'alsa':
        if not isinstance(device, str) or not device.strip():
            problems.append('"audio.device" must name an ALSA device explicitly when backend is "alsa" '
                            '(there is no default or fallback device)')
    elif device is not None:
        problems.append('"audio.device" is only valid with backend "alsa"')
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
    if problems:
        raise ConfigError(problems)
    return Config(src, tuple(f.lower() for f in fmts),
                  AudioConfig(backend, device.strip() if device else None, rate, chans),
                  float(start_t), float(stop_t), level, fmt, mode, cache, usb)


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
