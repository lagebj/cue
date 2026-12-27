"""Media management: classification for operators, the guarded two-stage preparation workflow, the busy registry and
the backup-target resolution (V4.3, ADR 0042 Proposed).

Invariants: nothing formats on insertion, on recognition or on any failure; destructive authority is two distinct,
single-use confirmations bound to the exact device (hardware identity and topology revision), session, control epoch
and operation, revalidated immediately before execution; a replacement at the same kernel name never inherits a
confirmation; an interrupted preparation is only ever REPORTED after a restart and never resumed; the formatting itself
is delegated to a privileged helper (`cue.media.helper`) through a `Preparer`. Controllers only ever see
`MediaDescriptor.public_view()` and appliance-assigned `media_id`s."""
import collections
import json
import os
import secrets
import threading
import time
from dataclasses import dataclass

from . import model as M
from .naming import plausible_date

JOURNAL_UNAVAILABLE = 'JOURNAL_UNAVAILABLE'
MAX_TOKENS = 8
WARNING = ('Preparing this USB device ERASES everything on it. Formatting is media preparation, not secure erasure: '
           'former content may remain recoverable.')
ACTION = 'Erase and prepare'
OPERATION = 'prepare_backup_media'


class MediaRefused(Exception):
    """A refusal with a stable code; `mutated` is always False: a refusal happens before any destructive step."""

    def __init__(self, code: str, reasons=(), detail: str = ''):
        self.code, self.reasons, self.detail = code, tuple(reasons), detail
        super().__init__(f'{code}: {detail or ",".join(self.reasons)}')


@dataclass(frozen=True)
class PrepareRequest:
    """Everything the privileged helper is given: a stable hardware identity, never a path or a command."""
    media_id: str
    identity: str
    size_bytes: int
    media_uuid: str
    date: str | None
    diskseq: str | None = None     # the kernel instance the operator confirmed (never a path)
    devt: str | None = None


@dataclass(frozen=True)
class PrepareOutcome:
    ok: bool
    code: str | None = None
    mutated: bool = False          # a destructive step began: former content is NOT promised to be preserved
    detail: str = ''


class Preparer:
    def prepare(self, req: PrepareRequest) -> PrepareOutcome:
        raise NotImplementedError


@dataclass
class _Token:
    stage: int
    media_id: str
    identity: str
    name: str                      # kernel name at issue time: used only to detect a replacement at the same name
    diskseq: str | None            # kernel instance of the confirmed device: a replacement never inherits the token
    devt: str | None
    size_bytes: int
    revision: str
    session: str
    epoch: int
    op: str


