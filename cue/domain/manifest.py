"""Minimal versioned LOGICAL manifest: an in-memory schema (plain dict/list/str/int/None) and its validator.

No storage format is chosen here (ADR 0017: serialisation, identifier scheme and digest algorithm are
undecided); a dict is only the test-fixture representation. It carries no paths, device identifiers,
transport or audio-backend names. Loading builds new immutable objects and either returns all of them or
raises ManifestError listing every violation; nothing existing is mutated and the input is never modified.
"""
from dataclasses import dataclass

from .model import (Asset, Build, BuildEntry, ContentDigest, Cue, Draft, Extent, Layer, Library, Setlist, Song,
                    SongRevision, Termination, Violation, closure_asset_ids, id_violations, validate_build)

SCHEMA_VERSION = 1


class ManifestError(ValueError):
    def __init__(self, violations):
        self.violations = tuple(violations)
        super().__init__('; '.join(f'{v.code} at {v.path}: {v.message}' for v in self.violations))


@dataclass(frozen=True)
class LoadedManifest:
    library: Library
    builds: tuple[Build, ...]


_KEYS = {
    'root': {'schema_version', 'assets', 'songs', 'setlists', 'builds'},
    'asset': {'id', 'label', 'digest'},
    'digest': {'algorithm', 'value'},
    'song': {'id', 'label', 'published', 'draft'},
    'revision': {'revision', 'cues'},
    'draft': {'base_revision', 'cues'},
    'cue': {'id', 'label', 'position', 'termination', 'layers'},
    'layer': {'id', 'asset', 'bus', 'extent'},
    'setlist': {'id', 'label', 'songs'},
    'setlist_entry': {'song', 'position'},
    'build': {'id', 'setlist', 'entries'},
    'build_entry': {'song', 'revision', 'position'},
}


@dataclass(frozen=True)
class Malformed:
    """Immutable stand-in for a field value of the wrong shape (list, mapping, ...). The loader never keeps a
    reference to caller-controlled mutable data; the model rejects this value wherever a scalar is required."""
    kind: str


def _scalar(v):
    return v if v is None or isinstance(v, (str, int, float, bool)) else Malformed(type(v).__name__)


class _Reader:
    """Structural reading only: shapes, unknown keys, schema and explicit positions. Field-level meaning
    (identities, labels, digests, references, termination) is judged once, by the domain model."""

    def __init__(self):
        self.v: list[Violation] = []

    def add(self, code, path, msg):
        self.v.append(Violation(code, path, msg))

    def mapping(self, node, path, kind) -> dict:
        if not isinstance(node, dict):
            self.add('MALFORMED', path, 'expected a mapping')
            return {}
        for k in node:
            if k not in _KEYS[kind]:
                self.add('MALFORMED', f'{path}.{k}', 'unknown key')
        return node

    def seq(self, node, path) -> list:
        if node is None:
            return []
        if not isinstance(node, list):
            self.add('MALFORMED', path, 'expected a list')
            return []
        return node

    def ordered(self, items: list, path: str) -> list:
        """Return items sorted by their explicit 1..n `position`; report anything ambiguous."""
        positions = [i.get('position') if isinstance(i, dict) else None for i in items]
        ok = all(type(p) is int for p in positions) and sorted(positions) == list(range(1, len(items) + 1))
        if not ok:
            self.add('BAD_ORDER', path, 'positions must be unique integers 1..n with no gaps')
            return list(items)
        return [i for _, i in sorted(zip(positions, items), key=lambda t: t[0])]


def _enum(cls, value):
    if isinstance(value, str):
        try:
            return cls(value)
        except ValueError:
            return value     # a plain string is not an enum member: the model reports BAD_TERMINATION
    return _scalar(value)


