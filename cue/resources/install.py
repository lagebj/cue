"""Secure, bounded validation and atomic installation of a provider archive (ADR 0045; owner decisions CR-02, CR-03).

An archive is data. This module never runs anything it contains (no installer, script or plugin), never follows a link, never creates a device
node, never lets a member name choose a location outside the staging directory and never expands more than the declared bounds. It does no
networking: fetching is the business of an explicit preparation step elsewhere and is never done by the appliance on its own.

`inspect_zip` reports every problem without extracting. `install_zip` re-inspects, extracts into a private staging directory under the destination's
filesystem, verifies, then publishes with one atomic rename; on any failure the staging directory is removed and the destination is untouched.
Only ZIP archives have an adapter here; every other archive type is refused honestly as `unsupported_archive` (never guessed)."""
from __future__ import annotations

import hashlib
import os
import posixpath
import re
import shutil
import stat
import unicodedata
import zipfile
from dataclasses import dataclass, field

DEFAULT_MAX_MEMBERS = 200_000
DEFAULT_MAX_RATIO = 200            # expanded / compressed, per archive: beyond this is treated as an archive bomb
DEFAULT_MAX_NAME = 240
EXECUTABLE_SUFFIXES = ('.exe', '.dll', '.so', '.dylib', '.app', '.sh', '.bat', '.cmd', '.com', '.msi', '.pkg', '.dmg', '.vst', '.vst3', '.component', '.jar', '.py', '.js')
CODEC_SUFFIXES = {'.wav', '.flac', '.ogg', '.opus', '.sfz', '.sf2', '.sf3', '.dspreset', '.dslibrary', '.txt', '.md', '.pdf', '.json', '.xml', '.yaml', '.yml',
                  '.png', '.jpg', '.jpeg', '.ini', '.nki', '.nkc', '.nkr', '.nkx', '.aif', '.aiff', '.mp3', '.html', '.htm', '.rtf', '.lua', '.cfg', '.csv', '.sfark'}

UNSUPPORTED_ARCHIVE = 'unsupported_archive'
NOT_AN_ARCHIVE = 'not_an_archive'
HTML_NOT_ARCHIVE = 'html_instead_of_archive'
UNSAFE_PATH = 'unsafe_path'
LINK_MEMBER = 'link_member'
DEVICE_MEMBER = 'device_member'
EXECUTABLE_CONTENT = 'executable_content'
NAME_COLLISION = 'name_collision'
ARCHIVE_BOMB = 'archive_bomb'
TOO_MANY_MEMBERS = 'too_many_members'
EXPANSION_EXCEEDS_BUDGET = 'expansion_exceeds_budget'
SIZE_MISMATCH = 'size_mismatch'
DIGEST_MISMATCH = 'digest_mismatch'
MISSING_REFERENCE = 'missing_reference'
ENCRYPTED = 'encrypted_member'


@dataclass(frozen=True)
class Finding:
    code: str
    member: str | None
    detail: str


@dataclass(frozen=True)
class Report:
    findings: tuple
    members: int = 0
    compressed: int = 0
    expanded: int = 0
    archive_sha256: str | None = None
    unknown_suffixes: tuple = ()
    files: tuple = field(default=())            # ((safe relative path, size), ...)

    @property
    def ok(self) -> bool:
        return not self.findings


