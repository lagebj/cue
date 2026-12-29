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
import fcntl
import io
import os
import threading
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Callable

from .. import normalization as N
from ..domain import capabilities as CAP
from ..domain import timing as T
from ..domain.model import (Asset, ContentDigest, DomainError, Library, Termination, bad_id, id_violations,
                            label_violations, validate_build)
from ..domain.profiles import selected_build_readiness
from ..archive import viability as V
from ..storage.ledger import Request
from . import errors as E
from . import evidence as EV
from . import fsio
from . import layout as L
from . import schema as S
from . import timing_records as TR
from .errors import Problem, StoreError
from .objects import ObjectStore
from .shared import Admission, SharedStorage
from .timing_ops import TimingOps
from .timing_pins import TimingPins


READY, DEGRADED, UNAVAILABLE = 'ready', 'degraded', 'unavailable'


class _Uncertain(Exception):
    """Internal: the commit point was passed but durability is not confirmed (see `Store._commit_point`)."""

    def __init__(self, cu):
        self.cu = cu
        super().__init__(str(cu))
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
    readiness: object = field(default_factory=lambda: MappingProxyType({}))   # build_id -> (state, reasons)
    unreconciled: bool = False     # a commit whose outcome or durability is not yet confirmed (see `reconcile`)
    receipts: tuple = ()           # backup receipts (V4.3); a receipt whose durability is unconfirmed reads 'unverified'
    restores: tuple = ()
    tombstones: tuple = ()         # only EFFECTIVE ones (the catalog reached their generation)
    evidence_seq: int = 0
    timing: object = None          # TR.TimingCatalog once timing is enabled (format 2), else None
    build_capabilities: object = field(default_factory=lambda: MappingProxyType({}))   # build_id -> (unsupported required capabilities, pinned timing revisions)
    build_timing: object = field(default_factory=lambda: MappingProxyType({}))   # build_id -> ({song_id: song revision_id}, pins) for builds that PIN timing (T4)
    build_provenance: object = field(default_factory=lambda: MappingProxyType({}))   # build_id -> (provenance names, has reserved metadata) (T5 F01)
    evidence_history: str = 'complete'   # F15: 'complete' | 'unreadable' (a document, entry or the directory cannot be read) | 'unconfirmed' (a tombstone not confirmed durable)


