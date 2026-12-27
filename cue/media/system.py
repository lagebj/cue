"""The media-observation boundary. `MediaSystem` only OBSERVES; formatting is a separate, privileged thing
(`cue.media.helper`). `LinuxMediaSystem` is read-only by construction (it has no mutating method and this package's
discovery code opens nothing for writing); `FakeMediaSystem` is the deterministic in-memory double used by tests and
simulation, including removal, replacement at the same kernel name and topology changes."""
import os
from dataclasses import replace

from ..store import fsio
from . import facts
from .model import RawDevice, make_media_id


class MediaSystem:
    def scan(self) -> tuple:
        """RawDevice for every whole disk currently present. Never raises for an absent or odd device."""
        raise NotImplementedError

    def find(self, media_id: str) -> RawDevice | None:
        """The present device whose appliance-assigned identity is `media_id`; None when absent or when its identity
        is not established. A replacement device has a different identity and is therefore never returned."""
        for d in self.scan():
            if d.identity and make_media_id(d.identity, d.size_bytes) == media_id:
                return d
        return None


    def verify_volume(self, raw: RawDevice, fd: int) -> str | None:
        """Is the open directory descriptor `fd` the ROOT OF THE MOUNTED FILESYSTEM of this exact device? None when it is;
        otherwise the reason ('NOT_MOUNTED' or 'MEDIA_CHANGED'). Fail closed: the base class cannot verify anything."""
        return 'MEDIA_CHANGED'

    def can_unmount(self) -> bool:
        """Whether this deployment can release a mounted medium. Cue Core is unprivileged and holds no mount capability: the
        Linux class says False, and physical release is then reported as unavailable, never advertised (R06)."""
        return False

    def unmount_volume(self, raw: RawDevice) -> bool:
        return False

    def sync_volume(self, fd: int) -> bool:
        """Flush the filesystem `fd` lives on. True only when the kernel confirmed it."""
        return fsio.sync_filesystem(fd)


class LinuxMediaSystem(MediaSystem):
    """Read-only discovery from /sys, /proc and /dev. `store_paths`: paths of the durable Cue store (their disks are
    protected); `resolve_disk(path) -> kernel disk name(s) | None` is injectable for tests."""

    def __init__(self, sys_root='/sys', proc_root='/proc', dev_root='/dev', store_paths=(), resolve_disk=None,
                 import_roots=()):
        self._import_roots = tuple(import_roots)
        self._sys, self._proc, self._dev = sys_root, proc_root, dev_root
        self._store_paths = tuple(store_paths)
        self._resolve = resolve_disk or self._default_resolve

    def _default_resolve(self, path: str):
        d = facts.disks_of_path(self._sys, path)
        return d

    def verify_volume(self, raw: RawDevice, fd: int) -> str | None:
        """The held descriptor must be a MOUNT ROOT (its device differs from its parent's: an unmounted mount point is just a
        directory of the appliance's own disk) whose device number is that of THIS device's partition (read from sysfs, never
        from a name). A directory on the internal SSD, another filesystem or a replacement device all fail."""
        try:
            st = os.fstat(fd)
            parent = os.stat('..', dir_fd=fd)
        except OSError:
            return 'MEDIA_CHANGED'
        if st.st_dev == parent.st_dev:
            return 'NOT_MOUNTED'
        part = raw.primary()
        want = facts._read(os.path.join(self._sys, 'class', 'block', part.name, 'dev'), 32) if part else None
        if want != f'{os.major(st.st_dev)}:{os.minor(st.st_dev)}':
            return 'MEDIA_CHANGED'
        return None

    def scan(self) -> tuple:
        store = set()
        unresolved = False
        for p in self._store_paths:
            n = self._resolve(p)
            if not n:
                unresolved = True
            else:
                store |= set(n) if not isinstance(n, str) else {n}
        devs = facts.read_devices(self._sys, self._proc, self._dev, store_disks=store, import_roots=self._import_roots)
        if unresolved:                       # the store's device is unknown: nothing may be called safe to erase
            devs = tuple(replace(d, unreadable=True) for d in devs)
        return devs


class FakeMediaSystem(MediaSystem):
    """Deterministic in-memory media. `roots` maps a kernel name to a real temporary directory standing in for the
    mounted volume (so targets can really be written in tests). Nothing here can touch a real device."""

    def __init__(self):
        self.devices: dict = {}
        self.scans = 0

    def add(self, dev: RawDevice) -> RawDevice:
        self.devices[dev.name] = dev
        return dev

    def remove(self, name: str) -> None:
        self.devices.pop(name, None)

    def replace_at(self, name: str, dev: RawDevice) -> None:
        """A different physical device appears under the same kernel name."""
        self.devices[name] = replace(dev, name=name)

    def mutate(self, name: str, **changes) -> None:
        self.devices[name] = replace(self.devices[name], **changes)

    unmount_supported: bool = True           # a deployment WITH a restricted release capability (a simulation of one)
    unmount_fails: bool = False              # the release is refused (busy, error)
    other_writer: bool = False               # another process still has the volume open for writing

    def can_unmount(self) -> bool:
        return self.unmount_supported

    def unmount_volume(self, raw: RawDevice) -> bool:
        if not self.unmount_supported or self.unmount_fails or self.other_writer:
            return False
        cur = self.devices.get(raw.name)
        if cur is None or cur.identity != raw.identity or cur.diskseq != raw.diskseq or cur.mount_root is None:
            return False
        parts = tuple(replace(p, mountpoints=()) for p in cur.partitions)
        self.devices[raw.name] = replace(cur, mount_root=None, partitions=parts)
        return True

    volume_fault: str | None = None          # simulate the volume no longer being the confirmed mount ('NOT_MOUNTED' ...)
    sync_fails: bool = False

    def verify_volume(self, raw: RawDevice, fd: int) -> str | None:
        """A directory stands in for the mounted volume. The held descriptor must still be THAT directory: if the path was
        unmounted and a different directory (the appliance's own disk) took its place, the inode differs and it is refused."""
        if self.volume_fault:
            return self.volume_fault
        try:
            a, b = os.fstat(fd), os.stat(raw.mount_root)
        except (OSError, TypeError):
            return 'MEDIA_CHANGED'
        return None if (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino) else 'MEDIA_CHANGED'

    def sync_volume(self, fd: int) -> bool:
        return not self.sync_fails and fsio.sync_filesystem(fd)

    def scan(self) -> tuple:
        self.scans += 1
        return tuple(self.devices.values())
