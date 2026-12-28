"""Generic, portable, filesystem-safe archive names (V4.3): `CUE_2026-12-27_v004_a83f2c`.

Uniqueness comes from random bits and an existence check, never from the clock; the date is informational and is
replaced by `undated` when the clock is absent or implausible. An existing name is never reused or overwritten."""
import datetime
import re
import secrets

APP = 'CUE'
_APP = re.compile(r'[A-Z][A-Z0-9]{0,15}')
MIN_YEAR, MAX_YEAR = 2024, 2100
MAX_ATTEMPTS = 64


class NameExhausted(Exception):
    """No unused name could be produced; nothing was created."""


def plausible_date(d) -> str | None:
    """'YYYY-MM-DD' for a date a trustworthy clock could have produced, else None (unknown is never guessed)."""
    if isinstance(d, str):
        try:
            d = datetime.date.fromisoformat(d)
        except ValueError:
            return None
    if isinstance(d, datetime.datetime):
        d = d.date()
    if not isinstance(d, datetime.date) or not MIN_YEAR <= d.year <= MAX_YEAR:
        return None
    return d.isoformat()


def archive_name(app: str = APP, date=None, revision: int | None = None, unique: str | None = None, exists=None) -> str:
    """Build a name. `unique` (lowercase hex) is for tests; otherwise random. `exists(name)->bool` is the caller's
    collision predicate: a taken name is never returned (a longer suffix is tried, then NameExhausted)."""
    if not isinstance(app, str) or not _APP.fullmatch(app):
        raise ValueError('the application identity must be 1 to 16 upper-case letters or digits')
    if revision is not None and (type(revision) is not int or not 0 <= revision <= 999999):
        raise ValueError('the revision must be a small natural number')
    if unique is not None and not re.fullmatch(r'[0-9a-f]{4,32}', unique):
        raise ValueError('the unique part must be 4 to 32 lowercase hexadecimal characters')
    day = plausible_date(date) or 'undated'
    rev = '' if revision is None else f'_v{revision:03d}'
    taken = exists or (lambda n: False)
    for attempt in range(MAX_ATTEMPTS):
        u = unique if unique is not None and attempt == 0 else secrets.token_hex(3 if attempt < 32 else 6)
        name = f'{app}_{day}{rev}_{u}'
        if not taken(name) and not taken(name + '.partial'):
            return name
    raise NameExhausted('every candidate name is already in use')
