"""Removable-storage discovery and read-only mounting (ADR 0004, 0005).

Discovery uses `lsblk --json` (udev's view of the block layer) polled by the ingest loop; mounting
uses `udisksctl` so the Cue process itself needs no root privilege (a polkit rule grants only the
mount action, see deployment/). `parse_lsblk` is pure and fully unit-tested; the subprocess and
mount paths are exercised in tests with fake runners and verified for real only on the appliance.
"""
import contextlib
import json
import logging
import os
import re
import subprocess
from dataclasses import dataclass, field

from . import logs

SYSTEM_MOUNTS = ('/', '/boot', '/boot/efi', '/usr', '/var', '/home', '/etc', '/opt', '/srv', '/var/lib', '/var/lib/cue')
MOUNT_OPTIONS = 'ro,nosuid,nodev,noexec'
LSBLK = ['lsblk', '--json', '--bytes', '--output',
         'NAME,PATH,TYPE,TRAN,RM,HOTPLUG,RO,FSTYPE,LABEL,UUID,PARTUUID,MOUNTPOINTS,SIZE']


class SourceError(Exception):
    """The source could not be made available read-only (not a cache or playback fault)."""


@dataclass(frozen=True)
class Source:
    identity: str                   # stable: filesystem UUID (else partition UUID); never a /dev name
    device: str = ''                # current device node, runtime only (used for mounting)
    fstype: str = ''
    label: str | None = None        # informational only; never part of content identity
    mountpoints: tuple[str, ...] = ()
    size: int = 0

    def describe(self) -> str:
        return f'{self.fstype or "directory"} {self.label or self.identity[:13]}'


@dataclass
class Scan:
    sources: list[Source] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)   # eligibility decisions worth reporting


def _truthy(v) -> bool:
    return v in (True, 1, '1', 'true')


def _under(path: str, mount: str) -> bool:
    return mount == '/' or path == mount or path.startswith(mount.rstrip('/') + '/')


def parse_lsblk(data: dict, filesystems, cache_dir: str | None = None) -> Scan:
    """Select eligible removable filesystems from `lsblk --json` output.

    Eligible: a filesystem of a supported type on a USB-transport disk (partition or whole disk) with
    a stable identifier, on a disk none of whose filesystems carries the system or the cache.
    """
    scan = Scan()
    for disk in data.get('blockdevices', []):
        name = disk.get('name', '?')
        if disk.get('type') != 'disk' or disk.get('tran') != 'usb':
            continue   # other transports, loop, rom, and non-storage USB peripherals never appear here
        nodes = [disk] + list(disk.get('children') or [])
        mounts = [m for n in nodes for m in (n.get('mountpoints') or []) if m]
        sysmount = next((m for m in mounts if m in SYSTEM_MOUNTS or (cache_dir and _under(cache_dir, m))), None)
        if sysmount:
            scan.ignored.append(f'{name}: carries system or cache filesystem ({sysmount}); never a setlist source')
            continue
        leaves = list(disk.get('children') or []) or [disk]
        for n in leaves:
            nm = n.get('name', name)
            fstype = n.get('fstype')
            if not fstype:
                scan.ignored.append(f'{nm}: no filesystem')
            elif fstype not in filesystems:
                scan.ignored.append(f'{nm}: unsupported filesystem "{fstype}" (supported: {", ".join(filesystems)})')
            else:
                ident = n.get('uuid') and f'uuid:{n["uuid"]}' or n.get('partuuid') and f'partuuid:{n["partuuid"]}'
                if not ident:
                    scan.ignored.append(f'{nm}: no stable filesystem or partition identifier')
                    continue
                scan.sources.append(Source(ident, n.get('path') or f'/dev/{nm}', fstype, n.get('label'),
                                           tuple(m for m in (n.get('mountpoints') or []) if m), int(n.get('size') or 0)))
    scan.sources.sort(key=lambda s: s.identity)
    return scan


