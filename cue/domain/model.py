"""Library, song, setlist, cue, layer, asset and build as immutable logical values (ADR 0017, ADR 0034).

Every mutating method returns a NEW Library after validating it; an invalid change raises DomainError
and leaves the receiver untouched. `Library.validate()` is the single invariant checker (also used by
the manifest loader), so the in-memory model and a loaded manifest cannot disagree.
"""
import re
from dataclasses import dataclass, replace
from enum import Enum

# Matched with fullmatch(): `$` alone would also accept a trailing newline.
ID_PATTERN = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:\-]{0,127}')
# Provisional fixture choice, not a compatibility decision: the algorithm the existing cache already uses
# (cue.cache.sha256_file). `value` length is fixed per algorithm.
SUPPORTED_DIGESTS = {'sha256': 64}
_HEX = re.compile(r'[0-9a-f]+')


class Termination(str, Enum):
    """Cue kind and explicit termination policy (ADR 0018)."""
    LEGACY = 'legacy'                  # raw USB cue: abort and re-arm, existing semantics
    FINITE = 'finite'                  # prepared finite cue: completes naturally; early STOP re-arms
    OPERATOR_ENDED = 'operator_ended'  # prepared, has an indefinite layer: STOP is normal termination


class Extent(str, Enum):
    FINITE = 'finite'
    INDEFINITE = 'indefinite'


def _freeze(obj, *names: str) -> None:
    """Defensive normalisation at the construction boundary: a list becomes a tuple, so the caller keeps no
    mutable alias into a domain value. Anything else is left for validation to reject."""
    for n in names:
        v = getattr(obj, n)
        if isinstance(v, list):
            object.__setattr__(obj, n, tuple(v))


@dataclass(frozen=True)
class Violation:
    code: str
    path: str
    message: str


class DomainError(ValueError):
    def __init__(self, violations):
        self.violations = tuple(violations)
        super().__init__('; '.join(f'{v.code} at {v.path}: {v.message}' for v in self.violations))


@dataclass(frozen=True)
class ContentDigest:
    algorithm: str
    value: str

    def is_valid(self) -> bool:
        if not isinstance(self.algorithm, str) or not isinstance(self.value, str):
            return False
        n = SUPPORTED_DIGESTS.get(self.algorithm)
        return bool(n) and len(self.value) == n and bool(_HEX.fullmatch(self.value))


@dataclass(frozen=True)
class Asset:
    """Immutable audio identified by `asset_id` and verified by `digest`; `label` is only a filename for people."""
    asset_id: str
    label: str
    digest: ContentDigest


@dataclass(frozen=True)
class Layer:
    """Identity and relationships of one prepared audio contribution. Scheduling detail belongs to ADR 0019."""
    layer_id: str
    asset_id: str
    bus: str          # logical output bus name; no device or channel knowledge
    extent: Extent


@dataclass(frozen=True)
class Cue:
    """One operator-triggered event. Identity is `cue_id`, never the label or the position."""
    cue_id: str
    label: str | None
    termination: Termination
    layers: tuple[Layer, ...]

    def __post_init__(self):
        _freeze(self, 'layers')


@dataclass(frozen=True)
class SongRevision:
    revision_id: str
    cues: tuple[Cue, ...]   # order is explicit and meaningful

    def __post_init__(self):
        _freeze(self, 'cues')


@dataclass(frozen=True)
class Draft:
    """Authoring state; never part of the published library, a setlist or a build (ADR 0034)."""
    base_revision_id: str | None
    cues: tuple[Cue, ...]

    def __post_init__(self):
        _freeze(self, 'cues')


@dataclass(frozen=True)
class Song:
    song_id: str
    label: str | None                      # a provisional draft needs no final name
    revisions: tuple[SongRevision, ...] = ()   # published, oldest first
    draft: Draft | None = None

    def __post_init__(self):
        _freeze(self, 'revisions')

    @property
    def is_published(self) -> bool:
        return bool(self.revisions)

    @property
    def latest_published(self) -> SongRevision | None:
        return self.revisions[-1] if self.revisions else None

    def revision(self, revision_id: str) -> SongRevision:
        for r in self.revisions:
            if r.revision_id == revision_id:
                return r
        raise KeyError(revision_id)


@dataclass(frozen=True)
class Setlist:
    """Ordered references to songs; follows the latest published revision of each."""
    setlist_id: str
    label: str
    songs: tuple[str, ...]   # ordered references; a song may be referenced more than once (ADR 0017)

    def __post_init__(self):
        _freeze(self, 'songs')


