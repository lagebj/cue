"""Export: write one archive to a selected writable medium as a bounded, verified, transactional stream (ADR 0037, ADR 0031).

Transaction (every step names a fault boundary a test can kill or fail):

  1. resolve the exact immutable source (done by the caller: `ExportSource`) and refuse a name that already exists;
  2. admit: the medium's MEASURED free space against the whole archive including per-chunk and manifest overhead;
  3. create `<name>.partial` (visibly incomplete; never a valid archive) and stream each asset ONCE in bounded blocks into
     chunk files of at most `chunk_size` (never above the medium's file-size limit), hashing the local bytes as they go:
     a local source that does not match its identity refuses the export. No local temporary copy of the archive;
  4. write `manifest.json`; synchronise every directory;
  5. READ BACK every chunk and every whole asset from the medium and validate the manifest from the medium;
  6. write and synchronise `COMPLETE` (holds the manifest digest) - last;
  7. rename `<name>.partial` to `<name>` without overwriting, and synchronise the parent.

Only after step 7 does an archive exist under its final name. Any failure leaves only the visibly incomplete `.partial` (it
is reported by name so an operator or a later explicit action can deal with it); nothing unknown on the medium is ever
removed; local content is never modified. Cancellation, removal, ENOSPC, short writes and verification failures are
distinguished by stable code."""
import errno
import hashlib
import os
import stat
from dataclasses import dataclass
from typing import Callable, Mapping

from ..domain import capabilities as CAP
from ..domain import manifest as M
from ..domain import reconstruction as RC
from ..store import fsio
from . import capacity as CAP_
from . import reader
from . import schema as A
from . import timing_block as TB
from .schema import ArchiveError, bad

NOFOLLOW = getattr(os, 'O_NOFOLLOW', 0)


@dataclass(frozen=True)
class ExportSource:
    """An exact immutable selection ready to write. `sizes` maps each digest of the closure to its byte size; `open(digest)`
    returns a read-only binary stream of the LOCAL bytes (the store's object, or a USB-only published file read without
    modifying its device)."""
    profile: str
    scope: str
    setlist_id: str | None
    library: object
    songs: tuple                      # schema.SongOut
    sizes: Mapping
    open: Callable
    gains: Mapping = None
    creative: Mapping = None
    reserved: Mapping = None
    required: tuple = ()
    version: str = '1'
    build: object = None                # schema.BuildInfo of the published build exported (F03), or None
    stated: tuple | None = None         # prospective format 2 only (T5): the names STATED or INHERITED (`capabilities.stated`); None = not known
    timing: object = None               # `archive.reconstruction.ExportTiming` of an export with ACTUAL timing content, else None (T4: identity only; T5 writes it)

    def closure(self) -> tuple:
        return tuple(sorted({d for s in self.songs for d in s.assets}))

    @property
    def format(self) -> int:
        return format_of(self)


class Unrepresentable(ValueError):
    """No archive representation can carry this export faithfully (D-T5-7, F13). Raised by `format_of`; the backup service refuses before anything is written."""


def build_semantics_differ(source: 'ExportSource') -> bool:
    """F13: an archive has two capability scopes. What restoring EVERYTHING it carries needs (`required`, `reserved`: derived from every revision it holds,
    stated or inherited provenance, the timing dependency) and what the immutable published performance inside it requires (`build`). A format 1 archive has
    ONE list, which a restore applies to the build; so the two scopes can share it only when they are the same. This is the one authoritative comparison,
    from the content of the export and nothing else, and it names no particular capability."""
    b = source.build
    if b is None or b.required is None or source.profile != 'full':
        return False                 # a Performance archive carries nothing but the performance: its one list IS the performance's requirement
    return set(source.required or A.required_capabilities(source.library)) != set(b.required) or dict(source.reserved or {}) != dict(b.reserved or {})