class MediaManager:
    def __init__(self, system, preparer: Preparer | None, *, import_identities=None, journal_dir: str | None = None,
                 today=None):
        self.system, self.preparer = system, preparer
        self._imports = import_identities or (lambda: frozenset())
        self._today = today or (lambda: None)
        self._journal = journal_dir
        self._lock = threading.RLock()
        self._tokens: collections.OrderedDict = collections.OrderedDict()
        self._busy: dict = {}
        self._state: dict = {}              # media_id -> (state, code)
        self._synced: dict = {}             # media_id -> topology revision at the last confirmed synchronisation
        self.audit: list = []
        for mid, st in self._read_journal().items():      # evidence of an interrupted attempt; NEVER resumed
            self._state[mid] = (M.INTERRUPTED, 'PREPARATION_INTERRUPTED')

    # -- journal (evidence only: it records that an attempt began, and nothing that could resume it) ----------------------
    def _journal_path(self, mid):
        return os.path.join(self._journal, mid + '.json')

    def _read_journal(self) -> dict:
        out = {}
        if not self._journal or not os.path.isdir(self._journal):
            return out
        for n in sorted(os.listdir(self._journal))[:64]:
            if n.endswith('.json') and n.startswith('m-') and len(n) < 40:
                try:
                    with open(os.path.join(self._journal, n), 'rb') as f:
                        doc = json.loads(f.read(512).decode('ascii'))
                    if doc.get('state') in ('preparing', 'verifying'):
                        out[n[:-5]] = doc['state']
                except (OSError, ValueError, AttributeError):
                    out[n[:-5]] = 'unreadable'
        return out

    def _journal_set(self, mid, state):
        if not self._journal:
            return
        os.makedirs(self._journal, mode=0o700, exist_ok=True)
        tmp = self._journal_path(mid) + '.tmp'
        with open(tmp, 'wb') as f:
            f.write(json.dumps({'state': state}).encode('ascii'))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self._journal_path(mid))

    def _journal_clear(self, mid):
        if self._journal:
            try:
                os.unlink(self._journal_path(mid))
            except OSError:
                pass

    # -- observation -------------------------------------------------------------------------------------------------
    def scan(self) -> list:
        """Descriptors of everything present. Pure observation: it never formats, mounts or changes a state."""
        imp, busy = frozenset(self._imports()), dict(self._busy)
        out = [M.classify(r, import_identities=imp, busy=busy) for r in self.system.scan()]
        return out

    def descriptor(self, media_id: str):
        return next((d for d in self.scan() if d.media_id == media_id), None)

    def state_of(self, media_id: str, desc=None) -> str:
        st = self._state.get(media_id)
        if st is None:
            return M.AVAILABLE if desc is not None and desc.eligible_for_preparation else \
                ('' if desc is None else desc.role)
        if st[0] == M.READY and (desc is None or desc.role != M.PREPARED_BACKUP):
            return M.DEVICE_REMOVED if desc is None else (M.AVAILABLE if desc.eligible_for_preparation else desc.role)
        if (st[0] == M.REFUSED and st[1] in (M.PROTECTIONS | {M.IMPORT_SOURCE, M.IN_TRANSACTION})
                and desc is not None and desc.eligible_for_preparation):
            return M.AVAILABLE                      # the reason no longer holds
        if st[0] in (M.PREPARING, M.VERIFYING) and desc is None:
            return M.DEVICE_REMOVED
        return st[0]

    def public_views(self) -> list:
        return [d.public_view(self.state_of(d.media_id, d) if d.media_id else None) for d in self.scan()]

    # -- the two-stage confirmation ------------------------------------------------------------------------------------
    def _issue(self, stage, d, session, epoch) -> str:
        tok = secrets.token_hex(16)
        self._tokens[tok] = _Token(stage, d.media_id, d.raw.identity, d.raw.name, d.raw.diskseq, d.raw.devt, d.capacity_bytes,
                                   d.topology_revision, session, epoch, OPERATION)
        while len(self._tokens) > MAX_TOKENS:
            self._tokens.popitem(last=False)             # bounded: the oldest outstanding confirmation is voided
        return tok

    def _eligible(self, media_id):
        d = self.descriptor(media_id)
        if d is None:
            raise MediaRefused(M.DEVICE_GONE, detail='the device is not present')
        if not d.eligible_for_preparation:
            self._state[media_id] = (M.REFUSED, d.refusal_reasons[0])
            raise MediaRefused(d.refusal_reasons[0] if d.refusal_reasons else M.MEDIA_UNKNOWN, d.refusal_reasons)
        return d

    def begin(self, media_id: str, session: str, epoch: int, *, expected_revision: str | None = None,
              idle: bool = True) -> dict:
        """Stage 1: select preparation. Returns the warning and a single-use token; nothing is changed."""
        with self._lock:
            if not idle:
                raise MediaRefused(M.NOT_IDLE)
            if not isinstance(media_id, str):
                raise MediaRefused(M.MEDIA_UNKNOWN)
            d = self._eligible(media_id)
            if expected_revision is not None and expected_revision != d.topology_revision:
                raise MediaRefused(M.CONFIRMATION_STALE, detail='the device changed since it was reviewed')
            return {'stage': 1, 'token': self._issue(1, d, session, epoch), 'warning': WARNING,
                    'will_erase_existing_archives': d.archive_capable or d.role == M.PREPARED_BACKUP,
                    'media': d.public_view(M.AVAILABLE), 'revision': d.topology_revision}

    def _take(self, token, stage, session, epoch) -> _Token:
        rec = self._tokens.pop(token, None) if isinstance(token, str) else None     # single use, even when refused
        if rec is None or rec.stage != stage or rec.session != session or rec.epoch != epoch or rec.op != OPERATION:
            raise MediaRefused(M.CONFIRMATION_INVALID)
        return rec

    def _revalidate(self, rec: _Token):
        raw = self.system.find(rec.media_id)
        if raw is None:
            if any(r.name == rec.name and (r.identity != rec.identity or r.diskseq != rec.diskseq)
                   for r in self.system.scan()):
                raise MediaRefused(M.DEVICE_REPLACED, detail='a different device is present at the same position')
            raise MediaRefused(M.DEVICE_GONE, detail='the device is not present')
        d = self._eligible(rec.media_id)
        if (raw.identity != rec.identity or d.capacity_bytes != rec.size_bytes or raw.diskseq != rec.diskseq
                or raw.devt != rec.devt or rec.diskseq is None):
            raise MediaRefused(M.DEVICE_REPLACED)
        if d.topology_revision != rec.revision:
            raise MediaRefused(M.CONFIRMATION_STALE, detail='the device layout changed after confirmation')
        return d

    def confirm(self, token: str, session: str, epoch: int, *, idle: bool = True) -> dict:
        """Stage 2 challenge: consumes the stage-1 token and names the exact destructive target."""
        with self._lock:
            if not idle:
                self._tokens.pop(token, None)
                raise MediaRefused(M.NOT_IDLE)
            rec = self._take(token, 1, session, epoch)
            d = self._revalidate(rec)
            rec.stage = 2
            tok = secrets.token_hex(16)
            self._tokens[tok] = rec
            while len(self._tokens) > MAX_TOKENS:
                self._tokens.popitem(last=False)
            return {'stage': 2, 'token': tok, 'action': ACTION, 'target': d.public_view(M.AVAILABLE),
                    'warning': WARNING, 'revision': d.topology_revision}

    def cancel(self, token: str) -> None:
        with self._lock:
            self._tokens.pop(token, None)

    def invalidate(self, *, media_id=None, session=None, below_epoch=None) -> int:
        """Void outstanding confirmations (device removed, session closed, epoch changed). Returns how many."""
        with self._lock:
            dead = [t for t, r in self._tokens.items() if (media_id and r.media_id == media_id)
                    or (session and r.session == session) or (below_epoch is not None and r.epoch < below_epoch)]
            for t in dead:
                del self._tokens[t]
            return len(dead)

    def outstanding(self) -> int:
        return len(self._tokens)

    # -- execution -------------------------------------------------------------------------------------------------------
    def execute(self, token: str, session: str, epoch: int, *, idle: bool = True) -> dict:
        """Run the preparation. A refusal raises `MediaRefused` BEFORE any mutation. Otherwise returns a result with a
        state and whether a destructive step began; a failure after that point never claims the old content survives.
        One preparation at a time on the whole appliance (a second one is refused, not queued). The manager lock is NOT held
        while the privileged helper works, so discovery and status stay responsive."""
        with self._lock:
            if not idle:
                self._tokens.pop(token, None)
                raise MediaRefused(M.NOT_IDLE)
            rec = self._take(token, 2, session, epoch)
            if 'prepare' in self._busy.values():
                raise MediaRefused(M.BUSY, detail='another preparation is running')
            d = self._revalidate(rec)
            mid = rec.media_id
            if mid in self._busy:
                raise MediaRefused(M.BUSY)
            if self.preparer is None:
                raise MediaRefused(M.PRIVILEGE_UNAVAILABLE, detail='no preparation capability is configured')
            try:
                self._journal_set(mid, 'preparing')
            except OSError:
                raise MediaRefused(JOURNAL_UNAVAILABLE, detail='the attempt could not be recorded') from None
            self._busy[mid] = 'prepare'
            self._state[mid] = (M.PREPARING, None)
            new_uuid = M.new_media_uuid()
            req = PrepareRequest(mid, rec.identity, rec.size_bytes, new_uuid, plausible_date(self._today()),
                                 rec.diskseq, rec.devt)
        try:
            try:
                out = self.preparer.prepare(req)
            except Exception as e:                     # unknown how far it got: report INTERRUPTED, never success
                with self._lock:
                    self._state[mid] = (M.INTERRUPTED, M.HELPER_FAILED)
                    self.audit.append(('interrupted', mid, type(e).__name__))
                return self._result(M.INTERRUPTED, M.HELPER_FAILED, True)
            with self._lock:
                if not out.ok:
                    self._journal_clear(mid)
                    if not out.mutated:
                        self._state[mid] = (M.REFUSED, out.code)
                        return self._result(M.REFUSED, out.code, False)
                    st = M.DEVICE_REMOVED if out.code == M.DEVICE_GONE else M.FAILED
                    self._state[mid] = (st, out.code)
                    return self._result(st, out.code, True)
                self._state[mid] = (M.VERIFYING, None)
                self._journal_set(mid, 'verifying')
                return self._verify(mid, new_uuid)
        finally:
            with self._lock:
                self._busy.pop(mid, None)

    def _verify(self, mid: str, new_uuid: str) -> dict:
        d = self.descriptor(mid)
        if d is None:
            self._state[mid] = (M.DEVICE_REMOVED, M.DEVICE_GONE)
            self._journal_clear(mid)
            return self._result(M.DEVICE_REMOVED, M.DEVICE_GONE, True)
        if (d.role != M.PREPARED_BACKUP or d.marker != 'valid' or d.media_uuid != new_uuid
                or d.filesystem != 'exfat' or d.label != M.BACKUP_LABEL):
            self._state[mid] = (M.FAILED, M.VERIFY_FAILED)
            self._journal_clear(mid)
            return self._result(M.FAILED, M.VERIFY_FAILED, True)
        self._state[mid] = (M.READY, None)
        self._journal_clear(mid)
        return self._result(M.READY, None, True, d)

    @staticmethod
    def _result(state, code, mutated, desc=None) -> dict:
        r = {'state': state, 'code': code, 'mutated': mutated, 'secure_erase': False,
             'former_content_preserved': False if mutated else True,
             'ready': state == M.READY, 'starts_backup': False}
        if desc is not None:
            r['media'] = desc.public_view(M.READY)
        return r

    def acknowledge(self, media_id: str) -> None:
        """Dismiss a reported interrupted/failed/refused state (an operator action; it never retries anything)."""
        with self._lock:
            self._state.pop(media_id, None)
            self._journal_clear(media_id)

    # -- busy registry and backup targets ---------------------------------------------------------------------------------
    def claim(self, media_id: str, owner: str) -> None:
        with self._lock:
            if media_id in self._busy:
                raise MediaRefused(M.BUSY)
            self._busy[media_id] = owner

    def release(self, media_id: str, owner: str) -> None:
        with self._lock:
            if self._busy.get(media_id) == owner:
                del self._busy[media_id]

    def resolve_target(self, media_id: str, owner: str, *, write: bool = False) -> 'BackupTarget':
        """An explicitly selected backup medium, claimed for `owner` until released and ANCHORED to the confirmed mounted
        filesystem: its root directory is opened once and verified to be the mount root of exactly this device (F04), and
        every later archive operation goes through that descriptor, never through a path that could name the appliance's own
        disk once the stick is gone. `write=True` additionally refuses read-only media. Never an import stick, never a
        protected device, never one that is not prepared or does not already hold valid archives."""
        with self._lock:
            d = self.descriptor(media_id)
            if d is None:
                raise MediaRefused(M.DEVICE_GONE)
            if d.role == M.PROTECTED or set(d.refusal_reasons) & M.PROTECTIONS:
                raise MediaRefused(d.refusal_reasons[0], d.refusal_reasons)
            if M.IMPORT_SOURCE in d.refusal_reasons or d.role == M.SETLIST:
                raise MediaRefused(M.IMPORT_SOURCE, detail='a setlist stick is never a backup target')
            if not d.archive_capable:
                raise MediaRefused(M.NOT_PREPARED)
            if d.raw.mount_root is None:
                raise MediaRefused(M.NOT_MOUNTED)
            prim = d.raw.primary()
            if write and prim is not None and prim.mount_ro:
                raise MediaRefused(M.READ_ONLY, detail='the medium is mounted read-only')
            try:
                fd = os.open(d.raw.mount_root, os.O_RDONLY | os.O_DIRECTORY | getattr(os, 'O_NOFOLLOW', 0)
                             | getattr(os, 'O_CLOEXEC', 0))
            except OSError:
                raise MediaRefused(M.NOT_MOUNTED, detail='the volume root cannot be opened') from None
            why = self.system.verify_volume(d.raw, fd)
            if why is not None:
                os.close(fd)
                raise MediaRefused(M.NOT_MOUNTED if why == 'NOT_MOUNTED' else M.DEVICE_REPLACED,
                                   detail='the mounted volume is not the confirmed medium')
            if write:
                try:
                    if os.statvfs(fd).f_flag & os.ST_RDONLY:
                        os.close(fd)
                        raise MediaRefused(M.READ_ONLY, detail='the medium is mounted read-only')
                except OSError:
                    os.close(fd)
                    raise MediaRefused(M.NOT_MOUNTED, detail='the volume cannot be examined') from None
            try:
                self.claim(media_id, owner)
            except BaseException:
                os.close(fd)
                raise
            return BackupTarget(self, d, owner, fd)

    def safe_removal_status(self, media_id: str) -> dict:
        with self._lock:
            d = self.descriptor(media_id)
            if media_id in self._busy:
                return {'state': 'in_use', 'safe': False, 'reason': 'a transaction is using the device'}
            if d is None:
                return {'state': 'absent', 'safe': True, 'reason': 'the device is not present'}
            if d.raw.mount_root is None:
                return {'state': 'safe_to_remove', 'safe': True, 'reason': 'not mounted'}
            if self._synced.get(media_id) == d.topology_revision:
                return {'state': 'safe_to_remove', 'safe': True, 'reason': 'writes were synchronised and nothing changed'}
            return {'state': 'unknown', 'safe': False,
                    'reason': 'mounted and not proven synchronised; use the safe-removal action'}


