"""V4T T3 test infrastructure: a real temporary store with two songs (`alpha`, `beta`), timing enabled, a setlist of both and the helpers to
approve a revision, publish with explicit timing pins and compare the byte-level state. Real files and fsync; none of it is appliance evidence."""
import contextlib
import os
from unittest import mock

from cue import normalization as N
from cue.domain import capabilities as CAP
from cue.domain import timing as T
from cue.loudness import Kind, Measurement
from cue.domain.model import Setlist
from tests.storerig import rd
from tests.timingstorerig import TimingRig

POL = N.NormalizationPolicy(True, -18.0, -2.0)


@contextlib.contextmanager
def timing_supported():
    """A strictly scoped SYNTHETIC capability configuration for tests that need a pinned build to be selectable (fault injection of a
    selection that is otherwise valid). Production never enables it; the real constant is untouched outside the block."""
    with mock.patch.object(CAP, 'PLAYBACK_CAPABILITIES', frozenset(CAP.PLAYBACK_CAPABILITIES | {CAP.ADAPTIVE_TIMING})):
        yield


def tree(root) -> dict:
    out = {}
    for base, _, names in os.walk(root):
        for n in names:
            p = os.path.join(base, n)
            out[os.path.relpath(p, root)] = rd(p)
    return out


class PinRig(TimingRig):
    def __init__(self, enable=True, songs=('alpha', 'beta'), **kw):
        super().__init__(enable=enable, songs=songs, **kw)
        self.store.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('both', 'AB', tuple(songs))),
                                  expected_generation=self.gen)

    def decisions(self):
        """An approved gain decision for every retained asset record, measured on the record's own content digest."""
        return {a.asset_id: N.decide(a.label, Measurement(Kind.VALID, a.digest.value, -12.0 - k % 8, -1.0 - (k % 8) / 4, 1.0, tool='ffmpeg 7.1.6'),
                                     POL) for k, a in enumerate(self.store.catalog.library.assets)}

    def approved(self, song='alpha', n=0, rev='r1', again=False):
        """Approve a new revision of `song` (a fresh working candidate each time) and return its catalog record."""
        self.add_candidate(n, song=song)
        self.approve(song, song_revision_id=rev)
        return self.store.catalog.timing.song(song).revisions[-1]

    def pin(self, rec, song='alpha'):
        return T.PublishedTimingPin(song, rec.revision_id, rec.revision_digest)

    def publish(self, *pins, setlist='both', **kw):
        return self.store.publish_build(setlist, policy=POL, decisions=self.decisions(), timing=list(pins) if pins else kw.pop('timing', None),
                                        **kw)

    def build_bytes(self, bid):
        return rd(os.path.join(self.root, 'builds', bid + '.json'))

    def state(self):
        st = self.store
        return (st.catalog.generation, st.selection.seq if st.selection else 0, tree(self.root))
