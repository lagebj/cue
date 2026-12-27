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
import threading
import time
from dataclasses import replace
from typing import Callable

from ..archive import reader as R
from ..archive import schema as A
from ..archive import writer as W
from ..archive.schema import ArchiveError
from ..domain.model import Cue, Draft, Layer, Library, Setlist, Song, SongRevision
from ..media import model as MM
from ..media import naming
from ..media.prepare import MediaRefused
from ..storage import inventory as I
from ..storage import review as RV
from ..store import errors as E
from ..store import evidence as EV
from ..store import fsio
from ..store import layout as L
from ..store import view as V
from ..store.errors import StoreError
from ..store.store import AssetSource

# Stable refusal codes of this service. They are the controller's reason codes (cue/controller/codes.py).
SELECTION_INVALID = 'SELECTION_INVALID'
LIBRARY_UNAVAILABLE = 'CAPABILITY_UNAVAILABLE'
MEDIA_UNAVAILABLE, MEDIA_NOT_ELIGIBLE, MEDIA_NOT_PREPARED, MEDIA_BUSY, MEDIA_CHANGED = (
    'MEDIA_UNAVAILABLE', 'MEDIA_NOT_ELIGIBLE', 'MEDIA_NOT_PREPARED', 'MEDIA_BUSY', 'MEDIA_CHANGED')
TARGET_INSUFFICIENT, ARCHIVE_UNAVAILABLE, ARCHIVE_INVALID, ARCHIVE_UNSUPPORTED = (
    'TARGET_INSUFFICIENT', 'ARCHIVE_UNAVAILABLE', 'ARCHIVE_INVALID', 'ARCHIVE_UNSUPPORTED_FORMAT')
TRANSACTION_ACTIVE, PLAN_STALE, RECOVERY_REQUIRED, PRIVILEGE_UNAVAILABLE = (
    'TRANSACTION_ACTIVE', 'PLAN_STALE', 'STORAGE_RECOVERY_REQUIRED', 'PRIVILEGE_UNAVAILABLE')
ADMISSION_REFUSED, NOT_IDLE, REVISION_CONFLICT, ASSET_REFERENCED = (
    'STORAGE_ADMISSION_REFUSED', 'NOT_IDLE', 'REVISION_CONFLICT', 'ASSET_REFERENCED')

