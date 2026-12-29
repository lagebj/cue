"""The canonical archive format 2 `timing` block (ADR 0043 section 5), as a PURE representation (V4T T2, decision D1).

T2 establishes WHAT the block is and measures it on the real serialiser, so backup viability is judged on the actual archive shape. It
writes no archive, reads none and restores nothing: the format 2 writer, reader, verification and restore are T5. T5 reuses this
module; it may add the pins a published build supplies (T3) but may not change the shape of what is here.

    {profiles:     [{song_id, revision_id, index, revision_digest, profile_digest, state, supersedes}],
     candidates:   [{song_id, candidate_id, digest, based_on, seq}],
     observations: [{song_id, digest, run_id, seq}],
     working:      {song_id: {candidate_id, cues: {passage_key: cue_id | null}}},
     pins:         [{song_id, revision_id, revision_digest}]}

`supersedes`, `seq` and the working `candidate_id` are the refinements of ADR 0043 section 5 that the retained records need to
reconstruct lineage, ordering and the ONE current working candidate (D6); every list is ordered by (song, seq/index) so the bytes are
canonical. A Full archive of songs carries no `pins` (a pin belongs to a published build, T3). The documents the block names are
ordinary archive assets (their digests are in the song dependency lists and the asset table), never embedded in the block."""
from ..domain import capabilities as CAP
from ..domain import reconstruction as RC
from ..store import fsio
from ..store import timing_records as TR

KEYS = ('profiles', 'candidates', 'observations', 'working', 'pins')
CAPABILITY = CAP.ADAPTIVE_TIMING        # an archive carrying a timing block requires it (never added to PLAYBACK_CAPABILITIES)


def block(songs: dict, pins=()) -> dict:
    """The block for `songs` ({song_id: TimingSong}); `pins` is [(song_id, revision_id, revision_digest)] (a Performance archive). The
    per-song content is `domain.reconstruction.song_records`, the one canonical representation the identities also use."""
    out = {k: [] for k in KEYS}
    out['working'] = {}
    for sid in sorted(songs):
        rec = RC.song_records(sid, songs[sid])
        for k in ('profiles', 'candidates', 'observations'):
            out[k] += rec[k]
        if rec['working'] is not None:
            out['working'][sid] = rec['working']
    out['pins'] = [{'song_id': s, 'revision_id': r, 'revision_digest': d} for s, r, d in sorted(pins)]
    lin = [RC.song_records(sid, songs[sid])['lineage'] for sid in sorted(songs) if getattr(songs[sid], 'lineage', None) is not None]
    if lin:                      # ADR 0046: only an archive of a song with lineage gaps (format 3); every other block is unchanged
        out['lineage'] = lin
    return out


def documents(songs: dict) -> dict:
    """{song_id: set of timing document digests} the block names (profiles, revisions, candidates, observations)."""
    return {sid: set(ts.digests()) for sid, ts in songs.items()}


def references(songs: dict) -> int:
    """Logical timing document REFERENCES: one per observation, one per candidate, two per revision (profile and revision document).
    Independent of physical deduplication."""
    return sum(len(t.observations) + len(t.candidates) + 2 * len(t.revisions) for t in songs.values())


def records(songs: dict) -> int:
    """Timing RECORDS the block represents (profiles + candidates + observations + working associations)."""
    return sum(len(t.observations) + len(t.candidates) + len(t.revisions) + (1 if t.current is not None else 0) for t in songs.values())


# ----------------------------------------------------------------------------------------------------------------------------------
# T5: the strict READER of the block and the coverage scope (ADR 0043 section 5; owner decision D-T4-1). Hostile input: every key, type,
# identity, digest, state, ordering and bound is validated; the parsed facts are rebuilt into the canonical block and compared with the
# input, so nothing malformed, duplicated, unordered or unexplained is ever normalised into an acceptable archive.
# ----------------------------------------------------------------------------------------------------------------------------------
from types import MappingProxyType

from ..domain import timing as T
from ..domain.model import bad_id
from ..store.layout import is_sha, is_uuid

COVERAGE_KEYS = ('scope',)
_PROFILE = ('song_id', 'revision_id', 'index', 'revision_digest', 'profile_digest', 'state', 'supersedes')
_CANDIDATE = ('song_id', 'candidate_id', 'digest', 'based_on', 'seq')
_OBSERVATION = ('song_id', 'digest', 'run_id', 'seq')
_WORKING = ('candidate_id', 'cues')
_LINEAGE = ('song_id', 'next_index', 'removed')
_PIN = ('song_id', 'revision_id', 'revision_digest')
_SCOPE = ('song_id', 'revision_id', 'revision_digest', 'profile_digest')
MAX_ROWS = T.MAX_LOGICAL_DOCUMENT_REFERENCES       # no list can name more rows than the store's own confirmed ceiling of logical references


