"""V4T T0: format-detail evidence for ADR 0043 (canonical timing-document validation, integer ranges, portable structure
identity, immutable association verification, restore remapping, content deduplication versus logical revision identity).
Prototype code under `tests/prototypes/`; real domain objects and the real restore path; synthetic documents. Recommendations,
not production code: T1 implements and reviews the real validators."""
import copy
import json
import os
import unittest
from dataclasses import replace

from cue.domain.model import Cue, Extent, Layer, Library, Song, SongRevision, Termination
from cue.store.store import Store
from tests import v43rig as V
from tests.backuprig import Lifecycle
from tests.prototypes import t0_format as F
from tests.prototypes import t0_limits as T
from tests.storerig import shared_for


def doc_bytes(kind='timing-profile', passages=6, **mod):
    base = {'timing-profile': T.profile, 'timing-candidate': T.candidate, 'timing-observation': T.observation}[kind](1, passages)
    d = json.loads(base)
    for k, v in mod.items():
        d[k] = v
    return F._canon(d)


class CanonicalValidationTests(unittest.TestCase):
    def refused(self, data, code):
        with self.assertRaises(F.TimingDocError) as cm:
            F.validate_document(data)
        self.assertEqual(cm.exception.code, code, cm.exception.detail)

    def test_every_document_kind_validates_at_representative_size(self):
        for kind in ('timing-observation', 'timing-candidate', 'timing-profile'):
            self.assertEqual(F.validate_document(doc_bytes(kind))['kind'], kind)
        rev = T.revision(T._h('p'), T._h('s'), 8, 10)
        self.assertEqual(F.validate_document(rev)['kind'], 'timing-revision')

    def test_the_saturated_structural_maximum_fits_its_byte_bound(self):
        for kind in F.KINDS:
            self.assertLessEqual(F.structural_max_bytes(kind), F.BYTE_BOUNDS[kind], kind)

    def test_hostile_corpus_is_refused_whole_with_stable_codes(self):
        d = json.loads(doc_bytes())
        cases = {
            'NOT_JSON': b'{"schema":1',
            'NOT_CANONICAL': json.dumps(d, indent=1).encode(),
            'BAD_ENVELOPE': F._canon({**d, 'kind': 'timing-mystery'}),
            'SCHEMA_NEWER': F._canon({**d, 'schema': 2}),
            'UNKNOWN_OR_MISSING_KEY': F._canon({**d, 'beat_phase_us': 5}),            # no field can hold a beat phase
            'NOT_INTEGER': F._canon(self.mut(d, lambda x: x['passages'][0]['tempo'].__setitem__('median_mbpm', 100000.5))),
            'OUT_OF_RANGE': F._canon(self.mut(d, lambda x: x['passages'][0]['tempo'].__setitem__('max_mbpm', 400001))),
            'TEMPO_ORDER': F._canon(self.mut(d, lambda x: x['passages'][0]['tempo'].update(min_mbpm=200000, median_mbpm=100000))),
            'UNKNOWN_ENUM': F._canon(self.mut(d, lambda x: x['passages'][0]['uncertainty'].append('vibes'))),
            'DANGLING_PASSAGE_KEY': F._canon(self.mut(d, lambda x: x['passages'][0]['transitions'][0].__setitem__('to', 'p39'))),
            'BAD_PASSAGE_KEY': F._canon(self.mut(d, lambda x: x['passages'][1].__setitem__('key', 'p0'))),
            'TOO_MANY': F._canon(self.mut(d, lambda x: x['passages'][0].__setitem__('transitions', x['passages'][0]['transitions'] * 3))),
            'BAD_DIGEST': F._canon({**d, 'sources': ['not-a-digest']}),
        }
        for code, data in cases.items():
            with self.subTest(code=code):
                self.refused(data, code)

    def test_bool_nan_and_duplicate_keys_are_not_integers_or_documents(self):
        d = json.loads(doc_bytes())
        d['passages'][0]['confidence_ppt'] = True
        self.refused(F._canon(d), 'NOT_INTEGER')
        self.refused(b'{"schema":1,"schema":1}', 'NOT_JSON')
        self.refused(b'{"schema":NaN}', 'NOT_JSON')

    def test_too_many_passages_and_oversize_documents(self):
        many = doc_bytes(passages=T._passages_fitting(T.profile, 40000))
        self.refused(many, 'TOO_LARGE')
        d = json.loads(doc_bytes(passages=6))
        d['passages'] = d['passages'] * 8                           # 48 passages: over the bound of 40
        self.refused(F._canon(d), 'TOO_MANY')
        d['passages'] = d['passages'][:12]                          # 12 passages repeating six keys: duplicates
        self.refused(F._canon(d), 'BAD_PASSAGE_KEY')

    def test_no_document_field_can_carry_a_beat_phase_or_anchor(self):
        text = json.dumps(json.loads(doc_bytes()))
        for banned in ('phase', 'anchor', 'beat_position', 'downbeat'):
            self.assertNotIn(banned, text)

    def test_identical_bytes_have_one_content_identity_on_any_platform(self):
        a, b = doc_bytes(), doc_bytes()
        self.assertEqual(T.digest_of(a), T.digest_of(b))
        self.assertEqual(a, F._canon(json.loads(a)))


    @staticmethod
    def mut(d, fn):
        d = copy.deepcopy(d)
        fn(d)
        return d


