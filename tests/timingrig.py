"""Synthetic, reproducible fixtures for the V4T T1 timing domain tests. No estimator, no audio, no filesystem: small valid documents
built through the production constructors, real `cue.domain.model` libraries, and a restore-style identity remapping."""
import copy
import hashlib
from dataclasses import replace

from cue.domain import timing as T
from cue.domain.model import Asset, ContentDigest, Cue, Extent, Layer, Library, Song, SongRevision, Termination

RUN_ID = '3b1f6a52-9c3e-4d8a-8f41-2e6a7c9d0b15'
REVISION_ID = 'a1b2c3d4-e5f6-4a7b-8c9d-0e1f2a3b4c5d'
OTHER_REVISION_ID = 'f0e1d2c3-b4a5-4968-8776-655443322110'


def sha(n) -> str:
    return hashlib.sha256(b'timing-test-%d' % n).hexdigest()


def algorithm(name='synthetic-fixture', version='1.0.0'):
    return T.Algorithm(name, version)


def passage(i=0, **over):
    """A valid passage. p0 has no transitions; p1 and p2 point at each other."""
    base = dict(key=f'p{i}', opening=T.OpeningPrior(120_000 + i, 800), tempo=T.TempoRange(110_000 + i, 120_000 + i, 131_500 + i),
                variation_ppt=60 + i, subdivision=T.Subdivision(2, 700), transitions=(), confidence_ppt=850 - i,
                quality=T.EvidenceQuality(2000 + i, i, 900), uncertainty=())
    if i == 1:
        base['transitions'] = (T.Transition('p2', 'continues', 640),)
    if i == 2:
        base['transitions'] = (T.Transition('p1', 'pauses', 410),)
        base['uncertainty'] = ('insufficient_evidence',)
    base.update(over)
    return T.PassageTiming(**base)


def passages(n=3):
    return tuple(passage(i) for i in range(n))


STRUCTURE = sha(7)


def evidence(reliable=4, unreliable=0, unavailable=0, earliest='2026-12-01T18:00:00Z', latest='2026-12-28T20:15:30Z'):
    if reliable == 0:
        earliest = latest = None
    elif reliable == 1:
        latest = earliest
    return T.EvidenceSpan(reliable, unreliable, unavailable, earliest, latest)


def attribution(keys=('p0', 'p1', 'p2'), ordinals=(None, 0, 1), structure=STRUCTURE, cue_count=2):
    return T.ObservationAttribution(T.RevisionContext(structure, cue_count),
                                    tuple(T.PassageAssociation(k, o) for k, o in zip(keys, ordinals)))


def observation(**over):
    base = dict(run=T.ObservationRun(RUN_ID, 214_500, T.RunEnd('reliable', '2026-12-28T20:15:30Z')),
                source=T.ReferenceSource('reference_only', 'kick_and_snare'), estimator=algorithm('onset-fixture', '0.1'),
                attribution=attribution(), passages=passages())
    base.update(over)
    return T.TimingObservation(**base)


def candidate(**over):
    base = dict(lineage=T.CandidateLineage(None, algorithm('merge-fixture', '0.2'), 4, 880, evidence(), (sha(1), sha(2))), passages=passages())
    base.update(over)
    return T.CandidateProfile(**base)


def profile(**over):
    base = dict(provenance=T.ApprovedProvenance(algorithm('merge-fixture', '0.2'), 6, 910,
                                         evidence(4, 1, 1), (sha(3),)), passages=passages())
    base.update(over)
    return T.ApprovedProfile(**base)


def associations(keys=('p0', 'p1', 'p2'), ordinals=(None, 0, 1)):
    return tuple(T.PassageAssociation(k, o) for k, o in zip(keys, ordinals))


def revision(profile_digest, structure, cue_count, **over):
    base = dict(profile=profile_digest, context=T.RevisionContext(structure, cue_count), associations=associations(),
                provenance=T.RevisionProvenance(algorithm('merge-fixture', '0.2'), 6))
    base.update(over)
    return T.ApprovedRevisionDocument(**base)


