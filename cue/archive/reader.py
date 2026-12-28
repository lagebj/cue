"""Reading and verifying an archive from a medium (ADR 0037; V4.3). EVERYTHING here is untrusted input:

* names are generated from validated digests, never taken from the archive;
* every filesystem object is examined with `lstat` / `O_NOFOLLOW`; a symbolic link, device, FIFO or socket is refused;
* the directory listing must equal exactly what the manifest says (no missing, no unexpected entry);
* the manifest is size-bounded, strictly parsed and validated before any chunk is trusted;
* chunk and whole-asset SHA-256 are checked from the bytes actually read, and checked AGAIN while a restore streams them
  (the media can change between validation and restoration: `guard` re-proves its identity at every chunk).

Nothing in this module writes. Reads are bounded blocks; the memory used is independent of the archive size."""
import hashlib
import json
import os
import stat
from dataclasses import dataclass

from ..store import fsio
from ..store.errors import StoreError
from . import schema as A
from .schema import ArchiveError, bad

NOFOLLOW = getattr(os, 'O_NOFOLLOW', 0)
MAX_LISTING = 4096          # entries examined when listing a medium's root


def kind_of(path: str) -> str | None:
    return fsio.kind(path)


def _advise_drop(fd: int) -> None:
    """Best effort: ask the kernel to drop cached pages so a read-back is not satisfied from memory. Not a guarantee."""
    try:
        os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
    except (AttributeError, OSError):
        pass


def read_small(path: str, limit: int, what: str) -> bytes:
    try:
        return fsio.read_bounded(path, limit)
    except FileNotFoundError:
        raise bad(A.INCOMPLETE if what == 'COMPLETE' else A.NOT_AN_ARCHIVE, f'{what} is missing') from None
    except StoreError as e:
        code = A.MANIFEST_TOO_LARGE if 'larger than' in e.message or 'grew beyond' in e.message else A.UNSAFE_ENTRY
        raise bad(code, f'{what} cannot be read safely') from e
    except OSError as e:
        raise ArchiveError(A.IO_FAILED, f'{what} cannot be read: {e.strerror}') from e


def _parse(data: bytes, what: str) -> dict:
    try:
        return fsio.parse_json(data)
    except StoreError as e:
        raise bad(A.MANIFEST_INVALID, f'{what} is not a valid JSON object') from e


def read_marker(archive_dir: str) -> dict:
    doc = _parse(read_small(os.path.join(archive_dir, A.COMPLETE), A.MAX_COMPLETE, 'COMPLETE'), 'COMPLETE')
    f = doc.get('format')
    if type(f) is int and f > A.FORMAT:
        raise bad(A.UNSUPPORTED_FORMAT, f'this archive is format {f}; update Cue to restore it', found=f,
                  supported=A.FORMAT)
    if set(doc) != {'format', 'manifest_sha256', 'manifest_bytes'} or type(f) is not int or f < 1 \
            or not (isinstance(doc['manifest_sha256'], str) and len(doc['manifest_sha256']) == 64
                    and all(c in '0123456789abcdef' for c in doc['manifest_sha256'])) \
            or type(doc['manifest_bytes']) is not int or not 0 < doc['manifest_bytes'] <= A.MAX_MANIFEST:
        raise bad(A.MANIFEST_INVALID, 'the completion marker is invalid')
    return doc


def read_manifest(archive_dir: str, marker: dict) -> tuple:
    """(Manifest, manifest sha256, manifest bytes) after the digest the completion marker holds was checked."""
    data = read_small(os.path.join(archive_dir, A.MANIFEST), A.MAX_MANIFEST, 'the manifest')
    h = hashlib.sha256(data).hexdigest()
    if h != marker['manifest_sha256'] or len(data) != marker['manifest_bytes']:
        raise bad(A.MANIFEST_MISMATCH, 'the manifest does not match the digest in the completion marker')
    return A.validate_manifest(_parse(data, 'the manifest')), h, len(data)


