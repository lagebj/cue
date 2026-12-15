"""Shared M2 test rig: temp source/cache, stub validator, fault injection. All SIMULATED storage."""
import os

from cue.cache import CacheStore, Crash
from cue.config import CacheConfig
from cue.importer import Control, Importer
from cue.validate import ValidationResult
from tests.helpers import TempDirCase


class StubValidator:
    """Accepts any file whose content does not start with b'BAD' (no ffmpeg; fast)."""
    def __init__(self):
        self.seen = []

    def validate(self, cue):
        self.seen.append(cue.path)
        with open(cue.path, 'rb') as f:
            ok = not f.read(3) == b'BAD'
        return ValidationResult(cue.filename, ok, 0.1 if ok else None, None if ok else 'invalid audio')


class Faults:
    def __init__(self):
        self.at, self.hooks, self.hit = None, {}, []

    def __call__(self, name):
        self.hit.append(name)
        if name in self.hooks:
            self.hooks[name]()
        if name == self.at:
            raise Crash(name)


MIB = 1 << 20


class Rig(TempDirCase):
    """tmp/src<N> sources, tmp/cache store. `free` is a controllable free-space provider."""
    validator_class = StubValidator

    def setUp(self):
        super().setUp()
        self.cache_dir = os.path.join(self.tmp, 'cache')
        self.free = [10 ** 12]
        self.faults = Faults()
        self.n = 0
        self.store = self.new_store()
        self.store.open()
        self.importer = self.new_importer()

    def policy(self, **kw):
        base = dict(max_total_bytes=64 * MIB, max_setlist_bytes=16 * MIB, min_free_bytes=MIB, retain_previous=1)
        base.update(kw)
        return CacheConfig(self.cache_dir, **base)

    def new_store(self, **kw):
        return CacheStore(self.cache_dir, self.policy(**kw), ('wav', 'flac', 'mp3'),
                          free_bytes=lambda: self.free[0], fault=self.faults)

    def new_importer(self):
        self.validator = self.validator_class()
        return Importer(self.store, self.validator, ('wav', 'flac', 'mp3'), fault=self.faults)

    def reopen(self, **kw):
        self.store.close()
        self.faults.at = None
        self.store = self.new_store(**kw)
        report = self.store.open()
        self.importer = self.new_importer()
        return report

    def source(self, files: dict) -> str:
        """Create a new source directory (a 'USB root') from {name: bytes}."""
        self.n += 1
        d = os.path.join(self.tmp, f'src{self.n}')
        os.mkdir(d)
        for name, data in files.items():
            with open(os.path.join(d, name), 'wb') as f:
                f.write(data)
        return d

    def do_import(self, root, control=None, **kw):
        return self.importer.run(root, control or Control(**kw))

    def import_and_activate(self, files: dict):
        root = self.source(files)
        res = self.do_import(root)
        assert res.outcome == 'ready', res
        self.importer.activate(res.candidate)
        self.store.cleanup()
        return res

    def listing(self, sub):
        return sorted(os.listdir(os.path.join(self.cache_dir, sub)))


def setlist(seed: int, n: int = 2, size: int = 5000) -> dict:
    """Distinct synthetic setlist content per seed."""
    return {f'{i + 1:02d}_track{i}.wav': (f'{seed}-{i}-'.encode() * size)[:size] for i in range(n)}
