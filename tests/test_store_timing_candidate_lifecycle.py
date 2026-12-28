"""V4T T2 (F06, decision D6): retained candidate HISTORY is distinct from the ONE current, approvable working candidate. Discarding
the current candidate never promotes an older one; approval validates every precondition before constructing a document and refuses
with a stable domain code, never KeyError, TypeError or ValueError. Real temporary store; no musical inference, no automatic approval."""
import json
import os
import unittest

from cue.store import errors as E
from cue.store import fsio
from cue.store.errors import StoreError
from tests.storerig import rd
from tests.timingstorerig import MODE, SONG, TimingRig


class Base(unittest.TestCase):
    def setUp(self):
        self.r = TimingRig(enable=True)
        self.addCleanup(self.r.cleanup)

    def ts(self):
        return self.r.store.catalog.timing.song(SONG)

    def discard(self, cid):
        return self.r.store.discard(SONG, candidate_id=cid, **MODE, idle=True, expected_generation=self.r.gen)

    def refuses(self, fn, *codes):
        gen = self.r.gen
        with self.assertRaises(StoreError) as c:
            fn()
        self.assertIn(c.exception.code, codes or (E.TIMING_INVALID, E.TIMING_STALE), c.exception.detail)
        self.assertEqual(self.r.gen, gen)
        self.assertEqual(os.listdir(os.path.join(self.r.root, 'pending')), [])
        return c.exception

    def two(self):
        self.r.add_candidate(0)
        self.r.add_candidate(1)
        a, b = self.ts().candidates
        return a, b


class CurrentVersusHistoryTests(Base):
    def test_the_latest_retained_candidate_is_current_only_because_it_was_made_current(self):
        a, b = self.two()
        self.assertEqual((self.ts().current, self.ts().current_candidate), (b.candidate_id, b))

    def test_discarding_the_only_candidate_leaves_no_current_candidate_and_no_association(self):
        self.r.add_candidate(0)
        self.discard(self.ts().current)
        self.assertEqual((self.ts().candidates, self.ts().current, dict(self.ts().working)), ((), None, {}))

    def test_discarding_the_latest_keeps_the_older_as_history_and_does_not_make_it_current(self):
        a, b = self.two()
        self.discard(b.candidate_id)
        ts = self.ts()
        self.assertEqual((ts.candidates, ts.current, ts.current_candidate, dict(ts.working)), ((a,), None, None, {}))

    def test_attempting_approval_after_discarding_the_current_candidate_is_a_domain_refusal_not_an_exception(self):
        a, b = self.two()
        self.discard(b.candidate_id)
        work = self.r.working()
        for cid, digest, w in ((a.candidate_id, a.digest, work), (a.candidate_id, a.digest, {}), (b.candidate_id, b.digest, work)):
            e = self.refuses(lambda: self.r.store.approve(SONG, song_revision_id='r1', candidate_id=cid, candidate_digest=digest,
                                                          working=w, **MODE, idle=True, expected_generation=self.r.gen))
            self.assertEqual(e.code, E.TIMING_STALE)
        self.assertEqual(self.ts().revisions, ())

    def test_discarding_an_older_candidate_leaves_the_current_one_and_its_association_untouched(self):
        a, b = self.two()
        work = dict(self.ts().working)
        self.discard(a.candidate_id)
        self.assertEqual((self.ts().candidates, self.ts().current, dict(self.ts().working)), ((b,), b.candidate_id, work))

    def test_a_new_valid_working_candidate_is_established_explicitly_and_is_then_approvable(self):
        a, b = self.two()
        self.discard(b.candidate_id)
        self.r.add_candidate(2)
        c = self.ts().candidates[-1]
        self.assertEqual((self.ts().current, [x.candidate_id for x in self.ts().candidates]), (c.candidate_id, [a.candidate_id, c.candidate_id]))
        self.r.approve()
        self.assertEqual(len(self.ts().revisions), 1)

    def test_reset_removes_working_knowledge_and_keeps_approved_revisions(self):
        self.r.observe(0)
        self.r.add_candidate(0)
        self.r.approve()
        self.r.add_candidate(1)
        ts = self.ts()
        reviewed = [o.digest for o in ts.observations] + [c.digest for c in ts.candidates]
        self.r.store.reset(SONG, reviewed=reviewed, mode='management', authorised=True, idle=True, expected_generation=self.r.gen)
        ts = self.ts()
        self.assertEqual((ts.observations, ts.candidates, ts.current, dict(ts.working), len(ts.revisions)), ((), (), None, {}, 1))

    def test_history_and_current_survive_a_restart_and_recovery(self):
        a, b = self.two()
        self.discard(b.candidate_id)
        before = self.r.store.catalog.timing
        st = self.r.reopen()
        st.recover()
        st = self.r.reopen()
        after = st.catalog.timing.song(SONG)
        self.assertEqual((after.candidates, after.current, dict(after.working)), ((a,), None, {}))
        self.assertEqual(st.catalog.timing, before.with_song(SONG, after))

    def test_a_current_candidate_survives_a_restart(self):
        a, b = self.two()
        st = self.r.reopen()
        self.assertEqual((st.catalog.timing.song(SONG).current, dict(st.catalog.timing.song(SONG).working)), (b.candidate_id, self.r.working()))


