"""The logical inventory of retained musical material (ADR 0020, ADR 0031, V4.1) and the operator-facing states.

An `Inventory` is an immutable, in-memory snapshot of what the appliance holds, as meaningful entities (songs,
setlists, drafts, takes, backup receipts) and the stored assets they reference by content identity. It is filled
by the appliance (today: the domain `Library` adapter or a simulation) and is never computed by a management
device. The functions here are pure: they read an inventory and never touch the filesystem.

An asset exists once physically (`StoredAsset`), has one category, and may be referenced by many holders; every
byte figure is a count of PHYSICAL bytes, never a sum of references.
"""
from dataclasses import dataclass, field
from typing import Mapping

PLAYBACK, EDITABLE = 'playback', 'editable'      # what an asset is for: approved audio vs editing material
CURRENT, PREVIOUS = 'current', 'previous'        # role of a setlist: active performance, retained previous one

# Operator-facing states (spec 8.12.5). The appliance decides them; a management device only shows them.
IN_USE = 'currently_in_use'
IN_CURRENT = 'in_current_performance'
IN_PREVIOUS = 'required_by_previous_performance'
IN_OTHER = 'used_by_other_setlist'
PINNED = 'pinned'
KEPT = 'kept_for_editing'
BACKED_UP = 'backed_up'
PARTLY_BACKED_UP = 'partly_backed_up'
CHANGED = 'changed_since_backup'
NOT_BACKED_UP = 'not_backed_up'
ELIGIBLE = 'eligible_for_archival'
ARCHIVED = 'archived_locally'
# A song in any of these cannot be archived, whatever is confirmed (ADR 0017, ADR 0020).
PROTECTIONS = (IN_USE, IN_CURRENT, IN_PREVIOUS, IN_OTHER, PINNED)


@dataclass(frozen=True)
class StoredAsset:
    digest: str
    size: int          # physical bytes
    category: str


@dataclass(frozen=True)
class SongEntry:
    song_id: str
    label: str
    revision: int                       # revision of the song's current content
    assets: Mapping[str, str]           # digest -> PLAYBACK | EDITABLE
    created: bool = False               # holds created or approved content (not only imported audio)
    kept_for_editing: bool = False
    pinned: bool = False
    in_use: bool = False                # playing, or named by an outstanding transaction
    archived: bool = False              # content removed locally; the entry is a record
    playback_fp: str = ''               # structural identity of what a performance export reconstructs (F02); '' = unknown
    editable_fp: str = ''               # structural identity of what a full-project export reconstructs
    has_editable: bool = False          # a draft or earlier revisions exist beyond the latest published revision
    has_timing: bool = False            # V4T: the song holds retained timing records (observations, candidates or revisions)
    # V4T T4: the digests a FULL export must carry for the song's timing, as LOGICAL obligations. `assets` classifies each physical object
    # once (PLAYBACK wins when an object is also editable); this keeps the separate editable obligation even then, because two logical
    # revisions may share identical document bytes and equal bytes are not equal state (ADR 0043 section 1).
    editable_digests: frozenset = frozenset()
    # the digests of the playback scope's pinned documents (T4 F03): playback obligations, distinct from the editable ones above
    playback_timing: frozenset = frozenset()
    # D-T5-5 / F06: the song carries applicable capability provenance (an unsupported required capability or reserved metadata of a retained build
    # that includes it, or retained by the song itself). Its Full fingerprint then BINDS that provenance, so only a Full receipt whose archive carries
    # exactly this provenance (and can restore it) establishes coverage of it; a changed provenance makes an older receipt stale. A song without
    # provenance fingerprints exactly as in V4.3.
    provenance_bound: bool = False
    # T5 F03: the song's working timing association has no faithfully reconstructable musical meaning (ambiguous or in no retained structure), so a
    # Full archive of it is refused on restore as a unit; such an archive reconstructs nothing of the song
    association_unreconstructable: bool = False


@dataclass(frozen=True)
class SetlistEntry:
    setlist_id: str
    label: str
    songs: tuple
    role: str | None = None             # CURRENT | PREVIOUS | None


@dataclass(frozen=True)
class DraftEntry:
    """A working draft, retained take or render candidate. Only an explicitly disposable one may be removed in
    bulk; a retained take is operator material and is never reclaimed by this contract."""
    draft_id: str
    label: str
    assets: Mapping[str, str]
    disposable: bool = False
    in_use: bool = False


