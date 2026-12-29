"""The V4.3 storage lifecycle service (ADR 0031, 0036, 0037, 0020): backup planning and export, restoration, explicit
archival, backup status and media preparation over ONE durable store, ONE portable archive format and prepared backup
media. Transport-independent: it knows nothing of a controller, a display or a wire.

Authority and safety (what the controller adapter relies on):

* The appliance resolves every target. A controller supplies musical identities (songs, a setlist), a backup profile, an
  opaque media identity and an archive identity; never a path, a device node, a command or a file name.
* A PLAN is a pure, read-only description whose identity (`plan_id`) is a digest of everything the decision rests on
  (store revision, exact song revisions, dependency closure, medium identity and layout). Execution re-derives the plan
  from the CURRENT state and refuses (`PLAN_STALE`) unless the identity is unchanged.
* One storage transaction at a time (backup, restore, preparation, archival): `TRANSACTION_ACTIVE`. Mode and idleness
  are re-checked at every boundary through `idle()`. A running job blocks the mode transition (`busy()`).
* Backup never deletes anything and never changes the library; restore never activates, arms or plays anything.
* Evidence (receipts) is written by the store; the external archive is the artefact and is judged by its own bytes."""
import hashlib
import json
import os
import queue
import threading
import time
from dataclasses import replace
from types import MappingProxyType, SimpleNamespace
from typing import Callable

from ..archive import reader as R
from ..archive import performance as PF
from ..archive import capacity as CAPY
from ..archive import schema as A
from ..domain import reconstruction as RC
from ..archive import viability as VB
from ..archive import writer as W
from ..archive.schema import ArchiveError
from ..domain import capabilities as CAP
from ..domain import fingerprint as FP
from ..domain.model import Cue, Draft, Layer, Library, Setlist, Song, SongRevision
from ..media import model as MM
from ..media import naming
from ..media.prepare import MediaRefused
from . import presentation as PRES
from ..storage import inventory as I
from ..storage import review as RV
from ..storage import timing_review as TRV
from ..store import errors as E
from ..store import evidence as EV
from ..store import fsio
from ..store import layout as L
from ..store import schema as SS
from ..store import timing_records as TR
from ..store import view as V
from ..store.errors import StoreError
from ..store.store import AssetSource

# Stable refusal codes of this service. They are the controller's reason codes (cue/controller/codes.py).
SELECTION_INVALID = 'SELECTION_INVALID'
SOURCE_SCOPE_INCONSISTENT = 'SOURCE_SCOPE_INCONSISTENT'     # PR 38 F06: the source is not the selection it was made from (a reason, under SELECTION_INVALID)
LIBRARY_UNAVAILABLE = 'CAPABILITY_UNAVAILABLE'
MEDIA_UNAVAILABLE, MEDIA_NOT_ELIGIBLE, MEDIA_NOT_PREPARED, MEDIA_BUSY, MEDIA_CHANGED = (
    'MEDIA_UNAVAILABLE', 'MEDIA_NOT_ELIGIBLE', 'MEDIA_NOT_PREPARED', 'MEDIA_BUSY', 'MEDIA_CHANGED')
MEDIA_READ_ONLY = 'MEDIA_READ_ONLY'
TARGET_INSUFFICIENT, ARCHIVE_UNAVAILABLE, ARCHIVE_INVALID, ARCHIVE_UNSUPPORTED = (
    'TARGET_INSUFFICIENT', 'ARCHIVE_UNAVAILABLE', 'ARCHIVE_INVALID', 'ARCHIVE_UNSUPPORTED_FORMAT')
TRANSACTION_ACTIVE, PLAN_STALE, RECOVERY_REQUIRED, PRIVILEGE_UNAVAILABLE = (
    'TRANSACTION_ACTIVE', 'PLAN_STALE', 'STORAGE_RECOVERY_REQUIRED', 'PRIVILEGE_UNAVAILABLE')
EVIDENCE_NOT_RECORDED = 'EVIDENCE_NOT_RECORDED'
CAPABILITY_PROVENANCE = 'CAPABILITY_PROVENANCE'
PERFORMANCE_SEMANTICS_UNREPRESENTABLE = 'PERFORMANCE_SEMANTICS_UNREPRESENTABLE'     # D-T5-7: no representation preserves the published performance exactly
REVIEW_STALE_CODE = 'REVIEW_STALE'
ADMISSION_REFUSED, NOT_IDLE, REVISION_CONFLICT, ASSET_REFERENCED = (
    'STORAGE_ADMISSION_REFUSED', 'NOT_IDLE', 'REVISION_CONFLICT', 'ASSET_REFERENCED')

MAX_PLANS = 8
_GAIN_FIELDS = SS._GAIN_KEYS
BUILD_REQUIRED = 'NO_PUBLISHED_BUILD'
MAX_GROUP_SONGS = 16                            # the controller's bounded entity selection (operations._ID_LISTS['entity_ids'])
MAX_SONGS_PER_EXPORT = VB.SONGS_PER_PLAN     # ONE operational limit (cue/archive/viability.py); never an independent copy


class ServiceError(Exception):
    """A refusal with a stable controller reason code and a bounded structured detail (never a raw path). `is_refusal` lets
    the controller package recognise it without importing this one (the controller depends on no storage implementation)."""
    is_refusal = True

    def __init__(self, code: str, message: str = '', detail=None):
        self.code, self.message, self.detail = code, message or code, dict(detail or {})
        super().__init__(f'{code}: {self.message}')


def _media_code(e: MediaRefused) -> str:
    c = e.code
    if c in (MM.DEVICE_GONE, MM.MEDIA_UNKNOWN):
        return MEDIA_UNAVAILABLE
    if c == MM.BUSY:
        return MEDIA_BUSY
    if c == MM.READ_ONLY:
        return MEDIA_READ_ONLY
    if c in (MM.NOT_PREPARED, MM.NOT_MOUNTED):
        return MEDIA_NOT_PREPARED
    if c == MM.NOT_IDLE:
        return NOT_IDLE
    if c in (MM.DEVICE_REPLACED, MM.CONFIRMATION_STALE, MM.CONFIRMATION_INVALID):
        return MEDIA_CHANGED
    if c in (MM.PRIVILEGE_UNAVAILABLE, MM.UTILITY_MISSING, MM.HELPER_FAILED):
        return PRIVILEGE_UNAVAILABLE
    return MEDIA_NOT_ELIGIBLE


def default_clock():
    """(UTC 'YYYY-MM-DDTHH:MM:SSZ' | None, 'reliable' | 'unavailable'). A date is informational and never an identity; an
    implausible clock is reported as unavailable instead of being written."""
    t = time.gmtime()
    if not 2024 <= t.tm_year <= 2100:
        return None, 'unavailable'
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', t), 'reliable'


class Job:
    """One running or finished storage transaction: bounded, honest progress (bytes only where they are known)."""

    def __init__(self, job_id: str, kind: str):
        self.id, self.kind = job_id, kind
        self.state, self.phase = 'running', 'starting'
        self.done, self.total = 0, None
        self.result, self.error = None, None
        self._cancel = threading.Event()
        self.cancellable = True

    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def progress(self, phase: str, done: int, total: int) -> None:
        self.phase, self.done, self.total = phase, int(done), int(total)

    def view(self) -> dict:
        v = {'job': self.id, 'kind': self.kind, 'state': self.state, 'phase': self.phase,
             'cancellable': self.cancellable and self.state == 'running'}
        if self.total is not None and self.state == 'running':
            v['progress'] = {'done_bytes': self.done, 'total_bytes': self.total}
        if self.result is not None:
            v['result'] = self.result
        if self.error is not None:
            v['error'] = self.error
        return v