MAX_PLANS = 8
MAX_SONGS_PER_EXPORT = 64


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
                 clock: Callable = default_clock, chunk_size: int = A.CHUNK_MAX, fault=fsio.no_fault,
                 synchronous: bool = False, version: str = '1'):
        self.store, self.shared, self.media = store, shared, media
        self.idle, self.clock, self.chunk_size, self.fault = idle, clock, chunk_size, fault
        self.synchronous, self.version = synchronous, version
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
    def media_view(self) -> dict:
        if self.media is None:
            return {'available': False, 'media': []}
        views = self.media.public_views()
        for v in views:
            if v.get('media_id'):
                v['safe_removal'] = self.media.safe_removal_status(v['media_id'])
        return {'available': True, 'media': views[:16], 'truncated': len(views) > 16}

    def backup_status(self) -> dict:
        from . import status
        return status.backup_status(self.store.snapshot())

    # -- backup planning ----------------------------------------------------------------------------------------------------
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

    def build_source(self, snap, profile, scope, ids, setlist_id, sizes=None, opener=None) -> W.ExportSource:
        """The exact immutable selection under `profile`: a self-contained library of the exported revisions (and for `full`
        every published revision and the draft), exactly the closure's assets, and for a setlist export that setlist."""
        lib = snap.library
        songs = []
        for i in ids:
            s = lib.song(i)
            songs.append(s if profile == 'full' else replace(s, revisions=(s.revisions[-1],), draft=None))
        need = {l.asset_id for s in songs for r in s.revisions for c in r.cues for l in c.layers}
        need |= {l.asset_id for s in songs if s.draft for c in s.draft.cues for l in c.layers}
        sub = Library(tuple(a for a in lib.assets if a.asset_id in need), tuple(songs),
                      (lib.setlist(setlist_id),) if scope == 'setlist' else ())
        out = tuple(A.SongOut(s.song_id, s.label or s.song_id, s.revisions[-1].revision_id, len(lib.song(s.song_id).revisions),
                              A.song_closure(sub, s.song_id, profile)) for s in songs)
        closure = {d for so in out for d in so.assets}
        if sizes is None:
            sizes = {d: snap.objects[d].size for d in closure if d in snap.objects}
        return W.ExportSource(profile, scope, setlist_id if scope == 'setlist' else None, sub, out, sizes,
                              opener or self._store_opener, {}, {}, {}, A.required_capabilities(sub), self.version)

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

    def plan_backup(self, profile: str, media_id: str, *, entity_ids=None, setlist_id=None) -> dict:
        """Read-only. Everything a confirmation rests on is in the plan id."""
        snap = self.store.snapshot()
        lib, scope, ids = self._selection(snap, profile, entity_ids, setlist_id)
        d = self._target_facts(media_id)
        src = self.build_source(snap, profile, scope, ids, setlist_id)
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
        free = self._free(d)
        size = W.effective_chunk_size(type('T', (), {'max_file_bytes': d.max_file_bytes})(), self.chunk_size)
        est = W.estimate(src, size)
        fits = free is not None and est['required_bytes'] <= free
        if not fits:
            refusals.append(TARGET_INSUFFICIENT)
        editable = []
        if profile == 'performance':
            editable = [s.song_id for s in lib.songs if s.song_id in ids and (s.draft is not None)]
        body = {'kind': 'backup', 'rev': snap.revision, 'profile': profile, 'scope': scope, 'setlist': setlist_id,
                'songs': [[s.song_id, s.revision_id, s.revision_index] for s in src.songs],
                'closure': list(src.closure()), 'media': [d.media_id, d.topology_revision]}
        plan_id = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(',', ':')).encode()).hexdigest()[:32]
        view = {'plan': plan_id, 'kind': 'backup', 'profile': profile, 'scope': scope,
                'songs': [{'id': s.song_id, 'label': s.label, 'revision': s.revision_index} for s in src.songs],
                'asset_count': len(src.closure()), 'payload_bytes': est['payload_bytes'],
                'required_bytes': est['required_bytes'], 'target': {'media': d.public_view(self.media.state_of(d.media_id, d)),
                                                                    'free_bytes': free, 'fits': fits},
                'executable': not refusals, 'refusals': refusals,
                'preserves': 'playback and editable material' if profile == 'full' else 'playback only',
                'not_covered': {'editable_songs': editable} if editable else {},
                'recommended': profile == 'full', 'starts_audio': False, 'deletes_anything': False}
        self._plans[plan_id] = view
        while len(self._plans) > MAX_PLANS:
            self._plans.pop(next(iter(self._plans)))
        return view

    # -- backup execution ------------------------------------------------------------------------------------------------------
    def check_backup(self, plan_id: str, profile: str, media_id: str, *, entity_ids=None, setlist_id=None) -> dict:
        """The SLOW half of starting a backup (reads the medium's facts): refuses unless the reviewed plan is current."""
        plan = self.plan_backup(profile, media_id, entity_ids=entity_ids, setlist_id=setlist_id)
        if plan['plan'] != plan_id:
            raise ServiceError(PLAN_STALE, 'the reviewed selection no longer matches the appliance')
        if not plan['executable']:
            raise ServiceError(plan['refusals'][0], 'the backup cannot be executed', {'refusals': plan['refusals']})
        return plan

    def start_backup(self, plan_id: str, profile: str, media_id: str, *, entity_ids=None, setlist_id=None) -> dict:
        self.check_backup(plan_id, profile, media_id, entity_ids=entity_ids, setlist_id=setlist_id)
        return self.launch_backup(plan_id, profile, media_id, entity_ids=entity_ids, setlist_id=setlist_id)

    def launch_backup(self, plan_id: str, profile: str, media_id: str, *, entity_ids=None, setlist_id=None) -> dict:
        """The QUICK half: start the job (the worker re-derives the plan before its first write)."""
        return self._start('backup', lambda job: self._run_backup(job, plan_id, profile, media_id, entity_ids, setlist_id))

    def _run_backup(self, job: Job, plan_id, profile, media_id, entity_ids, setlist_id) -> dict:
        owner = f'backup:{job.id}'
        try:
            target = self.media.resolve_target(media_id, owner)
        except MediaRefused as e:
            raise ServiceError(_media_code(e), 'the medium cannot be used') from e
        synced, attempt = False, None
        try:
            plan = self.plan_backup(profile, media_id, entity_ids=entity_ids, setlist_id=setlist_id)
            if plan['plan'] != plan_id:
                raise ServiceError(PLAN_STALE, 'the selection changed before the export began')
            if not self.idle():
                raise ServiceError(NOT_IDLE, 'the appliance is not safely idle')
            snap = self.store.snapshot()
            lib, scope, ids = self._selection(snap, profile, entity_ids, setlist_id)
            src = self.build_source(snap, profile, scope, ids, setlist_id)
            when, clock = self.clock()
            export_id = L.new_id()
            try:
                attempt = self.store.begin_attempt(
                    profile=profile, scope=scope, setlist_id=setlist_id,
                    songs=[(s.song_id, s.revision_index, s.revision_id) for s in src.songs], closure=src.closure(),
                    export_id=export_id, media_id=target.media_id, media_label=target.label, clock=clock)
            except StoreError as e:
                raise ServiceError(*_store_code(e)) from e
            try:
                name = naming.archive_name(date=when[:10] if when else None,
                                           revision=max(s.revision_index for s in src.songs),
                                           exists=lambda n: fsio.kind(os.path.join(target.root, n)) is not None)
            except naming.NameExhausted as e:
                raise ArchiveError(A.NAME_EXISTS, 'no unused archive name could be produced') from e
            job.cancellable = True
            res = W.export(src, target, name, export_id=export_id, created=when, clock=clock, chunk_size=self.chunk_size,
                           fault=self.fault, cancel=job.cancelled, progress=job.progress)
            job.cancellable = False
            job.phase = 'recording'
            synced = True
            out = {'ok': True, 'outcome': 'verified', 'archive': name, 'format': res.format, 'exported_bytes': res.exported_bytes,
                   'assets': res.assets, 'chunks': res.chunks, 'profile': profile, 'media_id': target.media_id,
                   'songs': [{'id': s.song_id, 'revision': s.revision_index} for s in src.songs],
                   'verification': 'read back from the medium and matched', 'starts_audio': False,
                   'deleted_anything': False, 'offer': 'review_material_for_removal'}
            try:
                rec = self.store.end_attempt(attempt['attempt'], status=EV.VERIFIED, exported_bytes=res.exported_bytes,
                                             archive={'name': name, 'format': res.format,
                                                      'manifest_sha256': res.manifest_sha256,
                                                      'manifest_bytes': res.manifest_bytes}, completed=when)
                attempt = None
                out.update({'receipt': rec['receipt_id'], 'evidence': 'recorded' if rec['durable'] else 'unconfirmed',
                            'safe_to_remove_media': False})
                if not rec['durable']:
                    out['ok'] = True
            except StoreError as e:
                attempt = None
                out.update({'receipt': None, 'evidence': 'failed', 'evidence_code': e.code,
                            'note': 'The backup on the medium is complete and verified, but the appliance could not record '
                                    'it. Nothing is offered for removal on the strength of it.'})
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

    # -- unmanaged (USB-only published) material --------------------------------------------------------------------------------
    def export_unmanaged(self, source: W.ExportSource, media_id: str) -> dict:
        """Archive material that is not retained in the store (for example a published USB-only setlist read read-only from
        its import medium). The source is only read. No local evidence exists because nothing local is covered, so this can
        never create removal eligibility."""
        try:
            target = self.media.resolve_target(media_id, 'unmanaged-export')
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
        if not target.still_present():
            raise ArchiveError(A.MEDIA_CHANGED, 'the medium is no longer the one the archive was validated on')

    def _claim(self, media_id, owner):
        if self.media is None:
            raise ServiceError(MEDIA_UNAVAILABLE, 'no removable media support is attached')
        try:
            return self.media.resolve_target(media_id, owner)
        except MediaRefused as e:
            raise ServiceError(_media_code(e), 'the medium cannot be used') from e

    @staticmethod
    def _mapping(manifest: A.Manifest, local: Library, selected, conflict):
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
            clash = (so.song_id in used_songs or bool(inner_ids(song) & taken_inner))
            action = 'restore'
            if clash:
                action = 'copy' if conflict == 'copy' else 'skip'
            rows.append({'song': so.song_id, 'label': so.label, 'action': action, 'conflict': clash})
        return rows, used_assets, used_setlists, taken_assets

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
        rows, used_assets, used_setlists, _ = self._mapping(m, snap.library, sel, conflict)
        todo = [r for r in rows if r['action'] != 'skip']
        digests = {x for r in todo for x in next(s for s in m.songs if s.song_id == r['song']).assets}
        present = {x for x in digests if x in snap.objects}
        setlist = None
        if m.scope == 'setlist' and sel == have and all(r['action'] != 'skip' for r in rows):
            setlist = {'label': m.library.setlists[0].label,
                       'action': 'copy' if m.setlist_id in used_setlists else 'restore'}
        need = sum(m.assets[x]['size'] for x in digests - present)
        unsupported = list(A.unknown_required(m))
        instruments = [i for i in (m.creative.get('instruments') or []) if isinstance(i, dict)] if isinstance(
            m.creative.get('instruments'), list) else []
        body = {'kind': 'restore', 'rev': snap.revision, 'archive': view.manifest_sha256, 'media': [media_id, topo],
                'sel': sorted(sel), 'conflict': conflict, 'rows': [[r['song'], r['action']] for r in rows]}
        plan_id = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(',', ':')).encode()).hexdigest()[:32]
        executable = bool(todo)
        view_out = {'plan': plan_id, 'kind': 'restore', 'archive': archive_id, 'profile': m.profile,
                    'format': view.format, 'songs': rows, 'setlist': setlist,
                    'bytes_to_copy': need, 'bytes_already_present': sum(m.assets[x]['size'] for x in present),
                    'playback': {'supported_by_this_release': not unsupported, 'unsupported_required': unsupported},
                    'creative': {'cannot_regenerate': [i.get('id') for i in instruments if isinstance(i.get('id'), str)][:16],
                                 'note': 'Restored material is kept as retained approved audio; nothing is regenerated.'},
                    'executable': executable, 'activates': False, 'starts_audio': False,
                    'created': m.created, 'archive_clock': m.clock}
        return view_out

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

    def _run_restore(self, job: Job, plan_id, media_id, archive_id, entity_ids, conflict) -> dict:
        target = self._claim(media_id, f'restore:{job.id}')
        streams = []
        try:
            snap = self.store.snapshot()
            plan = self.plan_restore_locked(target, media_id, archive_id, entity_ids, conflict, snap)
            if plan != plan_id:
                raise ServiceError(PLAN_STALE, 'the restore changed before it began')
            if not self.idle():
                raise ServiceError(NOT_IDLE, 'the appliance is not safely idle')
            job.phase, job.total, job.done = 'validating', 1, 0
            try:
                view = self._open(target, archive_id, full=True, job=job)        # EVERYTHING is verified before any mutation
            except ArchiveError as e:
                if e.code == A.CANCELLED:
                    return {'ok': True, 'outcome': 'cancelled', 'note': 'Nothing was restored.'}
                raise ServiceError(ARCHIVE_INVALID, e.message) from e
            m = view.manifest
            sel = set(entity_ids) if entity_ids else {s.song_id for s in m.songs}
            rows, used_assets, used_setlists, taken_assets = self._mapping(m, snap.library, sel, conflict)
            todo = [r for r in rows if r['action'] != 'skip']
            amap, smap, restored = {}, {}, []
            arc = m.library
            guard = lambda: self._guard(target)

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
            new_songs, order_map = [], {}
            sources, seen_assets = [], set()
            for r in todo:
                song = arc.song(r['song'])
                so = next(s for s in m.songs if s.song_id == r['song'])
                suf = ('.' + L.new_id()[:8]) if r['action'] == 'copy' else ''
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
            if m.scope == 'setlist' and sel == {s.song_id for s in m.songs} and len(todo) == len(rows):
                sl = arc.setlists[0]
                sid = sl.setlist_id if sl.setlist_id not in used_setlists else f'{sl.setlist_id[:100]}.{L.new_id()[:8]}'
                setlist = Setlist(sid, sl.label if sid == sl.setlist_id else f'{sl.label} (restored)',
                                  tuple(order_map[x] for x in sl.songs))
            total = sum(m.assets[a.digest.value]['size'] for a, _ in sources)
            job.phase, job.total, job.done = 'restoring', total, 0
            asrc = []
            for asset, aid in sources:
                d = asset.digest.value
                st = view.asset_source(d, guard=guard, cancel=job.cancelled)
                streams.append(st)
                asrc.append(AssetSource(_Counting(st, job), m.assets[d]['size'], asset.label, aid, d))

            def edit(lib, new_assets):
                for s in new_songs:
                    lib = replace(lib, songs=lib.songs + (s,))
                if setlist is not None:
                    lib = lib.with_setlist(setlist)
                return lib
            job.cancellable = False                              # the transactional commit is not interrupted
            try:
                self.store.commit_library(sources=asrc, edit=edit, expected_generation=snap.generation, category='created')
            except ArchiveError as e:
                if e.code == A.CANCELLED:
                    return {'ok': True, 'outcome': 'cancelled', 'note': 'Nothing was restored.'}
                raise ServiceError(MEDIA_CHANGED if e.code in (A.MEDIA_CHANGED, A.TARGET_REMOVED) else ARCHIVE_INVALID,
                                   e.message) from e
            except StoreError as e:
                raise ServiceError(*_store_code(e)) from e
            when, clock = self.clock()
            ev = 'recorded'
            try:
                self.store.record_restore(export_id=m.export_id, profile=m.profile, manifest_sha256=view.manifest_sha256,
                                          songs=restored, as_copy=any(r['action'] == 'copy' for r in todo),
                                          completed=when, clock=clock)
            except StoreError:
                ev = 'failed'
            unsupported = list(A.unknown_required(m))
            return {'ok': True, 'outcome': 'restored', 'restored': [{'archived': a, 'local': b} for a, b, _ in restored],
                    'copies': [r['song'] for r in todo if r['action'] == 'copy'],
                    'skipped': [r['song'] for r in rows if r['action'] == 'skip'],
                    'setlist': None if setlist is None else setlist.setlist_id,
                    'playback_ready': False if unsupported else 'not_activated',
                    'playback': {'unsupported_required': unsupported},
                    'reserved_capabilities': sorted(m.reserved),
                    'reserved_note': 'Reserved capability metadata is preserved in the archive; this release does not '
                                     'store it locally.' if m.reserved else None,
                    'evidence': ev, 'activated': False, 'armed': False, 'starts_audio': False,
                    'regenerated': False}
        except ArchiveError as e:
            raise ServiceError(MEDIA_CHANGED if e.code in (A.MEDIA_CHANGED, A.TARGET_REMOVED) else ARCHIVE_INVALID,
                               e.message) from e
        finally:
            for s in streams:
                s.close()
            target.release()

    def plan_restore_locked(self, target, media_id, archive_id, entity_ids, conflict, snap) -> str:
        """The plan identity recomputed from the already claimed target (no second claim)."""
        view = self._open(target, archive_id, full=False)
        m = view.manifest
        d = self.media.descriptor(media_id)
        sel = set(entity_ids) if entity_ids else {s.song_id for s in m.songs}
        rows, *_ = self._mapping(m, snap.library, sel, conflict)
        body = {'kind': 'restore', 'rev': snap.revision, 'archive': view.manifest_sha256,
                'media': [media_id, d.topology_revision if d else ''], 'sel': sorted(sel), 'conflict': conflict,
                'rows': [[r['song'], r['action']] for r in rows]}
        return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(',', ':')).encode()).hexdigest()[:32]

    # -- explicit archival ----------------------------------------------------------------------------------------------------------
    def archive(self, entity_ids, review_id: str) -> dict:
        """Execute an explicitly authorised, already revalidated archival (the core owns the confirmations). The store
        re-checks protection independently; physical reclamation follows the committed metadata."""
        if self.busy():
            raise ServiceError(TRANSACTION_ACTIVE, 'another storage transaction is running')
        snap = self.store.snapshot()
        inv = V.inventory_from_snapshot(snap)
        if inv is None:
            raise ServiceError(RECOVERY_REQUIRED, 'the retention graph is not understood')
        why = RV.revalidate(inv, RV.ARCHIVE, list(entity_ids), review_id, acknowledged=True)
        if why:
            raise ServiceError(why)
        covered = {i: I.coverage(inv, inv.song(i))['receipt'] for i in entity_ids}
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

    # -- media preparation ---------------------------------------------------------------------------------------------------------------
    CONTROLLER_SESSION = ('controller', 0)

    def stage_prepare(self, media_id: str) -> str:
        """SLOW: the media manager's own two stages for exactly this device (the controller core has already obtained the two
        distinct operator confirmations). Nothing is changed; a replaced or ineligible device is refused here."""
        if self.media is None:
            raise ServiceError(MEDIA_UNAVAILABLE, 'no removable media support is attached')
        sess, epoch = self.CONTROLLER_SESSION
        try:
            b = self.media.begin(media_id, sess, epoch, idle=bool(self.idle()))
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

    def start_prepare(self, media_id: str) -> dict:
        return self.launch_prepare(self.stage_prepare(media_id))

    def release_media(self, media_id: str) -> dict:
        if self.media is None:
            raise ServiceError(MEDIA_UNAVAILABLE, 'no removable media support is attached')
        if self.busy():
            raise ServiceError(TRANSACTION_ACTIVE, 'another storage transaction is running')
        return {**self.media.safe_removal_status(media_id), 'media': media_id}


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
    if c == E.ARCHIVAL_REFUSED:
        return (ASSET_REFERENCED, 'a retention root keeps this material', {'reasons': e.detail.get('reasons', [])})
    if c in (E.COMMIT_UNCERTAIN, E.STORE_UNRECONCILED, E.STORE_UNAVAILABLE, E.INTEGRITY_FAILED):
        return (RECOVERY_REQUIRED, 'the store needs recovery before this can continue', {'store_code': c})
    if c in (E.DIGEST_MISMATCH,):
        return (ARCHIVE_INVALID, 'the archive content does not match its identity', {})
    if c == E.INVALID_LIBRARY:
        return (ARCHIVE_INVALID, 'the archived structure is not valid for this library', {})
    return (ADMISSION_REFUSED, e.message, {'store_code': c})
