"""V4T T0 prototype: the format details ADR 0043 leaves for T1 (section 2, 2a, 5 "Explicitly not decided"), exercised on
synthetic documents and REAL domain objects. INVESTIGATION CODE, NOT RUNTIME CODE: nothing here is `cue/domain/timing.py`; it
is the evidence a T1 implementation and its reviewer start from. No estimator, learning algorithm or DSP is selected; no
document field can hold a beat phase or an anchor position (spec 7.5.5a).

  * `validate_document`  strict canonical timing-document validation (stable refusal codes, integer ranges, bounds);
  * `structure_digest`   the portable structure identity of one exact song revision (cue order, per-layer content digests,
                         buses, extents, termination; local identities replaced by ordinals; labels excluded);
  * `verify_revision`    the immutable-association check run at publication, activation, rollback and restore;
  * restore remapping and the distinction between document content identity and logical revision identity are tested in
    `tests/test_v4t_format_prototype.py`."""
import hashlib
import json

from cue.store import fsio

# -- units and ranges (proposal; integers only) -------------------------------------------------------------------------------------
SCHEMA_SUPPORTED = 1
KINDS = ('timing-observation', 'timing-candidate', 'timing-profile', 'timing-revision')
TEMPO_MBPM = (20_000, 400_000)           # milli-beats per minute: 20 to 400 BPM, exact
PPT = (0, 1000)                          # parts per thousand: confidence, proportion
DURATION_MS = (0, 24 * 3600 * 1000)      # one run is at most a day
COUNT = (0, 1_000_000)
MAX_PASSAGES = 40                        # passage keys p0..p39 per document: the saturated maximum fits 32 KiB
MAX_TRANSITIONS = 4
MAX_SOURCES = 64                         # informational source digests (need not resolve)
UNCERTAINTY = ('insufficient_evidence', 'contradictory', 'unsupported_situation')
TRANSITION_KINDS = ('unknown', 'continues', 'breakdown', 'build', 'stop')
MAX_UNCERTAINTY = len(UNCERTAINTY)
BYTE_BOUNDS = {'timing-observation': 32768, 'timing-candidate': 32768, 'timing-profile': 32768, 'timing-revision': 4096}
MAX_ASSOCIATIONS = MAX_PASSAGES


class TimingDocError(Exception):
    def __init__(self, code, detail=''):
        self.code, self.detail = code, detail
        super().__init__(f'{code} {detail}')