def scan(archive_dir: str) -> dict:
    """{(digest, index): size} of every chunk file present, after proving the tree holds nothing but the documented
    entries. Refuses links, special files and anything unexpected; never follows a link; bounded."""
    top = {}
    try:
        with os.scandir(archive_dir) as it:
            for n, e in zip(range(A.MAX_CHUNKS + 8), it):
                top[e.name] = e.path
    except OSError as e:
        raise ArchiveError(A.IO_FAILED, f'the archive cannot be listed: {e.strerror}') from e
    for name, p in top.items():
        k = kind_of(p)
        if name in (A.MANIFEST, A.COMPLETE):
            if k != 'file':
                raise bad(A.UNSAFE_ENTRY if k in ('symlink', 'other') else A.UNEXPECTED_ENTRY, f'{name} is not a regular file')
        elif name == A.ASSETS:
            if k != 'dir':
                raise bad(A.UNSAFE_ENTRY if k in ('symlink', 'other') else A.UNEXPECTED_ENTRY, 'assets is not a directory')
        else:
            raise bad(A.UNEXPECTED_ENTRY, 'the archive holds an entry the format does not define')
    if A.ASSETS not in top:
        raise bad(A.CHUNK_MISSING, 'the archive has no assets directory')
    found, count = {}, 0
    assets = top[A.ASSETS]
    with os.scandir(assets) as it:
        subs = [(e.name, e.path) for e in it]
    for sub, sp in subs:
        if not (len(sub) == 2 and all(c in '0123456789abcdef' for c in sub)):
            raise bad(A.UNEXPECTED_ENTRY, 'an assets sub-directory is not a two-digit hexadecimal name')
        if kind_of(sp) != 'dir':
            raise bad(A.UNSAFE_ENTRY, 'an assets sub-directory is not a plain directory')
        with os.scandir(sp) as it:
            for e in it:
                count += 1
                if count > A.MAX_CHUNKS:
                    raise bad(A.LIMIT_EXCEEDED, 'the archive holds more chunk files than a restore accepts')
                m = A._CHUNK.fullmatch(e.name)
                if not m or m.group(1)[:2] != sub:
                    raise bad(A.UNEXPECTED_ENTRY, 'a chunk file name is not one the format generates')
                try:
                    st = os.lstat(e.path)
                except OSError as ex:
                    raise ArchiveError(A.IO_FAILED, f'a chunk cannot be examined: {ex.strerror}') from ex
                if not stat.S_ISREG(st.st_mode):
                    raise bad(A.UNSAFE_ENTRY, 'a chunk is not a regular file')
                found[(m.group(1), int(m.group(2)))] = st.st_size
    return found


def chunk_path(archive_dir: str, digest: str, index: int) -> str:
    return os.path.join(archive_dir, *A.chunk_relpath(digest, index))


def open_beneath(base: str, parts, flags: int = os.O_RDONLY) -> int:
    """Open `base/parts...` so that NO component beneath `base` can be a symbolic link or leave it: every directory
    on the way is opened with O_NOFOLLOW|O_DIRECTORY, one descriptor at a time relative to its parent, and the final file
    with O_NOFOLLOW. A link substituted for any component is refused (UNSAFE_ENTRY); a missing entry is CHUNK_MISSING."""
    dflags = os.O_RDONLY | os.O_DIRECTORY | NOFOLLOW | getattr(os, 'O_CLOEXEC', 0)
    cur = os.open(base, dflags & ~NOFOLLOW)      # `base` is the trusted, already-held archive directory (/proc/self/fd/N)
    try:
        for name in parts[:-1]:
            nxt = os.open(name, dflags, dir_fd=cur)
            os.close(cur)
            cur = nxt
        return os.open(parts[-1], flags | NOFOLLOW | getattr(os, 'O_CLOEXEC', 0), dir_fd=cur)
    finally:
        os.close(cur)


def _open_chunk(archive_dir: str, digest: str, index: int):
    try:
        fd = open_beneath(archive_dir, A.chunk_relpath(digest, index))
    except FileNotFoundError:
        raise bad(A.CHUNK_MISSING, 'a chunk is missing') from None
    except OSError as e:
        raise bad(A.UNSAFE_ENTRY, f'a chunk cannot be opened safely: {e.strerror}') from e
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise bad(A.UNSAFE_ENTRY, 'a chunk is not a regular file')
    return fd


def hash_chunk(archive_dir: str, digest: str, index: int, size: int, whole=None, cancel=None, progress=None) -> str:
    """SHA-256 of one chunk read in bounded blocks; `whole` (a hashlib object) is updated with the same bytes."""
    fd = _open_chunk(archive_dir, digest, index)
    try:
        if os.fstat(fd).st_size != size:
            raise bad(A.CHUNK_CORRUPT, 'a chunk has the wrong size')
        h, n = hashlib.sha256(), 0
        while True:
            if cancel and cancel():
                raise ArchiveError(A.CANCELLED, 'cancelled')
            try:
                b = os.read(fd, A.BLOCK)
            except OSError as e:
                raise ArchiveError(A.IO_FAILED, f'a chunk cannot be read: {e.strerror}') from e
            if not b:
                break
            n += len(b)
            h.update(b)
            if whole is not None:
                whole.update(b)
            if progress:
                progress(len(b))
        if n != size:
            raise bad(A.CHUNK_CORRUPT, 'a chunk is shorter than recorded')
        _advise_drop(fd)
        return h.hexdigest()
    finally:
        os.close(fd)


