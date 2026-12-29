"""V4T T1: canonical serialisation, golden vectors, content digests, portable structure identity, approved revision verification.

Golden vectors are a long-lived compatibility contract (tests/fixtures/timing/, docs/TIMING-DOCUMENTS.md section 10): their expected
digests are written here as literals so that a change to a fixture cannot silently confirm itself. Pure tests: no store, archive,
audio or hardware, and nothing in them is hardware evidence."""
import ast
import hashlib
import json
import os
import subprocess
import sys
import unittest
from dataclasses import replace

from cue.domain import fingerprint
from cue.domain import timing as T
from cue.domain.capabilities import PLAYBACK_CAPABILITIES
from cue.domain.model import Draft, Extent, Layer, Song, Termination
from tests import timingrig as R

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(ROOT, 'tests', 'fixtures', 'timing')

GOLDEN_DIGESTS = {
    'observation.json': 'a5463a22cdc0fe94510c794f69d2d4e95d49290842a8a5bb6b43b1117f8d2843',
    'candidate.json': 'b80cc2e1d03f89cb1aab693724336200cb7514e55a7026a207264d343ca065b4',
    'profile.json': '0dc7c0df1c1bd07442acae28a329acf078056208055baf592df47b827ac69497',
    'revision.json': 'a03a5e2fd0d3cd264ea1272fa661910568157f9e17513c2ac68c65295a4107e0',
}
GOLDEN_KINDS = {'observation.json': T.OBSERVATION, 'candidate.json': T.CANDIDATE, 'profile.json': T.PROFILE, 'revision.json': T.REVISION}
V43_FINGERPRINTS = ('deb3d0b1b816db684e0b97baa8c0b7b60d69e3f547b4a28c25c2d3fcea2114ab',
                    '266e1eaf3ac1ce88cb1983f3faf6131485709522422b2c25b063543f1c2dfffa')   # song_fingerprints(R.library(), 'alpha'), V4.3
GOLDEN_PASSAGE_ONLY = {   # specific passages p1 and p2 without the whole-song passage p0
    'observation-passage-only.json': '93585d8be9a6cb1a630498f2439cec4caeb3f3c469bfa63dd9fe89aca9420a02',
    'candidate-passage-only.json': '2be1a508d48a28821760e4dbf49fe8a2fb37bc42d89fc6bc31ffc9ce8294c0b1',
    'profile-passage-only.json': '22295f458052c918474b42abc48af26be17804e9c74aab44cea6bb31cfbbbe5c',
    'revision-passage-only.json': 'ee9cc7f4b3d95273bf6aedbd30657d84b07b5cf4a944f130903602d862f9c8b5',
}
GOLDEN_STRUCTURE = 'b54d441e271beb3b35fa4dd2c2d9985f008e7130c1070da96f2f1cf3d8780bb8'
GOLDEN_SATURATED = {   # the maximum documents of R.saturated_documents(): every limit, 64 escaped characters in each text field
    T.OBSERVATION: '99de76780ead8acd58235f37ec46094aa5146d019aece381afc12fd0f030c394',
    T.CANDIDATE: '669d16997b84b964fa1e96dacdb42c28c65c4b98899673328db74ef32b1929a5',
    T.PROFILE: '156ee7598061e97298ac80ebc60ec06cff11c1325ab80d5782261a2e3416ffe2',
    T.REVISION: 'a5336b5169c3a4bddc69ba372e5314cee650bf444fb269b4d2ef78ec844aeb55',
}


def read(name):
    with open(os.path.join(FIXTURES, name), 'rb') as f:
        return f.read()


def refused(tc, code, fn, *a, **kw):
    with tc.assertRaises(T.TimingError) as cm:
        fn(*a, **kw)
    tc.assertEqual(cm.exception.code, code, str(cm.exception))
    return cm.exception


class CanonicalSerialisationTests(unittest.TestCase):
    def test_the_canonical_rules_on_a_tiny_value(self):
        self.assertEqual(T.canonical_json({'b': [1, 2], 'a': {'z': None, 'y': 'q"\\'}}), b'{"a":{"y":"q\\"\\\\","z":null},"b":[1,2]}')
        self.assertEqual(T.canonical_json({'k': 'café \U0001f600'}), b'{"k":"caf\\u00e9 \\ud83d\\ude00"}')   # ASCII-escaped, lowercase hex
        with self.assertRaises(ValueError):
            T.canonical_json({'x': float('nan')})
        self.assertTrue(T.canonical_json({'k': 1}).isascii())

    def test_documents_are_ascii_sorted_whitespace_free_integer_only(self):
        for kind, d in R.all_documents().items():
            data = T.encode_document(d)
            self.assertTrue(data.isascii(), kind)
            self.assertNotIn(b'\n', data)
            obj = json.loads(data)
            self.assertEqual(json.dumps(obj, sort_keys=True, separators=(',', ':')).encode(), data)     # sorted, no whitespace
            self.assertFalse(data.startswith((b' ', b'\n')) or data.endswith((b' ', b'\n')))
            self.assertFalse(any(type(v) is float for _, v in R.paths(obj)))

    def test_special_characters_escape_deterministically_and_round_trip(self):
        for text in ('plain', 'say "hi"', 'back\\slash', '"\\"\\"', '{"a":[1,2]}', ' inner  spaces ok'.strip(), '~!@#$%^&*()_+-=[]{}|;:,.<>/?'):
            a = T.Algorithm(text, 'v1')
            doc = R.profile(provenance=T.ApprovedProvenance(a, 1, 1, R.evidence(1, 0, 0), ()))
            data = T.encode_document(doc)
            self.assertEqual(T.decode_document(data), doc)
            self.assertTrue(data.isascii())
            self.assertEqual(data, T.encode_document(T.decode_document(data)))          # encode(decode(x)) == x
        data = T.encode_document(R.profile(provenance=T.ApprovedProvenance(T.Algorithm('a"b\\c', 'v'), 1, 1, R.evidence(1, 0, 0), ())))
        self.assertIn(b'"name":"a\\"b\\\\c"', data)
        # a valid document uses no escape other than backslash-quote and backslash-backslash
        for kind, d in R.saturated_documents().items():
            data = T.encode_document(d)
            self.assertEqual(len(set(__import__('re').findall(rb'\\(.)', data))), 2, kind)

    def test_encoding_a_new_object_and_validating_existing_bytes_are_different_operations(self):
        d = R.profile()
        canonical = T.encode_document(d)
        sloppy = json.dumps(json.loads(canonical), indent=1).encode()
        self.assertEqual(T.decode_document(canonical), d)
        refused(self, T.NOT_CANONICAL, T.decode_document, sloppy)           # never silently rewritten into another identity
        self.assertNotEqual(T.content_digest(sloppy), T.content_digest(canonical))
        self.assertEqual(T.encode_document(T.decode_document(canonical)), canonical)

    def test_encoding_revalidates_the_object_rather_than_trusting_it(self):
        d = R.profile()
        object.__setattr__(d.passages[0].tempo, 'min_mbpm', 125_000)    # above the median, still in range                  # a corrupted instance (not reachable normally)
        refused(self, T.INVALID_TEMPO_ORDER, T.encode_document, d)
        refused(self, T.INVALID_TYPE, T.encode_document, {'kind': T.PROFILE})
        refused(self, T.INVALID_TYPE, T.validate_document, 'text')

    def test_digest_and_verification_primitives(self):
        data = T.encode_document(R.profile())
        digest = T.content_digest(data)
        self.assertEqual(digest, hashlib.sha256(data).hexdigest())
        self.assertEqual(digest, T.document_digest(R.profile()))
        T.verify_content_digest(data, digest)
        refused(self, T.DIGEST_MISMATCH, T.verify_content_digest, data + b' ', digest)
        refused(self, T.DIGEST_MISMATCH, T.verify_content_digest, data, R.sha(1))
        for bad in (digest.upper(), digest[:-1], 'x', None, 5):
            refused(self, T.INVALID_DIGEST, T.verify_content_digest, data, bad)
        refused(self, T.INVALID_TYPE, T.content_digest, 'text')
        self.assertEqual(T.content_digest(bytearray(data)), digest)

    def test_validate_document_accepts_a_valid_document_and_returns_nothing(self):
        for d in R.all_documents().values():
            self.assertIsNone(T.validate_document(d))