def sha256_file(path: str, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while True:
            b = f.read(chunk)
            if not b:
                return h.hexdigest()
            h.update(b)


def _safe_name(name: str):
    """The normalised relative path, or the reason it is unsafe."""
    if not name or len(name) > DEFAULT_MAX_NAME * 4:
        return None, 'empty or over-long name'
    if '\\' in name or '\x00' in name or any(ord(c) < 32 for c in name):
        return None, 'backslash or control character'
    if name.startswith('/') or (len(name) > 1 and name[1] == ':'):
        return None, 'absolute path'
    parts = name.rstrip('/').split('/')
    if any(p in ('', '.', '..') for p in parts):
        return None, 'empty, current or parent component'
    if any(len(p) > DEFAULT_MAX_NAME for p in parts):
        return None, 'over-long component'
    return posixpath.join(*parts), None


def inspect_zip(path: str, *, max_expanded: int, max_members: int = DEFAULT_MAX_MEMBERS, max_ratio: int = DEFAULT_MAX_RATIO,
                expected_sha256: str | None = None, expected_size: int | None = None) -> Report:
    """Everything wrong with the archive at `path`, without extracting any byte."""
    out: list = []
    try:
        size = os.path.getsize(path)
        with open(path, 'rb') as f:
            head = f.read(512)
    except OSError as e:
        return Report((Finding(NOT_AN_ARCHIVE, None, f'unreadable: {e.strerror or e}'),))
    low = head.lstrip().lower()
    if low.startswith((b'<!doctype html', b'<html', b'<?xml', b'<head', b'<body')) or b'<html' in low[:200]:
        return Report((Finding(HTML_NOT_ARCHIVE, None, 'the file is a web page (a login, checkout or error page), not the archive'),))
    if expected_size is not None and size != expected_size:
        out.append(Finding(SIZE_MISMATCH, None, f'{size} bytes, expected {expected_size}'))
    digest = sha256_file(path)
    if expected_sha256 is not None and digest != expected_sha256:
        out.append(Finding(DIGEST_MISMATCH, None, 'the content digest differs from the pinned one'))
    if head.startswith((b'Rar!', b'7z\xbc\xaf', b'\x1f\x8b', b'ustar')) or head[257:262] == b'ustar':
        out.append(Finding(UNSUPPORTED_ARCHIVE, None, 'only ZIP archives have an adapter; no other format is guessed'))
        return Report(tuple(out), 0, size, 0, digest)
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError):
        out.append(Finding(NOT_AN_ARCHIVE, None, 'not a readable ZIP archive'))
        return Report(tuple(out), 0, size, 0, digest)
    with zf:
        infos = zf.infolist()
        if len(infos) > max_members:
            out.append(Finding(TOO_MANY_MEMBERS, None, f'{len(infos)} members exceed {max_members}'))
            return Report(tuple(out), len(infos), size, 0, digest)
        expanded = 0
        seen: dict = {}
        files = []
        suffixes = set()
        for zi in infos:
            name = zi.filename
            safe, why = _safe_name(name)
            if safe is None:
                out.append(Finding(UNSAFE_PATH, name[:120], why))
                continue
            mode = (zi.external_attr >> 16) & 0xFFFF
            if zi.flag_bits & 0x1:
                out.append(Finding(ENCRYPTED, safe, 'an encrypted member cannot be validated'))
            if stat.S_ISLNK(mode):
                out.append(Finding(LINK_MEMBER, safe, 'a symbolic link is never created'))
                continue
            if mode and (stat.S_ISCHR(mode) or stat.S_ISBLK(mode) or stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode)):
                out.append(Finding(DEVICE_MEMBER, safe, 'a device node, FIFO or socket is never created'))
                continue
            key = unicodedata.normalize('NFC', safe).casefold()
            if key in seen and (seen[key] != safe or not zi.is_dir()):
                out.append(Finding(NAME_COLLISION, safe, f'collides with {seen[key]!r} on a case-insensitive or Unicode-normalising filesystem'))
            seen.setdefault(key, safe)
            if zi.is_dir():
                continue
            suffix = posixpath.splitext(safe)[1].lower()
            if suffix in EXECUTABLE_SUFFIXES or (mode & 0o111 and suffix not in CODEC_SUFFIXES):
                out.append(Finding(EXECUTABLE_CONTENT, safe, 'executable or installer content is never extracted or run'))
            elif suffix not in CODEC_SUFFIXES:
                suffixes.add(suffix or '(none)')
            expanded += zi.file_size
            files.append((safe, zi.file_size))
            if expanded > max_expanded:
                out.append(Finding(EXPANSION_EXCEEDS_BUDGET, None, f'expansion passes the {max_expanded} byte budget'))
                break
        if size and expanded / size > max_ratio:
            out.append(Finding(ARCHIVE_BOMB, None, f'expansion ratio {expanded / size:.0f} exceeds {max_ratio}'))
        names = {n for n, _ in files}
        lowered = {unicodedata.normalize('NFC', n).casefold() for n in names}
        for n in sorted(names):
            if n.lower().endswith('.sfz'):
                try:
                    text = zf.read(n)[:2_000_000].decode('utf-8', 'replace')
                except (zipfile.BadZipFile, RuntimeError, OSError):
                    continue
                base = posixpath.dirname(n)
                for m in re.finditer(r'(?im)^\s*(?:<[^>]+>\s*)*.*?\bsample\s*=\s*([^\r\n]+?)(?=\s+\w+=|\s*$)', text):
                    ref = m.group(1).strip().replace('\\', '/')
                    full = posixpath.normpath(posixpath.join(base, ref))
                    if full.startswith('..') or unicodedata.normalize('NFC', full).casefold() not in lowered:
                        out.append(Finding(MISSING_REFERENCE, n, f'sample {ref!r} is not in the archive'))
                        break
    return Report(tuple(out), len(infos), size, expanded, digest, tuple(sorted(suffixes)), tuple(sorted(files)))


