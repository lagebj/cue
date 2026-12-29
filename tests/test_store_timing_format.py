"""V4T T2: catalog format 2 and the explicit one-way `enable_timing` transition (ADR 0043 sections 3 and 4). Real temporary store,
real files. Pure schema rules are exercised on the production decoder; nothing here is appliance evidence."""
import copy
import json
import os
import unittest

from cue.domain import timing as T
from cue.store import errors as E
from cue.store import fsio
from cue.store import schema as S
from cue.store import timing_records as TR
from cue.store.errors import StoreError
from tests.storerig import rd
from tests.timingstorerig import MODE, SONG, TimingRig

U1, U2, U3, U4 = ('11111111-1111-4111-8111-%012d' % n for n in (1, 2, 3, 4))
D = [('%064x' % n) for n in range(1, 40)]


def doc_with(rig, mutate):
    """The committed format 2 catalog as a dict, mutated, then decoded by the production decoder."""
    d = json.loads(rd(os.path.join(rig.root, 'catalog.json')))
    mutate(d)
    return S.decode_catalog(fsio.parse_json(fsio.dumps(d)), rig.store.store_id)


class Base(unittest.TestCase):
    def setUp(self):
        self.r = TimingRig(enable=True)
        self.addCleanup(self.r.cleanup)


class FormatTests(Base):
    def test_a_format1_catalog_encodes_exactly_as_before_and_carries_no_timing_key(self):
        r = TimingRig()
        self.addCleanup(r.cleanup)
        d = json.loads(rd(os.path.join(r.root, 'catalog.json')))
        self.assertEqual((d['format'], 'timing' in d), (1, False))
        self.assertIsNone(r.store.catalog.timing)

    def test_the_transition_makes_a_semantically_identical_format2_catalog_one_generation_later(self):
        r = TimingRig()
        self.addCleanup(r.cleanup)
        before = json.loads(rd(os.path.join(r.root, 'catalog.json')))
        r.enable()
        after = json.loads(rd(os.path.join(r.root, 'catalog.json')))
        self.assertEqual((after['format'], after['generation'], after['timing']), (2, before['generation'] + 1, {'songs': {}, 'archival': {'seq': 0, 'entries': [], 'truncated': False}}))   # F17: the transition establishes a complete, empty archival ledger (the only addition)
        for k in ('library', 'objects', 'builds', 'pins', 'extensions', 'store_id', 'kind'):
            self.assertEqual(after[k], before[k], k)

    def test_the_marker_selection_and_builds_stay_format_1(self):
        for name in ('STORE', 'selection.json'):
            p = os.path.join(self.r.root, name)
            if os.path.exists(p):
                self.assertEqual(json.loads(rd(p))['format'], 1, name)
        self.assertEqual(S.check_format({'format': 1}, 'x'), 1)

    def test_format_3_is_still_refused_as_newer(self):
        with self.assertRaises(StoreError) as c:
            S.check_format({'format': 3}, 'the catalog', 2)
        self.assertEqual(c.exception.code, E.UNSUPPORTED_FORMAT)

    def test_a_round_trip_is_byte_identical(self):
        self.r.observe(0)
        self.r.add_candidate(0)
        data = rd(os.path.join(self.r.root, 'catalog.json'))
        again = S.encode_catalog(S.decode_catalog(fsio.parse_json(data), self.r.store.store_id))
        self.assertEqual(again, data)


