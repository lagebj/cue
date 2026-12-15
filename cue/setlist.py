"""Setlist discovery and ordering: the single authoritative implementation.

The source directory models the root of a USB setlist device. Discovery is
strictly non-recursive, read-only and independent of locale, timestamps,
embedded metadata and filesystem enumeration order.
"""
import os
import re
from dataclasses import dataclass, field

SUPPORTED_FORMATS = ('wav', 'flac', 'mp3')
_PREFIX = re.compile(r'^([0-9]+)_')


@dataclass(frozen=True)
class Cue:
    filename: str
    path: str
    number: int | None  # numeric filename prefix; ordering only, not the cue index
    duration: float | None = None


@dataclass(frozen=True)
class Discovery:
    source: str
    cues: tuple[Cue, ...]
    warnings: tuple[str, ...] = ()
    ignored: tuple[str, ...] = ()


def numeric_prefix(filename: str) -> int | None:
    m = _PREFIX.match(filename)
    return int(m.group(1)) if m else None


def sort_key(filename: str) -> tuple:
    n = numeric_prefix(filename)
    if n is not None:
        return (0, n, filename.casefold(), filename)
    return (1, 0, filename.casefold(), filename)


def discover(source: str, formats: tuple[str, ...] = SUPPORTED_FORMATS) -> Discovery:
    """Return the ordered cues found directly in `source`.

    Raises OSError if the directory cannot be read. Never modifies `source`.
    """
    exts = tuple('.' + f.lower() for f in formats)
    found: list[str] = []
    ignored: list[str] = []
    with os.scandir(source) as it:
        for entry in it:
            name = entry.name
            if name.startswith('.'):
                reason = 'hidden'
            elif entry.is_symlink():
                reason = 'symbolic link'
            elif not entry.is_file(follow_symlinks=False):
                reason = 'not a regular file'
            elif not name.lower().endswith(exts):
                reason = 'unsupported type'
            else:
                found.append(name)
                continue
            ignored.append(f'{name}: {reason}')
    found.sort(key=sort_key)
    ignored.sort()
    root = os.path.abspath(source)
    cues = tuple(Cue(n, os.path.join(root, n), numeric_prefix(n)) for n in found)
    by_number: dict[int, list[str]] = {}
    for c in cues:
        if c.number is not None:
            by_number.setdefault(c.number, []).append(c.filename)
    warnings = tuple(
        f'duplicate numeric prefix {n}: {", ".join(names)}'
        for n, names in sorted(by_number.items()) if len(names) > 1
    )
    return Discovery(root, cues, warnings, tuple(ignored))
