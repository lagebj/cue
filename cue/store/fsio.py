"""Durable, symlink-safe file primitives. Every physical write goes through `_write`, and every durable transition
announces a named boundary to a fault hook (`fault(name)`), so tests can kill a real child process or inject ENOSPC at
exactly that point. Production passes no hook.

Durability order of an atomic replace: write temp, fsync file, rename, fsync the directory. A reader therefore sees the
old file or the complete new one, never a blend, and a committed rename survives power loss once the directory sync
returned."""
import errno
import hashlib
import json
import os
import stat

from . import errors as E
from .layout import CHUNK, MAX_JSON_BYTES

NOFOLLOW = getattr(os, 'O_NOFOLLOW', 0)


def no_fault(name: str) -> None:
    return None


class CommitUnconfirmed(Exception):
    """`os.replace` completed (the new content is visible under its final name) but something failed afterwards.
    `durable` is True only when the directory synchronisation returned. The commit point HAS been passed, so a caller
    must never run pre-commit cleanup: it reconciles from the authoritative files instead."""

    def __init__(self, label: str, durable: bool, cause: BaseException):
        self.label, self.durable, self.cause = label, durable, cause
        super().__init__(f'{label}: renamed, durability {"confirmed" if durable else "not confirmed"}: {cause}')


def is_nospace(e: BaseException) -> bool:
    return isinstance(e, OSError) and e.errno in (errno.ENOSPC, errno.EDQUOT)


def _write(fd: int, data, fault, label: str) -> None:
    """Write all of `data`; `write:<label>` is the injection point for ENOSPC and for a process death mid-write."""
    view = memoryview(data)
    while view:
        fault('write:' + label)
        n = os.write(fd, view)
        view = view[n:]


def fsync_dir(path: str, follow: bool = False) -> None:
    """Synchronise a directory. `follow=True` only for a path that IS a held descriptor (`/proc/self/fd/N`, the anchored
    root of a removable medium): every other path is opened without following a link."""
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | (0 if follow else NOFOLLOW))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def kind(path: str) -> str | None:
    """'file', 'dir', 'symlink', 'other' or None when absent. Never follows a link."""
    try:
        m = os.lstat(path).st_mode
    except FileNotFoundError:
        return None
    if stat.S_ISREG(m):
        return 'file'
    if stat.S_ISDIR(m):
        return 'dir'
    if stat.S_ISLNK(m):
        return 'symlink'
    return 'other'


