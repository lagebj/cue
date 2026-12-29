"""A creative-resource rig on REAL temporary directories with the real storage-domain authority and simulated filesystem readings (fake probes and disks).
Nothing here is evidence about a real SSD or mount."""
import os
import shutil
import tempfile

from cue.storage import domains as D
from cue.storage import policy as P
from cue.storage.policy import GiB
from tests.storagerig import Clock, Disk

UUID = '3f1c2d4e-5a6b-4c7d-8e9f-0a1b2c3d4e5f'
PERF_UUID = 'bbbbbbbb-0000-4000-8000-000000000001'


class Rig:
    def __init__(self, mounted=True, creative_total=200 * GiB, reserve=10 * GiB, perf_reserve=15 * GiB, shared=False):
        self.tmp = tempfile.mkdtemp(prefix='cue-res-')
        self.perf = os.path.join(self.tmp, 'perf')
        self.cre = os.path.join(self.tmp, 'creative')
        os.mkdir(self.perf)
        os.mkdir(self.cre)
        self.clock = Clock()
        self.devs = {self.perf: 1, self.cre: 2 if mounted else 1}
        self.mounts = {self.perf} | ({self.cre} if mounted else set())
        self.disks = {1: Disk(self.clock, 100 * GiB), 2: Disk(self.clock, creative_total), 3: Disk(self.clock, 300 * GiB)}
        self.disks[1].set_used(300)
        self.disks[2].set_used(100)
        self.disks[3].set_used(100)
        self.uuids = {1: PERF_UUID, 2: UUID, 3: '99999999-0000-4000-8000-000000000003'}
        rig = self

        class Pr(D.Probes):
            def identify(self, path):
                if path not in rig.devs:
                    raise FileNotFoundError(path)
                return D.Identity(rig.devs[path], path in rig.mounts, rig.uuids.get(rig.devs[path]))

            def measure(self, path):
                ident = self.identify(path)
                return ident, rig.disks[ident.dev].measure(path)
        self.domains = D.StorageDomains(self.perf, P.Policy.build(perf_reserve), Pr(), D.CreativeSpec(self.cre, UUID, reserve, shared), self._measure, self.clock)
        self.domains.refresh()

    def _measure(self, path):
        return self.disks[self.devs[path]].measure(path)

    def refresh(self):
        self.domains.refresh()

    def unmount(self):
        self.devs[self.cre] = 1
        self.mounts.discard(self.cre)
        self.refresh()

    def substitute(self, dev=3):
        """Another filesystem is mounted at the creative path (a different disk)."""
        self.devs[self.cre] = dev
        self.mounts.add(self.cre)

    def ledger(self):
        return self.domains.authority(D.CREATIVE).ledger

    def set_used(self, nbytes, category='instruments'):
        led = self.ledger()
        led.set_usage({category: nbytes}, led.begin_scan())

    def cleanup(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def creative_entries(self):
        return sorted(os.listdir(self.cre))
