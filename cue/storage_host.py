"""Host side of the storage domains (ADR 0044): the real, read-only probes and the optional `/etc/cue/storage.yaml`.

Kept outside `cue/storage` (which performs no file or directory access) and outside `cue/config.py` (the deployed runtime
configuration gains no storage setting; a `storage:` key there would be an unknown property). Like the display adapter's
`display.yaml`, the file is separate and optional: absent means a single-SSD installation, unchanged. Nothing on the playback,
HID or state path imports this module, and the deployed runtime does not use it yet.

    # /etc/cue/storage.yaml (optional)
    creative:
      directory: /srv/cue/creative
      filesystem_uuid: 3f1c2d4e-5a6b-4c7d-8e9f-0a1b2c3d4e5f   # required unless shared: true
      reserve_bytes: 10737418240                              # optional, at least 1 GiB (proposed default 10 GiB)
      shared: false                                           # true: deliberately the same filesystem as performance
"""
import errno
import os
import re
import time

import yaml

from .storage.domains import DEFAULT_CREATIVE_RESERVE, CreativeSpec, Identity, Probes
from .storage.policy import Sample

DEFAULT_PATH = '/etc/cue/storage.yaml'
MIN_RESERVE = 1 << 30
_UUID = re.compile(r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}')


class StorageSettingsError(Exception):
    def __init__(self, problems):
        self.problems = list(problems)
        super().__init__('; '.join(self.problems))


class HostProbes(Probes):
    """Read-only questions, collector use only. Identity and capacity of the creative filesystem come from ONE open
    directory descriptor (`fstat`, `fstatvfs`, the parent's device for the mount-point test), so a capacity is always the
    capacity of the filesystem that was identified; the path is then re-checked and a change during the measurement is an
    error, never a reading. The configured path must be a normalised path without symbolic links."""

    def __init__(self, clock=time.monotonic, by_uuid='/dev/disk/by-uuid'):
        self._clock, self._by_uuid = clock, by_uuid

    def _open(self, path: str) -> int:
        if os.path.realpath(path) != path:
            raise OSError(errno.ELOOP, 'the path contains a symbolic link or is not normalised', path)
        return os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)

    def _identity(self, fd: int) -> Identity:
        st = os.fstat(fd)
        parent = os.stat('..', dir_fd=fd)
        mount = st.st_dev != parent.st_dev or st.st_ino == parent.st_ino
        return Identity(st.st_dev, mount, self._uuid(st.st_dev))

    def _uuid(self, dev: int) -> str | None:
        try:
            for name in os.listdir(self._by_uuid):
                try:
                    if os.stat(os.path.join(self._by_uuid, name)).st_rdev == dev:
                        return name.lower()
                except OSError:
                    continue
        except OSError:
            pass
        return None

    def identify(self, path: str) -> Identity:
        fd = self._open(path)
        try:
            return self._identity(fd)
        finally:
            os.close(fd)

    def measure(self, path: str):
        fd = self._open(path)
        try:
            ident = self._identity(fd)
            vfs = os.fstatvfs(fd)
            sample = Sample(vfs.f_blocks * vfs.f_frsize, vfs.f_bfree * vfs.f_frsize, vfs.f_bavail * vfs.f_frsize, self._clock())
            if os.stat(path).st_dev != ident.dev:
                raise OSError(errno.ESTALE, 'the mount changed while measuring', path)
            return ident, sample
        finally:
            os.close(fd)


def parse(data, others=()) -> CreativeSpec | None:
    """Validate the content of storage.yaml. `others` are directories the creative directory must not overlap (the cache and
    the setlist source). No block-device name or capacity can be expressed."""
    if data is None:
        return None
    problems = []
    if not isinstance(data, dict):
        raise StorageSettingsError(['the storage configuration must be a mapping'])
    for k in data:
        if k != 'creative':
            problems.append(f'unknown property "{k}"')
    cr = data.get('creative')
    if cr is None:
        if problems:
            raise StorageSettingsError(problems)
        return None
    if not isinstance(cr, dict):
        raise StorageSettingsError(problems + ['"creative" must be a mapping'])
    for k in cr:
        if k not in ('directory', 'filesystem_uuid', 'reserve_bytes', 'shared'):
            problems.append(f'unknown property "creative.{k}"')
    d = cr.get('directory')
    if not isinstance(d, str) or not os.path.isabs(d) or d != os.path.normpath(d) or d == '/':
        problems.append('"creative.directory" must be a normalised absolute path such as /srv/cue/creative')
        d = None
    shared = cr.get('shared', False)
    if type(shared) is not bool:
        problems.append('"creative.shared" must be true or false')
        shared = False
    uuid = cr.get('filesystem_uuid')
    if uuid is not None and not (isinstance(uuid, str) and _UUID.fullmatch(uuid)):
        problems.append('"creative.filesystem_uuid" must be a filesystem UUID')
        uuid = None
    elif uuid is None and not shared:
        problems.append('"creative.filesystem_uuid" is required unless "shared" is true (an unidentified filesystem is never trusted)')
    reserve = cr.get('reserve_bytes', DEFAULT_CREATIVE_RESERVE)
    if type(reserve) is not int or reserve < MIN_RESERVE:
        problems.append('"creative.reserve_bytes" must be an integer of at least 1 GiB')
        reserve = DEFAULT_CREATIVE_RESERVE
    if d:
        for o in others:
            if o and (d == o or d.startswith(o.rstrip('/') + '/') or o.startswith(d.rstrip('/') + '/')):
                problems.append('"creative.directory" must not overlap the cache or setlist source directory')
    if problems:
        raise StorageSettingsError(problems)
    return CreativeSpec(d, uuid.lower() if uuid else None, reserve, shared)


def load(path: str = DEFAULT_PATH, others=()) -> CreativeSpec | None:
    """The creative spec, or None when the optional file does not exist (single-SSD installation)."""
    try:
        with open(path, encoding='utf-8') as f:
            data = yaml.safe_load(f)
    except FileNotFoundError:
        return None
    except (OSError, yaml.YAMLError) as e:
        raise StorageSettingsError([f'cannot read storage configuration {path}: {type(e).__name__}'])
    return parse(data, others)