def reconstruct_build(library: Library, build_id, setlist_id, pairs):
    """Rebuild a Build from (song id, revision id) pins and a library: the one definition of how a manifest
    build maps to values. Returns (build or None, violations); conflicts are reported, never repaired."""
    songs = {s.song_id: s for s in library.songs if isinstance(s.song_id, str)}
    assets = {a.asset_id: a for a in library.assets if isinstance(a.asset_id, str)}
    entries, bad = [], []
    for k, (sid, rid) in enumerate(pairs):
        song = songs.get(sid) if isinstance(sid, str) else None
        if song is None:
            bad.append(Violation('DANGLING_SONG', f'entries[{k}]', f'unknown song {sid!r}'))
            continue
        rev = next((r for r in song.revisions if r.revision_id == rid), None)
        if rev is None:
            bad.append(Violation('DANGLING_REVISION', f'entries[{k}]', f'song {sid} has no published revision {rid!r}'))
            continue
        entries.append(BuildEntry(sid, rev))
    if bad:
        return None, bad
    needed = closure_asset_ids(entries)
    missing = [a for a in needed if a not in assets]
    if missing:
        return None, [Violation('DANGLING_ASSET', 'build', f'library lacks pinned asset {a!r}') for a in missing]
    return Build(build_id, setlist_id, tuple(entries), tuple(assets[a] for a in needed)), []


def load_manifest(doc) -> LoadedManifest:
    r = _Reader()
    if not isinstance(doc, dict):
        raise ManifestError([Violation('MALFORMED', '$', 'a manifest is a mapping')])
    version = doc.get('schema_version')
    if type(version) is not int or version != SCHEMA_VERSION:
        raise ManifestError([Violation('UNSUPPORTED_SCHEMA', 'schema_version',
                                       f'supported schema version is {SCHEMA_VERSION}, got {version!r}')])
    root = r.mapping(doc, '$', 'root')

    assets = []
    for i, a in enumerate(r.seq(root.get('assets'), 'assets')):
        p = f'assets[{i}]'
        a = r.mapping(a, p, 'asset')
        d = a.get('digest')
        if isinstance(d, dict):
            r.mapping(d, f'{p}.digest', 'digest')
            digest = ContentDigest(_scalar(d.get('algorithm')), _scalar(d.get('value')))
        else:
            if d is not None:
                r.add('MALFORMED', f'{p}.digest', 'expected a mapping')
            digest = ContentDigest(None, None)
        assets.append(Asset(_scalar(a.get('id')), _scalar(a.get('label')), digest))

    def cues(items, path):
        out = []
        for i, c in enumerate(r.ordered(r.seq(items, path), path)):
            cp = f'{path}[{i}]'
            c = r.mapping(c, cp, 'cue')
            layers = []
            for j, l in enumerate(r.seq(c.get('layers'), f'{cp}.layers')):
                l = r.mapping(l, f'{cp}.layers[{j}]', 'layer')
                layers.append(Layer(_scalar(l.get('id')), _scalar(l.get('asset')), _scalar(l.get('bus')),
                                    _enum(Extent, l.get('extent'))))
            out.append(Cue(_scalar(c.get('id')), _scalar(c.get('label')), _enum(Termination, c.get('termination')),
                           tuple(layers)))
        return tuple(out)

    songs = []
    for i, s in enumerate(r.seq(root.get('songs'), 'songs')):
        p = f'songs[{i}]'
        s = r.mapping(s, p, 'song')
        revs = []
        for j, rv in enumerate(r.seq(s.get('published'), f'{p}.published')):
            rp = f'{p}.published[{j}]'
            rv = r.mapping(rv, rp, 'revision')
            revs.append(SongRevision(_scalar(rv.get('revision')), cues(rv.get('cues'), f'{rp}.cues')))
        draft = None
        if s.get('draft') is not None:
            dr = r.mapping(s['draft'], f'{p}.draft', 'draft')
            draft = Draft(_scalar(dr.get('base_revision')), cues(dr.get('cues'), f'{p}.draft.cues'))
        songs.append(Song(_scalar(s.get('id')), _scalar(s.get('label')), tuple(revs), draft))

    setlists = []
    for i, sl in enumerate(r.seq(root.get('setlists'), 'setlists')):
        p = f'setlists[{i}]'
        sl = r.mapping(sl, p, 'setlist')
        entries = [r.mapping(e, f'{p}.songs[{k}]', 'setlist_entry') for k, e in enumerate(r.seq(sl.get('songs'), f'{p}.songs'))]
        entries = r.ordered(entries, f'{p}.songs')
        setlists.append(Setlist(_scalar(sl.get('id')), _scalar(sl.get('label')), tuple(_scalar(e.get('song')) for e in entries)))

    pins = []
    for i, b in enumerate(r.seq(root.get('builds'), 'builds')):
        p = f'builds[{i}]'
        b = r.mapping(b, p, 'build')
        entries = [r.mapping(e, f'{p}.entries[{k}]', 'build_entry') for k, e in enumerate(r.seq(b.get('entries'), f'{p}.entries'))]
        entries = r.ordered(entries, f'{p}.entries')
        pins.append((_scalar(b.get('id')), _scalar(b.get('setlist')), [(_scalar(e.get('song')), _scalar(e.get('revision'))) for e in entries], p))

    library = Library(tuple(assets), tuple(songs), tuple(setlists))
    r.v += library.validate()

    builds, seen_ids = [], set()
    for bid, setlist_id, pairs, p in pins:
        if isinstance(bid, str):
            if bid in seen_ids:
                r.add('DUPLICATE_ID', p, f'duplicate build {bid}')
            seen_ids.add(bid)
        build, bad = reconstruct_build(library, bid, setlist_id, pairs)
        r.v += [Violation(x.code, f'{p}.{x.path}', x.message) for x in bad]
        if build is None:    # the identity checks of validate_build still apply when the pins cannot be resolved
            r.v += id_violations(bid, f'{p}.id', 'build') + id_violations(setlist_id, f'{p}.setlist', 'setlist')
        if build is not None:
            r.v += [Violation(x.code, f'{p}.{x.path}', x.message) for x in validate_build(build)]
            builds.append(build)

    if r.v:
        raise ManifestError(r.v)
    return LoadedManifest(library, tuple(builds))


