"""Structural identity of a song under a backup profile (F02, ADR 0031).

Audio digests say which BYTES a backup holds; they say nothing about the cue structure, labels, layer selections, bus and
extent settings, earlier revisions or the editable draft that give those bytes their meaning. Two different structures can
share identical audio. A backup receipt therefore binds the fingerprint of exactly what its archive carries, and removal
eligibility is judged by comparing it with the song as it is NOW.

Pure functions of an immutable `Library`; no I/O. The encoding is generic over the domain dataclasses (every field of every
cue and layer is included, so a field added later is covered automatically) and refers to audio by CONTENT digest, never by
a local asset identity, so the fingerprint is comparable across an export and a restore."""
import dataclasses
import hashlib
import json
from enum import Enum


def _canon(obj, digests):
    if isinstance(obj, Enum):
        return obj.value
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        out = {}
        for f in dataclasses.fields(obj):
            v = getattr(obj, f.name)
            if f.name == 'asset_id' and v in digests:
                out['content'] = digests[v]
            else:
                out[f.name] = _canon(v, digests)
        return out
    if isinstance(obj, (tuple, list)):
        return [_canon(x, digests) for x in obj]
    return obj


def _hash(doc) -> str:
    return hashlib.sha256(json.dumps(doc, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def song_fingerprints(lib, song_id: str) -> tuple:
    """(playback, editable) for one song of `lib`.

    * playback: the song's identity, label and its LATEST published revision (what a performance export reconstructs).
    * editable: additionally every earlier revision and the draft (what a full-project export reconstructs).

    `editable` is always computed; `has_editable_material` says whether it differs in substance from `playback`."""
    s = lib.song(song_id)
    digests = {a.asset_id: a.digest.value for a in lib.assets}
    latest = s.revisions[-1] if s.revisions else None
    play = _hash({'song': s.song_id, 'label': s.label, 'revision': _canon(latest, digests)})
    full = _hash({'song': s.song_id, 'label': s.label, 'revisions': _canon(s.revisions, digests),
                  'draft': _canon(s.draft, digests)})
    return play, full


def has_editable_material(lib, song_id: str) -> bool:
    """True when the song holds anything a performance export does not carry: a draft or earlier revisions."""
    s = lib.song(song_id)
    return s.draft is not None or len(s.revisions) > 1


def export_identity(scope, setlist_id, build, gains, required, reserved, library):
    """R05: the identity of the APPROVED PERFORMANCE an export carries, as one sha256 over canonical JSON: scope, setlist,
    the published build's identity, policy and exact ordered revisions, the pinned gains (by content digest, never local
    asset id), the required capabilities and the reserved metadata. None for an export that is not of a published build.
    Computed identically from the source an export is made from and from the manifest an archive carries, so a replacement
    archive with the same audio and structure but different approved semantics can never be taken for the original."""
    if build is None:
        return None
    by_id = {a.asset_id: a.digest.value for a in library.assets}
    doc = {'scope': scope, 'setlist': setlist_id,
           'build': [build.build_id, build.setlist_id, build.library_generation, dict(build.policy),
                     [list(e) for e in build.entries]],
           'gains': {by_id.get(a, a): dict(g) for a, g in sorted((gains or {}).items())},
           'required': sorted(required or ()), 'reserved': dict(reserved or {})}
    return hashlib.sha256(json.dumps(doc, sort_keys=True, separators=(',', ':'), default=str).encode()).hexdigest()