@dataclass(frozen=True)
class BuildEntry:
    song_id: str
    revision: SongRevision


@dataclass(frozen=True)
class Build:
    """Immutable resolved arrangement: exact revisions and the assets (with digests) they need.

    `build_id` is the activation-time identity supplied by the activator; resolution itself is deterministic."""
    build_id: str
    setlist_id: str
    entries: tuple[BuildEntry, ...]
    assets: tuple[Asset, ...]

    def __post_init__(self):
        _freeze(self, 'entries', 'assets')

    def required_asset_ids(self) -> tuple[str, ...]:
        """The pinned asset collection (use closure_asset_ids for what the layers actually need)."""
        return tuple(a.asset_id for a in self.assets)

    def playable_cue_count(self) -> int:
        return sum(len(e.revision.cues) for e in self.entries)


def id_violations(value, path: str, what: str) -> list[Violation]:
    if value is None or value == '':
        return [Violation('MISSING_ID', path, f'{what} identity is required')]
    if not isinstance(value, str) or not ID_PATTERN.fullmatch(value):
        return [Violation('INVALID_ID', path, f'{what} identity {value!r} is not a valid identifier')]
    return []


def label_violations(value, path: str, what: str, required: bool) -> list[Violation]:
    if value is None or value == '':
        return [Violation('MISSING_LABEL', path, f'{what} label is required')] if (required or value == '') else []
    if not isinstance(value, str):
        return [Violation('INVALID_LABEL', path, f'{what} label must be text')]
    return []


def closure_asset_ids(entries) -> tuple[str, ...]:
    """Asset ids the layers of these entries actually reference, in first-reference order."""
    out: list[str] = []
    for e in entries:
        for c in e.revision.cues:
            for l in c.layers:
                if l.asset_id not in out:
                    out.append(l.asset_id)
    return tuple(out)


def bad_id(value) -> bool:
    return bool(id_violations(value, '', ''))


def _asset_violations(a: 'Asset', path: str, seen: set) -> list[Violation]:
    v = id_violations(a.asset_id, path, 'asset')
    if not v:
        if a.asset_id in seen:
            v.append(Violation('DUPLICATE_ID', path, f'duplicate asset {a.asset_id}'))
        seen.add(a.asset_id)
    v += label_violations(a.label, path, 'asset', required=True)
    if not isinstance(a.digest, ContentDigest) or not a.digest.is_valid():
        v.append(Violation('BAD_DIGEST', path, 'asset needs a supported content digest'))
    return v


def validate_build(build) -> list[Violation]:
    """The single structural validator of a resolved build, shared by manifest loading, serialisation and
    readiness: identities, pinned revisions, cue/layer relationships and the exact asset dependency closure.
    It does not look at any library and cannot consult the filesystem."""
    if not isinstance(build, Build):
        return [Violation('MALFORMED', 'build', 'not a build')]
    v = id_violations(build.build_id, 'build.id', 'build') + id_violations(build.setlist_id, 'build.setlist', 'setlist')
    if not isinstance(build.entries, tuple) or not isinstance(build.assets, tuple):
        return v + [Violation('MALFORMED', 'build', 'entries and assets must be sequences')]
    seen: set[str] = set()
    for i, a in enumerate(build.assets):
        if not isinstance(a, Asset):
            v.append(Violation('MALFORMED', f'build.assets[{i}]', 'not an asset'))
        else:
            v += _asset_violations(a, f'build.assets[{i}]', seen)
    owner: dict[tuple[str, str], str] = {}
    pinned: dict[str, SongRevision] = {}
    sound = True
    for k, e in enumerate(build.entries):
        p = f'build.entries[{k}]'
        if not isinstance(e, BuildEntry) or not isinstance(e.revision, SongRevision):
            v.append(Violation('MALFORMED', p, 'not a build entry'))
            sound = False
            continue
        bad = id_violations(e.song_id, p, 'song')
        v += bad
        if bad:
            sound = False
            continue
        if e.song_id in pinned:
            if pinned[e.song_id] != e.revision:
                v.append(Violation('INCONSISTENT_REVISION', p, f'song {e.song_id} is pinned to two different revisions'))
            continue
        pinned[e.song_id] = e.revision
        rbad = id_violations(e.revision.revision_id, p, 'revision')
        v += rbad
        v += Library._cue_violations(e.revision.cues, p, seen, owner, e.song_id, published=True)
        sound = sound and not rbad
    if sound and not any(x.code == 'MALFORMED' for x in v):
        needed = closure_asset_ids(build.entries)
        have = [a.asset_id for a in build.assets if isinstance(a, Asset)]
        for extra in (a for a in have if a not in needed):
            v.append(Violation('INCONSISTENT_CLOSURE', 'build.assets', f'asset {extra} is not referenced by any pinned layer'))
    return v