class GoldenVectorTests(unittest.TestCase):
    def test_every_document_kind_has_a_golden_vector_with_a_fixed_digest(self):
        self.assertEqual({GOLDEN_KINDS[n] for n in GOLDEN_DIGESTS}, set(T.KINDS))
        for name, digest in GOLDEN_DIGESTS.items():
            with self.subTest(vector=name):
                data = read(name)
                self.assertEqual(hashlib.sha256(data).hexdigest(), digest)
                doc = T.decode_document(data, expected_kind=GOLDEN_KINDS[name])
                self.assertEqual(T.encode_document(doc), data)
                self.assertEqual(T.document_digest(doc), digest)

    def test_the_vectors_are_what_the_rig_builds_so_they_cannot_drift_apart(self):
        for kind, d in R.all_documents().items():
            name = next(n for n, k in GOLDEN_KINDS.items() if k == kind)
            self.assertEqual(T.encode_document(d), read(name), name)

    def test_the_passage_only_vectors_are_golden_too_and_hold_no_whole_song_passage(self):
        built = R.passage_only_documents()
        for kind, name in (('timing-observation', 'observation-passage-only.json'), ('timing-candidate', 'candidate-passage-only.json'),
                           ('timing-profile', 'profile-passage-only.json'), ('timing-revision', 'revision-passage-only.json')):
            with self.subTest(vector=name):
                data = read(name)
                self.assertEqual(hashlib.sha256(data).hexdigest(), GOLDEN_PASSAGE_ONLY[name])
                doc = T.decode_document(data, expected_kind=kind)
                self.assertEqual(T.encode_document(doc), data)
                self.assertEqual(doc, built[kind])
                self.assertNotIn(b'"p0"', data)
        self.assertEqual(json.loads(read('MANIFEST.json'))['passage_only'][
            'revision-passage-only.json']['sha256'], GOLDEN_PASSAGE_ONLY['revision-passage-only.json'])
        self.assertEqual(T.decode_document(read('revision-passage-only.json')).profile, GOLDEN_PASSAGE_ONLY['profile-passage-only.json'])

    def test_the_structure_vector(self):
        data = read('structure.json')
        self.assertEqual(hashlib.sha256(data).hexdigest(), GOLDEN_STRUCTURE)
        lib = R.library()
        self.assertEqual(T.song_revision_structure(lib, 'alpha', 'r1'), T.PortableStructure(GOLDEN_STRUCTURE, 2))
        self.assertEqual(T.canonical_json(T.structure_description(lib.song('alpha').revision('r1'),
                                                                 {a.asset_id: a.digest for a in lib.assets})), data)
        desc = json.loads(data)
        self.assertEqual((desc['kind'], desc['version']), ('cue-timing-structure', T.STRUCTURE_IDENTITY_VERSION))

    def test_the_golden_revision_binds_the_golden_profile_and_structure(self):
        rev = T.decode_document(read('revision.json'))
        self.assertEqual(rev.profile, GOLDEN_DIGESTS['profile.json'])
        self.assertEqual(rev.context, T.RevisionContext(GOLDEN_STRUCTURE, 2))

    def test_the_manifest_agrees_with_the_files_and_with_these_literals(self):
        m = json.loads(read('MANIFEST.json'))
        for name, entry in m['documents'].items():
            self.assertEqual(entry['sha256'], GOLDEN_DIGESTS[name])
            self.assertEqual(entry['bytes'], len(read(name)))
            self.assertEqual(entry['kind'], GOLDEN_KINDS[name])
        self.assertEqual(m['structure']['sha256'], GOLDEN_STRUCTURE)

    def test_the_maximum_documents_have_golden_digests_too(self):
        for kind, d in R.saturated_documents().items():
            self.assertEqual(T.document_digest(d), GOLDEN_SATURATED[kind], kind)

    def test_a_vector_with_any_byte_changed_is_refused_or_has_a_different_identity(self):
        for name in GOLDEN_DIGESTS:
            data = read(name)
            for i in (0, len(data) // 3, len(data) // 2, len(data) - 2, len(data) - 1):
                changed = data[:i] + bytes([data[i] ^ 0x01]) + data[i + 1:]
                self.assertNotEqual(T.content_digest(changed), GOLDEN_DIGESTS[name])
                try:
                    other = T.decode_document(changed)
                except T.TimingError as e:
                    self.assertIn(e.code, T.REFUSAL_CODES)
                else:                       # e.g. one hex digit became another: a different, valid document with its own identity
                    self.assertEqual(T.encode_document(other), changed)

    def test_the_golden_bytes_do_not_depend_on_the_process(self):
        code = ('import sys; sys.path.insert(0, %r); from tests import timingrig as R; from cue.domain import timing as T;'
                'print(*[T.document_digest(d) for d in R.all_documents().values()])') % ROOT
        outs = set()
        for seed in ('0', '1', '4242', 'random'):
            # not `-I`: isolated mode would ignore PYTHONHASHSEED, which is the variable under test
            r = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, env={'PYTHONHASHSEED': seed},
                               cwd='/', check=True)
            outs.add(r.stdout.strip())
        self.assertEqual(outs, {' '.join(GOLDEN_DIGESTS[n] for n in ('observation.json', 'candidate.json', 'profile.json', 'revision.json'))})

    def test_the_regeneration_script_reproduces_the_committed_vectors_exactly(self):
        sys.path.insert(0, os.path.join(ROOT, 'tests', 'fixtures', 'timing'))
        try:
            import generate
            for name, data in generate.vectors().items():
                self.assertEqual(data, read(name), name)
        finally:
            sys.path.pop(0)
            sys.modules.pop('generate', None)