class BlockError(ValueError):
    """The timing block (or the coverage scope) is malformed. The message is bounded and names no path."""


def _need(cond, why):
    if not cond:
        raise BlockError(why)


def _rows(v, keys, what):
    _need(isinstance(v, list) and len(v) <= MAX_ROWS, f'{what} is not a bounded list')
    for r in v:
        _need(isinstance(r, dict) and set(r) == set(keys), f'{what} holds a record with unexpected or missing fields')
    return v


def _nat(v):
    return type(v) is int and v >= 0


def parse(doc, profile: str) -> tuple:
    """(songs {song_id: TimingSong}, pins tuple of Pin) of a format 2 `timing` block. Raises BlockError. A pin without the revision record
    it names, or naming other digests, is refused."""
    _need(isinstance(doc, dict) and set(doc) in (set(KEYS), set(KEYS) | {'lineage'}), 'the timing block has unexpected or missing fields')
    lineage_rows = _rows(doc['lineage'], _LINEAGE, 'timing.lineage') if 'lineage' in doc else []
    _need('lineage' not in doc or (lineage_rows and profile == 'full'), 'a timing lineage is carried only by a Full archive, and never empty')
    prof = _rows(doc['profiles'], _PROFILE, 'timing.profiles')
    cands = _rows(doc['candidates'], _CANDIDATE, 'timing.candidates')
    obs = _rows(doc['observations'], _OBSERVATION, 'timing.observations')
    pins = _rows(doc['pins'], _PIN, 'timing.pins')
    working = doc['working']
    _need(isinstance(working, dict) and len(working) <= 1024, 'timing.working is not a bounded object')
    by: dict = {}

    def mine(sid):
        _need(isinstance(sid, str) and not bad_id(sid), 'a timing record names an invalid song identity')
        return by.setdefault(sid, {'revisions': [], 'candidates': [], 'observations': []})
    for r in prof:
        _need(is_uuid(r['revision_id']) and type(r['index']) is int and r['index'] >= 1 and is_sha(r['revision_digest'])
              and is_sha(r['profile_digest']) and r['state'] in TR.STATES and (r['supersedes'] is None or is_uuid(r['supersedes'])),
              'a revision record is invalid')
        mine(r['song_id'])['revisions'].append(TR.RevisionRecord(r['revision_id'], r['index'], r['revision_digest'], r['profile_digest'],
                                                                 r['index'], r['state'], r['supersedes']))
    for c in cands:
        _need(is_uuid(c['candidate_id']) and is_sha(c['digest']) and _nat(c['seq']) and (c['based_on'] is None or is_uuid(c['based_on'])),
              'a candidate record is invalid')
        mine(c['song_id'])['candidates'].append(TR.CandidateRecord(c['candidate_id'], c['digest'], c['based_on'], c['seq']))
    for o in obs:
        _need(is_sha(o['digest']) and is_uuid(o['run_id']) and _nat(o['seq']), 'an observation record is invalid')
        mine(o['song_id'])['observations'].append(TR.ObservationRecord(o['digest'], o['run_id'], o['seq']))
    cur: dict = {}
    for sid, w in working.items():
        mine(sid)
        _need(isinstance(w, dict) and set(w) in (set(_WORKING), set(_WORKING) | {'context'}) and is_uuid(w['candidate_id'])
              and isinstance(w['cues'], dict) and 0 < len(w['cues']) <= T.MAX_ASSOCIATIONS, 'a working association is invalid')
        ctx = {}
        if 'context' in w:                      # D-T5-6: the portable musical context the association was established against (optional, never invented)
            c = w['context']
            _need(isinstance(c, dict) and 0 < len(c) <= T.MAX_ASSOCIATIONS and set(c) <= {k for k, v in w['cues'].items() if v is not None},
                  'a working association context is invalid')
            try:
                ctx = {k: TR.parse_context(x) for k, x in c.items()}      # strict: shape, bounds and the description's own digest (D-T5-8)
            except ValueError as e:
                raise BlockError(f'a working association context is invalid: {e}') from None
        try:
            TR.check_working(w['cues'])
        except Exception as e:
            raise BlockError('a working association is invalid') from e
        cur[sid] = (w['candidate_id'], dict(w['cues']), ctx)
    lins: dict = {}
    for r in lineage_rows:
        sid = r['song_id']
        _need(isinstance(sid, str) and not bad_id(sid) and sid not in lins, 'a lineage names an invalid or repeated song')
        mine(sid)                   # F12: a lineage-only song (no document at all, only its allocation high-water mark) is retained state in its own right;
        #                             that the song is one the archive carries is checked against the manifest by the reader
        _need(type(r['next_index']) is int and 2 <= r['next_index'] <= TR.MAX_REVISION_INDEX and isinstance(r['removed'], list)
              and len(r['removed']) <= TR.MAX_REMOVED_MARKERS, 'a lineage is invalid')
        marks = []
        for m in r['removed']:
            _need(isinstance(m, dict) and set(m) == {'revision_id', 'index'} and is_uuid(m['revision_id']) and type(m['index']) is int and m['index'] >= 1,
                  'a removed-revision marker is invalid')
            marks.append(TR.RemovedRevision(m['revision_id'], m['index'], 0))
        lins[sid] = TR.Lineage(r['next_index'], tuple(marks))
    songs = {}
    for sid in sorted(by):
        d = by[sid]
        c = cur.get(sid)
        songs[sid] = TR.TimingSong(tuple(d['observations']), tuple(d['candidates']), tuple(d['revisions']),
                                   MappingProxyType(dict(sorted(c[1].items(), key=lambda kv: T._knum(kv[0])))) if c else MappingProxyType({}),
                                   c[0] if c else None,
                                   MappingProxyType(dict(sorted(c[2].items(), key=lambda kv: T._knum(kv[0])))) if c else MappingProxyType({}),
                                   lins.get(sid))
    out = []
    for p in pins:
        _need(is_uuid(p['revision_id']) and is_sha(p['revision_digest']) and isinstance(p['song_id'], str) and not bad_id(p['song_id']),
              'a timing pin is invalid')
        ts = songs.get(p['song_id'])
        rec = ts.revision(p['revision_id']) if ts is not None else None
        _need(rec is not None and rec.revision_digest == p['revision_digest'], 'a timing pin names no revision record of its song')
        out.append(RC.Pin(p['song_id'], rec.revision_id, rec.revision_digest, rec.profile_digest))
    try:
        RC.declared_pins(out)
    except RC.TimingIdentityError as e:
        raise BlockError(str(e)) from e
    pins_t = tuple(sorted(out))
    # the canonical form is the ONLY accepted form: rebuilding it from the parsed facts must reproduce the input exactly
    again = block(songs, [(p.song_id, p.revision_id, p.revision_digest) for p in pins_t])
    _need(again == doc and fsio.dumps(again) == fsio.dumps(doc), 'the timing block is not in its canonical form (order, duplicates or types)')
    return songs, pins_t