@dataclass(frozen=True)
class WorkingItem:
    """V4T T6: ONE removable record of a song's WORKING timing data (a retained rehearsal observation or a candidate version). Approved
    timing revisions are never working items: they are deliberately retained knowledge. `ref` is what the store operation needs (an
    observation's digest or a candidate id); `own_root` is the retention root name this record alone contributes to its document, so that
    what a removal really frees is decided from the authoritative derived roots (`Inventory.timing_roots`) and never from sizes."""
    handle: str            # opaque, stable for the same record; the only identifier a management device ever sends
    song_id: str
    kind: str              # 'observation' | 'candidate'
    ref: str
    digest: str            # key into Inventory.assets
    own_root: str
    number: int            # 1-based position among the song's retained observations or candidate versions, oldest first
    current: bool = False  # the current working candidate (removing it also clears the working association)
    # ADR 0046 (D-T6-1): an APPROVED REVISION is also an item (`kind == 'revision'`, `number` is its stable revision number). It names TWO documents;
    # the facts the review needs are carried here so that the review stays a pure function of the inventory.
    digests: tuple = ()               # every document key of the record (a revision: its revision and profile documents); () means (digest,)
    approved_current: bool = False    # the song's current approved revision (never removable)
    pinned_by: tuple = ()             # retained builds that pin this revision, sorted
    in_active: bool = False
    in_previous: bool = False
    candidates_based_on: int = 0      # working candidates that name this revision as their origin (kept, with explicit provenance)
    state: str = ''                   # 'approved' | 'retired'


@dataclass(frozen=True)
class WorkingSong:
    """The working timing data of one song and what is known about its recoverability, as the appliance decides it."""
    song_id: str
    label: str
    items: tuple                      # WorkingItem, observations then candidates, oldest first
    reset_handle: str                 # the handle of the song-level reset ('' when there is nothing to reset)
    in_use: bool = False              # a pending transaction names the song
    approved_revisions: int = 0       # retained approved revisions; informational: a reset never removes them
    pinned_revisions: int = 0
    association_cues: int = 0         # cues named by the working association, which a removal of the current candidate also clears
    revisions: tuple = ()             # WorkingItem of kind 'revision' (ADR 0046), oldest first; selectable only through their own review


@dataclass(frozen=True)
class Receipt:
    """Evidence that an export finished and was verified, bound to exact song revisions and the asset closure it
    exported. A receipt is historical: it proves what was verified then, not that the medium still exists."""
    receipt_id: str
    songs: Mapping[str, int]            # song_id -> revision exported
    profile: str                        # 'performance' | 'full'
    status: str                         # 'verified' | 'failed' | 'interrupted' | 'unverified' | 'cancelled'
    closure: frozenset = frozenset()    # digests actually exported
    target: str = ''                    # label of the backup medium (never a path)
    exported_bytes: int = 0
    media_safe_to_remove: bool | None = None
    fps: Mapping | None = None          # song_id -> (playback_fp, editable_fp | None): the structure the archive carries
    build_id: str | None = None         # the published build a Performance export carries (F14); None for a song archive

    @property
    def verified(self) -> bool:
        return self.status == 'verified'


@dataclass(frozen=True)
class Inventory:
    revision: int
    assets: Mapping[str, StoredAsset]
    songs: tuple = ()
    setlists: tuple = ()
    drafts: tuple = ()
    receipts: tuple = ()
    measured_used: Mapping[str, int] = field(default_factory=dict)   # category -> measured bytes outside the assets
    retained: Mapping[str, tuple] = field(default_factory=dict)      # digest -> reasons some NON-entity root keeps it
    working: tuple = ()                                              # V4T T6: WorkingSong, songs with removable working timing data
    timing_roots: Mapping[str, tuple] = field(default_factory=dict)  # V4T T6: timing digest -> EVERY derived root name keeping it (authoritative)
    timing_refs: Mapping[str, int] = field(default_factory=dict)     # ADR 0046: timing digest -> how many retained RECORDS (any song) name it

    def working_song(self, song_id):
        return next((w for w in self.working if w.song_id == song_id), None)

    def song(self, song_id):
        return next((s for s in self.songs if s.song_id == song_id), None)

    def draft(self, draft_id):
        return next((d for d in self.drafts if d.draft_id == draft_id), None)

    def receipt(self, receipt_id):
        return next((r for r in self.receipts if r.receipt_id == receipt_id), None)

    def holders(self) -> dict[str, list]:
        """digest -> every holder: songs and drafts (archived records hold nothing) AND the non-entity retention roots
        (`retained`: pins, outstanding transactions, retained published builds, selections, reserved extension roots).
        A non-entity holder is never eligible, so content it keeps is never reclaimable."""
        out: dict[str, list] = {}
        for s in self.songs:
            if not s.archived:
                for d in s.assets:
                    out.setdefault(d, []).append(('song', s.song_id))
        for dr in self.drafts:
            for d in dr.assets:
                out.setdefault(d, []).append(('draft', dr.draft_id))
        for d, reasons in self.retained.items():
            for why in reasons:
                out.setdefault(d, []).append(('root', why))
        return out


