"""Test infrastructure for the V4.3 archive: in-memory libraries and assets, a simulated writable target with FAT32-like
limits, helpers to export and to damage archives. REAL temporary files and real fsync; the target is a directory of the
devcontainer filesystem - NOT removable-media evidence (A42, A46 NOT RUN)."""
import hashlib
import io
import os
import shutil
import tempfile

from cue.archive import schema as A
from cue.archive import writer as W
from cue.domain.model import (Asset, ContentDigest, Cue, Draft, Extent, Layer, Library, Setlist, Song, SongRevision,
                              Termination)
from cue.store import layout as L


def blob(seed: int, n: int = 3000) -> bytes:
    out, h = b'', hashlib.sha256(f'blob{seed}'.encode()).digest()
    while len(out) < n:
        h = hashlib.sha256(h).digest()
        out += h
    return out[:n]


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


class FakeTarget:
    """A writable medium: a directory with a free-space figure, an optional file-size limit and an identity that can be
    removed or replaced."""

    def __init__(self, root, free=10 << 20, max_file=None):
        self.root, self._free, self.max_file_bytes = root, free, max_file
        self.present = True
        self.writable = True
        self.media_id = L.new_id()
        self.label = 'CUE_BACKUP'
        self.capacity_bytes = 1 << 30

    def free_bytes(self):
        return self._free

    def still_present(self, fresh=False):
        return self.present


def audio_library(n_songs=2, shared=False, bus_b=False, composite=False, draft=False):
    """A self-contained library of `n_songs` published songs. Returns (library, {digest: bytes})."""
    data, assets, songs = {}, [], []
    for k in range(1, n_songs + 1):
        seed = 1 if shared else k
        b = blob(seed, 2500 + 300 * seed)
        d = sha(b)
        data[d] = b
        aid = f'a-{d[:8]}'
        if aid not in [a.asset_id for a in assets]:
            assets.append(Asset(aid, f'track {seed}.wav', ContentDigest('sha256', d)))
        term = Termination.LEGACY
        layers = (Layer(f's{k}-l1', aid, 'A', Extent.FINITE),)
        if composite and k == 1:
            term = Termination.OPERATOR_ENDED
            layers = (Layer(f's{k}-l1', aid, 'A', Extent.INDEFINITE),)
        if bus_b and k == 1:
            term = Termination.FINITE
            layers = layers + (Layer(f's{k}-l2', aid, 'B', Extent.FINITE),)
        cue = Cue(f's{k}-c1', f'Cue {k}', term, layers)
        dr = None
        if draft and k == 1:
            b2 = blob(900, 1800)
            d2 = sha(b2)
            data[d2] = b2
            a2 = Asset(f'a-{d2[:8]}', 'take.wav', ContentDigest('sha256', d2))
            assets.append(a2)
            dr = Draft('r1', (Cue('s1-dc', 'Draft cue', Termination.LEGACY, (Layer('s1-dl', a2.asset_id, 'A', Extent.FINITE),)),))
        songs.append(Song(f's{k}', f'Song {k}', (SongRevision('r1', (cue,)),), dr))
    sl = Setlist('show', 'Show', tuple(s.song_id for s in songs))
    return Library(tuple(assets), tuple(songs), (sl,)), data


def pinned_build(lib, overrides=None, build_id='5a1d0c3e-6b7a-4f2e-9a11-0c2d3e4f5a6b'):
    """(BuildInfo, gains) for a published build of the library's setlist, with valid pinned gains (policy 'p1'); `overrides`
    maps asset id -> a full gain record to use instead of unity."""
    sl = lib.setlists[0]
    entries = tuple((sid, lib.song(sid).revisions[-1].revision_id) for sid in sl.songs)
    gains = {}
    for sid, rid in entries:
        for c in lib.song(sid).revision(rid).cues:
            for l in c.layers:
                d = next(a.digest.value for a in lib.assets if a.asset_id == l.asset_id)
                gains[l.asset_id] = {'state': 'unity', 'gain_db': 0.0, 'digest': d, 'policy_revision': 'p1',
                                     'target_lufs': -16.0, 'ceiling_dbtp': -1.0, 'lufs': -16.0, 'true_peak_dbtp': -6.0,
                                     'true_peak_bound_dbtp': -5.0, 'method': 'ebur128', 'tool': 'ffmpeg'}
    gains.update(overrides or {})
    policy = {'enabled': True, 'revision': 'p1', 'target_lufs': -16.0, 'true_peak_ceiling_dbtp': -1.0}
    return A.BuildInfo(build_id, sl.setlist_id, 7, policy, entries), gains


def make_source(lib=None, data=None, profile='performance', scope='setlist', song_ids=None, gains=None, creative=None,
                reserved=None, required=None, build=None):
    """An `ExportSource` over in-memory bytes, selecting the exact revisions the profile carries."""
    if lib is None:
        lib, data = audio_library()
    ids = song_ids or [s.song_id for s in lib.songs]
    from dataclasses import replace
    songs, out_songs = [], []
    by_id = {a.asset_id: a for a in lib.assets}
    for sid in ids:
        s = lib.song(sid)
        keep = s if profile == 'full' else replace(s, revisions=(s.revisions[-1],), draft=None)
        songs.append(keep)
    need = {l.asset_id for s in songs for r in s.revisions for c in r.cues for l in c.layers}
    need |= {l.asset_id for s in songs if s.draft for c in s.draft.cues for l in c.layers}
    sub = Library(tuple(a for a in lib.assets if a.asset_id in need), tuple(songs),
                  (lib.setlists[0],) if scope == 'setlist' else ())
    for s in songs:
        out_songs.append(A.SongOut(s.song_id, s.label, s.revisions[-1].revision_id, len(lib.song(s.song_id).revisions),
                                   A.song_closure(sub, s.song_id, profile)))
    closure = {d for so in out_songs for d in so.assets}
    sizes = {d: len(data[d]) for d in closure}
    return W.ExportSource(profile, scope, 'show' if scope == 'setlist' else None, sub, tuple(out_songs), sizes,
                          lambda d: io.BytesIO(data[d]), gains or {}, creative or {}, reserved or {},
                          tuple(required) if required else A.required_capabilities(sub), '1', build)


class Rig:
    def __init__(self, **tk):
        self.tmp = tempfile.mkdtemp(prefix='cue-archive-')
        self.media = os.path.join(self.tmp, 'media')
        os.mkdir(self.media)
        self.target = FakeTarget(self.media, **tk)

    def export(self, source=None, name='CUE_test', **kw):
        kw.setdefault('export_id', L.new_id())
        return W.export(source or make_source(), self.target, name, **kw)

    def path(self, *p):
        return os.path.join(self.media, *p)

    def cleanup(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
