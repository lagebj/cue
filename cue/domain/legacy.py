"""Legacy USB compatibility adapter (ADR 0017): the existing discovery result as V2 domain concepts.

Each cue found by `cue.setlist.discover` becomes one song with one cue with one layer on logical Bus A over
one asset, in exactly the order discovery returned. This module never sorts, filters or re-reads
the directory; it only reads file bytes through the caller-supplied `digest_of`. It runs nowhere in
the deployed appliance.

Identifiers are a provisional fixture scheme (ADR 0017 leaves the scheme undecided): derived from the content
digest plus the 1-based occurrence among identical files in discovery order, so they do not depend on file
names or positions of unique content.
"""
from dataclasses import dataclass

from .model import Asset, Cue, Extent, Layer, Library, Setlist, Termination

LEGACY_SETLIST_ID = 'legacy-usb'
LEGACY_BUS = 'A'


@dataclass(frozen=True)
class LegacyAdaptation:
    library: Library
    setlist_id: str


def legacy_library(discovery, digest_of, setlist_id: str = LEGACY_SETLIST_ID) -> LegacyAdaptation:
    """`digest_of(cue)` returns the cue file's ContentDigest; any exception aborts the whole adaptation."""
    lib = Library()
    occurrence: dict[str, int] = {}
    song_ids: list[str] = []
    for c in discovery.cues:
        digest = digest_of(c)
        n = occurrence[digest.value] = occurrence.get(digest.value, 0) + 1
        key = f'{digest.value}:{n}'
        asset_id = f'legacy-asset:{digest.value}'
        lib = lib.with_asset(Asset(asset_id, c.filename, digest))      # an identical re-registration is a no-op
        cue = Cue(f'legacy-cue:{key}', c.filename, Termination.LEGACY,
                  (Layer(f'legacy-layer:{key}', asset_id, LEGACY_BUS, Extent.FINITE),))
        sid = f'legacy-song:{key}'
        lib = lib.create_draft(sid, c.filename, (cue,)).publish_draft(sid, 'r1')
        song_ids.append(sid)
    lib = lib.with_setlist(Setlist(setlist_id, 'USB setlist', tuple(song_ids)))
    return LegacyAdaptation(lib, setlist_id)


def ordered_playable(library: Library, setlist_id: str) -> tuple[tuple[str, str], ...]:
    """(cue label, asset id) for every cue the setlist plays, in order: the comparable form used by equivalence tests."""
    build = library.resolve(setlist_id, 'view')
    return tuple((c.label, c.layers[0].asset_id) for e in build.entries for c in e.revision.cues)