def coverage_block(scope) -> dict:
    """The canonical `coverage` of a Full export: the song-level playback scope, sorted. Never a build pin and never a published build."""
    return {'scope': [{'song_id': p.song_id, 'revision_id': p.revision_id, 'revision_digest': p.revision_digest,
                       'profile_digest': p.profile_digest} for p in sorted(RC.pins_of(scope))]}


def parse_coverage(doc, profile: str):
    """None for a Performance archive (`coverage` is null); a tuple of pins for a Full archive. Strict; canonical order required."""
    if profile == 'performance':
        _need(doc is None, 'a Performance archive declares no coverage scope')
        return None
    _need(isinstance(doc, dict) and set(doc) == set(COVERAGE_KEYS), 'the coverage block has unexpected or missing fields')
    rows = _rows(doc['scope'], _SCOPE, 'coverage.scope')
    out = []
    for r in rows:
        _need(isinstance(r['song_id'], str) and not bad_id(r['song_id']) and is_uuid(r['revision_id']) and is_sha(r['revision_digest'])
              and is_sha(r['profile_digest']), 'a coverage entry is invalid')
        out.append(RC.Pin(r['song_id'], r['revision_id'], r['revision_digest'], r['profile_digest']))
    try:
        pins = RC.declared_pins(out)
    except RC.TimingIdentityError as e:
        raise BlockError(str(e)) from e
    _need(fsio.dumps(coverage_block(pins)) == fsio.dumps(doc), 'the coverage scope is not in its canonical order')
    return pins