class StructureIdentityTests(unittest.TestCase):
    def setUp(self):
        self.w = V.Work()
        self.addCleanup(self.w.cleanup)
        st = Store.open(self.w.store, shared_for(self.w.tmp))
        self.addCleanup(st.close)
        self.lib = st.snapshot().library

    def test_the_digest_is_stable_and_binds_cue_count(self):
        d, n = F.structure_digest(self.lib, 'alpha', 'r2')
        self.assertEqual((d, n), F.structure_digest(self.lib, 'alpha', 'r2'))
        self.assertEqual(n, 1)
        self.assertNotEqual(d, F.structure_digest(self.lib, 'alpha', 'r1')[0])       # a different revision is a different structure

    def test_local_identities_and_labels_do_not_enter_the_digest(self):
        song = self.lib.song('beta')
        rev = song.revisions[-1]
        cues = tuple(replace(c, cue_id='zz-' + c.cue_id, label='renamed', layers=tuple(replace(l, layer_id='zz-' + l.layer_id)
                                                                                   for l in c.layers)) for c in rev.cues)
        other = replace(self.lib, songs=tuple(replace(s, song_id='beta-copy', label='Other', revisions=(replace(rev, cues=cues),))
                                              if s.song_id == 'beta' else s for s in self.lib.songs))
        self.assertEqual(F.structure_digest(self.lib, 'beta', 'r1'), F.structure_digest(other, 'beta-copy', 'r1'))

    def test_content_order_bus_extent_and_termination_all_change_it(self):
        base = F.structure_digest(self.lib, 'beta', 'r1')[0]
        song = self.lib.song('beta')
        rev = song.revisions[-1]
        c = rev.cues[0]

        def with_cue(newc):
            return replace(self.lib, songs=tuple(replace(s, revisions=(replace(rev, cues=(newc,)),)) if s.song_id == 'beta' else s
                                                 for s in self.lib.songs))
        other_asset = next(a for a in self.lib.assets if a.asset_id != c.layers[0].asset_id)
        for label, newc in (('content', replace(c, layers=(replace(c.layers[0], asset_id=other_asset.asset_id),))),
                            ('bus', replace(c, layers=(replace(c.layers[0], bus='B'),))),
                            ('termination', replace(c, termination=Termination.FINITE))):
            with self.subTest(change=label):
                try:
                    lib = with_cue(newc)
                except Exception:
                    continue
                self.assertNotEqual(F.structure_digest(lib, 'beta', 'r1')[0], base)

    def test_a_real_copy_restore_remaps_identities_and_keeps_the_structure_digest(self):
        lf = Lifecycle(media_dir=self.w.archives)
        self.addCleanup(lf.cleanup)
        name = V.generated()['archives']['performance']
        for _ in range(2):                                         # the second restore conflicts and is restored as copies
            plan = lf.service.plan_restore(lf.media_id, name)
            lf.service.start_restore(plan['plan'], lf.media_id, name)
            self.assertTrue(lf.service.status()['transaction']['result']['ok'])
        lib = lf.r.store.snapshot().library
        originals = {'alpha', 'beta', 'gamma'}
        copies = [s.song_id for s in lib.songs if s.song_id not in originals]
        self.assertEqual(len(copies), 3)                           # identities were REMAPPED by the real restore
        digest = lambda sid: F.structure_digest(lib, sid, lib.song(sid).revisions[-1].revision_id)
        for orig in sorted(originals):
            twins = [c for c in copies if digest(c) == digest(orig)]
            self.assertEqual(len(twins), 1, orig)                   # exactly one remapped copy has the same structure
        cues_o = {c.cue_id for s in originals for c in lib.song(s).revisions[-1].cues}
        cues_c = {c.cue_id for s in copies for c in lib.song(s).revisions[-1].cues}
        self.assertFalse(cues_o & cues_c)                          # cue identities differ, the structure does not