class StrictDecodingTests(Base):
    """Every deviation from the accepted schema is STORE_CORRUPT."""

    def corrupt(self, mutate):
        with self.assertRaises(StoreError) as c:
            doc_with(self.r, mutate)
        self.assertEqual(c.exception.code, E.STORE_CORRUPT)

    def song_doc(self, rec):
        return lambda d: d['timing']['songs'].update({SONG: rec})

    def rec(self, **over):
        base = {'observations': [], 'candidates': [], 'revisions': [], 'working': {}, 'current': None}
        base.update(over)
        return base

    def test_a_missing_timing_section_in_format2_is_corrupt(self):
        self.corrupt(lambda d: d.pop('timing'))

    def test_a_timing_section_in_format1_is_corrupt(self):
        r = TimingRig()
        self.addCleanup(r.cleanup)
        d = json.loads(rd(os.path.join(r.root, 'catalog.json')))
        d['timing'] = {'songs': {}}
        with self.assertRaises(StoreError) as c:
            S.decode_catalog(fsio.parse_json(fsio.dumps(d)), r.store.store_id)
        self.assertEqual(c.exception.code, E.STORE_CORRUPT)

    def test_unknown_keys_anywhere_are_corrupt(self):
        self.corrupt(lambda d: d['timing'].update(extra=1))
        self.corrupt(self.song_doc(self.rec(extra=1)))
        self.corrupt(self.song_doc(self.rec(observations=[{'digest': D[0], 'run_id': U1, 'seq': 1, 'x': 1}])))

    def test_an_unknown_state_is_corrupt(self):
        rv = {'revision_id': U1, 'index': 1, 'revision_digest': D[0], 'profile_digest': D[1], 'seq': 1, 'state': 'draft', 'supersedes': None}
        self.corrupt(self.song_doc(self.rec(revisions=[rv])))

    def test_an_unknown_song_is_corrupt(self):
        self.corrupt(lambda d: d['timing']['songs'].update({'nobody': self.rec(observations=[{'digest': D[0], 'run_id': U1, 'seq': 1}])}))

    def test_an_empty_song_record_is_corrupt(self):
        self.corrupt(self.song_doc(self.rec()))

    def test_invalid_identities_are_corrupt(self):
        self.corrupt(self.song_doc(self.rec(observations=[{'digest': 'zz', 'run_id': U1, 'seq': 1}])))
        self.corrupt(self.song_doc(self.rec(observations=[{'digest': D[0], 'run_id': 'not-a-uuid', 'seq': 1}])))

    def test_duplicates_are_corrupt(self):
        o = lambda n, run, seq: {'digest': D[n], 'run_id': run, 'seq': seq}
        self.corrupt(self.song_doc(self.rec(observations=[o(0, U1, 1), o(0, U2, 2)])))       # same document twice
        self.corrupt(self.song_doc(self.rec(observations=[o(0, U1, 1), o(1, U1, 2)])))       # same run twice
        self.corrupt(self.song_doc(self.rec(observations=[o(0, U1, 1), o(1, U2, 1)])))       # not strictly ordered

    def test_order_follows_the_catalog_sequence_not_the_clock(self):
        o = lambda n, run, seq: {'digest': D[n], 'run_id': run, 'seq': seq}
        self.corrupt(self.song_doc(self.rec(observations=[o(0, U1, 2), o(1, U2, 1)])))

    def test_a_sequence_beyond_the_generation_is_corrupt(self):
        self.corrupt(self.song_doc(self.rec(observations=[{'digest': D[0], 'run_id': U1, 'seq': 10 ** 6}])))

    def rv(self, n, **over):
        base = {'revision_id': '22222222-2222-4222-8222-%012d' % n, 'index': n, 'revision_digest': D[2 * n], 'profile_digest': D[2 * n + 1],
                'seq': n, 'state': 'approved', 'supersedes': None}
        base.update(over)
        return base

    def test_revision_indexes_are_dense_from_one(self):
        self.corrupt(self.song_doc(self.rec(revisions=[self.rv(2)])))

    def test_supersedes_must_name_an_earlier_record(self):
        self.corrupt(self.song_doc(self.rec(revisions=[self.rv(1, supersedes=U4)])))
        self.corrupt(self.song_doc(self.rec(revisions=[self.rv(1), self.rv(2, supersedes=self.rv(2)['revision_id'])])))

    def test_duplicate_logical_revisions_are_corrupt_but_equal_document_bytes_are_not(self):
        self.corrupt(self.song_doc(self.rec(revisions=[self.rv(1), self.rv(2, revision_id=self.rv(1)['revision_id'])])))
        same = [self.rv(1), self.rv(2, revision_digest=D[2], profile_digest=D[3], supersedes=self.rv(1)['revision_id'])]
        c = doc_with(self.r, lambda d: (d['timing']['songs'].update({SONG: self.rec(revisions=same)}),
                                        d['objects'].update({D[2]: {'size': 1, 'category': 'timing'}, D[3]: {'size': 1, 'category': 'timing'}})))
        self.assertEqual(len(c.timing.song(SONG).revisions), 2)       # two logical revisions, one pair of documents

    def test_a_candidate_may_not_be_based_on_an_unretained_revision(self):
        self.corrupt(self.song_doc(self.rec(candidates=[{'candidate_id': U1, 'digest': D[0], 'based_on': U4, 'seq': 1}])))

    def test_a_working_association_needs_a_candidate_and_p0_maps_to_null(self):
        self.corrupt(self.song_doc(self.rec(observations=[{'digest': D[0], 'run_id': U1, 'seq': 1}], working={'p0': {'cue_id': None}})))
        cand = [{'candidate_id': U1, 'digest': D[0], 'based_on': None, 'seq': 1}]
        self.corrupt(self.song_doc(self.rec(candidates=cand, working={'p0': {'cue_id': 'x'}})))
        self.corrupt(self.song_doc(self.rec(candidates=cand, working={'p1': {'cue_id': None}})))
        self.corrupt(self.song_doc(self.rec(candidates=cand, working={'p1': {'cue_id': 'c', 'extra': 1}})))

    def test_the_catalog_objects_must_equal_exactly_the_roots(self):
        self.corrupt(lambda d: d['objects'].update({D[5]: {'size': 1, 'category': 'timing'}}))
        o = {'digest': D[0], 'run_id': U1, 'seq': 1}
        self.corrupt(self.song_doc(self.rec(observations=[o])))                       # a root with no object entry
        self.corrupt(lambda d: (d['timing']['songs'].update({SONG: self.rec(observations=[o])}),
                                d['objects'].update({D[0]: {'size': 1, 'category': 'created'}})))   # wrong category


