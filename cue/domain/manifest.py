"""Minimal versioned LOGICAL manifest: an in-memory schema (plain dict/list/str/int/None) and its validator.

No storage format is chosen here (ADR 0017: serialisation, identifier scheme and digest algorithm are
undecided); a dict is only the test-fixture representation. It carries no paths, device identifiers,
transport or audio-backend names. Loading builds new immutable objects and either returns all of them or
raises ManifestError listing every violation; nothing existing is mutated and the input is never modified.
"""
from dataclasses import dataclass

from .model import (Asset, Build, BuildEntry, ContentDigest, Cue, Draft, Extent, Layer, Library,
                    Setlist, Song, SongRevision, Termination, Violation, id_violations)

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


class _Reader:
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

    def ident(self, node, key, path, what):
        value = node.get(key)
        self.v += id_violations(value, f'{path}.{key}', what)
        return value if isinstance(value, str) else None

    def ordered(self, items: list, path: str) -> list:
        """Return items sorted by their explicit 1..n `position`; report anything ambiguous."""
        positions = [i.get('position') if isinstance(i, dict) else None for i in items]
        ok = all(type(p) is int for p in positions) and sorted(positions) == list(range(1, len(items) + 1))
        if not ok:
            self.add('BAD_ORDER', path, 'positions must be unique integers 1..n with no gaps')
            return list(items)
        return [i for _, i in sorted(zip(positions, items), key=lambda t: t[0])]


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
            digest = ContentDigest(d.get('algorithm'), d.get('value'))
        else:
            digest = ContentDigest(None, None)
        assets.append(Asset(r.ident(a, 'id', p, 'asset') or '', a.get('label') or '', digest))

    def cues(items, path, published):
        out = []
        for i, c in enumerate(r.ordered(r.seq(items, path), path)):
            cp = f'{path}[{i}]'
            c = r.mapping(c, cp, 'cue')
            try:
                term = Termination(c.get('termination'))
            except ValueError:
                r.add('BAD_TERMINATION', f'{cp}.termination', f'unknown or missing termination {c.get("termination")!r}')
                term = c.get('termination')
            layers = []
            for j, l in enumerate(r.seq(c.get('layers'), f'{cp}.layers')):
                lp = f'{cp}.layers[{j}]'
                l = r.mapping(l, lp, 'layer')
                try:
                    ext = Extent(l.get('extent'))
                except ValueError:
                    r.add('BAD_TERMINATION', f'{lp}.extent', f'unknown layer extent {l.get("extent")!r}')
                    ext = l.get('extent')
                layers.append(Layer(r.ident(l, 'id', lp, 'layer') or '', l.get('asset'), l.get('bus'), ext))
            out.append(Cue(r.ident(c, 'id', cp, 'cue') or '', c.get('label'), term, tuple(layers)))
        return tuple(out)

    songs = []
    for i, s in enumerate(r.seq(root.get('songs'), 'songs')):
        p = f'songs[{i}]'
        s = r.mapping(s, p, 'song')
        revs = []
        for j, rv in enumerate(r.seq(s.get('published'), f'{p}.published')):
            rp = f'{p}.published[{j}]'
            rv = r.mapping(rv, rp, 'revision')
            revs.append(SongRevision(r.ident(rv, 'revision', rp, 'revision') or '', cues(rv.get('cues'), f'{rp}.cues', True)))
        draft = None
        if s.get('draft') is not None:
            dr = r.mapping(s['draft'], f'{p}.draft', 'draft')
            draft = Draft(dr.get('base_revision'), cues(dr.get('cues'), f'{p}.draft.cues', False))
        songs.append(Song(r.ident(s, 'id', p, 'song') or '', s.get('label'), tuple(revs), draft))

    setlists = []
    for i, sl in enumerate(r.seq(root.get('setlists'), 'setlists')):
        p = f'setlists[{i}]'
        sl = r.mapping(sl, p, 'setlist')
        entries = [r.mapping(e, f'{p}.songs[{k}]', 'setlist_entry') for k, e in enumerate(r.seq(sl.get('songs'), f'{p}.songs'))]
        entries = r.ordered(entries, f'{p}.songs')
        setlists.append(Setlist(r.ident(sl, 'id', p, 'setlist') or '', sl.get('label') or '',
                                tuple(e.get('song') for e in entries)))

    built = []
    build_ids = set()
    for i, b in enumerate(r.seq(root.get('builds'), 'builds')):
        p = f'builds[{i}]'
        b = r.mapping(b, p, 'build')
        bid = r.ident(b, 'id', p, 'build')
        if bid is not None:
            if bid in build_ids:
                r.add('DUPLICATE_ID', p, f'duplicate build {bid}')
            build_ids.add(bid)
        entries = [r.mapping(e, f'{p}.entries[{k}]', 'build_entry') for k, e in enumerate(r.seq(b.get('entries'), f'{p}.entries'))]
        entries = r.ordered(entries, f'{p}.entries')
        built.append((bid or '', b.get('setlist'), [(e.get('song'), e.get('revision')) for e in entries], p))

    library = Library(tuple(assets), tuple(songs), tuple(setlists))
    r.v += library.validate()

    builds = []
    song_by_id = {s.song_id: s for s in songs}
    asset_by_id = {a.asset_id: a for a in assets}
    for bid, setlist_id, pairs, p in built:
        entries, needed = [], []
        for k, (sid, rid) in enumerate(pairs):
            song = song_by_id.get(sid)
            if song is None:
                r.add('DANGLING_SONG', f'{p}.entries[{k}]', f'unknown song {sid!r}')
                continue
            try:
                rev = song.revision(rid)
            except KeyError:
                r.add('DANGLING_REVISION', f'{p}.entries[{k}]', f'song {sid} has no published revision {rid!r}')
                continue
            entries.append(BuildEntry(sid, rev))
            for c in rev.cues:
                for l in c.layers:
                    if l.asset_id in asset_by_id and l.asset_id not in needed:
                        needed.append(l.asset_id)
        builds.append(Build(bid, setlist_id if isinstance(setlist_id, str) else '', tuple(entries),
                            tuple(asset_by_id[a] for a in needed)))

    if r.v:
        raise ManifestError(r.v)
    return LoadedManifest(library, tuple(builds))


def dump_manifest(library: Library, builds=()) -> dict:
    """Deterministic logical form of a valid library (the inverse of load_manifest)."""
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