def format_of(source: 'ExportSource') -> int:
    """THE lowest-compatible-format rule (ADR 0043 section 4.3, D-T5-7), from the AUTHORITATIVE content of the export and from nothing else: format 2 exactly
    when the export carries timing records, pins, a coverage scope or independently retained provenance, or when the published performance it carries has
    semantics that differ from what the archive as a whole requires (F13: format 2 states them separately); otherwise format 1, byte for byte as V4.3
    wrote it, whatever the store's own format is. An opaque legacy `adaptive_timing` declaration is not timing content and never makes a format 2 archive.
    An export that format 1 cannot carry faithfully and that has no format 2 representation (`timing` is None) is `Unrepresentable`, never silently
    written as format 1."""
    t = source.timing
    distinct = build_semantics_differ(source)
    if t is None:
        if distinct:
            raise Unrepresentable('the published performance has capability semantics that differ from what the archive carrying it requires')
        return A.FORMAT
    held = any(ts is not None and not ts.empty for ts in t.songs.values())
    independent = any(n or r for n, r in (t.provenance or {}).values())      # D-T5-5: independently retained song provenance exists in format 2 only
    if held and any(getattr(ts, 'lineage', None) is not None for ts in t.songs.values()):
        return A.FORMAT_LINEAGE          # ADR 0046: ONLY an export that carries a lineage with gaps; everything else is byte-identical to before
    return A.FORMAT_TIMING if held or t.pins or t.scope or independent or distinct else A.FORMAT


@dataclass(frozen=True)
class ExportResult:
    name: str
    manifest_sha256: str
    manifest_bytes: int
    exported_bytes: int
    assets: int
    chunks: int
    closure: tuple
    format: int = A.FORMAT


def estimate(source: ExportSource, chunk_size: int, allocation=None) -> dict:
    """What the medium must hold, ALLOCATION-AWARE (`archive.capacity`): every chunk file, timing document, the manifest and the completion marker
    rounded up to the destination's allocation unit, plus directories and slack. `allocation` is the confirmed `capacity.Allocation`; None is the
    documented conservative assumption, never a small default. Pure."""
    closure = source.closure()
    sizes = {d: source.sizes[d] for d in closure}
    return CAP_.estimate(sizes, chunk_size, manifest_bytes(source, chunk_size), allocation or CAP_.resolve(None))


def manifest_bytes(source: ExportSource, chunk_size: int) -> int:
    """The serialised length of the manifest that will be written for `source`, measured on the actual document and with the exact arithmetic of the
    chunk lists (`viability.chunk_list_bytes`), never assumed."""
    from . import viability as VB
    closure = source.closure()
    doc = manifest_document(source, {d: {'size': source.sizes[d], 'chunks': []} for d in closure}, '0' * 8 + '-0000-4000-8000-' + '0' * 12,
                            '2000-01-01T00:00:00Z', 'unreliable')
    return len(fsio.dumps(doc)) + sum(VB.chunk_list_bytes(source.sizes[d], chunk_size) for d in closure)


def effective_chunk_size(target, requested: int) -> int:
    limit = getattr(target, 'max_file_bytes', None)
    size = min(int(requested), A.CHUNK_MAX, int(limit) if limit else A.CHUNK_MAX)
    if size < 1:
        raise bad(A.TARGET_INSUFFICIENT, 'the medium cannot hold a file of useful size')
    return size


def _map_oserror(e: OSError, target, stage: str, partial) -> ArchiveError:
    if fsio.is_nospace(e):
        return ArchiveError(A.TARGET_FULL, 'the medium is full', stage=stage, partial=partial)
    if e.errno in (errno.EROFS, errno.EACCES, errno.EPERM):
        return ArchiveError(A.TARGET_NOT_WRITABLE, 'the medium is not writable', stage=stage, partial=partial)
    try:
        gone = not target.still_present(fresh=True)
    except Exception:
        gone = True
    if gone or e.errno in (errno.ENODEV, errno.ENXIO, errno.ESHUTDOWN, errno.ENOMEDIUM):
        return ArchiveError(A.TARGET_REMOVED, 'the medium is no longer present', stage=stage, partial=partial)
    return ArchiveError(A.IO_FAILED, f'the medium reported an error: {e.strerror or e}', stage=stage, partial=partial)


def _build_caps(build) -> dict:
    """Format 2 (T5 F02): the capability semantics of the immutable published performance itself, never inferred from the archive's aggregate."""
    if build.required is None or build.stated is None:
        raise ValueError('a format 2 archive of a published build must state the performance\'s own capability semantics')
    return {'required': sorted(build.required), 'stated': sorted(build.stated), 'reserved': {k: build.reserved[k] for k in sorted(build.reserved or {})}}


