"""Playback capabilities a retained performance needs, and the bounded reserved metadata that travels with it (F03, ADR 0036,
ADR 0037). Pure; shared by the durable store, the archive format and the readiness decision so they cannot disagree.

* `required` capabilities are what PLAYBACK needs beyond a legacy cue. They are derived from the content, and a build or an
  archive may state more (a capability a future release introduced). A required capability this release cannot provide is
  never discarded and never treated as supported: readiness refuses the build and says why.
* `reserved` metadata is small opaque JSON this release does not interpret. It is preserved byte-for-meaning through export,
  restore, storage, restart and a later export; it is never interpreted, repaired or dropped."""
import re

from .model import Extent, Termination

# What this release can PLAY. A required capability outside it is reported, never ignored (spec 11.6, V4.3).
PLAYBACK_CAPABILITIES = frozenset(('legacy_cue',))
# Derived from a published build's real timing dependency (ADR 0043 7, V4T T3). It is deliberately NOT a playback capability: this release
# implements and qualifies no adaptive playback, so a build that pins timing is structurally valid, verified and retained but never ready.
ADAPTIVE_TIMING = 'adaptive_timing'
NAME = re.compile(r'[a-z][a-z0-9_]{0,47}')
MAX_REQUIRED = 32
MAX_RESERVED_BYTES = 64 << 10


def required_for_revisions(revisions) -> tuple:
    """What playback of these published revisions needs: a composite, multi-bus or indefinite cue needs the capability that
    plays it. Derived from content, never asserted by a writer alone."""
    need = set()
    for r in revisions:
        for c in r.cues:
            if c.termination is not Termination.LEGACY:
                need.add('composite_scheduling')
            for l in c.layers:
                if l.bus != 'A':
                    need.add('bus_routing')
                if l.extent is Extent.INDEFINITE:
                    need.add('sustained_layers')
    return tuple(sorted(need or {'legacy_cue'}))


def required_for_pins(pins) -> tuple:
    """What a published build's timing dependency adds: `adaptive_timing` for any pin, nothing otherwise (never asserted by a writer alone)."""
    return (ADAPTIVE_TIMING,) if pins else ()


def provenance(required, pins, stated) -> tuple:
    """What a published build contributes to the capability PROVENANCE of its songs (what every later publication of any of them inherits).
    A requirement the build states or inherits is provenance. A requirement that exists ONLY because of this build's own timing pins is a
    property of this build's dependency and is not: it is not carried to timing-independent publications of the same songs. `stated` is the
    persisted set of explicitly stated or inherited names (format 2); a build without pins has no derived-only requirement."""
    return tuple(c for c in required if not (pins and c == ADAPTIVE_TIMING and c not in stated))


def required_for_library(library) -> tuple:
    return required_for_revisions(r for s in library.songs for r in s.revisions)


def unsupported(required) -> tuple:
    return tuple(c for c in required if c not in PLAYBACK_CAPABILITIES)


def small_json(v, budget: int = MAX_RESERVED_BYTES, depth: int = 0) -> int:
    """Bounded generic JSON (depth <= 4, finite numbers, short strings). Returns the size consumed; ValueError otherwise."""
    if depth > 4:
        raise ValueError('nested too deeply')
    if v is None or isinstance(v, bool):
        return 1
    if isinstance(v, int):
        return 8
    if isinstance(v, float):
        if v != v or v in (float('inf'), float('-inf')):
            raise ValueError('non-finite number')
        return 8
    if isinstance(v, str):
        if len(v) > 512:
            raise ValueError('text too long')
        return len(v) + 2
    n = 2
    if isinstance(v, list):
        if len(v) > 256:
            raise ValueError('list too long')
        for x in v:
            n += small_json(x, budget, depth + 1) + 1
    elif isinstance(v, dict):
        if len(v) > 64:
            raise ValueError('mapping too large')
        for k, x in v.items():
            if not isinstance(k, str) or len(k) > 64:
                raise ValueError('invalid key')
            n += len(k) + 3 + small_json(x, budget, depth + 1)
    else:
        raise ValueError('unsupported value')
    if n > budget:
        raise ValueError('too large')
    return n


def valid_names(names, minimum: int = 1) -> bool:
    """A persisted list of capability names, validated in a SAFE order on untrusted input (never sorting, hashing or matching an element
    before it is known to be a string): container, length, element types, vocabulary, canonical order, uniqueness."""
    if not isinstance(names, (list, tuple)) or not minimum <= len(names) <= MAX_REQUIRED:
        return False
    if not all(type(c) is str for c in names) or not all(NAME.fullmatch(c) for c in names):
        return False
    return all(a < b for a, b in zip(names, names[1:]))          # strictly increasing: sorted and unique at once


def valid_capabilities(required, reserved) -> bool:
    """The persisted/exported form: sorted unique names, a mapping of reserved name -> small JSON."""
    if not valid_names(required, 1):
        return False
    if not isinstance(reserved, dict) or not all(isinstance(k, str) and NAME.fullmatch(k) for k in reserved):
        return False
    try:
        small_json(reserved)
    except (ValueError, RecursionError):
        return False
    return True