def write_file(path: str, data: bytes, fault=no_fault, label: str = 'file', mode: int = 0o600) -> None:
    """Create a NEW file (O_EXCL, never through a link), write, fsync, close."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | NOFOLLOW, mode)
    try:
        _write(fd, data, fault, label)
        fault(label + '.fsyncing')
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_replace(final: str, data: bytes, tmp_dir: str, fault=no_fault, label: str = 'file', mode: int = 0o600) -> None:
    """Commit `data` as `final` atomically. Boundaries: `<label>.begin`, `<label>.fsyncing` (before the file sync),
    `<label>.written` (temp durable), `<label>.renamed` (the rename happened: THE commit point), `<label>.syncing`
    (before the directory sync), `<label>.durable` (directory synced).

    Outcome contract: an exception raised BEFORE the rename means nothing was committed (the temp file is removed). Once
    `os.replace` has returned, any failure is reported as `CommitUnconfirmed` (never as a plain error), because the new
    content is visible and may already be durable; `durable` says whether the directory sync returned. Process death
    (BaseException) passes through untouched."""
    tmp = os.path.join(tmp_dir, '.tmp-' + os.urandom(8).hex())
    fault(label + '.begin')
    try:
        write_file(tmp, data, fault, label, mode)
        fault(label + '.written')
        os.replace(tmp, final)
    except BaseException as e:
        if isinstance(e, Exception):          # a process death (BaseException) leaves what a dead process leaves
            try:
                os.unlink(tmp)
            except OSError:
                pass
        raise
    try:
        fault(label + '.renamed')
        fault(label + '.syncing')
        fsync_dir(os.path.dirname(final))
    except Exception as e:
        raise CommitUnconfirmed(label, False, e) from e
    try:
        fault(label + '.durable')
    except Exception as e:
        raise CommitUnconfirmed(label, True, e) from e


def same_file(a: str, b: str) -> bool:
    """True only when both names exist as regular files and are the SAME inode on the same device (a hard link)."""
    try:
        x, y = os.lstat(a), os.lstat(b)
    except OSError:
        return False
    return stat.S_ISREG(x.st_mode) and stat.S_ISREG(y.st_mode) and (x.st_dev, x.st_ino) == (y.st_dev, y.st_ino)


def create_noreplace(final: str, data: bytes, tmp_dir: str, fault=no_fault, label: str = 'file', mode: int = 0o600,
                     on_created=None, keep_as: str | None = None) -> None:
    """Create immutable material under its final name WITHOUT ever replacing an existing entry (N03): write a private
    temporary file, then `link` it into place (the kernel refuses an existing name with `FileExistsError`; nothing of the
    caller's exists then). `on_created` is called the instant the final name is OURS, before the directory sync, so a caller
    can record ownership precisely and never delete a file it did not create. A later failure is an ordinary failure of the
    surrounding operation (the caller removes what it owns); process death passes through untouched.

    `keep_as` makes the ownership DURABLE (P02): the staged file keeps that name in the transaction's own staging directory
    after the link, so that the final name and the staged name are one inode. A recovery that finds both can prove the final
    file was created by this transaction; a final name without that proof is somebody else's and is never removed."""
    tmp = os.path.join(tmp_dir, keep_as or ('.tmp-' + os.urandom(8).hex()))
    fault(label + '.begin')
    try:
        write_file(tmp, data, fault, label, mode)
        fault(label + '.written')
        os.link(tmp, final)
    except BaseException as e:
        if isinstance(e, Exception):
            try:
                os.unlink(tmp)
            except OSError:
                pass
        raise
    if on_created is not None:
        on_created()
    if keep_as is None:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    else:
        fsync_dir(tmp_dir)
    fault(label + '.renamed')
    fault(label + '.syncing')
    fsync_dir(os.path.dirname(final))
    fault(label + '.durable')


def replace_noncommit(final: str, data: bytes, tmp_dir: str, fault=no_fault, label: str = 'file', mode: int = 0o600) -> None:
    """`atomic_replace` for a file that is NOT a commit point (an intent, a manifest, an initial file). A failure after
    its rename is an ordinary failure of the surrounding operation, which cleans it up; the cause is re-raised."""
    try:
        atomic_replace(final, data, tmp_dir, fault, label, mode)
    except CommitUnconfirmed as cu:
        raise cu.cause from None


def read_bounded(path: str, limit: int = MAX_JSON_BYTES) -> bytes:
    """Read a regular file without following a link and without reading more than `limit` bytes."""
    try:
        fd = os.open(path, os.O_RDONLY | NOFOLLOW)
    except FileNotFoundError:
        raise
    except OSError as e:
        raise E.StoreError(E.UNSAFE_PATH, f'cannot open {os.path.basename(path)}: {e.strerror}') from e
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise E.StoreError(E.UNSAFE_PATH, f'{os.path.basename(path)} is not a regular file')
        if st.st_size > limit:
            raise E.StoreError(E.UNSAFE_PATH, f'{os.path.basename(path)} is larger than {limit} bytes')
        chunks, left = [], limit + 1
        while left > 0:
            b = os.read(fd, min(CHUNK, left))
            if not b:
                break
            chunks.append(b)
            left -= len(b)
        data = b''.join(chunks)
        if len(data) > limit:
            raise E.StoreError(E.UNSAFE_PATH, f'{os.path.basename(path)} grew beyond {limit} bytes')
        return data
    finally:
        os.close(fd)


def _no_dupes(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise ValueError('duplicate key')
        out[k] = v
    return out


def _reject_constant(name):
    raise ValueError('non-finite number')


def parse_json(data: bytes) -> dict:
    """Strict JSON object: UTF-8, no duplicate keys, no NaN or infinity."""
    try:
        doc = json.loads(data.decode('utf-8'), object_pairs_hook=_no_dupes, parse_constant=_reject_constant)
    except (ValueError, UnicodeDecodeError, RecursionError) as e:
        raise E.StoreError(E.STORE_CORRUPT, 'not a valid JSON document') from e
    if not isinstance(doc, dict):
        raise E.StoreError(E.STORE_CORRUPT, 'a JSON object is required')
    return doc


def dumps(doc) -> bytes:
    """Deterministic serialisation (sorted keys, ASCII, no NaN): the same value is always the same bytes."""
    return json.dumps(doc, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode('ascii')


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_path(path: str) -> tuple[str, int]:
    """(digest, size) of a regular file, read without following a link."""
    h, n = hashlib.sha256(), 0
    fd = os.open(path, os.O_RDONLY | NOFOLLOW)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise E.StoreError(E.UNSAFE_PATH, 'not a regular file')
        while b := os.read(fd, CHUNK):
            h.update(b)
            n += len(b)
    finally:
        os.close(fd)
    return h.hexdigest(), n


PRESENT, ABSENT, UNKNOWN, UNEXPECTED = 'present', 'absent', 'unknown', 'unexpected'


def inspect_file(path: str, parent: str | None = None) -> tuple:
    """F18: ONE consistent `lstat` (never following a link): (state, allocated bytes, detail).
    PRESENT: a regular file, with its allocated bytes. ABSENT: ENOENT AND the parent directory is positively a directory (an authoritative
    absence). UNKNOWN: any other error (EIO, EACCES, EPERM, ESTALE, ...) or a missing/unusable parent (the volume or directory is unavailable):
    nothing is known. UNEXPECTED: a link or another object type where a regular file must be (never followed, never removed here).
    `os.path.exists` is NOT used: it turns every inspection failure into 'absent'."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        try:
            ok = stat.S_ISDIR(os.lstat(parent or os.path.dirname(path)).st_mode)
        except OSError as e:
            return UNKNOWN, 0, 'PARENT_' + (errno.errorcode.get(e.errno, 'ERROR'))
        return (ABSENT, 0, None) if ok else (UNKNOWN, 0, 'PARENT_NOT_A_DIRECTORY')
    except OSError as e:
        return UNKNOWN, 0, errno.errorcode.get(e.errno, 'ERROR')
    if stat.S_ISREG(st.st_mode):
        return PRESENT, st.st_blocks * 512, None
    return UNEXPECTED, 0, 'LINK' if stat.S_ISLNK(st.st_mode) else 'NOT_A_FILE'


def physical_bytes(path: str) -> int:
    """Allocated bytes of a file or tree, never following links (the same measure the cache uses)."""
    total, stack = 0, [path]
    while stack:
        p = stack.pop()
        try:
            st = os.lstat(p)
        except FileNotFoundError:
            continue
        if stat.S_ISDIR(st.st_mode):
            total += st.st_blocks * 512
            try:
                with os.scandir(p) as it:
                    stack += [e.path for e in it]
            except FileNotFoundError:
                continue
        else:
            total += max(st.st_blocks * 512, st.st_size)
    return total


def remove_tree(path: str) -> None:
    """Remove a file or tree without ever following a link."""
    k = kind(path)
    if k is None:
        return
    if k == 'dir':
        with os.scandir(path) as it:
            children = [e.path for e in it]
        for c in children:
            remove_tree(c)
        os.rmdir(path)
    else:
        os.unlink(path)


# -- primitives for a REMOVABLE medium (F04) -------------------------------------------------------------------------------
def _libc():
    import ctypes
    import ctypes.util
    return ctypes.CDLL(ctypes.util.find_library('c') or None, use_errno=True)


def rename_noreplace(src: str, dst: str) -> bool:
    """Rename `src` to `dst` so that it can NEVER replace an existing entry (Linux `renameat2(RENAME_NOREPLACE)`): a
    competing creation of `dst` makes this fail with FileExistsError instead of overwriting. Returns True when the kernel
    guaranteed it. On a filesystem or libc that cannot do it, falls back to a plain `rename`, which POSIX still refuses
    for a non-empty directory target (a valid archive is never replaced) and returns False so the caller can say so."""
    import ctypes
    AT_FDCWD, RENAME_NOREPLACE = -100, 1
    try:
        fn = _libc().renameat2
    except (AttributeError, OSError):
        fn = None
    if fn is not None:
        fn.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        if fn(AT_FDCWD, os.fsencode(src), AT_FDCWD, os.fsencode(dst), RENAME_NOREPLACE) == 0:
            return True
        err = ctypes.get_errno()
        if err == errno.EEXIST:
            raise FileExistsError(err, os.strerror(err), dst)
        if err not in (errno.EINVAL, errno.ENOSYS, errno.ENOTSUP, errno.EOPNOTSUPP):
            raise OSError(err, os.strerror(err), src)
    if kind(dst) is not None:
        raise FileExistsError(errno.EEXIST, 'exists', dst)
    os.rename(src, dst)
    return False


def sync_filesystem(fd: int) -> bool:
    """Flush EVERYTHING written to the filesystem `fd` lives on (`syncfs(2)`). True only when the kernel reported success;
    False when it failed or cannot be asked: the caller must then not claim the medium is safe to remove."""
    try:
        fn = _libc().syncfs
        return fn(fd) == 0
    except (AttributeError, OSError):
        return False
