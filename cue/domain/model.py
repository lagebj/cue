"""Library, song, setlist, cue, layer, asset and build as immutable logical values (ADR 0017, ADR 0034).

Every mutating method returns a NEW Library after validating it; an invalid change raises DomainError
and leaves the receiver untouched. `Library.validate()` is the single invariant checker (also used by
the manifest loader), so the in-memory model and a loaded manifest cannot disagree.
"""
import re
from dataclasses import dataclass, replace
from enum import Enum

ID_PATTERN = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._:\-]{0,127}$')
# Provisional fixture choice, not a compatibility decision: the algorithm the existing cache already uses
# (cue.cache.sha256_file). `value` length is fixed per algorithm.
SUPPORTED_DIGESTS = {'sha256': 64}
_HEX = re.compile(r'^[0-9a-f]+$')


class Termination(str, Enum):
    """Cue kind and explicit termination policy (ADR 0018)."""
    LEGACY = 'legacy'                  # raw USB cue: abort and re-arm, existing semantics
    FINITE = 'finite'                  # prepared finite cue: completes naturally; early STOP re-arms
    OPERATOR_ENDED = 'operator_ended'  # prepared, has an indefinite layer: STOP is normal termination


class Extent(str, Enum):
    FINITE = 'finite'
    INDEFINITE = 'indefinite'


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
        n = SUPPORTED_DIGESTS.get(self.algorithm)
        return bool(n) and isinstance(self.value, str) and len(self.value) == n and bool(_HEX.match(self.value))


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


@dataclass(frozen=True)
class SongRevision:
    revision_id: str
    cues: tuple[Cue, ...]   # order is explicit and meaningful


@dataclass(frozen=True)
class Draft:
    """Authoring state; never part of the published library, a setlist or a build (ADR 0034)."""
    base_revision_id: str | None
    cues: tuple[Cue, ...]


@dataclass(frozen=True)
class Song:
    song_id: str
    label: str | None                      # a provisional draft needs no final name
    revisions: tuple[SongRevision, ...] = ()   # published, oldest first
    draft: Draft | None = None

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
    songs: tuple[str, ...]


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

    def required_asset_ids(self) -> tuple[str, ...]:
        return tuple(a.asset_id for a in self.assets)


def id_violations(value, path: str, what: str) -> list[Violation]:
    if value is None or value == '':
        return [Violation('MISSING_ID', path, f'{what} identity is required')]
    if not isinstance(value, str) or not ID_PATTERN.match(value):
        return [Violation('INVALID_ID', path, f'{what} identity {value!r} is not a valid identifier')]
    return []


def _fail(code: str, path: str, message: str):
    raise DomainError([Violation(code, path, message)])