def passage_only(keys=('p3',)):
    """Passages without the whole-song passage: specific knowledge only. Transitions only between keys that are present."""
    out = []
    for k in keys:
        i = int(k[1:])
        others = [x for x in keys if x != k]
        trs = (T.Transition(others[0], 'continues', 500),) if others else ()
        out.append(passage(i, key=k, transitions=trs))
    return tuple(out)


# -- a real domain library -----------------------------------------------------------------------------------------------------------
def _assets(prefix=''):
    return tuple(Asset(f'{prefix}asset-{n}', f'file-{n}.wav', ContentDigest('sha256', sha(100 + n))) for n in (1, 2, 3, 4))


def _alpha_r1(prefix=''):
    return SongRevision(f'{prefix}r1', (
        Cue(f'{prefix}c1', 'Intro', Termination.FINITE, (Layer(f'{prefix}l1', f'{prefix}asset-1', 'main', Extent.FINITE),)),
        Cue(f'{prefix}c2', 'Verse', Termination.OPERATOR_ENDED, (Layer(f'{prefix}l2', f'{prefix}asset-2', 'main', Extent.INDEFINITE),
                                                                  Layer(f'{prefix}l3', f'{prefix}asset-3', 'fx', Extent.FINITE)))))


def _alpha_r2(prefix=''):
    r1 = _alpha_r1(prefix)
    return SongRevision(f'{prefix}r2', r1.cues + (
        Cue(f'{prefix}c3', 'Outro', Termination.FINITE, (Layer(f'{prefix}l4', f'{prefix}asset-4', 'main', Extent.FINITE),)),))


def library(prefix='', song='alpha', label='Alpha'):
    beta = SongRevision(f'{prefix}b1', (Cue(f'{prefix}bc1', 'Only', Termination.FINITE,
                                            (Layer(f'{prefix}bl1', f'{prefix}asset-4', 'main', Extent.FINITE),)),))
    lib = Library(assets=_assets(prefix), songs=(Song(f'{prefix}{song}', label, (_alpha_r1(prefix), _alpha_r2(prefix))),
                                                   Song(f'{prefix}beta', 'Beta', (beta,))))
    assert lib.validate() == [], lib.validate()
    return lib


def with_song_revision(lib, song_id, revision_id, fn):
    """A copy of `lib` whose published revision `revision_id` of `song_id` is replaced by fn(revision)."""
    songs = tuple(replace(s, revisions=tuple(fn(r) if r.revision_id == revision_id else r for r in s.revisions))
                  if s.song_id == song_id else s for s in lib.songs)
    return replace(lib, songs=songs)


def remapped():
    """What a copy restore makes of `library()`: every song, asset, cue, layer and revision identity new, every label different,
    plus an unrelated extra song; the same musical structure and the same audio content."""
    base = library('x-', 'alpha-copy', 'Alpha, restored')
    extra = Song('unrelated', 'Unrelated', (SongRevision('u1', (Cue('uc1', 'U', Termination.FINITE,
                                                                  (Layer('ul1', 'x-asset-1', 'main', Extent.FINITE),)),)),))
    out = replace(base, songs=base.songs + (extra,))
    assert out.validate() == []
    return out


# -- helpers for document-level mutation ---------------------------------------------------------------------------------------------
def document_dict(document):
    return copy.deepcopy(document.as_document())


def raw(doc_dict) -> bytes:
    """Canonical bytes of an arbitrary (possibly invalid) document dict: the way a hostile writer would produce valid JSON."""
    return T.canonical_json(doc_dict)


def all_documents():
    prof = profile()
    st = T.song_revision_structure(library(), 'alpha', 'r1')
    return {T.OBSERVATION: observation(attribution=attribution(structure=st.digest, cue_count=st.cue_count)), T.CANDIDATE: candidate(),
            T.PROFILE: prof, T.REVISION: revision(T.document_digest(prof), st.digest, st.cue_count)}