def manifest_document(source: ExportSource, assets: dict, export_id: str, created, clock) -> dict:
    songs = []
    for s in source.songs:
        songs.append({'song_id': s.song_id, 'label': s.label, 'revision_id': s.revision_id,
                      'revision_index': s.revision_index, 'assets': list(s.assets)})
    closure = list(source.closure())
    fmt = format_of(source)
    required = list(source.required or A.required_capabilities(source.library))
    caps = {'required': required, 'reserved': dict(source.reserved or {})}
    extra = {}
    if fmt in A.TIMING_FORMATS:
        # D-T4-2: stated or inherited names and the names derived from the timing dependency are kept apart; adaptive_timing is DERIVED only
        if CAP.ADAPTIVE_TIMING not in required:
            required = sorted(set(required) | {CAP.ADAPTIVE_TIMING})
        caps = {'required': required, 'stated': sorted(source.stated or ()), 'reserved': dict(source.reserved or {}),
                'songs': {sid: {'required': sorted(n), 'reserved': {k: r[k] for k in sorted(r)}}
                          for sid, (n, r) in sorted((source.timing.provenance or {}).items()) if n or r}}
        t = source.timing
        songs_t = {sid: ts for sid, ts in t.songs.items() if ts is not None and not ts.empty}
        extra = {'timing': TB.block(songs_t, [(p.song_id, p.revision_id, p.revision_digest) for p in RC.declared_pins(t.pins)]),
                 'coverage': TB.coverage_block(t.scope) if source.profile == 'full' else None}
    return {'format': fmt, 'kind': A.KIND, 'profile': source.profile, **extra,
            'export': {'id': export_id, 'created': created, 'clock': clock},
            'writer': {'application': A.APPLICATION, 'version': source.version},
            'scope': {'kind': source.scope, 'setlist_id': source.setlist_id},
            'library': M.dump_manifest(source.library), 'songs': songs,
            'gains': {k: dict(v) for k, v in (source.gains or {}).items()},
            'capabilities': caps,
            'creative': dict(source.creative or {}),
            'assets': assets,
            'build': None if source.build is None else {
                'build_id': source.build.build_id, 'setlist_id': source.build.setlist_id,
                'library_generation': source.build.library_generation, 'policy': dict(source.build.policy),
                'entries': [list(e) for e in source.build.entries],
                **(_build_caps(source.build) if fmt in A.TIMING_FORMATS else {})},
            'receipt': {'export_id': export_id, 'profile': source.profile,
                        'songs': {s.song_id: s.revision_index for s in source.songs}, 'closure': closure}}