@dataclass(frozen=True)
class Library:
    assets: tuple[Asset, ...] = ()
    songs: tuple[Song, ...] = ()
    setlists: tuple[Setlist, ...] = ()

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
        seen: set[str] = set()
        for i, a in enumerate(self.assets):
            p = f'assets[{i}]'
            bad = id_violations(a.asset_id, p, 'asset')
            v += bad
            if not bad and a.asset_id in seen:
                v.append(Violation('DUPLICATE_ID', p, f'duplicate asset {a.asset_id}'))
            seen.add(a.asset_id)
            if not a.label:
                v.append(Violation('MISSING_LABEL', p, 'asset label is required'))
            if not isinstance(a.digest, ContentDigest) or not a.digest.is_valid():
                v.append(Violation('BAD_DIGEST', p, 'asset needs a supported content digest'))
        asset_ids = {a.asset_id for a in self.assets}
        song_ids: set[str] = set()
        owner: dict[tuple[str, str], str] = {}     # ('cue'|'layer', id) -> owning song
        for i, s in enumerate(self.songs):
            p = f'songs[{i}]'
            bad = id_violations(s.song_id, p, 'song')
            v += bad
            if not bad and s.song_id in song_ids:
                v.append(Violation('DUPLICATE_ID', p, f'duplicate song {s.song_id}'))
            song_ids.add(s.song_id)
            if s.revisions and not s.label:
                v.append(Violation('MISSING_LABEL', p, 'a published song needs a name'))
            revs: set[str] = set()
            for j, r in enumerate(s.revisions):
                rp = f'{p}.revisions[{j}]'
                bad = id_violations(r.revision_id, rp, 'revision')
                v += bad
                if not bad and r.revision_id in revs:
                    v.append(Violation('DUPLICATE_ID', rp, f'duplicate revision {r.revision_id}'))
                revs.add(r.revision_id)
                v += self._cue_violations(r.cues, rp, asset_ids, owner, s.song_id, published=True)
            if s.draft is not None:
                if s.draft.base_revision_id is not None and s.draft.base_revision_id not in revs:
                    v.append(Violation('INCONSISTENT_REVISION', f'{p}.draft',
                                       f'draft is based on unknown revision {s.draft.base_revision_id}'))
                v += self._cue_violations(s.draft.cues, f'{p}.draft', asset_ids, owner, s.song_id, published=False)
        published = {s.song_id for s in self.songs if s.is_published}
        sl_ids: set[str] = set()
        for i, sl in enumerate(self.setlists):
            p = f'setlists[{i}]'
            bad = id_violations(sl.setlist_id, p, 'setlist')
            v += bad
            if not bad and sl.setlist_id in sl_ids:
                v.append(Violation('DUPLICATE_ID', p, f'duplicate setlist {sl.setlist_id}'))
            sl_ids.add(sl.setlist_id)
            if not sl.label:
                v.append(Violation('MISSING_LABEL', p, 'setlist label is required'))
            in_list: set[str] = set()
            for k, sid in enumerate(sl.songs):
                sp = f'{p}.songs[{k}]'
                if sid in in_list:
                    v.append(Violation('DUPLICATE_ID', sp, f'song {sid} appears twice in one setlist'))
                in_list.add(sid)
                if sid not in song_ids:
                    v.append(Violation('DANGLING_SONG', sp, f'unknown song {sid}'))
                elif sid not in published:
                    v.append(Violation('UNPUBLISHED_SONG_IN_SETLIST', sp, f'song {sid} has no published revision'))
        return v

    @staticmethod
    def _cue_violations(cues, path, asset_ids, owner, song_id, published) -> list[Violation]:
        v: list[Violation] = []
        cue_seen: set[str] = set()
        layer_seen: set[str] = set()
        for i, c in enumerate(cues):
            cp = f'{path}.cues[{i}]'
            bad = id_violations(c.cue_id, cp, 'cue')
            v += bad
            if not bad:
                if c.cue_id in cue_seen or owner.setdefault(('cue', c.cue_id), song_id) != song_id:
                    v.append(Violation('DUPLICATE_ID', cp, f'cue {c.cue_id} is not unique'))
                cue_seen.add(c.cue_id)
            if published and not c.label:
                v.append(Violation('MISSING_LABEL', cp, 'a published cue needs a label'))
            for j, l in enumerate(c.layers):
                lp = f'{cp}.layers[{j}]'
                bad = id_violations(l.layer_id, lp, 'layer')
                v += bad
                if not bad:
                    if l.layer_id in layer_seen or owner.setdefault(('layer', l.layer_id), song_id) != song_id:
                        v.append(Violation('DUPLICATE_ID', lp, f'layer {l.layer_id} is not unique'))
                    layer_seen.add(l.layer_id)
                if l.asset_id not in asset_ids:
                    v.append(Violation('DANGLING_ASSET', lp, f'unknown asset {l.asset_id!r}'))
                if not l.bus or not isinstance(l.bus, str):
                    v.append(Violation('INVALID_BUS', lp, 'a logical bus name is required'))
                if not isinstance(l.extent, Extent):
                    v.append(Violation('BAD_TERMINATION', lp, f'unknown layer extent {l.extent!r}'))
            v += Library._termination_violations(c, cp)
        return v

    @staticmethod
    def _termination_violations(c: Cue, path: str) -> list[Violation]:
        if not isinstance(c.termination, Termination):
            return [Violation('BAD_TERMINATION', path, f'unknown termination policy {c.termination!r}')]
        indefinite = [l for l in c.layers if l.extent == Extent.INDEFINITE]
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
        entries, asset_ids = [], []
        for sid in sl.songs:
            rev = self.song(sid).latest_published
            if rev is None:
                _fail('UNPUBLISHED_SONG_IN_SETLIST', f'setlists.{setlist_id}', f'song {sid} has no published revision')
            entries.append(BuildEntry(sid, rev))
            for c in rev.cues:
                for l in c.layers:
                    if l.asset_id not in asset_ids:
                        asset_ids.append(l.asset_id)
        return Build(build_id, setlist_id, tuple(entries), tuple(self.asset(a) for a in asset_ids))