def verify_assets(archive_dir: str, m: A.Manifest, *, guard=None, cancel=None, progress=None) -> None:
    """Hash every chunk and every whole asset from the medium. Raises on the first discrepancy."""
    found = scan(archive_dir)
    want = {(d, c[0]): c[1] for d, a in m.assets.items() for c in a['chunks']}
    for key in sorted(want):
        if key not in found:
            raise bad(A.CHUNK_MISSING, 'a chunk the manifest records is missing')
    for key in sorted(found):
        if key not in want:
            raise bad(A.UNEXPECTED_ENTRY, 'the archive holds a chunk the manifest does not record')
        if found[key] != want[key]:
            raise bad(A.CHUNK_CORRUPT, 'a chunk has the wrong size')
    for d in sorted(m.assets):
        whole = hashlib.sha256()
        for idx, size, sha in m.assets[d]['chunks']:
            if guard:
                guard()
            if hash_chunk(archive_dir, d, idx, size, whole, cancel, progress) != sha:
                raise bad(A.CHUNK_CORRUPT, 'a chunk does not match its recorded digest')
        if whole.hexdigest() != d:
            raise bad(A.ASSET_CORRUPT, 'an asset does not match its content identity')


@dataclass(frozen=True)
class ArchiveView:
    name: str
    path: str                       # internal; never shown to a controller
    manifest: A.Manifest
    manifest_sha256: str
    manifest_bytes: int
    format: int
    fd: int = -1                    # the archive DIRECTORY held open: later reads are bound to this exact directory

    def close(self) -> None:
        if self.fd >= 0:
            try:
                os.close(self.fd)
            except OSError:
                pass
            object.__setattr__(self, 'fd', -1)

    def __del__(self):
        self.close()

    def asset_source(self, digest: str, guard=None, cancel=None):
        return AssetStream(self.path, digest, self.manifest.assets[digest], guard, cancel)


def open_archive(root: str, name: str, *, full: bool = True, guard=None, cancel=None, progress=None) -> ArchiveView:
    """Validate the archive `name` directly under `root`. `full=False` checks the structure and the manifest only (cheap,
    for listing); `full=True` additionally hashes every chunk and asset. Raises ArchiveError; nothing is written."""
    if not A.valid_name(name):
        raise bad(A.BAD_NAME, 'the archive name is not one Cue generates')
    path = os.path.join(root, name)
    k = kind_of(path)
    if k is None:
        if kind_of(path + A.PARTIAL) == 'dir':
            raise bad(A.INCOMPLETE, 'this export never completed')
        raise bad(A.NOT_AN_ARCHIVE, 'no such archive')
    if k != 'dir':
        raise bad(A.UNSAFE_ENTRY if k in ('symlink', 'other') else A.NOT_AN_ARCHIVE, 'the archive is not a plain directory')
    if kind_of(os.path.join(path, A.COMPLETE)) is None:
        raise bad(A.INCOMPLETE, 'the archive has no completion marker')
    # Hold THIS directory: from here on every read goes through the descriptor, so replacing the name with another
    # directory or a link (a different archive, a symlink farm) cannot redirect what was validated.
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | NOFOLLOW | getattr(os, 'O_CLOEXEC', 0))
    except OSError as e:
        raise bad(A.UNSAFE_ENTRY, f'the archive directory cannot be opened safely: {e.strerror}') from e
    held = f'/proc/self/fd/{fd}'
    try:
        marker = read_marker(held)
        m, h, n = read_manifest(held, marker)
        if full:
            verify_assets(held, m, guard=guard, cancel=cancel, progress=progress)
        else:
            found = scan(held)
            want = {(d, c[0]): c[1] for d, a in m.assets.items() for c in a['chunks']}
            if found != want:
                raise bad(A.CHUNK_MISSING if set(want) - set(found) else A.UNEXPECTED_ENTRY,
                          'the chunk files do not match the manifest')
    except BaseException:
        os.close(fd)
        raise
    return ArchiveView(name, held, m, h, n, marker['format'], fd)


