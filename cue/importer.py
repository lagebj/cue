"""Transactional import of one source directory into the cache (ADR 0006, 0007).

Stages: discover -> inspect -> order (cue.setlist) -> fingerprint (SHA-256 of names, sequence and
content) -> duplicate check -> capacity assessment/reclamation -> stage -> copy -> verify -> validate
(cue.validate on the STAGED copy) -> ready. A ready candidate stays in staging until activation
(`activate`), which is the only point that changes the committed state. The source is only ever read.
"""
import hashlib
import json
import logging
import os
import stat
import threading
import time
from dataclasses import dataclass, replace

from . import logs
from .cache import CacheError, CacheFull, CacheStore, FileEntry, Manifest, Transaction, estimate_cost, is_nospace
from .measurements import settled_signature, signature
from .normalization import Asset, GainPlan
from .setlist import Discovery, discover
from .status import ImportStatus
from .validate import Validator, validate_discovery

CHUNK = 1 << 20
HEADROOM_EVERY = 16  # chunks between free-space checks while copying


class Cancelled(Exception):
    pass


class ImportFailure(Exception):
    pass


class PolicyRefused(ImportFailure):
    """The enabled level policy cannot be satisfied by this candidate (ADR 0022): it is never activated."""

    def __init__(self, plan):
        self.plan = plan
        super().__init__('activation refused by the level policy: ' + plan.refusal())


class Control:
    """Cancellation, deadline, source liveness and the playback gate for one import."""

    def __init__(self, cancel: threading.Event | None = None, timeout: float | None = None,
                 alive=None, idle=None, poll: float = 0.1, on_wait=None):
        self.cancel = cancel or threading.Event()
        self.deadline = time.monotonic() + timeout if timeout else None
        self.alive = alive or (lambda: True)
        self.idle = idle or (lambda: True)
        self.poll = poll
        self.on_wait = on_wait
        self.deferred = False  # True if work ever had to wait for playback to be idle

    def check(self) -> None:
        if self.cancel.is_set():
            raise Cancelled('import cancelled')
        if not self.alive():
            raise Cancelled('source removed during import')
        if self.deadline and time.monotonic() > self.deadline:
            raise ImportFailure('import timed out')

    def stop_reason(self) -> str | None:
        """Why work should stop now, without raising (for a subprocess supervisor); None: carry on."""
        if self.cancel.is_set():
            return 'import cancelled'
        if not self.alive():
            return 'source removed during import'
        if self.deadline and time.monotonic() > self.deadline:
            return 'import timed out'
        return None

    def gate(self) -> None:
        """Block while playback is active so import I/O and CPU never compete with a live cue."""
        self.check()
        while not self.idle():
            if not self.deferred:
                self.deferred = True
                logs.event(logging.INFO, 'import_waiting_for_idle')
                if self.on_wait:
                    self.on_wait()
            self.cancel.wait(self.poll)
            self.check()


@dataclass(frozen=True)
class Candidate:
    id: str
    discovery: Discovery            # paths already point at the final generation directory
    manifest: Manifest | None
    tx: Transaction | None          # None when an existing previous generation is reused
    total_bytes: int
    reuse_previous: bool = False
    plan: GainPlan | None = None    # gains pinned to this candidate (None: normalisation off)


@dataclass(frozen=True)
class ImportResult:
    outcome: str                    # ready | unchanged | empty | failed | cancelled
    reason: str | None = None
    candidate: Candidate | None = None
    fingerprint: str | None = None
    deferred: bool = False
    warnings: tuple[str, ...] = ()
    plan: GainPlan | None = None    # the gain plan: a refused candidate's, or the active setlist's when unchanged


def _open_source(path: str):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, 'O_CLOEXEC', 0))
    f = os.fdopen(fd, 'rb')
    if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
        f.close()
        raise ImportFailure(f'{os.path.basename(path)} is not a regular file')
    return f


def fingerprint(entries: list[tuple[str, int, str]]) -> str:
    """Content identity: ordered (filename, size, SHA-256). Labels, device ids and timestamps are excluded."""
    blob = json.dumps(['cue-setlist-v1', entries], separators=(',', ':'), ensure_ascii=True)
    return hashlib.sha256(blob.encode('ascii')).hexdigest()


