"""Discover, order and validate a candidate setlist from the configured source."""
import logging
from dataclasses import dataclass

from . import logs
from .config import Config
from .setlist import Discovery, discover
from .validate import Validator, validate_discovery


@dataclass(frozen=True)
class LoadResult:
    discovery: Discovery | None  # activatable (validated, non-empty) setlist, else None
    empty: bool
    problems: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


def load_candidate(cfg: Config, validator: Validator) -> LoadResult:
    """Never starts playback and never writes to the source directory."""
    try:
        d = discover(cfg.source_directory, cfg.supported_formats)
    except OSError as e:
        msg = f'cannot read source directory {cfg.source_directory}: {e.strerror or e}'
        logs.event(logging.ERROR, 'setlist_discovery_failed', source=cfg.source_directory, reason=msg)
        return LoadResult(None, False, (msg,))
    logs.event(logging.INFO, 'setlist_discovered', source=d.source, cues=len(d.cues), ignored=len(d.ignored))
    for i in d.ignored:
        logs.event(logging.DEBUG, 'file_ignored', detail=i)
    for w in d.warnings:
        logs.event(logging.WARNING, 'setlist_warning', detail=w)
    if not d.cues:
        logs.event(logging.WARNING, 'setlist_empty', source=d.source)
        return LoadResult(None, True, (), d.warnings)
    valid, results = validate_discovery(d, validator)
    if valid is None:
        problems = tuple(f'{r.filename}: {r.problem}' for r in results if not r.ok)
        for p in problems:
            logs.event(logging.ERROR, 'audio_invalid', detail=p)
        return LoadResult(None, False, problems, d.warnings)
    logs.event(logging.INFO, 'setlist_validated', cues=len(valid.cues),
               order=[c.filename for c in valid.cues])
    return LoadResult(valid, False, (), d.warnings)