def readonly_flags(path: str, statvfs=os.statvfs) -> tuple[bool, list[str]]:
    """Actual mount state of `path`: (is read-only, missing hardening flags)."""
    flags = statvfs(path).f_flag
    missing = [n for n, bit in (('nosuid', os.ST_NOSUID), ('nodev', os.ST_NODEV), ('noexec', os.ST_NOEXEC))
               if not flags & bit]
    return bool(flags & os.ST_RDONLY), missing


def _run(argv, timeout):
    return subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          errors='replace', timeout=timeout)


class LsblkProvider:
    """Real removable-media provider. Lists via lsblk, mounts read-only via udisksctl."""

    def __init__(self, filesystems, cache_dir=None, mount_timeout: float = 30.0, run=_run, statvfs=os.statvfs):
        self.filesystems, self.cache_dir, self.timeout = tuple(filesystems), cache_dir, mount_timeout
        self._run, self._statvfs = run, statvfs

    def _lsblk(self, *extra) -> dict:
        p = self._run(LSBLK + list(extra), 10)
        if p.returncode != 0:
            raise SourceError(f'lsblk failed: {p.stderr.strip() or p.returncode}')
        try:
            return json.loads(p.stdout or '{}')
        except ValueError:
            raise SourceError('lsblk produced unparseable output')

    def scan(self) -> Scan:
        try:
            return parse_lsblk(self._lsblk(), self.filesystems, self.cache_dir)
        except (SourceError, OSError, subprocess.SubprocessError) as e:
            return Scan([], [f'device listing failed: {e}'])

    def _mountpoint(self, device: str) -> str | None:
        data = self._lsblk(device)
        for n in data.get('blockdevices', []):
            for m in n.get('mountpoints') or []:
                if m:
                    return m
        return None

    @contextlib.contextmanager
    def open(self, source: Source):
        """Yield the root of `source`, verified read-only. Unmounts only a mount this call created."""
        owned = False
        try:
            mp = self._mountpoint(source.device)
            if mp is None:
                try:
                    p = self._run(['udisksctl', 'mount', '--block-device', source.device,
                                   '--options', MOUNT_OPTIONS, '--no-user-interaction'], self.timeout)
                except (OSError, subprocess.SubprocessError) as e:
                    raise SourceError(f'cannot run udisksctl: {e}')
                if p.returncode != 0:
                    raise SourceError(f'mount failed: {p.stderr.strip() or p.stdout.strip() or p.returncode}')
                owned = True
                logs.event(logging.INFO, 'source_mounted', device=source.device, options=MOUNT_OPTIONS)
                mp = self._mountpoint(source.device)
                if mp is None:
                    raise SourceError('mounted but no mount point reported')
            ro, missing = readonly_flags(mp, self._statvfs)
            if not ro:
                raise SourceError(f'{mp} is mounted read-write'
                                  + ('' if owned else ' by another application; refusing to read it as a source'))
            if missing:
                logs.event(logging.WARNING, 'source_mount_flags', mountpoint=mp, missing=missing)
            yield mp
        except (OSError, subprocess.SubprocessError) as e:
            raise SourceError(str(e))
        finally:
            if owned:
                self._unmount(source)

    def _unmount(self, source: Source) -> None:
        try:
            p = self._run(['udisksctl', 'unmount', '--block-device', source.device, '--no-user-interaction'],
                          self.timeout)
            logs.event(logging.INFO if p.returncode == 0 else logging.WARNING, 'source_unmounted',
                       device=source.device, ok=p.returncode == 0, detail=p.stderr.strip() or None)
        except (OSError, subprocess.SubprocessError) as e:
            logs.event(logging.WARNING, 'source_unmount_failed', device=source.device, detail=str(e))


class DirectoryProvider:
    """Simulated removable source: a local directory treated exactly like a USB root by the import pipeline."""

    def __init__(self, directory: str):
        self.directory = os.path.realpath(directory)

    def scan(self) -> Scan:
        if os.path.isdir(self.directory):
            return Scan([Source('simulated:' + self.directory, self.directory, 'directory', 'simulated')])
        return Scan()

    @contextlib.contextmanager
    def open(self, source: Source):
        yield self.directory