def usage_by_category(inv: Inventory) -> dict[str, int]:
    """Physical bytes per category, each stored asset counted once however many songs or drafts reference it."""
    out: dict[str, int] = {}
    for a in inv.assets.values():
        out[a.category] = out.get(a.category, 0) + a.size
    return out


def song_asset_bytes(inv: Inventory, assets) -> int:
    return sum(inv.assets[d].size for d in assets if d in inv.assets)


def protections(inv: Inventory, song: SongEntry) -> tuple:
    """Hard protections of a song (a subset of PROTECTIONS); none can be overridden by any confirmation."""
    out = []
    if song.in_use:
        out.append(IN_USE)
    if song.pinned:
        out.append(PINNED)
    for sl in inv.setlists:
        if song.song_id in sl.songs:
            out.append({CURRENT: IN_CURRENT, PREVIOUS: IN_PREVIOUS}.get(sl.role, IN_OTHER))
    seen = []
    for p in out:
        if p not in seen:
            seen.append(p)
    return tuple(seen)


def build_coverage(inv: Inventory, build_id: str) -> dict:
    """PR 40 F14: is THIS immutable published performance recoverable? Only a verified export that carries exactly this build says so. A song-only
    archive carries no build, a collection of song archives is never a performance, and receipts are judged one at a time (never combined).
    Returns {'receipt', 'profile'} of the newest such receipt, or both None."""
    hit = None
    for r in inv.receipts:                      # receipts are in evidence order: the last verified match is the newest
        if r.verified and r.build_id == build_id:
            hit = r
    return {'receipt': hit.receipt_id if hit else None, 'profile': hit.profile if hit else None, 'covered': hit is not None}


def coverage(inv: Inventory, song: SongEntry) -> dict:
    """What verified backup evidence can RECONSTRUCT of the song as it is now (F02).

    Coverage is semantic, not byte-matching. A verified receipt counts only for the exact revision, and only for the exact
    structure (labels, cues, layer selections, buses, extents; earlier revisions and the draft for a full profile) it
    fingerprinted. A performance archive reconstructs the latest published revision and nothing else, so it never covers
    editable material however much audio is shared. Evidence is judged ONE RECEIPT AT A TIME: partial receipts are never
    combined into an apparently complete backup.

    A song entry without fingerprints (an adapter that cannot supply them) is judged only by the digests its receipts
    exported, as before V4.3; the durable store always supplies them."""
    structural = bool(song.playback_fp)
    play_digests = {d for d, role in song.assets.items() if role == PLAYBACK}
    needs_editable = song.has_editable or any(role == EDITABLE for role in song.assets.values()) or bool(song.editable_digests)
    full_digests = set(song.assets) | set(song.editable_digests)
    changed = False
    unrecoverable = False
    best = None                                          # (rank, receipt_id, covered digests, playback_ok, editable_ok)
    held = set()                                         # REPORTING only: digests held by ANY matching verified receipt (never an authority)
    # T6 F01: each OBLIGATION is judged on its own, one receipt at a time (never combined into a complete claim): the receipt that by itself
    # satisfies playback, and the receipt that by itself satisfies editing (the exact editable state, so also working and unpinned timing).
    play_rid = edit_rid = None
    by_profile = {'performance': None, 'full': None}
    for r in inv.receipts:
        if song.song_id not in r.songs or not r.verified:
            continue
        if r.songs[song.song_id] != song.revision:
            changed = True
            continue
        if song.association_unreconstructable and r.profile == 'full':
            unrecoverable = True                         # the Full archive's song is refused on restore: it is not a backup of it
            continue
        got = set(r.closure) & set(song.assets)
        if structural:
            fp = (r.fps or {}).get(song.song_id)
            if fp is None:
                continue                                 # evidence that binds no structure proves nothing about it
            if fp[0] != song.playback_fp:
                changed = True                           # same revision, different structure or metadata
                continue
            play_ok = play_digests <= set(r.closure)
            edit_ok = (r.profile == 'full' and fp[1] is not None and fp[1] == song.editable_fp
                       and full_digests <= set(r.closure))
        else:
            play_ok = play_digests <= got
            edit_ok = set(song.assets) <= got
        held |= got
        if play_ok and play_rid is None:
            play_rid = r.receipt_id
        if edit_ok and edit_rid is None:
            edit_rid = r.receipt_id
        if play_ok and by_profile.get(r.profile) is None:
            by_profile[r.profile] = r.receipt_id
        # a receipt that genuinely covers more is never displaced by one that merely holds more digests (T4 F03): completeness, then
        # playback, then editing, then size. Evidence is still never combined.
        rank = (play_ok and (edit_ok or not (needs_editable or song.provenance_bound)), play_ok, edit_ok, len(got))
        if best is None or rank > best[0]:
            best = (rank, r.receipt_id, got, play_ok, edit_ok)
    if best is None:
        return {'state': CHANGED if changed else NOT_BACKED_UP, 'receipt': None,
                'unbacked_roles': _unbacked(False, False, needs_editable, _timing_missing(song, False, False), song.provenance_bound),
                'covers_editing': not needs_editable, 'unrecoverable': unrecoverable,
                'covered': frozenset(), 'covered_any': frozenset(held),
                'playback_receipt': play_rid, 'editing_receipt': edit_rid, 'by_profile': by_profile}
    _, rid, covered, play_ok, edit_ok = best
    unbacked = _unbacked(play_ok, edit_ok, needs_editable, _timing_missing(song, play_ok, edit_ok), song.provenance_bound)
    state = BACKED_UP if not unbacked else PARTLY_BACKED_UP if covered else CHANGED if changed else NOT_BACKED_UP
    return {'state': state, 'receipt': rid, 'unbacked_roles': unbacked,
            'covers_editing': EDITABLE not in unbacked, 'unrecoverable': unrecoverable,
            'covered': frozenset(covered), 'covered_any': frozenset(held),
            'playback_receipt': play_rid, 'editing_receipt': edit_rid, 'by_profile': by_profile}