class InstallError(Exception):
    def __init__(self, report: Report | None, message: str):
        self.report = report
        super().__init__(message)


def install_zip(archive: str, dest: str, *, max_expanded: int, expected_sha256: str | None = None, expected_size: int | None = None) -> Report:
    """Validate, extract into a private staging directory beside `dest` and publish with one rename. `dest` must not exist (a new version never
    silently replaces an installed one). Returns the report of what was installed. Nothing is run; on any failure nothing is left behind."""
    rep = inspect_zip(archive, max_expanded=max_expanded, expected_sha256=expected_sha256, expected_size=expected_size)
    if not rep.ok:
        raise InstallError(rep, 'the archive was refused: ' + '; '.join(sorted({f.code for f in rep.findings})))
    if os.path.lexists(dest):
        raise InstallError(rep, 'the destination version already exists; a new version never replaces it in place')
    parent = os.path.dirname(os.path.abspath(dest))
    os.makedirs(parent, exist_ok=True)
    staging = os.path.join(parent, '.staging-' + hashlib.sha256(os.path.abspath(dest).encode()).hexdigest()[:16])
    shutil.rmtree(staging, ignore_errors=True)
    os.mkdir(staging, 0o700)
    try:
        with zipfile.ZipFile(archive) as zf:
            written = 0
            for name, size in rep.files:
                target = os.path.join(staging, *name.split('/'))
                os.makedirs(os.path.dirname(target), exist_ok=True)
                n = 0
                with zf.open(name) as src, open(target, 'xb') as dst:
                    while True:
                        b = src.read(1 << 20)
                        if not b:
                            break
                        n += len(b)
                        written += len(b)
                        if n > size or written > max_expanded:
                            raise InstallError(rep, 'a member expanded beyond its declared size')
                        dst.write(b)
                    dst.flush()
                    os.fsync(dst.fileno())
                if n != size:
                    raise InstallError(rep, 'a member is shorter than declared')
                os.chmod(target, 0o644)
        os.rename(staging, dest)
        dfd = os.open(parent, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return rep


def tree_digest(root: str) -> tuple:
    """(sha256 over sorted relative paths, sizes and file digests, total bytes): the installed-content identity recorded next to the archive digest."""
    h = hashlib.sha256()
    total = 0
    for base, dirs, names in os.walk(root):
        dirs.sort()
        for n in sorted(names):
            p = os.path.join(base, n)
            rel = os.path.relpath(p, root).replace(os.sep, '/')
            size = os.path.getsize(p)
            total += size
            h.update(f'{rel}\0{size}\0{sha256_file(p)}\n'.encode())
    return h.hexdigest(), total
