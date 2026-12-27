"""The media-observation boundary. `MediaSystem` only OBSERVES; formatting is a separate, privileged thing
(`cue.media.helper`). `LinuxMediaSystem` is read-only by construction (it has no mutating method and this package's
discovery code opens nothing for writing); `FakeMediaSystem` is the deterministic in-memory double used by tests and
simulation, including removal, replacement at the same kernel name and topology changes."""
import os
from dataclasses import replace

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


class LinuxMediaSystem(MediaSystem):
    """Read-only discovery from /sys, /proc and /dev. `store_paths`: paths of the durable Cue store (their disks are
    protected); `resolve_disk(path) -> kernel disk name | None` is injectable for tests."""

    def __init__(self, sys_root='/sys', proc_root='/proc', dev_root='/dev', store_paths=(), resolve_disk=None):
        self._sys, self._proc, self._dev = sys_root, proc_root, dev_root
        self._store_paths = tuple(store_paths)
        self._resolve = resolve_disk or self._default_resolve

    def _default_resolve(self, path: str) -> str | None:
        try:
            st = os.stat(path)
            link = os.path.realpath(os.path.join(self._sys, 'dev', 'block', f'{os.major(st.st_dev)}:{os.minor(st.st_dev)}'))
        except OSError:
            return None
        return facts._parent_disk(self._sys, os.path.basename(link))

    def scan(self) -> tuple:
        store = set()
        unresolved = False
        for p in self._store_paths:
            n = self._resolve(p)
            if n is None:
                unresolved = True
            else:
                store |= facts._slaves_closure(self._sys, n) or {n}
        devs = facts.read_devices(self._sys, self._proc, self._dev, store_disks=store)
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

    def scan(self) -> tuple:
        self.scans += 1
        return tuple(self.devices.values())