@dataclass
class Report:
    staging_removed: int = 0
    intents_cleared: int = 0
    builds_removed: int = 0
    objects_removed: int = 0
    bytes_freed: int = 0
    collection_refused: str | None = None
    cleanup_refused: str | None = None    # why NO destructive cleanup ran (roots not understood, uncertain commit)
    evidence_preserved: int = 0           # intents and staging directories deliberately kept as evidence
    problems: tuple = ()

    def as_dict(self):
        return {'staging_removed': self.staging_removed, 'intents_cleared': self.intents_cleared,
                'builds_removed': self.builds_removed, 'objects_removed': self.objects_removed,
                'bytes_freed': self.bytes_freed, 'collection_refused': self.collection_refused,
                'cleanup_refused': self.cleanup_refused, 'evidence_preserved': self.evidence_preserved,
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
    if cat.timing is not None:             # ADR 0043 7: every retained timing record is a root of its documents; never auto-collected
        for sid, ts in cat.timing.songs.items():
            for o in ts.observations:
                add(o.digest, f'timing-observation:{sid}')
            for c in ts.candidates:
                add(c.digest, f'timing-candidate:{sid}')
            for r in ts.revisions:
                add(r.profile_digest, f'timing-profile:{sid}')
                add(r.revision_digest, f'timing-revision:{sid}')
    for i in intents:
        for d in i.digests:
            add(d, f'pending:{i.txn}')
    return {d: tuple(sorted(v)) for d, v in refs.items()}


def playback_support(build, required=()) -> tuple:
    """What the EXISTING playback engine can play of a published build: only legacy cues (one finite layer, bus A).
    Anything else is reported, never flattened or approximated; composite scheduling is V5 (ADR 0019). A required
    capability this release cannot provide (stated by the build, for example one restored from a newer release's archive)
    is never ignored: the build is not playable and the reason names it (F03)."""
    reasons = []
    if CAP.unsupported(required) and any(c not in ('composite_scheduling', 'bus_routing', 'sustained_layers')
                                         for c in CAP.unsupported(required)):
        reasons.append('CAPABILITY_UNSUPPORTED')
    for e in build.entries:
        for c in e.revision.cues:
            if c.termination is not Termination.LEGACY and 'COMPOSITE_SCHEDULING_UNAVAILABLE' not in reasons:
                reasons.append('COMPOSITE_SCHEDULING_UNAVAILABLE')
    return (not reasons, tuple(reasons))


class Store(TimingOps, TimingPins):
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
        self._uncertain: dict | None = None    # a commit that may have happened and is not yet reconciled
        self._prepared: dict = {}              # build_id -> PublishedBuild verified in THIS session (closure hashed)
        self._damaged: dict = {}               # build_id -> tuple(problem codes) found by inspection or verification
        self._bad_digests: dict = {}           # content digest -> problem code: integrity is a property of CONTENT
        self._pending_obs: dict = {}           # observations made during planning, flushed before any decision
        self._unverifiable: dict = {}          # build_id -> reasons: verification could not be performed
        self._evidence: dict = {}              # id -> Receipt | RestoreRecord | Tombstone (history; never a retention root)
        self._intent_raw: dict = {}            # txn -> the exact bytes of the intent as last validated or written by this store (F14)
        self._durable_residue: set = set()     # txns whose commit was CONFIRMED durable but whose intent could not be cleared (resolved residue)
        self._evidence_dir_missing = False
        self._evidence_unreadable: int = 0     # F15: evidence entries that could not be read at the last load (never silently cleared)
        self._evidence_uncertain: set = set()  # ids visible but not confirmed durable: never count as coverage
        self._active_exports: dict = {}        # txn -> receipt id of an export running in THIS process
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
            fsio.replace_noncommit(self._p(L.CATALOG), S.encode_catalog(S.empty_catalog(store_id)), stg, self.fault,
                                   'init.catalog')
        if fsio.kind(self._p(L.SELECTION)) is None:
            fsio.replace_noncommit(self._p(L.SELECTION), S.encode_selection(S.Selection(store_id)), stg, self.fault,
                                   'init.selection')
        marker = fsio.dumps({'format': L.FORMAT, 'kind': L.MARKER_KIND, 'store_id': store_id})
        fsio.replace_noncommit(self._p(L.MARKER), marker, stg, self.fault, 'init.marker')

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
            if k is None and d in (L.STAGING, L.PENDING, L.RECEIPTS):
                if d == L.RECEIPTS:
                    self._evidence_dir_missing = True          # F17: a recreated directory is never an empty HISTORY
                os.mkdir(self._p(d), 0o700)
            elif k != 'dir' and not (k is None and d in (L.STAGING, L.PENDING, L.RECEIPTS)):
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
        """Idempotent recovery to the last committed state, in explicit phases (ADR 0036: unknown is never absent):

        1. inspect authoritative metadata and transaction evidence, read-only;
        2. establish which retention roots are understood;
        3. decide what is demonstrably abandoned technical residue (the transaction intents are the proof);
        4. perform ONLY that cleanup, and none at all while a root is not understood or a commit is unreconciled;
        5. reconcile storage usage and publish the diagnostic state.

        It never deletes or recreates a catalog, a selection, a published build the catalog (or a selection) names, an
        object any root retains, or an intent while roots are not understood: that is evidence."""
        with self._mutex, self.shared.writers:
            rep = Report()
            if self._lock_fd is None or self.catalog is None:
                rep.problems = tuple(self._problems)
                return rep
            self._load_committed()                                              # 1. inspect (read-only)
            if self.catalog is None:
                rep.problems = tuple(self._problems)
                self._publish_snapshot()
                return rep
            self._read_intents()
            self._derive_uncertainty()
            if self._uncertain:
                self._problems.append(Problem(E.COMMIT_UNCONFIRMED, self._uncertain.get('label', ''),
                                              'a commit is visible but its durability is not confirmed'))
            self._structural_problems()
            why_roots = self._understood()                                      # 2. roots
            why_objects = self._objects_not_understood()
            if self._uncertain:                                                 # 3-4. decide and clean
                rep.cleanup_refused = 'a commit outcome is not reconciled'
                rep.collection_refused = rep.cleanup_refused
                rep.evidence_preserved = len(os.listdir(self._p(L.PENDING))) + len(os.listdir(self._p(L.STAGING)))
            elif why_roots:
                rep.cleanup_refused = rep.collection_refused = why_roots
                rep.evidence_preserved = len(os.listdir(self._p(L.PENDING))) + len(os.listdir(self._p(L.STAGING)))
            else:
                self._cleanup(rep, why_objects)
            self._collect_usage()                                               # 5. reconcile usage, publish
            self._state_from_problems()
            rep.problems = tuple(self._problems)
            self.report = rep
            self._publish_snapshot()
            return rep

    def _read_intents(self) -> None:
        """Decode every pending intent without touching it. An unreadable one stays, is reported and blocks cleanup."""
        self._intents = []
        self._intent_raw = {}
        pdir = self._p(L.PENDING)
        self._durable_residue &= {n[:-5] for n in os.listdir(pdir) if n.endswith('.json')}
        for n in sorted(os.listdir(pdir)):
            p = os.path.join(pdir, n)
            try:
                if not n.endswith('.json') or not L.is_uuid(n[:-5]) or fsio.kind(p) != 'file':
                    raise StoreError(E.STORE_CORRUPT, 'unexpected entry')
                raw = fsio.read_bounded(p, L.MAX_INTENT_BYTES)
                it = S.decode_intent(fsio.parse_json(raw), self.store_id)
                if it.txn != n[:-5]:
                    raise StoreError(E.STORE_CORRUPT, 'intent name mismatch')
                if it.kind in S.TIMING_INTENT_KINDS and self.catalog is not None and self.catalog.timing is None:
                    raise StoreError(E.STORE_CORRUPT, 'a timing transaction intent exists under a format 1 catalog')
            except (StoreError, OSError) as e:
                self._problems.append(Problem(E.PENDING_UNREADABLE, n[:40], getattr(e, 'message', str(e))))
                continue
            self._intents.append(it)
            self._intent_raw[it.txn] = raw

    def _derive_uncertainty(self) -> None:
        """Uncertainty is carried by EVIDENCE, not by the memory of a process. A pending intent whose effect is visible
        is a potentially committed transaction: the visible catalog or selection does not prove it is durable. Before
        any of its evidence may be cleared, the metadata directories are synchronised and that must succeed. If it
        fails the transaction stays unresolved: intent kept, cleanup refused, writes refused, until `reconcile()`."""
        visible = sorted((it for it in self._intents if self._intent_committed(it)), key=lambda i: i.txn)
        if not visible:
            return
        selection = any(it.kind in ('activate', 'rollback') for it in visible)
        if self._uncertain:                      # already unresolved: it must still describe EVERY outstanding intent
            if selection:
                self._uncertain['selection'] = True
            self._uncertain['txns'] = sorted(set(self._uncertain.get('txns', ())) | {it.txn for it in visible})
            return
        try:
            self._sync_metadata()
        except OSError as e:
            first = next((it for it in visible if it.kind in ('activate', 'rollback')), visible[0])
            self._uncertain = {'txn': first.txn, 'label': 'recovery.' + first.kind, 'kind': first.kind,
                               'cause': str(e), 'selection': selection, 'catalog': any(
                                   it.kind in ('commit', 'publish', 'archive') + S.TIMING_INTENT_KINDS for it in visible),
                               'txns': [it.txn for it in visible]}

    def _intent_committed(self, it: S.Intent) -> bool:
        if it.kind in ('commit', 'publish', 'archive') + S.TIMING_INTENT_KINDS:
            return self.catalog.generation > it.base_generation
        if it.kind == 'export':             # an export commits nothing to the catalog or the selection (V4.3)
            return False
        return bool(self.selection and self.selection.seq > it.base_seq)

    @staticmethod
    def _staged_manifest_name(build_id: str) -> str:
        return 'build-' + build_id + '.json'

    @staticmethod
    def _retained(outcome: str, nbytes: int) -> int:
        """Bytes of a rollback_manifest result that REMAIN on disk and so stay accounted: only for 'preserved' and 'failed'.
        'removed' and 'absent' leave nothing, whatever size was reported."""
        return nbytes if outcome in ('preserved', 'failed') else 0

    def _rollback_manifest(self, build_id: str, txn_dir: str) -> tuple:
        """THE one ownership-aware cleanup of a build manifest (P02), used by restoration rollback, publication rollback and
        crash recovery alike. A manifest is removed only when durable evidence proves the file CURRENTLY at the destination is
        the one this transaction created: its staged link in `txn_dir` and the destination are the same inode. A pathname, an
        intent naming it, an in-memory memory of having created something, or the manifest's absence from the catalog prove
        nothing. Anything else is preserved, reported once as UNEXPLAINED_MANIFEST and left in accounting; it is never removed
        automatically. Call before the transaction's staging is removed. Returns (outcome, bytes): for 'preserved' and
        'failed' the bytes still on disk (retained residue); for 'removed' the bytes reclaimed (crash recovery reports them); for
        'absent' zero. Callers account residue only through `_retained`."""
        final = self._p(L.BUILDS, build_id + '.json')
        if fsio.kind(final) != 'file':
            return 'absent', 0
        if self.catalog is not None and self.catalog.build(build_id) is not None:
            return 'preserved', fsio.physical_bytes(final)          # a committed manifest is never a rollback candidate
        if fsio.same_file(final, os.path.join(txn_dir, self._staged_manifest_name(build_id))):
            n = fsio.physical_bytes(final)
            try:
                os.unlink(final)
                return 'removed', n
            except OSError as e:
                self._cleanup_failed('builds', e)
                return 'failed', n
        code = f'builds/{build_id}'
        if not any(p.code == E.UNEXPLAINED_MANIFEST and p.subject == code for p in self._problems):
            self._problems.append(Problem(E.UNEXPLAINED_MANIFEST, code,
                                          'a manifest a transaction intended to create is present without proof that the '
                                          'transaction created it; kept, accounted, never removed automatically'))
        return 'preserved', fsio.physical_bytes(final)

    def _selection_names(self, build_id: str) -> bool:
        return bool(self.selection and build_id in (self.selection.active, self.selection.previous))

    def _cleanup_failed(self, what: str, e: OSError) -> None:
        self._problems.append(Problem(E.CLEANUP_FAILED, what, f'cannot remove residue: {e.strerror or e}'))

    def _cleanup(self, rep: Report, why_objects: str | None) -> None:
        """Only reached when every root is understood and no commit is unreconciled. Bytes are reported as freed only
        after they were; a failure stays visible (CLEANUP_FAILED), accounted and retried by the next recovery."""
        # intents are the proof of what is abandoned: a publication that never reached the catalog leaves its manifest
        for it in list(self._intents):
            if it.txn in self._active_exports:          # an export running in this process: its protection stays
                continue
            if (not self._intent_committed(it) and it.kind in ('publish', 'commit') and it.build_id
                    and self.catalog.build(it.build_id) is None and not self._selection_names(it.build_id)):
                outcome, n = self._rollback_manifest(it.build_id, self._p(L.STAGING, it.txn))
                if outcome == 'removed':
                    rep.builds_removed += 1
                    rep.bytes_freed += n
                elif outcome == 'preserved':
                    rep.evidence_preserved += 1
                elif outcome == 'failed':
                    rep.evidence_preserved += 1
                    continue                                            # keep the intent: the evidence stays
            p = self._p(L.PENDING, it.txn + '.json')
            n = fsio.physical_bytes(p)
            try:
                os.unlink(p)
                rep.intents_cleared += 1
                rep.bytes_freed += n
                self._forget_intent(it.txn)
            except FileNotFoundError:
                self._forget_intent(it.txn)
            except OSError as e:
                self._cleanup_failed('pending', e)
                rep.evidence_preserved += 1
        try:
            fsio.fsync_dir(self._p(L.PENDING))
        except OSError:
            pass
        sdir = self._p(L.STAGING)
        for n in sorted(os.listdir(sdir)):
            p = os.path.join(sdir, n)
            before = fsio.physical_bytes(p)
            try:
                fsio.remove_tree(p)
                rep.staging_removed += 1
                rep.bytes_freed += before
            except OSError as e:
                rep.bytes_freed += max(0, before - fsio.physical_bytes(p))
                self._cleanup_failed('staging', e)
        gen = self.catalog.generation                     # a tombstone whose archival never committed is abandoned history
        for ident, doc in list(self._evidence.items()):
            if isinstance(doc, EV.Tombstone) and doc.effective_generation > gen:
                try:
                    self._drop_evidence(ident)
                    rep.intents_cleared += 1
                except OSError as e:
                    self._cleanup_failed('receipts', e)
        if why_objects:
            rep.collection_refused = why_objects
            return
        refs = derive_roots(self.catalog, self.selection, self._intents)
        found, _ = self.objects.listing()
        for d in sorted(found):
            if d not in refs:
                try:
                    rep.bytes_freed += self.objects.remove(d)
                    rep.objects_removed += 1
                except OSError as e:
                    self._cleanup_failed(f'objects/{d[:16]}', e)
        if rep.objects_removed:
            try:
                self.objects.sync()
            except OSError:
                pass

    def _structural_problems(self) -> None:
        """Cheap checks only (no object hashing): build manifests against their records, the selection against the
        catalog, the existence and size of every retained object, and stray entries. Also records which builds are
        damaged, so a damaged build is never reported as ready."""
        keep = (E.UNSAFE_LAYOUT, E.CATALOG_CORRUPT, E.SELECTION_CORRUPT, E.CATALOG_UNSUPPORTED, E.PENDING_UNREADABLE,
                E.COMMIT_UNCONFIRMED)
        self._problems = [p for p in self._problems if p.code in keep]
        found, strays = self.objects.listing()
        damage: dict = {}
        for rec in self.catalog.builds:
            pb, prob = self._load_build(rec.build_id)
            codes = []
            if prob is not None:
                self._problems.append(prob)
                codes.append(prob.code)
            else:
                for d in rec.digests:
                    info = self.catalog.objects.get(d)
                    if d not in found:
                        codes.append(E.OBJECT_MISSING)
                    elif info is not None and found[d] != info.size:
                        codes.append(E.OBJECT_SIZE)
            for d in rec.digests:                       # structural findings are findings about CONTENT too
                if d not in found:
                    self._bad_digests[d] = E.OBJECT_MISSING
                elif d in self.catalog.objects and found[d] != self.catalog.objects[d].size:
                    self._bad_digests[d] = E.OBJECT_SIZE
                # present and the right size: NOT evidence of integrity. A confirmed finding (missing, wrong size, wrong digest, invalid
                # document) is resolved only by an authoritative observation of the content (`_observe`, `verify`), never by a listing (T4 F02)
            codes += [self._bad_digests[d] for d in rec.digests
                      if self._bad_digests.get(d, E.OBJECT_UNREADABLE) != E.OBJECT_UNREADABLE]
            if codes:
                damage[rec.build_id] = tuple(sorted(set(codes)))
        self._damaged = damage
        for bid in damage:
            self._prepared.pop(bid, None)
        sel = self.selection
        if sel:
            for role in ('active', 'previous'):
                bid = getattr(sel, role)
                if bid and self.catalog.build(bid) is None:
                    self._problems.append(Problem(E.SELECTION_DANGLING, role, 'names a build the catalog does not hold'))
        for d, info in self.catalog.objects.items():
            if d not in found:
                self._problems.append(Problem(E.OBJECT_MISSING, d[:16], 'a retained object is missing'))
            elif found[d] != info.size:
                self._problems.append(Problem(E.OBJECT_SIZE, d[:16], 'a retained object has the wrong size'))
        for n in strays:
            self._problems.append(Problem(E.STRAY_ENTRY, f'objects/{n[:40]}', 'unexpected entry'))
        self._timing_problems(found)
        self._damage_from_pin_findings()
        self._load_evidence()
        named = {b.build_id for b in self.catalog.builds}
        evidenced = {i.build_id for i in self._intents if i.build_id}
        bdir = self._p(L.BUILDS)
        for n in sorted(os.listdir(bdir)):
            ident = n[:-5] if n.endswith('.json') else ''
            if not (L.is_uuid(ident) and fsio.kind(os.path.join(bdir, n)) == 'file'):
                self._problems.append(Problem(E.STRAY_ENTRY, f'builds/{n[:40]}', 'unexpected entry'))
            elif ident not in named and ident not in evidenced:
                # Not harmless: a manifest may name musical content. Its meaning is unknown, so the content it may name
                # is not provably unreferenced. Kept, never adopted, never activated, never used to rewrite the catalog.
                self._problems.append(Problem(E.UNEXPLAINED_MANIFEST, f'builds/{ident}',
                                              'a published-build manifest no catalog record or transaction accounts '
                                              'for; kept, and the content it may name is not collected'))

    def _timing_problems(self, found: dict, known: dict | None = None) -> None:
        """Every retained timing document and every relationship the catalog records is re-read and re-verified FROM THE BYTES on every
        call (identity, kind, schema, canonical form, run identity, lineage, revision/profile pair, working association): the result
        is never remembered, so corruption that keeps a document's size cannot hide behind an earlier reading. ANY finding makes
        retention fail closed (nothing is collected) rather than guessed at; nothing is repaired or reinterpreted. A missing or wrongly
        sized object is already reported above."""
        for subject, why in self._timing_findings(found, known):
            self._problems.append(Problem(E.TIMING_DOCUMENT_INVALID, subject, f'a retained timing document or relationship is not '
                                                                              f'valid: {why}'))

    def _damage_from_pin_findings(self) -> None:
        """A build whose pinned timing dependency does not verify is damaged (and no longer prepared); only that build."""
        for p in self._problems:
            if p.code == E.TIMING_DOCUMENT_INVALID and p.subject.startswith('build:'):
                bid = p.subject[6:]
                self._prepared.pop(bid, None)
                self._damaged[bid] = tuple(sorted({E.TIMING_PIN_INVALID} | set(self._damaged.get(bid, ()))))
            elif p.code == E.TIMING_DOCUMENT_INVALID and p.subject.startswith('unverified:'):      # could not be verified: not damage
                bid = p.subject[11:]
                self._prepared.pop(bid, None)
                if bid not in self._damaged:
                    self._unverifiable[bid] = ('VERIFICATION_UNAVAILABLE',)

    def _state_from_problems(self) -> None:
        self.state = DEGRADED if self._problems else READY

    def _collect_usage(self) -> None:
        if self.auto_collect:
            try:
                self.shared.collect()
            except Exception:
                pass
            if not self.shared.ledger.unresolved():
                self._problems = [p for p in self._problems if p.code != E.ACCOUNTING_UNRESOLVED]

    # -- derived references and collection -----------------------------------------------------------------------
    def _understood(self) -> str | None:
        """None when every retention root is understood and cleanup is safe; otherwise the reason it is refused. A
        failure to understand a reference is never read as the absence of one."""
        if self.catalog is None or self.state == UNAVAILABLE:
            return 'the catalog is not available'
        if self.selection is None:
            return 'the selection is not readable'
        blocking = [p for p in self._problems if p.code in (E.PENDING_UNREADABLE, E.BUILD_CORRUPT, E.BUILD_MISSING,
                                                            E.SELECTION_DANGLING, E.SELECTION_CORRUPT,
                                                            E.UNSAFE_LAYOUT, E.CATALOG_CORRUPT, E.CATALOG_UNSUPPORTED,
                                                            E.COMMIT_UNCONFIRMED)]
        return f'{blocking[0].code} {blocking[0].subject}' if blocking else None

    def _objects_not_understood(self) -> str | None:
        """Objects are collected only when every retained object is present and the right size: a retained object that
        is missing or damaged may be recoverable content, and an unreferenced one must then not be removed."""
        bad = [p for p in self._problems if p.code in (E.OBJECT_MISSING, E.OBJECT_SIZE, E.OBJECT_CORRUPT,
                                                       E.UNEXPLAINED_MANIFEST, E.TIMING_DOCUMENT_INVALID)]
        return f'{bad[0].code} {bad[0].subject}' if bad else None

    def references(self) -> dict:
        with self._mutex:
            return derive_roots(self.catalog, self.selection, self._intents) if self.catalog else {}

    def collect(self) -> Report:
        """Technical housekeeping on demand: abandoned staging, uncommitted intents, uncommitted build files and objects
        proven unreferenced. Refuses (and removes nothing) when any root is not understood. Retained musical content is
        never removed here; that is the explicit operator action of V4.3."""
        return self.recover()

    # -- snapshots -------------------------------------------------------------------------------------------------
    def snapshot(self) -> Snapshot:
        """The last committed view, immutable. A plain reference read: it takes no lock and does no I/O, so inspection
        never waits for a transaction that is hashing or writing."""
        return self._snapshot

    def _publish_snapshot(self) -> None:
        cat, sel = self.catalog, self.selection
        roots = MappingProxyType(derive_roots(cat, sel, self._intents)) if cat else MappingProxyType({})
        support, songs_of, capab, timing_of, prov_of = {}, {}, {}, {}, {}
        if cat is not None:
            for rec in cat.builds:
                hit = self._support.get(rec.build_id)
                if hit is None or hit[0] != rec.manifest_sha256:
                    pb, _ = self._load_build(rec.build_id)
                    if pb is None:
                        continue
                    hit = self._support[rec.build_id] = (rec.manifest_sha256, playback_support(pb.build, pb.required),
                                                         tuple(e.song_id for e in pb.build.entries),
                                                         (CAP.unsupported(pb.required), len(pb.pins)),
                                                         (MappingProxyType({e.song_id: e.revision.revision_id for e in pb.build.entries}), tuple(pb.pins))
                                                         if pb.pins else None,
                                                         (tuple(CAP.unsupported(CAP.provenance(pb.required, pb.pins, pb.stated))), MappingProxyType(dict(pb.reserved or {}))))
                support[rec.build_id], songs_of[rec.build_id], capab[rec.build_id] = hit[1], hit[2], hit[3]
                prov_of[rec.build_id] = hit[5]
                if hit[4] is not None:
                    timing_of[rec.build_id] = hit[4]
        evseq, rcpts, rest, tombs = self._evidence_view()
        self._snapshot = Snapshot(
            self.store_id, self.state, (cat.generation if cat else 0) + (sel.seq if sel else 0) + evseq,
            cat.generation if cat else 0, sel.seq if sel else 0, cat.library if cat else None,
            cat.objects if cat else MappingProxyType({}), cat.builds if cat else (), cat.pins if cat else (),
            cat.extensions if cat else MappingProxyType({}), sel.active if sel else None, sel.previous if sel else None,
            tuple(i.txn for i in self._intents), tuple(self._problems), roots, MappingProxyType(support),
            MappingProxyType(songs_of),
            MappingProxyType({rec.build_id: self.readiness(rec.build_id) for rec in (cat.builds if cat else ())}),
            self._uncertain is not None, rcpts, rest, tombs, evseq, cat.timing if cat else None, MappingProxyType(capab),
            MappingProxyType(timing_of), MappingProxyType(prov_of), self._evidence_history())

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
        want = tuple(sorted({a.digest.value for a in pb.build.assets} | S.pin_digests(pb.pins)))
        if (want != rec.digests or pb.setlist_id != rec.setlist_id
                or any(self.catalog.objects[d].size != n for d, n in pb.objects.items() if d in self.catalog.objects)):
            return None, Problem(E.BUILD_CORRUPT, build_id, 'the published build disagrees with the catalog record')
        if pb.pins and self.catalog.timing is None:
            return None, Problem(E.BUILD_CORRUPT, build_id, 'a format 2 build exists in a store that never enabled timing')
        return S.PublishedBuild(pb.build_id, pb.setlist_id, pb.build, pb.gains, pb.policy, pb.objects,
                                pb.library_generation, rec.manifest_sha256, rec.manifest_bytes, pb.snapshot, pb.required,
                                pb.reserved, pb.pins, pb.stated), None

    def published_build(self, build_id: str) -> S.PublishedBuild:
        with self._mutex:
            self._need_catalog()
            pb, prob = self._load_build(L.need_uuid(build_id))
            if pb is None:
                self._note_manifest_damage(build_id, prob.code)
                raise StoreError(E.BUILD_UNKNOWN if prob.code == E.BUILD_MISSING and self.catalog.build(build_id) is None
                                 else E.INTEGRITY_FAILED, prob.message or prob.code, {'problem': prob.code})
            return pb

    # -- guards -----------------------------------------------------------------------------------------------------
    def _need_catalog(self) -> None:
        if self.catalog is None or self.state == UNAVAILABLE or self._lock_fd is None:
            raise StoreError(E.STORE_UNAVAILABLE, 'the durable store is not available: '
                             + ('; '.join(f'{p.code} {p.subject}' for p in self._problems[:3]) or 'closed'),
                             {'problems': [p.as_dict() for p in self._problems[:8]]})

    def _need_writable(self, evidence: bool = True) -> None:
        """Mutations additionally require that no earlier commit is awaiting reconciliation and (`evidence`, every operation that can
        advance the catalog generation or the selection sequence) that no transaction evidence is unclassified or unresolved: recovery
        decides whether an intent committed by comparing the generation, so a mutation that advanced it around unresolved evidence
        would change what that evidence MEANS."""
        self._need_catalog()
        if self._uncertain:
            raise StoreError(E.STORE_UNRECONCILED, 'an earlier commit is not yet reconciled; call reconcile() first',
                             {'transaction': self._uncertain.get('txn'), 'boundary': self._uncertain.get('label')})
        if evidence and (why := self._evidence_blocker()):
            raise StoreError(E.STORE_UNRECONCILED, 'transaction evidence is unresolved, unreadable or unclassified; recover() and '
                             'reconcile() first (nothing was changed)', {'reason': why})

    def _evidence_blocker(self) -> str | None:
        """THE one classification of the pending directory, shared by every mutation entry point (F12). Safe and known: nothing, or
        decoded `export` intents (a legitimate active or abandoned backup attempt protects its closure and advances no generation).
        Everything else is a reason to refuse: an entry that is not a decoded intent (unknown is never absence), a decoded
        catalog- or selection-changing intent that is still pending (unresolved), a recorded unreadable/unconfirmed problem. Reads
        only; resolution stays with recover() and reconcile()."""
        try:
            entries = os.listdir(self._p(L.PENDING))
        except OSError:
            return 'PENDING_UNREADABLE'
        safe_intents = [i for i in self._intents if i.kind == 'export' or i.txn in self._durable_residue]
        safe = {i.txn + '.json' for i in safe_intents}
        if any(p.code in (E.PENDING_UNREADABLE, E.COMMIT_UNCONFIRMED) for p in self._problems):
            return 'PENDING_UNREADABLE'
        if any(i.kind != 'export' and i.txn not in self._durable_residue for i in self._intents):
            return 'PENDING_UNRESOLVED'
        if any(n not in safe for n in entries):
            return 'PENDING_UNCLASSIFIED'
        for i in safe_intents:                       # a familiar filename is not evidence: the CURRENT bytes must be the ones validated (F14)
            if not self._intent_unchanged(i):
                return 'PENDING_CHANGED'
        return None

    def _intent_unchanged(self, it: S.Intent) -> bool:
        """The pending file of a known-safe intent still holds exactly the canonical bytes this store validated or wrote, and they
        still decode, under this store identity, to the same transaction and kind. Bounded by MAX_INTENT_BYTES; reads only."""
        p = self._p(L.PENDING, it.txn + '.json')
        try:
            if fsio.kind(p) != 'file':
                return False
            raw = fsio.read_bounded(p, L.MAX_INTENT_BYTES)
            if raw != self._intent_raw.get(it.txn):
                return False
            cur = S.decode_intent(fsio.parse_json(raw), self.store_id)
            return cur.txn == it.txn and cur.kind == it.kind
        except Exception:
            return False

    def _need_selection(self) -> None:
        self._need_writable()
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
        raw = self._intent_bytes(it)
        fsio.replace_noncommit(self._p(L.PENDING, it.txn + '.json'), raw, sdir, self.fault, label)
        self._intent_raw[it.txn] = raw
        self._intents = [x for x in self._intents if x.txn != it.txn] + [it]

    def _clear_intent(self, txn: str) -> None:
        self.fault('intent.clearing')
        p = self._p(L.PENDING, txn + '.json')
        if fsio.kind(p) == 'file':
            os.unlink(p)
        self._forget_intent(txn)
        fsio.fsync_dir(self._p(L.PENDING))
        self.fault('intent.cleared')

    def _forget_intent(self, txn: str) -> None:
        """The ONE place a transaction's evidence leaves memory, called only once its file is KNOWN to be gone. `_intent_raw` (the exact bytes
        validated or written, F14) exists to detect a changed or corrupted pending file, so it must hold exactly the intents that are
        still pending: an entry for a cleared transaction protects nothing and would only accumulate over a long-running process.
        A failed unlink never reaches here, so unresolved evidence, confirmed durable residue, active exports and uncertain outcomes
        keep their cached bytes."""
        self._intents = [x for x in self._intents if x.txn != txn]
        self._intent_raw.pop(txn, None)

    def _begin_in(self, adm):
        """`_begin` inside an admission: a staging directory that could not be made is a failure BEFORE any commit point, so it settles the
        reservation (unknown residue stays accounted until a scan) and is the stable IO_FAILED or STORAGE_FULL refusal, never a raw OSError."""
        try:
            return self._begin()
        except OSError as e:
            self._abort(adm, None)
            raise self._wrap_oserror(e) from e

    def _begin(self):
        txn = L.new_id()
        sdir = self._p(L.STAGING, txn)
        os.mkdir(sdir, 0o700)
        self.fault('staging.created')
        return txn, sdir

    @staticmethod
    def _measure(*paths):
        """Allocated bytes of paths, or None when they cannot be measured (unknown is never zero)."""
        try:
            return sum(fsio.physical_bytes(p) for p in paths)
        except Exception:
            return None

    def _end_staging(self, sdir: str):
        """Remove this transaction's staging; the bytes still on disk if that fails, None when they cannot be measured.
        Total: it never raises."""
        try:
            self.fault('staging.removing')
            fsio.remove_tree(sdir)
            fsio.fsync_dir(self._p(L.STAGING))
            self.fault('staging.removed')
            return 0
        except Exception as e:
            self._note_cleanup_failure('staging', e)
            return self._measure(sdir)

    def _note_cleanup_failure(self, what: str, e: Exception) -> None:
        try:
            self._cleanup_failed(what, e if isinstance(e, OSError) else OSError(str(e)))
        except Exception:
            pass

    def _after_commit(self, txn: str, sdir: str):
        """Housekeeping AFTER a confirmed commit: clear the intent and remove staging. TOTAL: it cannot raise, and it
        can only leave residue behind (reported as CLEANUP_FAILED and returned in bytes, to be accounted; None when
        the residue cannot even be measured, which keeps the whole admitted footprint accounted). It is called only
        after the transaction's try-block has ended, so no pre-commit handler can ever see what it does."""
        try:
            self._clear_intent(txn)
            left = 0
        except Exception as e:
            self._note_cleanup_failure('pending', e)
            self._durable_residue.add(txn)
            left = self._measure(self._p(L.PENDING, txn + '.json'))
        staged = self._end_staging(sdir)
        return None if left is None or staged is None else left + staged

    def _settle(self, adm, outcomes, left=0) -> None:
        """Settle the ledger after a durable commit and look at the answer. TOTAL. Residue of unknown size
        (`left is None`) or a refused or failing settlement leaves the whole admitted footprint accounted and is
        surfaced as ACCOUNTING_UNRESOLVED until a reading and a scan have reconciled it."""
        try:
            if left is None:
                adm.fail(None)
                ok = False
            else:
                ok = adm.finish([(a, r + left if k == len(outcomes) - 1 else r) for k, (a, r) in enumerate(outcomes)])
        except Exception:
            ok = False
        if not ok:
            self._problems.append(Problem(E.ACCOUNTING_UNRESOLVED, 'ledger', 'storage accounting awaits reconciliation'))

    def _diagnostics(self) -> None:
        """Reconcile usage and publish the diagnostic snapshot. TOTAL, and strictly after the transaction: a failure
        here can degrade what the operator is shown, never what was committed."""
        self._collect_usage()
        if self.state == READY and self._problems:
            self.state = DEGRADED
        try:
            self._publish_snapshot()
        except Exception as e:
            self._note_cleanup_failure('diagnostics', e)

    def _commit_point(self, final: str, data: bytes, sdir: str, label: str, mode: int = 0o600) -> None:
        """THE commit point of a transaction. Returns when the rename happened and its durability is confirmed. Raises
        `_Uncertain` when the rename happened (the new state is visible) but durability could not be confirmed; any
        other exception means the rename did NOT happen and nothing was committed."""
        try:
            fsio.atomic_replace(final, data, sdir, self.fault, label, mode)
        except fsio.CommitUnconfirmed as cu:
            if cu.durable:
                return
            raise _Uncertain(cu) from cu

    def _uncertain_outcome(self, u: '_Uncertain', txn: str, kind: str, adm, before: tuple) -> StoreError:
        """A commit that may be durable but is not confirmed. NO cleanup runs (the objects, manifests, intent and
        staging are exactly what the visible commit needs). Authoritative state is re-read from disk; the store refuses
        further mutation until `reconcile`; the whole admitted footprint stays accounted. Returns the error to raise."""
        self._uncertain = {'txn': txn, 'label': u.cu.label, 'kind': kind, 'cause': str(u.cu.cause),
                           'selection': kind in ('activate', 'rollback'),
                           'catalog': kind not in ('activate', 'rollback')}
        try:
            adm.fail(None)
        except Exception:
            pass
        try:
            self._load_committed()
        except Exception:
            self.catalog = self.selection = None          # unknown, never assumed: reported as visible='unknown'
        after = (self.catalog.generation if self.catalog else None, self.selection.seq if self.selection else None)
        visible = ('unknown' if self.catalog is None else 'committed' if after != before else 'not_committed')
        self._problems.append(Problem(E.COMMIT_UNCONFIRMED, u.cu.label, 'a commit is visible but not confirmed durable'))
        self.state = DEGRADED if self.catalog is not None else UNAVAILABLE
        self._diagnostics()
        return StoreError(E.COMMIT_UNCERTAIN, f'the {kind} may have been committed but its durability is not confirmed: '
                          f'call reconcile() before writing again ({visible})',
                          {'visible': visible, 'transaction': txn, 'boundary': u.cu.label,
                           'generation': after[0], 'selection_seq': after[1]})

    def reconcile(self) -> Report:
        """Resolve an uncertain commit: re-synchronise the metadata directories and, once that is confirmed, recover
        normally (the intent proves what committed). While the synchronisation keeps failing the store stays
        unreconciled, refuses writes, and nothing is deleted."""
        with self._mutex, self.shared.writers:
            self._need_catalog()
            if self._evidence_uncertain:
                try:
                    fsio.fsync_dir(self._p(L.RECEIPTS))
                except OSError as e:
                    raise StoreError(E.COMMIT_UNCERTAIN, 'backup evidence still cannot be confirmed durable',
                                     {'visible': 'committed', 'cause': e.strerror or str(e)}) from e
                self._evidence_uncertain.clear()
            if self._uncertain:
                try:
                    self._sync_metadata()
                except OSError as e:
                    raise StoreError(E.COMMIT_UNCERTAIN, 'the commit still cannot be confirmed durable',
                                     {'visible': 'committed', 'cause': e.strerror or str(e)}) from e
                self._uncertain = None
            return self.recover()

    def _sync_metadata(self) -> None:
        for d in ('', L.OBJECTS, L.BUILDS, L.PENDING, L.STAGING, L.RECEIPTS):
            fsio.fsync_dir(self._p(d) if d else self.root)

    def _failed_residue(self, txn: str, sdir: str, created: list, committed_digests=(), pre=None,
                        new_category: str = 'created') -> dict | None:
        """Best-effort cleanup after a failure BEFORE the commit point, then the bytes truly left, by the category that
        owns them (None: unknown, the whole admitted footprint stays accounted). Never touches anything a committed root
        retains, judged against the state read from disk, not a remembered one.

        `pre` states what this transaction was about to publish: {digest: (owner category, existed, physical bytes
        before)}; `existed` is also true for content the committed catalog retains even when its file is missing. Content that EXISTED (a retained object being repaired, or any object that was already there) is never
        deleted: whatever it grew by stays on disk and is accounted under the category that owns it. Content that did
        not exist and is not committed is removed; what cannot be removed is accounted as `new_category`. Temporary
        staging and intent residue is `temporary`. Each physical byte is reported once."""
        try:
            leftover = {'temporary': 0}
            p = self._p(L.PENDING, txn + '.json')
            try:
                if fsio.kind(p) == 'file':
                    os.unlink(p)
                self._forget_intent(txn)
            except OSError:
                leftover['temporary'] += fsio.physical_bytes(p)
            try:
                fsio.remove_tree(sdir)
            except OSError:
                pass
            leftover['temporary'] += fsio.physical_bytes(sdir)
            rooted = set(derive_roots(self.catalog, self.selection)) if self.catalog else set()
            pre = dict(pre or {})
            for d in created:
                pre.setdefault(d, (new_category, False, 0))
            for d, (owner, existed, before) in pre.items():
                if d in committed_digests:
                    continue
                path = self.objects.path(d)
                if existed:
                    grew = max(0, fsio.physical_bytes(path) - before)
                    if grew:
                        leftover[owner] = leftover.get(owner, 0) + grew
                    continue
                if d in rooted:
                    continue
                try:
                    self.objects.remove(d)
                except OSError:
                    pass
                left = fsio.physical_bytes(path)
                if left:
                    leftover[new_category] = leftover.get(new_category, 0) + left
            return {k: v for k, v in leftover.items() if v}
        except OSError:
            return None

    @staticmethod
    def _split_residue(adm, res, category: str, extra_cats: list):
        """Distribute one {category: bytes} residue over the reservations that own those categories: temporary staging
        and the named category belong to the first, each further category to its own. A category nobody reserved is
        left on the first, where the ledger accounts it as unresolved. None stays None (unknown: everything accounted).
        Reservations that wrote nothing are settled with an empty residue."""
        if res is None:
            return None
        out = [dict(res)]
        for c in extra_cats[:len(adm.tokens) - 1]:
            out.append({c: out[0].pop(c)} if c in out[0] else {})
        return out

    def _abort(self, adm, residues) -> None:
        """Settle every reservation of a FAILED operation. TOTAL: it never raises (the operation's own error is what the
        caller reports). A settlement that is refused, unknown or failing leaves what it could not place accounted and is
        surfaced as ACCOUNTING_UNRESOLVED until a reading and a scan have reconciled it."""
        try:
            ok = adm.fail(residues)
        except Exception:
            ok = False
        if not ok:
            self._problems.append(Problem(E.ACCOUNTING_UNRESOLVED, 'ledger', 'storage accounting awaits reconciliation'))

    def _wrap_oserror(self, e: OSError):
        if fsio.is_nospace(e):
            return StoreError(E.STORAGE_FULL, 'the filesystem is full; nothing was committed')
        return StoreError(E.IO_FAILED, f'a filesystem operation failed before any commit; nothing was committed: '
                          f'{e.strerror or e}')

    def _check_readable(self, data: bytes, decode, *args) -> None:
        """What is written must be what the store will accept on reopen: the same size bound and the same strict
        decoding, enforced BEFORE the commit point so no unreadable catalog is ever committed."""
        if len(data) > L.MAX_JSON_BYTES:
            raise StoreError(E.LIMIT_EXCEEDED, 'the document would exceed the size the store can read back',
                             {'bytes': len(data), 'limit': L.MAX_JSON_BYTES})
        try:
            decode(fsio.parse_json(data), *args)
        except StoreError as e:
            raise StoreError(E.LIMIT_EXCEEDED, 'the document would not be accepted when the store is reopened',
                             {'reason': e.code}) from e

    def _estimate_catalog(self, base_len: int, extra_entries: int) -> int:
        return base_len + 700 * extra_entries + SLACK

    # -- retaining assets and library edits ---------------------------------------------------------------------
    def commit_library(self, *, sources=(), edit: Callable | None = None, pins_add=(), pins_remove=(),
                       extensions=None, expected_generation: int | None = None, category: str = 'created',
                       max_object_bytes: int = L.MAX_OBJECT_BYTES, restored_build: dict | None = None,
                       timing_restore: dict | None = None, archive_identity: dict | None = None) -> S.Catalog:
        """The one transaction that changes the retained library: retain audio (`sources`), apply a domain edit
        `edit(library, new_assets) -> library` (create, rename, publish a song revision, reorder a setlist, ... all through
        the domain model), pin or unpin digests, add or extend extension roots. Returns the new committed catalog.
        Atomic: the old catalog stays until one rename. Retaining audio here is the EXPLICIT act of keeping it; an
        ordinary USB import never calls this.

        NON-DESTRUCTIVE by construction: the transition from the committed catalog to the proposed one is validated
        (`_check_transition`) and a transition that would remove or rewrite retained musical material is refused
        before anything is committed. This is not a removal API; explicit, operator-authorised removal and archival
        are V4.3 and will be a separate transaction type with its own intent, never a flag of this one.

        Outcomes: an exception before the commit point means nothing was committed and pre-commit residue was cleaned;
        `COMMIT_UNCERTAIN` means the new catalog is (or may be) visible but not confirmed durable: nothing is cleaned
        up, writes are refused until `reconcile()`, and the detail says what is visible."""
        with self._mutex, self.shared.writers:
            self._need_writable()
            cat = self.catalog
            self._check_generation(expected_generation)
            if not self.shared.ledger.policy.categories.get(category):
                raise StoreError(E.STORAGE_REFUSED, 'unknown storage category', {'reasons': ['CATEGORY_UNKNOWN']})
            if archive_identity:                                       # F15: the store's own last word, under its mutex, on the CURRENT evidence
                bad = self._archived_identity_refusals(archive_identity['export_id'], archive_identity['songs'])
                if bad:
                    raise StoreError(E.ARCHIVED_IDENTITY_REFUSED, 'a song identity restored as-is is not proven safe by the archival history',
                                     {'reasons': sorted(set(bad.values())), 'songs': sorted(bad)})
            tr = self._plan_timing_restore(cat, timing_restore)        # T5: validated before anything is written; None for a plain restore
            srcs = self._plan_sources(sources, cat)
            modes, final_novel, temp_extra, repairs = self._plan_writes(srcs, cat)
            old_cat = len(S.encode_catalog(cat))
            est_cat = self._estimate_catalog(old_cat, len(srcs) + 4)
            if tr is not None:
                est_cat += tr['catalog_bytes']                          # the timing section the restore adds, as encoded
            fin = final_novel + max(0, L.alloc(est_cat) - L.alloc(old_cat))
            peak = fin + temp_extra + L.alloc(est_cat) + 4 * L.ALLOC_BLOCK
            req = Request(category, fin, peak, 'temporary')
            # a repair grows the category the object is RECORDED in, which may not be the one this call names
            extra_cats = sorted(c for c, n in repairs.items() if c != category and n)
            reqs = [req] + [Request(c, repairs[c], repairs[c], 'temporary') for c in extra_cats]
            if tr is not None and tr['docs']:                           # the timing documents: their own category, final and temporary bytes
                tfin = sum(L.alloc(len(b)) for d, b in tr['docs'].items() if d not in cat.objects)
                ttmp = sum(L.alloc(len(b)) for b in tr['docs'].values())
                if L.TIMING_CATEGORY in extra_cats:
                    k = extra_cats.index(L.TIMING_CATEGORY)
                    reqs[1 + k] = Request(L.TIMING_CATEGORY, repairs[L.TIMING_CATEGORY] + tfin,
                                          repairs[L.TIMING_CATEGORY] + tfin + ttmp, 'temporary')
                else:
                    extra_cats.append(L.TIMING_CATEGORY)
                    reqs.append(Request(L.TIMING_CATEGORY, tfin, tfin + ttmp + 2 * L.ALLOC_BLOCK, 'temporary'))
            if repairs.get(category):
                reqs[0] = req = Request(category, fin + repairs[category], peak + repairs[category], 'temporary')
                fin = req.final_bytes
            before = (cat.generation, self.selection.seq if self.selection else 0)
            with Admission(self.shared, reqs) as adm:
                txn, sdir = self._begin_in(adm)
                pre: dict = {}                  # what this transaction touched in objects/: {digest: (owner, existed, bytes)}
                bfile, owned = None, []         # `owned` marks that the create step was reached; removal still needs the evidence
                try:
                    base = S.Intent(txn, 'commit', before[0], before[1])
                    self._write_intent(base, sdir, 'intent')
                    written = 0
                    staged = []
                    for k, (s, mode) in enumerate(zip(srcs, modes)):
                        def progress(total, final, _w=written):
                            adm.recheck(0, self._remaining(adm, _w + total))
                        st = self.objects.ingest(s.source, sdir, f'obj-{k}', max_bytes=max_object_bytes,
                                                 expected_digest=s.expected_digest, expected_size=s.size,
                                                 on_progress=progress, hash_only=(mode == 'hash'))
                        if mode != 'hash':
                            written += st.size
                        staged.append((s, st))
                    tstaged = []
                    if tr is not None:
                        for k, (d, b) in enumerate(sorted(tr['docs'].items())):
                            tstaged.append(self.objects.ingest(io.BytesIO(b), sdir, f'tdoc-{k}', max_bytes=len(b), expected_digest=d,
                                                               expected_size=len(b)))
                    digests = tuple(sorted({st.digest for _, st in staged} | {st.digest for st in tstaged}))
                    self._write_intent(S.Intent(txn, 'commit', base.base_generation, base.base_seq, digests), sdir, 'intent2')
                    adm.recheck(0, self._remaining(adm, written))
                    # Identity discovered while ingesting is resolved against the authoritative catalog BEFORE anything
                    # is published: retained content is owned by its RECORDED category, whatever the caller named. The
                    # growth is admitted (and rechecked) there, or the transaction is refused with nothing published.
                    discovered: dict = {}
                    for _, st in staged:
                        if st.path is None or st.digest in discovered or st.digest not in cat.objects:
                            continue
                        dest = self.objects.path(st.digest)
                        have = fsio.physical_bytes(dest) if fsio.kind(dest) == 'file' else 0
                        discovered[st.digest] = (cat.objects[st.digest].category, max(0, L.alloc(st.size) - have))
                    owed: dict = {}
                    for owner, grow in discovered.values():
                        if owner != category:
                            owed[owner] = owed.get(owner, 0) + grow
                    for c, grow in sorted(owed.items()):
                        if c in extra_cats:
                            i = 1 + extra_cats.index(c)
                            if grow > adm.requests[i].final_bytes:
                                adm.expand(i, Request(c, grow, grow, 'temporary'))
                        elif grow:
                            i = adm.add(Request(c, grow, grow, 'temporary'))
                            extra_cats.append(c)
                        else:
                            continue
                        adm.recheck(i, grow)
                    new_objects = {}
                    actual = 0
                    grown: dict = {}
                    for s, st in staged:
                        if st.path is None:                     # verified against an intact retained object: no write
                            new_objects[st.digest] = (st.size, 'reused')
                            continue
                        dest = self.objects.path(st.digest)
                        old_phys = fsio.physical_bytes(dest) if fsio.kind(dest) == 'file' else 0
                        owner = cat.objects[st.digest].category if st.digest in cat.objects else category
                        # BEFORE it can fail midway; the FIRST observation stands (a repeated digest is already published)
                        pre.setdefault(st.digest, (owner, fsio.kind(dest) is not None or st.digest in cat.objects, old_phys))
                        res = self.objects.publish(st, check=self._observe_now)
                        new_objects[st.digest] = (st.size, res)
                        if res != 'reused':
                            grown[owner] = grown.get(owner, 0) + max(0, L.alloc(st.size) - old_phys)
                    for st in tstaged:
                        dest = self.objects.path(st.digest)
                        old_phys = fsio.physical_bytes(dest) if fsio.kind(dest) == 'file' else 0
                        pre.setdefault(st.digest, (L.TIMING_CATEGORY, fsio.kind(dest) is not None or st.digest in cat.objects, old_phys))
                        res = self.objects.publish(st, check=self._observe_now)
                        if res != 'reused':
                            grown[L.TIMING_CATEGORY] = grown.get(L.TIMING_CATEGORY, 0) + max(0, L.alloc(st.size) - old_phys)
                    actual = grown.get(category, 0)
                    if staged or tstaged:
                        self.objects.sync()
                    new_cat = self._assemble(cat, staged, edit, pins_add, pins_remove, extensions, category, timing=tr)
                    self._guard_library_for_timing(cat, new_cat)
                    if tr is not None:
                        self._guard_restored_timing(new_cat, tr)
                    if restored_build is not None:
                        # R04/N03: the restored library and the approved performance built from it are ONE commit point.
                        # Constructed and validated first, ADMITTED second, and only then written, never over anything.
                        new_cat, bdata, bpath = self._prepare_restored_build(new_cat, restored_build, cat)
                        bbytes = L.alloc(len(bdata))
                        if 'published' in extra_cats:
                            k = 1 + extra_cats.index('published')
                            adm.expand(k, Request('published', adm.requests[k].final_bytes + bbytes,
                                                  adm.requests[k].peak_bytes + bbytes + 2 * L.ALLOC_BLOCK, 'temporary'))
                        else:
                            k = adm.add(Request('published', bbytes, bbytes + 2 * L.ALLOC_BLOCK, 'temporary'))
                            extra_cats.append('published')
                        adm.recheck(k, bbytes)
                        # the manifest becomes ours only when it is created: the intent names it from here on, never before
                        self._write_intent(S.Intent(txn, 'commit', base.base_generation, base.base_seq, digests,
                                                    restored_build['build_id']), sdir, 'intent2')
                        owned.append(restored_build['build_id'])
                        try:
                            fsio.create_noreplace(bpath, bdata, sdir, self.fault, 'build', 0o444,
                                                  keep_as=self._staged_manifest_name(restored_build['build_id']))
                        except FileExistsError:
                            self._write_intent(S.Intent(txn, 'commit', base.base_generation, base.base_seq, digests), sdir, 'intent2')
                            raise StoreError(E.BUILD_EXISTS, 'a published build is immutable and its identity is taken') from None
                        bfile = bpath
                        grown['published'] = grown.get('published', 0) + bbytes
                    data = S.encode_catalog(new_cat)
                    self._check_readable(data, S.decode_catalog, self.store_id)
                    need = max(0, L.alloc(len(data)) - L.alloc(old_cat))
                    own = repairs.get(category, 0)
                    peak_needed = final_novel + own + temp_extra + need + L.alloc(len(data)) + 4 * L.ALLOC_BLOCK
                    if (final_novel + own + need > adm.requests[0].final_bytes
                            or peak_needed > adm.requests[0].peak_bytes):
                        adm.expand(0, Request(category, final_novel + own + need, peak_needed, 'temporary'))   # explicit
                    adm.recheck(0, L.alloc(len(data)) + 2 * L.ALLOC_BLOCK)       # immediately before the final write
                    self.fault('catalog.before')
                    self._commit_point(self._p(L.CATALOG), data, sdir, 'catalog')
                except _Uncertain as u:
                    raise self._uncertain_outcome(u, txn, 'library commit', adm, before) from u
                except Exception as e:                  # PRE-commit only: the try-block ends at the commit point
                    kept = 0
                    for bid_ in owned:          # ownership is judged from durable evidence, before staging is removed (P02)
                        kept += self._retained(*self._rollback_manifest(bid_, sdir))
                    res = self._failed_residue(txn, sdir, [], pre=pre, new_category=category)
                    if kept and res is not None:
                        res['published'] = res.get('published', 0) + kept
                    self._abort(adm, self._split_residue(adm, res, category, extra_cats))
                    if isinstance(e, OSError):
                        raise self._wrap_oserror(e) from e
                    raise
                # ---- committed and durable: nothing below can reach a pre-commit handler, and none of it raises
                self.catalog = new_cat
                left = self._after_commit(txn, sdir)
                outcomes = [(actual + need, 0)] + [(grown.get(c, 0), 0) for c in extra_cats]
                self._settle(adm, outcomes, left)
            self._diagnostics()
            return self.catalog

    def _remaining(self, adm, written: int) -> int:
        """What an admitted operation may still write: its admitted footprint minus what it has written. A write that
        would already exceed the admitted footprint is REFUSED here, never clamped into it."""
        left = adm.requests[0].peak_bytes - written
        if left < 0:
            raise StoreError(E.STORAGE_REFUSED, 'the write would exceed the admitted footprint',
                             {'reasons': ['WRITE_EXCEEDS_ADMISSION']})
        return left

    def _plan_writes(self, srcs: list, cat: S.Catalog) -> tuple:
        """How each source is written and what that costs: ('stage' | 'hash') per source, the FINAL retained bytes of
        new content, the TEMPORARY bytes of staging, and the final growth of REPAIRS by the category the repaired object
        is recorded in. A source whose expected identity is retained and intact (or is staged earlier in this
        transaction) is only hashed, so deduplication demonstrably avoids the write. A staged copy is a temporary
        requirement (charged to the temporary category and the reserve) AND, unless it replaces, a final one: until
        commit settles it, a staged file that will be renamed into place is counted twice, deliberately conservative.

        A repair is charged for what the filesystem will actually allocate: the recorded identity says nothing about
        what is on disk. The replacement needs its whole allocation as staging; its final growth is the replacement
        allocation minus the allocation already measured for the damaged file (all of it when the file is missing,
        none when a same-size file merely has the wrong content)."""
        modes, final, temp, seen, repairs = [], 0, 0, set(), {}
        for s in srcs:
            d, mode = s.expected_digest, 'stage'
            if d is not None and d in seen:
                mode = 'hash'
            elif d is not None and d in cat.objects:
                info = cat.objects[d]
                if info.size == s.size and self._observe(d, s.size) is None:
                    mode = 'hash'
                else:
                    dest = self.objects.path(d)
                    have = fsio.physical_bytes(dest) if fsio.kind(dest) == 'file' else 0
                    temp += L.alloc(s.size)                    # the replacement is staged beside the damaged object
                    grow = max(0, L.alloc(s.size) - have)
                    repairs[info.category] = repairs.get(info.category, 0) + grow
                    seen.add(d)
                    modes.append('stage')
                    continue
            if d is not None:
                seen.add(d)
            if mode == 'stage':
                final += L.alloc(s.size)
                temp += L.alloc(s.size)                        # the staged copy is a temporary requirement of its own
            modes.append(mode)
        self._flush_observations()                  # damage found while planning counts even if admission refuses
        return modes, final, temp, repairs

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

    def project_restore(self, *, assets, edit, timing_restore=None, restored_build=None, category: str = 'created') -> dict:
        """READ-ONLY projection of a library restoration (PR 39 F05): the SAME validators `commit_library` applies, run on the projected catalog,
        so planning can never confirm what execution would refuse for a reason that is already knowable. Nothing is written, staged, reserved or
        retained; no document or audio object is read (new content is represented by its digest and size).

        `assets` = ((asset_id, label, digest, size), ...) of the content the restoration would retain, `edit`, `timing_restore` and
        `restored_build` exactly as `commit_library` takes them. Refuses with the authoritative `StoreError` (identity, role and timing bounds, the
        timing admission ceiling, individual-song and performance backup viability, the projected catalog and the storage reserve and ceilings);
        returns the projected sizes otherwise. Execution revalidates against the real destination state at its own commit."""
        from types import SimpleNamespace
        with self._mutex:
            self._need_writable()
            cat = self.catalog
            tr = self._plan_timing_restore(cat, timing_restore)
            staged = [(SimpleNamespace(asset_id=a, label=lbl), SimpleNamespace(digest=d, size=n)) for a, lbl, d, n in assets]
            new_cat = self._assemble(cat, staged, edit, (), (), None, category, timing=tr)
            self._guard_library_for_timing(cat, new_cat)
            if tr is not None:
                self._guard_restored_timing(new_cat, tr)
            bbytes = 0
            if restored_build is not None:
                new_cat, bdata, _ = self._prepare_restored_build(new_cat, restored_build, cat, projected=True)
                bbytes = L.alloc(len(bdata))
            data = S.encode_catalog(new_cat)
            if new_cat.timing is not None and (tr is not None or restored_build is not None):
                self._admit_timing_catalog(len(data))
            old_cat = len(S.encode_catalog(cat))
            novel = {d: n for _, _, d, n in assets if d not in cat.objects}
            fin = sum(L.alloc(n) for n in novel.values()) + max(0, L.alloc(len(data)) - L.alloc(old_cat))
            reqs = [Request(category, fin, fin + sum(L.alloc(n) for n in novel.values()) + L.alloc(len(data)) + 4 * L.ALLOC_BLOCK, 'temporary')]
            if tr is not None and tr['docs']:
                tfin = sum(L.alloc(len(b)) for d, b in tr['docs'].items() if d not in cat.objects)
                reqs.append(Request(L.TIMING_CATEGORY, tfin, tfin + sum(L.alloc(len(b)) for b in tr['docs'].values()) + 2 * L.ALLOC_BLOCK, 'temporary'))
            if bbytes:
                reqs.append(Request('published', bbytes, bbytes + 2 * L.ALLOC_BLOCK, 'temporary'))
            self.shared.sampler.refresh()
            d = self.shared.ledger.probe(reqs)
            if not d.ok:
                raise StoreError(E.STORAGE_REFUSED, 'storage admission refused: ' + ', '.join(d.reasons),
                                 {'reasons': list(d.reasons), **dict(d.detail)})
            return {'catalog_bytes': len(data), 'new_content_bytes': sum(novel.values()), 'timing_documents': len(tr['docs']) if tr else 0,
                    'build_bytes': bbytes}

    def _plan_timing_restore(self, cat: S.Catalog, spec: dict | None) -> dict | None:
        """T5: validate a timing restoration against the COMMITTED catalog before anything is written. `spec` = {'songs': {song_id:
        TimingSong}, 'docs': {digest: bytes}}, already expressed in this store's identities by the caller. The store never remaps and never
        overwrites: an identity already taken is refused (`TIMING_REFUSED`, reason `IDENTITY_TAKEN`), a store that has not made the explicit
        one-way transition is refused (`TIMING_NOT_ENABLED`) and nothing is ever enabled implicitly. Returns the plan (the restored songs with
        their commit sequences rebased onto the new generations, the generation step, the merged TimingCatalog and the documents)."""
        if spec is None or not (spec.get('songs') or spec.get('provenance')):
            return None
        if cat.timing is None:
            # D-T5-5: a legacy (format 1) catalog cannot represent independently retained song provenance. The affected material is refused, never
            # silently converted: a restore never makes the explicit one-way transition
            raise StoreError(E.TIMING_NOT_ENABLED, 'timing knowledge and independent capability provenance are not enabled in this store; a restore '
                             'never makes the explicit one-way transition', {'reason': 'NOT_ENABLED'})
        self._need_clean_transactions()
        held = {sid for sid in cat.timing.songs}
        revision_ids = {r.revision_id for ts in cat.timing.songs.values() for r in ts.revisions}
        candidate_ids = {c.candidate_id for ts in cat.timing.songs.values() for c in ts.candidates}
        roles = {}
        merged = dict(cat.timing.songs)
        step = 1
        songs = {}
        for sid, ts in sorted(spec['songs'].items()):
            if ts is None or ts.empty:
                continue
            if sid in held:
                raise StoreError(E.TIMING_REFUSED, 'a restored song already holds timing knowledge', {'reason': 'IDENTITY_TAKEN'})
            if {r.revision_id for r in ts.revisions} & revision_ids or {c.candidate_id for c in ts.candidates} & candidate_ids:
                raise StoreError(E.TIMING_REFUSED, 'a restored logical identity is already taken; it must be given a new one',
                                 {'reason': 'IDENTITY_TAKEN'})
            step = max(step, len(ts.observations), len(ts.candidates), len(ts.revisions))
            songs[sid] = ts
        base = cat.generation
        for sid, ts in songs.items():
            reseq = TR.rebase(ts, base)
            merged[sid] = reseq
            songs[sid] = reseq
        for d in spec['docs']:
            if d in cat.objects and cat.objects[d].category != L.TIMING_CATEGORY:
                raise StoreError(E.TIMING_INVALID, 'a restored timing document is already retained as other material',
                                 {'reason': 'IDENTITY_COLLISION'})
        prov = dict(cat.timing.provenance)
        for sid, p in sorted((spec.get('provenance') or {}).items()):
            if sid in prov:
                raise StoreError(E.TIMING_REFUSED, 'a restored song already retains capability provenance', {'reason': 'IDENTITY_TAKEN'})
            prov[sid] = p
        tc = TR.TimingCatalog(MappingProxyType(dict(sorted(merged.items()))), MappingProxyType(dict(sorted(prov.items()))), cat.timing.archival)
        if TR.role_conflict(tc) is not None:
            raise StoreError(E.TIMING_INVALID, 'a restored document would hold two incompatible roles', {'reason': 'ROLE_CONFLICT'})
        if (c := TR.bounds_problem(tc)) is not None:
            raise StoreError(E.TIMING_BOUND_EXCEEDED, 'a confirmed timing limit would be exceeded; nothing was changed', {'constraint': c})
        want = set()
        for ts in songs.values():
            want |= ts.digests()
        if set(spec['docs']) != want:
            raise StoreError(E.TIMING_INVALID, 'the restored timing documents are not exactly the ones its records name',
                             {'reason': 'DOCUMENTS_UNEXPLAINED'})
        sizes = {d: len(b) for d, b in spec['docs'].items()}
        return {'songs': songs, 'catalog': tc, 'step': step, 'docs': dict(spec['docs']), 'sizes': sizes,
                'catalog_bytes': len(S.encode_catalog(S.Catalog(cat.store_id, cat.generation + step, cat.library, cat.objects, (), (),
                                                                  cat.extensions, tc))) - len(S.encode_catalog(cat))}

    def _guard_restored_timing(self, new_cat: S.Catalog, tr: dict) -> None:
        """A restored song's complete Full scope is a NEWLY CREATED scope and must itself be backed up within the confirmed bounds (decision D5),
        and the catalog must stay under the timing admission ceiling. Judged on the projected catalog before anything is committed."""
        self._admit_timing_catalog(len(S.encode_catalog(new_cat)))
        for sid in sorted(tr['songs']):
            try:
                verdict = V.judge(None, self._viability_measure(new_cat, [sid]), songs_limit=V.SONGS_PER_PLAN)
            except V.NotEvaluable as e:
                raise StoreError(E.BACKUP_NOT_VIABLE, 'the backup viability of a restored song cannot be established; nothing was changed',
                                 {'scope': 'song', 'song_id': sid, 'reasons': [['*', 'NOT_EVALUABLE']], 'why': str(e)}) from e
            if not verdict.ok:
                raise self._refuse_not_viable('song', verdict, song_id=sid, cause='RESTORE')

    @staticmethod
    def _prune_provenance(tc, lib):
        """Independently retained provenance lives exactly as long as the retained song it belongs to (D-T5-5)."""
        if tc is None or not tc.provenance:
            return tc
        live = {x.song_id for x in lib.songs}
        return tc if set(tc.provenance) <= live else tc.without_songs(set(tc.provenance) - live)

    def _assemble(self, cat: S.Catalog, staged, edit, pins_add, pins_remove, extensions, category, timing: dict | None = None) -> S.Catalog:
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
        gen = cat.generation + (timing['step'] if timing is not None else 1)       # a timing restore consumes one generation per record rank
        new = S.Catalog(cat.store_id, gen, lib, cat.objects, cat.builds, tuple(sorted(pins)),
                        MappingProxyType({k: MappingProxyType(v) for k, v in ext.items()}),
                        self._prune_provenance(timing['catalog'] if timing is not None else cat.timing, lib))
        sizes = {st.digest: st.size for _, st in staged}
        tsizes = timing['sizes'] if timing is not None else {}
        objects = {}
        for d in sorted(S.root_digests(new)):
            if d in cat.objects:
                objects[d] = cat.objects[d]
            elif d in tsizes:
                objects[d] = S.ObjectInfo(tsizes[d], L.TIMING_CATEGORY)
            elif d in sizes:
                objects[d] = S.ObjectInfo(sizes[d], category)
            else:
                raise StoreError(E.ASSET_UNKNOWN, 'a root names content that is not stored')
        out = S.Catalog(new.store_id, new.generation, new.library, MappingProxyType(objects), new.builds, new.pins,
                        new.extensions, new.timing)
        self._check_transition(cat, out)
        return out

    @staticmethod
    def _check_transition(old: S.Catalog, new: S.Catalog) -> None:
        """An ordinary library edit may ADD and may re-arrange; it may never remove or rewrite retained musical
        material. Validated against the COMMITTED catalog, not only for internal consistency of the result:

        * every retained asset keeps its identity AND its content (a label may change);
        * every song stays; every published revision stays, unchanged (revisions are immutable);
        * a draft may be edited or replaced, and may leave only by becoming a published revision;
        * a setlist may be edited, reordered or extended; one a published build was made from may not vanish;
        * every content identity any root named before is still named by some root (a pin or an extension root can be
          released only when something else still retains the content);
        * published builds are untouched.

        Setlist membership never authorises removing a song or audio. There is deliberately no bypass parameter."""
        why = []
        new_assets = {a.asset_id: a for a in new.library.assets}
        for a in old.library.assets:
            n = new_assets.get(a.asset_id)
            if n is None:
                why.append(f'ASSET_REMOVED {a.asset_id}')
            elif n.digest != a.digest:
                why.append(f'ASSET_CONTENT_CHANGED {a.asset_id}')
        new_songs = {s.song_id: s for s in new.library.songs}
        for s in old.library.songs:
            n = new_songs.get(s.song_id)
            if n is None:
                why.append(f'SONG_REMOVED {s.song_id}')
                continue
            kept = n.revisions[:len(s.revisions)]
            if len(n.revisions) < len(s.revisions) or kept != s.revisions:
                why.append(f'REVISION_CHANGED {s.song_id}')
            if s.draft is not None and n.draft is None and len(n.revisions) <= len(s.revisions):
                why.append(f'DRAFT_DISCARDED {s.song_id}')
        new_setlists = {x.setlist_id for x in new.library.setlists}
        made_from = {b.setlist_id for b in old.builds}
        for x in old.library.setlists:
            if x.setlist_id not in new_setlists and x.setlist_id in made_from:
                why.append(f'SETLIST_REMOVED {x.setlist_id}')
        if new.builds != old.builds:
            why.append('BUILDS_CHANGED')
        lost = S.root_digests(old) - S.root_digests(new)
        if lost:
            why.append(f'RETENTION_ROOT_RELEASED {len(lost)}')
        if why:
            raise StoreError(E.DESTRUCTIVE_TRANSITION, 'an ordinary library edit may not remove or rewrite retained '
                             'material; removal and archival are explicit operator actions (V4.3)',
                             {'violations': why[:8]})

    # -- publication ------------------------------------------------------------------------------------------------
    def publish_build(self, setlist_id: str, *, policy: N.NormalizationPolicy | None = None, decisions=None,
                      expected_generation: int | None = None, build_id: str | None = None, timing=None) -> str:
        """Publish an immutable build of one retained setlist: resolve it, verify the complete closure (every object is
        read and hashed), pin one approved gain per asset, write the manifest once, commit the catalog. It does NOT
        activate, change the selection, start audio, mutate a published build or remove anything. Returns the build id.

        `timing` (V4T T3) is the caller's EXPLICIT per-song choice of an approved timing revision: None (the default; no timing, exactly
        the V4.2 behaviour), or a sequence of `T.PublishedTimingPin` and `(song_id, None)` entries. Nothing is ever chosen for the caller;
        see `cue.store.timing_pins`. A pin makes the build format 2 and derives the required capability `adaptive_timing`."""
        with self._mutex, self.shared.writers:
            self._need_writable()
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
            return self._publish(cat, bid, setlist_id, build, lambda: self._pin_gains(build, policy, decisions), timing=timing)

    def restore_build(self, setlist_id: str, entries, gains, policy, *, required, reserved, build_id: str | None = None,
                      expected_generation: int | None = None) -> str:
        """Re-create a published build from an ARCHIVE of one (F03) as a transaction of its own (a library restoration uses
        `commit_library(restored_build=...)` instead, so the library and its build are ONE atomic commit, R04). The exact
        revisions it pinned, its approved pinned gains and policy exactly as exported, and its capability metadata verbatim.
        Immutable like any build; it does NOT activate, change the selection, start audio or touch another build."""
        with self._mutex, self.shared.writers:
            self._need_writable()
            cat = self.catalog
            self._check_generation(expected_generation)
            bid, build, pinned, pol = self._resolve_restored_build(cat, setlist_id, entries, gains, policy, build_id)
            return self._publish(cat, bid, setlist_id, build, lambda: (pinned, pol), required=required, reserved=reserved)

    def _resolve_restored_build(self, cat, setlist_id, entries, gains, policy, build_id):
        bid = L.need_uuid(build_id) if build_id else L.new_id()
        if cat.build(bid) is not None or fsio.kind(self._p(L.BUILDS, bid + '.json')) is not None:
            raise StoreError(E.BUILD_EXISTS, 'a published build is immutable and its identity is taken')
        from ..domain.model import Build, BuildEntry
        try:
            sl = cat.library.setlist(setlist_id)
            rows = []
            for sid, rid in entries:
                rows.append(BuildEntry(sid, cat.library.song(sid).revision(rid)))
            by_id = {a.asset_id: a for a in cat.library.assets}
            need = []
            for e in rows:
                for c in e.revision.cues:
                    for l in c.layers:
                        if by_id[l.asset_id] not in need:
                            need.append(by_id[l.asset_id])
            build = Build(bid, setlist_id, tuple(rows), tuple(need))
        except (KeyError, StopIteration) as e:
            raise StoreError(E.INVALID_LIBRARY, 'the archived build names material this library does not hold') from e
        if [e.song_id for e in rows] != list(sl.songs):
            raise StoreError(E.INVALID_LIBRARY, 'the archived build does not follow the setlist order')
        pol = S.PinnedPolicy(**policy)
        pinned = {}
        for aid, g in gains.items():
            pg = S.PinnedGain(aid, **{k: g[k] for k in S._GAIN_KEYS})
            if aid not in {a.asset_id for a in need} or S.gain_problems(pg, pol) or pg.digest != by_id[aid].digest.value:
                raise StoreError(E.GAIN_NOT_PLAYABLE, 'an archived pinned gain is invalid or belongs to other content')
            pinned[aid] = pg
        if set(pinned) != {a.asset_id for a in need}:
            raise StoreError(E.GAIN_NOT_PLAYABLE, 'the archived pinned gains do not cover the build')
        return bid, build, pinned, pol

    def _prepare_restored_build(self, new_cat, spec: dict, old_cat=None, projected: bool = False):
        """Inside a library commit, BEFORE its commit point and BEFORE anything is written: resolve the archived build against
        the NEW library, verify its closure, encode its immutable manifest and return the catalog that would name it. Pure:
        nothing is created here, so a refusal (an identity already taken, a damaged closure) touches nothing. Returns
        (catalog, manifest bytes, the path it must be created at)."""
        bid, build, pinned, pol = self._resolve_restored_build(new_cat, spec['setlist_id'], spec['entries'], spec['gains'],
                                                               spec['policy'], spec['build_id'])
        bad = validate_build(build)
        if bad:
            raise StoreError(E.INVALID_LIBRARY, 'the resolved build is invalid',
                             {'violations': [f'{v.code} {v.path}' for v in bad][:8]})
        digests = tuple(sorted({a.digest.value for a in build.assets}))
        problems = self._closure_problems(build, {d: new_cat.objects[d].size for d in digests}) if not projected else []   # a projection: nothing is on disk yet
        if problems:
            raise StoreError(E.INTEGRITY_FAILED, 'the asset closure is incomplete or damaged',
                             {'problems': [p.as_dict() for p in problems[:8]]})
        if spec.get('exact'):
            # F07: a RESTORED published performance is the immutable performance that was archived, with exactly the requirements, stated names and
            # reserved metadata it was published with. Restoring is not publishing: nothing the destination's retained builds or songs carry is
            # added to it (a later publication inherits that, under the ordinary publication contract)
            inherit, inherited_reserved = (), {}
        else:
            inherit, inherited_reserved = self._inherited_capabilities([e.song_id for e in build.entries], new_cat)
        snap_lib = S.snapshot_library(new_cat.library, build)
        pins = tuple(sorted(spec.get('pins') or (), key=lambda p: p.song_id))
        if pins:
            # T5: an archive-carried published build that PINS timing is re-created exactly: each pin must verify, against the exact song
            # revision of this build, from documents this very transaction retains; nothing is chosen, defaulted or inferred
            if new_cat.timing is None:
                raise StoreError(E.TIMING_NOT_ENABLED, 'timing knowledge is not enabled in this store; a restore never makes the explicit '
                                 'one-way transition', {'reason': 'NOT_ENABLED'})
            revs = {e.song_id: e.revision.revision_id for e in build.entries}
            memo: dict = {}
            for p in pins:
                if p.song_id not in revs:
                    raise StoreError(E.TIMING_PIN_INVALID, 'a restored pin names a song the build does not contain', {'reason': 'SONG_NOT_IN_BUILD'})
                try:
                    if not projected:        # a projection holds no document bytes yet: the archive's reader verified each pin, and execution verifies it again
                        self._verify_pin(new_cat, snap_lib, revs[p.song_id], p, memo)
                except T.TimingError as e:
                    raise StoreError(E.TIMING_PIN_INVALID, 'a restored pin does not verify against the exact song revision of this build',
                                     {'reason': e.code, 'song_id': p.song_id}) from e
            digests = tuple(sorted(set(digests) | S.pin_digests(pins)))
            stated = set(spec.get('stated') or ()) | set(inherit)
            caps = tuple(sorted(set(CAP.required_for_revisions(e.revision for e in build.entries)) | set(CAP.required_for_pins(pins)) | stated))
        else:
            stated = set()
            caps = tuple(sorted(set(CAP.required_for_revisions(e.revision for e in build.entries)) | set(spec['required'])
                                | set(inherit)))
        reserved = self._merge_reserved([('retained builds', inherited_reserved), ('the archive', dict(spec['reserved'] or {}))])
        if old_cat is not None:
            self._guard_build_for_timing(old_cat, new_cat, bid, build, CAP.provenance(caps, pins, stated) if pins else caps, reserved)
        pb = S.PublishedBuild(bid, spec['setlist_id'], build, MappingProxyType(pinned), pol,
                              MappingProxyType({d: new_cat.objects[d].size for d in sorted({a.digest.value for a in build.assets})}),
                              new_cat.generation, '', 0, snap_lib, caps, MappingProxyType(reserved), pins,
                              tuple(sorted(stated)) if pins else ())
        if pins:
            self._guard_performance(new_cat, pb)          # the immutable performance as ONE recoverable export, before the build exists
        data = S.encode_build(pb, self.store_id, snap_lib)
        self._check_readable(data, S.decode_build, self.store_id, bid)
        rec = S.BuildRecord(bid, spec['setlist_id'], fsio.sha256_bytes(data), len(data), new_cat.generation, digests)
        path = self._p(L.BUILDS, bid + '.json')
        return (S.Catalog(new_cat.store_id, new_cat.generation, new_cat.library, new_cat.objects, new_cat.builds + (rec,),
                          new_cat.pins, new_cat.extensions, new_cat.timing), data, path)

    def _inherited_capabilities(self, song_ids, cat, projected=None) -> tuple:
        """R04/N02: the capability PROVENANCE of songs, from every retained build that includes any of them: an unsupported
        required capability stays a requirement of whatever publishes or exports those songs, and the opaque reserved
        metadata that accompanies a build travels with them whether or not a capability is currently unsupported. Nothing is
        interpreted. Fail closed: a retained build whose manifest cannot be read and which MAY include one of these songs
        (its setlist names one, or its audio overlaps theirs) makes the provenance unknown and the operation refuses; missing
        provenance is never evidence of no requirement. Conflicting opaque values for one key are never silently overwritten.
        `projected` = (build id, its song ids, its required names, its reserved metadata) is a build that is being published or
        restored in the transaction under evaluation: it is counted exactly as if it were retained, without being written (F15).
        Returns (capability names, reserved metadata)."""
        names, sources = set(), []
        ids = set(song_ids)
        lib = cat.library
        by_id = {s.song_id: s for s in lib.songs}
        mine = set()
        for sid in ids:
            if sid in by_id:
                mine |= self._song_digests_in(by_id[sid], lib)
        for rec in sorted(cat.builds, key=lambda r: r.library_generation):
            try:
                pb, _ = self._load_build(rec.build_id)
            except Exception:
                pb = None
            if pb is None:
                try:
                    named = bool(ids & set(lib.setlist(rec.setlist_id).songs))
                except Exception:
                    named = False
                if named or (mine & set(rec.digests)):
                    raise StoreError(E.CAPABILITY_PROVENANCE, 'a retained published build that may include this material '
                                     'cannot be read, so its capability requirements are unknown', {'build_id': rec.build_id})
                continue
            if not ids & {e.song_id for e in pb.build.entries}:
                continue
            # a build that pins timing REQUIRES adaptive_timing because of its own dependency; that is not provenance of the songs, so a
            # later timing-independent publication of the same songs does not inherit it. A requirement it STATES or inherits is provenance
            # even when its pins derive the same name: the persisted `stated` set decides, nothing is reconstructed
            names.update(CAP.unsupported(CAP.provenance(pb.required, pb.pins, pb.stated)))
            if pb.reserved:
                sources.append((rec.build_id, dict(pb.reserved)))
        if cat.timing is not None:
            # D-T5-5: provenance retained on the SONG itself (restored or carried from a retired build) is applicable provenance exactly like that of a
            # retained build, and exactly as long as the song is retained
            for sid in sorted(ids):
                sp = cat.timing.provenance.get(sid)
                if sp is not None:
                    names.update(sp.names)
                    if sp.reserved:
                        sources.append((f'song {sid}', dict(sp.reserved)))
        if projected is not None and ids & set(projected[1]):
            names.update(CAP.unsupported(projected[2]))
            if projected[3]:
                sources.append((projected[0], dict(projected[3])))
        return tuple(sorted(names)), self._merge_reserved(sources)

    @staticmethod
    def _song_digests_in(song, lib) -> set:
        by_id = {a.asset_id: a.digest.value for a in lib.assets}
        cues = [c for r in song.revisions for c in r.cues] + (list(song.draft.cues) if song.draft else [])
        return {by_id[l.asset_id] for c in cues for l in c.layers if l.asset_id in by_id}

    @staticmethod
    def _merge_reserved(sources) -> dict:
        """Merge opaque reserved metadata from several named sources; two sources that disagree about one key are refused."""
        out, owner = {}, {}
        for who, doc in sources:
            for k, v in doc.items():
                if k in out and out[k] != v:
                    raise StoreError(E.CAPABILITY_PROVENANCE, 'two sources carry different opaque metadata for the same '
                                     'capability; neither is overwritten', {'key': str(k)[:64], 'sources': [owner[k], who]})
                out[k], owner[k] = v, who
        return out

    def capability_provenance(self, song_ids) -> tuple:
        """(unsupported required capability names, reserved metadata) a selection of retained songs carries (N02): what an
        export of those songs must carry so a restore cannot lose it. Raises CAPABILITY_PROVENANCE when unknown or conflicting."""
        with self._mutex:
            return self._inherited_capabilities(list(song_ids), self.catalog)

    def song_provenance(self, song_ids) -> dict:
        """D-T5-5: {song_id: (unsupported capability names, reserved metadata)} for each selected song that has any, each judged on its OWN (the
        retained builds that include it and what the song retains independently). Raises CAPABILITY_PROVENANCE when unknown or conflicting."""
        with self._mutex:
            out = {}
            for sid in dict.fromkeys(song_ids):
                names, reserved = self._inherited_capabilities([sid], self.catalog)
                if names or reserved:
                    out[sid] = (tuple(names), dict(reserved))
            return out

    def _publish(self, cat, bid, setlist_id, build, pin, *, required=(), reserved=None, timing=None) -> str:
        """Everything after the build is resolved: verify the complete closure, pin, write once, commit the catalog."""
        bad = validate_build(build)
        if bad:
            raise StoreError(E.INVALID_LIBRARY, 'the resolved build is invalid',
                             {'violations': [f'{v.code} {v.path}' for v in bad][:8]})
        audio = tuple(sorted({a.digest.value for a in build.assets}))
        problems = self._closure_problems(build, {d: cat.objects[d].size for d in audio})
        if problems:
            raise StoreError(E.INTEGRITY_FAILED, 'the asset closure is incomplete or damaged',
                             {'problems': [p.as_dict() for p in problems[:8]]})
        snap_lib = S.snapshot_library(cat.library, build)
        pins = self._resolve_pins(cat, build, snap_lib, timing)          # explicit, exact, verified: nothing chosen for the caller
        digests = tuple(sorted(set(audio) | S.pin_digests(pins)))        # the build's retention closure: audio and both documents of every pin
        gains, pol = pin()
        inherit, inherited_reserved = self._inherited_capabilities([e.song_id for e in build.entries], cat)
        caps = tuple(sorted(set(CAP.required_for_revisions(e.revision for e in build.entries)) | set(required) | set(inherit)
                            | set(CAP.required_for_pins(pins))))
        stated = set(required) | set(inherit)
        provenance = CAP.provenance(caps, pins, stated)        # the very function later inspection uses: admission judges what the build will carry
        merged = self._merge_reserved([('retained builds', inherited_reserved), ('this publication', dict(reserved or {}))])
        pb = S.PublishedBuild(bid, setlist_id, build, MappingProxyType(gains), pol,
                              MappingProxyType({d: cat.objects[d].size for d in audio}), cat.generation + 1,
                              '', 0, snap_lib, caps, MappingProxyType(merged), pins, tuple(sorted(stated)) if pins else ())
        if pins:
            self._guard_performance(cat, pb)          # scope 2 (T3): the immutable performance as ONE recoverable export; before the build exists
        self._guard_build_for_timing(cat, cat, bid, build, provenance, merged)       # scope 1 (T2 F15): each timing-bearing song's Full scope
        data = S.encode_build(pb, self.store_id, snap_lib)
        rec = S.BuildRecord(bid, setlist_id, fsio.sha256_bytes(data), len(data), cat.generation + 1, digests)
        new_cat = S.Catalog(cat.store_id, cat.generation + 1, cat.library, cat.objects, cat.builds + (rec,),
                            cat.pins, cat.extensions, cat.timing)
        cdata = S.encode_catalog(new_cat)
        if pins:
            self._admit_timing_catalog(len(cdata))      # F04: the timing admission ceiling, on the actual projected catalog, before anything is written
        self._check_readable(data, S.decode_build, self.store_id, bid)
        self._check_readable(cdata, S.decode_catalog, self.store_id)
        old_cat = len(S.encode_catalog(cat))
        cdelta = max(0, L.alloc(len(cdata)) - L.alloc(old_cat))
        reqs = [Request('published', L.alloc(len(data)), L.alloc(len(data)) + 2 * L.ALLOC_BLOCK, 'temporary'),
                Request('created', cdelta, cdelta + L.alloc(len(cdata)) + 3 * L.ALLOC_BLOCK, 'temporary')]
        before = (cat.generation, self.selection.seq if self.selection else 0)
        with Admission(self.shared, reqs) as adm:
            txn, sdir = self._begin_in(adm)
            owned = []                          # the manifest is removed on failure ONLY if this transaction created it
            try:
                it = S.Intent(txn, 'publish', before[0], before[1], digests)
                self._write_intent(it, sdir, 'intent')
                adm.recheck(0, reqs[0].peak_bytes)
                self._write_intent(S.Intent(txn, 'publish', before[0], before[1], digests, bid), sdir, 'intent')
                owned.append(bid)
                try:
                    fsio.create_noreplace(self._p(L.BUILDS, bid + '.json'), data, sdir, self.fault, 'build', 0o444,
                                          keep_as=self._staged_manifest_name(bid))
                except FileExistsError:
                    self._write_intent(it, sdir, 'intent')
                    raise StoreError(E.BUILD_EXISTS, 'a published build is immutable and its identity is taken') from None
                adm.recheck(1, reqs[1].peak_bytes)
                self.fault('catalog.before')
                self._commit_point(self._p(L.CATALOG), cdata, sdir, 'catalog')
            except _Uncertain as u:
                raise self._uncertain_outcome(u, txn, 'build publication', adm, before) from u
            except Exception as e:
                b = self._p(L.BUILDS, bid + '.json')
                extra = {}
                try:                          # never visible (the catalog does not name it); removed BEFORE its intent
                    kept = self._retained(*self._rollback_manifest(bid, sdir)) if owned else 0     # evidence first, staging after
                    if kept:
                        extra = {'published': kept}
                except OSError:
                    extra = {'published': fsio.physical_bytes(b)}
                res = self._failed_residue(txn, sdir, [])          # the staging (and its ownership evidence) goes only now
                self._abort(adm, [extra, res])
                if isinstance(e, OSError):
                    raise self._wrap_oserror(e) from e
                raise
            # ---- committed and durable: nothing below can reach a pre-commit handler, and none of it raises
            self.catalog = new_cat
            left = self._after_commit(txn, sdir)
            self._settle(adm, [(L.alloc(len(data)), 0), (cdelta, 0)], left)
        self._diagnostics()
        return bid

    def _observe_now(self, digest: str, size: int | None) -> str | None:
        """An observation made on behalf of a lower layer (object reuse or replacement): recorded and propagated to every
        dependent build IMMEDIATELY, before the caller can attempt a repair that may fail."""
        if self.catalog is None or digest not in self.catalog.objects:
            return self.objects.verify(digest, size)          # content nobody retains: nothing depends on it, nothing to record
        try:
            return self._observe(digest, size)
        finally:
            self._flush_observations()

    def _closure_problems(self, build, sizes: dict) -> list:
        out = []
        for d, size in sizes.items():
            code = self._observe(d, size)
            if code:
                out.append(Problem(code, d[:16], 'required asset'))
        self._flush_observations()                  # recorded even though the publication is about to be refused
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
            self._note_manifest_damage(build_id, prob.code)
            raise StoreError(E.BUILD_UNKNOWN if prob.code == E.BUILD_MISSING and self.catalog.build(build_id) is None
                             else E.ACTIVATION_REFUSED, prob.message, {'reason': prob.code})
        present, bad = {}, {}
        for a in pb.build.assets:
            d = a.digest.value
            code = self._observe(d, pb.objects[d])
            if code is None:
                present[a.asset_id] = a.digest
                continue
            bad[d] = code
            if fsio.kind(self.objects.path(d)) == 'file':
                try:
                    present[a.asset_id] = ContentDigest('sha256', fsio.sha256_path(self.objects.path(d))[0])
                except (OSError, StoreError):
                    pass
        findings = self._pin_findings(pb) if pb.pins else []      # shared timing documents: the same observation, propagated to every dependent build
        self._flush_observations()                  # every build sharing this content is affected, not only this one
        unavailable = any(s.startswith('unverified:') for s, _ in findings)
        if unavailable:                             # not established damage: a verification that could not be performed
            self._prepared.pop(build_id, None)
            raise StoreError(E.ACTIVATION_REFUSED, 'the build cannot be selected: a pinned timing document could not be verified',
                             {'reason': E.OBJECT_UNREADABLE})
        ready = selected_build_readiness(pb.build, present)
        if not ready.ready:
            raise StoreError(E.ACTIVATION_REFUSED, f'the build cannot be selected: {ready.reason}',
                             {'reason': ready.reason, 'assets': list(ready.detail)[:8]})
        if findings:                                   # the timing dependency: the SAME verification as publication (T3); never substituted
            self._prepared.pop(build_id, None)
            self._damaged[build_id] = tuple(sorted({E.TIMING_PIN_INVALID} | set(self._damaged.get(build_id, ()))))
            self._publish_snapshot()
            raise StoreError(E.ACTIVATION_REFUSED, 'the build cannot be selected: its pinned timing dependency does not verify',
                             {'reason': E.TIMING_PIN_INVALID, 'findings': [[a, b] for a, b in findings[:8]]})
        return pb

    @staticmethod
    def _refuse_unsupported_timing(pb) -> None:
        """D-T3-1: a performance that GENUINELY depends on timing the engine cannot provide is never selected: replacing a working
        performance with one the store already knows it cannot play helps nobody. Raised after structural verification and before any write.
        A build whose unsupported requirement is merely stated (the legacy V4.3 opaque contract) keeps its report-only meaning."""
        missing = CAP.unsupported(CAP.required_for_pins(pb.pins))
        if missing:
            raise StoreError(E.ACTIVATION_REFUSED, 'the build cannot be selected: it depends on a capability this release does not provide',
                             {'reason': 'CAPABILITY_UNSUPPORTED', 'missing_capabilities': list(missing), 'build_id': pb.build_id})

    def _commit_selection(self, kind: str, new: S.Selection, build_id: str, digests, idle) -> None:
        sel = self.selection
        data = S.encode_selection(new)
        self._check_readable(data, S.decode_selection, self.store_id)
        req = Request('created', 0, 3 * L.ALLOC_BLOCK + L.alloc(len(data)), 'temporary')
        before = (self.catalog.generation, sel.seq)
        with Admission(self.shared, [req]) as adm:
            txn, sdir = self._begin_in(adm)
            try:
                it = S.Intent(txn, kind, before[0], before[1], tuple(sorted(digests)), build_id)
                self._write_intent(it, sdir, 'intent')
                adm.recheck(0, req.peak_bytes)
                if not self._idle(idle):
                    raise StoreError(E.NOT_IDLE, 'selection is refused while a cue is playing or the state is unknown')
                self.fault('selection.before')
                self._commit_point(self._p(L.SELECTION), data, sdir, 'selection')
            except _Uncertain as u:
                raise self._uncertain_outcome(u, txn, kind, adm, before) from u
            except Exception as e:                      # PRE-commit only: the try-block ends at the commit point
                self._abort(adm, [self._failed_residue(txn, sdir, [])])
                if isinstance(e, OSError):
                    raise self._wrap_oserror(e) from e
                raise
            # ---- committed and durable: nothing below can reach a pre-commit handler, and none of it raises
            self.selection = new
            left = self._after_commit(txn, sdir)
            self._settle(adm, [(0, 0)], left)

    def activate(self, build_id: str, *, idle) -> dict:
        """Explicit, idle-only selection of a published build. Verifies the complete closure (reads every asset), then
        commits active and previous in ONE atomic replacement. Starts no audio. The result separates what the build IS
        (supported by the existing engine?) from whether it is READY (verified in this session): activation verifies
        the closure, so a successfully activated build is prepared; nothing is approximated."""
        with self._mutex, self.shared.writers:
            self._need_selection()
            bid = L.need_uuid(build_id)
            if not self._idle(idle):
                raise StoreError(E.NOT_IDLE, 'activation is refused while a cue is playing or the state is unknown')
            sel = self.selection
            if sel.active == bid:
                raise StoreError(E.ALREADY_ACTIVE, 'this build is already the active performance')
            pb = self._validate_for_selection(bid)
            self._refuse_unsupported_timing(pb)
            self._mark_prepared(pb)
            new = S.Selection(self.store_id, sel.seq + 1, bid, sel.active)
            self._commit_selection('activate', new, bid, [a.digest.value for a in pb.build.assets], idle)
            self._diagnostics()
            return self._selection_result(new, pb)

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
            self._refuse_unsupported_timing(pb)
            self._mark_prepared(pb)
            new = S.Selection(self.store_id, sel.seq + 1, sel.previous, sel.active)
            self._commit_selection('rollback', new, sel.previous, [a.digest.value for a in pb.build.assets], idle)
            self._diagnostics()
            return self._selection_result(new, pb)

    @staticmethod
    def _selection_result(new: S.Selection, pb) -> dict:
        ok, why = playback_support(pb.build, pb.required)
        return {'active': new.active, 'previous': new.previous, 'playback_supported': ok, 'playback_reasons': list(why),
                'missing_capabilities': list(CAP.unsupported(pb.required)),
                'prepared': True, 'playback_ready': ok, 'audio_started': False}

    # -- preparation: the boundary between "valid on disk once" and "ready now" ------------------------------------
    def _observe(self, digest: str, size: int | None) -> str | None:
        """The ONE way the store verifies an object: it reads and hashes it, and whatever it learns is recorded against
        the content identity and propagated to every dependent build before the caller decides anything else. A
        verification that could not be performed (`OBJECT_UNREADABLE`) is recorded as such, not as damage."""
        code = self.objects.verify(digest, size)
        if code is None:
            self._bad_digests.pop(digest, None)
        else:
            self._pending_obs[digest] = code
        return code

    def _flush_observations(self) -> None:
        if self._pending_obs:
            obs, self._pending_obs = self._pending_obs, {}
            self._note_damage(obs)

    def _record_finding(self, digest: str, code: str) -> None:
        """Record ONE finding about a content identity. A CONFIRMED code (missing, wrong size, wrong digest, invalid document) is replaced only
        by another conclusive observation. A verification that could not be performed (`OBJECT_UNREADABLE`) establishes nothing, so it never
        erases a finding that was already established (V4T T4, PR 37 carry-forward): it is recorded only for content nothing is known about.
        A conclusive clean result is `_bad_digests.pop` (the callers that verified), never this method."""
        if code == E.OBJECT_UNREADABLE and self._bad_digests.get(digest, E.OBJECT_UNREADABLE) != E.OBJECT_UNREADABLE:
            return
        self._bad_digests[digest] = code

    def _note_manifest_damage(self, build_id: str, code: str) -> None:
        """A damaged manifest is a fact about that build only."""
        if self.catalog is None or self.catalog.build(build_id) is None:
            return
        self._prepared.pop(build_id, None)
        self._damaged[build_id] = (code,)
        try:
            self._publish_snapshot()
        except Exception as e:
            self._note_cleanup_failure('diagnostics', e)

    def _note_damage(self, bad: dict) -> None:
        """Record an integrity observation about content identities and propagate it to EVERY published build that
        depends on them: their preparation is withdrawn and they are reported damaged, whichever build was being
        inspected when the damage was found. A repair never restores preparation: only a fresh `prepare` does."""
        for d, code in bad.items():
            self._record_finding(d, code)
        for rec in self.catalog.builds:
            hit = {self._bad_digests[d] for d in rec.digests if d in self._bad_digests}
            if hit:
                self._prepared.pop(rec.build_id, None)
                real = {c for c in hit if c != E.OBJECT_UNREADABLE}
                if real:                                     # confirmed damage
                    self._damaged[rec.build_id] = tuple(sorted(real | set(self._damaged.get(rec.build_id, ()))))
                else:                                        # could not be verified: not the same condition
                    self._unverifiable[rec.build_id] = ('VERIFICATION_UNAVAILABLE',)
        try:
            self._publish_snapshot()
        except Exception as e:
            self._note_cleanup_failure('diagnostics', e)

    def _mark_prepared(self, pb) -> None:
        self._prepared[pb.build_id] = pb
        self._damaged.pop(pb.build_id, None)
        self._unverifiable.pop(pb.build_id, None)

    def prepare(self, build_id: str | None = None) -> dict:
        """Verify the complete closure of the active (or a named) build NOW (every asset read and hashed) and, only on
        success, mark it prepared for this session. History proves nothing: a build activated yesterday is not ready
        after a restart until this has passed. Blocking I/O for management and startup preparation, never for GO,
        STOP, navigation or HID. Failure marks the build damaged (and only that build) and raises with the reason."""
        with self._mutex:
            self._need_catalog()
            bid = L.need_uuid(build_id) if build_id else (self.selection.active if self.selection else None)
            if bid is None or self.catalog.build(bid) is None:
                raise StoreError(E.BUILD_UNKNOWN, 'no such published build to prepare')
            try:
                pb = self._validate_for_selection(bid)
            except StoreError as e:
                self._prepared.pop(bid, None)
                if bid not in self._damaged and bid not in self._unverifiable:
                    self._damaged[bid] = (str(e.detail.get('reason') or e.code),)
                self._publish_snapshot()
                raise
            self._mark_prepared(pb)
            self._publish_snapshot()
            ok, why = playback_support(pb.build, pb.required)
            return {'build_id': bid, 'prepared': True, 'playback_supported': ok, 'playback_reasons': list(why),
                    'missing_capabilities': list(CAP.unsupported(pb.required))}

    def readiness(self, build_id: str) -> tuple:
        """(state, reasons): 'prepared', 'unverified' (nothing known to be wrong, nothing verified this session) or
        'damaged' with the stable problem codes. Pure in-memory read."""
        if build_id in self._damaged:
            return 'damaged', self._damaged[build_id]
        if self._uncertain and self._uncertain.get('selection') and self.selection \
                and build_id == self.selection.active:
            return 'unreconciled', ('SELECTION_UNRECONCILED',)       # the selection's durability is not confirmed
        if build_id in self._prepared:
            return 'prepared', ()
        if build_id in self._unverifiable:
            return 'unverified', self._unverifiable[build_id]
        return 'unverified', ('NOT_PREPARED',)

    def playback_plan(self, build_id: str | None = None) -> tuple:
        """The cues of the active (or a named) build as the existing engine would play them: object path and pinned
        gain, in build order. Three independent gates, each with its own stable refusal: the build must exist
        (BUILD_UNKNOWN), be representable by the existing engine (PLAYBACK_UNSUPPORTED: composite scheduling is V5; never
        flattened or approximated) and be PREPARED in this session and not known damaged (PLAYBACK_NOT_READY). It reads
        memory only (no hashing, no scan, no I/O, no lock), so it can never stall a playback path. The pinned gain is
        read, never recomputed."""
        cat, sel = self.catalog, self.selection
        if cat is None or self.state == UNAVAILABLE or self._lock_fd is None:
            raise StoreError(E.STORE_UNAVAILABLE, 'the durable store is not available')
        bid = build_id or (sel.active if sel else None)
        if bid is None or cat.build(bid) is None:
            raise StoreError(E.BUILD_UNKNOWN, 'no performance is selected' if bid is None else 'unknown build')
        state, why = self.readiness(bid)
        pb = self._prepared.get(bid)
        ok, reasons = self._snapshot.playback.get(bid, (True, ()))
        if not ok:
            raise StoreError(E.PLAYBACK_UNSUPPORTED, 'the build uses cue forms the playback engine cannot play',
                             {'reasons': list(reasons)})
        if state != 'prepared' or pb is None:
            raise StoreError(E.PLAYBACK_NOT_READY, 'the build is not verified for playback: ' + ', '.join(why),
                             {'state': state, 'reasons': list(why)})
        by_id = {a.asset_id: a for a in pb.build.assets}
        plan = []
        for e in pb.build.entries:
            for c in e.revision.cues:
                a = by_id[c.layers[0].asset_id]
                plan.append(CuePlan(e.song_id, c.cue_id, c.label, a.digest.value, self.objects.path(a.digest.value),
                                    pb.gains[a.asset_id].gain_db))
        return tuple(plan)

    # -- backup and archival evidence (V4.3) ------------------------------------------------------------------------
    def _scan_evidence(self):
        """Read every evidence document (bounded, strict, never following links): (docs, problems, unreadable count). History only: an unreadable
        document is reported (EVIDENCE_UNREADABLE) and does not count as coverage; it never blocks collection because it names nothing the store
        must keep. F15: it is COUNTED, because an unreadable document could be a newer archival; the unreadable history is never taken as empty."""
        docs, problems, bad, d = {}, [], 0, self._p(L.RECEIPTS)
        try:
            names = sorted(os.listdir(d))
        except FileNotFoundError:                    # F17: the directory exists from the first open on; a missing one is LOSS, never an empty history
            problems.append(Problem(E.EVIDENCE_UNREADABLE, 'receipts', 'the evidence directory is missing'))
            return docs, problems, 1
        except OSError as e:
            problems.append(Problem(E.EVIDENCE_UNREADABLE, 'receipts', getattr(e, 'strerror', None) or 'the evidence directory cannot be listed'))
            return docs, problems, 1
        if len(names) > 4 * (EV.KEEP_VERIFIED + EV.KEEP_RESTORES + EV.KEEP_TOMBSTONES + EV.KEEP_FAILED):
            problems.append(Problem(E.EVIDENCE_UNREADABLE, 'receipts', 'too many evidence entries; not read'))
            return docs, problems, 1
        for n in names:
            p = os.path.join(d, n)
            try:
                if not n.endswith('.json') or not L.is_uuid(n[:-5]) or fsio.kind(p) != 'file':
                    raise StoreError(E.STORE_CORRUPT, 'unexpected entry')
                docs[n[:-5]] = EV.decode(fsio.parse_json(fsio.read_bounded(p, EV.MAX_DOC_BYTES)), self.store_id, n[:-5])
            except (StoreError, OSError) as e:
                bad += 1
                problems.append(Problem(E.EVIDENCE_UNREADABLE, f'receipts/{n[:40]}', getattr(e, 'message', str(e))))
        return docs, problems, bad

    def _load_evidence(self) -> None:
        docs, problems, bad = self._scan_evidence()
        if self._evidence_dir_missing:
            problems.append(Problem(E.EVIDENCE_UNREADABLE, 'receipts', 'the evidence directory was missing and was recreated empty'))
            bad += 1
        self._problems.extend(problems)
        self._evidence_unreadable = bad
        self._evidence = docs
        self._evidence_uncertain &= set(docs)

    def _evidence_history(self) -> str:
        """F15: is the archival history trustworthy enough to prove that a song identity was never archived? (see `EV.archived_identity_verdict`)"""
        if self._evidence_unreadable:
            return EV.HISTORY_UNREADABLE
        if any(isinstance(self._evidence.get(i), EV.Tombstone) for i in self._evidence_uncertain):
            return EV.HISTORY_UNCONFIRMED
        return EV.HISTORY_COMPLETE

    def check_archived_identities(self, export_id: str, song_ids) -> dict:
        """F15: the authoritative last word on restoring `song_ids` under their ORIGINAL identities from the archive `export_id`. Evaluated against
        the evidence as it is now: the directory is read again (evidence changes without advancing the catalog generation) and the same pure
        verdict as restore planning is applied. {song_id: stable reason} of the identities that may not be reused (empty when all may)."""
        with self._mutex:
            return self._archived_identity_refusals(export_id, song_ids)

    def _archived_identity_refusals(self, export_id: str, song_ids) -> dict:
        if self.catalog is None or self.catalog.timing is None:
            return {}                                       # a store that never crossed the timing transition keeps its V4.3 behaviour
        docs, _, bad = self._scan_evidence()
        history = EV.HISTORY_UNREADABLE if (bad or self._evidence_unreadable) else self._evidence_history()
        gen = self.catalog.generation
        tombs = [d for d in docs.values() if isinstance(d, EV.Tombstone) and d.effective_generation <= gen]
        rcpts = [d for d in self._evidence.values() if isinstance(d, EV.Receipt)] + [d for d in docs.values() if isinstance(d, EV.Receipt)]
        out = {}
        for sid in song_ids:
            why = EV.archived_identity_verdict(history, tombs, rcpts, export_id, sid, self.catalog.timing.archival)
            if why is not None:
                out[sid] = why
        return out

    def _evidence_view(self) -> tuple:
        """(evidence_seq, receipts, restores, tombstones) for the snapshot. A receipt whose durability is unconfirmed is
        shown as `unverified`; a `started` one of no running export is an interrupted attempt. Tombstones count only once
        the catalog has reached their generation."""
        from dataclasses import replace
        docs = list(self._evidence.values())
        gen = self.catalog.generation if self.catalog else 0
        running = set(self._active_exports.values())
        rc = []
        for d in sorted((x for x in docs if isinstance(x, EV.Receipt)), key=lambda x: x.seq):
            if d.receipt_id in self._evidence_uncertain and d.verified:
                d = replace(d, status='unverified')
            elif d.status == EV.STARTED and d.receipt_id not in running:
                d = replace(d, status=EV.INTERRUPTED)
            rc.append(d)
        rs = tuple(sorted((x for x in docs if isinstance(x, EV.RestoreRecord)), key=lambda x: x.seq))
        ts = tuple(sorted((x for x in docs if isinstance(x, EV.Tombstone) and x.effective_generation <= gen),
                          key=lambda x: x.seq))
        return max((x.seq for x in docs), default=0), tuple(rc), rs, ts

    def _next_seq(self) -> int:
        return max((x.seq for x in self._evidence.values()), default=0) + 1

    def _put_evidence(self, doc, data: bytes) -> bool:
        """Write one evidence document by stage-and-rename. True when durable; False when the rename happened but the
        directory synchronisation is not confirmed (the document is then never counted as coverage until `reconcile`).
        Any failure BEFORE the rename raises and leaves the previous document, if any, untouched."""
        ident = EV.ident(doc)
        if len(data) > EV.MAX_DOC_BYTES:
            raise StoreError(E.LIMIT_EXCEEDED, 'an evidence document would exceed its bound')
        try:
            fsio.atomic_replace(self._p(L.RECEIPTS, ident + '.json'), data, self._p(L.STAGING), self.fault, 'evidence')
            durable = True
        except fsio.CommitUnconfirmed as cu:
            durable = cu.durable
            if not durable:
                self._evidence_uncertain.add(ident)
        self._evidence[ident] = doc
        return durable

    def _drop_evidence(self, ident: str) -> None:
        try:
            os.unlink(self._p(L.RECEIPTS, ident + '.json'))
        except FileNotFoundError:
            pass
        self._evidence.pop(ident, None)
        self._evidence_uncertain.discard(ident)

    def _compact_evidence(self) -> None:
        """Bounded history (ADR 0031). Best effort and total: a failure leaves more history, never less evidence. F15: individual tombstones are
        dropped ONLY after the summary that replaces them is durably established; a failed or unconfirmed summary write drops nothing; the previous
        summary is dropped only after the new one is durable."""
        try:
            victims = EV.compaction_victims(self._evidence.values())
            dropped = [self._evidence[v] for v in victims if isinstance(self._evidence.get(v), EV.Tombstone) and not self._evidence[v].summary]
            if dropped and self.catalog is not None and self.catalog.timing is not None:   # F13 (timing stores; a legacy store keeps its V4.3 evidence exactly)
                if not self._write_tombstone_summary(max(d.seq for d in dropped)):
                    return                                  # not confirmed durable: keep EVERYTHING (more evidence, never less)
                victims = EV.compaction_victims(self._evidence.values())
            for v in victims:
                try:
                    self._drop_evidence(v)
                except OSError as e:
                    self._note_cleanup_failure('receipts', e)
            if victims:
                try:
                    fsio.fsync_dir(self._p(L.RECEIPTS))
                except OSError:
                    pass
        except Exception as e:
            self._note_cleanup_failure('receipts', e if isinstance(e, OSError) else OSError(str(e)))

    def _seed_ledger(self, cat) -> 'TR.ArchivalLedger':
        """F17: the FIRST archival of a timing store whose archival history was never established (it predates the ledger). Seeded from the evidence that
        is readable NOW; `truncated` unless that evidence is complete and trustworthy (unreadable, unconfirmed, a missing directory, a summary tombstone).
        Nothing earlier can be proven: this is the only inference, made once, and stated (`truncated`) whenever it is not justified."""
        gen = cat.generation
        tombs = sorted((d for d in self._evidence.values() if isinstance(d, EV.Tombstone) and not d.summary and d.effective_generation <= gen),
                       key=lambda d: d.seq)
        rcpt = {d.receipt_id: d.export_id for d in self._evidence.values() if isinstance(d, EV.Receipt)}
        cur = {}
        for t in tombs:
            cur[t.song_id] = (t.song_id, t.archive_export_id or (rcpt.get(t.backed_by) if t.backed_by else None), len(cur) + 1)
        rows = sorted(cur.values(), key=lambda e: e[2])
        led = TR.ArchivalLedger(len(rows), tuple(sorted(rows)),
                                self._evidence_history() != EV.HISTORY_COMPLETE or any(isinstance(d, EV.Tombstone) and d.summary for d in self._evidence.values()))
        return led

    def _write_tombstone_summary(self, floor: int) -> bool:
        """The ONE summary tombstone: compaction dropped individual archival tombstones up to `floor`. It carries no song and no identity; it makes
        restore planning conservative (an unseen song identity is restored as a copy) because absence of a tombstone is no longer proof of absence.
        True only when the summary is durable (the rename happened AND the directory synchronisation is confirmed); an unconfirmed summary is
        confirmed again here, and while it is not, nothing it would replace may be dropped."""
        old = [d for d in self._evidence.values() if isinstance(d, EV.Tombstone) and d.summary]
        t = EV.Tombstone(L.new_id(), self._next_seq(), 'compacted-history', 'archival history compacted', 0, 0, None, None,
                         old[-1].clock if old else 'unavailable', None, True)
        durable = self._put_evidence(t, EV.encode_tombstone(t, self.store_id))
        if not durable:
            try:
                fsio.fsync_dir(self._p(L.RECEIPTS))
                self._evidence_uncertain.discard(t.tombstone_id)
                durable = True
            except OSError:
                durable = False
        return durable

    def _small_admission(self, nbytes: int, extra: int = 0):
        n = L.alloc(nbytes)
        return Admission(self.shared, [Request('created', n, n + L.alloc(extra) + 4 * L.ALLOC_BLOCK, 'temporary')]), n

    def begin_attempt(self, *, profile: str, scope: str, setlist_id: str | None, songs, closure, export_id: str,
                      media_id: str | None, media_label: str, clock: str, fingerprints=(), identity: str | None = None,
                      expected_generation: int | None = None, expected_selection: int | None = None,
                      build_id: str | None = None) -> dict:
        """Start an export attempt: protect the closure for its duration (a pending intent, a retention root) and persist a
        `started` receipt BEFORE the first byte goes to the medium, so a process that dies leaves evidence of an
        interrupted attempt. Holds no lock afterwards: the long stream does not block other store transactions."""
        with self._mutex, self.shared.writers:
            self._need_writable(evidence=False)
            # R03: the attempt is admitted only against the very state the plan was made from; the closure is protected by an
            # intent committed under the SAME writers lock, so nothing can change between this check and that protection
            self._check_generation(expected_generation)
            if expected_selection is not None and expected_selection != (self.selection.seq if self.selection else 0):
                raise StoreError(E.REVISION_CONFLICT, 'the selection changed since it was read')
            have = set(closure)
            if profile == 'full' and self.catalog.timing is not None:
                # defence in depth (T5): an attempt at a COMPLETE backup must protect EVERY timing document of the songs it names; an export whose
                # closure lacks one (a format 1 export, or an incomplete timing-aware one) is never an attempt at a complete backup
                held = sorted(s[0] for s in songs if not self.catalog.timing.song(s[0]).empty
                              and not self.catalog.timing.song(s[0]).digests() <= have)
                if held:
                    raise StoreError(E.TIMING_BACKUP_UNSUPPORTED, 'a complete backup of songs that hold timing knowledge must carry that '
                                     'knowledge', {'songs': held[:16]})
            if build_id is not None:        # likewise: a performance that pins timing is exported only with the documents of every pin
                pb, _ = self._load_build(L.need_uuid(build_id))
                if pb is None or not S.pin_digests(pb.pins) <= have:
                    raise StoreError(E.TIMING_BACKUP_UNSUPPORTED, 'a complete backup of a performance that pins timing knowledge must carry '
                                     'its pinned documents', {'build_id': build_id})
            digests = tuple(sorted({L.need_sha(d) for d in closure}))
            if len(digests) > EV.MAX_CLOSURE or len(songs) > EV.MAX_SONGS:
                raise StoreError(E.LIMIT_EXCEEDED, 'the export is larger than the evidence the store keeps')
            for d in digests:
                if d not in self.catalog.objects:
                    raise StoreError(E.ASSET_UNKNOWN, 'the export names content the store does not retain')
            rid = L.new_id()
            doc = EV.Receipt(rid, self._next_seq(), EV.STARTED, profile, scope, setlist_id, tuple(songs), digests,
                             export_id, media_id, media_label, None, 0, None, clock,
                             None, None, tuple(tuple(f) for f in fingerprints), identity,
                             build_id if self.catalog.timing is not None else None)   # F14: only a timing store (a frozen V4.3 reader never opens one)
            data = EV.encode_receipt(doc, self.store_id)
            self._check_readable(data, lambda d, sid: EV.decode(d, sid, rid), self.store_id)
            txn = L.new_id()
            it = S.Intent(txn, 'export', self.catalog.generation, self.selection.seq if self.selection else 0, digests)
            adm, n = self._small_admission(len(data), len(self._intent_bytes(it)))
            with adm:
                try:
                    self._write_intent(it, self._p(L.STAGING), 'intent')
                    self._put_evidence(doc, data)
                except Exception as e:
                    try:
                        self._clear_intent(txn)
                    except Exception:
                        pass
                    self._evidence.pop(rid, None)
                    try:
                        os.unlink(self._p(L.RECEIPTS, rid + '.json'))
                    except OSError:
                        pass
                    self._abort(adm, [{}])
                    if isinstance(e, OSError):
                        raise self._wrap_oserror(e) from e
                    raise
                self._active_exports[txn] = rid
                self._settle(adm, [(n, L.alloc(len(self._intent_bytes(it))))])
            self._diagnostics()
            return {'attempt': txn, 'receipt_id': rid}

    def end_attempt(self, attempt: str, *, status: str, archive: dict | None = None, exported_bytes: int = 0,
                    completed: str | None = None, failure: str | None = None, partial: str | None = None) -> dict:
        """Finish an attempt. A verified outcome requires the external archive facts. EVERY terminal path settles the
        attempt (F05): the in-process claim is released and the protecting intent is cleared whether the evidence write
        succeeds, is refused by storage admission, fails on the filesystem or raises unexpectedly, so no storage pin or
        'running export' can outlive the call. Returns {'receipt_id', 'recorded', 'durable'}. When the evidence cannot be
        written the earlier `started` record stands (it reads as an interrupted attempt and can be reconciled against the
        archive on the medium by `settle_unrecorded`), the external archive is untouched, no removal eligibility is
        inferred, and the failure is raised AFTER protection has ended."""
        with self._mutex, self.shared.writers:
            self._need_catalog()
            rid = self._active_exports.get(attempt)
            old = self._evidence.get(rid) if rid else None
            if old is None or not isinstance(old, EV.Receipt):
                raise StoreError(E.ATTEMPT_UNKNOWN, 'there is no running export attempt with this identity')
            err, durable, cleared = None, True, False
            try:
                if status not in (EV.VERIFIED, EV.FAILED, EV.CANCELLED, EV.INTERRUPTED) or (status == EV.VERIFIED and not archive):
                    raise StoreError(E.EVIDENCE_FAILED, 'an invalid attempt outcome')
                from dataclasses import replace
                doc = replace(old, seq=self._next_seq(), status=status, archive=archive, exported_bytes=int(exported_bytes),
                              completed=completed, failure=failure, partial=partial)
                data = EV.encode_receipt(doc, self.store_id)
                adm, n = self._small_admission(len(data), len(data))
                with adm:                              # may itself refuse: the finally below still settles the attempt
                    self._check_readable(data, lambda d, sid: EV.decode(d, sid, rid), self.store_id)
                    durable = self._put_evidence(doc, data)
                    self._compact_evidence()
                    self._release_attempt(attempt)
                    cleared = True
                    self._settle(adm, [(n, 0)])
            except Exception as e:
                err = e
            finally:
                if not cleared:
                    self._release_attempt(attempt)
            self._diagnostics()
            if err is not None:
                raise (self._wrap_oserror(err) if isinstance(err, OSError) else err)
            return {'receipt_id': rid, 'recorded': True, 'durable': durable}

    def _release_attempt(self, attempt: str) -> None:
        """Forget the in-process claim and clear the protecting intent. TOTAL: a failure leaves residue that the next
        recovery reports (CLEANUP_FAILED), never a claim that outlives the attempt."""
        self._active_exports.pop(attempt, None)
        try:
            self._clear_intent(attempt)
        except Exception as e:
            self._note_cleanup_failure('pending', e)

    def settle_unrecorded(self, receipt_id: str, *, archive: dict, exported_bytes: int, completed: str | None) -> dict:
        """Bounded reconciliation (F05): record as VERIFIED an earlier attempt whose archive was independently re-verified
        on the medium but whose own receipt could not be written. Only an attempt that currently reads as interrupted
        (a `started` or `interrupted` receipt with no running export and no archive) can be settled; nothing else is
        rewritten. The caller has already proved from the archive's own bytes that it matches the receipt."""
        with self._mutex, self.shared.writers:
            self._need_writable(evidence=False)
            old = self._evidence.get(receipt_id)
            if not isinstance(old, EV.Receipt) or old.archive is not None or old.verified \
                    or receipt_id in set(self._active_exports.values()) or old.status not in (EV.STARTED, EV.INTERRUPTED):
                raise StoreError(E.ATTEMPT_UNKNOWN, 'there is no unrecorded attempt with this identity')
            from dataclasses import replace
            doc = replace(old, seq=self._next_seq(), status=EV.VERIFIED, archive=archive, exported_bytes=int(exported_bytes),
                          completed=completed, failure=None, partial=None)
            data = EV.encode_receipt(doc, self.store_id)
            self._check_readable(data, lambda d, sid: EV.decode(d, sid, receipt_id), self.store_id)
            adm, n = self._small_admission(len(data), len(data))
            with adm:
                try:
                    durable = self._put_evidence(doc, data)
                except Exception as e:
                    self._abort(adm, [{}])
                    if isinstance(e, OSError):
                        raise self._wrap_oserror(e) from e
                    raise
                self._compact_evidence()
                self._settle(adm, [(n, 0)])
            self._diagnostics()
            return {'receipt_id': receipt_id, 'recorded': True, 'durable': durable}

    def record_restore(self, *, export_id: str, profile: str, manifest_sha256: str, songs, as_copy: bool,
                       completed: str | None, clock: str) -> dict:
        with self._mutex, self.shared.writers:
            self._need_writable(evidence=False)
            rid = L.new_id()
            doc = EV.RestoreRecord(rid, self._next_seq(), export_id, profile, manifest_sha256, tuple(songs), as_copy,
                                   completed, clock)
            data = EV.encode_restore(doc, self.store_id)
            self._check_readable(data, lambda d, sid: EV.decode(d, sid, rid), self.store_id)
            adm, n = self._small_admission(len(data))
            with adm:
                try:
                    durable = self._put_evidence(doc, data)
                except Exception as e:
                    self._abort(adm, [{}])
                    if isinstance(e, OSError):
                        raise self._wrap_oserror(e) from e
                    raise
                self._compact_evidence()
                self._settle(adm, [(n, 0)])
            self._diagnostics()
            return {'restore_id': rid, 'durable': durable}

    # -- explicit archival (V4.3) ---------------------------------------------------------------------------------------
    def _song_digests(self, song) -> set:
        by_id = {a.asset_id: a.digest.value for a in self.catalog.library.assets}
        cues = [c for r in song.revisions for c in r.cues] + (list(song.draft.cues) if song.draft else [])
        return {by_id[l.asset_id] for c in cues for l in c.layers}

    def _timing_archive_ok(self, sid: str, receipt) -> str | None:
        """D-T6-2, the store's OWN last word for a song that holds timing knowledge: the named receipt must be the ONE verified Full backup that, judged by
        the single coverage rule against the retained state as it is NOW, covers everything the song holds (nothing is combined, a Performance archive
        or an earlier state never counts) and the song's association must be faithfully reconstructable. A stable reason, or None when satisfied."""
        from ..storage import inventory as I
        from . import view as V
        inv = V.inventory_from_snapshot(self._snapshot)
        entry = inv.song(sid) if inv is not None else None
        if entry is None:
            return 'TIMING_KNOWLEDGE_NOT_UNDERSTOOD'
        cov = I.coverage(inv, entry)
        if cov['unrecoverable'] or entry.association_unreconstructable:
            return 'TIMING_KNOWLEDGE_NOT_FAITHFULLY_RECOVERABLE'
        if not cov['covers_editing'] or receipt is None or receipt != cov['editing_receipt']:
            return 'TIMING_KNOWLEDGE_NOT_COVERED_BY_FULL_BACKUP'
        return None

    def _archive_blockers(self, ids, covered_by=None) -> list:
        """The store's OWN, independent check that explicit archival would not release a retention root. The management
        review (`cue.storage.review`) decides what an operator is offered; this is the last word before the commit and
        can never be satisfied by a confirmation. Returns [(song_id, code)]."""
        cat, snap = self.catalog, self._snapshot
        lib = cat.library
        songs = {s.song_id: s for s in lib.songs}
        in_setlist = {sid for sl in lib.setlists for sid in sl.songs}
        in_build = {sid for ss in (snap.build_songs.values() if snap else ()) for sid in ss}
        pinned = set(cat.pins)
        ext = S.extension_digests(cat.extensions)
        txn = {d for it in self._intents for d in it.digests}
        out = []
        for sid in ids:
            ds = self._song_digests(songs[sid])
            if sid in in_setlist:
                out.append((sid, 'IN_SETLIST'))
            if sid in in_build:
                out.append((sid, 'IN_PUBLISHED_BUILD'))
            if ds & pinned:
                out.append((sid, 'PINNED'))
            if ds & ext:
                out.append((sid, 'RETAINED_EXTENSION'))
            if ds & txn:
                out.append((sid, 'IN_TRANSACTION'))
            if cat.timing is not None and not cat.timing.song(sid).empty:
                why = self._timing_archive_ok(sid, (covered_by or {}).get(sid))
                if why is not None:                          # D-T6-2: replaced by complete replacement protection; never by a receipt alone
                    out.append((sid, why))
        return out

    def archive_songs(self, song_ids, *, idle, expected_generation: int | None = None, covered_by=None,
                      completed: str | None = None, clock: str = 'unavailable') -> dict:
        """EXPLICIT archival: remove songs (every published revision and draft) and the assets only they used from the
        retained library, leave a tombstone, then reclaim only what the SAME retention graph proves unreferenced. A
        separate transaction type with its own intent: never a flag of `commit_library`, and no confirmation reaches here
        without the appliance's own revalidation. Refuses (changing nothing) when a song is named by a setlist, a published
        build, a pin, a retention extension or a transaction.

        Physical reclamation FOLLOWS the committed metadata, never precedes it. The result separates the two: the metadata
        commit is final even if physical cleanup is later incomplete, in which case the bytes stay accounted and the result
        says so; no byte is reported freed before it was."""
        with self._mutex, self.shared.writers:
            self._need_writable()
            if not self._idle(idle):
                raise StoreError(E.NOT_IDLE, 'the appliance is not safely idle')
            cat = self.catalog
            self._check_generation(expected_generation)
            ids = list(song_ids)
            if not ids or len(set(ids)) != len(ids) or any(bad_id(i) for i in ids) or len(ids) > 64:
                raise StoreError(E.ARCHIVAL_REFUSED, 'the selection is empty, duplicated or malformed',
                                 {'reasons': ['SELECTION_INVALID']})
            lib = cat.library
            by_song = {s.song_id: s for s in lib.songs}
            unknown = [i for i in ids if i not in by_song]
            if unknown:
                raise StoreError(E.ARCHIVAL_REFUSED, 'a selected song is not retained', {'reasons': ['SONG_UNKNOWN']})
            blocked = self._archive_blockers(ids, covered_by)
            if blocked:
                raise StoreError(E.ARCHIVAL_REFUSED, 'a retention root keeps the selected material',
                                 {'reasons': sorted({c for _, c in blocked}), 'songs': sorted({s for s, _ in blocked})[:8]})
            gone = set(ids)
            used = lambda songs: {l.asset_id for s in songs for r in s.revisions for c in r.cues for l in c.layers} | \
                {l.asset_id for s in songs if s.draft for c in s.draft.cues for l in c.layers}
            keep = tuple(s for s in lib.songs if s.song_id not in gone)
            orphan = used(by_song[i] for i in ids) - used(keep)
            from dataclasses import replace
            new_lib = replace(lib, songs=keep, assets=tuple(a for a in lib.assets if a.asset_id not in orphan))
            bad = new_lib.validate()
            if bad:
                raise StoreError(E.ARCHIVAL_REFUSED, 'the library would not be valid afterwards',
                                 {'reasons': ['LIBRARY_INVALID'], 'violations': [f'{v.code} {v.path}' for v in bad][:6]})
            new_timing = cat.timing.without_songs(ids) if cat.timing is not None else cat.timing       # D-T6-2: the archived songs' timing leaves with them
            covered_by = dict(covered_by or {})
            def _export_of(rid):                                 # the archive's own identity, kept beyond the receipt's compaction (F13)
                d = self._evidence.get(rid) if rid else None
                return d.export_id if isinstance(d, EV.Receipt) else None
            if new_timing is not None:                           # F17: the ledger commits ATOMICALLY with the archival it describes (no evidence-ordering dependency)
                led = new_timing.archival if new_timing.archival is not None else self._seed_ledger(cat)
                new_timing = new_timing.with_archival(led.advance([(i, _export_of(covered_by.get(i))) for i in ids]))
            new_cat = S.Catalog(cat.store_id, cat.generation + 1, new_lib,
                                MappingProxyType({d: cat.objects[d] for d in sorted(S.root_digests(S.Catalog(
                                    cat.store_id, 0, new_lib, MappingProxyType({}), cat.builds, cat.pins, cat.extensions, new_timing)))}),
                                cat.builds, cat.pins, cat.extensions, new_timing)
            gone_digests = tuple(sorted(set().union(*(self._song_digests(by_song[i]) | (cat.timing.song(i).digests() if cat.timing is not None else set())
                                                      for i in ids))))
            before = (cat.generation, self.selection.seq if self.selection else 0)
            now_seq = self._next_seq()
            tombs = [EV.Tombstone(L.new_id(), now_seq + k, i, by_song[i].label or i, len(by_song[i].revisions),
                                  cat.generation + 1, covered_by.get(i), completed, clock,
                                  _export_of(covered_by.get(i)) if cat.timing is not None else None) for k, i in enumerate(ids)]    # F13: timing stores only
            tomb_data = [EV.encode_tombstone(t, self.store_id) for t in tombs]
            data = S.encode_catalog(new_cat)
            self._check_readable(data, S.decode_catalog, self.store_id)
            fin = sum(L.alloc(len(d)) for d in tomb_data)
            peak = fin + L.alloc(len(data)) + 4 * L.ALLOC_BLOCK
            written = []
            with Admission(self.shared, [Request('created', fin, peak, 'temporary')]) as adm:
                txn, sdir = self._begin_in(adm)
                try:
                    self._write_intent(S.Intent(txn, 'archive', before[0], before[1], gone_digests), sdir, 'intent')
                    durable_all = True
                    for t, d in zip(tombs, tomb_data):
                        written.append(t.tombstone_id)
                        durable_all = self._put_evidence(t, d) and durable_all
                    if not durable_all:                      # F15: the tombstones must be durable BEFORE the catalog commit makes them effective
                        fsio.fsync_dir(self._p(L.RECEIPTS))  # an OSError here is a PRE-commit failure: the tombstones are dropped, nothing committed
                        self._evidence_uncertain.difference_update(written)
                    adm.recheck(0, L.alloc(len(data)) + 2 * L.ALLOC_BLOCK)
                    self.fault('archive.catalog.before')
                    self._commit_point(self._p(L.CATALOG), data, sdir, 'catalog')
                except _Uncertain as u:
                    raise self._uncertain_outcome(u, txn, 'archival', adm, before) from u
                except Exception as e:                  # PRE-commit only
                    res = self._failed_residue(txn, sdir, [])
                    for w in written:
                        try:
                            self._drop_evidence(w)
                        except OSError:
                            if res is not None:
                                res['created'] = res.get('created', 0) + fsio.physical_bytes(self._p(L.RECEIPTS, w + '.json'))
                    self._abort(adm, self._split_residue(adm, res, 'created', []))
                    if isinstance(e, OSError):
                        raise self._wrap_oserror(e) from e
                    raise
                # ---- committed and durable: nothing below can reach a pre-commit handler, and none of it raises
                self.catalog = new_cat
                left = self._after_commit(txn, sdir)
                self._settle(adm, [(fin, 0)], left)
            self._compact_evidence()
            self._diagnostics()
            return self._reclaim_after_commit(ids, new_cat.generation)

    def _reclaim_after_commit(self, ids, generation: int) -> dict:
        """Physical reclamation AFTER the metadata commit, by the one collector (`recover`): it removes only objects no
        retention root names and only when every root is understood. Reports what was really freed and what remains."""
        out = {'archived': list(ids), 'generation': generation, 'metadata': 'committed', 'physical': 'complete',
               'reclaimed_bytes': 0, 'remaining_unreferenced_bytes': 0}
        try:
            rep = self.recover()
            out['reclaimed_bytes'] = rep.bytes_freed
            if rep.cleanup_refused or rep.collection_refused:
                out['physical'] = 'pending'
                out['reason'] = 'RETENTION_NOT_UNDERSTOOD'
        except Exception as e:                           # the commit stands; cleanup is retried by the next recovery
            out['physical'] = 'pending'
            out['reason'] = 'CLEANUP_INTERRUPTED'
            self._note_cleanup_failure('reclaim', e if isinstance(e, OSError) else OSError(str(e)))
        try:
            found, _ = self.objects.listing()
            refs = derive_roots(self.catalog, self.selection, self._intents)
            left = sum(fsio.physical_bytes(self.objects.path(d)) for d in found if d not in refs)
        except Exception:
            left = None
        out['remaining_unreferenced_bytes'] = left
        if left or left is None:
            out['physical'] = 'pending' if out['physical'] == 'complete' else out['physical']
        return out

    # -- verification and usage ------------------------------------------------------------------------------------
    def verify(self) -> list:
        """Explicit full integrity check: hashes every retained object and re-reads every published build. For
        management and recovery diagnostics; never on a playback path. Returns a list of Problem. It also keeps
        readiness honest: a build whose manifest or closure is damaged stops being prepared (and only that build); a
        build that verifies clean is no longer marked damaged, but is prepared only by `prepare` or activation."""
        with self._mutex:
            if self.catalog is None:
                return list(self._problems)
            out = [p for p in self._problems if p.code in (E.UNSAFE_LAYOUT, E.CATALOG_CORRUPT, E.SELECTION_CORRUPT,
                                                           E.PENDING_UNREADABLE, E.STRAY_ENTRY, E.UNEXPLAINED_MANIFEST,
                                                           E.COMMIT_UNCONFIRMED)]
            bad_objects = {}
            for d, info in sorted(self.catalog.objects.items()):
                code = self.objects.verify(d, info.size)
                if code:
                    bad_objects[d] = code
            for d in bad_objects:                       # a full hash pass is the authoritative observation, but an object it could NOT read
                if bad_objects[d] == E.OBJECT_UNREADABLE:     # proves nothing: a finding already confirmed is kept, never downgraded
                    prior = self._bad_digests.get(d)
                    if prior is not None and prior != E.OBJECT_UNREADABLE:
                        bad_objects[d] = prior
            self._bad_digests = dict(bad_objects)       # every object it did verify (clean or confirmed bad) replaces the older finding
            self._problems = [p for p in self._problems if p.code != E.TIMING_DOCUMENT_INVALID]
            self._timing_problems({d: i.size for d, i in self.catalog.objects.items() if d not in bad_objects},
                                  {d: bad_objects.get(d) for d in self.catalog.objects})      # the hash pass above is THE observation: nothing is hashed twice
            out += [p for p in self._problems if p.code == E.TIMING_DOCUMENT_INVALID]
            pin_bad = {p.subject[6:] for p in self._problems if p.code == E.TIMING_DOCUMENT_INVALID and p.subject.startswith('build:')}
            pin_unavailable = {p.subject[11:] for p in self._problems if p.code == E.TIMING_DOCUMENT_INVALID and p.subject.startswith('unverified:')}
            for rec in self.catalog.builds:
                _, prob = self._load_build(rec.build_id)
                codes = [prob.code] if prob else []
                if prob:
                    out.append(prob)
                codes += [bad_objects[d] for d in rec.digests if bad_objects.get(d, E.OBJECT_UNREADABLE) != E.OBJECT_UNREADABLE]
                codes += [E.TIMING_PIN_INVALID] if rec.build_id in pin_bad else []
                unread = any(bad_objects.get(d) == E.OBJECT_UNREADABLE for d in rec.digests) or rec.build_id in pin_unavailable
                if codes:
                    self._damaged[rec.build_id] = tuple(sorted(set(codes)))
                    self._prepared.pop(rec.build_id, None)
                else:
                    self._damaged.pop(rec.build_id, None)
                if unread and not codes:                 # could not be verified: not the same condition as damage
                    self._prepared.pop(rec.build_id, None)
                    self._unverifiable[rec.build_id] = ('VERIFICATION_UNAVAILABLE',)
                else:
                    self._unverifiable.pop(rec.build_id, None)
            if self.selection:
                for role in ('active', 'previous'):
                    bid = getattr(self.selection, role)
                    if bid and self.catalog.build(bid) is None:
                        out.append(Problem(E.SELECTION_DANGLING, role, 'names a build the catalog does not hold'))
            for d, code in bad_objects.items():
                out.append(Problem(code, d[:16], 'retained object'))
            self._problems = list({p: p for p in self._problems + [q for q in out if q.code not in (E.STRAY_ENTRY, E.UNEXPLAINED_MANIFEST)]}.values())
            self._state_from_problems()
            self._publish_snapshot()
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
            add('created', fsio.physical_bytes(self._p(L.RECEIPTS)))
            add('temporary', fsio.physical_bytes(self._p(L.STAGING)) + fsio.physical_bytes(self._p(L.PENDING)))
            for n in (L.MARKER, L.CATALOG, L.SELECTION, L.LOCK):
                add('created', fsio.physical_bytes(self._p(n)))
            add('created', fsio.physical_bytes(self._p(L.OBJECTS)) - sum(
                fsio.physical_bytes(self._p(L.OBJECTS, n)) for n in os.listdir(self._p(L.OBJECTS))) + 0)
            add('created', os.lstat(self.root).st_blocks * 512)
        except FileNotFoundError:
            pass
        return out
