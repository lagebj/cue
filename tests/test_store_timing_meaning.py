"""V4T T2 second remediation (F11): retention inspection verifies approved musical MEANING against the retained song the catalog
associates it with, through the T1 contract (`verify_approved_meaning`): the portable structure and cue count must match SOME retained
published revision of that song (a historical approval stays valid after later revisions). A failure is a stable integrity problem,
never READY, refuses collection, repairs and reinterprets nothing. Published-pin verification is T3. Real temporary filesystem."""
import hashlib
import json
import os
import unittest
from dataclasses import replace

from cue.domain import timing as T
from cue.domain.model import Cue, Extent, Layer, Song, SongRevision, Termination
from cue.store import errors as E
from cue.store import fsio
from tests import timingrig as R
from tests.storerig import rd
from tests.timingstorerig import SONG, TimingRig


def put(path, data):
    if os.path.exists(path):
        os.chmod(path, 0o600)
    with open(path, 'wb') as f:
        f.write(data)


class Base(unittest.TestCase):
    def setUp(self):
        self.r = TimingRig(enable=True, songs=('alpha', 'beta'))
        self.addCleanup(self.r.cleanup)
        self.r.observe(0)
        self.r.add_candidate(0)
        self.r.approve()

    def findings(self, st=None):
        st = st or self.r.store
        return st._timing_findings({d: o.size for d, o in st.catalog.objects.items()})

    def codes(self, st):
        return ' '.join(p.message for p in st.snapshot().problems if p.code == E.TIMING_DOCUMENT_INVALID)

    def obj(self, d):
        return os.path.join(self.r.root, 'objects', d)

    def stray(self):
        data = b'would normally be collected'
        d = hashlib.sha256(data).hexdigest()
        put(self.obj(d), data)
        return d

    def forge(self, mutate, new_objects=()):
        self.r.store.close()
        path = os.path.join(self.r.root, 'catalog.json')
        doc = json.loads(rd(path))
        for data in new_objects:
            d = hashlib.sha256(data).hexdigest()
            put(self.obj(d), data)
            doc['objects'][d] = {'size': len(data), 'category': 'timing'}
        mutate(doc)
        keep = {x for s in doc['timing']['songs'].values() for k in ('observations', 'candidates') for x in (e['digest'] for e in s[k])}
        keep |= {e[k] for s in doc['timing']['songs'].values() for e in s['revisions'] for k in ('revision_digest', 'profile_digest')}
        doc['objects'] = {d: o for d, o in doc['objects'].items() if o['category'] != 'timing' or d in keep}
        put(os.path.join(self.r.root, 'catalog.json'), fsio.dumps(doc))
        return self.r.reopen()

    def assert_refused_and_preserved(self, st, stray, why):
        self.assertIn(E.TIMING_DOCUMENT_INVALID, {p.code for p in st.snapshot().problems})
        self.assertIn(why, self.codes(st))
        self.assertNotEqual(st.state, 'ready')
        before = {n: rd(os.path.join(self.r.root, 'objects', n)) for n in os.listdir(os.path.join(self.r.root, 'objects'))}
        for _ in range(2):
            st.recover()
        st = self.r.reopen()
        st.recover()
        self.assertTrue(os.path.exists(self.obj(stray)))
        self.assertEqual({n: rd(os.path.join(self.r.root, 'objects', n)) for n in os.listdir(os.path.join(self.r.root, 'objects'))}, before)

    def song_with_three_cues(self):
        srcs = [self.r.source(70 + k) for k in range(3)]

        def edit(lib, new):
            cues = tuple(Cue(f'g-c{k}', f'cue {k}', Termination.LEGACY, (Layer(f'g-l{k}', new[k].asset_id, 'A', Extent.FINITE),)) for k in range(3))
            return replace(lib, songs=lib.songs + (Song('gamma', 'gamma', (SongRevision('r1', cues),)),))
        self.r.store.commit_library(sources=srcs, edit=edit, expected_generation=self.r.gen)