class StructureIdentityTests(unittest.TestCase):
    def setUp(self):
        self.lib = R.library()
        self.base = T.song_revision_structure(self.lib, 'alpha', 'r1')

    def digest(self, lib, song='alpha', rev='r1'):
        return T.song_revision_structure(lib, song, rev)

    def test_restore_style_identity_remapping_keeps_the_digest(self):
        """New song, revision, cue, layer and asset identities, new labels, an unrelated extra song: the same musical structure."""
        self.assertEqual(self.digest(R.remapped(), 'x-alpha-copy', 'x-r1'), self.base)
        self.assertEqual(self.digest(R.remapped(), 'x-alpha-copy', 'x-r2'), self.digest(self.lib, 'alpha', 'r2'))

    def test_labels_and_local_identities_are_not_in_the_canonical_input(self):
        lib = self.lib
        desc = T.canonical_json(T.structure_description(lib.song('alpha').revision('r1'), {a.asset_id: a.digest for a in lib.assets}))
        for local in (b'alpha', b'asset-1', b'file-1.wav', b'Intro', b'Verse', b'"c1"', b'"l1"', b'"r1"', b'Alpha'):
            self.assertNotIn(local, desc, local)
        relabelled = R.with_song_revision(lib, 'alpha', 'r1', lambda r: replace(r, cues=tuple(replace(c, label=f'new {i}') for i, c in enumerate(r.cues))))
        renamed = replace(relabelled, songs=tuple(replace(s, label='A different name') for s in relabelled.songs))
        self.assertEqual(self.digest(renamed), self.base)

    def test_unrelated_library_changes_do_not_change_it(self):
        extra = Song('zzz', 'Zzz', (replace(self.lib.song('beta').revisions[0], revision_id='z1'),))
        other_song = replace(self.lib, songs=self.lib.songs + (extra,))
        changed_beta = R.with_song_revision(self.lib, 'beta', 'b1', lambda r: replace(r, cues=r.cues + r.cues[:1]))
        reordered_library = replace(self.lib, songs=tuple(reversed(self.lib.songs)))
        new_rev = R.with_song_revision(self.lib, 'alpha', 'r2', lambda r: replace(r, cues=r.cues[:1]))
        for lib in (other_song, changed_beta, reordered_library, new_rev):
            self.assertEqual(self.digest(lib), self.base)
        self.assertEqual(self.digest(replace(self.lib, setlists=())), self.base)

    def alpha_r1_with(self, fn):
        return R.with_song_revision(self.lib, 'alpha', 'r1', lambda r: replace(r, cues=fn(r.cues)))

    def test_every_change_of_approved_musical_structure_changes_it(self):
        c1, c2 = self.lib.song('alpha').revision('r1').cues
        seen = {self.base.digest}
        changes = {
            'cue reorder': lambda cs: (cs[1], cs[0]),
            'cue added': lambda cs: cs + (replace(cs[0], cue_id='c9', layers=(replace(cs[0].layers[0], layer_id='l9'),)),),
            'cue removed': lambda cs: cs[:1],
            'termination': lambda cs: (replace(cs[0], termination=Termination.LEGACY), cs[1]),
            'layer order': lambda cs: (cs[0], replace(cs[1], layers=tuple(reversed(cs[1].layers)))),
            'layer added': lambda cs: (cs[0], replace(cs[1], layers=cs[1].layers + (Layer('l9', 'asset-1', 'fx', Extent.FINITE),))),
            'layer removed': lambda cs: (cs[0], replace(cs[1], layers=cs[1].layers[:1])),
            'audio content': lambda cs: (replace(cs[0], layers=(replace(cs[0].layers[0], asset_id='asset-4'),)), cs[1]),
            'bus': lambda cs: (replace(cs[0], layers=(replace(cs[0].layers[0], bus='aux'),)), cs[1]),
            'extent': lambda cs: (cs[0], replace(cs[1], layers=(cs[1].layers[0], replace(cs[1].layers[1], extent=Extent.INDEFINITE)))),
        }
        for label, fn in changes.items():
            with self.subTest(change=label):
                d = self.digest(self.alpha_r1_with(fn)).digest
                self.assertNotIn(d, seen, f'{label} did not change the structure identity')
                seen.add(d)

    def test_changed_audio_content_matters_but_a_changed_asset_identity_does_not(self):
        swapped = replace(self.lib, assets=tuple(replace(a, digest=type(a.digest)('sha256', R.sha(900))) if a.asset_id == 'asset-1' else a
                                                  for a in self.lib.assets))
        self.assertNotEqual(self.digest(swapped), self.base)
        two_ids_one_content = replace(self.lib, assets=self.lib.assets + (replace(self.lib.asset('asset-1'), asset_id='asset-1b'),))
        used = R.with_song_revision(two_ids_one_content, 'alpha', 'r1',
                                    lambda r: replace(r, cues=(replace(r.cues[0], layers=(replace(r.cues[0].layers[0], asset_id='asset-1b'),)),
                                                               r.cues[1])))
        self.assertEqual(self.digest(used), self.base)               # a different asset identity naming the same content

    def test_the_exact_requested_revision_matters_and_the_latest_is_never_substituted(self):
        self.assertNotEqual(self.digest(self.lib, 'alpha', 'r1'), self.digest(self.lib, 'alpha', 'r2'))
        self.assertEqual(self.digest(self.lib, 'alpha', 'r2').cue_count, 3)
        refused(self, T.UNKNOWN_SONG_REVISION, T.song_revision_structure, self.lib, 'alpha', 'r3')
        refused(self, T.UNKNOWN_SONG_REVISION, T.song_revision_structure, self.lib, 'alpha', 'latest')
        refused(self, T.INVALID_IDENTITY, T.song_revision_structure, self.lib, 'alpha', '')
        refused(self, T.UNKNOWN_SONG, T.song_revision_structure, self.lib, 'nope', 'r1')
        refused(self, T.UNKNOWN_SONG_REVISION, T.song_revision_structure, self.lib, 'beta', 'r1')       # a revision of another song
        draft = replace(self.lib, songs=tuple(replace(s, draft=Draft('r2', s.revisions[-1].cues)) if s.song_id == 'alpha' else s
                                              for s in self.lib.songs))
        self.assertEqual(self.digest(draft), self.base)             # a draft is never a song revision and never perturbs one

    def test_a_missing_asset_or_an_invalid_content_reference_is_refused(self):
        no_asset = replace(self.lib, assets=tuple(a for a in self.lib.assets if a.asset_id != 'asset-2'))
        refused(self, T.MISSING_ASSET, T.song_revision_structure, no_asset, 'alpha', 'r1')
        ok_other = T.song_revision_structure(no_asset, 'beta', 'b1')                           # an unrelated song is unaffected
        self.assertEqual(ok_other.cue_count, 1)
        digest_type = type(self.lib.assets[0].digest)
        for bad in (digest_type('sha256', 'abc'), digest_type('md5', 'a' * 32), digest_type('sha256', 'G' * 64), digest_type('sha256', 'A' * 64)):
            lib = replace(self.lib, assets=tuple(replace(a, digest=bad) if a.asset_id == 'asset-1' else a for a in self.lib.assets))
            refused(self, T.INVALID_CONTENT_REFERENCE, T.song_revision_structure, lib, 'alpha', 'r1')
        lib = replace(self.lib, assets=tuple(replace(a, digest='x' * 64) if a.asset_id == 'asset-1' else a for a in self.lib.assets))
        refused(self, T.INVALID_CONTENT_REFERENCE, T.song_revision_structure, lib, 'alpha', 'r1')

    def test_a_song_revision_without_cues_has_no_structure_to_approve_against(self):
        empty = R.with_song_revision(self.lib, 'alpha', 'r1', lambda r: replace(r, cues=()))
        refused(self, T.INVALID_STRUCTURE, T.song_revision_structure, empty, 'alpha', 'r1')
        refused(self, T.INVALID_TYPE, T.song_revision_structure, 'not a library', 'alpha', 'r1')
        refused(self, T.INVALID_TYPE, T.structure_description, 'not a revision', {})

    def test_the_description_is_versioned_and_domain_separated(self):
        desc = T.structure_description(self.lib.song('alpha').revision('r1'), {a.asset_id: a.digest for a in self.lib.assets})
        self.assertEqual((desc['kind'], desc['version']), ('cue-timing-structure', 1))
        self.assertEqual(T.STRUCTURE_IDENTITY_VERSION, 1)
        data = T.canonical_json(desc)
        self.assertNotEqual(self.base.digest, hashlib.sha256(T.canonical_json(desc['cues'])).hexdigest())    # the version is in the hash
        self.assertNotEqual(hashlib.sha256(T.canonical_json({**desc, 'version': 2})).hexdigest(), self.base.digest)

    def test_the_structure_digest_is_not_the_library_or_export_fingerprint(self):
        play, full = fingerprint.song_fingerprints(self.lib, 'alpha')
        self.assertNotIn(self.base.digest, (play, full))
        self.assertTrue(hasattr(fingerprint, 'song_fingerprints'))