class ApprovalGuardTests(Base):
    def setUp(self):
        super().setUp()
        self.r.add_candidate(0)
        self.cur = self.ts().current_candidate

    def approve(self, **over):
        a = dict(song_revision_id='r1', candidate_id=self.cur.candidate_id, candidate_digest=self.cur.digest,
                 working=dict(self.ts().working), idle=True, expected_generation=self.r.gen, **MODE)
        a.update(over)
        return self.r.store.approve(SONG, **a)

    def test_stale_candidate_identity_and_digest_are_refused(self):
        self.assertEqual(self.refuses(lambda: self.approve(candidate_id='11111111-1111-4111-8111-111111111111')).code, E.TIMING_STALE)
        self.assertEqual(self.refuses(lambda: self.approve(candidate_digest='f' * 64)).code, E.TIMING_STALE)

    def test_the_association_must_be_exactly_the_one_reviewed(self):
        w = dict(self.ts().working)
        w['p1'] = self.r.cue_ids()[1]
        self.assertEqual(self.refuses(lambda: self.approve(working=w)).code, E.TIMING_STALE)

    def test_malformed_requests_are_domain_refusals_never_python_exceptions(self):
        for over in ({'working': None}, {'working': []}, {'working': 'x'}, {'song_revision_id': None}, {'song_revision_id': 7},
                     {'candidate_id': None}, {'candidate_digest': 5}, {'song_revision_id': 'nope'}):
            with self.subTest(over=over):
                self.refuses(lambda: self.approve(**over))

    def test_an_incomplete_stored_association_is_refused_with_a_stable_code(self):
        """A catalog that records a current candidate whose association is incomplete cannot be approved from (the decoder refuses to
        open it; and if the in-memory state were ever so, approval still refuses rather than raising KeyError)."""
        from cue.store import timing_records as TR
        ts = self.ts()
        broken = TR.TimingSong(ts.observations, ts.candidates, ts.revisions, {'p1': self.r.cue_ids()[0]}, ts.current)
        self.r.store.catalog = type(self.r.store.catalog)(
            self.r.store.catalog.store_id, self.r.store.catalog.generation, self.r.store.catalog.library, self.r.store.catalog.objects,
            self.r.store.catalog.builds, self.r.store.catalog.pins, self.r.store.catalog.extensions,
            self.r.store.catalog.timing.with_song(SONG, broken))
        e = self.refuses(lambda: self.approve(working={'p1': self.r.cue_ids()[0]}))
        self.assertEqual((e.code, e.detail.get('reason')), (E.TIMING_INVALID, 'WORKING_INCOMPLETE'))

    def test_an_association_naming_a_cue_the_target_revision_lacks_is_refused(self):
        self.refuses(lambda: self.approve(song_revision_id='r1', working={**self.ts().working, 'p1': 'no-such-cue'}))

    def test_p0_remains_optional_and_whole_song_approval_works(self):
        self.r.approve()
        self.assertEqual(len(self.ts().revisions), 1)

    def test_a_fresh_expected_generation_is_required(self):
        self.refuses(lambda: self.approve(expected_generation=self.r.gen - 1), E.REVISION_CONFLICT)
        self.refuses(lambda: self.approve(expected_generation=None), E.TIMING_REFUSED)

    def test_authorisation_and_idleness_are_enforced(self):
        self.refuses(lambda: self.approve(authorised=False), E.TIMING_REFUSED, E.TIMING_WRITE_FORBIDDEN)
        self.refuses(lambda: self.approve(idle=False), E.NOT_IDLE)


class CatalogRepresentationTests(Base):
    def test_the_catalog_names_the_current_candidate_and_rejects_an_inconsistent_one(self):
        self.r.add_candidate(0)
        path = os.path.join(self.r.root, 'catalog.json')
        doc = json.loads(rd(path))
        self.assertEqual(doc['timing']['songs'][SONG]['current'], self.ts().current)
        for bad in ('99999999-9999-4999-8999-999999999999', 'not-a-uuid'):
            self.r.store.close()
            d = json.loads(rd(path))
            d['timing']['songs'][SONG]['current'] = bad
            os.chmod(path, 0o600)
            with open(path, 'wb') as f:
                f.write(fsio.dumps(d))
            st = self.r.reopen()
            self.assertEqual(st.state, 'unavailable', bad)
            with open(path, 'wb') as f:
                f.write(fsio.dumps(doc))
            self.r.reopen()

    def test_a_working_association_without_a_current_candidate_is_corrupt(self):
        self.r.add_candidate(0)
        path = os.path.join(self.r.root, 'catalog.json')
        self.r.store.close()
        d = json.loads(rd(path))
        d['timing']['songs'][SONG]['current'] = None
        os.chmod(path, 0o600)
        with open(path, 'wb') as f:
            f.write(fsio.dumps(d))
        self.assertEqual(self.r.reopen().state, 'unavailable')


if __name__ == '__main__':
    unittest.main()
