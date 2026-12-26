"""Test infrastructure for the durable store (V4.2). REAL temporary filesystem (the devcontainer's), real files, real
fsync, real child-process death; simulated only where stated (fault injection by name, a fake `statvfs` for ENOSPC
pressure). Nothing here is evidence about the OptiPlex SSD (A21, A22 NOT RUN)."""
import functools
import hashlib
import io
import os
import shutil
import tempfile

from cue.domain.model import (Cue, Extent, Layer, Library, Setlist, Song, SongRevision, Termination)
from cue.storage import policy as P
from cue.store import schema as S
from cue.store.shared import SharedStorage
from cue.store.store import AssetSource, Store


@functools.lru_cache(maxsize=64)
def audio(seed: int, n: int = 2000) -> bytes:
    """Deterministic pseudo audio bytes (not decodable audio: the store never decodes)."""
    out, h = b'', hashlib.sha256(str(seed).encode()).digest()
    while len(out) < n:
        h = hashlib.sha256(h).digest()
        out += h
    return out[:n]


def rd(path) -> bytes:
    with open(path, 'rb') as f:
        return f.read()


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def shared_for(path, reserve=0, measure=None, policy=None) -> SharedStorage:
    return SharedStorage(path, policy or P.Policy.build(reserve), measure)


class Rig:
    """One temporary store root beside a scratch source directory."""

    def __init__(self, reserve=0, fault=None, create=True, measure=None, policy=None):
        self.tmp = tempfile.mkdtemp(prefix='cue-store-')
        self.root = os.path.join(self.tmp, 'library')
        self.src = os.path.join(self.tmp, 'src')
        os.mkdir(self.src)
        self.reserve, self.measure, self.policy = reserve, measure, policy
        self.shared = shared_for(self.tmp, reserve, measure, policy)
        self.store = Store.open(self.root, self.shared, create=create, fault=fault or (lambda n: None))

    def reopen(self, fault=None, reserve=None):
        self.store.close()
        self.shared = shared_for(self.tmp, self.reserve if reserve is None else reserve, self.measure, self.policy)
        self.store = Store.open(self.root, self.shared, fault=fault or (lambda n: None))
        return self.store

    def file(self, name, data: bytes) -> str:
        p = os.path.join(self.src, name)
        with open(p, 'wb') as f:
            f.write(data)
        return p

    def source(self, seed, label=None, n=2000, asset_id=None) -> AssetSource:
        data = audio(seed, n)
        return AssetSource(self.file(f'a{seed}.wav', data), len(data), label or f'track {seed}.wav', asset_id)

    def cleanup(self):
        try:
            self.store.close()
        except Exception:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)


def one_cue_song(song_id, label, asset_id, rev='r1', cue_id=None):
    cid = cue_id or f'{song_id}-c1'
    cue = Cue(cid, label, Termination.LEGACY, (Layer(f'{song_id}-l1', asset_id, 'A', Extent.FINITE),))
    return Song(song_id, label, (SongRevision(rev, (cue,)),))


def add_songs_and_setlist(specs, setlist_id='show', label='Show'):
    """An `edit` for Store.commit_library: `specs` is [(song_id, label, index into the new assets)] in setlist order;
    a repeated song id is one song referenced twice by the setlist."""
    def edit(lib, new):
        seen = []
        for sid, lab, k in specs:
            if sid not in seen:
                seen.append(sid)
                lib = _with_song(lib, one_cue_song(sid, lab, new[k].asset_id))
        return lib.with_setlist(Setlist(setlist_id, label, tuple(s for s, _, _ in specs)))
    return edit


def _with_song(lib, song):
    from dataclasses import replace
    return replace(lib, songs=lib.songs + (song,))


# -- fault injection --------------------------------------------------------------------------------------------------
import errno as _errno


class Recorder:
    """A fault hook that records every durable-transition boundary an operation announces."""

    def __init__(self):
        self.names = []

    def __call__(self, name):
        self.names.append(name)

    def boundaries(self):
        seen, out = set(), []
        for n in self.names:
            if n not in seen:
                seen.add(n)
                out.append(n)
        return out


def die_at(boundary, nth=1):
    """A fault hook that kills the current (child) process at the nth announcement of `boundary`: no handler, no
    flush, no close - what a killed or power-cut process leaves behind."""
    count = [0]

    def hook(name):
        if name == boundary:
            count[0] += 1
            if count[0] == nth:
                os._exit(9)
    return hook


def enospc_at(index):
    """A fault hook raising ENOSPC at the `index`th (0-based) physical write announcement."""
    count = [0]

    def hook(name):
        if name.startswith('write:'):
            if count[0] == index:
                count[0] += 1
                raise OSError(_errno.ENOSPC, 'No space left on device')
            count[0] += 1
    hook.count = count
    return hook


def run_child(fn) -> int:
    """Run `fn()` in a forked child and return its exit status; 9 means it died at its fault boundary, 0 that it
    finished, anything else is an unexpected error (the status is 3 and the traceback is printed to stderr)."""
    pid = os.fork()
    if pid == 0:
        try:
            fn()
            os._exit(0)
        except BaseException:
            import traceback
            traceback.print_exc()
            os._exit(3)
    _, status = os.waitpid(pid, 0)
    return os.WEXITSTATUS(status) if os.WIFEXITED(status) else 128 + os.WTERMSIG(status)


class Hook:
    """A re-armable fault hook for deterministic EXCEPTION injection (as opposed to process death): `arm(boundary,
    errno)` makes the nth announcement of `boundary` raise OSError(errno); `disarm()` makes it inert."""

    def __init__(self):
        self.boundary, self.err, self.nth, self.seen, self.fired = None, None, 1, 0, 0
        self.log = []

    def arm(self, boundary, err=_errno.EIO, nth=1):
        self.boundary, self.err, self.nth, self.seen = boundary, err, nth, 0

    def disarm(self):
        self.boundary = None

    def __call__(self, name):
        self.log.append(name)
        if name == self.boundary:
            self.seen += 1
            if self.seen == self.nth:
                self.fired += 1
                raise OSError(self.err, os.strerror(self.err))


def baseline(r):
    """Committed state many scenarios start from: two retained songs, a published and ACTIVE build. Returns its id."""
    r.store.commit_library(sources=[r.source(1), r.source(2)],
                           edit=add_songs_and_setlist([('alpha', 'Alpha', 0), ('beta', 'Beta', 1)]))
    b1 = r.store.publish_build('show')
    r.store.activate(b1, idle=True)
    return b1


def second_build(r):
    """Publish a second build (a renamed song) without activating it. Returns its id."""
    r.store.commit_library(edit=lambda lib, new: lib.rename_song('beta', 'Beta (new)'))
    return r.store.publish_build('show')