class ApprovedMeaningTests(unittest.TestCase):
    def setUp(self):
        self.lib = R.library()
        self.structure = T.song_revision_structure(self.lib, 'alpha', 'r1')
        self.profile = R.profile()
        self.pdigest = T.document_digest(self.profile)

    def revision(self, **over):
        return R.revision(self.pdigest, self.structure.digest, self.structure.cue_count, **over)

    def test_changing_an_association_changes_the_approved_meaning_identity(self):
        a = T.document_digest(self.revision())
        b = T.document_digest(self.revision(associations=R.associations(ordinals=(None, 1, 0))))
        self.assertNotEqual(a, b)
        self.assertEqual(self.revision().profile, self.revision(associations=R.associations(ordinals=(None, 1, 0))).profile)   # same profile

    def test_changing_the_structural_context_changes_the_identity(self):
        r2 = T.song_revision_structure(self.lib, 'alpha', 'r2')
        other = R.revision(self.pdigest, r2.digest, r2.cue_count)
        self.assertNotEqual(T.document_digest(self.revision()), T.document_digest(other))
        self.assertNotEqual(T.document_digest(self.revision()),
                            T.document_digest(R.revision(self.pdigest, self.structure.digest, self.structure.cue_count + 1)))

    def test_one_profile_serves_several_distinct_approved_meanings(self):
        r1, r2 = self.revision(), self.revision(associations=R.associations(ordinals=(None, 1, 0)))
        self.assertEqual(r1.profile, r2.profile)
        self.assertNotEqual(T.encode_document(r1), T.encode_document(r2))
        store = {self.pdigest: T.encode_document(self.profile)}        # the profile bytes exist once
        for r in (r1, r2):
            T.verify_approved_meaning(revision_bytes=T.encode_document(r), expected_revision_digest=T.document_digest(r),
                                      profile_lookup=store.get, library=self.lib, song_id='alpha', song_revision_id='r1')

    def test_distinct_logical_revisions_may_share_identical_document_bytes(self):
        data = T.encode_document(self.revision())
        digest = T.content_digest(data)
        first = T.LogicalRevision('alpha', R.REVISION_ID, digest, self.pdigest)
        second = T.LogicalRevision('alpha', R.OTHER_REVISION_ID, digest, self.pdigest)       # "return to an earlier revision"
        self.assertNotEqual(first, second)
        self.assertEqual((first.revision_digest, first.profile_digest), (second.revision_digest, second.profile_digest))
        results = []
        for lr in (first, second):
            pin = T.PublishedTimingPin('alpha', lr.revision_id, digest)
            results.append(T.verify_published_pin(pin=pin, logical=lr, revision_bytes=data, profile_lookup=self.lookup(),
                                                  library=self.lib, song_revision_id='r1'))
        self.assertEqual(results[0].meaning, results[1].meaning)                           # one meaning ...
        self.assertNotEqual(results[0].pin.revision_id, results[1].pin.revision_id)        # ... two logical identities
        self.assertNotIn(first.revision_id.replace('-', ''), digest)                  # an id is never a digest, nor derived from one

    def test_approved_associations_cannot_be_changed_while_keeping_the_previous_meaning_digest(self):
        original = self.revision()
        old_digest = T.document_digest(original)
        tampered = T.encode_document(self.revision(associations=R.associations(ordinals=(None, 1, 0))))
        refused(self, T.DIGEST_MISMATCH, T.verify_approved_meaning, revision_bytes=tampered, expected_revision_digest=old_digest,
                profile_lookup=self.lookup(), library=self.lib, song_id='alpha', song_revision_id='r1')

    def lookup(self, extra=None):
        store = {self.pdigest: T.encode_document(self.profile)}
        store.update(extra or {})
        return store.get