def _fail(code: str, path: str, message: str):
    raise DomainError([Violation(code, path, message)])


@dataclass(frozen=True)
class Library:
    assets: tuple[Asset, ...] = ()
    songs: tuple[Song, ...] = ()
    setlists: tuple[Setlist, ...] = ()

    def __post_init__(self):
        _freeze(self, 'assets', 'songs', 'setlists')

    # -- queries ---------------------------------------------------------------------
    def asset(self, asset_id: str) -> Asset:
        return next(a for a in self.assets if a.asset_id == asset_id)

    def song(self, song_id: str) -> Song:
        return next(s for s in self.songs if s.song_id == song_id)

    def setlist(self, setlist_id: str) -> Setlist:
        return next(s for s in self.setlists if s.setlist_id == setlist_id)

    def published_song_ids(self) -> tuple[str, ...]:
        return tuple(s.song_id for s in self.songs if s.is_published)

    def referenced_asset_ids(self) -> set[str]:
        out = set()
        for s in self.songs:
            for cues in [r.cues for r in s.revisions] + ([s.draft.cues] if s.draft else []):
                out.update(l.asset_id for c in cues for l in c.layers)
        return out

    # -- validation ------------------------------------------------------------------
    def validate(self) -> list[Violation]:
        v: list[Violation] = []
        for name in ('assets', 'songs', 'setlists'):
            if not isinstance(getattr(self, name), tuple):
                return [Violation('MALFORMED', name, f'{name} must be a sequence')]
        seen: set[str] = set()
        for i, a in enumerate(self.assets):
            p = f'assets[{i}]'
            if not isinstance(a, Asset):
                v.append(Violation('MALFORMED', p, 'not an asset'))
                continue
            v += _asset_violations(a, p, seen)
        asset_ids = {a.asset_id for a in self.assets if isinstance(a, Asset) and isinstance(a.asset_id, str)}
        song_ids: set[str] = set()
        owner: dict[tuple[str, str], str] = {}     # ('cue'|'layer', id) -> owning song
        for i, s in enumerate(self.songs):
            p = f'songs[{i}]'
            if not isinstance(s, Song) or not isinstance(s.revisions, tuple):
                v.append(Violation('MALFORMED', p, 'not a song'))
                continue
            bad = id_violations(s.song_id, p, 'song')
            v += bad
            if not bad:
                if s.song_id in song_ids:
                    v.append(Violation('DUPLICATE_ID', p, f'duplicate song {s.song_id}'))
                song_ids.add(s.song_id)
            v += label_violations(s.label, p, 'song', required=bool(s.revisions))
            revs: set[str] = set()
            for j, r in enumerate(s.revisions):
                rp = f'{p}.published[{j}]'
                if not isinstance(r, SongRevision):
                    v.append(Violation('MALFORMED', rp, 'not a song revision'))
                    continue
                bad = id_violations(r.revision_id, rp, 'revision')
                v += bad
                if not bad:
                    if r.revision_id in revs:
                        v.append(Violation('DUPLICATE_ID', rp, f'duplicate revision {r.revision_id}'))
                    revs.add(r.revision_id)
                v += self._cue_violations(r.cues, rp, asset_ids, owner, s.song_id if not bad_id(s.song_id) else '', published=True)
            if s.draft is not None:
                dp = f'{p}.draft'
                if not isinstance(s.draft, Draft):
                    v.append(Violation('MALFORMED', dp, 'not a draft'))
                    continue
                base = s.draft.base_revision_id
                if base is not None and not isinstance(base, str):
                    v.append(Violation('INVALID_ID', dp, 'draft base revision must be an identifier or absent'))
                elif base is not None and base not in revs:
                    v.append(Violation('INCONSISTENT_REVISION', dp, f'draft is based on unknown revision {base}'))
                v += self._cue_violations(s.draft.cues, dp, asset_ids, owner, s.song_id if not bad_id(s.song_id) else '', published=False)
        published = {s.song_id for s in self.songs if isinstance(s, Song) and s.is_published and isinstance(s.song_id, str)}
        sl_ids: set[str] = set()
        for i, sl in enumerate(self.setlists):
            p = f'setlists[{i}]'
            if not isinstance(sl, Setlist) or not isinstance(sl.songs, tuple):
                v.append(Violation('MALFORMED', p, 'not a setlist'))
                continue
            bad = id_violations(sl.setlist_id, p, 'setlist')
            v += bad
            if not bad:
                if sl.setlist_id in sl_ids:
                    v.append(Violation('DUPLICATE_ID', p, f'duplicate setlist {sl.setlist_id}'))
                sl_ids.add(sl.setlist_id)
            v += label_violations(sl.label, p, 'setlist', required=True)
            for k, sid in enumerate(sl.songs):      # a repeated song is a legitimate repeated reference
                sp = f'{p}.songs[{k}]'
                if not isinstance(sid, str):
                    v.append(Violation('INVALID_ID', sp, 'a setlist references songs by identifier'))
                elif sid not in song_ids:
                    v.append(Violation('DANGLING_SONG', sp, f'unknown song {sid}'))
                elif sid not in published:
                    v.append(Violation('UNPUBLISHED_SONG_IN_SETLIST', sp, f'song {sid} has no published revision'))
        return v

    @staticmethod
    def _cue_violations(cues, path, asset_ids, owner, song_id, published) -> list[Violation]:
        if not isinstance(cues, tuple):
            return [Violation('MALFORMED', path, 'cues must be a sequence')]
        v: list[Violation] = []
        cue_seen: set[str] = set()
        layer_seen: set[str] = set()
        for i, c in enumerate(cues):
            cp = f'{path}.cues[{i}]'
            if not isinstance(c, Cue) or not isinstance(c.layers, tuple):
                v.append(Violation('MALFORMED', cp, 'not a cue'))
                continue
            bad = id_violations(c.cue_id, cp, 'cue')
            v += bad
            if not bad:
                if c.cue_id in cue_seen or owner.setdefault(('cue', c.cue_id), song_id) != song_id:
                    v.append(Violation('DUPLICATE_ID', cp, f'cue {c.cue_id} is not unique'))
                cue_seen.add(c.cue_id)
            v += label_violations(c.label, cp, 'cue', required=published)
            for j, l in enumerate(c.layers):
                lp = f'{cp}.layers[{j}]'
                if not isinstance(l, Layer):
                    v.append(Violation('MALFORMED', lp, 'not a layer'))
                    continue
                bad = id_violations(l.layer_id, lp, 'layer')
                v += bad
                if not bad:
                    if l.layer_id in layer_seen or owner.setdefault(('layer', l.layer_id), song_id) != song_id:
                        v.append(Violation('DUPLICATE_ID', lp, f'layer {l.layer_id} is not unique'))
                    layer_seen.add(l.layer_id)
                ref = id_violations(l.asset_id, lp, 'layer asset reference')
                v += ref
                if not ref and l.asset_id not in asset_ids:
                    v.append(Violation('DANGLING_ASSET', lp, f'unknown asset {l.asset_id!r}'))
                if not isinstance(l.bus, str) or not l.bus:
                    v.append(Violation('INVALID_BUS', lp, 'a logical bus name is required'))
                if not isinstance(l.extent, Extent):
                    v.append(Violation('BAD_TERMINATION', lp, f'unknown layer extent {l.extent!r}'))
            v += Library._termination_violations(c, cp)
        return v

    @staticmethod
    def _termination_violations(c: Cue, path: str) -> list[Violation]:
        if not isinstance(c.termination, Termination):
            return [Violation('BAD_TERMINATION', path, f'unknown termination policy {c.termination!r}')]
        indefinite = [l for l in c.layers if isinstance(l, Layer) and l.extent == Extent.INDEFINITE]
        if c.termination == Termination.OPERATOR_ENDED and not indefinite:
            return [Violation('BAD_TERMINATION', path, 'an operator-ended cue needs an indefinite layer')]
        if c.termination == Termination.FINITE and indefinite:
            return [Violation('BAD_TERMINATION', path, 'a finite cue cannot contain an indefinite layer')]
        if c.termination == Termination.LEGACY and (len(c.layers) != 1 or indefinite):
            return [Violation('BAD_TERMINATION', path, 'a legacy cue is exactly one finite layer')]
        return []

    def _checked(self, new: 'Library') -> 'Library':
        problems = new.validate()
        if problems:
            raise DomainError(problems)
        return new

    # -- operations (each returns a new Library) -------------------------------------------
    def with_asset(self, asset: Asset) -> 'Library':
        for a in self.assets:
            if a.asset_id == asset.asset_id:
                if a.digest == asset.digest:    # same immutable content; the first label is kept
                    return self
                _fail('ASSET_MISMATCH', f'assets.{asset.asset_id}', 'an asset identity is immutable content')
        return self._checked(replace(self, assets=self.assets + (asset,)))

    def create_draft(self, song_id: str, label: str | None = None, cues: tuple[Cue, ...] = ()) -> 'Library':
        """Create a provisional song draft. It is not published and appears in no setlist or build."""
        if any(s.song_id == song_id for s in self.songs):
            _fail('DUPLICATE_ID', f'songs.{song_id}', 'song already exists')
        return self._checked(replace(self, songs=self.songs + (Song(song_id, label, (), Draft(None, tuple(cues))),)))

    def _replace_song(self, song_id: str, fn) -> 'Library':
        if not any(s.song_id == song_id for s in self.songs):
            _fail('DANGLING_SONG', f'songs.{song_id}', 'unknown song')
        return self._checked(replace(self, songs=tuple(fn(s) if s.song_id == song_id else s for s in self.songs)))

    def rename_song(self, song_id: str, label: str) -> 'Library':
        if not label:
            _fail('MISSING_LABEL', f'songs.{song_id}', 'a name cannot be empty')
        return self._replace_song(song_id, lambda s: replace(s, label=label))

    def begin_revision(self, song_id: str) -> 'Library':
        """Start a draft of the next revision from the latest published one."""
        def go(s: Song) -> Song:
            if s.draft is not None or not s.revisions:
                _fail('DRAFT_STATE', f'songs.{song_id}', 'needs a published song without an open draft')
            return replace(s, draft=Draft(s.latest_published.revision_id, s.latest_published.cues))
        return self._replace_song(song_id, go)

    def edit_draft(self, song_id: str, cues: tuple[Cue, ...]) -> 'Library':
        def go(s: Song) -> Song:
            if s.draft is None:
                _fail('NO_DRAFT', f'songs.{song_id}', 'there is no draft to edit')
            return replace(s, draft=replace(s.draft, cues=tuple(cues)))
        return self._replace_song(song_id, go)

    def publish_draft(self, song_id: str, revision_id: str) -> 'Library':
        """Append the draft as an immutable published revision. In-memory domain operation only: it is not
        the transactional publication of ADR 0020 and never touches a setlist or activates a build."""
        def go(s: Song) -> Song:
            if s.draft is None:
                _fail('NO_DRAFT', f'songs.{song_id}', 'there is no draft to publish')
            return replace(s, revisions=s.revisions + (SongRevision(revision_id, s.draft.cues),), draft=None)
        return self._replace_song(song_id, go)

    def with_setlist(self, setlist: Setlist) -> 'Library':
        rest = tuple(s for s in self.setlists if s.setlist_id != setlist.setlist_id)
        pos = next((i for i, s in enumerate(self.setlists) if s.setlist_id == setlist.setlist_id), len(rest))
        new = rest[:pos] + (setlist,) + rest[pos:]
        return self._checked(replace(self, setlists=new))

    def resolve(self, setlist_id: str, build_id: str) -> Build:
        """Resolve a setlist into an immutable build: the latest published revision of each song, pinned."""
        bad = id_violations(build_id, 'build', 'build')
        if bad:
            raise DomainError(bad)
        try:
            sl = self.setlist(setlist_id)
        except StopIteration:
            _fail('DANGLING_SETLIST', f'setlists.{setlist_id}', 'unknown setlist')
        entries = []
        for sid in sl.songs:
            rev = self.song(sid).latest_published
            if rev is None:
                _fail('UNPUBLISHED_SONG_IN_SETLIST', f'setlists.{setlist_id}', f'song {sid} has no published revision')
            entries.append(BuildEntry(sid, rev))
        asset_ids = closure_asset_ids(entries)
        return Build(build_id, setlist_id, tuple(entries), tuple(self.asset(a) for a in asset_ids))