def passage_only_documents():
    """The same four kinds for specific passages WITHOUT the whole-song passage: p1 and p2 of the exact alpha r1 structure."""
    ps = passage_only(('p1', 'p2'))
    st = T.song_revision_structure(library(), 'alpha', 'r1')
    prof = profile(passages=ps)
    return {T.OBSERVATION: observation(attribution=attribution(('p1', 'p2'), (0, 1), st.digest, st.cue_count), passages=ps),
            T.CANDIDATE: candidate(passages=ps), T.PROFILE: prof,
            T.REVISION: revision(T.document_digest(prof), st.digest, st.cue_count, associations=associations(('p1', 'p2'), (0, 1)))}


def paths(node, prefix=()):
    """Every (path, value) of a nested document, containers included."""
    yield prefix, node
    if isinstance(node, dict):
        for k, v in node.items():
            yield from paths(v, prefix + (k,))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from paths(v, prefix + (i,))


def set_at(doc, path, value):
    doc = copy.deepcopy(doc)
    if not path:
        return value
    node = doc
    for p in path[:-1]:
        node = node[p]
    node[path[-1]] = value
    return doc


def saturated_passages():
    """40 passages at every structural maximum and every numerical maximum (the T0 worst case under the final schema)."""
    out = []
    for i in range(T.MAX_PASSAGES):
        trs = () if i == 0 else tuple(sorted((T.Transition(f'p{(i + j) % 39 + 1}', 'speeds_up', 1000) for j in range(T.MAX_TRANSITIONS)),
                                             key=lambda t: t.sort_key()))
        out.append(T.PassageTiming(f'p{i}', T.OpeningPrior(400_000, 1000), T.TempoRange(400_000, 400_000, 400_000), 1000,
                                   T.Subdivision(16, 1000), trs, 1000, T.EvidenceQuality(10**6, 10**6, 1000), T.UNCERTAINTY_CODES))
    return tuple(out)


def saturated_attribution():
    return T.ObservationAttribution(T.RevisionContext(sha(3), 4096), tuple(T.PassageAssociation('p0', None) if i == 0 else
                                                                           T.PassageAssociation(f'p{i}', 4095) for i in range(40)))


def saturated_documents():
    """Maximum documents under the FINAL schema: every list at its limit, every integer at its maximum, 64 character provenance
    text made entirely of characters that need JSON escaping (the longest possible ASCII-escaped form)."""
    alg = T.Algorithm('"' * 64, '\\' * 64)
    ps = saturated_passages()
    srcs = tuple(sorted(sha(1000 + i) for i in range(T.MAX_SOURCE_DIGESTS)))
    sat_span = T.EvidenceSpan(10**6 - 2, 1, 1, '0001-01-01T00:00:00Z', '9999-12-31T23:59:59Z')
    assoc = (T.PassageAssociation('p0', None),) + tuple(T.PassageAssociation(f'p{i}', 4095) for i in range(1, 40))
    return {
        T.OBSERVATION: T.TimingObservation(T.ObservationRun('ffffffff-ffff-4fff-bfff-ffffffffffff', 86_400_000,
                                                            T.RunEnd('reliable', '9999-12-31T23:59:59Z')),
                                           T.ReferenceSource('reference_with_playback', 'kick_and_snare'), alg, saturated_attribution(), ps),
        T.CANDIDATE: T.CandidateProfile(T.CandidateLineage(sha(1), alg, 10**6, 1000, sat_span, srcs), ps),
        T.PROFILE: T.ApprovedProfile(T.ApprovedProvenance(alg, 10**6, 1000, sat_span, srcs), ps),
        T.REVISION: T.ApprovedRevisionDocument(sha(2), T.RevisionContext(sha(3), 4096), assoc, T.RevisionProvenance(alg, 10**6)),
    }
