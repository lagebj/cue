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


def export_identity(profile, export_id, scope, setlist_id, songs, library, build, gains, required, reserved):
    """The canonical RECONSTRUCTION identity of an export (R05, N04), one sha256 over canonical JSON, defined for EVERY profile
    and scope (a missing published build contributes `null`, never an absent identity): the export id, profile, scope, the
    exported songs in export order with their exact revisions and dependency closure, the exported part of the library (the
    songs, every referenced asset with all its metadata under its own local identity, so two logical assets that share a
    content digest but differ in role or label are distinct, and the setlist's identity, label and ORDER), the published build
    (identity, policy, ordered exact revisions), the pinned gains per asset, the required capabilities and the reserved
    metadata. Computed identically from the source an export is made from and from the verified manifest an archive carries."""
    ids = [s.song_id for s in songs]
    keep = set(ids)
    lib_songs = sorted((x for x in library.songs if x.song_id in keep), key=lambda x: x.song_id)
    used = {l.asset_id for x in lib_songs for r in x.revisions for c in r.cues for l in c.layers}
    used |= {l.asset_id for x in lib_songs if x.draft for c in x.draft.cues for l in c.layers}
    assets = sorted((a for a in library.assets if a.asset_id in used), key=lambda a: a.asset_id)
    sl = [x for x in library.setlists if x.setlist_id == setlist_id] if setlist_id else []
    doc = {'profile': profile, 'export': export_id, 'scope': scope, 'setlist_id': setlist_id,
           'order': _canon(list(songs), {}),
           'library': {'songs': _canon(lib_songs, {}), 'assets': _canon(assets, {}), 'setlist': _canon(sl, {})},
           'build': None if build is None else [build.build_id, build.setlist_id, build.library_generation,
                                                dict(build.policy), [list(e) for e in build.entries]],
           'gains': {str(a): dict(g) for a, g in sorted((gains or {}).items())},
           'required': sorted(required or ()), 'reserved': _canon(dict(reserved or {}), {})}
    return _hash(doc)
