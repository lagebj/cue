"""The durable musical library (ADR 0036, ADR 0020; V4.2): one owner process, one atomically committed catalog,
immutable published builds, a separate atomic selection, explicit pending transaction intents.

Separation (never conflated): A retained library (`catalog.json`), B published immutable builds (`builds/`), C/D active
and previous selection (`selection.json`), E pending intents (`pending/`). Publication never activates; activation
never deletes; recovery never deletes committed content; collection removes only objects that no root names, and only
when every root is understood.

Synchronisation: one RLock per store (operations are serialised), plus the shared storage `writers` mutex (store
transactions and an attached cache writer are serialised), plus a process-level `flock`. All of this is blocking I/O
for management operations only: never GO, STOP, navigation, HID, nor under the application arbitration lock. Reads for
inspection come from an immutable in-memory `Snapshot`, which does no I/O."""
import errno
import fcntl
import os
import threading
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Callable

from .. import normalization as N
from ..domain.model import (Asset, ContentDigest, DomainError, Library, Termination, bad_id, id_violations,
                            label_violations, validate_build)
from ..domain.profiles import selected_build_readiness
from ..storage.ledger import Request
from . import errors as E
from . import fsio
from . import layout as L
from . import schema as S
from .errors import Problem, StoreError
from .objects import ObjectStore
from .shared import Admission, SharedStorage

READY, DEGRADED, UNAVAILABLE = 'ready', 'degraded', 'unavailable'
SLACK = 16 << 10          # metadata growth the estimate may not foresee; refined and `expand`ed once sizes are known


@dataclass(frozen=True)
class AssetSource:
    """Audio to retain: a regular file path or a binary stream, its exact size, a label for people (never a path)."""
    source: object
    size: int
    label: str
    asset_id: str | None = None
    expected_digest: str | None = None


@dataclass(frozen=True)
class CuePlan:
    song_id: str
    cue_id: str
    label: str | None
    digest: str
    path: str
    gain_db: float


@dataclass(frozen=True)
class Snapshot:
    """Everything a read-only inspection needs, immutable and in memory."""
    store_id: str | None
    state: str
    revision: int                  # generation + selection sequence: ONE monotonic domain revision (each durable commit adds 1)
    generation: int
    selection_seq: int
    library: Library | None
    objects: object
    builds: tuple
    pins: tuple
    extensions: object
    active: str | None
    previous: str | None
    pending: tuple
    problems: tuple
    roots: object                  # digest -> tuple of root names (derived, never stored)
    playback: object = field(default_factory=lambda: MappingProxyType({}))   # build_id -> (supported, reasons)
    build_songs: object = field(default_factory=lambda: MappingProxyType({}))  # build_id -> pinned song ids, in order


@dataclass
class Report:
    staging_removed: int = 0
    intents_cleared: int = 0
    builds_removed: int = 0
    objects_removed: int = 0
    bytes_freed: int = 0
    collection_refused: str | None = None
    problems: tuple = ()

    def as_dict(self):
        return {'staging_removed': self.staging_removed, 'intents_cleared': self.intents_cleared,
                'builds_removed': self.builds_removed, 'objects_removed': self.objects_removed,
                'bytes_freed': self.bytes_freed, 'collection_refused': self.collection_refused,
                'problems': [p.as_dict() for p in self.problems]}


def derive_roots(cat: S.Catalog, sel: S.Selection | None, intents=()) -> dict:
    """digest -> sorted tuple of the roots that retain it. DERIVED from committed metadata on every call; nothing is a
    stored counter. Roots: every library asset, every retained song (published revisions and drafts, whether or not
    any setlist names it), every published build, the active and previous selections, pins, retention extensions and
    pending transactions."""
    refs: dict = {}

    def add(d, why):
        refs.setdefault(d, set()).add(why)
    lib = cat.library
    by_id = {a.asset_id: a for a in lib.assets}
    for a in lib.assets:
        add(a.digest.value, f'asset:{a.asset_id}')
    for s in lib.songs:
        cues = [c for r in s.revisions for c in r.cues] + (list(s.draft.cues) if s.draft else [])
        for aid in {l.asset_id for c in cues for l in c.layers}:
            add(by_id[aid].digest.value, f'song:{s.song_id}')
    for b in cat.builds:
        for d in b.digests:
            add(d, f'build:{b.build_id}')
    for role in ('active', 'previous'):
        rec = cat.build(getattr(sel, role, None)) if sel else None
        for d in (rec.digests if rec else ()):
            add(d, role)
    for d in cat.pins:
        add(d, 'pin')
    for kind, ids in cat.extensions.items():
        for i, ds in ids.items():
            for d in ds:
                add(d, f'{kind}:{i}')
    for i in intents:
        for d in i.digests:
            add(d, f'pending:{i.txn}')
    return {d: tuple(sorted(v)) for d, v in refs.items()}


def playback_support(build) -> tuple:
    """What the EXISTING playback engine can play of a published build: only legacy cues (one finite layer, bus A).
    Anything else is reported, never flattened or approximated; composite scheduling is V5 (ADR 0019)."""
    reasons = []
    for e in build.entries:
        for c in e.revision.cues:
            if c.termination is not Termination.LEGACY and 'COMPOSITE_SCHEDULING_UNAVAILABLE' not in reasons:
                reasons.append('COMPOSITE_SCHEDULING_UNAVAILABLE')
    return (not reasons, tuple(reasons))