class AssetStream:
    """A read-only stream of one asset's bytes, verified WHILE it is read: each chunk's SHA-256 at its end and the whole
    asset's at the end of the stream. Any discrepancy raises ArchiveError instead of returning unverified bytes at the
    point they would complete. `guard()` is called before each chunk (media identity must still hold)."""

    def __init__(self, archive_dir, digest, record, guard=None, cancel=None):
        self._dir, self._digest, self._chunks = archive_dir, digest, record['chunks']
        self._guard, self._cancel = guard, cancel
        self._k, self._fd, self._left, self._h, self._whole = 0, None, 0, None, hashlib.sha256()
        self._done = False

    def _next(self):
        if self._guard:
            self._guard()
        if self._cancel and self._cancel():
            raise ArchiveError(A.CANCELLED, 'cancelled')
        idx, size, _ = self._chunks[self._k]
        self._fd = _open_chunk(self._dir, self._digest, idx)
        if os.fstat(self._fd).st_size != size:
            raise bad(A.CHUNK_CORRUPT, 'a chunk has the wrong size')
        self._left, self._h = size, hashlib.sha256()

    def read(self, n: int = -1) -> bytes:
        if self._done:
            return b''
        n = A.BLOCK if n is None or n < 0 else min(n, A.BLOCK)
        while True:
            if self._fd is None:
                if self._k >= len(self._chunks):
                    if self._whole.hexdigest() != self._digest:
                        raise bad(A.ASSET_CORRUPT, 'an asset does not match its content identity')
                    self._done = True
                    return b''
                self._next()
            try:
                b = os.read(self._fd, min(n, self._left)) if self._left else b''
            except OSError as e:
                raise ArchiveError(A.IO_FAILED, f'a chunk cannot be read: {e.strerror}') from e
            if b:
                self._h.update(b)
                self._whole.update(b)
                self._left -= len(b)
            if not b or self._left == 0:
                if self._left:
                    raise bad(A.CHUNK_CORRUPT, 'a chunk is shorter than recorded')
                if self._h.hexdigest() != self._chunks[self._k][2]:
                    raise bad(A.CHUNK_CORRUPT, 'a chunk does not match its recorded digest')
                _advise_drop(self._fd)
                os.close(self._fd)
                self._fd, self._k = None, self._k + 1
                if b:
                    return b
                continue
            return b

    def close(self):
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None


def list_archives(root: str, *, limit: int = 128) -> dict:
    """The archives a medium holds, WITHOUT hashing chunks: complete ones with their summary, visibly incomplete ones, and
    ones that do not validate (with the stable reason). Other files and directories of the medium are not archives:
    they are ignored and never touched. Bounded."""
    out, seen, truncated = [], 0, False
    try:
        with os.scandir(root) as it:
            names = []
            for e in it:
                seen += 1
                if seen > MAX_LISTING:
                    truncated = True
                    break
                names.append(e.name)
    except OSError as e:
        raise ArchiveError(A.IO_FAILED, f'the medium cannot be listed: {e.strerror}') from e
    for name in sorted(names):
        base = name[:-len(A.PARTIAL)] if name.endswith(A.PARTIAL) else name
        if not A.valid_name(base):
            continue                                  # not a name Cue generates or reads: not ours, never touched
        if name.endswith(A.PARTIAL):
            if kind_of(os.path.join(root, name)) == 'dir':
                out.append({'name': base, 'state': 'incomplete'})
            continue
        if kind_of(os.path.join(root, name)) != 'dir':
            continue
        p = os.path.join(root, name)
        if kind_of(os.path.join(p, A.COMPLETE)) is None:
            if kind_of(os.path.join(p, A.MANIFEST)) is not None:
                out.append({'name': name, 'state': 'incomplete'})
            continue                                  # an ordinary directory of the medium: ignored
        if len(out) >= limit:
            truncated = True
            break
        try:
            v = open_archive(root, name, full=False)
            m = v.manifest
            out.append({'name': name, 'state': 'complete', 'profile': m.profile, 'format': v.format,
                        'export_id': m.export_id, 'created': m.created, 'clock': m.clock, 'bytes': m.total_bytes,
                        'songs': [{'song_id': s.song_id, 'label': s.label, 'revision_index': s.revision_index}
                                  for s in m.songs],
                        'setlist_id': m.setlist_id, 'scope': m.scope, 'manifest_sha256': v.manifest_sha256,
                        'unsupported_playback': list(A.unknown_required(m))})
        except ArchiveError as e:
            out.append({'name': name, 'state': 'invalid', 'code': e.code})
    return {'archives': out, 'truncated': truncated}
