"""V4T T2 test infrastructure: a real temporary store (the storerig `Rig`) holding a two-cue song, with valid timing documents built through
the production constructors (`tests/timingrig.py`) against that song's EXACT structure. Real files and fsync; nothing here is evidence
about the appliance."""
from dataclasses import replace

from cue.domain import timing as T
from cue.domain.model import Cue, Extent, Layer, Song, SongRevision, Termination
from tests import timingrig as R
from tests.storerig import Rig

MODE = dict(mode='rehearsal', authorised=True)
SONG = 'alpha'


def two_cue_song(song_id=SONG, rev='r1', asset_ids=('a1', 'a2')):
    cues = tuple(Cue(f'{song_id}-c{k + 1}', f'cue {k + 1}', Termination.LEGACY,
                     (Layer(f'{song_id}-l{k + 1}', aid, 'A', Extent.FINITE),)) for k, aid in enumerate(asset_ids))
    return Song(song_id, song_id, (SongRevision(rev, cues),))


class TimingRig(Rig):
    """A store with one song (two cues, one published revision `r1`) and the helpers to build matching documents."""

    def __init__(self, enable=False, songs=(SONG,), **kw):
        super().__init__(**kw)
        self.songs = songs
        srcs = [self.source(10 + k) for k in range(2 * len(songs))]

        def edit(lib, new):
            for k, sid in enumerate(songs):
                lib = replace(lib, songs=lib.songs + (two_cue_song(sid, 'r1', (new[2 * k].asset_id, new[2 * k + 1].asset_id)),))
            return lib
        self.store.commit_library(sources=srcs, edit=edit, expected_generation=0)
        if enable:
            self.enable()

    @property
    def gen(self) -> int:
        return self.store.catalog.generation

    def enable(self):
        return self.store.enable_timing(mode='management', authorised=True, idle=True, expected_generation=self.gen)

    def structure(self, song=SONG, rev='r1'):
        return T.song_revision_structure(self.store.catalog.library, song, rev)

    def cue_ids(self, song=SONG):
        return [c.cue_id for c in self.store.catalog.library.songs[self.songs.index(song)].revisions[0].cues]

    def observation(self, n=0, song=SONG):
        st = self.structure(song)
        run = f'{n:08x}-9c3e-4d8a-8f41-2e6a7c9d0b15'
        base = R.observation()
        return T.encode_document(replace(base, run=replace(base.run, run_id=run),
                                         attribution=R.attribution(structure=st.digest, cue_count=st.cue_count)))

    def candidate(self, n=0, based_on=None):
        base = R.candidate()
        lin = replace(base.lineage, based_on=based_on, usable_ppt=880 + n)
        return T.encode_document(replace(base, lineage=lin))

    def working(self, song=SONG):
        c = self.cue_ids(song)
        return {'p0': None, 'p1': c[0], 'p2': c[1]}

    def observe(self, n=0, song=SONG, **kw):
        a = dict(MODE, expected_generation=self.gen)
        a.update(kw)
        return self.store.observe(song, self.observation(n, song), **a)

    def add_candidate(self, n=0, song=SONG, based_on=None, based_digest=None, **kw):
        a = dict(MODE, expected_generation=self.gen, working=self.working(song), based_on=based_on)
        a.update(kw)
        return self.store.candidate(song, self.candidate(n, based_digest), **a)

    def approve(self, song=SONG, **kw):
        ts = self.store.catalog.timing.song(song)
        cur = ts.current_candidate
        a = dict(song_revision_id='r1', candidate_id=cur.candidate_id, candidate_digest=cur.digest, working=dict(ts.working),
                 mode='rehearsal', authorised=True, idle=True, expected_generation=self.gen)
        a.update(kw)
        return self.store.approve(song, **a)
