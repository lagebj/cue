"""Bounded, transactional local setlist cache (ADR 0005-0007).

Layout under the application-owned cache root::

    .cue-cache            ownership marker (a non-empty directory without it is never adopted)
    .lock                 flock: one Cue process per cache
    state.json            the ONLY committed truth: {active, previous}, replaced atomically
    generations/<id>/     one published setlist: audio/ (only audio files) + manifest.json
    staging/<tx>/         one in-flight or ready-but-unactivated candidate (same shape)
    measurements/         one small loudness record per referenced asset content (ADR 0022); metadata only, pruned
                          with the generations that reference it; never audio

<id> is the 64-hex setlist fingerprint (content identity, see importer.py). A generation is
active or previous only if state.json says so; every other directory is obsolete and is
reclaimed. Nothing in this module touches playback; callers pass `protected` generation ids
(anything an active playback session may reference) which are never deleted.
"""
import errno
import fcntl
import hashlib
import json
import logging
import os
import re
import secrets
import stat
from dataclasses import dataclass, field
from typing import Callable

from . import logs
from .config import CacheConfig
from .measurements import MeasurementStore
from .setlist import SUPPORTED_FORMATS, Discovery, discover
from .storage.policy import limit_shortfalls

FORMAT = 1
MARKER = '.cue-cache'
ID_RE = re.compile(r'^[0-9a-f]{64}$')
TX_RE = re.compile(r'^tx-[0-9a-f]{16}$')
ALLOC_BLOCK = 4096          # filesystem allocation granularity assumed for estimates
SLACK_BYTES = 1024 * 1024   # manifest, directories, journal slack added to every candidate estimate
_KNOWN_TOP = {MARKER, '.lock', 'state.json', 'state.json.tmp', 'generations', 'staging', 'measurements'}


class CacheError(Exception):
    pass


class CacheFull(CacheError):
    """The candidate cannot fit the configured policy even after safe reclamation."""


class Crash(BaseException):
    """Test-only: simulated power loss at a fault point. BaseException so no handler 'cleans up'."""


@dataclass(frozen=True)
class FileEntry:
    name: str
    size: int
    sha256: str
    duration: float | None = None


@dataclass(frozen=True)
class Manifest:
    id: str
    files: tuple[FileEntry, ...]

    @property
    def audio_bytes(self) -> int:
        return sum(f.size for f in self.files)


@dataclass(frozen=True)
class State:
    active: str | None = None
    previous: str | None = None
    seq: int = 0


@dataclass
class Report:
    """Outcome of a reconciliation or cleanup pass; surfaced to the operator and logs."""
    actions: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    fatal: str | None = None


MEASUREMENT_ALLOC = 3 * ALLOC_BLOCK     # worst-case allocation of one loudness record write (see _admit_measurement)