def payload_tree(archive_dir) -> dict:
    """Bounded metadata of the whole payload tree (`assets/`, nested directories and every chunk file), read without following
    links: relative path -> (kind, device, inode, size, mtime, ctime). A removed, truncated, replaced or rewritten chunk, a
    replaced nested or top directory, or an added entry changes it. Metadata, not a second read of the audio: it is taken
    BEFORE the chunk verification and compared after it, so a payload that changed after it was verified cannot be accepted
    by a baseline taken later (P01)."""
    out = {}
    base = os.path.join(archive_dir, A.ASSETS)

    def entry(path, rel):
        st = os.lstat(path)
        if stat.S_ISDIR(st.st_mode):
            out[rel] = ('d', st.st_dev, st.st_ino, 0, st.st_mtime_ns, st.st_ctime_ns)
            for n in sorted(os.listdir(path)):
                entry(os.path.join(path, n), rel + '/' + n)
        elif stat.S_ISREG(st.st_mode):
            out[rel] = ('f', st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
        else:
            raise OSError('unexpected entry in the payload tree')
    try:
        entry(base, A.ASSETS)
    except OSError as e:
        raise ArchiveError(A.ARCHIVE_CHANGED, 'the archive payload is missing or not what was verified', stage='renamed',
                           uncertain=True) from e
    return out


def seal(root, name, payload=None) -> dict:
    """The identity of one finalised archive at one moment (P01): its directory (device, inode, change time), its manifest and
    its completion marker (inode, size, times and content digest) and its whole payload tree (`payload_tree`), read through the
    anchored `root` without following links. `payload` substitutes the payload baseline taken before verification, so the
    seal is tied to what was verified. A directory that was removed and recreated, a manifest, marker or chunk that was
    replaced, or an archive that is absent cannot match: an open descriptor to a deleted directory is not evidence."""
    path = os.path.join(root, name)
    try:
        d = os.lstat(path)
        if not stat.S_ISDIR(d.st_mode):
            raise OSError('not a directory')
        out = {'dir': (d.st_dev, d.st_ino, d.st_ctime_ns)}
        for key, fname, limit in (('manifest', A.MANIFEST, A.MAX_MANIFEST), ('complete', A.COMPLETE, A.MAX_COMPLETE)):
            fp = os.path.join(path, fname)
            st = os.lstat(fp)
            if not stat.S_ISREG(st.st_mode):
                raise OSError('not a regular file')
            out[key] = (st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns,
                        hashlib.sha256(reader.read_small(fp, limit, fname)).hexdigest())
    except (OSError, ArchiveError) as e:
        raise ArchiveError(A.ARCHIVE_CHANGED, 'the archive is not present under its final name with its manifest and '
                           'completion marker', stage='renamed', uncertain=True) from e
    out['payload'] = payload if payload is not None else payload_tree(path)
    return out


def check_seal(root, name, sealed: dict) -> None:
    """The final validation boundary: the archive must still be exactly the one that was sealed."""
    if seal(root, name) != sealed:                  # includes the payload tree, taken fresh
        raise ArchiveError(A.ARCHIVE_CHANGED, 'the archive changed or was replaced before its completion was confirmed',
                           stage='renamed', uncertain=True)


def prove_durable(target, root, fault=lambda name: None, name=None, sealed=None) -> None:
    """THE completion invariant of an archive (R05, N01, P01), shared by an ordinary backup and by reconciliation so they can
    never hold different safety contracts: the parent directory is synchronised, then the WHOLE confirmed volume (`syncfs`),
    proved on the same anchored descriptor before and after, and finally the archive is proved to be, under its final name,
    exactly the one that was verified (`check_seal`). Anything less is `SYNC_FAILED` or `ARCHIVE_CHANGED`, uncertain.
    Limit: this is the boundary at completion. It is not continuous monitoring, and another computer can still delete the
    archive afterwards."""
    try:
        fault('archive.parent.syncing')
        fsio.fsync_dir(root, follow=True)
        fault('archive.parent.synced')
        fault('archive.volume.syncing')
        sync = getattr(target, 'sync', None)
        if sync is not None and not sync():
            raise OSError('the volume could not be synchronised or is no longer the confirmed medium')
    except Exception as e:
        raise ArchiveError(A.SYNC_FAILED, 'the archive is complete under its final name but its durability could not '
                           'be confirmed', stage='renamed', uncertain=True) from e
    if sealed is not None:
        fault('archive.final.validating')
        if not target.still_present(fresh=True):
            raise ArchiveError(A.ARCHIVE_CHANGED, 'the medium is no longer the confirmed one', stage='renamed', uncertain=True)
        check_seal(root, name, sealed)


def export(source: ExportSource, target, name: str, *, export_id: str, created: str | None = None,
           clock: str = 'unavailable', chunk_size: int = A.CHUNK_MAX, fault=fsio.no_fault, cancel=None,
           progress=None, allocation=None) -> ExportResult:
    """Write `source` to `target` as archive `name`. Raises ArchiveError (stable code, `stage`, `partial`); returns an
    ExportResult only for an archive that was verified from the medium and renamed to its final name."""
    if not A.valid_name(name):
        raise bad(A.BAD_NAME, 'the archive name is not one Cue generates')
    root = target.root
    if not os.path.isdir(root):                 # the anchored root is a magic link to the held directory: follow it
        raise bad(A.TARGET_NOT_WRITABLE, 'the medium is not available as a directory')
    final, partial = os.path.join(root, name), os.path.join(root, name + A.PARTIAL)
    if fsio.kind(final) is not None or fsio.kind(partial) is not None:
        raise ArchiveError(A.NAME_EXISTS, 'an archive of this name already exists; existing archives are never overwritten',
                           stage='refused')
    size = effective_chunk_size(target, chunk_size)
    closure = source.closure()
    missing = [d for d in closure if d not in source.sizes]
    if missing or not closure:
        raise bad(A.SOURCE_MISSING, 'the selection has no complete dependency closure')
    # the SAME estimator as planning. `allocation` is the assumption the operator confirmed; with none, the target's own report, then the documented assumption
    est = estimate(source, size, allocation or CAP_.resolve(getattr(target, 'allocation_unit', lambda: None)()))
    if est['chunks'] > A.MAX_CHUNKS or len(closure) > A.MAX_ASSETS:
        raise bad(A.LIMIT_EXCEEDED, 'the selection is larger than one archive may be')
    free = target.free_bytes()
    if free is None or est['required_bytes'] > free:
        raise ArchiveError(A.TARGET_INSUFFICIENT, 'the medium does not have the space this archive needs',
                           {'required_bytes': est['required_bytes'], 'available_bytes': free}, stage='refused')
    total = est['payload_bytes']
    done = [0]

    def check(stage):
        if cancel and cancel():
            raise ArchiveError(A.CANCELLED, 'the export was cancelled', stage=stage, partial=name + A.PARTIAL)
        if not target.still_present(fresh=stage in ('manifest', 'verifying', 'completing')):
            raise ArchiveError(A.TARGET_REMOVED, 'the medium is no longer the one selected', stage=stage,
                               partial=name + A.PARTIAL)

    def tick(n):
        done[0] += n
        if progress:
            progress('writing', done[0], total)
    stage = 'created'
    try:
        fault('archive.begin')
        os.mkdir(partial, 0o755)
        fault('archive.partial.created')
        os.mkdir(os.path.join(partial, A.ASSETS), 0o755)
        assets = {}
        for digest in closure:
            check('streaming')
            assets[digest] = _write_asset(source, digest, partial, size, fault, check, tick)
        stage = 'manifest'
        doc = manifest_document(source, assets, export_id, created, clock)
        data = fsio.dumps(doc)
        if len(data) > A.MAX_MANIFEST:
            raise bad(A.LIMIT_EXCEEDED, 'the manifest would exceed its bound')
        check('manifest')
        fsio.write_file(os.path.join(partial, A.MANIFEST), data, fault, 'archive.manifest', 0o644)
        fault('archive.manifest.written')
        _sync_tree(partial)
        fault('archive.synced')
        # read-back verification from the MEDIUM: structure, manifest and every byte
        stage = 'verifying'
        check('verifying')
        mdigest, mbytes = hashlib.sha256(data).hexdigest(), len(data)
        got = A.validate_manifest(fsio.parse_json(reader.read_small(os.path.join(partial, A.MANIFEST), A.MAX_MANIFEST,
                                                                    'the manifest')))
        if hashlib.sha256(reader.read_small(os.path.join(partial, A.MANIFEST), A.MAX_MANIFEST, 'the manifest')).hexdigest() != mdigest:
            raise bad(A.VERIFICATION_FAILED, 'the manifest read back from the medium differs from what was written')
        vdone = [0]

        def vtick(n):
            vdone[0] += n
            if progress:
                progress('verifying', vdone[0], total)
        fault('archive.verify.begin')
        payload = payload_tree(partial)          # BEFORE the chunk verification: what is verified is what is held to
        try:
            reader.verify_assets(partial, got, guard=lambda: check('verifying'), cancel=cancel, progress=vtick)
        except ArchiveError as e:
            if e.code in (A.CANCELLED, A.TARGET_REMOVED, A.IO_FAILED):
                raise
            raise ArchiveError(A.VERIFICATION_FAILED, 'a chunk read back from the medium does not match what was written',
                               {'reason': e.code}, stage='verifying', partial=name + A.PARTIAL) from e
        if got.timing is not None:              # the timing documents read back are VALID timing knowledge, not merely bytes that hash
            try:
                problems = reader.read_timing(reader.ArchiveView(name, partial, got, mdigest, mbytes, got.format),
                                              guard=lambda: check('verifying'), cancel=cancel).problems
            except ArchiveError as e:
                if e.code in (A.CANCELLED, A.TARGET_REMOVED, A.IO_FAILED):
                    raise
                raise ArchiveError(A.VERIFICATION_FAILED, 'a timing document read back from the medium is not valid', {'reason': e.code},
                                   stage='verifying', partial=name + A.PARTIAL) from e
            if problems:
                raise ArchiveError(A.VERIFICATION_FAILED, 'a timing document is not valid timing knowledge', {'songs': sorted(problems)[:16]},
                                   stage='verifying', partial=name + A.PARTIAL)
        fault('archive.verified')
        # completion marker LAST, then the single rename
        stage = 'completing'
        check('completing')
        marker = fsio.dumps({'format': doc['format'], 'manifest_sha256': mdigest, 'manifest_bytes': mbytes})
        fsio.write_file(os.path.join(partial, A.COMPLETE), marker, fault, 'archive.complete', 0o644)
        fault('archive.complete.written')
        fsio.fsync_dir(partial)
        fault('archive.complete.synced')
        if fsio.kind(final) is not None:
            raise ArchiveError(A.NAME_EXISTS, 'an archive of this name appeared; nothing was overwritten', stage=stage,
                               partial=name + A.PARTIAL)
        fault('archive.rename')
        try:                    # NEVER replaces an existing entry, even one that appeared a moment ago
            fsio.rename_noreplace(partial, final)
        except FileExistsError:
            raise ArchiveError(A.NAME_EXISTS, 'an archive of this name appeared; nothing was overwritten', stage=stage,
                               partial=name + A.PARTIAL) from None
        stage = 'renamed'
        fault('archive.renamed')
        sealed = seal(root, name, payload)      # the identity every later step is held to (payload: as verified)
        if sealed['manifest'][4] != mdigest:
            raise ArchiveError(A.ARCHIVE_CHANGED, 'the manifest on the medium is not the verified one', stage=stage,
                               uncertain=True)
    except ArchiveError as e:
        e.stage = e.stage or stage
        e.partial = (name + A.PARTIAL) if fsio.kind(partial) == 'dir' else None
        raise
    except OSError as e:
        if stage == 'renamed':
            raise ArchiveError(A.SYNC_FAILED, 'the archive was renamed but its durability is not confirmed',
                               stage=stage, uncertain=True) from e
        raise _map_oserror(e, target, stage, name + A.PARTIAL if fsio.kind(partial) else None) from e
    prove_durable(target, root, fault, name, sealed)
    exported = total + mbytes + len(marker)
    return ExportResult(name, mdigest, mbytes, exported, len(closure), sum(len(a['chunks']) for a in assets.values()),
                        closure, doc['format'])


def _write_asset(source, digest, partial, chunk_size, fault, check, tick) -> dict:
    """Stream one local asset into chunk files; returns its manifest record. The local bytes are hashed as they are read:
    a source that is shorter, longer or different from its identity refuses the export (SOURCE_CORRUPT)."""
    want = source.sizes[digest]
    sub = os.path.join(partial, A.ASSETS, digest[:2])
    if fsio.kind(sub) is None:
        os.mkdir(sub, 0o755)
    try:
        src = source.open(digest)
    except FileNotFoundError:
        raise bad(A.SOURCE_MISSING, 'a local asset is missing') from None
    except OSError as e:
        raise bad(A.SOURCE_MISSING, f'a local asset cannot be opened: {e.strerror}') from e
    chunks, whole, total = [], hashlib.sha256(), 0
    try:
        idx, fd, h, in_chunk = 0, None, None, 0
        try:
            while True:
                b = src.read(A.BLOCK)
                if not b:
                    break
                view = memoryview(b)
                while view:
                    if fd is None:
                        check('streaming')
                        fault('archive.chunk.begin')
                        fd = os.open(os.path.join(sub, A.chunk_name(digest, idx)),
                                     os.O_WRONLY | os.O_CREAT | os.O_EXCL | NOFOLLOW, 0o644)
                        h, in_chunk = hashlib.sha256(), 0
                    take = view[:chunk_size - in_chunk]
                    fsio._write(fd, take, fault, 'archive.chunk')
                    h.update(take)
                    whole.update(take)
                    in_chunk += len(take)
                    total += len(take)
                    tick(len(take))
                    view = view[len(take):]
                    if total > want:
                        raise bad(A.SOURCE_CORRUPT, 'a local asset is longer than its recorded size')
                    if in_chunk == chunk_size:
                        fault('archive.chunk.fsyncing')
                        os.fsync(fd)
                        os.close(fd)
                        fd = None
                        chunks.append({'index': idx, 'size': in_chunk, 'sha256': h.hexdigest()})
                        idx += 1
                        fault('archive.chunk.done')
                check('streaming')
            if fd is not None:
                fault('archive.chunk.fsyncing')
                os.fsync(fd)
                os.close(fd)
                fd = None
                chunks.append({'index': idx, 'size': in_chunk, 'sha256': h.hexdigest()})
                fault('archive.chunk.done')
        finally:
            if fd is not None:
                os.close(fd)
    finally:
        try:
            src.close()
        except Exception:
            pass
    if total != want or whole.hexdigest() != digest:
        raise bad(A.SOURCE_CORRUPT, 'a local asset does not match its content identity; nothing was committed')
    return {'size': total, 'chunks': chunks}


def _sync_tree(partial: str) -> None:
    """Synchronise every directory we created (entries become durable), children before parents."""
    assets = os.path.join(partial, A.ASSETS)
    for n in sorted(os.listdir(assets)):
        fsio.fsync_dir(os.path.join(assets, n))
    fsio.fsync_dir(assets)
    fsio.fsync_dir(partial)