def _canon(doc) -> bytes:
    return json.dumps(doc, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode('ascii')


def _bad(code, detail=''):
    raise TimingDocError(code, detail)


def _int(v, rng, what):
    if type(v) is not int:                                    # bool, float, str: refused (bool is an int subclass)
        _bad('NOT_INTEGER', what)
    if not rng[0] <= v <= rng[1]:
        _bad('OUT_OF_RANGE', what)
    return v


def _exact(d, keys, what):
    if not isinstance(d, dict) or set(d) != set(keys):
        _bad('UNKNOWN_OR_MISSING_KEY', what)


def _sha(v, what):
    if not (isinstance(v, str) and len(v) == 64 and all(c in '0123456789abcdef' for c in v)):
        _bad('BAD_DIGEST', what)


def _passage(p, keys):
    _exact(p, ('key', 'opening', 'tempo', 'variation_ppt', 'subdivision', 'transitions', 'confidence_ppt', 'quality', 'uncertainty'),
           'passage')
    _exact(p['opening'], ('tempo_mbpm', 'pulse_confidence_ppt'), 'opening')
    if p['opening']['tempo_mbpm'] is not None:
        _int(p['opening']['tempo_mbpm'], TEMPO_MBPM, 'opening.tempo_mbpm')
    _int(p['opening']['pulse_confidence_ppt'], PPT, 'opening.pulse_confidence_ppt')
    t = p['tempo']
    _exact(t, ('min_mbpm', 'median_mbpm', 'max_mbpm'), 'tempo')
    lo, md, hi = (_int(t[k], TEMPO_MBPM, k) for k in ('min_mbpm', 'median_mbpm', 'max_mbpm'))
    if not lo <= md <= hi:
        _bad('TEMPO_ORDER', 'min <= median <= max')
    _int(p['variation_ppt'], PPT, 'variation_ppt')
    _exact(p['subdivision'], ('pulses_per_beat', 'confidence_ppt'), 'subdivision')
    _int(p['subdivision']['pulses_per_beat'], (1, 16), 'pulses_per_beat')
    _int(p['subdivision']['confidence_ppt'], PPT, 'subdivision.confidence_ppt')
    if not isinstance(p['transitions'], list) or len(p['transitions']) > MAX_TRANSITIONS:
        _bad('TOO_MANY', 'transitions')
    for tr in p['transitions']:
        _exact(tr, ('to', 'kind', 'confidence_ppt'), 'transition')
        if tr['to'] not in keys:
            _bad('DANGLING_PASSAGE_KEY', 'transition target')
        if tr['kind'] not in TRANSITION_KINDS:
            _bad('UNKNOWN_ENUM', 'transition.kind')
        _int(tr['confidence_ppt'], PPT, 'transition.confidence_ppt')
    _int(p['confidence_ppt'], PPT, 'confidence_ppt')
    _exact(p['quality'], ('beats_observed', 'dropouts', 'usable_ppt'), 'quality')
    for k in ('beats_observed', 'dropouts'):
        _int(p['quality'][k], COUNT, k)
    _int(p['quality']['usable_ppt'], PPT, 'usable_ppt')
    u = p['uncertainty']
    if not isinstance(u, list) or len(u) > MAX_UNCERTAINTY or len(set(u)) != len(u):
        _bad('TOO_MANY', 'uncertainty')
    if any(x not in UNCERTAINTY for x in u):
        _bad('UNKNOWN_ENUM', 'uncertainty')


def _passages(doc):
    ps = doc.get('passages')
    if not isinstance(ps, list) or not 1 <= len(ps) <= MAX_PASSAGES:
        _bad('TOO_MANY' if isinstance(ps, list) and ps else 'BAD_PASSAGES', 'passages')
    keys = [p.get('key') if isinstance(p, dict) else None for p in ps]
    if any(not (isinstance(k, str) and k[:1] == 'p' and k[1:].isdigit() and str(int(k[1:])) == k[1:] and int(k[1:]) < MAX_PASSAGES)
           for k in keys) or len(set(keys)) != len(keys):
        _bad('BAD_PASSAGE_KEY', 'passage keys are p0..p39 and unique')
    for p in ps:
        _passage(p, set(keys))


def _sources(doc):
    s = doc.get('sources', [])
    if not isinstance(s, list) or len(s) > MAX_SOURCES:
        _bad('TOO_MANY', 'sources')
    for x in s:
        _sha(x, 'sources')


def validate_document(data: bytes, *, supported_schema: int = SCHEMA_SUPPORTED) -> dict:
    """Validate one timing document's EXACT bytes. Returns the parsed document; raises TimingDocError with a stable code.
    A document the reader cannot fully understand is refused whole (never partly interpreted) and its object stays protected."""
    if not isinstance(data, (bytes, bytearray)) or len(data) > max(BYTE_BOUNDS.values()):
        _bad('TOO_LARGE')
    try:
        doc = fsio.parse_json(bytes(data))                    # strict: no duplicate keys, no NaN, UTF-8, an object
    except Exception:
        _bad('NOT_JSON')
    if _canon(doc) != bytes(data):
        _bad('NOT_CANONICAL', 'the digest identifies canonical bytes only')
    if not isinstance(doc, dict) or type(doc.get('schema')) is not int or doc.get('kind') not in KINDS:
        _bad('BAD_ENVELOPE')
    if doc['schema'] > supported_schema:
        _bad('SCHEMA_NEWER', 'update Cue')
    if doc['schema'] < 1:
        _bad('BAD_ENVELOPE')
    if len(data) > BYTE_BOUNDS[doc['kind']]:
        _bad('TOO_LARGE', doc['kind'])
    kind = doc['kind']
    if kind == 'timing-revision':
        _exact(doc, ('schema', 'kind', 'profile', 'context', 'associations', 'provenance'), kind)
        _sha(doc['profile'], 'profile')
        _exact(doc['context'], ('structure', 'cue_count'), 'context')
        _sha(doc['context']['structure'], 'structure')
        n = _int(doc['context']['cue_count'], (1, 4096), 'cue_count')
        a = doc['associations']
        if not isinstance(a, list) or len(a) > MAX_ASSOCIATIONS:
            _bad('TOO_MANY', 'associations')
        seen = []
        for x in a:
            _exact(x, ('key', 'cue_ordinal'), 'association')
            if x['cue_ordinal'] is not None and not 0 <= _int(x['cue_ordinal'], (0, 4095), 'cue_ordinal') < n:
                _bad('ORDINAL_OUT_OF_RANGE', 'cue_ordinal')
            seen.append(x['key'])
        if seen != sorted(seen, key=lambda k: int(k[1:]) if isinstance(k, str) and k[1:].isdigit() else -1) or len(set(seen)) != len(seen):
            _bad('ASSOCIATIONS_NOT_SORTED_UNIQUE', 'associations')
        return doc
    base = ('schema', 'kind', 'passages', 'estimator') + {'timing-observation': ('run', 'source'), 'timing-candidate': ('lineage',),
                                                         'timing-profile': ('provenance',)}[kind]
    _exact({k: v for k, v in doc.items() if k != 'sources'}, base, kind)
    _exact(doc['estimator'], ('name', 'version'), 'estimator')
    for k in ('name', 'version'):
        if not (isinstance(doc['estimator'][k], str) and 0 < len(doc['estimator'][k]) <= 64):
            _bad('BAD_PROVENANCE_TEXT', k)
    _passages(doc)
    _sources(doc)
    if kind == 'timing-observation':
        _exact(doc['run'], ('run_id', 'duration_ms', 'ended'), 'run')
        _int(doc['run']['duration_ms'], DURATION_MS, 'duration_ms')
    return doc


# -- portable structure identity ---------------------------------------------------------------------------------------------------------
def structure_digest(library, song_id: str, revision_id: str) -> tuple:
    """(digest, cue_count) of ONE exact published song revision, independent of every local identity. The canonical document holds
    only the revision's cue order and, per cue, its termination and per layer the CONTENT digest of its asset, its bus and its
    extent. Song, cue, layer and asset identities, labels and the revision id are excluded, so a copy restore (which remaps
    identities) and a relabel keep the digest; reordering cues, changing content, a bus, an extent or a termination changes it."""
    song = library.song(song_id)
    rev = song.revision(revision_id)
    digest_of = {a.asset_id: a.digest.value for a in library.assets}
    doc = {'v': 1, 'cues': [{'termination': c.termination.value,
                             'layers': [{'content': digest_of[l.asset_id], 'bus': l.bus, 'extent': l.extent.value} for l in c.layers]}
                            for c in rev.cues]}
    return hashlib.sha256(_canon(doc)).hexdigest(), len(rev.cues)


def verify_revision(revision_bytes: bytes, profile_bytes_by_digest: dict, library, song_id: str, revision_id: str,
                    pinned_digest: str) -> dict:
    """The check made every time a pin is verified (ADR 0043 section 2a). Raises TimingDocError; nothing is repaired."""
    if hashlib.sha256(revision_bytes).hexdigest() != pinned_digest:
        _bad('REVISION_DIGEST_MISMATCH')
    rev = validate_document(revision_bytes)
    if rev['kind'] != 'timing-revision':
        _bad('WRONG_KIND')
    pd = rev['profile']
    prof = profile_bytes_by_digest.get(pd)
    if prof is None:
        _bad('PROFILE_MISSING')
    if hashlib.sha256(prof).hexdigest() != pd:
        _bad('PROFILE_DIGEST_MISMATCH')
    if validate_document(prof)['kind'] != 'timing-profile':
        _bad('WRONG_KIND')
    structure, count = structure_digest(library, song_id, revision_id)
    if rev['context']['structure'] != structure or rev['context']['cue_count'] != count:
        _bad('STRUCTURE_MISMATCH', 'approving the same knowledge against a changed song is a NEW approval')
    return rev


def structural_max_bytes(kind: str) -> int:
    """The largest document the structural bounds allow (all bounds saturated): the byte bound must not be the only guard."""
    from tests.prototypes import t0_limits as T
    ps = []
    for i in range(MAX_PASSAGES):
        p = T.passage(f'p{i}', 12345 + i, MAX_TRANSITIONS)
        p['uncertainty'] = list(UNCERTAINTY)
        p['transitions'] = [{'to': f'p{(i + j + 1) % MAX_PASSAGES}', 'kind': 'continues', 'confidence_ppt': 999} for j in range(MAX_TRANSITIONS)]
        ps.append(p)
    srcs = [hashlib.sha256(b'%d' % i).hexdigest() for i in range(MAX_SOURCES)]
    if kind == 'timing-revision':
        return len(_canon({'schema': 1, 'kind': kind, 'profile': srcs[0], 'context': {'structure': srcs[1], 'cue_count': 4096},
                           'associations': [{'key': f'p{i}', 'cue_ordinal': 4095} for i in range(MAX_ASSOCIATIONS)],
                           'provenance': {'observation_count': 999999, 'algorithm': {'name': 'x' * 64, 'version': 'y' * 64}}}))
    d = {'schema': 1, 'kind': kind, 'passages': ps, 'estimator': {'name': 'x' * 64, 'version': 'y' * 64}, 'sources': srcs}
    d.update({'timing-observation': {'run': {'run_id': '0' * 36, 'duration_ms': 86400000, 'ended': {'clock': 'reliable', 'date': '2026-12-28'}},
                                     'source': {'mode': 'reference_with_playback', 'reference_class': 'audio_input'}},
              'timing-candidate': {'lineage': {'based_on': srcs[2], 'observation_count': 999999, 'run_span': 999999,
                                               'quality': {'usable_ppt': 1000}, 'algorithm': {'name': 'x' * 64, 'version': 'y' * 64}}},
              'timing-profile': {'provenance': {'observation_count': 999999, 'run_span': 999999, 'quality': {'usable_ppt': 1000},
                                                'algorithm': {'name': 'x' * 64, 'version': 'y' * 64}}}}[kind])
    return len(_canon(d))