class BackupTarget:
    """A claimed medium, ANCHORED to the confirmed mounted volume by a held directory descriptor (F04). `root` is for the
    archive reader and writer only and is never given to a controller; it names the held directory (`/proc/self/fd/N`), so a
    disconnected or replaced volume can never make a write land in a directory of the appliance's own disk. The identity is
    re-proved (hardware instance, layout, mount root of THIS device) at every boundary the archive code announces."""
    RECHECK = 0.25                  # seconds a positive identity proof is trusted between forced re-proofs

    def __init__(self, manager: MediaManager, desc, owner: str, fd: int):
        self._m, self._d, self._owner, self._fd = manager, desc, owner, fd
        self.media_id = desc.media_id
        self.label = desc.label or M.BACKUP_LABEL
        self.capacity_bytes = desc.capacity_bytes
        self.max_file_bytes = desc.max_file_bytes
        self.root = f'/proc/self/fd/{fd}'
        self._mount_root = desc.raw.mount_root
        self._identity, self._revision = desc.raw.identity, desc.topology_revision
        self._released, self._lost, self._ok_until = False, False, 0.0

    @property
    def writable(self) -> bool:
        p = self._d.raw.primary()
        try:
            ro = bool(os.statvfs(self._fd).f_flag & os.ST_RDONLY)
        except OSError:
            return False
        return bool(p and not p.mount_ro and not ro)

    def _now(self):
        return self._m.system.find(self.media_id)

    def still_present(self, fresh: bool = False) -> bool:
        """The same hardware instance, capacity, layout AND mount: the held descriptor is still the mounted root of this exact
        device. Once lost it stays lost (a volume that comes back is a new medium needing a new review)."""
        if self._lost:
            return False
        now = time.monotonic()
        if not fresh and now < self._ok_until:
            return True
        raw = self._now()
        ok = (raw is not None and raw.identity == self._identity and raw.mount_root == self._mount_root
              and M.topology_revision(raw) == self._revision and self._m.system.verify_volume(raw, self._fd) is None)
        self._ok_until = now + self.RECHECK if ok else 0.0
        self._lost = not ok
        return ok

    def free_bytes(self) -> int | None:
        raw = self._now()
        if raw is None:
            return None
        if raw.free_bytes is not None:
            return raw.free_bytes
        try:
            st = os.statvfs(self._fd)
            return st.f_bavail * st.f_frsize
        except OSError:
            return None

    def sync(self) -> bool:
        """Flush the whole volume (`syncfs`) and report whether the kernel CONFIRMED it, and only while this is still the
        confirmed mount. The one honest basis of 'safe to remove'."""
        return self.still_present(fresh=True) and self._m.system.sync_volume(self._fd) and self.still_present(fresh=True)

    def release(self, synced: bool = False) -> None:
        if self._released:
            return
        self._released = True
        try:
            confirmed = bool(synced) and self.sync()
            raw = self._now()
            if confirmed and raw is not None:
                self._m._synced[self.media_id] = M.topology_revision(raw)
            else:
                self._m._synced.pop(self.media_id, None)
        finally:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._m.release(self.media_id, self._owner)