class VerificationTests(unittest.TestCase):
    def setUp(self):
        self.lib = R.library()
        self.profile = R.profile()
        self.pbytes = T.encode_document(self.profile)
        self.pdigest = T.content_digest(self.pbytes)
        st = T.song_revision_structure(self.lib, 'alpha', 'r1')
        self.rev = R.revision(self.pdigest, st.digest, st.cue_count)
        self.rbytes = T.encode_document(self.rev)
        self.rdigest = T.content_digest(self.rbytes)

    def verify(self, **over):
        kw = dict(revision_bytes=self.rbytes, expected_revision_digest=self.rdigest, profile_lookup={self.pdigest: self.pbytes}.get,
                  library=self.lib, song_id='alpha', song_revision_id='r1')
        kw.update(over)
        return T.verify_approved_meaning(**kw)

    def refuse(self, code, **over):
        return refused(self, code, self.verify, **over)

    def test_success_needs_no_observation_candidate_or_resolvable_provenance(self):
        calls = []

        def lookup(digest):
            calls.append(digest)
            return {self.pdigest: self.pbytes}.get(digest)
        v = self.verify(profile_lookup=lookup)
        self.assertEqual(calls, [self.pdigest])                        # exactly one document is fetched: the named profile
        self.assertEqual((v.revision, v.profile), (self.rev, self.profile))
        self.assertEqual((v.revision_digest, v.profile_digest, v.structure.cue_count), (self.rdigest, self.pdigest, 2))
        self.assertTrue(self.profile.provenance.sources)                # informational digests exist and resolve to nothing

    def test_document_only_verification_needs_no_pin_catalog_or_publication_record(self):
        import inspect
        params = set(inspect.signature(T.verify_approved_meaning).parameters)
        self.assertFalse(params & {'pin', 'logical', 'logical_revision', 'revision_id'}, params)    # no optional pin: misuse is hard
        self.assertIsInstance(self.verify(expected_profile_digest=self.pdigest), T.VerifiedApprovedMeaning)
        self.assertFalse(hasattr(self.verify(), 'pin'))              # a meaning result is never mistakable for a verified pin

    def test_missing_documents(self):
        self.refuse(T.DOCUMENT_MISSING, revision_bytes=None)
        self.refuse(T.DOCUMENT_MISSING, profile_lookup=lambda d: None)
        self.assertEqual(self.refuse(T.DOCUMENT_MISSING, profile_lookup=lambda d: None).path, 'profile')

    def test_digest_mismatches(self):
        self.refuse(T.DIGEST_MISMATCH, expected_revision_digest=R.sha(7))
        self.refuse(T.DIGEST_MISMATCH, revision_bytes=self.rbytes + b'\n')
        self.refuse(T.DIGEST_MISMATCH, profile_lookup={self.pdigest: self.pbytes + b' '}.get)
        other = T.encode_document(R.profile(passages=(R.passage(0), R.passage(1, transitions=()))))
        self.refuse(T.DIGEST_MISMATCH, profile_lookup={self.pdigest: other}.get)             # a different, valid profile under the digest
        self.refuse(T.INVALID_DIGEST, expected_revision_digest='abc')
        self.refuse(T.INVALID_TYPE, profile_lookup={self.pdigest: 'text'}.get)

    def test_wrong_kind_and_unsupported_schema_are_distinguished_from_everything_else(self):
        self.refuse(T.WRONG_KIND, revision_bytes=self.pbytes, expected_revision_digest=self.pdigest)
        obs = T.encode_document(R.observation())
        # a profile digest check precedes the kind check, so give the wrong-kind document its own digest through a revision naming it
        odig = T.content_digest(obs)
        st = T.song_revision_structure(self.lib, 'alpha', 'r1')
        rev = T.encode_document(R.revision(odig, st.digest, st.cue_count))
        self.refuse(T.WRONG_KIND, revision_bytes=rev, expected_revision_digest=T.content_digest(rev), profile_lookup={odig: obs}.get)
        newer = R.raw({**R.document_dict(self.rev), 'schema': 2})
        self.refuse(T.UNSUPPORTED_SCHEMA, revision_bytes=newer, expected_revision_digest=T.content_digest(newer))
        newer_p = R.raw({**R.document_dict(self.profile), 'schema': 2})
        nd = T.content_digest(newer_p)
        rev2 = T.encode_document(R.revision(nd, st.digest, st.cue_count))
        self.refuse(T.UNSUPPORTED_SCHEMA, revision_bytes=rev2, expected_revision_digest=T.content_digest(rev2), profile_lookup={nd: newer_p}.get)

    def test_a_document_that_is_not_canonical_or_not_valid_is_refused_even_with_a_matching_digest(self):
        sloppy = json.dumps(json.loads(self.rbytes), indent=1).encode()
        self.refuse(T.NOT_CANONICAL, revision_bytes=sloppy, expected_revision_digest=T.content_digest(sloppy))
        bad = R.raw({**R.document_dict(self.rev), 'extra': 1})
        self.refuse(T.UNKNOWN_FIELD, revision_bytes=bad, expected_revision_digest=T.content_digest(bad))

    def test_associations_must_match_the_actual_profile(self):
        st = T.song_revision_structure(self.lib, 'alpha', 'r1')
        for label, assoc in (('missing', R.associations(('p0', 'p1'), (None, 0))),
                             ('extra', R.associations(('p0', 'p1', 'p2', 'p3'), (None, 0, 1, 1))),
                             ('different', R.associations(('p0', 'p1', 'p3'), (None, 0, 1)))):
            with self.subTest(label):
                rb = T.encode_document(R.revision(self.pdigest, st.digest, st.cue_count, associations=assoc))
                self.refuse(T.INVALID_ASSOCIATION, revision_bytes=rb, expected_revision_digest=T.content_digest(rb))

    def test_ordinals_must_be_valid_for_the_declared_cue_count_and_the_count_for_the_actual_song(self):
        base = R.document_dict(self.rev)
        bad = R.raw(R.set_at(base, ('associations', 2, 'cue_ordinal'), 2))                  # declared cue_count is 2
        self.refuse(T.INVALID_ORDINAL, revision_bytes=bad, expected_revision_digest=T.content_digest(bad))
        st = T.song_revision_structure(self.lib, 'alpha', 'r2')                               # 3 cues
        wrong_count = T.encode_document(R.revision(self.pdigest, st.digest, 5))
        self.refuse(T.STRUCTURE_MISMATCH, revision_bytes=wrong_count, expected_revision_digest=T.content_digest(wrong_count))
        e = self.refuse(T.STRUCTURE_MISMATCH, revision_bytes=wrong_count, expected_revision_digest=T.content_digest(wrong_count))
        self.assertEqual(e.path, 'context.cue_count')

    def test_structure_mismatch_for_a_changed_song_or_the_wrong_song_revision(self):
        self.refuse(T.STRUCTURE_MISMATCH, song_revision_id='r2')
        changed = R.with_song_revision(self.lib, 'alpha', 'r1', lambda r: replace(r, cues=tuple(reversed(r.cues))))
        self.assertEqual(self.refuse(T.STRUCTURE_MISMATCH, library=changed).path, 'context.structure')
        rebus = R.with_song_revision(self.lib, 'alpha', 'r1', lambda r: replace(r, cues=(replace(r.cues[0], layers=(replace(r.cues[0].layers[0], bus='x'),)), r.cues[1])))
        self.refuse(T.STRUCTURE_MISMATCH, library=rebus)
        self.refuse(T.STRUCTURE_MISMATCH, song_id='beta', song_revision_id='b1')

    def test_missing_exact_song_revision_and_asset_problems_are_their_own_refusals(self):
        self.refuse(T.UNKNOWN_SONG_REVISION, song_revision_id='r9')
        self.refuse(T.UNKNOWN_SONG, song_id='ghost')
        self.refuse(T.MISSING_ASSET, library=replace(self.lib, assets=tuple(a for a in self.lib.assets if a.asset_id != 'asset-1')))
        self.refuse(T.INVALID_TYPE, library=None)

    def test_the_restored_library_verifies_under_remapped_identities_without_any_change_to_the_documents(self):
        self.verify(library=R.remapped(), song_id='x-alpha-copy', song_revision_id='x-r1')

    def test_identity_mismatches(self):
        self.refuse(T.IDENTITY_MISMATCH, expected_profile_digest=R.sha(5))

    def test_there_is_no_partial_result(self):
        """Every failure raises; the only value ever returned is a VerifiedApprovedMeaning of the complete meaning."""
        self.assertIsInstance(self.verify(), T.VerifiedApprovedMeaning)
        for over in ({'expected_revision_digest': R.sha(7)}, {'song_revision_id': 'r2'}, {'profile_lookup': lambda d: None}):
            with self.assertRaises(T.TimingError):
                self.verify(**over)

    def test_verification_changes_nothing_it_is_given(self):
        before = (self.lib, self.rev, self.profile)
        self.verify()
        self.assertEqual((self.lib, self.rev, self.profile), before)