class Store:
    def __init__(self, root: str, shared: SharedStorage, fault=fsio.no_fault):
        self.root, self.shared, self.fault = root, shared, fault
        self.objects = ObjectStore(root, fault)
        self._mutex = threading.RLock()
        self._lock_fd: int | None = None
        self.state = UNAVAILABLE
        self.store_id: str | None = None
        self.catalog: S.Catalog | None = None
        self.selection: S.Selection | None = None
        self._problems: list = []
        self._intents: list = []
        self._snapshot: Snapshot | None = None
        self.report = Report()
        self.auto_collect = True
        self._support: dict = {}       # build_id -> (manifest sha256, playback support): immutable, so cacheable

    # -- paths -----------------------------------------------------------------------------------------------
    def _p(self, *parts) -> str:
        return os.path.join(self.root, *parts)

    # -- open, initialisation and recovery ------------------------------------------------------------------
    @classmethod
    def open(cls, root: str, shared: SharedStorage, *, create: bool = False, fault=fsio.no_fault) -> 'Store':
        """Open (and recover) the store at `root`. A directory Cue does not manage is never adopted (NOT_A_STORE);
        an unsupported or damaged store is returned in the `unavailable` state with its diagnostics and is not
        modified; another owner raises STORE_BUSY. `create=True` initialises a missing or empty root, idempotently."""
        root = os.path.abspath(root)
        st = cls(root, shared, fault)
        shared.claim('store', root)
        k = fsio.kind(root)
        if k not in (None, 'dir'):
            raise StoreError(E.UNSAFE_PATH, 'the store root is not a plain directory')
        marker = os.path.join(root, L.MARKER)
        if k is None or fsio.kind(marker) is None:
            if not create:
                raise StoreError(E.NOT_A_STORE, 'there is no initialised store here')
            st._initialise(k is None)
        shared.register('store', st.usage_by_category)
        st._attach()
        return st

    def _initialise(self, fresh: bool) -> None:
        """Create the layout; the marker is written LAST, so an interrupted initialisation is simply resumed. Only an
        empty directory, or one holding nothing but our own initial files, is ever initialised."""
        if fresh:
            os.makedirs(self.root, mode=0o700)
            fsio.fsync_dir(os.path.dirname(self.root))
        names = set(os.listdir(self.root))
        if not names <= set(L.TOP_LEVEL):
            raise StoreError(E.NOT_A_STORE, 'the directory holds files Cue does not manage; it is not adopted')
        for d in L.DIRS:
            p = self._p(d)
            if fsio.kind(p) is None:
                os.mkdir(p, 0o700)
            elif fsio.kind(p) != 'dir':
                raise StoreError(E.UNSAFE_PATH, f'{d} is not a plain directory')
        if any(os.listdir(self._p(d)) for d in (L.OBJECTS, L.BUILDS, L.PENDING)):
            raise StoreError(E.NOT_A_STORE, 'content without a marker is not adopted')
        self.fault('init.dirs')
        store_id = None
        if fsio.kind(self._p(L.CATALOG)) == 'file':           # a resumed initialisation keeps its identity
            try:
                doc = fsio.parse_json(fsio.read_bounded(self._p(L.CATALOG)))
                sid = doc.get('store_id')
                if L.is_uuid(sid):
                    S.decode_catalog(doc, sid)
                    store_id = sid
            except StoreError:
                pass
            if store_id is None:
                raise StoreError(E.NOT_A_STORE, 'an unrecognised catalog is present; the directory is not adopted')
        store_id = store_id or L.new_id()
        stg = self._p(L.STAGING)
        if fsio.kind(self._p(L.CATALOG)) is None:
            fsio.atomic_replace(self._p(L.CATALOG), S.encode_catalog(S.empty_catalog(store_id)), stg, self.fault,
                                'init.catalog')
        if fsio.kind(self._p(L.SELECTION)) is None:
            fsio.atomic_replace(self._p(L.SELECTION), S.encode_selection(S.Selection(store_id)), stg, self.fault,
                                'init.selection')
        marker = fsio.dumps({'format': L.FORMAT, 'kind': L.MARKER_KIND, 'store_id': store_id})
        fsio.atomic_replace(self._p(L.MARKER), marker, stg, self.fault, 'init.marker')

    def _attach(self) -> None:
        """Take ownership of an initialised store and bring it to a committed, understood state."""
        self.state, self._problems = UNAVAILABLE, []
        try:
            doc = fsio.parse_json(fsio.read_bounded(self._p(L.MARKER), 4096))
            S.check_format(doc, 'the store marker')
            if (set(doc) != {'format', 'kind', 'store_id'} or doc['kind'] != L.MARKER_KIND
                    or not L.is_uuid(doc['store_id'])):
                raise StoreError(E.NOT_A_STORE, 'the marker is not a Cue store marker')
            self.store_id = doc['store_id']
        except StoreError as e:
            if e.code == E.UNSUPPORTED_FORMAT:        # a newer store: preserved untouched, V1 workflow unaffected
                self._problems.append(Problem(E.CATALOG_UNSUPPORTED, 'marker', e.message))
                self._publish_snapshot()
                return
            if e.code == E.NOT_A_STORE:
                raise
            self._problems.append(Problem(E.MARKER_CORRUPT, 'marker', e.message))
            self._publish_snapshot()
            return
        for d in L.DIRS:                                       # layout safety: only plain directories
            k = fsio.kind(self._p(d))
            if k is None and d in (L.STAGING, L.PENDING):
                os.mkdir(self._p(d), 0o700)
            elif k != 'dir' and not (k is None and d in (L.STAGING, L.PENDING)):
                self._problems.append(Problem(E.UNSAFE_LAYOUT, d, 'not a plain directory'))
        if self._problems:
            self._publish_snapshot()
            return
        lock = self._p(L.LOCK)
        fd = os.open(lock, os.O_RDWR | os.O_CREAT | fsio.NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            raise StoreError(E.STORE_BUSY, 'another process owns this store') from None
        self._lock_fd = fd
        self._load_committed()
        if self.state != UNAVAILABLE:
            self.recover()
        else:
            self._publish_snapshot()

    def close(self) -> None:
        with self._mutex:
            if self._lock_fd is not None:
                os.close(self._lock_fd)
                self._lock_fd = None
            self.state = UNAVAILABLE

    def _load_committed(self) -> None:
        """Read catalog and selection from disk (strict). Sets state; never modifies anything."""
        self.catalog, self.selection = None, None
        self._problems = [p for p in self._problems if p.code in (E.UNSAFE_LAYOUT,)]
        try:
            self.catalog = S.decode_catalog(fsio.parse_json(fsio.read_bounded(self._p(L.CATALOG))), self.store_id)
        except FileNotFoundError:
            self._problems.append(Problem(E.CATALOG_CORRUPT, 'catalog', 'the catalog is missing'))
        except StoreError as e:
            code = E.CATALOG_UNSUPPORTED if e.code == E.UNSUPPORTED_FORMAT else E.CATALOG_CORRUPT
            self._problems.append(Problem(code, 'catalog', e.message))
        if self.catalog is None:
            self.state = UNAVAILABLE
            return
        try:
            self.selection = S.decode_selection(fsio.parse_json(fsio.read_bounded(self._p(L.SELECTION))), self.store_id)
        except FileNotFoundError:
            self._problems.append(Problem(E.SELECTION_CORRUPT, 'selection', 'the selection record is missing'))
        except StoreError as e:
            self._problems.append(Problem(E.SELECTION_CORRUPT, 'selection', e.message))
        self.state = READY

    def recover(self) -> Report:
        """Idempotent recovery to the last committed state. Distinguishes committed state from transaction residue:
        staging and uncommitted intents are discarded, a build file the catalog never named is removed, and objects
        that no root names are collected, but ONLY when every root is understood. It never deletes or recreates a
        catalog, a selection, a published build the catalog names, or an object some root retains."""
        with self._mutex, self.shared.writers:
            rep = Report()
            if self._lock_fd is None or self.catalog is None:
                rep.problems = tuple(self._problems)
                return rep
            self._load_committed()
            self._problems = [p for p in self._problems if p.code in (E.UNSAFE_LAYOUT, E.CATALOG_CORRUPT, E.SELECTION_CORRUPT,
                                                                       E.CATALOG_UNSUPPORTED)]
            if self.catalog is None:
                rep.problems = tuple(self._problems)
                self._publish_snapshot()
                return rep
            self._recover_pending(rep)
            self._recover_staging(rep)
            self._recover_builds(rep)
            self._structural_problems()
            self._collect_into(rep)
            self._state_from_problems()
            rep.problems = tuple(self._problems)
            self.report = rep
            self._publish_snapshot()
            self._collect_usage()
            return rep

    def _recover_pending(self, rep: Report) -> None:
        self._intents = []
        pdir = self._p(L.PENDING)
        for n in sorted(os.listdir(pdir)):
            p = os.path.join(pdir, n)
            try:
                if not n.endswith('.json') or not L.is_uuid(n[:-5]) or fsio.kind(p) != 'file':
                    raise StoreError(E.STORE_CORRUPT, 'unexpected entry')
                it = S.decode_intent(fsio.parse_json(fsio.read_bounded(p, 1 << 20)), self.store_id)
                if it.txn != n[:-5]:
                    raise StoreError(E.STORE_CORRUPT, 'intent name mismatch')
            except (StoreError, OSError) as e:      # unreadable: kept, reported, and it blocks collection
                self._problems.append(Problem(E.PENDING_UNREADABLE, n[:40], getattr(e, 'message', str(e))))
                continue
            committed = self._intent_committed(it)
            if not committed and it.kind == 'publish' and it.build_id and self.catalog.build(it.build_id) is None:
                b = self._p(L.BUILDS, it.build_id + '.json')
                if fsio.kind(b) == 'file':
                    os.unlink(b)
                    rep.builds_removed += 1
            try:
                os.unlink(p)
                rep.intents_cleared += 1
            except OSError as e:
                self._problems.append(Problem(E.CLEANUP_FAILED, 'pending', f'cannot clear an intent: {e.strerror}'))
        try:
            fsio.fsync_dir(pdir)
        except OSError:
            pass

    def _intent_committed(self, it: S.Intent) -> bool:
        if it.kind in ('commit', 'publish'):
            return self.catalog.generation > it.base_generation
        return bool(self.selection and self.selection.seq > it.base_seq)

    def _recover_staging(self, rep: Report) -> None:
        sdir = self._p(L.STAGING)
        for n in sorted(os.listdir(sdir)):
            rep.bytes_freed += fsio.physical_bytes(os.path.join(sdir, n))
            try:
                fsio.remove_tree(os.path.join(sdir, n))
                rep.staging_removed += 1
            except OSError as e:
                self._problems.append(Problem(E.CLEANUP_FAILED, 'staging', f'cannot remove residue: {e.strerror}'))

    def _recover_builds(self, rep: Report) -> None:
        named = {b.build_id for b in self.catalog.builds}
        bdir = self._p(L.BUILDS)
        for n in sorted(os.listdir(bdir)):
            p = os.path.join(bdir, n)
            if n.endswith('.json') and L.is_uuid(n[:-5]) and fsio.kind(p) == 'file':
                if n[:-5] not in named:       # written, never committed to the catalog: never visible, residue
                    rep.bytes_freed += fsio.physical_bytes(p)
                    os.unlink(p)
                    rep.builds_removed += 1
            else:
                self._problems.append(Problem(E.STRAY_ENTRY, f'builds/{n[:40]}', 'unexpected entry'))

    def _structural_problems(self) -> None:
        """Cheap checks only (no object hashing): build manifests against their records, the selection against the
        catalog, the existence and size of every retained object, and stray entries."""
        keep = (E.UNSAFE_LAYOUT, E.CATALOG_CORRUPT, E.SELECTION_CORRUPT, E.CATALOG_UNSUPPORTED, E.PENDING_UNREADABLE,
                E.STRAY_ENTRY, E.CLEANUP_FAILED)
        self._problems = [p for p in self._problems if p.code in keep]
        for rec in self.catalog.builds:
            pb, prob = self._load_build(rec.build_id)
            if prob is not None:
                self._problems.append(prob)
        sel = self.selection
        if sel:
            for role in ('active', 'previous'):
                bid = getattr(sel, role)
                if bid and self.catalog.build(bid) is None:
                    self._problems.append(Problem(E.SELECTION_DANGLING, role, 'names a build the catalog does not hold'))
        found, strays = self.objects.listing()
        for d, info in self.catalog.objects.items():
            if d not in found:
                self._problems.append(Problem(E.OBJECT_MISSING, d[:16], 'a retained object is missing'))
            elif found[d] != info.size:
                self._problems.append(Problem(E.OBJECT_SIZE, d[:16], 'a retained object has the wrong size'))
        for n in strays:
            self._problems.append(Problem(E.STRAY_ENTRY, f'objects/{n[:40]}', 'unexpected entry'))

    def _state_from_problems(self) -> None:
        self.state = DEGRADED if self._problems else READY

    def _collect_usage(self) -> None:
        if self.auto_collect:
            try:
                self.shared.collect()
            except OSError:
                pass

    # -- derived references and collection -----------------------------------------------------------------------
    def _understood(self) -> str | None:
        """None when every root is understood and collection is safe; otherwise the reason it is refused. A failure to
        understand a reference is never read as the absence of one."""
        if self.catalog is None or self.state == UNAVAILABLE:
            return 'the catalog is not available'
        if self.selection is None:
            return 'the selection is not readable'
        blocking = [p for p in self._problems if p.code in (E.PENDING_UNREADABLE, E.BUILD_CORRUPT, E.BUILD_MISSING,
                                                            E.SELECTION_DANGLING, E.SELECTION_CORRUPT,
                                                            E.UNSAFE_LAYOUT, E.CATALOG_CORRUPT, E.CATALOG_UNSUPPORTED)]
        return f'{blocking[0].code} {blocking[0].subject}' if blocking else None

    def references(self) -> dict:
        with self._mutex:
            return derive_roots(self.catalog, self.selection, self._intents) if self.catalog else {}

    def _collect_into(self, rep: Report) -> None:
        why = self._understood()
        if why:
            rep.collection_refused = why
            return
        refs = derive_roots(self.catalog, self.selection, self._intents)
        found, _ = self.objects.listing()
        for d in sorted(found):
            if d not in refs:
                rep.bytes_freed += self.objects.remove(d)
                rep.objects_removed += 1
        if rep.objects_removed:
            self.objects.sync()

    def collect(self) -> Report:
        """Technical housekeeping on demand: abandoned staging, uncommitted intents, uncommitted build files and objects
        proven unreferenced. Refuses (and removes nothing of the library) when any root is not understood. Retained
        musical content is never removed here; that is the explicit operator action of V4.3."""
        return self.recover()

    # -- snapshots -------------------------------------------------------------------------------------------------
    def snapshot(self) -> Snapshot:
        """The last committed view, immutable. A plain reference read: it takes no lock and does no I/O, so inspection
        never waits for a transaction that is hashing or writing."""
        return self._snapshot

    def _publish_snapshot(self) -> None:
        cat, sel = self.catalog, self.selection
        roots = MappingProxyType(derive_roots(cat, sel, self._intents)) if cat else MappingProxyType({})
        support, songs_of = {}, {}
        if cat is not None:
            for rec in cat.builds:
                hit = self._support.get(rec.build_id)
                if hit is None or hit[0] != rec.manifest_sha256:
                    pb, _ = self._load_build(rec.build_id)
                    if pb is None:
                        continue
                    hit = self._support[rec.build_id] = (rec.manifest_sha256, playback_support(pb.build),
                                                         tuple(e.song_id for e in pb.build.entries))
                support[rec.build_id], songs_of[rec.build_id] = hit[1], hit[2]
        self._snapshot = Snapshot(
            self.store_id, self.state, (cat.generation if cat else 0) + (sel.seq if sel else 0),
            cat.generation if cat else 0, sel.seq if sel else 0, cat.library if cat else None,
            cat.objects if cat else MappingProxyType({}), cat.builds if cat else (), cat.pins if cat else (),
            cat.extensions if cat else MappingProxyType({}), sel.active if sel else None, sel.previous if sel else None,
            tuple(i.txn for i in self._intents), tuple(self._problems), roots, MappingProxyType(support),
            MappingProxyType(songs_of))

    # -- readable published builds ---------------------------------------------------------------------------------
    def _load_build(self, build_id: str):
        """(PublishedBuild | None, Problem | None): the manifest read without following links, bounded, matched to the
        catalog's record by SHA-256 and size, validated by the domain model, and cross-checked with the record."""
        rec = self.catalog.build(build_id) if self.catalog else None
        if rec is None:
            return None, Problem(E.BUILD_MISSING, build_id[:36], 'unknown build')
        path = self._p(L.BUILDS, build_id + '.json')
        try:
            data = fsio.read_bounded(path)
        except FileNotFoundError:
            return None, Problem(E.BUILD_MISSING, build_id, 'the published build file is missing')
        except (StoreError, OSError) as e:
            return None, Problem(E.BUILD_CORRUPT, build_id, getattr(e, 'message', str(e)))
        if fsio.sha256_bytes(data) != rec.manifest_sha256 or len(data) != rec.manifest_bytes:
            return None, Problem(E.BUILD_CORRUPT, build_id, 'the published build does not match its recorded identity')
        try:
            pb = S.decode_build(fsio.parse_json(data), self.store_id, build_id)
        except StoreError as e:
            return None, Problem(E.BUILD_CORRUPT, build_id, e.message)
        want = tuple(sorted({a.digest.value for a in pb.build.assets}))
        if (want != rec.digests or pb.setlist_id != rec.setlist_id
                or any(self.catalog.objects[d].size != n for d, n in pb.objects.items() if d in self.catalog.objects)):
            return None, Problem(E.BUILD_CORRUPT, build_id, 'the published build disagrees with the catalog record')
        return S.PublishedBuild(pb.build_id, pb.setlist_id, pb.build, pb.gains, pb.policy, pb.objects,
                                pb.library_generation, rec.manifest_sha256, rec.manifest_bytes), None

    def published_build(self, build_id: str) -> S.PublishedBuild:
        with self._mutex:
            self._need_catalog()
            pb, prob = self._load_build(L.need_uuid(build_id))
            if pb is None:
                raise StoreError(E.BUILD_UNKNOWN if prob.code == E.BUILD_MISSING and self.catalog.build(build_id) is None
                                 else E.INTEGRITY_FAILED, prob.message or prob.code, {'problem': prob.code})
            return pb

    # -- guards -----------------------------------------------------------------------------------------------------
    def _need_catalog(self) -> None:
        if self.catalog is None or self.state == UNAVAILABLE or self._lock_fd is None:
            raise StoreError(E.STORE_UNAVAILABLE, 'the durable store is not available: '
                             + ('; '.join(f'{p.code} {p.subject}' for p in self._problems[:3]) or 'closed'),
                             {'problems': [p.as_dict() for p in self._problems[:8]]})

    def _need_selection(self) -> None:
        self._need_catalog()
        if self.selection is None:
            raise StoreError(E.STORE_UNAVAILABLE, 'the selection record is not readable; selection is refused until '
                             'it is restored', {'problems': [p.as_dict() for p in self._problems[:8]]})

    def _check_generation(self, expected) -> None:
        if expected is not None and expected != self.catalog.generation:
            raise StoreError(E.REVISION_CONFLICT, 'the library changed since it was read',
                             {'expected': expected, 'current': self.catalog.generation})

    # -- transaction plumbing ---------------------------------------------------------------------------------------
    def _intent_bytes(self, it: S.Intent) -> bytes:
        return S.encode_intent(it, self.store_id)

    def _write_intent(self, it: S.Intent, sdir: str, label: str) -> None:
        fsio.atomic_replace(self._p(L.PENDING, it.txn + '.json'), self._intent_bytes(it), sdir, self.fault, label)
        self._intents = [x for x in self._intents if x.txn != it.txn] + [it]

    def _clear_intent(self, txn: str) -> None:
        self.fault('intent.clearing')
        p = self._p(L.PENDING, txn + '.json')
        if fsio.kind(p) == 'file':
            os.unlink(p)
        fsio.fsync_dir(self._p(L.PENDING))
        self._intents = [x for x in self._intents if x.txn != txn]
        self.fault('intent.cleared')

    def _begin(self):
        txn = L.new_id()
        sdir = self._p(L.STAGING, txn)
        os.mkdir(sdir, 0o700)
        self.fault('staging.created')
        return txn, sdir

    def _end_staging(self, sdir: str) -> int:
        """Remove this transaction's staging; the bytes still on disk if that fails."""
        try:
            fsio.remove_tree(sdir)
            fsio.fsync_dir(self._p(L.STAGING))
            self.fault('staging.removed')
            return 0
        except OSError:
            return fsio.physical_bytes(sdir)

    def _failed_residue(self, txn: str, sdir: str, created: list, committed_digests=()) -> dict | None:
        """Best-effort cleanup after a failure, then the bytes truly left, by category (None: unknown, the whole
        admitted footprint stays accounted). Never touches anything a committed root retains."""
        try:
            leftover = {'temporary': 0, 'created': 0}
            self._intents = [x for x in self._intents if x.txn != txn]
            for p in (self._p(L.PENDING, txn + '.json'),):
                try:
                    if fsio.kind(p) == 'file':
                        os.unlink(p)
                except OSError:
                    leftover['temporary'] += fsio.physical_bytes(p)
            try:
                fsio.remove_tree(sdir)
            except OSError:
                pass
            leftover['temporary'] += fsio.physical_bytes(sdir)
            rooted = set(derive_roots(self.catalog, self.selection)) if self.catalog else set()
            for d in created:
                if d in rooted or d in committed_digests:
                    continue
                try:
                    self.objects.remove(d)
                except OSError:
                    pass
                leftover['created'] += fsio.physical_bytes(self.objects.path(d))
            return {k: v for k, v in leftover.items() if v}
        except OSError:
            return None

    def _wrap_oserror(self, e: OSError):
        if fsio.is_nospace(e):
            return StoreError(E.STORAGE_FULL, 'the filesystem is full; nothing was committed')
        return StoreError(E.STORE_CORRUPT, f'a filesystem operation failed: {e.strerror or e}')

    def _estimate_catalog(self, base_len: int, extra_entries: int) -> int:
        return base_len + 700 * extra_entries + SLACK

    # -- retaining assets and library edits ---------------------------------------------------------------------
    def commit_library(self, *, sources=(), edit: Callable | None = None, pins_add=(), pins_remove=(),
                       extensions=None, expected_generation: int | None = None, category: str = 'created',
                       max_object_bytes: int = L.MAX_OBJECT_BYTES) -> S.Catalog:
        """The one transaction that changes the retained library: retain audio (`sources`), apply a domain edit
        `edit(library, new_assets) -> library` (create, rename, publish a song revision, reorder a setlist, ... all through
        the domain model), pin or unpin digests, add or replace extension roots. Returns the new committed catalog.
        Atomic: the old catalog stays until one rename. Retaining audio here is the EXPLICIT act of keeping it; an
        ordinary USB import never calls this."""
        with self._mutex, self.shared.writers:
            self._need_catalog()
            cat = self.catalog
            self._check_generation(expected_generation)
            if not self.shared.ledger.policy.categories.get(category):
                raise StoreError(E.STORAGE_REFUSED, 'unknown storage category', {'reasons': ['CATEGORY_UNKNOWN']})
            srcs = self._plan_sources(sources, cat)
            novel = sum(L.alloc(s.size) for s in srcs if s.expected_digest is None or s.expected_digest not in cat.objects)
            old_cat = len(S.encode_catalog(cat))
            est_cat = self._estimate_catalog(old_cat, len(srcs) + 4)
            fin = novel + max(0, L.alloc(est_cat) - L.alloc(old_cat))
            req = Request(category, fin, fin + L.alloc(est_cat) + 4 * L.ALLOC_BLOCK, 'temporary')
            with Admission(self.shared, [req]) as adm:
                txn, sdir = self._begin()
                created: list = []
                committed = False
                try:
                    base = S.Intent(txn, 'commit', cat.generation, self.selection.seq if self.selection else 0)
                    self._write_intent(base, sdir, 'intent')
                    written = 0
                    staged = []
                    for k, s in enumerate(srcs):
                        def progress(total, final, _w=written, _req=adm.requests[0]):
                            adm.recheck(0, _req.peak_bytes - _w - total)
                        st = self.objects.ingest(s.source, sdir, f'obj-{k}', max_bytes=max_object_bytes,
                                                 expected_digest=s.expected_digest, expected_size=s.size,
                                                 on_progress=progress)
                        written += st.size
                        staged.append((s, st))
                    digests = tuple(sorted({st.digest for _, st in staged}))
                    self._write_intent(S.Intent(txn, 'commit', base.base_generation, base.base_seq, digests), sdir,
                                       'intent2')
                    adm.recheck(0, adm.requests[0].peak_bytes - written)
                    new_objects = {}
                    for s, st in staged:
                        res = self.objects.publish(st)
                        new_objects[st.digest] = (st.size, res)
                        if res != 'reused':
                            created.append(st.digest)
                    if staged:
                        self.objects.sync()
                    new_cat = self._assemble(cat, staged, edit, pins_add, pins_remove, extensions, category)
                    data = S.encode_catalog(new_cat)
                    need = max(0, L.alloc(len(data)) - L.alloc(old_cat))
                    peak_needed = novel + need + L.alloc(len(data)) + 4 * L.ALLOC_BLOCK
                    if novel + need > adm.requests[0].final_bytes or peak_needed > adm.requests[0].peak_bytes:
                        adm.expand(0, Request(category, novel + need, peak_needed, 'temporary'))   # explicit expansion
                    self.fault('catalog.before')
                    fsio.atomic_replace(self._p(L.CATALOG), data, sdir, self.fault, 'catalog')
                    committed = True
                    self.catalog = new_cat
                    self._clear_intent(txn)
                    left = self._end_staging(sdir)
                    actual = sum(L.alloc(sz) for d, (sz, r) in new_objects.items() if r != 'reused') + need
                    adm.finish([(actual, left)])
                except BaseException as e:
                    if committed:
                        # the rename happened: the new catalog IS the committed state, whatever failed afterwards
                        self._load_committed()
                        self._publish_snapshot()
                        if isinstance(e, Exception) and self.catalog and self.catalog.generation > cat.generation:
                            self._end_staging(sdir)
                            adm.finish([(0, fsio.physical_bytes(sdir))])
                            self._collect_usage()
                            return self.catalog
                    if isinstance(e, Exception):
                        res = self._failed_residue(txn, sdir, created)
                        adm.fail([res])
                        if isinstance(e, OSError):
                            raise self._wrap_oserror(e) from e
                    raise
            self._publish_snapshot()
            self._collect_usage()
            return self.catalog

    def _plan_sources(self, sources, cat: S.Catalog) -> list:
        out, ids = [], set()
        known = {a.asset_id for a in cat.library.assets}
        for s in sources:
            if not isinstance(s, AssetSource) or type(s.size) is not int or s.size < 0:
                raise StoreError(E.SOURCE_UNSAFE, 'an asset source needs its exact size')
            aid = s.asset_id or L.new_id()
            bad = id_violations(aid, 'asset', 'asset') + label_violations(s.label, 'label', 'asset', required=True)
            if s.expected_digest is not None:
                L.need_sha(s.expected_digest)
            if bad or aid in ids or aid in known:
                raise StoreError(E.INVALID_LIBRARY, 'invalid or duplicate asset identity or label',
                                 {'violations': [v.code for v in bad] or ['DUPLICATE_ID']})
            ids.add(aid)
            out.append(AssetSource(s.source, s.size, s.label, aid, s.expected_digest))
        return out

    def _assemble(self, cat: S.Catalog, staged, edit, pins_add, pins_remove, extensions, category) -> S.Catalog:
        lib = cat.library
        new_assets = []
        try:
            for s, st in staged:
                a = Asset(s.asset_id, s.label, ContentDigest('sha256', st.digest))
                lib = lib.with_asset(a)
                new_assets.append(a)
            if edit is not None:
                lib = edit(lib, tuple(new_assets))
        except DomainError as e:
            raise StoreError(E.INVALID_LIBRARY, 'the library change is invalid',
                             {'violations': [f'{v.code} {v.path}' for v in e.violations][:8]}) from e
        if not isinstance(lib, Library):
            raise StoreError(E.INVALID_LIBRARY, 'the edit must return a library')
        bad = lib.validate()
        if bad:
            raise StoreError(E.INVALID_LIBRARY, 'the library change is invalid',
                             {'violations': [f'{v.code} {v.path}' for v in bad][:8]})
        pins = (set(cat.pins) | set(pins_add)) - set(pins_remove)
        ext = {k: dict(v) for k, v in cat.extensions.items()}
        for (kind, ident), ds in (extensions or {}).items():
            if kind not in L.RESERVED_KINDS or bad_id(ident) or not isinstance(ds, (list, tuple)) \
                    or not all(L.is_sha(d) for d in ds):
                raise StoreError(E.INVALID_IDENTITY, 'an extension root is invalid')
            ext.setdefault(kind, {})[ident] = tuple(sorted(set(ds)))
        if not all(L.is_sha(d) for d in pins):
            raise StoreError(E.INVALID_IDENTITY, 'a pin is not a content identity')
        new = S.Catalog(cat.store_id, cat.generation + 1, lib, cat.objects, cat.builds, tuple(sorted(pins)),
                        MappingProxyType({k: MappingProxyType(v) for k, v in ext.items()}))
        sizes = {st.digest: st.size for _, st in staged}
        objects = {}
        for d in sorted(S.root_digests(new)):
            if d in cat.objects:
                objects[d] = cat.objects[d]
            elif d in sizes:
                objects[d] = S.ObjectInfo(sizes[d], category)
            else:
                raise StoreError(E.ASSET_UNKNOWN, 'a root names content that is not stored')
        return S.Catalog(new.store_id, new.generation, new.library, MappingProxyType(objects), new.builds, new.pins,
                         new.extensions)

    # -- publication ------------------------------------------------------------------------------------------------
    def publish_build(self, setlist_id: str, *, policy: N.NormalizationPolicy | None = None, decisions=None,
                      expected_generation: int | None = None, build_id: str | None = None) -> str:
        """Publish an immutable build of one retained setlist: resolve it, verify the complete closure (every object is
        read and hashed), pin one approved gain per asset, write the manifest once, commit the catalog. It does NOT
        activate, change the selection, start audio, mutate a published build or remove anything. Returns the build id."""
        with self._mutex, self.shared.writers:
            self._need_catalog()
            cat = self.catalog
            self._check_generation(expected_generation)
            bid = L.need_uuid(build_id) if build_id else L.new_id()
            if cat.build(bid) is not None or fsio.kind(self._p(L.BUILDS, bid + '.json')) is not None:
                raise StoreError(E.BUILD_EXISTS, 'a published build is immutable and its identity is taken')
            try:
                build = cat.library.resolve(setlist_id, bid)
            except DomainError as e:
                raise StoreError(E.INVALID_LIBRARY, 'the setlist cannot be published',
                                 {'violations': [f'{v.code} {v.path}' for v in e.violations][:8]}) from e
            bad = validate_build(build)
            if bad:
                raise StoreError(E.INVALID_LIBRARY, 'the resolved build is invalid',
                                 {'violations': [f'{v.code} {v.path}' for v in bad][:8]})
            digests = tuple(sorted({a.digest.value for a in build.assets}))
            problems = self._closure_problems(build, {d: cat.objects[d].size for d in digests})
            if problems:
                raise StoreError(E.INTEGRITY_FAILED, 'the asset closure is incomplete or damaged',
                                 {'problems': [p.as_dict() for p in problems[:8]]})
            gains, pol = self._pin_gains(build, policy, decisions)
            pb = S.PublishedBuild(bid, setlist_id, build, MappingProxyType(gains), pol,
                                  MappingProxyType({d: cat.objects[d].size for d in digests}), cat.generation + 1)
            data = S.encode_build(pb, self.store_id, S.snapshot_library(cat.library, build))
            rec = S.BuildRecord(bid, setlist_id, fsio.sha256_bytes(data), len(data), cat.generation + 1, digests)
            new_cat = S.Catalog(cat.store_id, cat.generation + 1, cat.library, cat.objects, cat.builds + (rec,),
                                cat.pins, cat.extensions)
            cdata = S.encode_catalog(new_cat)
            old_cat = len(S.encode_catalog(cat))
            cdelta = max(0, L.alloc(len(cdata)) - L.alloc(old_cat))
            reqs = [Request('published', L.alloc(len(data)), L.alloc(len(data)) + 2 * L.ALLOC_BLOCK, 'temporary'),
                    Request('created', cdelta, cdelta + L.alloc(len(cdata)) + 3 * L.ALLOC_BLOCK, 'temporary')]
            with Admission(self.shared, reqs) as adm:
                txn, sdir = self._begin()
                committed = False
                try:
                    it = S.Intent(txn, 'publish', cat.generation, self.selection.seq if self.selection else 0, digests, bid)
                    self._write_intent(it, sdir, 'intent')
                    adm.recheck(0, reqs[0].peak_bytes)
                    fsio.atomic_replace(self._p(L.BUILDS, bid + '.json'), data, sdir, self.fault, 'build', 0o444)
                    adm.recheck(1, reqs[1].peak_bytes)
                    self.fault('catalog.before')
                    fsio.atomic_replace(self._p(L.CATALOG), cdata, sdir, self.fault, 'catalog')
                    committed = True
                    self.catalog = new_cat
                    self._clear_intent(txn)
                    left = self._end_staging(sdir)
                    adm.finish([(L.alloc(len(data)), 0), (cdelta, left)])
                except BaseException as e:
                    if committed:
                        self._load_committed()
                        self._publish_snapshot()
                        if isinstance(e, Exception) and self.catalog and self.catalog.build(bid) is not None:
                            self._end_staging(sdir)
                            adm.finish([(L.alloc(len(data)), 0), (cdelta, fsio.physical_bytes(sdir))])
                            self._collect_usage()
                            return bid
                    if isinstance(e, Exception):
                        res = self._failed_residue(txn, sdir, [])
                        b = self._p(L.BUILDS, bid + '.json')
                        extra = {}
                        try:                                # never visible: the catalog does not name it
                            if self.catalog.build(bid) is None and fsio.kind(b) == 'file':
                                os.unlink(b)
                        except OSError:
                            extra = {'published': fsio.physical_bytes(b)}
                        adm.fail([extra, res])
                        if isinstance(e, OSError):
                            raise self._wrap_oserror(e) from e
                    raise
            self._publish_snapshot()
            self._collect_usage()
            return bid

    def _closure_problems(self, build, sizes: dict) -> list:
        out = []
        for d, size in sizes.items():
            code = self.objects.verify(d, size)
            if code:
                out.append(Problem(code, d[:16], 'required asset'))
        return out

    def _pin_gains(self, build, policy, decisions):
        """Pin the approved gain of every asset from decisions made by the EXISTING normalisation implementation. This
        method calculates nothing new: it records, and refuses a decision that is unplayable, belongs to other content,
        another policy revision, or is inconsistent with `normalization.compute_gain`."""
        pol = policy if policy is not None else N.NormalizationPolicy()
        bad = pol.problems()
        if bad:
            raise StoreError(E.GAIN_NOT_PLAYABLE, 'the normalisation policy is invalid', {'problems': bad[:3]})
        gains = {}
        if not pol.enabled:
            for a in build.assets:
                gains[a.asset_id] = S.PinnedGain(a.asset_id, a.digest.value, 'disabled', 0.0, 'off')
            return gains, S.PinnedPolicy(False, 'off')
        decisions = decisions or {}
        for a in build.assets:
            d = decisions.get(a.asset_id)
            if d is None or not d.playable or d.state is N.GainState.DISABLED or d.policy_revision != pol.revision:
                raise StoreError(E.GAIN_NOT_PLAYABLE, 'an asset has no approved playable gain under this policy',
                                 {'asset': a.asset_id, 'state': getattr(getattr(d, 'state', None), 'value', 'missing')})
            if d.state in (N.GainState.APPLIED, N.GainState.UNITY):
                if d.digest != a.digest.value:
                    raise StoreError(E.GAIN_NOT_PLAYABLE, 'a gain decision was measured on other content',
                                     {'asset': a.asset_id})
                try:
                    expect = N.compute_gain(d.lufs, d.true_peak_dbtp, pol, N.TRUE_PEAK_UNCERTAINTY_DB)
                except ValueError as e:
                    raise StoreError(E.GAIN_NOT_PLAYABLE, 'a gain decision has an invalid measurement',
                                     {'asset': a.asset_id}) from e
                if expect != d.gain_db:
                    raise StoreError(E.GAIN_NOT_PLAYABLE, 'a gain decision is inconsistent with the policy',
                                     {'asset': a.asset_id})
                g = S.PinnedGain(a.asset_id, a.digest.value, d.state.value, float(d.gain_db), d.policy_revision,
                                 pol.target_lufs, pol.true_peak_ceiling_dbtp, d.lufs, d.true_peak_dbtp,
                                 d.true_peak_bound_dbtp, d.method, d.tool)
            else:                                   # bypassed: unity, the ceiling is explicitly NOT verified
                g = S.PinnedGain(a.asset_id, a.digest.value, 'bypassed', 0.0, d.policy_revision)
            gains[a.asset_id] = g
        return gains, S.PinnedPolicy(True, pol.revision, pol.target_lufs, pol.true_peak_ceiling_dbtp)

    # -- selection ----------------------------------------------------------------------------------------------------
    @staticmethod
    def _idle(idle) -> bool:
        try:
            return (idle() if callable(idle) else idle) is True
        except Exception:
            return False

    def _validate_for_selection(self, build_id: str):
        """Everything ADR 0020 asks before a build may be selected: it exists, its manifest is intact and valid, its
        closure is complete, and every asset is read and hashed. Raises ACTIVATION_REFUSED with the stable reason."""
        pb, prob = self._load_build(build_id)
        if pb is None:
            raise StoreError(E.BUILD_UNKNOWN if prob.code == E.BUILD_MISSING and self.catalog.build(build_id) is None
                             else E.ACTIVATION_REFUSED, prob.message, {'reason': prob.code})
        present = {}
        for a in pb.build.assets:
            d = a.digest.value
            if self.objects.verify(d, pb.objects[d]) is None:
                present[a.asset_id] = a.digest
            elif fsio.kind(self.objects.path(d)) == 'file':
                try:
                    present[a.asset_id] = ContentDigest('sha256', fsio.sha256_path(self.objects.path(d))[0])
                except (OSError, StoreError):
                    pass
        ready = selected_build_readiness(pb.build, present)
        if not ready.ready:
            raise StoreError(E.ACTIVATION_REFUSED, f'the build cannot be selected: {ready.reason}',
                             {'reason': ready.reason, 'assets': list(ready.detail)[:8]})
        return pb

    def _commit_selection(self, kind: str, new: S.Selection, build_id: str, digests, idle) -> None:
        sel = self.selection
        req = Request('created', 0, 3 * L.ALLOC_BLOCK + L.alloc(len(S.encode_selection(new))), 'temporary')
        with Admission(self.shared, [req]) as adm:
            txn, sdir = self._begin()
            committed = False
            try:
                it = S.Intent(txn, kind, self.catalog.generation, sel.seq, tuple(sorted(digests)), build_id)
                self._write_intent(it, sdir, 'intent')
                adm.recheck(0, req.peak_bytes)
                if not self._idle(idle):
                    raise StoreError(E.NOT_IDLE, 'selection is refused while a cue is playing or the state is unknown')
                self.fault('selection.before')
                fsio.atomic_replace(self._p(L.SELECTION), S.encode_selection(new), sdir, self.fault, 'selection')
                committed = True
                self.selection = new
                self._clear_intent(txn)
                left = self._end_staging(sdir)
                adm.finish([(0, left)])
            except BaseException as e:
                if committed and isinstance(e, Exception):
                    self._load_committed()
                    self._end_staging(sdir)
                    adm.finish([(0, fsio.physical_bytes(sdir))])
                elif isinstance(e, Exception):
                    adm.fail([self._failed_residue(txn, sdir, [])])
                    if isinstance(e, OSError):
                        raise self._wrap_oserror(e) from e
                    raise
                else:
                    raise

    def activate(self, build_id: str, *, idle) -> dict:
        """Explicit, idle-only selection of a published build. Verifies the complete closure (reads every asset), then
        commits active and previous in ONE atomic replacement. Starts no audio. The result says whether the EXISTING
        playback engine can play the build; selection is valid either way and nothing is approximated."""
        with self._mutex, self.shared.writers:
            self._need_selection()
            bid = L.need_uuid(build_id)
            if not self._idle(idle):
                raise StoreError(E.NOT_IDLE, 'activation is refused while a cue is playing or the state is unknown')
            sel = self.selection
            if sel.active == bid:
                raise StoreError(E.ALREADY_ACTIVE, 'this build is already the active performance')
            pb = self._validate_for_selection(bid)
            new = S.Selection(self.store_id, sel.seq + 1, bid, sel.active)
            self._commit_selection('activate', new, bid, [a.digest.value for a in pb.build.assets], idle)
            self._publish_snapshot()
            self._collect_usage()
            ok, why = playback_support(pb.build)
            return {'active': bid, 'previous': new.previous, 'playback_supported': ok, 'playback_reasons': list(why),
                    'audio_started': False}

    def rollback(self, *, idle) -> dict:
        """Explicit, idle-only return to the previous performance: the same verification as activation, then an atomic
        swap of active and previous. Refuses visibly when there is no previous or it is no longer valid. Preserves the
        retained library and every published build. Starts no audio."""
        with self._mutex, self.shared.writers:
            self._need_selection()
            if not self._idle(idle):
                raise StoreError(E.NOT_IDLE, 'rollback is refused while a cue is playing or the state is unknown')
            sel = self.selection
            if not sel.previous:
                raise StoreError(E.NO_PREVIOUS, 'there is no previous performance to return to')
            pb = self._validate_for_selection(sel.previous)
            new = S.Selection(self.store_id, sel.seq + 1, sel.previous, sel.active)
            self._commit_selection('rollback', new, sel.previous, [a.digest.value for a in pb.build.assets], idle)
            self._publish_snapshot()
            self._collect_usage()
            ok, why = playback_support(pb.build)
            return {'active': new.active, 'previous': new.previous, 'playback_supported': ok,
                    'playback_reasons': list(why), 'audio_started': False}

    def playback_plan(self, build_id: str | None = None) -> tuple:
        """The cues of the active (or a named) build as the existing engine would play them: object path and pinned
        gain, in build order. Refuses (PLAYBACK_UNSUPPORTED) any build with cues the engine cannot play; never
        flattens or approximates. No hashing and no audio: the closure was verified at activation. The pinned gain is
        read, never recomputed, so it does not depend on the current configuration, a tool version or a USB stick."""
        with self._mutex:
            self._need_catalog()
            bid = build_id or (self.selection.active if self.selection else None)
            if bid is None:
                raise StoreError(E.BUILD_UNKNOWN, 'no performance is selected')
            pb = self.published_build(bid)
            ok, why = playback_support(pb.build)
            if not ok:
                raise StoreError(E.PLAYBACK_UNSUPPORTED, 'the build uses cue forms the playback engine cannot play',
                                 {'reasons': list(why)})
            by_id = {a.asset_id: a for a in pb.build.assets}
            plan = []
            for e in pb.build.entries:
                for c in e.revision.cues:
                    a = by_id[c.layers[0].asset_id]
                    plan.append(CuePlan(e.song_id, c.cue_id, c.label, a.digest.value, self.objects.path(a.digest.value),
                                        pb.gains[a.asset_id].gain_db))
            return tuple(plan)

    # -- verification and usage ------------------------------------------------------------------------------------
    def verify(self) -> list:
        """Explicit full integrity check: hashes every retained object and re-reads every published build. For
        management and recovery diagnostics; never on a playback path. Returns a list of Problem."""
        with self._mutex:
            if self.catalog is None:
                return list(self._problems)
            out = [p for p in self._problems if p.code in (E.UNSAFE_LAYOUT, E.CATALOG_CORRUPT, E.SELECTION_CORRUPT,
                                                           E.PENDING_UNREADABLE, E.STRAY_ENTRY)]
            for rec in self.catalog.builds:
                _, prob = self._load_build(rec.build_id)
                if prob:
                    out.append(prob)
            if self.selection:
                for role in ('active', 'previous'):
                    bid = getattr(self.selection, role)
                    if bid and self.catalog.build(bid) is None:
                        out.append(Problem(E.SELECTION_DANGLING, role, 'names a build the catalog does not hold'))
            for d, info in sorted(self.catalog.objects.items()):
                code = self.objects.verify(d, info.size)
                if code:
                    out.append(Problem(code, d[:16], 'retained object'))
            return out

    def usage_by_category(self) -> dict:
        """Physical (allocated) bytes under the store root by storage category: objects in their recorded category,
        published builds as `published`, staging and pending as `temporary`, other metadata as `created`. Collector
        side only (walks the tree); every byte is reported once."""
        out: dict = {}

        def add(c, n):
            out[c] = out.get(c, 0) + n
        cat = self.catalog
        try:
            for n in os.listdir(self._p(L.OBJECTS)):
                info = cat.objects.get(n) if cat else None
                add(info.category if info else 'created', fsio.physical_bytes(self._p(L.OBJECTS, n)))
            add('published', fsio.physical_bytes(self._p(L.BUILDS)))
            add('temporary', fsio.physical_bytes(self._p(L.STAGING)) + fsio.physical_bytes(self._p(L.PENDING)))
            for n in (L.MARKER, L.CATALOG, L.SELECTION, L.LOCK):
                add('created', fsio.physical_bytes(self._p(n)))
            add('created', fsio.physical_bytes(self._p(L.OBJECTS)) - sum(
                fsio.physical_bytes(self._p(L.OBJECTS, n)) for n in os.listdir(self._p(L.OBJECTS))) + 0)
            add('created', os.lstat(self.root).st_blocks * 512)
        except FileNotFoundError:
            pass
        return out