TIMING = 'timing'


def _timing_missing(song: SongEntry, play_ok: bool, edit_ok: bool) -> bool:
    """True when a timing OBLIGATION is not met by the best receipt: the scope's pinned documents without playback coverage, or the editable
    timing state (observations, candidates, working association, unpinned revisions) without editable coverage. A song whose timing is
    only what its playback scope needs is fully covered by complete Performance evidence."""
    return (bool(song.playback_timing) and not play_ok) or (bool(song.editable_digests) and not edit_ok)


PROVENANCE = 'provenance'


def _unbacked(play_ok: bool, edit_ok: bool, needs_editable: bool, timing_missing: bool = False, provenance_bound: bool = False) -> tuple:
    """Roles no verified backup reconstructs. The structural fingerprints carry the timing component (V4T T4), so a receipt that does not bind
    the song's timing state cannot establish `play_ok` or `edit_ok`; the TIMING role names that an actual timing obligation is unmet."""
    return tuple(r for r, missing in ((EDITABLE, needs_editable and not edit_ok), (PLAYBACK, not play_ok),
                                      (TIMING, timing_missing),
                                      (PROVENANCE, provenance_bound and not edit_ok and not needs_editable)) if missing)


def song_states(inv: Inventory, song: SongEntry) -> tuple:
    out = list(protections(inv, song))
    if song.kept_for_editing:
        out.append(KEPT)
    if song.archived:
        out.append(ARCHIVED)
        return tuple(out)
    cov = coverage(inv, song)
    out.append(cov['state'])
    if not protections(inv, song):
        out.append(ELIGIBLE)
    return tuple(out)


def from_library(lib, *, revision: int, sizes: Mapping[str, int], category: str = 'created',
                 roles: Mapping[str, str] | None = None, current: str | None = None, previous: str | None = None,
                 pinned=(), in_use=(), kept=(), created=(), receipts=(), disposable_drafts=()) -> Inventory:
    """Adapt the domain `Library` (V1) to an inventory: stored assets are keyed by CONTENT digest, so two assets
    with the same digest are one stored object, and a song's assets are the digests its revisions and draft use.
    `sizes` (asset id -> physical bytes) and the retention facts come from the appliance, not from a device."""
    roles = roles or {}
    by_id = {a.asset_id: a for a in lib.assets}
    key = lambda aid: f'{by_id[aid].digest.algorithm}:{by_id[aid].digest.value}'
    stored = {}
    for aid, a in by_id.items():
        stored.setdefault(key(aid), StoredAsset(key(aid), int(sizes.get(aid, 0)), category))
    songs = []
    for s in lib.songs:
        ids = {l.asset_id for r in s.revisions for c in r.cues for l in c.layers}
        songs.append(SongEntry(s.song_id, s.label or s.song_id, len(s.revisions),
                               {key(i): roles.get(i, PLAYBACK) for i in ids},
                               any(roles.get(i) == EDITABLE for i in ids) or s.song_id in created, s.song_id in kept,
                               s.song_id in pinned, s.song_id in in_use))
    drafts = []
    for s in lib.songs:
        if s.draft is not None:
            ids = {l.asset_id for c in s.draft.cues for l in c.layers}
            drafts.append(DraftEntry(f'{s.song_id}-draft', f'{s.label or s.song_id} (draft)',
                                     {key(i): roles.get(i, EDITABLE) for i in ids}, s.song_id in disposable_drafts))
    sls = [SetlistEntry(x.setlist_id, x.label, tuple(x.songs),
                        CURRENT if x.setlist_id == current else PREVIOUS if x.setlist_id == previous else None)
           for x in lib.setlists]
    return Inventory(revision, stored, tuple(songs), tuple(sls), tuple(drafts), tuple(receipts))