class PublishedPinVerificationTests(unittest.TestCase):
    """F01: a published pin is verified only against its authoritative logical revision record and song association."""

    def setUp(self):
        self.lib = R.library()
        self.profile = R.profile()
        self.pbytes = T.encode_document(self.profile)
        self.pdigest = T.content_digest(self.pbytes)
        st = T.song_revision_structure(self.lib, 'alpha', 'r1')
        self.rbytes = T.encode_document(R.revision(self.pdigest, st.digest, st.cue_count))
        self.rdigest = T.content_digest(self.rbytes)
        self.logical = T.LogicalRevision('alpha', R.REVISION_ID, self.rdigest, self.pdigest)
        self.pin = T.PublishedTimingPin('alpha', R.REVISION_ID, self.rdigest)

    def verify(self, **over):
        kw = dict(pin=self.pin, logical=self.logical, revision_bytes=self.rbytes, profile_lookup={self.pdigest: self.pbytes}.get,
                  library=self.lib, song_revision_id='r1')
        kw.update(over)
        return T.verify_published_pin(**kw)

    def refuse(self, code, **over):
        return refused(self, code, self.verify, **over)

    def test_a_pin_verifies_with_its_authoritative_logical_revision_record(self):
        v = self.verify()
        self.assertIsInstance(v, T.VerifiedPublishedPin)
        self.assertEqual((v.pin, v.logical), (self.pin, self.logical))
        self.assertIsInstance(v.meaning, T.VerifiedApprovedMeaning)
        self.assertEqual((v.meaning.revision_digest, v.meaning.profile_digest, v.meaning.structure.cue_count), (self.rdigest, self.pdigest, 2))

    def test_a_pin_without_its_logical_record_is_refused_as_incomplete(self):
        e = self.refuse(T.PIN_INCOMPLETE, logical=None)
        self.assertEqual(e.path, 'logical')
        self.refuse(T.INVALID_TYPE, logical='x')
        self.refuse(T.INVALID_TYPE, logical=self.pin)
        self.refuse(T.INVALID_TYPE, pin=None)
        self.refuse(T.INVALID_TYPE, pin=self.logical)

    def test_the_reviewers_reproduction_two_logical_uuids_with_identical_digests(self):
        """The independent review verified a pin with a different logical UUID and NO logical record. Neither may now succeed."""
        other_pin = T.PublishedTimingPin('alpha', R.OTHER_REVISION_ID, self.rdigest)
        self.refuse(T.PIN_INCOMPLETE, pin=other_pin, logical=None)
        self.refuse(T.REVISION_ID_MISMATCH, pin=other_pin)                       # the record is of the OTHER logical revision
        other_logical = T.LogicalRevision('alpha', R.OTHER_REVISION_ID, self.rdigest, self.pdigest)
        self.refuse(T.REVISION_ID_MISMATCH, logical=other_logical)               # a record that does not belong to the pin
        self.assertIsInstance(self.verify(pin=other_pin, logical=other_logical), T.VerifiedPublishedPin)   # each only with its own record

    def test_a_logical_revision_of_another_song_never_verifies_even_for_identical_structure(self):
        twin = replace(self.lib, songs=self.lib.songs + (Song('twin', 'Twin', self.lib.song('alpha').revisions),))
        assert T.song_revision_structure(twin, 'twin', 'r1') == T.song_revision_structure(twin, 'alpha', 'r1')
        # the record of alpha, presented with a pin of twin
        self.refuse(T.SONG_ASSOCIATION_MISMATCH, library=twin, pin=T.PublishedTimingPin('twin', R.REVISION_ID, self.rdigest))
        # a record that claims twin, with a pin of alpha
        self.refuse(T.SONG_ASSOCIATION_MISMATCH, library=twin, logical=T.LogicalRevision('twin', R.REVISION_ID, self.rdigest, self.pdigest))
        # two songs of identical structure cannot exchange logical identities; each verifies only its own
        twin_logical = T.LogicalRevision('twin', R.OTHER_REVISION_ID, self.rdigest, self.pdigest)
        twin_pin = T.PublishedTimingPin('twin', R.OTHER_REVISION_ID, self.rdigest)
        self.verify(library=twin, pin=twin_pin, logical=twin_logical)
        self.verify(library=twin)
        self.refuse(T.SONG_ASSOCIATION_MISMATCH, library=twin, pin=T.PublishedTimingPin('twin', R.OTHER_REVISION_ID, self.rdigest),
                    logical=self.logical)
        self.refuse(T.SONG_ASSOCIATION_MISMATCH, library=twin, pin=self.pin, logical=twin_logical)

    def test_the_pin_song_must_exist_and_the_song_revision_is_the_exact_requested_one(self):
        self.refuse(T.UNKNOWN_SONG, pin=T.PublishedTimingPin('ghost', R.REVISION_ID, self.rdigest),
                    logical=T.LogicalRevision('ghost', R.REVISION_ID, self.rdigest, self.pdigest))
        self.refuse(T.UNKNOWN_SONG_REVISION, song_revision_id='r9')
        self.refuse(T.STRUCTURE_MISMATCH, song_revision_id='r2')

    def test_incorrect_revision_or_profile_digests_are_refused(self):
        self.refuse(T.DIGEST_MISMATCH, pin=T.PublishedTimingPin('alpha', R.REVISION_ID, R.sha(5)))                # pin vs record
        self.refuse(T.DIGEST_MISMATCH, logical=T.LogicalRevision('alpha', R.REVISION_ID, R.sha(5), self.pdigest))  # record vs pin
        wrong = T.LogicalRevision('alpha', R.REVISION_ID, R.sha(5), self.pdigest)
        self.refuse(T.DIGEST_MISMATCH, pin=T.PublishedTimingPin('alpha', R.REVISION_ID, R.sha(5)), logical=wrong)   # bytes hash elsewhere
        self.refuse(T.IDENTITY_MISMATCH, logical=T.LogicalRevision('alpha', R.REVISION_ID, self.rdigest, R.sha(5)))  # profile named by record
        self.refuse(T.DIGEST_MISMATCH, revision_bytes=self.rbytes + b'\n')
        self.refuse(T.DIGEST_MISMATCH, profile_lookup={self.pdigest: self.pbytes + b' '}.get)
        self.refuse(T.DOCUMENT_MISSING, profile_lookup=lambda d: None)
        self.refuse(T.DOCUMENT_MISSING, revision_bytes=None)
        self.refuse(T.DIGEST_MISMATCH, pin=T.PublishedTimingPin('alpha', R.REVISION_ID, self.pdigest),
                    logical=T.LogicalRevision('alpha', R.REVISION_ID, self.pdigest, self.pdigest))                 # a profile digest is not a pin

    def test_restore_style_remapping_is_supported_with_a_remapped_local_record(self):
        lr = T.LogicalRevision('x-alpha-copy', R.OTHER_REVISION_ID, self.rdigest, self.pdigest)          # new local identities, same bytes
        v = self.verify(library=R.remapped(), pin=T.PublishedTimingPin('x-alpha-copy', R.OTHER_REVISION_ID, self.rdigest), logical=lr,
                        song_revision_id='x-r1')
        self.assertEqual(v.meaning.revision_digest, self.rdigest)

    def test_distinct_logical_revisions_sharing_document_bytes_remain_distinct(self):
        a, b = self.logical, T.LogicalRevision('alpha', R.OTHER_REVISION_ID, self.rdigest, self.pdigest)
        va = self.verify()
        vb = self.verify(pin=T.PublishedTimingPin('alpha', R.OTHER_REVISION_ID, self.rdigest), logical=b)
        self.assertEqual(va.meaning, vb.meaning)
        self.assertNotEqual((va.pin, va.logical), (vb.pin, vb.logical))
        self.assertNotEqual(a.revision_id, b.revision_id)

    def test_the_logical_record_carries_its_song_but_no_document_does(self):
        with self.assertRaises(TypeError):
            T.LogicalRevision(R.REVISION_ID, self.rdigest, self.pdigest)
        refused(self, T.INVALID_IDENTITY, T.LogicalRevision, '', R.REVISION_ID, self.rdigest, self.pdigest)
        refused(self, T.INVALID_UUID, T.LogicalRevision, 'alpha', self.rdigest[:36], self.rdigest, self.pdigest)
        for blob in (self.rbytes, self.pbytes, T.encode_document(R.observation()), T.encode_document(R.candidate())):
            for local in (b'alpha', b'song_id', R.REVISION_ID.encode()):
                self.assertNotIn(local, blob)

    def test_there_is_no_function_that_reports_a_pin_verified_from_documents_alone(self):
        self.assertFalse(hasattr(T, 'verify_approved_revision'))
        self.assertIsNot(T.VerifiedApprovedMeaning, T.VerifiedPublishedPin)
        self.assertNotIn('pin', {f for f in T.VerifiedApprovedMeaning.__dataclass_fields__})