class Importer:
    def __init__(self, store: CacheStore, validator: Validator, formats, on_status=None, fault=None, planner=None):
        self.store, self.validator, self.formats = store, validator, formats
        self.planner = planner      # GainPlanner when a level policy is enabled; None: no analysis of any kind
        self.on_status = on_status or (lambda s: None)
        self.fault = fault or (lambda n: None)
        self._busy = threading.Lock()
        self._last_emit = 0.0

    def _emit(self, state, **kw) -> None:
        self.on_status(ImportStatus(state, **kw))

    def _progress(self, state, done, total, current) -> None:
        now = time.monotonic()
        if now - self._last_emit >= 0.25 or done >= total:
            self._last_emit = now
            self._emit(state, done=done, total=total, current=current)

    def run(self, root: str, control: Control | None = None, protected=()) -> ImportResult:
        control = control or Control()
        control.on_wait = control.on_wait or (lambda: self._emit('waiting', detail='playback is active; import paused'))
        if not self._busy.acquire(blocking=False):
            return ImportResult('failed', 'another import is already in progress')
        txs: list[Transaction] = []
        try:
            return self._pipeline(root, control, protected, txs)
        except (Cancelled, ImportFailure, CacheFull, CacheError, OSError) as e:  # Crash (BaseException) is not caught
            for t in txs:
                self.store.abort(t)
            if isinstance(e, Cancelled):
                res = ImportResult('cancelled', str(e))
            elif isinstance(e, (ImportFailure, CacheFull)):
                res = ImportResult('failed', str(e), plan=getattr(e, 'plan', None))
            else:
                res = ImportResult('failed', f'storage error: {getattr(e, "strerror", None) or e}')
        finally:
            self._busy.release()
        res = replace(res, deferred=control.deferred)
        logs.event(logging.WARNING, 'import_' + res.outcome, reason=res.reason)
        return res

    # ------------------------------------------------------------------
    def _pipeline(self, root, control, protected, txs):
        control.gate()
        self._emit('scanning')
        try:
            d = discover(root, self.formats)
        except OSError as e:
            raise ImportFailure(f'cannot read source: {e.strerror or e}')
        for w in d.warnings:
            logs.event(logging.WARNING, 'setlist_warning', detail=w)
        if not d.cues:
            logs.event(logging.WARNING, 'import_empty')
            return ImportResult('empty', 'no supported audio files in the source root', deferred=control.deferred)
        sizes = []
        for c in d.cues:  # candidate inspection: sizes only; nothing is read yet
            try:
                sizes.append(os.lstat(c.path).st_size)
            except OSError as e:
                raise ImportFailure(f'cannot inspect {c.filename}: {e.strerror or e}')
        total = sum(sizes)
        limit = self.store.policy.max_setlist_bytes
        if total > limit:
            raise ImportFailure(f'setlist is {total} bytes, over the {limit} byte per-setlist limit')

        # content identification (one read pass of the source)
        self._emit('fingerprinting', total=total)
        digests, done = [], 0
        for c, size in zip(d.cues, sizes):
            control.gate()
            digests.append(self._digest(c.path, size, control, lambda n, c=c: self._progress('fingerprinting', done + n, total, c.filename)))
            done += size
        fp = fingerprint([[c.filename, s, h] for c, s, h in zip(d.cues, sizes, digests)])
        logs.event(logging.INFO, 'import_fingerprint', fingerprint=fp, cues=len(d.cues), bytes=total)

        st = self.store.state
        if fp == st.active and not self.store.check_generation(fp):
            logs.event(logging.INFO, 'import_duplicate_suppressed', fingerprint=fp, matches='active')
            # same content, but the level policy may differ from the one the active gains were made under. The
            # size-only check above does not prove the cached bytes, so the planner hashes them (not `verified`).
            plan = self._plan(fp, self.store.audio_dir(fp), zip([c.filename for c in d.cues], digests), control)
            return ImportResult('unchanged', 'identical to the active setlist', fingerprint=fp,
                                deferred=control.deferred, warnings=d.warnings, plan=plan)
        adir = self.store.audio_dir(fp)
        pre = ({c.filename: self._baseline(os.path.join(adir, c.filename), control) for c in d.cues}
               if fp == st.previous and self.planner is not None else {})
        if fp == st.previous and not self.store.check_generation(fp, checksums=True):
            disc = self.store.load_discovery(fp)
            logs.event(logging.INFO, 'import_reuses_previous', fingerprint=fp)
            # check_generation(checksums=True) just hashed these bytes. Only a file whose signature is the same
            # before and after that hashing is vouched for; any other is left for the planner to hash itself.
            plan = self._plan(fp, adir, zip([c.filename for c in d.cues], digests), control,
                              {n: sg for n, (sg, ok) in pre.items()
                               if ok and sg is not None and signature(os.path.join(adir, n)) == sg})
            if plan is not None and not plan.satisfied:
                raise PolicyRefused(plan)
            return ImportResult('ready', None, Candidate(fp, disc, None, None, total, True, plan), fp,
                                control.deferred, d.warnings)

        self._emit('reserving', total=total)
        self.store.reserve(estimate_cost(sizes), protected)
        self.fault('before_staging')
        tx = self.store.begin()
        txs.append(tx)
        logs.event(logging.INFO, 'import_staging', transaction=tx.id, fingerprint=fp)

        copied = 0
        for i, (c, size, want) in enumerate(zip(d.cues, sizes, digests)):
            control.gate()
            self.store.check_headroom(total - copied)
            self._copy(c.path, os.path.join(tx.audio, c.filename), size, want, total - copied, control,
                       lambda n, c=c: self._progress('copying', copied + n, total, c.filename))
            copied += size
            if i == 0:
                self.fault('during_copy')
        self.fault('after_copy')

        self._emit('verifying', total=total)
        done, sigs = 0, {}
        for c, size, want in zip(d.cues, sizes, digests):
            control.gate()
            staged_path = os.path.join(tx.audio, c.filename)
            before, trusted = None, False
            if self.planner is not None:       # level policy only: with it off this is exactly the V1 verification
                before, trusted = self._baseline(staged_path, control)  # the identity of the bytes ABOUT to be hashed
            if self._digest(staged_path, size, control, None, advise=True) != want:
                raise ImportFailure(f'integrity check failed for staged {c.filename}')
            if self.planner is not None:
                if before is None or signature(staged_path) != before:  # rewritten while hashed: nothing is vouched for
                    raise ImportFailure(f'staged {c.filename} changed during verification')
                if trusted:                                          # an untrusted baseline is hashed again by the planner
                    sigs[c.filename] = before                        # exactly the bytes that were hashed
            done += size
            self._progress('verifying', done, total, c.filename)

        self._emit('validating', total=len(d.cues))
        staged = discover(tx.audio, self.formats)
        if [c.filename for c in staged.cues] != [c.filename for c in d.cues]:
            raise ImportFailure('staged files do not resolve to the source sequence')
        gate = _GatedValidator(self.validator, control, lambda n, name: self._progress('validating', n, len(d.cues), name))
        valid, results = validate_discovery(staged, gate)
        if valid is None:
            bad = [r for r in results if not r.ok]
            for r in bad:   # the decoder's own text can name internal paths: it goes to the journal only
                logs.event(logging.ERROR, 'audio_invalid', filename=r.filename, detail=r.problem)
            shown = ', '.join(r.filename for r in bad[:3]) + (f' and {len(bad) - 3} more' if len(bad) > 3 else '')
            raise ImportFailure(f'audio validation failed: {shown} (details in the journal)')
        self.fault('after_validation')
        plan = self._plan(fp, tx.audio, zip([c.filename for c in valid.cues], digests), control, sigs)
        if plan is not None and not plan.satisfied:
            raise PolicyRefused(plan)       # never activated, never at silent unity; the active setlist is untouched
        control.check()                     # cancelled, removed or timed out meanwhile: nothing is admitted

        final = self.store.audio_dir(fp)
        cues = tuple(replace(c, path=os.path.join(final, c.filename)) for c in valid.cues)
        man = Manifest(fp, tuple(FileEntry(c.filename, s, h, c.duration) for c, s, h in zip(cues, sizes, digests)))
        disc = Discovery(final, cues, d.warnings, d.ignored)
        logs.event(logging.INFO, 'import_ready', transaction=tx.id, fingerprint=fp, cues=len(cues))
        txs.clear()   # ownership passes to the Candidate
        return ImportResult('ready', None, Candidate(fp, disc, man, tx, total, False, plan), fp, control.deferred,
                            d.warnings)

    # ------------------------------------------------------------------
    @staticmethod
    def _baseline(path, control):
        """(signature, trusted) for the planner's identity hand-over; the settling wait is bounded, ends at once on
        cancellation and honours the import deadline."""
        out = settled_signature(path, lambda secs: control.cancel.wait(secs))
        control.check()
        return out

    def _plan(self, fp, audio_dir, named_digests, control, verified=None):
        """The gain plan of the files in `audio_dir`. `verified` maps a filename to the stat signature of bytes
        this import has just hashed against their digests (staged files, a checksum-verified previous generation);
        the planner then skips hashing those again as long as the signature is unchanged. Otherwise the planner establishes the
        identity itself. None when no level policy is enabled: then nothing is measured, read or stored."""
        if self.planner is None:
            return None
        assets = []
        for n, h in named_digests:
            p = os.path.join(audio_dir, n)
            sig = (verified or {}).get(n)
            assets.append(Asset(n, p, h, sig is not None, sig))
        return self.planner.plan(fp, assets, control)

    def _digest(self, path, size, control, progress, advise=False) -> str:
        h, n = hashlib.sha256(), 0
        try:
            with (_open_source(path) if not advise else open(path, 'rb')) as f:
                if advise:
                    _drop_cache(f.fileno())
                while block := f.read(CHUNK):
                    h.update(block)
                    n += len(block)
                    control.check()
                    if progress:
                        progress(n)
        except OSError as e:
            raise ImportFailure(f'cannot read {os.path.basename(path)}: {e.strerror or e}')
        if n != size:
            raise ImportFailure(f'{os.path.basename(path)} changed size during import ({size} -> {n} bytes)')
        return h.hexdigest()

    def _copy(self, src, dst, size, want, remaining, control, progress) -> None:
        h, n, chunks = hashlib.sha256(), 0, 0
        try:
            fin = _open_source(src)
        except OSError as e:
            raise ImportFailure(f'cannot open {os.path.basename(src)}: {e.strerror or e}')
        with fin:
            fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_CLOEXEC', 0), 0o600)
            with os.fdopen(fd, 'wb') as fout:
                while True:
                    try:
                        block = fin.read(CHUNK)
                    except OSError as e:
                        raise ImportFailure(f'cannot read {os.path.basename(src)}: {e.strerror or e}')
                    if not block:
                        break
                    h.update(block)
                    n += len(block)
                    if n > size:
                        raise ImportFailure(f'{os.path.basename(src)} grew during import')
                    try:
                        fout.write(block)
                    except OSError as e:
                        if is_nospace(e):
                            raise ImportFailure(f'storage full while copying {os.path.basename(src)}')
                        raise
                    chunks += 1
                    if chunks % HEADROOM_EVERY == 0:
                        self.store.check_headroom(remaining - n)
                    control.check()
                    progress(n)
                try:
                    fout.flush()
                    os.fsync(fout.fileno())
                except OSError as e:
                    if is_nospace(e):
                        raise ImportFailure(f'storage full while copying {os.path.basename(src)}')
                    raise
                _drop_cache(fout.fileno())
        if n != size or h.hexdigest() != want:
            raise ImportFailure(f'{os.path.basename(src)} was modified during import')

    # ------------------------------------------------------------------
    def activate(self, cand: Candidate) -> Discovery:
        """Commit a ready candidate (publish + atomic state replacement). Caller holds the playback lock."""
        if cand.reuse_previous:
            self.store.promote_previous()
        else:
            self.store.commit(cand.tx, cand.manifest)
        return cand.discovery

    def discard(self, cand: Candidate) -> None:
        if cand.tx:
            self.store.abort(cand.tx)


class _GatedValidator:
    def __init__(self, inner: Validator, control: Control, progress):
        self.inner, self.control, self.progress, self.n = inner, control, progress, 0

    def validate(self, cue):
        self.control.gate()
        r = self.inner.validate(cue)
        self.n += 1
        self.progress(self.n, cue.filename)
        return r


def _drop_cache(fd: int) -> None:
    """Best effort: evict page cache so the verification pass reads the device, not memory."""
    try:
        os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
    except (AttributeError, OSError):
        pass
