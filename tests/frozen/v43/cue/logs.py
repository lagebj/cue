"""Structured logging helpers (logfmt or JSON lines on stderr; journald-friendly)."""
import json
import logging
import sys


class _Formatter(logging.Formatter):
    def __init__(self, fmt: str):
        super().__init__()
        self.fmt = fmt

    def format(self, record: logging.LogRecord) -> str:
        fields = getattr(record, 'fields', {})
        if self.fmt == 'json':
            return json.dumps({'ts': self.formatTime(record), 'level': record.levelname,
                               'event': record.getMessage(), **fields}, default=str)
        parts = ' '.join(f'{k}={json.dumps(v, default=str) if isinstance(v, str) else v}'
                         for k, v in fields.items())
        return f'{self.formatTime(record)} {record.levelname} {record.getMessage()} {parts}'.rstrip()


def setup(level: str = 'INFO', fmt: str = 'text', stream=None) -> None:
    h = logging.StreamHandler(stream or sys.stderr)
    h.setFormatter(_Formatter(fmt))
    root = logging.getLogger('cue')
    root.handlers[:] = [h]
    root.setLevel(level)
    root.propagate = False


def event(level: int, name: str, **fields) -> None:
    logging.getLogger('cue').log(level, name, extra={'fields': fields})