class StrictStructureResolutionTests(unittest.TestCase):
    """F02: the selected revision and the assets it references resolve to exactly one record each, or the request is refused."""

    def setUp(self):
        self.lib = R.library()

    def resolve(self, lib, song='alpha', rev='r1'):
        return T.song_revision_structure(lib, song, rev)

    def test_the_reviewers_reproduction_duplicate_assets_with_different_content(self):
        dup = replace(self.lib.asset('asset-1'), digest=type(self.lib.assets[0].digest)('sha256', R.sha(901)))
        for order in (self.lib.assets + (dup,), (dup,) + self.lib.assets):                # both possible input orders
            lib = replace(self.lib, assets=order)
            self.assertTrue(any(v.code == 'DUPLICATE_ID' for v in lib.validate()))        # the domain model already calls it invalid
            refused(self, T.AMBIGUOUS_IDENTITY, self.resolve, lib)

    def test_a_duplicate_referenced_asset_is_refused_even_when_both_records_agree(self):
        lib = replace(self.lib, assets=self.lib.assets + (self.lib.asset('asset-1'),))
        refused(self, T.AMBIGUOUS_IDENTITY, self.resolve, lib)

    def test_a_duplicate_unreferenced_asset_does_not_influence_the_selected_structure(self):
        spare = replace(self.lib.asset('asset-4'), digest=type(self.lib.assets[0].digest)('sha256', R.sha(902)))
        lib = replace(self.lib, assets=self.lib.assets + (spare,))
        self.assertEqual(self.resolve(lib), self.resolve(self.lib))                       # alpha r1 never references asset-4
        refused(self, T.AMBIGUOUS_IDENTITY, self.resolve, lib, 'alpha', 'r2')             # alpha r2 does

    def test_duplicate_selected_song_identity_is_refused_in_both_orders(self):
        twin = replace(self.lib.song('alpha'), revisions=(replace(self.lib.song('alpha').revisions[0], cues=self.lib.song('alpha').revisions[0].cues[:1]),
                                                           self.lib.song('alpha').revisions[1]))
        for songs in (self.lib.songs + (twin,), (twin,) + self.lib.songs):
            refused(self, T.AMBIGUOUS_IDENTITY, self.resolve, replace(self.lib, songs=songs))
        self.assertEqual(self.resolve(replace(self.lib, songs=self.lib.songs + (twin,)), 'beta', 'b1').cue_count, 1)   # others unaffected

    def test_duplicate_selected_revision_identity_is_refused_in_both_orders(self):
        alpha = self.lib.song('alpha')
        shorter = replace(alpha.revisions[0], cues=alpha.revisions[0].cues[:1])
        for revs in (alpha.revisions + (shorter,), (shorter,) + alpha.revisions):
            lib = replace(self.lib, songs=tuple(replace(s, revisions=revs) if s.song_id == 'alpha' else s for s in self.lib.songs))
            refused(self, T.AMBIGUOUS_IDENTITY, self.resolve, lib, 'alpha', 'r1')
            self.assertEqual(self.resolve(lib, 'alpha', 'r2').cue_count, 3)                  # a revision that is not duplicated resolves

    def test_the_same_revision_identity_in_two_different_songs_is_not_ambiguous(self):
        shared = replace(self.lib, songs=tuple(replace(s, revisions=(replace(s.revisions[0], revision_id='r1'),) + s.revisions[1:])
                                               if s.song_id == 'beta' else s for s in self.lib.songs))
        self.assertEqual(self.resolve(shared, 'alpha', 'r1'), self.resolve(self.lib, 'alpha', 'r1'))
        self.assertEqual(self.resolve(shared, 'beta', 'r1').cue_count, 1)

    def test_a_malformed_cue_layer_termination_extent_or_bus_is_refused(self):
        c1, c2 = self.lib.song('alpha').revision('r1').cues

        def with_cues(cues):
            return R.with_song_revision(self.lib, 'alpha', 'r1', lambda r: replace(r, cues=cues))
        bad = {
            'cue not a Cue': (c1, 'x'),
            'layer not a Layer': (c1, replace(c2, layers=('x',))),
            'termination not enum': (replace(c1, termination='finite'), c2),
            'finite cue with an indefinite layer': (replace(c1, layers=(replace(c1.layers[0], extent=Extent.INDEFINITE),)), c2),
            'operator ended without indefinite layer': (replace(c1, termination=Termination.OPERATOR_ENDED), c2),
            'legacy with two layers': (replace(c2, termination=Termination.LEGACY), c1),
            'extent not enum': (replace(c1, layers=(replace(c1.layers[0], extent='finite'),)), c2),
            'empty bus': (replace(c1, layers=(replace(c1.layers[0], bus=''),)), c2),
            'bus not text': (replace(c1, layers=(replace(c1.layers[0], bus=3),)), c2),
            'duplicate cue id': (c1, replace(c2, cue_id=c1.cue_id)),
            'invalid layer id': (replace(c1, layers=(replace(c1.layers[0], layer_id=''),)), c2),
        }
        for label, cues in bad.items():
            with self.subTest(label):
                refused(self, T.INVALID_STRUCTURE, self.resolve, with_cues(cues))

    def test_missing_and_malformed_content_references(self):
        refused(self, T.MISSING_ASSET, self.resolve, replace(self.lib, assets=self.lib.assets[1:]))
        lib = R.with_song_revision(self.lib, 'alpha', 'r1', lambda r: replace(r, cues=(replace(r.cues[0], layers=(replace(r.cues[0].layers[0], asset_id=''),)), r.cues[1])))
        refused(self, T.INVALID_STRUCTURE, self.resolve, lib)
        for bad in ('sha256:' + 'a' * 64, None, 5):
            lib = replace(self.lib, assets=tuple(replace(a, digest=bad) if a.asset_id == 'asset-1' else a for a in self.lib.assets))
            refused(self, T.INVALID_CONTENT_REFERENCE, self.resolve, lib)

    def test_invalid_requested_identities_and_malformed_libraries_are_refused(self):
        for bad in ('', None, 5, 'has space', 'a' * 129):
            refused(self, T.INVALID_IDENTITY, self.resolve, self.lib, bad, 'r1')
            refused(self, T.INVALID_IDENTITY, self.resolve, self.lib, 'alpha', bad)

    def test_valid_unrelated_library_changes_do_not_influence_the_identity(self):
        base = self.resolve(self.lib)
        changed = R.with_song_revision(self.lib, 'beta', 'b1', lambda r: replace(r, cues=()))               # even an invalid unrelated revision
        unrelated_assets = replace(self.lib, assets=self.lib.assets + (replace(self.lib.asset('asset-1'), asset_id='zz', label='other'),))
        extra_song = replace(self.lib, songs=self.lib.songs + (Song('zzz', 'Z', ()),))
        for lib in (changed, unrelated_assets, extra_song, replace(self.lib, songs=tuple(reversed(self.lib.songs)))):
            self.assertEqual(self.resolve(lib), base)

    def test_restore_style_remapping_and_exact_revision_selection_still_hold(self):
        self.assertEqual(self.resolve(R.remapped(), 'x-alpha-copy', 'x-r1'), self.resolve(self.lib))
        self.assertNotEqual(self.resolve(self.lib, 'alpha', 'r1'), self.resolve(self.lib, 'alpha', 'r2'))
        refused(self, T.UNKNOWN_SONG_REVISION, self.resolve, self.lib, 'alpha', 'r3')

    def test_the_model_is_reused_not_duplicated(self):
        import inspect
        src = inspect.getsource(T.song_revision_structure)
        self.assertIn('Library._cue_violations', src)