class BackupService:
    def __init__(self, store, shared, media=None, *, idle: Callable[[], bool] = lambda: True,
                 clock: Callable = default_clock, chunk_size: int = A.CHUNK_SIZE, fault=fsio.no_fault,
                 synchronous: bool = False, version: str = '1'):
        self.store, self.shared, self.media = store, shared, media
        self.idle, self.clock, self.chunk_size, self.fault = idle, clock, chunk_size, fault
        self.synchronous, self.version = synchronous, version
        self._observe_lock, self._observe_queue = threading.Lock(), queue.Queue()
        self._observing = self._observers = 0
        self._lock = threading.RLock()
        self._job: Job | None = None
        self._last: Job | None = None
        self._plans: dict = {}

    # -- jobs -----------------------------------------------------------------------------------------------------------
    def busy(self) -> bool:
        with self._lock:
            return self._job is not None and self._job.state == 'running'

    def status(self) -> dict:
        with self._lock:
            j = self._job or self._last
            return {'active': bool(self._job and self._job.state == 'running'),
                    'transaction': None if j is None else j.view(),
                    'starts_audio': False}

    def cancel(self) -> bool:
        """Request cancellation of the running transaction. Cooperative and safe: the worker stops at its next boundary and
        settles its reservations; a destructive step already begun is not interrupted (preparation is not cancellable)."""
        with self._lock:
            if self._job and self._job.state == 'running' and self._job.cancellable:
                self._job._cancel.set()
                return True
            return False

    def _start(self, kind: str, fn) -> dict:
        with self._lock:
            if self.busy():
                raise ServiceError(TRANSACTION_ACTIVE, 'another storage transaction is running')
            if not self.idle():
                raise ServiceError(NOT_IDLE, 'the appliance is not safely idle')
            job = Job(L.new_id(), kind)
            self._job = job

        def run():
            try:
                job.result = fn(job)
                job.state = 'cancelled' if job.result.get('outcome') == 'cancelled' else (
                    'succeeded' if job.result.get('ok', True) else 'failed')
            except ServiceError as e:
                job.state, job.error = 'failed', {'code': e.code, 'detail': e.detail}
            except Exception as e:                      # nothing is ever reported as success because of a bug
                job.state, job.error = 'failed', {'code': 'INTERNAL_ERROR', 'detail': {'type': type(e).__name__}}
            finally:
                job.phase = 'finished'
                with self._lock:
                    self._last, self._job = job, None
        if self.synchronous:
            run()
        else:
            threading.Thread(target=run, name=f'cue-storage-{kind}', daemon=True).start()
        return {'job': job.id, 'kind': kind, 'state': job.state if self.synchronous else 'running'}

    # -- read-only information ---------------------------------------------------------------------------------------------
    UNRESPONSIVE = 'unresponsive'

    OBSERVE_WORKERS = 2

    def observe_media(self, media_id, timeout: float):
        """The descriptor of one medium (False when absent), or `UNRESPONSIVE` when the device scan did not answer within
        `timeout` seconds OR the bounded observer is already saturated by stalled scans (R07). At most `OBSERVE_WORKERS`
        daemon workers ever exist, started lazily and reused; a scan that never returns holds one worker and is counted, so
        repeated requests against a permanently stalled device refuse immediately instead of accumulating threads. Never
        changes anything."""
        if self.media is None:
            return False
        req = {'media': media_id, 'done': threading.Event()}
        with self._observe_lock:
            if self._observing >= self.OBSERVE_WORKERS:
                return self.UNRESPONSIVE                  # explicit saturation behaviour: refuse, never queue, never spawn
            self._observing += 1
            if self._observers < self.OBSERVE_WORKERS and self._observing > self._observers:
                self._observers += 1
                threading.Thread(target=self._observe_loop, name='cue-media-observe', daemon=True).start()
            self._observe_queue.put(req)
        if not req['done'].wait(timeout):
            return self.UNRESPONSIVE                      # the worker is NOT abandoned to a new one: it stays counted until it returns
        if 'e' in req:
            raise req['e']
        return req['v']

    def _observe_loop(self):
        while True:
            try:
                req = self._observe_queue.get(timeout=1.0)
            except queue.Empty:
                with self._observe_lock:                  # an idle worker retires; admission holds this lock when queueing
                    if self._observe_queue.empty():
                        self._observers -= 1
                        return
                continue
            try:
                req['v'] = self.media.descriptor(req['media']) or False
            except BaseException as e:
                req['e'] = e
            finally:
                with self._observe_lock:
                    self._observing -= 1
                req['done'].set()

    def media_view(self) -> dict:
        if self.media is None:
            return {'available': False, 'media': []}
        views = self.media.public_views()
        for v in views:
            if v.get('media_id'):
                v['safe_removal'] = self.media.safe_removal_status(v['media_id'])
        return {'available': True, 'media': views[:16], 'truncated': len(views) > 16,
                'preparation': {'available': self.media.preparation_enabled()}}

    def backup_status(self) -> dict:
        from . import status
        return status.backup_status(self.store.snapshot())

    # -- backup planning ----------------------------------------------------------------------------------------------------
    def _published(self, snap, setlist_id, build_id):
        """The immutable published build an export of `setlist_id` is derived from (F03): the one named, else the active one
        when it belongs to this setlist, else the newest published for it. None when the setlist has none."""
        recs = [b for b in snap.builds if b.setlist_id == setlist_id]
        if build_id is not None:
            rec = next((b for b in recs if b.build_id == build_id), None)
            if rec is None:
                raise ServiceError(SELECTION_INVALID, 'the named published build does not belong to this setlist')
        else:
            rec = next((b for b in recs if b.build_id == snap.active), None) or \
                (max(recs, key=lambda b: (b.library_generation, b.build_id)) if recs else None)
        if rec is None:
            return None
        try:
            return self.store.published_build(rec.build_id)
        except StoreError as e:
            raise ServiceError(*_store_code(e)) from e

    def _selection(self, snap, profile, entity_ids, setlist_id):
        lib = snap.library
        if lib is None or snap.state == 'unavailable':
            raise ServiceError(LIBRARY_UNAVAILABLE, 'the durable library is not available')
        if profile not in A.PROFILES:
            raise ServiceError(SELECTION_INVALID, 'unknown backup profile')
        if (entity_ids is None) == (setlist_id is None):
            raise ServiceError(SELECTION_INVALID, 'select either a setlist or songs')
        if setlist_id is not None:
            try:
                sl = lib.setlist(setlist_id)
            except (KeyError, StopIteration):
                raise ServiceError(SELECTION_INVALID, 'the setlist is not retained') from None
            ids = list(dict.fromkeys(sl.songs))
            scope = 'setlist'
        else:
            ids, scope = list(entity_ids), 'songs'
            if not 1 <= len(ids) <= MAX_SONGS_PER_EXPORT or len(set(ids)) != len(ids):
                raise ServiceError(SELECTION_INVALID, 'the song selection is empty, duplicated or too long')
        if not ids:
            raise ServiceError(SELECTION_INVALID, 'there is nothing to export')
        by = {s.song_id: s for s in lib.songs}
        for i in ids:
            s = by.get(i)
            if s is None or not s.revisions:
                raise ServiceError(SELECTION_INVALID, 'a selected song is not retained and published')
        return lib, scope, ids

    @staticmethod
    def _expected_timing(snap, profile, ids, pb=None) -> RC.ExportTiming | None:
        """THE authoritative timing of an export, derived from the store and the selection and from nothing else (T5; PR 38 F05, F06). A
        Performance export of a published build carries exactly that build's pins and the immutable revisions they name (never the current
        working profile, a newer revision or another build's pins). A Full export carries the complete retained timing state of the authoritative
        songs `ids`, the pins of its build (when it is one), and, separately and never as a pin (D-T4-1), the song-level playback COVERAGE scope:
        the pins of every retained build that references each song's latest revision. A format 1 store holds no timing; an export with no
        timing content has none (the V4.3 export, byte for byte). The stated or inherited capability names are added by `_with_provenance`."""
        tc = getattr(snap, 'timing', None)
        if tc is None:
            return None
        songs, pins, scope, stated = {}, (), None, ()
        try:
            if pb is not None and pb.pins:
                pins, stated = RC.pins_of(pb.pins), tuple(pb.stated)
            if profile == 'performance':
                if pins:
                    songs = {p.song_id: TR.TimingSong(revisions=(tc.song(p.song_id).revision(p.revision_id),)) for p in pins}
                    if any(r is None for ts in songs.values() for r in ts.revisions):
                        raise KeyError('a pinned revision is not retained')
            else:
                songs = {sid: tc.song(sid) for sid in ids if not tc.song(sid).empty}
                lost = [sid for sid, ts in songs.items()
                        if TR.association_status(ts, snap.library.song(sid), snap.library)['state'] == TR.UNRECONSTRUCTABLE]
                if lost:
                    # F03: source validation applies the SAME musical-meaning rule as verification and restore. An archive that a restore would refuse
                    # is not a backup of that song, so it is not made and no receipt can claim it; nothing is discarded or repaired
                    raise ServiceError(SELECTION_INVALID, 'A selected song has a cue association whose meaning cannot be reconstructed faithfully '
                                       '(its cues were edited, moved or reordered since it was made). Resolve or discard that working association '
                                       'before a complete backup of the song can be made.',
                                       {'reason': 'TIMING_ASSOCIATION_UNRECONSTRUCTABLE', 'songs': sorted(lost)})
                builds = tuple(snap.build_timing.values())
                found = []
                for sid in ids:
                    sg = snap.library.song(sid)
                    found += RC.scope_pins(builds, sid, sg.revisions[-1].revision_id) if sg.revisions else ()
                scope = tuple(sorted(found))
        except (KeyError, AttributeError, RC.TimingIdentityError) as e:
            raise BackupService._inconsistent(f'the authoritative timing of the selection cannot be resolved: {e}') from e
        if not songs and not pins and not scope:
            return None
        return RC.ExportTiming(songs, pins, stated, scope)

    def build_source(self, snap, profile, scope, ids, setlist_id, sizes=None, opener=None, pb=None) -> W.ExportSource:
        """The exact immutable selection under `profile`.

        * A setlist export of a PUBLISHED BUILD (`pb`) is derived from that build and nothing else (F03): the revisions it
          pinned, the setlist as it was published, its asset closure, its approved pinned gains and policy and its capability
          metadata. The mutable setlist and the latest editable revisions are never consulted for what the build pinned. A
          `full` export additionally carries every revision and the draft of those songs.
        * Otherwise (songs, or a full project export of an unpublished setlist) the latest published revisions, and for `full`
          every revision and the draft."""
        src = self._build_source_core(snap, profile, scope, ids, setlist_id, sizes, opener, pb)
        return self._with_provenance(src, pb)

    def _with_provenance(self, src: W.ExportSource, pb=None) -> W.ExportSource:
        """N02: an export carries the capability PROVENANCE of its songs (the unsupported required capabilities and the
        reserved metadata of every retained build that includes them), whatever its scope or profile, so a song-level backup
        can never launder a requirement away. Unknown or conflicting provenance refuses the export, clearly and before
        anything is written.

        D-T5-7 (F09): the immutable semantics of an approved PUBLISHED performance come first. An export of a published build under the Performance
        profile carries exactly that build's own required, stated and reserved semantics (`archive.performance` already built them) and inherits nothing
        from newer retained builds; a Performance archive carries no song-level provenance, so nothing can be laundered through it that the build did
        not itself require. A Full export of a published build in a store that cannot represent provenance independently of the build (a legacy
        catalog) would have to fold the newer provenance into the restored build: that is refused before anything is written, never stripped or merged."""
        if pb is not None and src.profile == 'performance':
            names, reserved = tuple(sorted(CAP.unsupported(CAP.provenance(pb.required, pb.pins, pb.stated)))), dict(pb.reserved)     # the build's OWN unsupported requirements and reserved metadata; nothing from other builds
        else:
            try:
                names, reserved = self.store.capability_provenance([s.song_id for s in src.songs])
            except StoreError as e:
                if e.code == E.CAPABILITY_PROVENANCE:
                    raise ServiceError(CAPABILITY_PROVENANCE, e.message, e.detail) from e
                raise ServiceError(*_store_code(e)) from e
        per_song = {}
        if src.profile == 'full' and getattr(self.store.snapshot(), 'timing', None) is not None:
            # D-T5-5: a Full export of a store that can represent it carries the provenance PER SONG, so a restore retains exactly each song's own
            # provenance independently of the builds that happen to be restored with it (and never gives it to a song that did not have it)
            per_song = self._current_provenance([s.song_id for s in src.songs])
            if per_song:
                t = src.timing or RC.ExportTiming({}, (), (), ())
                src = replace(src, timing=replace(t, provenance=per_song))
        if not names and not reserved and src.timing is None and not (pb is not None and W.build_semantics_differ(src)):
            return src
        try:
            merged = self.store._merge_reserved([('this build', dict(src.reserved or {})), ('retained builds', reserved)])
        except StoreError as e:
            raise ServiceError(CAPABILITY_PROVENANCE, e.message, e.detail) from e
        out = replace(src, required=tuple(sorted(set(src.required) | set(names))), reserved=merged)
        if pb is not None and out.timing is None and W.build_semantics_differ(out):
            # F13 / D-T5-7: the ONE representability decision. What the archive carries differs from what the immutable performance requires, and format 1
            # has a single list. A store that can hold timing writes format 2 (which states the two scopes separately, with no timing content); a legacy
            # store has no such representation, so the export is refused before anything is written, never narrowed, widened or merged.
            if getattr(self.store.snapshot(), 'timing', None) is None:
                raise ServiceError(PERFORMANCE_SEMANTICS_UNREPRESENTABLE,
                                   'this export carries more than the published performance requires (other revisions, newer retained builds or reserved '
                                   'metadata), and the archive format available here cannot keep the two apart; restoring it would change the approved '
                                   'performance, so it is refused. Export the performance alone (Performance profile), or enable timing storage for a '
                                   'faithful Full export.',
                                   {'adds': sorted(set(out.required) - set(pb.required)), 'reserved_differs': dict(out.reserved or {}) != dict(pb.reserved or {})})
            out = replace(out, timing=RC.ExportTiming({}, (), (), ()))
        if out.timing is not None:
            # D-T4-2: what is STATED or INHERITED (the build's own stated names and the provenance of every retained build that includes the
            # songs) is kept apart from what the timing dependency DERIVES (`adaptive_timing`, only because timing content exists); the
            # derived name never becomes a stated one, and removing timing never removes a stated requirement
            stated = tuple(sorted(set(src.stated or ()) | set(names)))
            out = replace(out, required=tuple(sorted(set(out.required) | {CAP.ADAPTIVE_TIMING})), stated=stated,
                          timing=replace(out.timing, stated=stated))
        return out

    def _build_source_core(self, snap, profile, scope, ids, setlist_id, sizes, opener, pb) -> W.ExportSource:
        lib = snap.library
        if pb is not None:
            return self._build_source_from_build(snap, profile, pb, sizes, opener, ids)
        timing = self._expected_timing(snap, profile, ids, None)
        songs = []
        for i in ids:
            s = lib.song(i)
            songs.append(s if profile == 'full' else replace(s, revisions=(s.revisions[-1],), draft=None))
        need = {l.asset_id for s in songs for r in s.revisions for c in r.cues for l in c.layers}
        need |= {l.asset_id for s in songs if s.draft for c in s.draft.cues for l in c.layers}
        sub = Library(tuple(a for a in lib.assets if a.asset_id in need), tuple(songs),
                      (lib.setlist(setlist_id),) if scope == 'setlist' else ())
        held = timing.songs if timing is not None else {}
        out = tuple(A.SongOut(s.song_id, s.label or s.song_id, s.revisions[-1].revision_id, len(lib.song(s.song_id).revisions),
                              tuple(sorted(set(A.song_closure(sub, s.song_id, profile)) | (set(held[s.song_id].digests())
                                                                                              if s.song_id in held else set()))))
                    for s in songs)
        closure = {d for so in out for d in so.assets}
        if sizes is None:
            sizes = {d: snap.objects[d].size for d in closure if d in snap.objects}
        return W.ExportSource(profile, scope, setlist_id if scope == 'setlist' else None, sub, out, sizes,
                              opener or self._store_opener, {}, {}, {}, A.required_capabilities(sub), self.version, None, None, timing)

    def _build_source_from_build(self, snap, profile, pb, sizes, opener, ids=None) -> W.ExportSource:
        """The ONE construction (`archive.performance`), shared with publication admission."""
        order = self._authoritative_scope(snap, profile, 'setlist', pb.setlist_id, ids, pb)[0]
        exp = self._expected_timing(snap, profile, order, pb)
        try:
            return PF.source_from_build(snap.library, pb, profile, sizes=sizes, objects=snap.objects,
                                        opener=opener or self._store_opener, version=self.version,
                                        timing=dict(exp.songs) if exp is not None else None, scope=exp.scope if exp is not None else None)
        except PF.SourceError as e:
            raise ServiceError(SELECTION_INVALID, e.message) from None

    def _same_build(self, plan, pb) -> None:
        """The source stays bound to the immutable build the operator reviewed from planning through execution (F03)."""
        if (plan.get('build') or {}).get('id') != pb.build_id:
            raise ServiceError(PLAN_STALE, 'the published build changed before the export began')

    @staticmethod
    def _inconsistent(why) -> 'ServiceError':
        return ServiceError(SELECTION_INVALID, 'the timing facts of this export are inconsistent; no complete backup is possible',
                            {'reason': E.TIMING_IDENTITY_INCONSISTENT, 'why': str(why)})

    @staticmethod
    def _check_records(profile, timing) -> None:
        """Referential integrity of the timing records an export carries, by the store's own definition (`check_export_song`), profile-aware."""
        held = {sid: ts for sid, ts in sorted((timing.songs if timing is not None else {}).items()) if ts is not None and not ts.empty}
        for sid, ts in held.items():
            try:
                TR.check_export_song(ts, sid, profile)
            except StoreError as e:
                raise BackupService._inconsistent(e.message) from e
        clash = TR.role_conflict(SimpleNamespace(songs=held))      # PR 38 F07: the store's own invariant over the WHOLE selected timing state
        if clash is not None:
            raise BackupService._inconsistent(f'one content digest is declared as incompatible timing document kinds: {clash[:12]}')

    @staticmethod
    def _fingerprints(lib, profile, ids, timing=None, carried=None) -> list:
        """What the archive will reconstruct, fingerprinted from the library the export was derived from (F02). `timing` is the export's
        `ExportTiming` (None for an export without actual timing content: the V4.3 fingerprints exactly). Records are validated first."""
        BackupService._check_records(profile, timing)
        out = []
        for i in ids:
            try:
                comps = RC.song_components(profile, timing, i)
            except RC.TimingIdentityError as e:
                raise BackupService._inconsistent(e) from e
            play, full = FP.song_fingerprints(lib, i, comps, (carried or {}).get(i))
            out.append((i, play, full if profile == 'full' else None))
        return out

    @staticmethod
    def _identity(profile, export_id, scope, setlist_id, songs, library, build, gains, required, reserved, timing=None) -> str:
        """The ONE call of `export_identity` for an intended source and for a verified manifest alike (PR 38 F05): VALIDATE first (the exact
        per-song closure against the one canonical audio closure plus the declared timing, the records' referential integrity, pins,
        completeness), canonicalise second, hash third. No identity exists for a representation that is invalid or incomplete, whichever
        side it comes from, so two matching invalid representations never reconcile."""
        try:
            audio = {x.song_id: set(A.song_closure(library, x.song_id, profile)) for x in songs}
            closures = {x.song_id: set(x.assets) for x in songs}
            RC.check_closures(closures, audio, timing)
            BackupService._check_records(profile, timing)
            comp = RC.export_component(profile, timing, required, closures, build, reserved)
        except RC.TimingIdentityError as e:
            raise BackupService._inconsistent(e) from e
        except KeyError as e:
            raise BackupService._inconsistent(f'the exported songs and their content cannot be resolved: {e}') from e
        return FP.export_identity(profile, export_id, scope, setlist_id, songs, library, build, gains, required, reserved, comp)

    @staticmethod
    def _authoritative_scope(snap, profile, scope, setlist_id, ids, pb) -> tuple:
        """(unique song ids in order, setlist occurrences or None) of the AUTHORITATIVE selection, derived from the immutable published build,
        the unpublished setlist of the snapshot or the operator's song selection, and never from the source being checked (PR 38 F06). A
        published build's scope is its own setlist as published (`pb.snapshot`, cross-checked against its pinned entries): it may differ from the
        current editable setlist. The occurrences of a setlist may repeat a song; the reconstruction records are the unique songs."""
        if pb is not None:
            sl = pb.snapshot.setlists[0] if pb.snapshot is not None and len(pb.snapshot.setlists) == 1 else None
            if sl is None or sl.setlist_id != pb.setlist_id or pb.setlist_id != setlist_id:
                raise BackupService._inconsistent('the published build does not carry its own setlist')
            order = list(dict.fromkeys(sl.songs))
            if order != list(dict.fromkeys(e.song_id for e in pb.build.entries)):
                raise BackupService._inconsistent('the published build and its setlist name different songs')
            return order, tuple(sl.songs)
        if scope == 'setlist':
            try:
                sl = snap.library.setlist(setlist_id)
            except (KeyError, StopIteration, AttributeError):
                raise BackupService._inconsistent('the selected setlist is not retained') from None
            return list(dict.fromkeys(sl.songs)), tuple(sl.songs)
        return list(ids), None

    @staticmethod
    def _bind_source(snap, src: W.ExportSource, profile, scope, setlist_id, ids, pb=None, inherited=None) -> None:
        """Bind an intended source to the selection it claims to represent (PR 38 F06), then to the timing of the store (`_bind_timing`).
        The expected song scope comes from the authority (`_authoritative_scope`): a source cannot define the scope its own completeness is
        judged against. The source must carry exactly those songs, once each and in order, as its library's songs and (for a setlist) the
        setlist with its exact occurrences, and the identity of the build it was derived from. Applied at planning, at confirmation and
        before the first write, from the snapshot the plan was made from."""
        want, occurrences = BackupService._authoritative_scope(snap, profile, scope, setlist_id, ids, pb)
        got = [x.song_id for x in src.songs]
        lib = src.library
        if src.profile != profile or src.scope != scope or src.setlist_id != (setlist_id if scope == 'setlist' else None):
            raise BackupService._scope_mismatch('the source is not of the selected profile, scope and setlist')
        if got != want or sorted(x.song_id for x in lib.songs) != sorted(want):
            raise BackupService._scope_mismatch('the source omits, adds, duplicates or reorders songs relative to the authoritative selection')
        if scope == 'setlist':
            if len(lib.setlists) != 1 or lib.setlists[0].setlist_id != setlist_id or tuple(lib.setlists[0].songs) != occurrences:
                raise BackupService._scope_mismatch('the source does not carry the selected setlist with its exact song occurrences')
        elif lib.setlists:
            raise BackupService._scope_mismatch('a song export carries no setlist')
        if (src.build is None) != (pb is None) or (pb is not None and (src.build.build_id != pb.build_id or tuple(
                (e.song_id, e.revision.revision_id) for e in pb.build.entries) != tuple(tuple(x) for x in src.build.entries))):
            raise BackupService._scope_mismatch('the source is not derived from the selected immutable published build')
        BackupService._bind_timing(snap, src, pb, want, inherited)

    @staticmethod
    def _scope_mismatch(why) -> 'ServiceError':
        return ServiceError(SELECTION_INVALID, 'the export does not represent the selection it was made from',
                            {'reason': SOURCE_SCOPE_INCONSISTENT, 'why': str(why)})

    @staticmethod
    def _bind_timing(snap, src: W.ExportSource, pb=None, ids=None, inherited=None) -> None:
        """The intended source must represent its AUTHORITATIVE timing (PR 38 F05, F06; T5). The expectation is `_expected_timing` (derived from the
        store and the authoritative song scope `ids`, never from the source). A source that omits a required record together with its document is
        internally consistent but is not what the store holds: refused. `inherited` (the capability names the retained builds that include the songs
        contribute; None = not known to the caller) is bound exactly: the source states exactly the build's own stated names plus those. A verified
        manifest is judged by the facts it carries (`_identity`); a source is additionally bound here."""
        ids = [x.song_id for x in src.songs] if ids is None else list(ids)
        expected = BackupService._expected_timing(snap, src.profile, ids, pb)
        if expected is not None and inherited is not None:
            names = tuple(sorted(set(expected.stated) | set(inherited)))
            expected = replace(expected, stated=names)
        if not RC.same_timing(expected, src.timing, stated=expected is not None and inherited is not None):
            raise BackupService._inconsistent('the source does not represent the timing of the store it was selected from')
        if expected is not None and CAP.ADAPTIVE_TIMING not in set(src.required or ()):
            raise BackupService._inconsistent('an export that carries timing does not require the adaptive_timing capability')

    def _bind(self, snap, src, profile, scope, setlist_id, ids, pb) -> None:
        """`_bind_source` with the capability provenance the store derives for these songs (the authority for the stated names)."""
        if pb is not None and profile == 'performance':
            names = tuple(sorted(CAP.unsupported(CAP.provenance(pb.required, pb.pins, pb.stated))))      # D-T5-7: only the build's own; nothing is inherited from other builds
        else:
            try:
                names, _ = self.store.capability_provenance([x.song_id for x in src.songs])
            except StoreError as e:
                raise ServiceError(*_store_code(e)) from e
        self._bind_source(snap, src, profile, scope, setlist_id, ids, pb, inherited=names)
        want = self._current_provenance([x.song_id for x in src.songs]) if profile == 'full' and getattr(snap, 'timing', None) is not None else {}
        have = {sid: (tuple(sorted(n)), dict(r)) for sid, (n, r) in ((src.timing.provenance if src.timing is not None else None) or {}).items() if n or r}
        if {k: (tuple(sorted(n)), dict(r)) for k, (n, r) in want.items()} != have:
            raise self._inconsistent('the source does not carry the song-level capability provenance of the store it was selected from')

    def _store_opener(self, digest: str):
        path = self.store.objects.path(digest)
        fd = os.open(path, os.O_RDONLY | fsio.NOFOLLOW)
        return os.fdopen(fd, 'rb')

    def _target_facts(self, media_id: str):
        if self.media is None:
            raise ServiceError(MEDIA_UNAVAILABLE, 'no removable media support is attached')
        d = self.media.descriptor(media_id) if isinstance(media_id, str) else None
        if d is None:
            raise ServiceError(MEDIA_UNAVAILABLE, 'the medium is not present')
        return d

    @staticmethod
    def _free(d):
        """The medium's MEASURED free space; unknown stays unknown (never assumed unlimited)."""
        if d.raw.free_bytes is not None:
            return d.raw.free_bytes
        try:
            st = os.statvfs(d.raw.mount_root)
            return st.f_bavail * st.f_frsize
        except (OSError, TypeError):
            return None

    @staticmethod
    def _free_basis(d) -> str:
        """Where the free-space figure comes from: `reported` (the media subsystem said so), `measured` (the filesystem was asked) or `unknown`."""
        if d.raw.free_bytes is not None:
            return 'reported'
        return 'measured' if d.raw.mount_root is not None else 'unknown'

    @staticmethod
    def _allocation(d) -> CAPY.Allocation:
        """The destination's allocation assumption for capacity planning: what the volume REPORTS, else the documented conservative estimate (F04)."""
        reported = getattr(d.raw, 'allocation_unit', None)
        if reported is None and d.raw.mount_root is not None:
            try:
                reported = os.statvfs(d.raw.mount_root).f_frsize or None
            except (OSError, TypeError):
                reported = None
        return CAPY.resolve(reported)

    @staticmethod
    def refusal_result(e) -> dict:
        """The bounded, structured facts of a refusal raised before any plan exists: its stable code, the operator-language presentation (the same
        contract a plan carries) and the measured detail. No plan is invented and nothing was started."""
        out = {'refusal': e.code, 'presentation': PRES.refusal(e.code, e.message), 'nothing_written': True, 'starts_audio': False}
        d = getattr(e, 'detail', None)
        if isinstance(d, dict):
            out['detail'] = {k: v for k, v in d.items() if isinstance(v, (str, int, bool, list)) and k != 'path'}
        return out

    def plan_backup(self, profile: str, media_id: str, *, entity_ids=None, setlist_id=None, build_id=None) -> dict:
        """Read-only. Everything a confirmation rests on is in the plan id, including the identity of the immutable
        published build the export is derived from (F03)."""
        snap = self.store.snapshot()
        facts = self._target_facts(media_id)            # ONE snapshot and ONE observation of the destination for the plan and its groups
        view = self._plan(snap, profile, media_id, entity_ids, setlist_id, build_id, facts=facts)
        refused = set(view.get('refusals') or ())
        if profile == 'full' and view.get('scope') == 'setlist' and refused & {'BACKUP_NOT_VIABLE', TARGET_INSUFFICIENT} \
                and len(view.get('songs') or ()) > 1:
            # T6: a Full setlist that does not fit ONE archive or ONE destination is explained together with the independent groups it can be
            # divided into (the existing sanctioned planner; read-only; nothing new is exposed or written). Never a performance backup.
            try:
                view = {**view, 'grouped': self.plan_backup_groups(media_id, setlist_id, snap=snap, facts=facts)}
            except ServiceError:
                pass
        return view

    def plan_backup_groups(self, media_id: str, setlist_id: str, *, snap=None, facts=None) -> dict:
        """Read-only. A Full backup of a setlist that does not fit ONE archive or ONE destination is planned as independent groups of songs
        (ADR 0043 11.4). Deterministic first-fit in the setlist's own order over each group's ACTUAL unique closure, measured by the one
        viability evaluator at the chunk size the writer will use (shared audio and timing counted once, never an average). A group closes when
        adding the next song would break the archive's structural limits, would not fit the destination (when its space is known), or would
        exceed the controller's bounded selection (`MAX_GROUP_SONGS`), so every group offered is EXECUTABLE as one `storage.backup`. Every group is
        a complete Full backup of the songs it names (never a backup of the published performance, never a split of an immutable build). Kinds
        of song that fit no group are named apart: `oversized` (structurally invalid on its own: the archive format cannot hold it) and
        `too_large_for_destination` (structurally valid, but this destination cannot hold it alone). `complete` means one thing: every song is in
        exactly one executable, recoverable group that fits the destination; `all_groups_fit_together` says separately whether the groups also fit
        together on this one destination. `snap` and `facts` let the caller plan the parent plan and its groups from ONE snapshot and ONE
        observation of the destination. Each group is a separate operator-approved backup, and capacity is re-evaluated before each."""
        snap = snap if snap is not None else self.store.snapshot()
        lib, _, ids = self._selection(snap, 'full', None, setlist_id)
        d = facts if facts is not None else self._target_facts(media_id)
        free = self._free(d)
        size = W.effective_chunk_size(type('T', (), {'max_file_bytes': d.max_file_bytes})(), self.chunk_size)
        alloc = self._allocation(d)
        cap = min(MAX_SONGS_PER_EXPORT, MAX_GROUP_SONGS)

        measures: dict = {}

        def measured(group):
            src = self.build_source(snap, 'full', 'songs', list(group), None)
            self._bind(snap, src, 'full', 'songs', None, list(group), None)
            m = VB.measure_source(src, chunk_size=size)
            bad = m.violations(MAX_SONGS_PER_EXPORT)
            measures[tuple(group)] = m.excesses(MAX_SONGS_PER_EXPORT)
            return bad, W.estimate(src, size, alloc)['required_bytes']

        def lost_of(group):
            """The SAME recoverability contract an individual plan reports (`_unrecoverable_songs`)."""
            return self._unrecoverable_songs(self.build_source(snap, 'full', 'songs', list(group), None))

        def fits(group):
            """(structurally valid, fits the destination, required bytes). A destination of unknown space is never assumed to fit."""
            try:
                bad, need = measured(group)
            except VB.NotEvaluable:
                return ('not_evaluable',), False, None
            return bad, (free is not None and need <= free), need

        groups, oversized, too_large, current = [], [], [], []
        for sid in ids:
            bad, ok, need = fits([sid])
            if bad:
                oversized.append({'song': sid, 'violations': list(bad), 'measurements': list(measures.get((sid,), ()))})
                continue
            if free is not None and not ok:
                too_large.append({'song': sid, 'required_bytes': need, 'free_bytes': free, 'shortfall_bytes': need - free})
                continue
            if len(current) < cap:
                bad, ok, _ = fits(current + [sid])
                if not bad and (ok or free is None):
                    current = current + [sid]
                    continue
            if current:
                groups.append(current)
            current = [sid]
        if current:
            groups.append(current)
        out, not_recoverable = [], []
        for g in groups:
            _, need = measured(g)
            lost = lost_of(g)
            not_recoverable += lost
            out.append({'songs': g, 'required_bytes': need, 'fits_medium': free is not None and need <= free,
                        'recoverability': {'complete_backup': not lost, 'not_recoverable': lost}})
        total = sum(g['required_bytes'] for g in out)
        together = free is not None and total <= free
        complete = not oversized and not too_large and not not_recoverable and all(g['fits_medium'] for g in out)
        plan = {'kind': 'backup_groups', 'profile': 'full', 'setlist': setlist_id, 'allocation': alloc.as_dict(), 'groups': out, 'oversized': oversized,
                'too_large_for_destination': too_large, 'free_bytes': free, 'not_recoverable': not_recoverable,
                'max_songs_per_group': cap, 'cumulative_required_bytes': total, 'all_groups_fit_together': together,
                'groups_fitting_individually': sum(1 for g in out if g['fits_medium']),
                'complete': complete, 'splits_published_performance': False, 'starts_audio': False, 'deletes_anything': False,
                'note': ('Every group is a complete backup of its songs; none replaces a backup of the published performance. '
                         + ('The groups fit this destination together.' if together else
                            'Each group is a separate backup; together they do not fit this destination, so later groups need space freed or another destination.'))
                if complete else
                ('Some songs cannot be backed up completely on this destination, or their archive would not restore faithfully. '
                 'Nothing was written and nothing was removed.')}
        plan['presentation'] = PRES.groups_presentation(plan, free_basis=self._free_basis(d))
        return plan

    def _plan(self, snap, profile, media_id, entity_ids, setlist_id, build_id, facts=None) -> dict:
        """The plan derived from ONE store snapshot: execution plans from the very snapshot it then exports (R03)."""
        lib, scope, ids = self._selection(snap, profile, entity_ids, setlist_id)
        if build_id is not None and scope != 'setlist':
            raise ServiceError(SELECTION_INVALID, 'a published build is exported through its setlist')
        pb = self._published(snap, setlist_id, build_id) if scope == 'setlist' else None
        if pb is None and scope == 'setlist' and profile == 'performance':
            raise ServiceError(BUILD_REQUIRED, 'a performance backup is of a published build and this setlist has none')
        d = facts if facts is not None else self._target_facts(media_id)
        src = self.build_source(snap, profile, scope, ids, setlist_id, pb=pb)
        self._bind(snap, src, profile, scope, setlist_id, ids if scope == 'songs' else None, pb)
        missing = [x for x in src.closure() if x not in src.sizes]
        if missing:
            raise ServiceError(SELECTION_INVALID, 'the selection names content the library does not hold')
        refusals = []
        if d.role in (MM.PROTECTED, MM.SETLIST) or set(d.refusal_reasons) & (MM.PROTECTIONS | {MM.IMPORT_SOURCE}):
            refusals.append(MEDIA_NOT_ELIGIBLE)         # an import stick or a protected device is never a target
        elif not d.archive_capable:
            refusals.append(MEDIA_NOT_PREPARED)
        if d.raw.mount_root is None:
            refusals.append('MEDIA_NOT_MOUNTED')
        elif not d.uses()['backup'] and d.uses()['read_only']:
            refusals.append(MEDIA_READ_ONLY)             # a read-only medium is a restore source, never a destination
        free = self._free(d)
        size = W.effective_chunk_size(type('T', (), {'max_file_bytes': d.max_file_bytes})(), self.chunk_size)
        alloc = self._allocation(d)
        est = W.estimate(src, size, alloc)      # the ONE estimator, bound to the destination assumption the operator confirms (F04)
        try:                     # the structural contract of the SAME selection at the chunk size the writer will actually use (D2)
            m = VB.measure_source(src, chunk_size=size)
            structural, excesses = m.violations(MAX_SONGS_PER_EXPORT), m.excesses(MAX_SONGS_PER_EXPORT)
        except VB.NotEvaluable:
            structural, excesses = ('not_evaluable',), ()
        if structural:
            refusals.append('BACKUP_NOT_VIABLE')
        fits = free is not None and est['required_bytes'] <= free
        if not fits:
            refusals.append(TARGET_INSUFFICIENT)
        lost = self._unrecoverable_songs(src)
        editable = []
        if profile == 'performance':       # R03: a draft, ANY earlier retained revision or editable-role content is editable material
            editable = [s.song_id for s in lib.songs if s.song_id in ids and FP.has_editable_material(lib, s.song_id)]
        body = {'kind': 'backup', 'rev': snap.revision, 'profile': profile, 'scope': scope, 'setlist': setlist_id,
                'songs': [[s.song_id, s.revision_id, s.revision_index] for s in src.songs],
                'closure': list(src.closure()), 'media': [d.media_id, d.topology_revision], 'alloc': [alloc.unit, alloc.basis],
                'build': None if pb is None else [pb.build_id, pb.manifest_sha256]}
        if src.timing is not None:           # T5: the timing facts the reviewed export rests on (absent for a timing-independent export)
            body['timing'] = [W.format_of(src), [list(p) for p in RC.declared_pins(src.timing.pins)],
                              None if src.timing.scope is None else [list(p) for p in RC.declared_pins(src.timing.scope)],
                              sorted(src.stated or ())]
        plan_id = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(',', ':')).encode()).hexdigest()[:32]
        view = {'plan': plan_id, 'kind': 'backup', 'profile': profile, 'scope': scope,
                'songs': [{'id': s.song_id, 'label': s.label, 'revision': s.revision_index} for s in src.songs],
                'asset_count': len(src.closure()), 'payload_bytes': est['payload_bytes'],
                'required_bytes': est['required_bytes'], 'capacity': {k: est[k] for k in (
                    'allocation', 'files', 'allocated_bytes', 'directory_bytes', 'manifest_bytes')}, 'target': {'media': d.public_view(self.media.state_of(d.media_id, d)),
                                                                    'free_bytes': free, 'fits': fits},
                'executable': not refusals, 'refusals': refusals, 'structural_violations': list(structural), 'structural_measurements': list(excesses),
                'preserves': 'playback and editable material' if profile == 'full' else 'playback only',
                'not_covered': {'editable_songs': editable} if editable else {},
                'build': None if pb is None else {'id': pb.build_id, 'library_generation': pb.library_generation,
                                                  'pinned_gains': len(pb.gains), 'active': pb.build_id == snap.active},
                'capabilities': {'unsupported_required': [c for c in src.required if c not in A.PLAYBACK_CAPABILITIES],
                                 'reserved_metadata': bool(src.reserved)},
                'recoverability': {'complete_backup': not lost, 'not_recoverable': lost,
                                   'explanation': None if not lost else 'This archive will be verified, but a restore cannot keep these songs\' '
                                   'capability requirements without their published performance, so it is not a complete backup of them and '
                                   'does not make their material eligible for removal. Back up the published performance instead.'},
                'recommended': profile == 'full', 'starts_audio': False, 'deletes_anything': False,
                'format': W.format_of(src), 'timing': self._timing_view(src)}
        # T6: stable constraint codes, the binding constraint, what can resolve it and whether capacity facts are measured, reported or assumed
        view['recoverability_presentation'] = PRES.recoverability_presentation(view.get('recoverability'))
        view['presentation'] = PRES.plan_presentation(view, free_basis=self._free_basis(d), allocation=alloc.as_dict(), song_count=len(src.songs))
        self._plans[plan_id] = view
        while len(self._plans) > MAX_PLANS:
            self._plans.pop(next(iter(self._plans)))
        return view

    @staticmethod
    def carried_provenance(profile, fmt, required, reserved, build, timing, song_ids) -> dict:
        """THE definition of the capability provenance an archive can faithfully RESTORE for each song of a Full archive (D-T5-5, F06): what it
        carries per song (format 2) or, for the songs of a published performance it carries, what that performance restores. Nothing else: the mere
        presence of a build proves nothing about provenance. Used identically for an intended source and for a verified manifest.
        {song_id: (sorted unsupported names, reserved metadata)}, non-empty entries only."""
        if profile != 'full':
            return {}
        out = {}
        if fmt in A.TIMING_FORMATS:
            for sid, (n, r) in ((timing.provenance if timing is not None else None) or {}).items():
                if n or r:
                    out[sid] = (tuple(sorted(n)), dict(r))
            if build is not None and build.required is not None:
                own = tuple(sorted(CAP.unsupported(CAP.provenance(build.required, timing.pins if timing is not None else (), build.stated))))
                for sid, _ in build.entries:
                    names, rsv = out.get(sid, ((), {}))
                    merged_names = tuple(sorted(set(names) | set(own)))
                    merged_res = {**dict(build.reserved or {}), **rsv}
                    if merged_names or merged_res:
                        out[sid] = (merged_names, merged_res)
        elif build is not None:
            names = tuple(sorted(CAP.unsupported(required or ())))        # a format 1 archive restores its aggregate onto its build (V4.3)
            if names or reserved:
                for sid, _ in build.entries:
                    out[sid] = (names, dict(reserved or {}))
        return out

    def _current_provenance(self, ids) -> dict:
        try:
            return self.store.song_provenance(ids)
        except StoreError as e:
            if e.code == E.CAPABILITY_PROVENANCE:
                raise ServiceError(CAPABILITY_PROVENANCE, e.message, e.detail) from e
            raise ServiceError(*_store_code(e)) from e

    def _unrecoverable_songs(self, src: W.ExportSource) -> list:
        """F01/F06: the songs of a Full export whose CURRENT capability provenance this archive cannot restore exactly: a legacy store has no
        representation for song-level provenance and a song-only archive has no build to carry it. Verified is not recoverable; coverage uses the
        very same comparison through the fingerprints."""
        if src.profile != 'full':
            return []
        ids = [s.song_id for s in src.songs]
        want = self._current_provenance(ids)
        have = self.carried_provenance(src.profile, W.format_of(src), src.required, src.reserved, src.build, src.timing, ids)
        out = []
        for sid, (names, rsv) in want.items():
            h = have.get(sid)
            if h is None or tuple(sorted(h[0])) != tuple(sorted(names)) or dict(h[1]) != dict(rsv):
                out.append({'song': sid, 'reason': 'CAPABILITY_PROVENANCE_NOT_CARRIED' if h is None else 'CAPABILITY_PROVENANCE_DIFFERS'})
        return out

    @staticmethod
    def _timing_view(src: W.ExportSource) -> dict | None:
        """What the reviewed export says about timing, in the operator's terms (None for a timing-independent export). Never a build, never a pin that
        the store does not hold: `coverage` is the song-level playback scope a Full backup establishes."""
        t = src.timing
        if t is None:
            return None
        held = {sid: ts for sid, ts in t.songs.items() if ts is not None and not ts.empty}
        return {'songs_with_timing': sorted(held), 'approved_revisions': sum(len(ts.revisions) for ts in held.values()),
                'working_material': src.profile == 'full' and any(ts.observations or ts.candidates or ts.working for ts in held.values()),
                'published_pins': len(t.pins), 'coverage_scope': None if t.scope is None else len(t.scope),
                'requires': sorted(set(src.required) & {CAP.ADAPTIVE_TIMING}), 'stated': sorted(src.stated or ())}

    # -- backup execution ------------------------------------------------------------------------------------------------------
    def check_backup(self, plan_id: str, profile: str, media_id: str, *, entity_ids=None, setlist_id=None,
                     build_id=None) -> dict:
        """The SLOW half of starting a backup (reads the medium's facts): refuses unless the reviewed plan is current."""
        plan = self.plan_backup(profile, media_id, entity_ids=entity_ids, setlist_id=setlist_id, build_id=build_id)
        if plan['plan'] != plan_id:
            raise ServiceError(PLAN_STALE, 'the reviewed selection no longer matches the appliance')
        if not plan['executable']:
            raise ServiceError(plan['refusals'][0], 'the backup cannot be executed', {'refusals': plan['refusals']})
        return plan

    def start_backup(self, plan_id: str, profile: str, media_id: str, *, entity_ids=None, setlist_id=None,
                     build_id=None) -> dict:
        self.check_backup(plan_id, profile, media_id, entity_ids=entity_ids, setlist_id=setlist_id, build_id=build_id)
        return self.launch_backup(plan_id, profile, media_id, entity_ids=entity_ids, setlist_id=setlist_id,
                                  build_id=build_id)

    def launch_backup(self, plan_id: str, profile: str, media_id: str, *, entity_ids=None, setlist_id=None,
                      build_id=None) -> dict:
        """The QUICK half: start the job (the worker re-derives the plan before its first write)."""
        return self._start('backup', lambda job: self._run_backup(job, plan_id, profile, media_id, entity_ids, setlist_id,
                                                                  build_id))

    def _run_backup(self, job: Job, plan_id, profile, media_id, entity_ids, setlist_id, build_id=None) -> dict:
        owner = f'backup:{job.id}'
        try:
            target = self.media.resolve_target(media_id, owner, write=True)
        except MediaRefused as e:
            raise ServiceError(_media_code(e), 'the medium cannot be used') from e
        synced, attempt = False, None
        try:
            snap = self.store.snapshot()            # ONE authoritative source: planned, built and fenced from this snapshot
            plan = self._plan(snap, profile, media_id, entity_ids, setlist_id, build_id)
            if plan['plan'] != plan_id:
                raise ServiceError(PLAN_STALE, 'the selection changed before the export began')
            if not plan['executable']:       # a matching identity is not admission: the REVALIDATED decision binds (F08)
                raise ServiceError(plan['refusals'][0], 'the backup is no longer admissible', {'refusals': plan['refusals']})
            if not self.idle():
                raise ServiceError(NOT_IDLE, 'the appliance is not safely idle')
            lib, scope, ids = self._selection(snap, profile, entity_ids, setlist_id)
            pb = self._published(snap, setlist_id, build_id) if scope == 'setlist' else None
            if pb is not None:
                self._same_build(plan, pb)
            src = self.build_source(snap, profile, scope, ids, setlist_id, pb=pb)
            self._bind(snap, src, profile, scope, setlist_id, ids if scope == 'songs' else None, pb)
            when, clock = self.clock()
            export_id = L.new_id()
            self.fault('backup.before_attempt')
            try:
                attempt = self.store.begin_attempt(
                    profile=profile, scope=scope, setlist_id=setlist_id,
                    songs=[(s.song_id, s.revision_index, s.revision_id) for s in src.songs], closure=src.closure(),
                    export_id=export_id, media_id=target.media_id, media_label=target.label, clock=clock,
                    fingerprints=self._fingerprints(src.library, profile, [s.song_id for s in src.songs], src.timing,
                                                    self.carried_provenance(profile, W.format_of(src), src.required, src.reserved, src.build,
                                                                            src.timing, [s.song_id for s in src.songs])),
                    identity=self._identity(profile, export_id, src.scope, src.setlist_id, src.songs, src.library, src.build,
                                            src.gains, src.required, src.reserved, src.timing),
                    expected_generation=snap.generation, expected_selection=snap.selection_seq,
                    build_id=None if pb is None else pb.build_id)
            except StoreError as e:
                raise ServiceError(*_store_code(e)) from e
            if pb is not None:                  # retention is acquired: the SAME immutable build, by its recorded identity
                try:
                    again = self.store.published_build(pb.build_id)
                except StoreError as e:
                    raise ServiceError(*_store_code(e)) from e
                if again.manifest_sha256 != pb.manifest_sha256:
                    raise ServiceError(PLAN_STALE, 'the published build changed before the export began')
            try:
                name = naming.archive_name(date=when[:10] if when else None,
                                           revision=max(s.revision_index for s in src.songs),
                                           exists=lambda n: fsio.kind(os.path.join(target.root, n)) is not None)
            except naming.NameExhausted as e:
                raise ArchiveError(A.NAME_EXISTS, 'no unused archive name could be produced') from e
            job.cancellable = True
            res = W.export(src, target, name, export_id=export_id, created=when, clock=clock, chunk_size=self.chunk_size,
                           fault=self.fault, cancel=job.cancelled, progress=job.progress,
                           allocation=CAPY.Allocation(plan['capacity']['allocation']['unit_bytes'], plan['capacity']['allocation']['basis']))
            job.cancellable = False
            job.phase = 'recording'
            synced = True
            out = {'ok': True, 'outcome': 'verified', 'archive': name, 'format': res.format, 'exported_bytes': res.exported_bytes,
                   'assets': res.assets, 'chunks': res.chunks, 'profile': profile, 'media_id': target.media_id,
                   'songs': [{'id': s.song_id, 'revision': s.revision_index} for s in src.songs],
                   'verification': 'read back from the medium and matched', 'starts_audio': False,
                   'deleted_anything': False, 'offer': None}
            try:
                rec = self.store.end_attempt(attempt['attempt'], status=EV.VERIFIED, exported_bytes=res.exported_bytes,
                                             archive={'name': name, 'format': res.format,
                                                      'manifest_sha256': res.manifest_sha256,
                                                      'manifest_bytes': res.manifest_bytes}, completed=when)
                attempt = None
                out.update({'receipt': rec['receipt_id'], 'evidence': 'recorded' if rec['durable'] else 'unconfirmed',
                            'safe_to_remove_media': False})
                if rec['durable']:       # R05: a removal is offered ONLY on authoritative, durable evidence
                    out['offer'] = 'review_material_for_removal'
                else:
                    out.update({'outcome': 'verified_unconfirmed', 'ok': False, 'code': EVIDENCE_NOT_RECORDED, 'offer': None,
                                'archive_complete': True,
                                'note': 'The archive on the medium is complete and verified, but the appliance could not '
                                        'confirm its own record of it. It is not counted as a backup until that is '
                                        'reconciled; nothing is offered for removal.'})
            except Exception as e:               # refused, failed or unexpected: the archive stays, nothing is claimed
                attempt = None                    # the store has already released the claim and the protection (F05)
                out.update({'ok': False, 'outcome': 'verified_unrecorded', 'code': EVIDENCE_NOT_RECORDED,
                            'archive_complete': True, 'receipt': None, 'evidence': 'failed',
                            'evidence_code': getattr(e, 'code', 'INTERNAL_ERROR'),
                            'recoverable': True, 'safe_to_remove_media': False, 'offer': None,
                            'note': 'The archive on the medium is complete and verified, but the appliance could not record '
                                    'it. It is NOT counted as a backup and nothing is offered for removal on the strength '
                                    'of it. Reconcile the backup record once storage allows it.'})
            return out
        except ArchiveError as e:
            a, attempt = attempt, None
            return self._backup_failed(a, e)
        except ServiceError as e:
            a, attempt = attempt, None
            self._settle_attempt(a, EV.FAILED, e.code)
            raise
        finally:
            try:
                target.release(synced=synced)
            except Exception:
                pass
            self._settle_attempt(attempt, EV.INTERRUPTED, 'INTERNAL_ERROR')   # an unexpected error never leaves it open

    def _settle_attempt(self, attempt, status, failure, partial=None):
        """End an open attempt as not verified. Total: the receipt is evidence, never a reason to fail again."""
        if attempt is None:
            return None
        try:
            return self.store.end_attempt(attempt['attempt'], status=status, failure=failure[:60], partial=partial)
        except Exception:
            return None

    def _backup_failed(self, attempt, e: ArchiveError) -> dict:
        status = {A.CANCELLED: EV.CANCELLED, A.TARGET_REMOVED: EV.INTERRUPTED}.get(e.code, EV.FAILED)
        rec = self._settle_attempt(attempt, status, e.code, e.partial)
        return {'ok': False, 'outcome': 'cancelled' if e.code == A.CANCELLED else 'failed', 'code': e.code,
                'stage': e.stage, 'uncertain_durability': e.uncertain, 'incomplete_archive': e.partial,
                'receipt': rec['receipt_id'] if rec else None,
                'note': ('No backup was created. Local content, published builds and earlier backups are unchanged.'
                         if not e.uncertain else
                         'The archive may be complete but its durability could not be confirmed; it is NOT counted '
                         'as a backup.'),
                'detail': e.detail}

    # -- reconciliation of backup evidence (F05) ---------------------------------------------------------------------------------
    MAX_RECONCILE = EV.KEEP_FAILED

    def reconcile_evidence(self, media_id: str) -> dict:
        """Bounded, explicit, operator-initiated. A verified archive whose own receipt could not be written (storage
        admission refused, a filesystem error, a crash) is found on the same medium by its export identity, re-verified
        byte for byte, matched against what the interrupted attempt promised (profile, exact song revisions, dependency
        closure and structure) and only then recorded. A mismatch or a missing archive changes nothing."""
        return self._start('reconcile', lambda job: self._run_reconcile(job, media_id))

    def _run_reconcile(self, job: Job, media_id) -> dict:
        target = self._claim(media_id, f'reconcile:{job.id}')
        try:
            snap = self.store.snapshot()
            pending = [r for r in snap.receipts if r.status == EV.INTERRUPTED and r.archive is None
                       and r.media_id == target.media_id][-self.MAX_RECONCILE:]
            try:
                listing = {a['export_id']: a for a in R.list_archives(target.root)['archives'] if a['state'] == 'complete'}
            except ArchiveError as e:
                raise ServiceError(ARCHIVE_UNAVAILABLE, e.message) from e
            settled, unmatched, unconfirmed, unsynced = [], [], [], []
            for r in pending:
                a = listing.get(r.export_id)
                if a is None:
                    unmatched.append({'receipt': r.receipt_id, 'reason': 'archive_not_on_medium'})
                    continue
                try:                        # P01: the archive's identity is sealed BEFORE it is verified and held to it at the end
                    sealed = W.seal(target.root, a['name'])
                except ArchiveError as e:
                    unsynced.append({'receipt': r.receipt_id, 'archive': a['name'], 'code': e.code})
                    continue
                view = self._open(target, a['name'], full=True, job=job)
                if sealed['manifest'][4] != view.manifest_sha256:
                    unsynced.append({'receipt': r.receipt_id, 'archive': view.name, 'code': A.ARCHIVE_CHANGED})
                    continue
                if r.identity is None:
                    unmatched.append({'receipt': r.receipt_id, 'reason': 'receipt_lacks_semantic_identity'})
                    continue
                if view.manifest.timing is not None:     # the timing documents are valid timing knowledge, not merely bytes that hash
                    try:
                        bad = R.read_timing(view, guard=lambda: self._guard(target)).problems
                    except ArchiveError as e:
                        unsynced.append({'receipt': r.receipt_id, 'archive': view.name, 'code': e.code})
                        continue
                    if bad:
                        unmatched.append({'receipt': r.receipt_id, 'reason': 'archive_timing_documents_invalid'})
                        continue
                if not self._matches_attempt(r, view.manifest, view.manifest.timing):
                    unmatched.append({'receipt': r.receipt_id, 'reason': 'archive_differs_from_attempt'})
                    continue
                try:                        # the SAME durability contract as an ordinary backup, on the same anchored volume
                    W.prove_durable(target, target.root, self.fault, view.name, sealed)
                except ArchiveError as e:
                    unsynced.append({'receipt': r.receipt_id, 'archive': view.name, 'code': e.code})
                    continue                # the interrupted receipt and the archive are left untouched for a later attempt
                try:
                    done = self.store.settle_unrecorded(r.receipt_id, archive={
                        'name': view.name, 'format': view.format, 'manifest_sha256': view.manifest_sha256,
                        'manifest_bytes': view.manifest_bytes}, exported_bytes=view.manifest.total_bytes,
                        completed=view.manifest.created)
                except StoreError as e:
                    raise ServiceError(*_store_code(e)) from e
                if done.get('durable'):
                    settled.append({'receipt': r.receipt_id, 'archive': view.name})
                else:                       # verified external data is not committed local evidence (R05)
                    unconfirmed.append({'receipt': r.receipt_id, 'archive': view.name})
            if unsynced:
                return {'ok': False, 'outcome': 'reconciliation_not_durable', 'code': unsynced[0]['code'], 'settled': settled,
                        'unsynced': unsynced, 'unconfirmed': unconfirmed, 'unmatched': unmatched, 'starts_audio': False,
                        'deleted_anything': False, 'offer': None,
                        'note': 'The archive was verified, but the medium could not be synchronised or is no longer the '
                        'confirmed one. Nothing was recorded; the interrupted attempt and the archive are unchanged, so '
                        'reconciliation can be attempted again.'}
            if unconfirmed:
                return {'ok': False, 'outcome': 'reconciled_unconfirmed', 'code': EVIDENCE_NOT_RECORDED, 'settled': settled,
                        'unconfirmed': unconfirmed, 'unmatched': unmatched, 'starts_audio': False, 'deleted_anything': False,
                        'offer': None, 'note': 'The archive was verified, but the appliance could not confirm its own record '
                        'of it. It is not counted as a backup until that is confirmed; reconcile again once storage allows.'}
            return {'ok': True, 'outcome': 'reconciled' if settled else 'nothing_to_reconcile', 'settled': settled,
                    'unmatched': unmatched, 'starts_audio': False, 'deleted_anything': False}
        finally:
            target.release()

    @staticmethod
    def _matches_attempt(r, m: A.Manifest, timing=None) -> bool:
        """`timing`: the `ExportTiming` the verified manifest reconstructs. A format 1 manifest carries none (None); the format 2 reader of T5
        supplies it. A timing-aware attempt is therefore never matched by a manifest that cannot show its timing."""
        if m.profile != r.profile or {(s.song_id, s.revision_index, s.revision_id) for s in m.songs} != set(r.songs):
            return False
        if sorted({d for s in m.songs for d in s.assets}) != list(r.closure):
            return False
        if not r.fingerprints:
            return False
        if r.scope != m.scope or r.setlist_id != m.setlist_id:
            return False
        if m.export_id != r.export_id or r.identity is None:
            return False                  # a receipt without a complete semantic identity is never inferred recoverable
        try:
            theirs = BackupService._identity(m.profile, m.export_id, m.scope, m.setlist_id, m.songs, m.library, m.build, m.gains,
                                             m.required, m.reserved, timing)
        except ServiceError:
            return False                  # contradictory timing facts in the manifest: never inferred recoverable
        if r.identity != theirs:
            return False                  # same audio and structure, different arrangement, approved semantics or timing state
        want = {i: (p, e) for i, p, e in r.fingerprints}
        try:
            got = BackupService._fingerprints(m.library, m.profile, [s.song_id for s in m.songs], timing,
                                              BackupService.carried_provenance(m.profile, getattr(m, 'format', A.FORMAT_TIMING if timing is not None else A.FORMAT), m.required, m.reserved, m.build, timing,
                                                                               [s.song_id for s in m.songs]))
        except ServiceError:
            return False
        for (sid, play, full) in got:
            if want.get(sid) != (play, full):
                return False
        return True

    # -- unmanaged (USB-only published) material --------------------------------------------------------------------------------
    def export_unmanaged(self, source: W.ExportSource, media_id: str) -> dict:
        """Archive material that is not retained in the store (for example a published USB-only setlist read read-only from
        its import medium). The source is only read. No local evidence exists because nothing local is covered, so this can
        never create removal eligibility."""
        try:
            target = self.media.resolve_target(media_id, 'unmanaged-export', write=True)
        except MediaRefused as e:
            raise ServiceError(_media_code(e)) from e
        ok = False
        try:
            when, clock = self.clock()
            name = naming.archive_name(date=when[:10] if when else None, exists=lambda n: fsio.kind(os.path.join(target.root, n)) is not None)
            res = W.export(source, target, name, export_id=L.new_id(), created=when, clock=clock, chunk_size=self.chunk_size,
                           fault=self.fault)
            ok = True
            return {'archive': name, 'exported_bytes': res.exported_bytes, 'evidence': 'none'}
        except ArchiveError as e:
            raise ServiceError(e.code, e.message, e.detail) from e
        finally:
            target.release(synced=ok)

    # -- archives on a medium ----------------------------------------------------------------------------------------------------
    def list_archives(self, media_id: str) -> dict:
        d = self._target_facts(media_id)
        try:
            target = self.media.resolve_target(media_id, 'list')
        except MediaRefused as e:
            raise ServiceError(_media_code(e)) from e
        try:
            out = R.list_archives(target.root)
        except ArchiveError as e:
            raise ServiceError(ARCHIVE_UNAVAILABLE, e.message) from e
        finally:
            target.release()
        return {'media': d.public_view(self.media.state_of(d.media_id, d)), **out}

    # -- restoration --------------------------------------------------------------------------------------------------------------
    def _open(self, target, archive_id, *, full, job=None):
        guard = lambda: self._guard(target)
        try:
            return R.open_archive(target.root, archive_id, full=full, guard=guard,
                                  cancel=job.cancelled if job else None,
                                  progress=(lambda n: job.progress('validating', job.done + n, job.total or 0)) if job else None)
        except ArchiveError as e:
            if e.code == A.UNSUPPORTED_FORMAT:
                raise ServiceError(ARCHIVE_UNSUPPORTED, e.message, e.detail) from e
            if e.code in (A.CANCELLED,):
                raise
            if e.code in (A.NOT_AN_ARCHIVE, A.INCOMPLETE, A.BAD_NAME):
                raise ServiceError(ARCHIVE_UNAVAILABLE, e.message, {'archive_code': e.code}) from e
            if e.code in (A.MEDIA_CHANGED, A.TARGET_REMOVED):
                raise ServiceError(MEDIA_CHANGED, e.message) from e
            raise ServiceError(ARCHIVE_INVALID, e.message, {'archive_code': e.code}) from e

    @staticmethod
    def _guard(target):
        if not target.still_present(fresh=True):
            raise ArchiveError(A.MEDIA_CHANGED, 'the medium is no longer the one the archive was validated on')

    def _claim(self, media_id, owner, *, write=False):
        if self.media is None:
            raise ServiceError(MEDIA_UNAVAILABLE, 'no removable media support is attached')
        try:
            return self.media.resolve_target(media_id, owner, write=write)
        except MediaRefused as e:
            raise ServiceError(_media_code(e), 'the medium cannot be used') from e

    @staticmethod
    def _archived_identity(snap, manifest: A.Manifest, sid: str) -> str | None:
        """PR 40 F13: may this archive be restored under the song identity `sid`? A song identity that is absent from the live library is NOT
        necessarily unused: it may have been archived locally, and an OLDER archive of it would resurrect removed revisions. None when safe (a
        previously unseen identity on an appliance whose archival history is complete, or THE archive that recovered the archival); otherwise a stable
        reason, and the restore is offered only as an independent copy. Absence of evidence is never read as safety once history was compacted."""
        if snap is None or snap.timing is None:
            return None                     # a store that never crossed the timing transition keeps its V4.3 behaviour exactly
        return EV.archived_identity_verdict(getattr(snap, 'evidence_history', EV.HISTORY_COMPLETE), snap.tombstones, snap.receipts,
                                            manifest.export_id, sid, snap.timing.archival)

    @staticmethod
    def _mapping(manifest: A.Manifest, local: Library, selected, conflict, snap=None):
        """Decide, per selected song, restore-as-is, restore-as-copy or skip, and the identity mapping of the copies. Pure.
        An identity that collides with ANYTHING retained locally is never reused: a conflicting song is restored as a copy
        (new identities everywhere) or skipped; nothing is merged or overwritten."""
        used_songs = {s.song_id for s in local.songs}
        used_assets = {a.asset_id for a in local.assets}
        used_inner = {c.cue_id for s in local.songs for r in s.revisions for c in r.cues} | \
                     {l.layer_id for s in local.songs for r in s.revisions for c in r.cues for l in c.layers}
        used_inner |= {c.cue_id for s in local.songs if s.draft for c in s.draft.cues} | \
                      {l.layer_id for s in local.songs if s.draft for c in s.draft.cues for l in c.layers}
        used_setlists = {x.setlist_id for x in local.setlists}
        arc = manifest.library
        rows, amap, taken_assets, taken_inner = [], {}, set(used_assets), set(used_inner)

        def asset_ids(song):
            return {l.asset_id for r in song.revisions for c in r.cues for l in c.layers} | \
                   {l.asset_id for c in (song.draft.cues if song.draft else ()) for l in c.layers}

        def inner_ids(song):
            cues = [c for r in song.revisions for c in r.cues] + (list(song.draft.cues) if song.draft else [])
            return {c.cue_id for c in cues} | {l.layer_id for c in cues for l in c.layers}
        for so in manifest.songs:
            if so.song_id not in selected:
                continue
            song = arc.song(so.song_id)
            archived = None if so.song_id in used_songs else BackupService._archived_identity(snap, manifest, so.song_id)
            clash = (so.song_id in used_songs or bool(inner_ids(song) & taken_inner) or archived is not None)
            action = 'restore'
            if clash:
                action = 'copy' if conflict == 'copy' else 'skip'
            row = {'song': so.song_id, 'label': so.label, 'action': action, 'conflict': clash}
            if archived is not None:
                row['reason'] = archived            # F13: stable reason; the identity is never reused, only a copy (or nothing) is offered
            rows.append(row)
        return rows, used_assets, used_setlists, taken_assets


    # -- timing-aware restoration (T5; ADR 0043 section 5; O-T5-1) ----------------------------------------------------------------
    @staticmethod
    def _renumbering(m: A.Manifest, todo) -> list:
        """D-T5-2: where a restored approved revision receives a DESTINATION-LOCAL index or loses a `supersedes` that points outside the archive. Only a
        Performance archive does this (it carries just the pinned revisions); a Full archive carries the whole retained history and is restored as it
        is. The immutable revision and profile documents and their digests are unchanged. This is local numbering, NOT an exact reconstruction of the
        original logical revision record, and a missing predecessor is not proof that none existed."""
        if m.timing is None or m.profile != 'performance':
            return []
        out = []
        for r in todo:
            ts = m.timing.songs.get(r['song'])
            if ts is None:
                continue
            carried = {x.revision_id for x in ts.revisions}
            for i, rec in enumerate(sorted(ts.revisions, key=lambda x: x.index), 1):
                outside = rec.supersedes is not None and rec.supersedes not in carried
                if rec.index != i or outside:
                    out.append({'song': r['song'], 'revision': rec.revision_id, 'archived_index': rec.index, 'local_index': i,
                                'predecessor_not_in_archive': outside, 'documents_unchanged': True,
                                'note': 'Numbered locally; this is not an exact reconstruction of the original revision record, and a missing '
                                        'predecessor is not proof that none existed.'})
        return out

    @staticmethod
    def _timing_refusals(m: A.Manifest, snap, reading) -> dict:
        """{song_id: (stable code, operator-readable reason)} of the songs whose timing knowledge cannot be restored faithfully HERE. A song is
        refused as a unit (never a partial profile); independent songs follow the ordinary plan. Nothing is repaired, remapped or inferred."""
        out = {}
        if m.timing is None:
            return out
        held = {sid for sid, ts in m.timing.songs.items() if not ts.empty}
        if getattr(snap, 'timing', None) is None:     # a timing archive never enables timing persistence silently (ADR 0043 4.1)
            for sid in sorted(held):
                out[sid] = (E.TIMING_NOT_ENABLED, 'Timing storage must be enabled before this song\'s timing knowledge can be restored.')
            for sid in sorted(set(m.timing.provenance or {}) - held):
                # D-T5-5: this appliance's catalog cannot retain capability provenance independently of a published build; the song is refused
                # conservatively (never restored without the requirement it carries, and the store is never transitioned implicitly)
                out[sid] = (E.TIMING_NOT_ENABLED, 'This song carries capability requirements that this appliance\'s storage format cannot keep '
                            'independently of a published performance. The explicit storage transition is needed first; nothing is changed.')
        for sid, (code, why) in (reading.problems.items() if reading is not None else ()):
            out.setdefault(sid, (code, why))
        return out

    @staticmethod
    def _apply_timing_refusals(rows, refusals) -> list:
        for r in rows:
            if r['song'] in refusals and r['action'] != 'skip':
                r['action'], r['reason'] = 'skip', refusals[r['song']][0]
                r['explanation'] = refusals[r['song']][1]
        return rows

    @staticmethod
    def _remap_timing(m: A.Manifest, snap, todo, order_map, suffix_of, reading) -> tuple:
        """The timing of the restored songs expressed in THIS store's identities: ({new song id: TimingSong}, {digest: bytes}, revision map
        {(archived song, archived revision id): new revision id}, historical associations). A logical identity that the destination already
        holds receives a NEW one (never an overwrite); the immutable documents are never rewritten, so approved meaning (the revision document and
        its portable structure context) is byte-identical; cue identities follow the song's own cue remapping (the same suffix) so an association
        keeps naming the SAME cue of the SAME structure. Observations and candidates stay working data; nothing is approved or adopted."""
        tc = getattr(snap, 'timing', None)
        taken_rev = {r.revision_id for ts in (tc.songs.values() if tc is not None else ()) for r in ts.revisions}
        taken_cand = {c.candidate_id for ts in (tc.songs.values() if tc is not None else ()) for c in ts.candidates}
        songs, docs, rmap, hist = {}, {}, {}, []
        for r in todo:
            sid = r['song']
            ts = m.timing.songs.get(sid) if m.timing is not None else None
            if ts is None or ts.empty:
                continue
            suf = suffix_of[sid]
            revs, cands = [], []
            for rec in sorted(ts.revisions, key=lambda x: x.index):
                nid = rec.revision_id if rec.revision_id not in taken_rev else L.new_id()
                taken_rev.add(nid)
                rmap[(sid, rec.revision_id)] = nid
            carried = {rec.revision_id for rec in ts.revisions}
            # ADR 0046: a Full archive of a lineage with gaps is restored AS IT IS: the numbers are the archive's own (never renumbered), the removed
            # predecessors stay explicit (never turned into "no predecessor"), and the high-water mark is carried so the numbers are never reused.
            lin = ts.lineage
            marks = {m.revision_id: m for m in (lin.removed if lin else ())}
            mmap = {}
            for mid in marks:
                mmap[mid] = mid if mid not in taken_rev else L.new_id()
                taken_rev.add(mmap[mid])
            for i, rec in enumerate(sorted(ts.revisions, key=lambda x: x.index), 1):
                sup = rmap[(sid, rec.supersedes)] if rec.supersedes in carried else mmap.get(rec.supersedes)
                revs.append(TR.RevisionRecord(rmap[(sid, rec.revision_id)], rec.index if lin is not None else i, rec.revision_digest,
                                              rec.profile_digest, rec.seq, rec.state, sup))
            cmap = {}
            for c in ts.candidates:
                cmap[c.candidate_id] = c.candidate_id if c.candidate_id not in taken_cand else L.new_id()
                taken_cand.add(cmap[c.candidate_id])
            for c in sorted(ts.candidates, key=lambda x: x.seq):
                cands.append(TR.CandidateRecord(cmap[c.candidate_id], c.digest,
                                                rmap[(sid, c.based_on)] if c.based_on in carried else mmap.get(c.based_on), c.seq))
            working = {k: (v + suf if (v is not None and suf) else v) for k, v in ts.working.items()}
            songs[order_map[sid]] = TR.TimingSong(ts.observations, tuple(cands), tuple(revs), MappingProxyType(working),
                                                  cmap.get(ts.current) if ts.current else None, ts.context,
                                                  None if lin is None else TR.Lineage(lin.next_index, tuple(
                                                      TR.RemovedRevision(mmap[m.revision_id], m.index, 0) for m in lin.removed)))
            st = (reading.associations.get(sid) if reading is not None else None) or {}
            if st.get('state') == TR.STALE:
                hist.append({'song': sid, 'passages': list(st['stale']), 'state': 'stale', 'active': False})
        for ts in songs.values():
            for d in ts.digests():
                if reading is not None and d in reading.docs:
                    docs[d] = reading.docs[d]
        return songs, docs, rmap, hist

    def plan_restore(self, media_id: str, archive_id: str, *, entity_ids=None, conflict: str = 'copy') -> dict:
        """Read-only: validate the archive's structure and manifest (the full byte verification happens before any mutation
        at execution), classify conflicts against the CURRENT library, and report what a restore needs and delivers."""
        if conflict not in ('copy', 'skip'):
            raise ServiceError(SELECTION_INVALID, 'a conflict is restored as a copy or skipped')
        snap = self.store.snapshot()
        if snap.library is None or snap.state == 'unavailable':
            raise ServiceError(LIBRARY_UNAVAILABLE, 'the durable library is not available')
        target = self._claim(media_id, 'restore-plan')
        try:
            view = self._open(target, archive_id, full=False)
            d = self.media.descriptor(media_id)
            topo = d.topology_revision if d else ''
        finally:
            target.release()
        m = view.manifest
        have = {s.song_id for s in m.songs}
        sel = set(entity_ids) if entity_ids else have
        if not sel or not sel <= have or (entity_ids and len(set(entity_ids)) != len(entity_ids)):
            raise ServiceError(SELECTION_INVALID, 'a selected song is not in the archive')
        rows, used_assets, used_setlists, taken_assets = self._mapping(m, snap.library, sel, conflict, snap)
        reading, refusals = None, {}
        if m.timing is not None:
            target = self._claim(media_id, 'restore-plan')
            try:
                reading = R.read_timing(view, guard=lambda: self._guard(target))
            except ArchiveError as e:
                raise ServiceError(MEDIA_CHANGED if e.code in (A.MEDIA_CHANGED, A.TARGET_REMOVED) else ARCHIVE_INVALID, e.message) from e
            finally:
                target.release()
            refusals = self._timing_refusals(m, snap, reading)
            self._apply_timing_refusals(rows, refusals)
        adm = self._admit_rows(m, snap, rows, sel, used_setlists, taken_assets, reading)        # F05: the PROJECTED destination state, read-only
        self._apply_admission(rows, adm)
        todo = [r for r in rows if r['action'] != 'skip']
        digests = {x for r in todo for x in next(s for s in m.songs if s.song_id == r['song']).assets}
        present = {x for x in digests if x in snap.objects}
        setlist = None
        if m.scope == 'setlist' and sel == have and all(r['action'] != 'skip' for r in rows):
            setlist = {'label': m.library.setlists[0].label,
                       'action': 'copy' if m.setlist_id in used_setlists else 'restore'}
        need = sum(m.assets[x]['size'] for x in digests - present)
        unsupported = list(A.unknown_required(m))
        build_plan = self._build_plan(m, snap, rows, setlist)
        instruments = [i for i in (m.creative.get('instruments') or []) if isinstance(i, dict)] if isinstance(
            m.creative.get('instruments'), list) else []
        plan_id = self._restore_plan_id(snap, view.manifest_sha256, media_id, topo, sel, conflict, rows)
        build_plan['performance_recoverable'] = bool(build_plan['will_be_restored'] and adm['performance'] is None)
        if build_plan['will_be_restored'] and adm['performance'] is not None:
            build_plan['not_recoverable_because'] = adm['performance']['message']
        executable = bool(todo) and build_plan['preservable'] and adm['performance'] is None
        view_out = {'plan': plan_id, 'build': build_plan, 'kind': 'restore', 'archive': archive_id, 'profile': m.profile,
                    'format': view.format, 'songs': rows, 'setlist': setlist,
                    'admission': {'ok': not adm['songs'] and adm['performance'] is None,
                                  'refused': [{'song': k, 'reason': v['code'], 'constraint': v['constraint'], 'explanation': v['message']}
                                              for k, v in sorted(adm['songs'].items()) if k in sel],
                                  'performance': adm['performance'], 'independent_songs_restorable': [r['song'] for r in todo],
                                  'reduced_selection': bool(adm['songs'])},
                    'bytes_to_copy': need, 'bytes_already_present': sum(m.assets[x]['size'] for x in present),
                    'playback': {'supported_by_this_release': not unsupported, 'unsupported_required': unsupported},
                    'timing': None if m.timing is None else {
                        'enabled_here': snap.timing is not None, 'refused': [{'song': k, 'reason': v[0], 'explanation': v[1]}
                                                                           for k, v in sorted(refusals.items()) if k in sel],
                        'historical_associations': [{'song': k, 'passages': v['stale'], 'state': 'stale', 'active': False,
                                                     'explanation': 'This earlier cue association is preserved as historical knowledge but is no longer current.'}
                                                    for k, v in sorted(reading.associations.items()) if v['state'] == TR.STALE and k in sel]
                        if reading is not None else [], 'local_revision_numbering': self._renumbering(m, todo), 'enables_timing': False, 'approves_anything': False, 'creates_a_build': False},
                    'creative': {'cannot_regenerate': [i.get('id') for i in instruments if isinstance(i.get('id'), str)][:16],
                                 'note': 'Restored material is kept as retained approved audio; nothing is regenerated.'},
                    'executable': executable, 'activates': False, 'starts_audio': False,
                    'created': m.created, 'archive_clock': m.clock}
        view_out['presentation'] = PRES.restore_presentation(view_out)                  # PR 40 F08: the stable logical contract; nothing recomputed
        return view_out

    @staticmethod
    def _build_plan(m: A.Manifest, snap, rows, setlist) -> dict:
        """What happens to the published build an archive carries (F03). A build is re-created only with its whole setlist; its
        pinned gains, policy and capability metadata are stored with it, verbatim. Capability metadata that this release could
        not keep (no build to attach it to) makes the restore REFUSED before anything is changed, never silently dropped."""
        from ..domain import capabilities as CAP
        derived = set(CAP.required_for_library(m.library))
        if m.format in A.TIMING_FORMATS:
            # D-T4-2: only what the archive STATES or INHERITS is metadata that needs a build to be kept; adaptive_timing is DERIVED from the timing
            # records, which are restored as records, so it is reconstructed rather than carried
            # D-T5-5: what a Full archive carries PER SONG is retained on the songs themselves, so it no longer needs a published build
            per = (m.timing.provenance if m.timing is not None else None) or {}
            kept_names = set().union(*(set(n) for n, _ in per.values())) if per else set()
            kept_keys = set().union(*(set(r) for _, r in per.values())) if per else set()
            extra = sorted(set(m.stated) - derived - {'legacy_cue'} - kept_names)
            carries = bool(set(m.reserved) - kept_keys) or bool(extra)
        else:
            extra = sorted(set(m.required) - derived - {'legacy_cue'})
            carries = bool(m.reserved) or bool(extra)
        whole = setlist is not None and all(r['action'] != 'skip' for r in rows)
        will = m.build is not None and whole
        return {'in_archive': m.build is not None, 'will_be_restored': will,
                'identity': 'kept' if will and not any(b.build_id == m.build.build_id for b in snap.builds) else
                ('new' if will else None),
                'carries_unsupported_metadata': carries,
                'preservable': will or not carries,
                'not_preservable_because': None if will or not carries else
                'capability metadata can only be kept with its published build; restore the whole setlist',
                'activates': False}

    def check_restore(self, plan_id: str, media_id: str, archive_id: str, *, entity_ids=None, conflict='copy') -> dict:
        plan = self.plan_restore(media_id, archive_id, entity_ids=entity_ids, conflict=conflict)
        if plan['plan'] != plan_id:
            raise ServiceError(PLAN_STALE, 'the reviewed restore no longer matches the appliance or the medium')
        if not plan['executable']:
            raise ServiceError(SELECTION_INVALID, 'nothing would be restored')
        return plan

    def start_restore(self, plan_id: str, media_id: str, archive_id: str, *, entity_ids=None, conflict='copy') -> dict:
        self.check_restore(plan_id, media_id, archive_id, entity_ids=entity_ids, conflict=conflict)
        return self.launch_restore(plan_id, media_id, archive_id, entity_ids=entity_ids, conflict=conflict)

    def launch_restore(self, plan_id: str, media_id: str, archive_id: str, *, entity_ids=None, conflict='copy') -> dict:
        return self._start('restore', lambda job: self._run_restore(job, plan_id, media_id, archive_id, entity_ids, conflict))

    def _restore_inputs(self, m: A.Manifest, snap, rows, sel, used_setlists, taken_assets, reading, with_setlist: bool = True) -> SimpleNamespace:
        """THE construction of what a restoration retains, in this store's identities: the songs, the assets to retain, the setlist, the timing
        records and documents and the optional archived performance. Used by planning (to PROJECT it through the store's own validators) and by
        execution (to commit it), so the two can never describe different restorations (PR 39 F05). Pure: nothing is opened, read or written."""
        todo = [r for r in rows if r['action'] != 'skip']
        taken_assets = set(taken_assets)               # a projection must not consume identities the real run will take
        amap, restored = {}, []
        arc = m.library

        def new_asset_id(old):
            if old in amap:
                return amap[old]
            nid = old if old not in taken_assets else L.new_id()
            taken_assets.add(nid)
            amap[old] = nid
            return nid

        def remap_cue(c, suf):
            return Cue(c.cue_id + suf if suf else c.cue_id, c.label, c.termination,
                       tuple(Layer(l.layer_id + suf if suf else l.layer_id, amap[l.asset_id], l.bus, l.extent)
                             for l in c.layers))
        new_songs, order_map, suffix_of = [], {}, {}
        sources = []
        for r in todo:
            song = arc.song(r['song'])
            suf = ('.' + L.new_id()[:8]) if r['action'] == 'copy' else ''
            suffix_of[r['song']] = suf
            nid = (r['song'] if r['action'] == 'restore' else f'{r["song"][:100]}{suf}')
            needed = {l.asset_id for rv in song.revisions for c in rv.cues for l in c.layers} | \
                     {l.asset_id for c in (song.draft.cues if song.draft else ()) for l in c.layers}
            for a in sorted(needed):
                if a not in amap:
                    new_asset_id(a)
                    asset = next(x for x in arc.assets if x.asset_id == a)
                    sources.append((asset, amap[a]))
            revs = tuple(SongRevision(rv.revision_id, tuple(remap_cue(c, suf) for c in rv.cues)) for rv in song.revisions)
            dr = None if song.draft is None else Draft(song.draft.base_revision_id, tuple(remap_cue(c, suf) for c in song.draft.cues))
            new_songs.append(Song(nid, song.label, revs, dr))
            order_map[r['song']] = nid
            restored.append((r['song'], nid, len(revs)))
        setlist = None
        if with_setlist and m.scope == 'setlist' and sel == {s.song_id for s in m.songs} and len(todo) == len(rows):
            sl = arc.setlists[0]
            sid = sl.setlist_id if sl.setlist_id not in used_setlists else f'{sl.setlist_id[:100]}.{L.new_id()[:8]}'
            setlist = Setlist(sid, sl.label if sid == sl.setlist_id else f'{sl.label} (restored)',
                              tuple(order_map[x] for x in sl.songs))

        def edit(lib, new_assets):
            for s in new_songs:
                lib = replace(lib, songs=lib.songs + (s,))
            if setlist is not None:
                lib = lib.with_setlist(setlist)
            return lib
        t_songs, t_docs, rmap, hist = self._remap_timing(m, snap, todo, order_map, suffix_of, reading)
        spec, omitted = None, None
        if m.build is not None:
            if setlist is not None:
                spec = self._build_spec(m, snap, setlist, order_map, amap, rmap)
            else:
                omitted = 'partial_selection'                # the approved performance is deliberately NOT restored
        prov = {order_map[sid]: TR.SongProvenance(tuple(sorted(n)), MappingProxyType(dict(r)))
                for sid, (n, r) in ((m.timing.provenance if m.timing is not None else None) or {}).items() if sid in order_map and (n or r)}
        return SimpleNamespace(new_songs=new_songs, order_map=order_map, suffix_of=suffix_of, sources=sources, amap=amap, restored=restored,
                               setlist=setlist, edit=edit, t_songs=t_songs, t_docs=t_docs, rmap=rmap, hist=hist, spec=spec, omitted=omitted,
                               song_provenance=prov,
                               timing_restore={'songs': t_songs, 'docs': t_docs, 'provenance': prov} if (t_songs or prov) else None)

    def _project(self, m: A.Manifest, snap, rows, sel, used_setlists, taken_assets, reading, with_setlist: bool = True) -> SimpleNamespace:
        """The restoration `rows` describe, PROJECTED through the store's own admission validators (read-only). Raises `StoreError` exactly as the
        commit would."""
        inp = self._restore_inputs(m, snap, rows, sel, used_setlists, taken_assets, reading, with_setlist)
        assets = tuple((aid, a.label, a.digest.value, m.assets[a.digest.value]['size']) for a, aid in inp.sources)
        self.store.project_restore(assets=assets, edit=inp.edit, timing_restore=inp.timing_restore, restored_build=inp.spec)
        return inp

    _ADMISSION_WORDS = {
        E.TIMING_BOUND_EXCEEDED: 'Restoring this song\'s timing knowledge would exceed a confirmed limit of this appliance (how many songs may hold '
                                 'timing knowledge, or how much each may hold), so it cannot be restored here without freeing material first.',
        E.BACKUP_NOT_VIABLE: 'Restoring this song would leave it, or its published performance, too large to be backed up completely within the '
                             'confirmed limits, so it cannot be restored here.',
        E.STORAGE_REFUSED: 'There is not enough storage here to restore this song and keep the required reserve.',
        E.TIMING_REFUSED: 'This song\'s timing knowledge conflicts with knowledge this appliance already holds.',
        E.TIMING_INVALID: 'This song\'s timing knowledge cannot be held together with knowledge this appliance already holds.',
    }

    def _admit_rows(self, m: A.Manifest, snap, rows, sel, used_setlists, taken_assets, reading) -> dict:
        """Planning's admission of the PROJECTED destination state (F05), by the store's own validators (`Store.project_restore`). Songs are projected
        in the archive's order, each together with the songs already admitted; a song the destination would refuse is reported (never silently
        dropped: its row says so with the stable store reason and the binding constraint, and the plan the operator confirms contains it); the
        independent songs that remain admissible are kept. When every song is admissible the whole restoration, its setlist and its archived
        performance are projected last: a performance that cannot be admitted is reported as not recoverable and the restore is not offered as
        complete. Returns {'songs': {song: {code, constraint, message}}, 'performance': None | {...}}."""
        def reason(e):
            return {'code': e.code, 'constraint': e.detail.get('constraint') or e.detail.get('reasons') or e.detail.get('reason'),
                    'message': self._ADMISSION_WORDS.get(e.code, f'The destination would refuse this song ({e.code}).')}
        refused, performance, admitted = {}, None, []
        for r in rows:
            if r['action'] == 'skip':
                continue
            keep = set(admitted) | {r['song']}
            part = [x if x['action'] == 'skip' or x['song'] in keep else {**x, 'action': 'skip'} for x in rows]
            try:
                self._project(m, snap, part, sel, used_setlists, taken_assets, reading, with_setlist=False)   # the songs alone: the performance is judged below
                admitted.append(r['song'])
            except StoreError as e:
                refused[r['song']] = reason(e)
        if not refused and m.build is not None and all(r['action'] != 'skip' for r in rows):
            try:
                self._project(m, snap, rows, sel, used_setlists, taken_assets, reading)
            except StoreError as e:
                performance = reason(e)
        return {'songs': refused, 'performance': performance}

    @staticmethod
    def _apply_admission(rows, adm) -> None:
        for r in rows:
            if r['action'] != 'skip' and r['song'] in adm['songs']:
                x = adm['songs'][r['song']]
                r['action'], r['reason'], r['explanation'] = 'skip', x['code'], x['message']

    def _run_restore(self, job: Job, plan_id, media_id, archive_id, entity_ids, conflict) -> dict:
        target = self._claim(media_id, f'restore:{job.id}')
        streams = []
        try:
            snap = self.store.snapshot()
            if not self.idle():
                raise ServiceError(NOT_IDLE, 'the appliance is not safely idle')
            job.phase, job.total, job.done = 'validating', 1, 0
            try:
                view = self._open(target, archive_id, full=True, job=job)        # EVERYTHING is verified before any mutation
            except ArchiveError as e:
                if e.code == A.CANCELLED:
                    return {'ok': True, 'outcome': 'cancelled', 'note': 'Nothing was restored.'}
                raise ServiceError(ARCHIVE_INVALID, e.message) from e
            streams.append(view)                                 # the held archive directory is closed with the streams
            m = view.manifest
            sel = set(entity_ids) if entity_ids else {s.song_id for s in m.songs}
            rows, used_assets, used_setlists, taken_assets = self._mapping(m, snap.library, sel, conflict, snap)
            reading, refusals = None, {}
            if m.timing is not None:
                try:
                    reading = R.read_timing(view, guard=lambda: self._guard(target), cancel=job.cancelled)
                except ArchiveError as e:
                    if e.code == A.CANCELLED:
                        return {'ok': True, 'outcome': 'cancelled', 'note': 'Nothing was restored.'}
                    raise
                refusals = self._timing_refusals(m, snap, reading)
                self._apply_timing_refusals(rows, refusals)
            self._apply_admission(rows, self._admit_rows(m, snap, rows, sel, used_setlists, taken_assets, reading))
            d = self.media.descriptor(media_id)
            if self._restore_plan_id(snap, view.manifest_sha256, media_id, d.topology_revision if d else '', sel,
                                     conflict, rows) != plan_id:
                # the archive actually verified (by its own manifest digest) is not the one that was reviewed
                raise ServiceError(PLAN_STALE, 'the archive or the library changed since the restore was reviewed')
            todo = [r for r in rows if r['action'] != 'skip']
            whole = m.scope == 'setlist' and sel == {s.song_id for s in m.songs} and len(todo) == len(rows)
            bp = self._build_plan(m, snap, rows, True if whole else None)
            if not bp['preservable']:
                raise ServiceError(ARCHIVE_UNSUPPORTED, bp['not_preservable_because'], {'archive_code': 'METADATA_NOT_PRESERVABLE'})
            guard = lambda: self._guard(target)
            inp = self._restore_inputs(m, snap, rows, sel, used_setlists, taken_assets, reading)
            sources, amap, restored, setlist, new_songs = inp.sources, inp.amap, inp.restored, inp.setlist, inp.new_songs
            total = sum(m.assets[a.digest.value]['size'] for a, _ in sources)
            job.phase, job.total, job.done = 'restoring', total, 0
            asrc = []
            for asset, aid in sources:
                d = asset.digest.value
                st = view.asset_source(d, guard=guard, cancel=job.cancelled)
                streams.append(st)
                asrc.append(AssetSource(_Counting(st, job), m.assets[d]['size'], asset.label, aid, d))

            edit = inp.edit
            job.cancellable = False                              # the transactional commit is not interrupted
            t_songs, t_docs, rmap, hist, spec, omitted = inp.t_songs, inp.t_docs, inp.rmap, inp.hist, inp.spec, inp.omitted
            try:
                as_is = [r['song'] for r in todo if r['action'] == 'restore']
                self.store.commit_library(sources=asrc, edit=edit, expected_generation=snap.generation, category='created',
                                          restored_build=spec,
                                          timing_restore=inp.timing_restore,
                                          archive_identity={'export_id': m.export_id, 'songs': as_is} if as_is else None)
            except ArchiveError as e:
                if e.code == A.CANCELLED:
                    return {'ok': True, 'outcome': 'cancelled', 'note': 'Nothing was restored.'}
                raise ServiceError(MEDIA_CHANGED if e.code in (A.MEDIA_CHANGED, A.TARGET_REMOVED) else ARCHIVE_INVALID,
                                   e.message) from e
            except StoreError as e:
                raise ServiceError(*_store_code(e)) from e
            built = None if spec is None else spec['build_id']
            when, clock = self.clock()
            ev = 'recorded'
            try:
                self.store.record_restore(export_id=m.export_id, profile=m.profile, manifest_sha256=view.manifest_sha256,
                                          songs=restored, as_copy=any(r['action'] == 'copy' for r in todo),
                                          completed=when, clock=clock)
            except StoreError:
                ev = 'failed'
            unsupported = list(A.unknown_required(m))
            return {'ok': True, 'outcome': 'restored' if omitted is None else 'restored_without_build',
                    'build': built, 'build_code': None,
                    'build_omitted': omitted,
                    'build_note': None if omitted is None else
                    'Only part of the archive was restored: the approved performance (its pinned gains, order and capability '
                    'requirements) was NOT re-created. Restore the whole setlist to recover it.',
                    'restored': [{'archived': a, 'local': b} for a, b, _ in restored],
                    'copies': [r['song'] for r in todo if r['action'] == 'copy'],
                    'skipped': [r['song'] for r in rows if r['action'] == 'skip'],
                    'setlist': None if setlist is None else setlist.setlist_id,
                    'timing': None if m.timing is None else {
                        'restored_songs': sorted(t_songs), 'refused': [{'song': k, 'reason': v[0], 'explanation': v[1]}
                                                                       for k, v in sorted(refusals.items()) if k in sel],
                        'revision_identities_reassigned': sum(1 for (sid, old), new in rmap.items() if old != new),
                        'historical_associations': hist, 'enabled_timing': False, 'approved': False, 'promoted': False, 'activated': False,
                        'missing_capabilities': [c for c in unsupported if c == CAP.ADAPTIVE_TIMING]},
                    'playback_ready': False if unsupported else 'not_activated',
                    'playback': {'unsupported_required': unsupported},
                    'reserved_capabilities': sorted(m.reserved),
                    'reserved_note': 'Reserved capability metadata is stored with the restored build and kept in later '
                                     'backups; this release does not interpret it.' if m.reserved and built else None,
                    'evidence': ev, 'activated': False, 'armed': False, 'starts_audio': False,
                    'regenerated': False}
        except ArchiveError as e:
            raise ServiceError(MEDIA_CHANGED if e.code in (A.MEDIA_CHANGED, A.TARGET_REMOVED) else ARCHIVE_INVALID,
                               e.message) from e
        finally:
            for s in streams:
                s.close()
            target.release()

    def _build_spec(self, m: A.Manifest, snap, setlist, order_map, amap, rmap=None) -> dict:
        """The archived published build, expressed in the identities this restoration gives its songs and assets, for the SAME
        transaction that restores the library (R04): there is no state in which the songs exist and the performance does not."""
        b = m.build
        taken = {x.build_id for x in snap.builds}
        # T5 F02/F07: a published performance is immutable. Format 2 restores it from ITS OWN archived semantics (required, stated and reserved
        # metadata) and from nothing else: never from the archive aggregate (which also accounts for working material, for restoring timing
        # knowledge and for the provenance of other builds that include its songs). That song-level provenance is retained on the SONGS
        # (D-T5-5), where it applies to later publications without ever becoming a requirement of this historical performance. A format 1 archive
        # records only its aggregate, which is what V4.3 has always restored onto its build.
        if m.format in A.TIMING_FORMATS and b.required is not None:
            own_required, own_stated, own_reserved = tuple(sorted(b.required)), tuple(sorted(b.stated)), dict(b.reserved or {})
        else:
            own_required, own_stated, own_reserved = m.required, tuple(m.stated), dict(m.reserved)
        pins = ()
        if m.timing is not None and m.timing.pins:
            # the build's own pins, in this store's identities: the revision keeps its approved meaning and receives the logical identity the
            # restoration gave it. Pins are NEVER derived from a coverage scope or from a collection of songs.
            pins = tuple(SS.PinnedRevision(order_map[p.song_id], rmap[(p.song_id, p.revision_id)], p.revision_digest, p.profile_digest)
                         for p in RC.declared_pins(m.timing.pins))
        return {'setlist_id': setlist.setlist_id, 'build_id': b.build_id if b.build_id not in taken else L.new_id(),
                'entries': [(order_map[sid], rid) for sid, rid in b.entries],
                'gains': {amap[a]: dict(g) for a, g in m.gains.items()}, 'policy': b.policy,
                'required': own_required, 'reserved': own_reserved, 'pins': pins, 'stated': own_stated,
                'exact': m.format in A.TIMING_FORMATS and b.required is not None}

    @staticmethod
    def _restore_plan_id(snap, manifest_sha, media_id, topo, sel, conflict, rows) -> str:
        """What the operator confirmed: the store revision, the EXACT archive (by its verified manifest digest), the medium
        and layout, the selection and what each song will do."""
        body = {'kind': 'restore', 'rev': snap.revision, 'archive': manifest_sha, 'media': [media_id, topo],
                'sel': sorted(sel), 'conflict': conflict, 'rows': [[r['song'], r['action']] for r in rows]}
        return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(',', ':')).encode()).hexdigest()[:32]

    # -- explicit archival ----------------------------------------------------------------------------------------------------------
    def archive(self, entity_ids, review_id: str) -> dict:
        """Execute an explicitly authorised, already revalidated archival (the core owns the confirmations). The store
        re-checks protection independently; physical reclamation follows the committed metadata. Synchronous: the controller
        never calls this under its lock; it uses `start_archive`."""
        if self.busy():
            raise ServiceError(TRANSACTION_ACTIVE, 'another storage transaction is running')
        return self._do_archive(entity_ids, review_id)

    def start_archive(self, entity_ids, review_id: str) -> dict:
        """R07: admission only. The bounded storage job owns the (possibly slow) metadata commit and physical reclamation; the
        caller (the controller, under its lock) returns at once and reads the outcome with `inspect.transaction`. The plan
        and protection are revalidated again at the mutation boundary inside the job, and the store checks independently."""
        ids = list(entity_ids)
        return self._start('archive', lambda job: self._run_archive(job, ids, review_id))

    def _run_archive(self, job: Job, ids, review_id: str) -> dict:
        job.phase = 'archiving'
        job.cancellable = False
        try:
            out = self._do_archive(ids, review_id)
        except ServiceError as e:
            return {'ok': False, 'outcome': 'refused', 'code': e.code, 'note': e.message, 'starts_audio': False,
                    'deleted_anything': False}
        return {'ok': True, 'outcome': 'archived', **out}

    def _do_archive(self, entity_ids, review_id: str) -> dict:
        snap = self.store.snapshot()
        inv = V.inventory_from_snapshot(snap)
        if inv is None:
            raise ServiceError(RECOVERY_REQUIRED, 'the retention graph is not understood')
        why = RV.revalidate(inv, RV.ARCHIVE, list(entity_ids), review_id, acknowledged=True)
        if why:
            raise ServiceError(why)
        covered = {}
        for i in entity_ids:
            c, e = I.coverage(inv, inv.song(i)), inv.song(i)
            covered[i] = c['editing_receipt'] if e.has_timing else c['receipt']      # a song with timing knowledge: the ONE Full receipt that covers all of it (D-T6-2)
        when, clock = self.clock()
        try:
            out = self.store.archive_songs(list(entity_ids), idle=self.idle, expected_generation=snap.generation,
                                           covered_by={k: v for k, v in covered.items() if v}, completed=when, clock=clock)
        except StoreError as e:
            raise ServiceError(*_store_code(e)) from e
        out['starts_audio'] = False
        out['note'] = ('Bytes are reported as freed only after they were removed.'
                       if out['physical'] == 'complete' else
                       'The material is archived. Some local bytes could not be removed yet and stay accounted; they are '
                       'retried automatically.')
        return out

    # -- reviewed reclamation of working timing data (V4T-T6; PR 40 F02, F04) ---------------------------------------------------------
    def start_timing_removal(self, entity_ids, review_id: str) -> dict:
        """Admission only (quick, in memory). The storage job owns every slow step: the existing `Store.discard` / `Store.reset` and their physical
        collection run OUTSIDE the controller's arbitration lock and are read with `inspect.transaction`, exactly like archival."""
        ids = list(entity_ids)
        snap = self.store.snapshot()
        inv = V.inventory_from_snapshot(snap)
        if inv is None:
            raise ServiceError(RECOVERY_REQUIRED, 'the retention graph is not understood')
        why = RV.revalidate(inv, RV.REMOVE, ids, review_id, acknowledged=True)
        if why:
            raise ServiceError(why)
        return self._start('timing_removal', lambda job: self._run_timing_removal(job, ids, review_id, snap.generation))

    def _facts(self, plan) -> dict:
        """What each reviewed item rested on that must still hold at every step (the store revision is NOT among them: a multi-item removal is
        a recoverable SEQUENCE of single transactions, so the revision advances by design)."""
        return {i.entity_id: (i.eligible, bool(i.detail['covered_by_verified_backup']), i.detail['pinned_revisions_untouched'])
                for i in plan.items}

    @staticmethod
    def _freeze(inv, snap, steps, plan=None) -> dict:
        """PR 40 F09: the IMMUTABLE reviewed selection. Everything a step is allowed to remove is fixed here, from the snapshot the operator's review
        was derived from: the exact records and documents (a reset's whole membership, never regenerated later), and the working association a
        reset clears. A later snapshot may only VALIDATE this; it never redefines it."""
        out = {}
        for h, sid, kind, ref in steps:
            ws = inv.working_song(sid)
            ts = snap.timing.song(sid)
            if kind == 'reset':
                recs = ws.items
                members = frozenset((r.kind, r.ref, r.digest) for r in recs)
                digests = tuple(sorted({d[7:] for r in recs for d in (r.digests or (r.digest,))}))
                assoc = (ts.current, repr(sorted((str(k), repr(v)) for k, v in ts.working.items())))
            else:
                r = next(i for i in ws.items + ws.revisions if i.handle == h)
                members, assoc = frozenset({(r.kind, r.ref, r.digest)}), None
                digests = tuple(sorted({d[7:] for d in (r.digests or (r.digest,))}))
            item = next((i for i in (plan.items if plan is not None else ()) if i.entity_id == h), None)
            out[h] = {'song': sid, 'kind': kind, 'ref': ref, 'members': members, 'digests': digests, 'assoc': assoc,
                      'covered_by': getattr(item, 'covered_by', None)}            # the receipt the operator's review rested on (F10)
        return out

    @staticmethod
    def _still_reviewed(frozen: dict, h: str, inv, snap, removed_by_prefix: dict) -> bool:
        """The step's own originally reviewed records are still exactly the retained ones (less what THIS operation already removed). Anything
        added, replaced, removed or re-associated since the review makes the step stale: it is refused entire, never narrowed or expanded."""
        f = frozen[h]
        sid = f['song']
        if inv is None:
            return False
        ws = inv.working_song(sid)
        if ws is None:
            return False
        gone = removed_by_prefix.get(sid, frozenset())
        if f['kind'] == 'reset':
            live = frozenset((r.kind, r.ref, r.digest) for r in ws.items)
            if live != f['members'] - gone:
                return False
            if not gone:
                ts = snap.timing.song(sid)
                if (ts.current, repr(sorted((str(k), repr(v)) for k, v in ts.working.items()))) != f['assoc']:
                    return False
            return True
        live = frozenset((r.kind, r.ref, r.digest) for r in ws.items + ws.revisions)
        return f['members'] <= live

    def _run_timing_removal(self, job: Job, ids, review_id: str, generation: int) -> dict:
        job.phase, job.cancellable = 'reclaiming', False
        snap = self.store.snapshot()
        inv = V.inventory_from_snapshot(snap)
        plan = RV.plan(inv, RV.REMOVE, ids) if inv is not None else None
        if plan is None or plan.review_id != review_id or snap.generation != generation:
            return self._removal_result([], ids, plan, 0, 0, 0, 0, 0, 'refused', REVIEW_STALE_CODE, 0, False)
        reviewed = self._facts(plan)
        steps = TRV.selected_records(inv, ids)
        frozen = self._freeze(inv, snap, steps, plan)
        removed_by_prefix: dict = {}
        done, gen = [], generation
        stopped = None
        # F16: ONE operation-wide physical accounting. The baseline is taken once, before the first mutation, over the unique documents of the whole
        # reviewed selection; intermediate per-step observations are never summed into a claim (a document awaiting cleanup after step 1 may be gone after
        # step 2). The final state is classified once, below, from the filesystem and the roots as they are when the operation ends.
        def look(d):                                                    # F18: present / absent / unknown, never `exists`; and never able to raise past a commit
            try:
                return fsio.inspect_file(self.store.objects.path(d), self.store.objects.dir)
            except Exception:
                return fsio.UNKNOWN, 0, 'INSPECTION_ERROR'
        baseline = {d: look(d) for h, *_ in steps for d in frozen[h]['digests']}
        freed_b = freed_o = failures = 0
        last_rep, rep_lost = None, False
        for n, (h, sid, kind, ref) in enumerate(steps):
            if n:                       # between steps: the SAME facts, recomputed from the live snapshot; a loss stops the sequence honestly
                snap = self.store.snapshot()
                inv = V.inventory_from_snapshot(snap)
                rest = [x[0] for x in steps[n:]]
                if snap.generation != gen:                 # F09: only the generation THIS operation produced is acceptable; never adopt another
                    stopped = REVIEW_STALE_CODE
                    break
                if any(not self._still_reviewed(frozen, x, inv, snap, removed_by_prefix) for x in rest):
                    stopped = REVIEW_STALE_CODE
                    break
                now = RV.plan(inv, RV.REMOVE, rest) if inv is not None else None
                if now is None or not now.executable or any(
                        self._facts(now).get(x) is None or self._facts(now)[x][:1] != reviewed[x][:1]
                        or (reviewed[x][1] and not self._facts(now)[x][1]) or self._facts(now)[x][2] != reviewed[x][2] for x in rest):
                    stopped = REVIEW_STALE_CODE
                    break
            digests = list(frozen[h]['digests'])                # the REVIEWED documents, never the live membership
            out: dict = {}
            try:
                if kind == 'reset':
                    cat = self.store.reset(sid, reviewed=sorted(digests), mode='management', authorised=True, idle=self.idle,
                                           expected_generation=gen, outcome=out)
                elif kind == 'revision':
                    cat = self.store.remove_revision(sid, ref, reviewed=digests, covered_by=frozen[h]['covered_by'], mode='management', authorised=True, idle=self.idle,
                                                     expected_generation=gen, outcome=out)
                elif kind == 'observation':
                    cat = self.store.discard(sid, observation=ref, mode='management', authorised=True, idle=self.idle,
                                             expected_generation=gen, outcome=out)
                else:
                    cat = self.store.discard(sid, candidate_id=ref, mode='management', authorised=True, idle=self.idle,
                                             expected_generation=gen, outcome=out)
            except StoreError as e:
                why = (getattr(e, 'detail', None) or {}).get('reason') if isinstance(getattr(e, 'detail', None), dict) else None
                stopped = {E.TIMING_STALE: REVIEW_STALE_CODE, E.REVISION_CONFLICT: REVIEW_STALE_CODE, E.TIMING_UNKNOWN: REVIEW_STALE_CODE,
                           E.NOT_IDLE: NOT_IDLE}.get(e.code, e.code)
                if why in ('FULL_BACKUP_REQUIRED', 'TIMING_KNOWLEDGE_NOT_UNDERSTOOD', 'TIMING_KNOWLEDGE_NOT_FAITHFULLY_RECOVERABLE'):
                    stopped = why                       # F10: the store's own protection, stated exactly
                break
            gen = cat.generation
            done.append(h)
            removed_by_prefix[sid] = removed_by_prefix.get(sid, frozenset()) | frozen[h]['members']
            rep = last_rep = out.get('report')
            if rep is not None:
                freed_b += rep.bytes_freed
                freed_o += rep.objects_removed
                failures += bool(rep.cleanup_refused or rep.collection_refused)    # a failure that OCCURRED; whether it is still unresolved is decided below
            else:
                failures += 1
                rep_lost = True
            try:                                              # post-commit: an inspection problem can never undo what the metadata commit established
                now_roots = self.store.snapshot().roots
                if any(look(d)[0] != fsio.ABSENT and d not in now_roots for d in digests):
                    failures += 1                             # a selected document was still awaiting cleanup (or unverifiable) right after this step
            except Exception:
                failures += 1
        # ---- final reconciliation (read-only; never another mutation, never a redefined selection; never able to raise past the committed result)
        committed = {d for h in done for d in frozen[h]['digests']}          # unique digests of the committed prefix only
        sel_bytes = sel_docs = retained = pending = unverified = unsized = 0
        try:
            after_roots = self.store.snapshot().roots
        except Exception:
            after_roots = None
        for d in sorted(committed):
            b = baseline.get(d) or (fsio.UNKNOWN, 0, 'NO_BASELINE')
            if b[0] == fsio.ABSENT:
                continue                                  # confirmed absent before the operation: never counted as reclaimed, retained or pending
            f = look(d)
            if f[0] == fsio.ABSENT:
                if b[0] == fsio.PRESENT:
                    sel_bytes += b[1]
                    sel_docs += 1
                else:
                    unsized += 1                          # now confirmed absent, but its size before is unknown: never an invented number
            elif f[0] == fsio.PRESENT and after_roots is not None and d in after_roots:
                retained += 1                             # still named by another root (a shared document, or one the uncommitted remainder keeps)
            elif f[0] == fsio.PRESENT and after_roots is not None:
                pending += 1                              # unreferenced but still on disk: an unresolved cleanup obligation of THIS selection
            else:
                unverified += 1                           # unknown or unexpected state (or unknown roots): neither removed nor known to be pending
        uncertain = bool(unverified or unsized)
        unrelated_b = None if uncertain else max(0, freed_b - sel_bytes)      # bytes that may belong to an unverified selected document are never relabelled
        unrelated_o = None if uncertain else max(0, freed_o - sel_docs)
        diag = {'cleanup_failures_during_execution': failures,
                'unrelated_cleanup_outstanding': bool(last_rep is not None and (last_rep.cleanup_refused or last_rep.collection_refused) and not pending and not unverified),
                'recovery_report_missing': rep_lost,
                'attribution': 'uncertain' if uncertain else 'exact',
                'documents_unverified': unverified, 'documents_removed_size_unknown': unsized}
        est = plan.freed_bytes
        outcome = 'removed' if not stopped and len(done) == len(steps) else ('partly_removed' if done else 'refused')
        res = self._removal_result(done, [h for h in ids if h not in done], plan, est, sel_bytes, sel_docs, retained, pending,
                                   outcome, stopped, unrelated_b, bool(pending), unrelated_o, diag, unverified)
        res['approved_revisions_removed'] = sum(1 for (h, _s, k, _r) in steps if k == 'revision' and h in done)
        return res

    @staticmethod
    def _removal_result(done, not_done, plan, est, got_bytes, docs, retained, pending, outcome, stopped, unrelated_b, cleanup_problem,
                        unrelated_o=0, diagnostics=None, unverified=0) -> dict:
        committed = bool(done)
        full = outcome == 'removed'
        return {'ok': full, 'outcome': outcome, 'starts_audio': False,
                'metadata': ('committed' if full else 'partly_committed') if committed else 'unchanged',
                'removed': list(done), 'not_removed': list(not_done), 'stopped_because': stopped,
                'selection': {'estimated_bytes': est, 'reclaimed_bytes': got_bytes, 'documents_removed': docs,
                              'documents_retained_shared': retained, 'documents_awaiting_cleanup': pending, 'documents_unverified': unverified,
                              'basis': 'allocated filesystem bytes of the selected documents that were physically removed'},
                'physical': ('unchanged' if not committed else 'pending' if (pending or cleanup_problem) else 'unverified' if unverified else 'complete'),
                'cleanup': {'failed': bool(cleanup_problem or unverified),
                            'reason': 'CLEANUP_FAILED' if cleanup_problem else ('PHYSICAL_STATE_UNVERIFIED' if unverified else None)},
                'unrelated_maintenance': {'bytes': unrelated_b, 'objects': unrelated_o,
                                          'note': 'abandoned or unrooted material the general recovery also removed; not part of this selection'},
                'diagnostics': diagnostics or {},       # F16: what happened DURING execution; never the current state (that is `physical` and `cleanup`)
                'approved_revisions_removed': 0, 'performances_changed': 0}

    # -- media preparation ---------------------------------------------------------------------------------------------------------------
    CONTROLLER_SESSION = ('controller', 0)

    def stage_prepare(self, media_id: str, *, authorised) -> str:
        """SLOW: the media manager's own two stages for exactly the device instance the operator confirmed. `authorised` is the
        server-owned confirmation context (media identity, kernel disk sequence, device number, capacity, topology revision).
        A fresh discovery only VALIDATES it; a different instance behind the same media id is refused before anything is staged."""
        if self.media is None:
            raise ServiceError(MEDIA_UNAVAILABLE, 'no removable media support is attached')
        if not isinstance(authorised, dict) or not authorised.get('topology') or authorised.get('diskseq') is None:
            raise ServiceError(MEDIA_CHANGED, 'no confirmed device instance')
        d = self.media.descriptor(media_id)
        if d is None:
            raise ServiceError(MEDIA_UNAVAILABLE, 'the device is not present')
        raw = d.raw
        if (d.media_id != authorised.get('media') or raw.diskseq != authorised.get('diskseq') or raw.devt != authorised.get('devt')
                or d.capacity_bytes != authorised.get('capacity') or d.topology_revision != authorised.get('topology')):
            raise ServiceError(MEDIA_CHANGED, 'the device is not the instance that was confirmed')
        sess, epoch = self.CONTROLLER_SESSION
        try:
            b = self.media.begin(media_id, sess, epoch, expected_revision=authorised['topology'], idle=bool(self.idle()))
            return self.media.confirm(b['token'], sess, epoch, idle=bool(self.idle()))['token']
        except MediaRefused as e:
            raise ServiceError(_media_code(e), 'the device cannot be prepared', {'reasons': list(e.reasons)}) from e

    def launch_prepare(self, token: str) -> dict:
        sess, epoch = self.CONTROLLER_SESSION

        def run(job):
            job.cancellable = False                           # a destructive step is never interrupted
            job.phase = 'preparing'
            try:
                res = self.media.execute(token, sess, epoch, idle=bool(self.idle()))
            except MediaRefused as e:
                raise ServiceError(_media_code(e), 'preparation was refused before anything was changed',
                                   {'mutated': False}) from e
            res = dict(res)
            res['ok'] = bool(res.get('ready'))
            res['outcome'] = res.get('state')
            return res
        return self._start('prepare', run)

    def release_media(self, media_id: str) -> dict:
        """The release lifecycle, one honest step at a time (R06): claim the confirmed medium, synchronise exactly that volume
        (`syncfs`), close the claim, then, only if the deployment HAS a release capability, ask for the unmount. `safe` is true
        only when the confirmed filesystem is no longer mounted. Cue Core never gains mount privileges to do this."""
        if self.media is None:
            raise ServiceError(MEDIA_UNAVAILABLE, 'no removable media support is attached')
        if self.busy():
            raise ServiceError(TRANSACTION_ACTIVE, 'another storage transaction is running')
        synced, target = False, None
        try:
            target = self.media.resolve_target(media_id, 'release')
        except MediaRefused:
            target = None                       # absent, unmounted or in use: the status below says exactly that
        if target is not None:
            try:
                synced = target.sync()          # syncfs on the confirmed, anchored volume; only the kernel's answer counts
            finally:
                target.release(synced=True)     # records a confirmed sync, or the failure, against the ORIGINAL identity
            if synced:
                out = self.media.unmount(media_id)
                return {**out, 'media': media_id, 'synchronised': True, 'release_available': self.media.can_release()}
        return {**self.media.safe_removal_status(media_id), 'media': media_id, 'synchronised': synced,
                'release_available': self.media.can_release()}


