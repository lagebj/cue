"""The immutable, content-addressed asset files (`objects/<sha256>`), V4.2.

An object is written once, to staging, streamed in bounded chunks, hashed while it is written and verified against
the identity it is expected to have, fsynced, and only then renamed into `objects/` (the rename of a complete file is
the publication; no partial object is ever visible under its final name). A file whose NAME is the expected digest is
never trusted for that reason alone: reuse hashes it (cheap relative to the cost of a wrong show), a mismatch is
reported and, when verified-good bytes are at hand, repaired by an atomic replace. Nothing here runs during
playback."""
import hashlib
import os
import stat

from . import errors as E
from . import fsio
from .layout import CHUNK, DIRS, OBJECTS, RECHECK_EVERY, is_sha, need_sha


class Staged:
    __slots__ = ('digest', 'size', 'path')

    def __init__(self, digest: str, size: int, path: str):
        self.digest, self.size, self.path = digest, size, path


class ObjectStore:
    def __init__(self, root: str, fault=fsio.no_fault):
        self.root, self.fault = root, fault
        self.dir = os.path.join(root, OBJECTS)

    def path(self, digest: str) -> str:
        return os.path.join(self.dir, need_sha(digest))

    # -- writing -------------------------------------------------------------------------------------------
    def ingest(self, source, staging_dir: str, name: str, *, max_bytes: int, expected_digest: str | None = None,
               expected_size: int | None = None, on_progress=None, hash_only: bool = False) -> Staged:
        """Stream `source` (a path or a binary file object) into `staging_dir/name`, hashing as it goes. The stream
        is bounded by `max_bytes` (and `expected_size` when known); nothing is buffered beyond one chunk. A failure
        removes the partial file. `on_progress(total, final)` is called before each re-judgement of free space, with the
        total INCLUDING the block about to be written. `hash_only` verifies the stream against its expected identity
        without writing anything (no staging file exists afterwards): used when an intact object of that identity is
        already retained, so deduplication genuinely avoids the write."""
        if expected_digest is not None:
            need_sha(expected_digest)
        owned = None
        if isinstance(source, (str, os.PathLike)):
            try:
                fd = os.open(os.fspath(source), os.O_RDONLY | fsio.NOFOLLOW)
            except OSError as e:
                raise E.StoreError(E.SOURCE_UNSAFE, f'cannot open the source: {e.strerror}') from e
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                os.close(fd)
                raise E.StoreError(E.SOURCE_UNSAFE, 'the source is not a regular file')
            owned = os.fdopen(fd, 'rb')
            source = owned
        dest = os.path.join(staging_dir, name)
        h, total, since = hashlib.sha256(), 0, 0
        fd = None if hash_only else os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | fsio.NOFOLLOW, 0o600)
        try:
            try:
                self.fault('object.begin')
                if on_progress and not hash_only:
                    on_progress(0, False)
                while True:
                    block = source.read(CHUNK)
                    if not block:
                        break
                    total += len(block)
                    if total > max_bytes or (expected_size is not None and total > expected_size):
                        raise E.StoreError(E.OBJECT_TOO_LARGE, 'the stream is longer than its bound')
                    since += len(block)
                    if on_progress and not hash_only and since >= RECHECK_EVERY:
                        on_progress(total, False)
                        since = 0
                    h.update(block)
                    if fd is not None:
                        fsio._write(fd, block, self.fault, 'object')
                if expected_size is not None and total != expected_size:
                    raise E.StoreError(E.DIGEST_MISMATCH, 'the stream is shorter than its declared size')
                digest = h.hexdigest()
                if expected_digest is not None and digest != expected_digest:
                    raise E.StoreError(E.DIGEST_MISMATCH, 'the content does not match its expected identity')
                if fd is not None:
                    self.fault('object.fsyncing')
                    os.fsync(fd)
                    self.fault('object.staged')
            finally:
                if fd is not None:
                    os.close(fd)
        except Exception:
            if not hash_only:
                try:
                    os.unlink(dest)
                except OSError:
                    pass
            raise
        finally:
            if owned is not None:
                owned.close()
        return Staged(digest, total, None if hash_only else dest)

    def publish(self, staged: Staged, check=None) -> str:
        """Make a verified staged object the object of its digest: 'created', 'reused' (an intact object already
        exists; the staged copy is discarded) or 'repaired' (the existing file was damaged and is replaced by the
        verified bytes). A link, directory or other entry under the object's name is never touched.

        The object store keeps NO integrity state. Its verification of an existing object is an observation that
        belongs to the authoritative store: `check(digest, size)` (default: this store's own `verify`) is the one call
        through which it is made, so the owner can record it BEFORE any replacement is attempted."""
        dest = self.path(staged.digest)
        k = fsio.kind(dest)
        if k is None:
            if check is not None:
                check(staged.digest, staged.size)       # an absent object is an observation as well (a retained one is gone)
            os.chmod(staged.path, 0o444)
            self.fault('object.publish')
            os.rename(staged.path, dest)
            self.fault('object.renamed')
            return 'created'
        if k != 'file':
            if check is not None:
                check(staged.digest, staged.size)       # observed (UNSAFE_LAYOUT) before the entry is refused, never touched
            raise E.StoreError(E.UNSAFE_PATH, 'an unexpected entry stands where an object belongs')
        if (check or self.verify)(staged.digest, staged.size) is None:
            os.unlink(staged.path)
            return 'reused'
        os.chmod(staged.path, 0o444)
        self.fault('object.publish')
        os.replace(staged.path, dest)
        self.fault('object.renamed')
        return 'repaired'

    def sync(self) -> None:
        fsio.fsync_dir(self.dir)
        self.fault('objects.durable')

    # -- reading and verification ---------------------------------------------------------------------------
    def verify(self, digest: str, size: int | None = None) -> str | None:
        """None when the object exists, is a regular file of the expected size and hashes to its name; otherwise the
        stable problem code. Reads the whole object: call at reuse, publication and activation, never in playback."""
        p = self.path(digest)
        k = fsio.kind(p)
        if k is None:
            return E.OBJECT_MISSING
        if k != 'file':
            return E.UNSAFE_LAYOUT
        try:
            got, n = fsio.sha256_path(p)
        except FileNotFoundError:
            return E.OBJECT_MISSING
        except (OSError, E.StoreError):
            return E.OBJECT_UNREADABLE            # could not be read: not proof of damage, only that it is unverified
        if size is not None and n != size:
            return E.OBJECT_SIZE
        return None if got == digest else E.OBJECT_CORRUPT

    def listing(self) -> tuple[dict, list]:
        """({digest: allocated-free size}, [stray names]). A well-named regular file is an object; anything else
        (a link, a directory, a temp file, a misnamed file) is a stray, reported and never removed automatically."""
        found, strays = {}, []
        try:
            names = sorted(os.listdir(self.dir))
        except FileNotFoundError:
            return found, strays
        for n in names:
            p = os.path.join(self.dir, n)
            if is_sha(n) and fsio.kind(p) == 'file':
                found[n] = os.lstat(p).st_size
            else:
                strays.append(n)
        return found, strays

    def remove(self, digest: str) -> int:
        """Remove one object file (only ever called for an object proven unreferenced). Returns freed bytes."""
        p = self.path(digest)
        if fsio.kind(p) != 'file':
            return 0
        n = fsio.physical_bytes(p)
        os.chmod(p, 0o600)
        os.unlink(p)
        return n