class CoherentMeaningTests(Base):
    def test_a_valid_approved_revision_for_the_current_structure_is_coherent(self):
        self.assertEqual(self.findings(), [])
        self.assertEqual(self.r.store.verify(), [])

    def test_a_historical_approval_stays_valid_after_the_song_gets_a_different_later_revision(self):
        asset = self.r.store.catalog.library.song(SONG).revisions[0].cues[0].layers[0].asset_id

        def revise(lib, new):
            lib = lib.begin_revision(SONG)
            d = lib.song(SONG).draft
            extra = Cue('alpha-extra', 'extra', Termination.LEGACY, (Layer('alpha-xl', asset, 'A', Extent.FINITE),))
            lib = replace(lib, songs=tuple(replace(s, draft=replace(d, cues=d.cues + (extra,))) if s.song_id == SONG else s for s in lib.songs))
            return lib.publish_draft(SONG, 'r2')
        self.r.store.commit_library(edit=revise, expected_generation=self.r.gen)
        self.assertEqual(len(self.r.store.catalog.library.song(SONG).revisions), 2)
        self.assertEqual(self.findings(), [])                                          # r1's meaning matches the retained r1
        st = self.r.reopen()
        st.recover()
        self.assertEqual(self.findings(st), [])
        self.assertEqual(st.state, 'ready')

    def test_equal_portable_structures_do_not_conflate_logical_song_identities(self):
        """`delta` has the same cue structure over the same audio as alpha, so the SAME portable structure; a revision record moved to
        delta still verifies (the meaning is coherent for it) and remains delta's own logical record: nothing is merged or re-keyed."""
        from tests.timingstorerig import two_cue_song
        alpha = self.r.store.catalog.library.song(SONG)
        ids = tuple(c.layers[0].asset_id for c in alpha.revisions[0].cues)
        self.r.store.commit_library(edit=lambda lib, new: replace(lib, songs=lib.songs + (two_cue_song('delta', 'r1', ids),)),
                                    expected_generation=self.r.gen)
        self.assertEqual(self.r.structure('delta').digest, self.r.structure(SONG).digest)
        rev = self.r.store.catalog.timing.song(SONG).revisions[0]

        def move(doc):
            songs = doc['timing']['songs']
            songs['delta'] = {'observations': [], 'candidates': [], 'revisions': songs[SONG]['revisions'], 'working': {}, 'current': None}
            songs[SONG]['revisions'] = []
        st = self.forge(move)
        self.assertEqual(self.findings(st), [])
        self.assertEqual([r.revision_id for r in st.catalog.timing.song('delta').revisions], [rev.revision_id])
        self.assertEqual(st.catalog.timing.song(SONG).revisions, ())


class IncoherentMeaningTests(Base):
    def test_an_approved_pair_associated_with_another_song_whose_structure_differs(self):
        self.song_with_three_cues()
        stray = self.stray()
        self.r.store.close()

        def move(doc):
            songs = doc['timing']['songs']
            songs['gamma'] = {'observations': [], 'candidates': [], 'revisions': songs[SONG]['revisions'], 'working': {}, 'current': None}
            songs[SONG]['revisions'] = []
        st = self.forge(move)
        self.assert_refused_and_preserved(st, stray, 'STRUCTURE_MISMATCH')

    def revision_forged(self, structure, cue_count):
        ts = self.r.store.catalog.timing.song(SONG)
        old = ts.revisions[0]
        return old, T.encode_document(R.revision(old.profile_digest, structure, cue_count))

    def forge_revision(self, structure, cue_count):
        old, data = self.revision_forged(structure, cue_count)
        new = hashlib.sha256(data).hexdigest()

        def swap(doc):
            doc['timing']['songs'][SONG]['revisions'][0]['revision_digest'] = new
        stray = self.stray()
        return self.forge(swap, [data]), stray

    def test_an_unknown_structure(self):
        st, stray = self.forge_revision('e' * 64, 2)
        self.assert_refused_and_preserved(st, stray, 'STRUCTURE_MISMATCH')

    def test_an_incorrect_cue_count(self):
        st, stray = self.forge_revision(self.r.structure().digest, 3)
        self.assert_refused_and_preserved(st, stray, 'STRUCTURE_MISMATCH')

    def test_a_missing_referenced_profile(self):
        old = self.r.store.catalog.timing.song(SONG).revisions[0]
        stray = self.stray()
        os.chmod(self.obj(old.profile_digest), 0o600)
        os.unlink(self.obj(old.profile_digest))
        st = self.r.reopen()
        self.assertIn(E.OBJECT_MISSING, {p.code for p in st.snapshot().problems})
        self.assertNotEqual(st.state, 'ready')
        st.recover()
        self.assertTrue(os.path.exists(self.obj(stray)))

    def test_a_revision_that_names_a_different_profile_than_its_record(self):
        a = self.r.store.catalog.timing.song(SONG).revisions[0]
        other = T.encode_document(replace(R.profile(), provenance=replace(R.profile().provenance, usable_ppt=777)))
        other_digest = hashlib.sha256(other).hexdigest()
        stray = self.stray()

        def swap(doc):
            doc['timing']['songs'][SONG]['revisions'][0]['profile_digest'] = other_digest
        st = self.forge(swap, [other])
        self.assert_refused_and_preserved(st, stray, 'PROFILE_MISMATCH')

    def test_historical_working_knowledge_stays_inspectable_and_discardable(self):
        """A draft edit must not make historical working knowledge impossible to inspect or discard."""
        self.r.add_candidate(1)
        ts = self.r.store.catalog.timing.song(SONG)
        self.assertEqual(self.findings(), [])
        cid = ts.current
        self.r.store.discard(SONG, candidate_id=cid, mode='rehearsal', authorised=True, idle=True, expected_generation=self.r.gen)
        self.assertIsNone(self.r.store.catalog.timing.song(SONG).current)


if __name__ == '__main__':
    unittest.main()