class _Counting:
    """Reads an archive stream for the store and counts bytes for honest progress."""

    def __init__(self, stream, job):
        self._s, self._j = stream, job

    def read(self, n=-1):
        b = self._s.read(n)
        self._j.done += len(b)
        return b


def _store_code(e: StoreError) -> tuple:
    c = e.code
    if c == E.REVISION_CONFLICT:
        return (PLAN_STALE, 'the library changed since it was reviewed', {})
    if c in (E.STORAGE_REFUSED, E.STORAGE_FULL):
        return (ADMISSION_REFUSED, 'storage admission refused the operation', {'reasons': e.detail.get('reasons', [])})
    if c == E.NOT_IDLE:
        return (NOT_IDLE, 'the appliance is not safely idle', {})
    if c == E.TIMING_BACKUP_UNSUPPORTED:
        return (SELECTION_INVALID, e.message, {'reason': c, 'songs': e.detail.get('songs', [])})
    if c == E.ARCHIVED_IDENTITY_REFUSED:       # F15: the evidence changed between the review and the commit; a new plan offers the copy
        return (PLAN_STALE, 'the archival history changed or cannot be read; review the restore again', {'reasons': e.detail.get('reasons', [])})
    if c == E.ARCHIVAL_REFUSED:
        return (ASSET_REFERENCED, 'a retention root keeps this material', {'reasons': e.detail.get('reasons', [])})
    if c in (E.COMMIT_UNCERTAIN, E.STORE_UNRECONCILED, E.STORE_UNAVAILABLE, E.INTEGRITY_FAILED):
        return (RECOVERY_REQUIRED, 'the store needs recovery before this can continue', {'store_code': c})
    if c in (E.DIGEST_MISMATCH,):
        return (ARCHIVE_INVALID, 'the archive content does not match its identity', {})
    if c == E.INVALID_LIBRARY:
        return (ARCHIVE_INVALID, 'the archived structure is not valid for this library', {})
    return (ADMISSION_REFUSED, e.message, {'store_code': c})