def estimate_cost(sizes) -> int:
    """Worst-case allocated bytes for a candidate: block-rounded files plus fixed slack."""
    sizes = list(sizes)
    return sum(-(-s // ALLOC_BLOCK) * ALLOC_BLOCK for s in sizes) + ALLOC_BLOCK * len(sizes) + SLACK_BYTES


def fsync_dir(path: str) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def sha256_file(path: str, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while block := f.read(chunk):
            h.update(block)
    return h.hexdigest()


def _rmtree(path: str) -> None:
    """Remove a tree without ever following symbolic links."""
    if stat.S_ISDIR(os.lstat(path).st_mode):
        with os.scandir(path) as it:
            entries = [e.path for e in it]
        for p in entries:
            _rmtree(p)
        os.rmdir(path)
    else:
        os.unlink(path)


class CacheStore:
    def __init__(self, root: str, policy: CacheConfig, formats: tuple[str, ...] = SUPPORTED_FORMATS,
                 free_bytes: Callable[[], int] | None = None, fault: Callable[[str], None] | None = None):
        self.root = os.path.abspath(root)
        self.policy = policy
        self.formats = formats
        self._free = free_bytes or self._statvfs_free
        self.fault = fault or (lambda name: None)
        self.state = State()
        self.state_ok = False
        self._live: set[str] = set()   # transactions owned by this process; never "abandoned"
        self._lock_fd: int | None = None

    # -- paths -------------------------------------------------------------------
    @property
    def gen_root(self) -> str:
        return os.path.join(self.root, 'generations')

    @property
    def stage_root(self) -> str:
        return os.path.join(self.root, 'staging')

    def generation_dir(self, gid: str) -> str:
        return os.path.join(self.gen_root, gid)

    def audio_dir(self, gid: str) -> str:
        return os.path.join(self.generation_dir(gid), 'audio')

    @property
    def measurements(self) -> MeasurementStore:
        return MeasurementStore(os.path.join(self.root, 'measurements'), self.fault, self._admit_measurement)

    # -- capacity ------------------------------------------------------------------
    def _statvfs_free(self) -> int:
        st = os.statvfs(self.root)
        return st.f_bavail * st.f_frsize

    def free_bytes(self) -> int:
        return self._free()

    def usage(self) -> int:
        """Allocated bytes of EVERYTHING under the cache root (active, previous, staging, obsolete, metadata)."""
        return self._tree_bytes(self.root)

    @staticmethod
    def _tree_bytes(top: str) -> int:
        total = 0
        stack = [top]
        while stack:
            d = stack.pop()
            try:
                total += os.lstat(d).st_blocks * 512
                with os.scandir(d) as it:
                    for e in it:
                        st = e.stat(follow_symlinks=False)
                        if stat.S_ISDIR(st.st_mode):
                            stack.append(e.path)
                        else:
                            total += max(st.st_blocks * 512, st.st_size)
            except FileNotFoundError:
                continue
        return total

    def breakdown(self) -> dict:
        """Where the cache's bytes are, for the storage view (V4.1). A COLLECTOR call: it walks the cache, so it runs
        off the playback, HID and controller-admission paths, never from a request handler. `temporary` is what the
        appliance owns outright (staging, measurements); `disposable` is what its own cleanup would remove now
        (staging and obsolete generations); `generations` are the retained setlists."""
        keep = {self.state.active, self.state.previous}
        gens = obsolete = 0
        try:
            for n in os.listdir(self.gen_root):
                size = self._tree_bytes(os.path.join(self.gen_root, n))
                if ID_RE.match(n) and n not in keep:
                    obsolete += size
                else:
                    gens += size
        except FileNotFoundError:
            pass
        staging = self._tree_bytes(self.stage_root)
        meas = self._tree_bytes(self.measurements.directory)
        total = self.usage()
        return {'total': total, 'generations': gens, 'obsolete': obsolete, 'staging': staging, 'measurements': meas,
                'temporary': staging + meas + obsolete, 'disposable': staging + obsolete}

    # -- open / recovery -----------------------------------------------------------------
    def open(self) -> Report:
        """Create or adopt the cache, take the process lock and reconcile to the committed state."""
        report = Report()
        if os.path.islink(self.root):
            raise CacheError(f'cache directory {self.root} is a symbolic link')
        if os.path.isdir(self.root) and os.listdir(self.root) and not os.path.exists(os.path.join(self.root, MARKER)):
            raise CacheError(f'{self.root} is not empty and is not a Cue cache (no {MARKER}); refusing to adopt it')
        os.makedirs(self.root, mode=0o700, exist_ok=True)
        for d in (self.gen_root, self.stage_root, self.measurements.directory):
            os.makedirs(d, mode=0o700, exist_ok=True)
        marker = os.path.join(self.root, MARKER)
        if not os.path.exists(marker):
            with open(marker, 'w', encoding='utf-8') as f:
                f.write(f'cue-cache {FORMAT}\n')
            fsync_dir(self.root)
        self._lock_fd = os.open(os.path.join(self.root, '.lock'), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(self._lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(self._lock_fd)
            self._lock_fd = None
            raise CacheError(f'cache {self.root} is in use by another Cue process')
        self._reconcile(report)
        logs.event(logging.INFO, 'cache_opened', root=self.root, active=self.state.active, previous=self.state.previous,
                   usage=self.usage(), free=self.safe_free(), actions=report.actions, warnings=report.warnings)
        return report

    def close(self) -> None:
        if self._lock_fd is not None:
            os.close(self._lock_fd)
            self._lock_fd = None

    def safe_free(self) -> int | None:
        try:
            return self.free_bytes()
        except OSError:
            return None

    def _reconcile(self, report: Report) -> None:
        try:
            self.state = self._read_state()
            self.state_ok = True
        except CacheError as e:
            self.state, self.state_ok = State(), False
            report.fatal = str(e)
            report.warnings.append(f'committed cache state unusable ({e}); no setlist restored and nothing '
                                   'deleted until the next successful import commits a new state')
            logs.event(logging.ERROR, 'cache_state_unusable', reason=str(e))
            return
        self._unexpected(report)
        # An active generation that is damaged falls back to the previous one (explicit state only).
        st = self.state
        active_ok = st.active is None or self._usable(st.active, report)
        prev_ok = st.previous is None or self._usable(st.previous, report)
        if st.active and not active_ok:
            if st.previous and prev_ok:
                report.actions.append(f'active generation {st.active[:12]} unusable; fell back to previous {st.previous[:12]}')
                st = State(st.previous, None, st.seq + 1)
            else:
                report.actions.append(f'active generation {st.active[:12]} unusable and no valid previous generation')
                st = State(None, None, st.seq + 1)
            logs.event(logging.ERROR, 'cache_fallback', active=st.active, report=report.actions[-1])
            self._commit(st)
        elif st.previous and not prev_ok:
            report.actions.append(f'previous generation {st.previous[:12]} unusable; dropped')
            self._commit(State(st.active, None, st.seq + 1))
        self._cleanup_into(report, protected=())

    def _usable(self, gid: str, report: Report) -> bool:
        problems = self.check_generation(gid, checksums=self.policy.verify_on_start == 'checksums')
        for p in problems:
            report.warnings.append(f'generation {gid[:12]}: {p}')
        return not problems

    def _unexpected(self, report: Report) -> None:
        for base, pattern in ((self.gen_root, ID_RE), (self.stage_root, TX_RE)):
            for n in sorted(os.listdir(base)):
                if not pattern.match(n):
                    report.warnings.append(f'unexpected entry left in place: {os.path.join(os.path.basename(base), n)}')
        for n in sorted(os.listdir(self.root)):
            if n not in _KNOWN_TOP:
                report.warnings.append(f'unexpected entry left in place: {n}')

    # -- committed state -----------------------------------------------------------------
    def _read_state(self) -> State:
        path = os.path.join(self.root, 'state.json')
        try:
            with open(path, encoding='utf-8') as f:
                data = json.load(f)
        except FileNotFoundError:
            return State()
        except (OSError, ValueError) as e:
            raise CacheError(f'state.json unreadable: {e}')
        if not isinstance(data, dict) or data.get('format') != FORMAT:
            raise CacheError('state.json has an unsupported format')
        out = []
        for k in ('active', 'previous'):
            v = data.get(k)
            if v is not None and not (isinstance(v, str) and ID_RE.match(v)):
                raise CacheError(f'state.json "{k}" is not a valid generation id')
            out.append(v)
        seq = data.get('seq', 0)
        if not isinstance(seq, int) or isinstance(seq, bool):
            raise CacheError('state.json "seq" invalid')
        if out[0] and out[0] == out[1]:
            raise CacheError('state.json lists the same generation as active and previous')
        return State(out[0], out[1], seq)

    def peek_state(self) -> State:
        """Read the committed state without locking, recovering or creating anything (diagnostics)."""
        return self._read_state()

    def _commit(self, new: State) -> None:
        """Atomically replace state.json (write temp, fsync, rename, fsync directory)."""
        path = os.path.join(self.root, 'state.json')
        tmp = path + '.tmp'
        data = json.dumps({'format': FORMAT, 'seq': new.seq, 'active': new.active, 'previous': new.previous})
        with open(tmp, 'w', encoding='utf-8') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        fsync_dir(self.root)
        self.state, self.state_ok = new, True

    # -- generations ---------------------------------------------------------------------
    def read_manifest(self, gid: str) -> Manifest:
        try:
            with open(os.path.join(self.generation_dir(gid), 'manifest.json'), encoding='utf-8') as f:
                m = json.load(f)
            if m.get('format') != FORMAT or m.get('id') != gid:
                raise ValueError('manifest does not describe this generation')
            files = tuple(FileEntry(e['name'], int(e['size']), str(e['sha256']), e.get('duration'))
                          for e in m['files'])
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            raise CacheError(f'manifest unusable: {e}')
        return Manifest(gid, files)

    def check_generation(self, gid: str, checksums: bool = False) -> list[str]:
        """Return the problems that make a generation unusable (empty list = usable).

        Always checks manifest, presence, regular-file type, exact size and absence of strays;
        with `checksums` also re-hashes content. Does not decode audio (done once at import).
        """
        try:
            man = self.read_manifest(gid)
        except CacheError as e:
            return [str(e)]
        if not man.files:
            return ['manifest lists no files']
        audio = self.audio_dir(gid)
        problems = []
        try:
            present = set(os.listdir(audio))
        except OSError as e:
            return [f'audio directory unreadable: {e.strerror or e}']
        for f in man.files:
            p = os.path.join(audio, f.name)
            try:
                st = os.lstat(p)
            except OSError:
                problems.append(f'missing file {f.name}')
                continue
            if not stat.S_ISREG(st.st_mode):
                problems.append(f'{f.name} is not a regular file')
            elif st.st_size != f.size:
                problems.append(f'{f.name} has size {st.st_size}, expected {f.size}')
            elif checksums:
                try:
                    if sha256_file(p) != f.sha256:
                        problems.append(f'{f.name} checksum mismatch')
                except OSError as e:
                    problems.append(f'{f.name} unreadable: {e.strerror or e}')
        extra = present - {f.name for f in man.files}
        if extra:
            problems.append(f'unexpected files: {sorted(extra)[:3]}')
        return problems

    def load_discovery(self, gid: str) -> Discovery:
        """The committed setlist as a Discovery, via the same M1 discovery/ordering as every source."""
        from dataclasses import replace
        man = self.read_manifest(gid)
        d = discover(self.audio_dir(gid), self.formats)
        if [c.filename for c in d.cues] != [f.name for f in man.files]:
            raise CacheError(f'generation {gid[:12]} does not resolve to the manifest sequence')
        dur = {f.name: f.duration for f in man.files}
        return replace(d, cues=tuple(replace(c, duration=dur[c.filename]) for c in d.cues))

    # -- transactions ----------------------------------------------------------------------
    def begin(self) -> 'Transaction':
        txid = 'tx-' + secrets.token_hex(8)
        d = os.path.join(self.stage_root, txid)
        os.mkdir(d, 0o700)
        os.mkdir(os.path.join(d, 'audio'), 0o700)
        self._live.add(txid)
        return Transaction(txid, d, os.path.join(d, 'audio'))

    def abort(self, tx: 'Transaction') -> None:
        self._live.discard(tx.id)
        self._remove(self.stage_root, tx.id, TX_RE)

    def write_manifest(self, tx: 'Transaction', man: Manifest) -> None:
        data = json.dumps({'format': FORMAT, 'id': man.id, 'files': [
            {'name': f.name, 'size': f.size, 'sha256': f.sha256, 'duration': f.duration} for f in man.files]})
        with open(os.path.join(tx.dir, 'manifest.json'), 'w', encoding='utf-8') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        fsync_dir(tx.audio)
        fsync_dir(tx.dir)

    def commit(self, tx: 'Transaction', man: Manifest) -> State:
        """Publish a fully staged and validated candidate and make it ACTIVE.

        Steps (each recoverable, see ADR 0006): write manifest -> rename staging dir into
        generations/ -> atomically replace state.json -> (caller) cleanup. The previous active
        generation stays usable until state.json is replaced.
        """
        self.write_manifest(tx, man)
        self.fault('before_publish')
        dest = self.generation_dir(man.id)
        if os.path.exists(dest):                       # same content already present but unreferenced
            self._remove(self.gen_root, man.id, ID_RE)
        os.rename(tx.dir, dest)
        fsync_dir(self.gen_root)
        self._live.discard(tx.id)
        self.fault('after_publish')
        st = self.state
        new = State(man.id, st.active if self.policy.retain_previous and st.active != man.id else None, st.seq + 1)
        self.fault('before_state_commit')
        self._commit(new)
        self.fault('after_state_commit')
        logs.event(logging.INFO, 'cache_committed', active=new.active, previous=new.previous, seq=new.seq)
        return new

    def promote_previous(self) -> State:
        """Swap previous and active (a candidate identical to the previous generation needs no copy)."""
        st = self.state
        if not st.previous:
            raise CacheError('no previous generation')
        new = State(st.previous, st.active if self.policy.retain_previous else None, st.seq + 1)
        self.fault('before_state_commit')
        self._commit(new)
        self.fault('after_state_commit')
        logs.event(logging.INFO, 'cache_committed', active=new.active, previous=new.previous, seq=new.seq, reused=True)
        return new

    # -- budget -----------------------------------------------------------------------------
    def _admit_measurement(self) -> str | None:
        """Storage admission for ONE loudness record write (ADR 0022, F05): None when it is allowed, else why not.
        Budgeted as three allocation blocks (the temporary file, the replaced record, a directory block) and held
        to the same two limits as an import: the configured maximum and the free-space reserve. Nothing is ever
        reclaimed or evicted to make room for optional metadata; the caller keeps the result in memory instead."""
        need = MEASUREMENT_ALLOC
        try:
            usage, free = self.usage(), self.free_bytes()
        except OSError as e:
            return f'storage state unreadable: {e.strerror or e}'
        why = limit_shortfalls(usage, free, need, self.policy.max_total_bytes, self.policy.min_free_bytes)
        return why[0] if why else None

    def reserve(self, need: int, protected=()) -> dict:
        """Make room for a candidate costing `need` allocated bytes, or raise CacheFull.

        Reclamation order (docs/REQUIREMENTS.md): abandoned staging, obsolete generations, then
        the previous generation. The active generation and `protected` ids are never touched.
        """
        def short() -> list[str]:
            return limit_shortfalls(self.usage(), self.free_bytes(), need, self.policy.max_total_bytes,
                                    self.policy.min_free_bytes)
        steps = (('abandoned staging', lambda: self._reclaim_staging()),
                 ('obsolete generations', lambda: self._reclaim_generations(protected)),
                 ('previous generation', lambda: self._evict_previous(protected)))
        reasons = short()
        tried = []
        for name, fn in steps:
            if not reasons:
                break
            if fn():
                tried.append(name)
            reasons = short()
        info = {'need': need, 'usage': self.usage(), 'free': self.free_bytes(), 'reclaimed': tried,
                'max_total': self.policy.max_total_bytes, 'min_free': self.policy.min_free_bytes}
        if reasons:
            logs.event(logging.ERROR, 'import_rejected_capacity', reasons=reasons, **info)
            raise CacheFull('insufficient storage: ' + '; '.join(reasons)
                            + (f' (reclaimed: {", ".join(tried)})' if tried else ' (nothing safe left to reclaim)'))
        logs.event(logging.INFO, 'storage_budget', **info)
        return info

    def check_headroom(self, remaining: int) -> None:
        """Called while copying: the free-space reserve must hold for what is still to be written."""
        free = self.free_bytes()
        if free - remaining < self.policy.min_free_bytes:
            raise CacheFull(f'free space fell to {free} bytes with {remaining} bytes still to copy; '
                            f'reserve of {self.policy.min_free_bytes} bytes would be breached')

    # -- cleanup ------------------------------------------------------------------------------
    def cleanup(self, protected=(), keep_digests=()) -> Report:
        """Reclaim staging, obsolete generations and loudness records nothing retained references.
        `keep_digests` names asset contents of a candidate that is not a generation yet (a pending setlist)."""
        report = Report()
        if not self.state_ok:
            report.warnings.append('cleanup skipped: committed state not trusted')
            return report
        self._cleanup_into(report, protected, keep_digests)
        return report

    def _cleanup_into(self, report: Report, protected, keep_digests=()) -> None:
        n = len(report.actions)
        self._reclaim_staging(report)
        self.fault('during_cleanup')
        self._reclaim_generations(protected, report)
        self._reclaim_measurements(protected, keep_digests, report)
        for a in report.actions[n:]:
            logs.event(logging.INFO, 'cache_cleanup', action=a)
        for w in report.warnings:
            if 'cleanup' in w:
                logs.event(logging.WARNING, 'cache_cleanup_failed', detail=w)

    def _reclaim_staging(self, report: Report | None = None) -> bool:
        did = False
        for n in sorted(os.listdir(self.stage_root)):
            if TX_RE.match(n) and n not in self._live:
                did |= self._remove(self.stage_root, n, TX_RE, report, 'abandoned staging')
        return did

    def _reclaim_generations(self, protected, report: Report | None = None) -> bool:
        keep = {self.state.active, self.state.previous, *protected}
        did = False
        for n in sorted(os.listdir(self.gen_root)):
            if ID_RE.match(n) and n not in keep:
                did |= self._remove(self.gen_root, n, ID_RE, report, 'obsolete generation')
        return did

    def referenced_digests(self, protected=()) -> set[str] | None:
        """Content digests of every retained generation (active, previous, protected); None when any of them
        cannot be read, so that nothing is ever pruned on incomplete knowledge."""
        out: set[str] = set()
        for gid in {self.state.active, self.state.previous, *protected} - {None}:
            try:
                out.update(f.sha256 for f in self.read_manifest(gid).files)
            except CacheError:
                return None
        return out

    def _reclaim_measurements(self, protected, keep_digests, report: Report | None = None) -> None:
        refs = self.referenced_digests(protected)
        if refs is None:
            if report is not None:
                report.warnings.append('cleanup kept loudness records: a retained manifest is unreadable')
            return
        try:
            gone = self.measurements.prune(refs | set(keep_digests))
        except OSError as e:
            if report is not None:
                report.warnings.append(f'cleanup could not list loudness records: {e.strerror or e}; will retry later')
            return
        if gone and report is not None:
            report.actions.append(f'removed {len(gone)} unreferenced loudness record(s)')

    def _evict_previous(self, protected) -> bool:
        st = self.state
        if not st.previous or st.previous in protected:
            return False
        gone = st.previous
        self._commit(State(st.active, None, st.seq + 1))   # unreference first, then delete
        logs.event(logging.WARNING, 'cache_evict_previous', generation=gone)
        self._remove(self.gen_root, gone, ID_RE)
        return True

    def _remove(self, base: str, name: str, pattern, report: Report | None = None, what: str = '') -> bool:
        """Delete one managed directory. Names are validated and the parent must be the managed
        directory itself (not a link to elsewhere); symbolic links inside are unlinked, never followed."""
        path = os.path.join(base, name)
        try:
            if os.path.basename(name) != name or not pattern.match(name) or os.path.realpath(base) != os.path.join(os.path.realpath(self.root), os.path.basename(base)):
                raise CacheError(f'refusing to delete unmanaged path {path}')
            if os.path.islink(path):
                os.unlink(path)
            elif os.path.lexists(path):
                _rmtree(path)
            if report is not None:
                report.actions.append(f'removed {what} {name[:19]}')
            return True
        except (OSError, CacheError) as e:
            msg = f'cleanup could not remove {name[:19]}: {getattr(e, "strerror", None) or e}; will retry later'
            if report is not None:
                report.warnings.append(msg)
            logs.event(logging.WARNING, 'cache_cleanup_failed', detail=msg)
            return False

    # -- diagnostics ------------------------------------------------------------------------------
    def status(self) -> dict:
        return {'active': self.state.active, 'previous': self.state.previous, 'usage': self.usage(),
                'max_total': self.policy.max_total_bytes, 'free': self.safe_free()}


@dataclass(frozen=True)
class Transaction:
    id: str
    dir: str
    audio: str


def is_nospace(e: OSError) -> bool:
    return e.errno in (errno.ENOSPC, errno.EDQUOT)