def dump_manifest(library: Library, builds=()) -> dict:
    """Deterministic logical form of a valid library and the resolved builds pinned against it.

    A build is an immutable snapshot: the manifest records only its pins (song and revision identities), so
    serialisation first proves that THIS library reconstructs exactly the supplied build, by value, including
    revision contents, asset digests and the full dependency closure. Otherwise it fails with BUILD_CONFLICT
    rather than emit a manifest that would load as a different build."""
    builds = tuple(builds)
    problems = list(library.validate())
    ids = set()
    for k, b in enumerate(builds):
        found = [Violation(x.code, f'builds[{k}].{x.path}', x.message) for x in validate_build(b)]
        problems += found
        if isinstance(b, Build) and not found and not problems:
            if b.build_id in ids:
                problems.append(Violation('DUPLICATE_ID', f'builds[{k}]', f'duplicate build {b.build_id!r}'))
            ids.add(b.build_id)
            rebuilt, bad = reconstruct_build(library, b.build_id, b.setlist_id,
                                             [(e.song_id, e.revision.revision_id) for e in b.entries])
            if bad:
                problems += [Violation('BUILD_CONFLICT', f'builds[{k}].{x.path}', f'pinned dependency unavailable: {x.message}') for x in bad]
            elif rebuilt != b:
                problems.append(Violation('BUILD_CONFLICT', f'builds[{k}]',
                                          'the library disagrees with the pinned revisions or asset digests of this build'))
    if problems:
        raise ManifestError(problems)

    def cue(c):
        return {'id': c.cue_id, 'label': c.label, 'position': 0, 'termination': c.termination.value,
                'layers': [{'id': l.layer_id, 'asset': l.asset_id, 'bus': l.bus, 'extent': l.extent.value}
                           for l in c.layers]}

    def cues(cs):
        out = [cue(c) for c in cs]
        for n, c in enumerate(out, 1):
            c['position'] = n
        return out
    return {
        'schema_version': SCHEMA_VERSION,
        'assets': [{'id': a.asset_id, 'label': a.label, 'digest': {'algorithm': a.digest.algorithm, 'value': a.digest.value}}
                   for a in library.assets],
        'songs': [{'id': s.song_id, 'label': s.label,
                   'published': [{'revision': r.revision_id, 'cues': cues(r.cues)} for r in s.revisions],
                   'draft': None if s.draft is None else {'base_revision': s.draft.base_revision_id, 'cues': cues(s.draft.cues)}}
                  for s in library.songs],
        'setlists': [{'id': sl.setlist_id, 'label': sl.label,
                      'songs': [{'song': sid, 'position': n} for n, sid in enumerate(sl.songs, 1)]}
                     for sl in library.setlists],
        'builds': [{'id': b.build_id, 'setlist': b.setlist_id,
                    'entries': [{'song': e.song_id, 'revision': e.revision.revision_id, 'position': n}
                                for n, e in enumerate(b.entries, 1)]} for b in builds],
    }