class IsolationTests(unittest.TestCase):
    def module_ast(self):
        with open(os.path.join(ROOT, 'cue', 'domain', 'timing.py')) as f:
            return ast.parse(f.read())

    def test_the_module_imports_only_the_standard_library_and_the_domain_model(self):
        mods = set()
        for n in ast.walk(self.module_ast()):
            if isinstance(n, ast.Import):
                mods |= {a.name.split('.')[0] for a in n.names}
            elif isinstance(n, ast.ImportFrom):
                mods.add(n.module)
        self.assertEqual(mods, {'hashlib', 'json', 're', 'dataclasses', 'cue.domain.model'})

    def test_the_module_performs_no_io_and_keeps_no_state(self):
        calls = {n.func.id for n in ast.walk(self.module_ast()) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        self.assertFalse(calls & {'open', 'print', 'input', 'exec', 'eval', 'compile', '__import__', 'exit'}, calls)
        self.assertEqual([n for n in ast.walk(self.module_ast()) if isinstance(n, ast.Global)], [])

    def test_no_production_module_uses_it_yet_and_model_py_is_untouched_by_it(self):
        users = []
        for base, _, files in os.walk(os.path.join(ROOT, 'cue')):
            for f in files:
                path = os.path.join(base, f)
                if f.endswith('.py') and path != os.path.join(ROOT, 'cue', 'domain', 'timing.py'):
                    with open(path) as fh:
                        text = fh.read()
                    if 'domain.timing' in text or 'domain import timing' in text:
                        users.append(path)
        persistence = [os.path.join(ROOT, 'cue', 'store', n) for n in ('store.py', 'timing_ops.py', 'timing_records.py', 'timing_pins.py')] + [os.path.join(ROOT, 'cue', 'archive', n) for n in ('viability.py', 'reader.py', 'timing_block.py')]      # T5: the archive reader validates the documents it restores
        sim = [u for u in users if os.sep + os.path.join('cue', 'schedule') + os.sep in u]       # V5T: the pure simulated clock reuses the document contracts for prior eligibility; imported by no runtime module
        users = [u for u in users if u not in sim]
        self.assertEqual(sorted(set(users) - set(persistence)), [])       # T2/T3: only the durable store persists and pins documents; no runtime module
        with open(os.path.join(ROOT, 'cue', 'domain', 'model.py')) as fh:
            self.assertNotIn('timing', fh.read().lower())

    def test_adaptive_timing_is_not_advertised_as_a_playback_capability(self):
        self.assertNotIn('adaptive_timing', PLAYBACK_CAPABILITIES)
        self.assertEqual(PLAYBACK_CAPABILITIES, frozenset(('legacy_cue',)))
        self.assertFalse(any('capab' in n.lower() for n in dir(T) if not n.startswith('_')))

    def test_using_the_module_does_not_change_existing_library_identities(self):
        """An existing non-timing library keeps its V4.3 song fingerprints byte for byte (pinned literals), before and after the timing
        module has been used on it. The general-purpose fingerprints and the portable structure digest are separate mechanisms."""
        lib = R.library()
        self.assertEqual(fingerprint.song_fingerprints(lib, 'alpha'), V43_FINGERPRINTS)
        T.song_revision_structure(lib, 'alpha', 'r1')
        T.encode_document(R.profile())
        self.assertEqual(fingerprint.song_fingerprints(lib, 'alpha'), V43_FINGERPRINTS)
        self.assertEqual(fingerprint.song_fingerprints(R.remapped(), 'x-alpha-copy')[0] == V43_FINGERPRINTS[0], False)   # unchanged semantics:
        # the V4.3 fingerprint still binds local identities (it is a different mechanism from the portable structure digest)

    def test_the_t0_prototype_validator_is_untouched_and_independent(self):
        from tests.prototypes import t0_format
        with open(t0_format.__file__) as f:
            self.assertNotIn('cue.domain.timing', f.read())


if __name__ == '__main__':
    unittest.main()
