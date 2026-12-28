"""V4T T2 second remediation (F13): every externally supplied working association is validated (keys, values, containers) BEFORE it is
sorted, converted or looked up, with the canonical T1 passage-key validator. Malformed input is a stable domain refusal (TIMING_INVALID
or TIMING_STALE), never ValueError, TypeError, KeyError or AttributeError, and leaves retained knowledge byte-identical. Nothing is
inferred, selected or approved on the caller's behalf. Real temporary store."""
import os
import unittest

from cue.store import errors as E
from cue.store.errors import StoreError
from tests.storerig import rd
from tests.timingstorerig import MODE, SONG, TimingRig


class Base(unittest.TestCase):
    def setUp(self):
        self.r = TimingRig(enable=True)
        self.addCleanup(self.r.cleanup)
        self.cues = self.r.cue_ids()

    def good(self):
        return {'p0': None, 'p1': self.cues[0], 'p2': self.cues[1]}

    def bad_cases(self):
        c = self.cues
        yield 'unknown key', {'p0': None, 'p1': c[0], 'p2': c[1], 'ops': c[0]}
        yield 'key without numeric suffix', {'p0': None, 'p1': c[0], 'p': c[1]}
        yield 'non-numeric suffix', {'p0': None, 'p1': c[0], 'pX': c[1]}
        yield 'non-string key', {'p0': None, 'p1': c[0], 2: c[1]}
        yield 'tuple key', {'p0': None, 'p1': c[0], ('p', 2): c[1]}
        yield 'out of range key', {'p0': None, 'p1': c[0], 'p2': c[1], 'p40': c[0]}
        yield 'non canonical spelling', {'p0': None, 'p1': c[0], 'p02': c[1]}
        yield 'uppercase', {'p0': None, 'p1': c[0], 'P2': c[1]}
        yield 'negative', {'p0': None, 'p1': c[0], 'p-1': c[1]}
        yield 'missing association', {'p0': None, 'p1': c[0]}
        yield 'additional association', {'p0': None, 'p1': c[0], 'p2': c[1], 'p3': c[0]}
        yield 'empty', {}
        yield 'unknown cue', {'p0': None, 'p1': c[0], 'p2': 'nope'}
        yield 'p0 mapped to a cue', {'p0': c[0], 'p1': c[0], 'p2': c[1]}
        yield 'p1 mapped to null', {'p0': None, 'p1': None, 'p2': c[1]}
        yield 'list value', {'p0': None, 'p1': [c[0]], 'p2': c[1]}
        yield 'dict value', {'p0': None, 'p1': {'x': 1}, 'p2': c[1]}
        yield 'integer value', {'p0': None, 'p1': 3, 'p2': c[1]}
        yield 'not a mapping: list', [('p1', c[0])]
        yield 'not a mapping: string', 'p1'
        yield 'not a mapping: none', None
        yield 'not a mapping: int', 7

    def refuses(self, fn, label):
        gen, cat = self.r.gen, rd(os.path.join(self.r.root, 'catalog.json'))
        objects = sorted(os.listdir(os.path.join(self.r.root, 'objects')))
        try:
            fn()
        except StoreError as e:
            self.assertIn(e.code, (E.TIMING_INVALID, E.TIMING_STALE), f'{label}: {e.code} {e.detail}')
        except (ValueError, TypeError, KeyError, AttributeError) as e:
            self.fail(f'{label}: a Python exception escaped: {e!r}')
        else:
            self.fail(f'{label}: accepted')
        self.assertEqual((self.r.gen, rd(os.path.join(self.r.root, 'catalog.json'))), (gen, cat), label)
        self.assertEqual(sorted(os.listdir(os.path.join(self.r.root, 'objects'))), objects, label)
        self.assertEqual((os.listdir(os.path.join(self.r.root, 'pending')), os.listdir(os.path.join(self.r.root, 'staging'))), ([], []), label)


class CandidateCreationTests(Base):
    def test_every_malformed_association_is_a_stable_domain_refusal(self):
        for label, assoc in self.bad_cases():
            self.refuses(lambda: self.r.add_candidate(0, working=assoc), label)

    def test_the_review_reproduction_a_key_ops_is_not_a_valueerror(self):
        with self.assertRaises(StoreError) as c:
            self.r.add_candidate(0, working={'p0': None, 'p1': self.cues[0], 'ops': self.cues[1]})
        self.assertEqual((c.exception.code, c.exception.detail['reason']), (E.TIMING_INVALID, 'INVALID_PASSAGE_KEY'))

    def test_a_valid_association_with_and_without_p0_still_works(self):
        self.r.add_candidate(0)
        self.assertEqual(len(self.r.store.catalog.timing.song(SONG).candidates), 1)


class ObservationWithCandidateTests(Base):
    def test_every_malformed_association_on_the_combined_path_is_refused_and_nothing_is_retained(self):
        for label, assoc in self.bad_cases():
            self.refuses(lambda: self.r.store.observe(SONG, self.r.observation(3), candidate=self.r.candidate(3), working=assoc,
                                                      **MODE, expected_generation=self.r.gen), label)
        self.assertTrue(self.r.store.catalog.timing.song(SONG).empty)

    def test_the_combined_path_works_with_a_valid_association(self):
        self.r.store.observe(SONG, self.r.observation(3), candidate=self.r.candidate(3), working=self.good(), **MODE, expected_generation=self.r.gen)
        ts = self.r.store.catalog.timing.song(SONG)
        self.assertEqual((len(ts.observations), len(ts.candidates), dict(ts.working)), (1, 1, self.good()))


class ApprovalTests(Base):
    def test_every_malformed_reviewed_association_is_a_stable_domain_refusal(self):
        self.r.add_candidate(0)
        cur = self.r.store.catalog.timing.song(SONG).current_candidate
        for label, assoc in self.bad_cases():
            self.refuses(lambda: self.r.store.approve(SONG, song_revision_id='r1', candidate_id=cur.candidate_id, candidate_digest=cur.digest,
                                                      working=assoc, **MODE, idle=True, expected_generation=self.r.gen), label)
        self.assertEqual(self.r.store.catalog.timing.song(SONG).revisions, ())


class DiscardAndResetRequestTests(Base):
    def test_malformed_discard_and_reset_requests_are_domain_refusals(self):
        self.r.observe(0)
        self.r.add_candidate(0)
        gen = self.r.gen
        for kw in ({'observation': 5}, {'observation': ['x']}, {'candidate_id': None, 'observation': None}, {'candidate_id': {'a': 1}},
                   {'observation': 'f' * 64, 'candidate_id': 'x'}):
            with self.assertRaises(StoreError, msg=str(kw)) as c:
                self.r.store.discard(SONG, **kw, **MODE, idle=True, expected_generation=self.r.gen)
            self.assertIn(c.exception.code, (E.TIMING_REFUSED, E.TIMING_UNKNOWN, E.TIMING_INVALID), kw)
        for reviewed in (None, 'abc', 5, {'a': 1}, [1, 2], ['x'], ['x', 1], [None]):
            with self.assertRaises(StoreError, msg=str(reviewed)) as c:
                self.r.store.reset(SONG, reviewed=reviewed, mode='management', authorised=True, idle=True, expected_generation=self.r.gen)
            self.assertIn(c.exception.code, (E.TIMING_STALE, E.TIMING_REFUSED, E.TIMING_INVALID))
        self.assertEqual(self.r.gen, gen)


if __name__ == '__main__':
    unittest.main()