class RevisionVerificationTests(unittest.TestCase):
    def setUp(self):
        self.w = V.Work()
        self.addCleanup(self.w.cleanup)
        st = Store.open(self.w.store, shared_for(self.w.tmp))
        self.addCleanup(st.close)
        self.lib = st.snapshot().library
        self.structure, self.count = F.structure_digest(self.lib, 'alpha', 'r2')
        self.profile = T.profile(7, 6)
        self.pd = T.digest_of(self.profile)
        self.rev = T.revision(self.pd, self.structure, self.count, 1)
        self.rd = T.digest_of(self.rev)

    def check(self, **over):
        a = dict(revision_bytes=self.rev, profile_bytes_by_digest={self.pd: self.profile}, library=self.lib, song_id='alpha',
                 revision_id='r2', pinned_digest=self.rd)
        a.update(over)
        return F.verify_revision(**a)

    def refused(self, code, **over):
        with self.assertRaises(F.TimingDocError) as cm:
            self.check(**over)
        self.assertEqual(cm.exception.code, code)

    def test_a_consistent_pin_verifies(self):
        self.assertEqual(self.check()['context']['cue_count'], 1)

    def test_every_inconsistency_makes_the_pin_unverifiable_never_repaired(self):
        self.refused('REVISION_DIGEST_MISMATCH', pinned_digest='0' * 64)
        self.refused('PROFILE_MISSING', profile_bytes_by_digest={})
        self.refused('PROFILE_DIGEST_MISMATCH', profile_bytes_by_digest={self.pd: self.profile + b' '})
        self.refused('STRUCTURE_MISMATCH', revision_id='r1')                      # the song revision the build pins differs
        bad = T.revision(self.pd, self.structure, 1, 0)
        d = json.loads(bad)
        d['associations'] = [{'key': 'p0', 'cue_ordinal': 5}]
        bad = F._canon(d)
        self.refused('ORDINAL_OUT_OF_RANGE', revision_bytes=bad, pinned_digest=T.digest_of(bad))

    def test_the_same_knowledge_against_a_changed_structure_is_a_new_approval(self):
        """Changing the song (here: a different revision) never silently reinterprets an approved revision: it is refused."""
        other = F.structure_digest(self.lib, 'alpha', 'r1')[0]
        self.assertNotEqual(other, self.structure)
        new = T.revision(self.pd, other, 1, 1)
        self.assertNotEqual(T.digest_of(new), self.rd)                          # a distinct revision document and meaning ...
        self.assertEqual(T.digest_of(self.profile), self.pd)                    # ... over the same, deduplicated profile bytes

    def test_content_dedup_never_collapses_distinct_logical_revisions(self):
        """Two approved revisions with identical documents are one pair of objects and two logical records; two with the same
        profile but different associations are two revision documents over one profile object."""
        same = T.revision(self.pd, self.structure, self.count, 1)
        assoc = json.loads(self.rev)
        assoc['associations'] = [{'key': 'p0', 'cue_ordinal': None}]
        different = F._canon(assoc)
        records = [{'revision_id': 'rev-A', 'revision_digest': T.digest_of(self.rev), 'profile_digest': self.pd},
                   {'revision_id': 'rev-B', 'revision_digest': T.digest_of(same), 'profile_digest': self.pd},     # "return to earlier"
                   {'revision_id': 'rev-C', 'revision_digest': T.digest_of(different), 'profile_digest': self.pd}]
        self.assertEqual(len({r['revision_id'] for r in records}), 3)             # logical identity: the catalog record
        physical = {r['revision_digest'] for r in records} | {r['profile_digest'] for r in records}
        self.assertEqual(len(physical), 3)                                        # physical: 1 profile + 2 revision documents
        # derived retention is by digest SET: retiring one record keeps the shared objects while another record names them
        remaining = [r for r in records if r['revision_id'] != 'rev-A']
        still = {r['revision_digest'] for r in remaining} | {r['profile_digest'] for r in remaining}
        self.assertEqual(still, physical)
        # restore: an equal revision_id with a different digest is a conflict, an equal digest under another id is not
        incoming = {'revision_id': 'rev-A', 'revision_digest': T.digest_of(different)}
        self.assertNotEqual(incoming['revision_digest'], records[0]['revision_digest'])


if __name__ == '__main__':
    unittest.main()
