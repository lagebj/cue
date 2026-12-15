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


@dataclass(frozen=True)
class Config:
    source_directory: str
    supported_formats: tuple[str, ...]
    audio: AudioConfig
    start_timeout: float = 5.0
    stop_timeout: float = 3.0
    log_level: str = 'INFO'
    log_format: str = 'text'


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
        if k not in ('setlist', 'audio', 'playback', 'logging'):
            problems.append(f'unknown top-level property "{k}"')
    sl = _section(data, 'setlist', {'source_directory', 'supported_formats'}, problems, True)
    au = _section(data, 'audio', {'backend', 'device', 'sample_rate', 'channels'}, problems, True)
    pb = _section(data, 'playback', {'start_timeout_seconds', 'stop_timeout_seconds'}, problems)
    lg = _section(data, 'logging', {'level', 'format'}, problems)

    src = sl.get('source_directory')
    if not isinstance(src, str) or not src:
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
    if problems:
        raise ConfigError(problems)
    return Config(src, tuple(f.lower() for f in fmts),
                  AudioConfig(backend, device.strip() if device else None, rate, chans),
                  float(start_t), float(stop_t), level, fmt)