class EnableTests(Base):
    def make(self):
        r = TimingRig()
        self.addCleanup(r.cleanup)
        return r

    def enable(self, r, **over):
        a = dict(mode='management', authorised=True, idle=True, expected_generation=r.gen)
        a.update(over)
        return r.store.enable_timing(**a)

    def refuses(self, r, code, **over):
        gen = r.gen
        with self.assertRaises(StoreError) as c:
            self.enable(r, **over)
        self.assertEqual(c.exception.code, code)
        self.assertEqual((r.gen, r.store.catalog.timing), (gen, None))
        return c.exception

    def test_it_needs_management_authority_and_explicit_authorisation_and_idle_and_a_fresh_revision(self):
        r = self.make()
        for mode in ('performance', 'creative', 'rehearsal', 'nonsense', None):
            self.refuses(r, E.TIMING_WRITE_FORBIDDEN, mode=mode)
        for bad in (False, None, 'yes', 1):
            self.refuses(r, E.TIMING_REFUSED, authorised=bad)
        self.refuses(r, E.NOT_IDLE, idle=False)
        self.refuses(r, E.REVISION_CONFLICT, expected_generation=r.gen + 1)
        self.refuses(r, E.TIMING_REFUSED, expected_generation=None)

    def test_a_second_transition_is_refused_and_there_is_no_way_back(self):
        r = self.make()
        self.enable(r)
        gen = r.gen
        with self.assertRaises(StoreError) as c:
            self.enable(r)
        self.assertEqual((c.exception.code, c.exception.detail['reason']), (E.TIMING_REFUSED, 'ALREADY_ENABLED'))
        self.assertEqual(r.gen, gen)
        self.assertFalse(hasattr(r.store, 'disable_timing'))

    def test_the_transition_writes_no_object_build_selection_or_audio(self):
        r = self.make()
        objs, sel = sorted(os.listdir(os.path.join(r.root, 'objects'))), rd(os.path.join(r.root, 'selection.json'))
        builds = sorted(os.listdir(os.path.join(r.root, 'builds')))
        self.enable(r)
        self.assertEqual((sorted(os.listdir(os.path.join(r.root, 'objects'))), sorted(os.listdir(os.path.join(r.root, 'builds')))), (objs, builds))
        self.assertEqual(rd(os.path.join(r.root, 'selection.json')), sel)
        self.assertEqual((os.listdir(os.path.join(r.root, 'pending')), os.listdir(os.path.join(r.root, 'staging'))), ([], []))

    def test_it_is_refused_while_a_transaction_is_unresolved(self):
        r = self.make()
        r.store._intents.append(S.Intent('33333333-3333-4333-8333-333333333333', 'commit', r.gen, 0, ()))
        self.refuses(r, E.TIMING_REFUSED)
        r.store._intents.clear()

    def test_every_timing_mutator_on_a_format1_store_refuses_and_changes_nothing(self):
        r = self.make()
        doc = rd(os.path.join(r.root, 'catalog.json'))
        calls = [lambda: r.store.observe(SONG, r.observation(), **MODE, expected_generation=r.gen),
                 lambda: r.store.candidate(SONG, r.candidate(), working=r.working(), **MODE, expected_generation=r.gen),
                 lambda: r.store.approve(SONG, song_revision_id='r1', candidate_id=U1, candidate_digest=D[0], working={}, **MODE, idle=True,
                                         expected_generation=r.gen),
                 lambda: r.store.retire(SONG, U1, **MODE, idle=True, expected_generation=r.gen),
                 lambda: r.store.return_to_revision(SONG, U1, song_revision_id='r1', **MODE, idle=True, expected_generation=r.gen),
                 lambda: r.store.discard(SONG, observation=D[0], **MODE, idle=True, expected_generation=r.gen),
                 lambda: r.store.reset(SONG, reviewed=[], mode='management', authorised=True, idle=True, expected_generation=r.gen)]
        for k, call in enumerate(calls):
            with self.assertRaises(StoreError) as c:
                call()
            self.assertEqual(c.exception.code, E.TIMING_NOT_ENABLED, k)
        self.assertEqual(rd(os.path.join(r.root, 'catalog.json')), doc)       # no implicit migration

    def test_an_uncertain_store_refuses_the_transition(self):
        r = self.make()
        r.store._uncertain = {'txn': 'x', 'label': 'catalog.syncing', 'kind': 'commit'}
        with self.assertRaises(StoreError) as c:
            self.enable(r)
        self.assertEqual(c.exception.code, E.STORE_UNRECONCILED)
        r.store._uncertain = None

    def test_timing_is_not_a_playback_capability(self):
        from cue.domain.capabilities import PLAYBACK_CAPABILITIES
        self.assertNotIn('adaptive_timing', PLAYBACK_CAPABILITIES)


if __name__ == '__main__':
    unittest.main()
