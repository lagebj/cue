"""The `timing` section of catalog format 2 (V4T T2; ADR 0043 section 3): logical records only, strictly validated.

The immutable timing documents themselves are ordinary content-addressed objects of category `timing`; this module owns only
what the catalog records about them: which retained song a document belongs to, the order in which it was committed (`seq`, the
catalog generation at that commit: the existing single monotonic revision, never a second counter and never a date), the logical
identity of an approved revision, its state and supersession, and the working passage association of the current candidate.

Nothing here reads a document, interprets timing or learns anything: `cue.domain.timing` owns the documents and
`cue.store.store` owns the transactions. Every unknown key, unknown state, invalid identity, duplicate, unordered or
inconsistent record, and every record over a confirmed limit, is `STORE_CORRUPT` when read and `TIMING_BOUND_EXCEEDED` when
proposed (the store refuses before the commit point), never silently accepted or trimmed."""
import hashlib
from dataclasses import dataclass, field, replace
from types import MappingProxyType

from ..domain import timing as T
from ..domain.model import bad_id
from . import errors as E
from .layout import is_sha, is_uuid

STATES = ('approved', 'retired')
_KEY_OK = {f'p{i}' for i in range(T.MAX_PASSAGES)}

# stable constraint names of TIMING_BOUND_EXCEEDED (detail.constraint)
OBSERVATIONS_PER_SONG = 'OBSERVATIONS_PER_SONG'
CANDIDATES_PER_SONG = 'CANDIDATES_PER_SONG'
REVISIONS_PER_SONG = 'REVISIONS_PER_SONG'
DOCUMENTS_PER_SONG = 'DOCUMENTS_PER_SONG'
SONGS_PER_STORE = 'SONGS_PER_STORE'
REFERENCES_PER_STORE = 'REFERENCES_PER_STORE'
CATALOG_ADMISSION_CEILING = 'CATALOG_ADMISSION_CEILING'
TIMING_CATEGORY_CEILING = 'TIMING_CATEGORY_CEILING'


@dataclass(frozen=True)
class ObservationRecord:
    digest: str
    run_id: str
    seq: int


@dataclass(frozen=True)
class CandidateRecord:
    candidate_id: str
    digest: str
    based_on: str | None          # the approved logical revision (revision_id) this version evolved from, or None
    seq: int


@dataclass(frozen=True)
class RevisionRecord:
    revision_id: str
    index: int
    revision_digest: str
    profile_digest: str
    seq: int
    state: str
    supersedes: str | None


MAX_REVISION_INDEX = 1_000_000          # the lineage's high-water mark is a plain integer; this bound is documented and never approached in practice
MAX_REMOVED_MARKERS = T.MAX_REVISIONS_PER_SONG + T.MAX_CANDIDATES_PER_SONG    # every marker is named by a retained record, so this can never be a dead end


@dataclass(frozen=True)
class RemovedRevision:
    """ADR 0046 (D-T6-1): an intentionally removed approved revision that a retained record still NAMES as its predecessor (`supersedes`) or origin
    (`based_on`). It states honestly that the named identity was removed on purpose; it carries no timing content and is dropped as soon as nothing
    names it (the lineage's high-water mark, not the marker, is what keeps a number from being reused or a removed revision from returning)."""
    revision_id: str
    index: int
    generation: int            # the catalog generation of the removal (the existing single monotonic revision)


@dataclass(frozen=True)
class Lineage:
    """Present only once a revision of the song was ever removed (a store that never removed one is byte-identical to before). `next_index` is the
    monotonic allocation high-water mark: the next approved revision receives exactly this number, whatever is retained, and it never decreases."""
    next_index: int
    removed: tuple = ()        # RemovedRevision, ordered by index; bounded and each one named by a retained record


@dataclass(frozen=True)
class TimingSong:
    observations: tuple = ()
    candidates: tuple = ()
    revisions: tuple = ()
    working: object = field(default_factory=lambda: MappingProxyType({}))     # passage key -> cue_id | None, of the CURRENT candidate
    current: str | None = None      # candidate_id of the ONE approvable working candidate; every other candidate is retained history
    # D-T5-8 (supersedes the digest-only form of D-T5-6): the context is (ordinal, meaning digest, description). The DESCRIPTION is the bounded portable
    # musical meaning itself (termination and layers by CONTENT digest, bus and extent; no identity, no label, no audio) and `meaning` is its sha256, so
    # the meaning is reconstructable from the record. A record without a description (digest only) identifies a structure but cannot reconstruct it.
    # D-T5-6: the portable musical context each association was ESTABLISHED against: passage key -> (cue ordinal, meaning digest, description|None) of the cue it names,
    # in the structure the song had when the association was made or explicitly changed. Present only for associations established with context;
    # an association that lacks it (legacy state) keeps its conservative classification and is never given a context retrospectively.
    context: object = field(default_factory=lambda: MappingProxyType({}))
    lineage: Lineage | None = None     # ADR 0046; see `Lineage`. A song that holds only a lineage is NOT empty: the high-water mark is state

    @property
    def empty(self) -> bool:
        return not (self.observations or self.candidates or self.revisions or self.working or self.current or self.lineage)

    @property
    def next_index(self) -> int:
        """The number the next approved revision receives: the lineage's high-water mark, else the legacy rule (count + 1)."""
        return self.lineage.next_index if self.lineage is not None else len(self.revisions) + 1

    def removed_marker(self, revision_id) -> 'RemovedRevision | None':
        return next((m for m in (self.lineage.removed if self.lineage else ()) if m.revision_id == revision_id), None)

    def digests(self) -> set:
        out = {o.digest for o in self.observations} | {c.digest for c in self.candidates}
        for r in self.revisions:
            out.add(r.revision_digest)
            out.add(r.profile_digest)
        return out

    @property
    def current_candidate(self) -> CandidateRecord | None:
        """The explicitly established working candidate, never inferred from history or position (ADR 0043 D6)."""
        return next((c for c in self.candidates if c.candidate_id == self.current), None) if self.current else None

    @property
    def current_approved(self) -> RevisionRecord | None:
        return next((r for r in reversed(self.revisions) if r.state == 'approved'), None)

    def revision(self, revision_id: str) -> RevisionRecord | None:
        return next((r for r in self.revisions if r.revision_id == revision_id), None)


@dataclass(frozen=True)
class SongProvenance:
    """D-T5-5: the capability provenance of ONE song, retained independently of any published build: the unsupported required capability names
    and the opaque reserved metadata the song must carry into every later publication or export, whatever happens to the builds it was
    published in. Nothing is interpreted. It is not the requirement set of any published performance (those stay in the immutable builds)."""
    names: tuple = ()
    reserved: object = field(default_factory=lambda: MappingProxyType({}))

    @property
    def empty(self) -> bool:
        return not (self.names or self.reserved)


@dataclass(frozen=True)
class TimingCatalog:
    songs: object = field(default_factory=lambda: MappingProxyType({}))        # song_id -> TimingSong (never an empty one)
    provenance: object = field(default_factory=lambda: MappingProxyType({}))   # song_id -> SongProvenance (D-T5-5; never an empty one)
    archival: object = None                                                   # F17: ArchivalLedger, or None for a store whose archival history was never established

    def song(self, song_id: str) -> TimingSong:
        return self.songs.get(song_id) or TimingSong()

    def digests(self) -> set:
        out = set()
        for s in self.songs.values():
            out |= s.digests()
        return out

    def logical_references(self) -> int:
        return sum(len(s.observations) + len(s.candidates) + 2 * len(s.revisions) for s in self.songs.values())

    def with_song(self, song_id: str, song: TimingSong) -> 'TimingCatalog':
        d = dict(self.songs)
        if song.empty:
            d.pop(song_id, None)
        else:
            d[song_id] = song
        return replace(self, songs=MappingProxyType(dict(sorted(d.items()))))

    def with_provenance(self, song_id: str, prov: 'SongProvenance | None') -> 'TimingCatalog':
        d = dict(self.provenance)
        if prov is None or prov.empty:
            d.pop(song_id, None)
        else:
            d[song_id] = prov
        return replace(self, provenance=MappingProxyType(dict(sorted(d.items()))))

    def without_songs(self, song_ids) -> 'TimingCatalog':
        """The timing records and the provenance of songs that leave the retained library are not kept (D-T6-2: the verified Full archive that covered
        them carries them, lineage included; a record may only name a retained song)."""
        gone = set(song_ids)
        return replace(self, songs=MappingProxyType({k: v for k, v in self.songs.items() if k not in gone}),
                       provenance=MappingProxyType({k: v for k, v in self.provenance.items() if k not in gone}))

    def with_archival(self, ledger) -> 'TimingCatalog':
        return replace(self, archival=ledger)


MAX_LEDGER_ENTRIES = 512                        # the bound of the archival ledger; beyond it the OLDEST identities are summarised by `truncated`


@dataclass(frozen=True)
class ArchivalLedger:
    """F17: the durable, authoritative record of which song identities were archived, kept in the SAME atomic catalog commit that archived them. It does
    not depend on the evidence directory (history that can be lost, quarantined or compacted): a missing or damaged document cannot make an archived
    identity look unused. `entries` = the LATEST archival per identity as (song_id, export_id of the archive that recovered it or None, seq), sorted;
    `seq` counts archivals ever committed; `truncated` says the bound dropped older identities (an unseen identity is then unprovable, never unused)."""
    seq: int = 0
    entries: tuple = ()
    truncated: bool = False

    def entry(self, song_id: str):
        return next((e for e in self.entries if e[0] == song_id), None)

    def advance(self, items) -> 'ArchivalLedger':
        """`items`: ((song_id, export_id | None), ...) archived by ONE commit."""
        cur, seq = {e[0]: e for e in self.entries}, self.seq
        for sid, exp in items:
            seq += 1
            cur[sid] = (sid, exp, seq)
        rows, trunc = sorted(cur.values(), key=lambda e: e[2]), self.truncated
        if len(rows) > MAX_LEDGER_ENTRIES:
            rows, trunc = rows[len(rows) - MAX_LEDGER_ENTRIES:], True
        return ArchivalLedger(seq, tuple(sorted(rows)), trunc)


def parse_ledger(doc, generation: int) -> ArchivalLedger:
    _exact(doc, ('seq', 'entries', 'truncated'), 'the archival ledger')
    if (not _natural(doc['seq']) or type(doc['truncated']) is not bool or not isinstance(doc['entries'], list)
            or len(doc['entries']) > MAX_LEDGER_ENTRIES):
        raise _corrupt('the archival ledger is invalid')
    rows, ids = [], []
    for e in doc['entries']:
        if (not isinstance(e, list) or len(e) != 3 or not isinstance(e[0], str) or bad_id(e[0]) or not (e[1] is None or is_uuid(e[1]))
                or not _natural(e[2]) or not 1 <= e[2] <= doc['seq']):
            raise _corrupt('an archival ledger entry is invalid')
        rows.append((e[0], e[1], e[2]))
        ids.append(e[0])
    if ids != sorted(ids) or len(set(ids)) != len(ids) or len({r[2] for r in rows}) != len(rows):
        raise _corrupt('the archival ledger is not canonical')
    return ArchivalLedger(doc['seq'], tuple(rows), doc['truncated'])


def _corrupt(msg, **detail):
    return E.StoreError(E.STORE_CORRUPT, msg, detail)


def encode(tc: TimingCatalog) -> dict:
    """The exact accepted field order and record shapes of ADR 0043 section 3 (sorted keys come from the canonical dump)."""
    songs = {}
    for sid, s in sorted(tc.songs.items()):
        songs[sid] = {
            'observations': [{'digest': o.digest, 'run_id': o.run_id, 'seq': o.seq} for o in s.observations],
            'candidates': [{'candidate_id': c.candidate_id, 'digest': c.digest, 'based_on': c.based_on, 'seq': c.seq}
                           for c in s.candidates],
            'revisions': [{'revision_id': r.revision_id, 'index': r.index, 'revision_digest': r.revision_digest,
                           'profile_digest': r.profile_digest, 'seq': r.seq, 'state': r.state, 'supersedes': r.supersedes}
                          for r in s.revisions],
            'working': {k: ({'cue_id': v, 'context': context_document(s.context[k])} if k in s.context else {'cue_id': v})
                        for k, v in sorted(s.working.items(), key=lambda kv: T._knum(kv[0]))},
            'current': s.current}
        if s.lineage is not None:          # absent for every song that never removed a revision: those bytes are unchanged
            songs[sid]['lineage'] = {'next_index': s.lineage.next_index,
                                     'removed': [{'revision_id': m.revision_id, 'index': m.index, 'generation': m.generation}
                                                 for m in s.lineage.removed]}
    out = {'songs': songs}
    if tc.archival is not None:            # absent in every store whose archival history was never established: those bytes are unchanged
        out['archival'] = {'seq': tc.archival.seq, 'entries': [list(e) for e in tc.archival.entries], 'truncated': tc.archival.truncated}
    if tc.provenance:                      # absent for every catalog without independently retained provenance: those bytes are unchanged
        out['provenance'] = {sid: {'required': list(p.names), 'reserved': {k: p.reserved[k] for k in sorted(p.reserved)}}
                             for sid, p in sorted(tc.provenance.items())}
    return out


MAX_CONTEXT_DESCRIPTION_BYTES = 2048          # D-T5-8: the canonical size of one retained cue meaning; a cue whose meaning is larger keeps no description (never truncated)


def context_document(c) -> dict:
    """The catalog / archive document of one association context (ordinal, meaning digest and, when retained, the description)."""
    out = {'ordinal': c[0], 'meaning': c[1]}
    if len(c) > 2 and c[2] is not None:
        out['description'] = c[2]
    return out


def check_description(desc, meaning) -> None:
    """Strict: the exact shape of one cue of `structure_description`, within the size bound, and its canonical sha256 IS `meaning`. ValueError otherwise."""
    from ..domain.model import Extent, Termination
    if not (isinstance(desc, dict) and set(desc) == {'termination', 'layers'} and desc['termination'] in {t.value for t in Termination}
            and isinstance(desc['layers'], list)):
        raise ValueError('a cue description has a termination and layers')
    for l in desc['layers']:
        if not (isinstance(l, dict) and set(l) == {'content', 'bus', 'extent'} and is_sha(l['content']) and type(l['bus']) is str and 0 < len(l['bus']) <= 64
                and l['bus'].isprintable() and l['extent'] in {e.value for e in Extent}):
            raise ValueError('a layer description is invalid')
    raw = T.canonical_json(desc)
    if len(raw) > MAX_CONTEXT_DESCRIPTION_BYTES:
        raise ValueError('a cue description is over its bound')
    if hashlib.sha256(raw).hexdigest() != meaning:
        raise ValueError('the description is not the meaning it claims')


def parse_context(c) -> tuple:
    """(ordinal, meaning, description|None) from a catalog or archive context document; ValueError when anything is off."""
    if not (isinstance(c, dict) and set(c) in ({'ordinal', 'meaning'}, {'ordinal', 'meaning', 'description'})):
        raise ValueError('unexpected fields')
    if not (type(c['ordinal']) is int and 0 <= c['ordinal'] < T.CUE_COUNT[1] and is_sha(c['meaning'])):
        raise ValueError('ordinal or meaning')
    d = c.get('description')
    if 'description' in c:
        check_description(d, c['meaning'])
    return (c['ordinal'], c['meaning'], d)


MAX_PROVENANCE_RESERVED_BYTES = 64 << 10      # the archive's own bound for `capabilities.reserved` (one song's share can never exceed it)
MAX_PROVENANCE_SONGS = 1024


def check_provenance(names, reserved) -> None:
    """Strict validation of one song's retained provenance; raises STORE_CORRUPT. Untrusted input: types before anything else."""
    from ..domain import capabilities as CAP
    from . import fsio
    if not CAP.valid_names(names, 0) or not isinstance(reserved, dict) or not all(type(k) is str and CAP.NAME.fullmatch(k) for k in reserved):
        raise _corrupt('a retained song provenance is invalid')
    if not (names or reserved):
        raise _corrupt('a retained song provenance holds nothing')
    try:
        if len(fsio.dumps(dict(reserved))) > MAX_PROVENANCE_RESERVED_BYTES:
            raise _corrupt('a retained song provenance is too large')
    except (TypeError, ValueError) as e:
        raise _corrupt('a retained song provenance is not plain data') from e


def _exact(doc, keys, what):
    if not isinstance(doc, dict) or set(doc) != set(keys):
        raise _corrupt(f'{what} has unexpected or missing fields')


def _natural(v) -> bool:
    return type(v) is int and v >= 0


def parse_lineage(doc, generation: int) -> Lineage:
    """Strict: exact keys and types, bounded; ordering and referential rules are `_check_song`'s (they need the song's records)."""
    _exact(doc, ('next_index', 'removed'), 'a revision lineage')
    if type(doc['next_index']) is not int or not 2 <= doc['next_index'] <= MAX_REVISION_INDEX or not isinstance(doc['removed'], list) \
            or len(doc['removed']) > MAX_REMOVED_MARKERS:
        raise _corrupt('a revision lineage is invalid')
    out = []
    for m in doc['removed']:
        _exact(m, ('revision_id', 'index', 'generation'), 'a removed-revision marker')
        if not is_uuid(m['revision_id']) or type(m['index']) is not int or m['index'] < 1 or not _natural(m['generation']) or m['generation'] > generation:
            raise _corrupt('a removed-revision marker is invalid')
        out.append(RemovedRevision(m['revision_id'], m['index'], m['generation']))
    return Lineage(doc['next_index'], tuple(out))


def decode(doc, generation: int, song_ids) -> TimingCatalog:
    """Strict. `song_ids`: the retained songs of the library (a record may only name a retained song)."""
    ledger = None
    if isinstance(doc, dict) and set(doc) <= {'songs', 'provenance', 'archival'} and 'songs' in doc and len(doc) > 1:
        prov_doc = doc.get('provenance', {})
        if 'archival' in doc:
            ledger = parse_ledger(doc['archival'], generation)
        doc = {'songs': doc['songs']}
    else:
        prov_doc = {}
    _exact(doc, ('songs',), 'the timing section')
    if not isinstance(doc['songs'], dict):
        raise _corrupt('timing.songs is not an object')
    songs = {}
    for sid, rec in doc['songs'].items():
        if not isinstance(sid, str) or bad_id(sid) or sid not in song_ids:
            raise _corrupt('a timing record names a song that is not retained')
        if isinstance(rec, dict) and 'lineage' in rec:
            lin = parse_lineage(rec['lineage'], generation)
            rec = {k: v for k, v in rec.items() if k != 'lineage'}
        else:
            lin = None
        _exact(rec, ('observations', 'candidates', 'revisions', 'working', 'current'), 'a song timing record')
        if not (rec['current'] is None or is_uuid(rec['current'])):
            raise _corrupt('the current candidate identity is invalid')
        obs, cands, revs = [], [], []
        for lst, name in ((rec['observations'], 'observations'), (rec['candidates'], 'candidates'), (rec['revisions'], 'revisions')):
            if not isinstance(lst, list):
                raise _corrupt(f'{name} is not a list')
        for o in rec['observations']:
            _exact(o, ('digest', 'run_id', 'seq'), 'an observation record')
            if not is_sha(o['digest']) or not is_uuid(o['run_id']) or not _natural(o['seq']) or o['seq'] > generation:
                raise _corrupt('an observation record is invalid')
            obs.append(ObservationRecord(o['digest'], o['run_id'], o['seq']))
        for c in rec['candidates']:
            _exact(c, ('candidate_id', 'digest', 'based_on', 'seq'), 'a candidate record')
            if (not is_uuid(c['candidate_id']) or not is_sha(c['digest']) or not _natural(c['seq']) or c['seq'] > generation
                    or not (c['based_on'] is None or is_uuid(c['based_on']))):
                raise _corrupt('a candidate record is invalid')
            cands.append(CandidateRecord(c['candidate_id'], c['digest'], c['based_on'], c['seq']))
        for k, r in enumerate(rec['revisions']):
            _exact(r, ('revision_id', 'index', 'revision_digest', 'profile_digest', 'seq', 'state', 'supersedes'), 'a revision record')
            if (not is_uuid(r['revision_id']) or type(r['index']) is not int or r['index'] < 1 or not is_sha(r['revision_digest'])
                    or not is_sha(r['profile_digest']) or not _natural(r['seq']) or r['seq'] > generation
                    or r['state'] not in STATES or not (r['supersedes'] is None or is_uuid(r['supersedes']))):
                raise _corrupt('a revision record is invalid')
            revs.append(RevisionRecord(r['revision_id'], r['index'], r['revision_digest'], r['profile_digest'], r['seq'],
                                       r['state'], r['supersedes']))
        w = rec['working']
        if not isinstance(w, dict):
            raise _corrupt('the working association is not an object')
        working, ctx = {}, {}
        for key, v in w.items():
            if isinstance(v, dict) and set(v) == {'cue_id', 'context'}:
                try:
                    ctx[key] = parse_context(v['context'])
                except ValueError as e:
                    raise _corrupt(f'a working association context is invalid: {e}') from None
            else:
                _exact(v, ('cue_id',), 'a working association')
            working[key] = v['cue_id']
        check_working(working)
        if not set(ctx) <= {k for k, v in working.items() if v is not None}:
            raise _corrupt('a working association context belongs to no associated cue')
        song = TimingSong(tuple(obs), tuple(cands), tuple(revs), MappingProxyType(dict(sorted(working.items(), key=lambda kv: T._knum(kv[0])))),
                          rec['current'], MappingProxyType(dict(sorted(ctx.items(), key=lambda kv: T._knum(kv[0])))), lin)
        _check_song(song, sid)
        if song.empty:
            raise _corrupt('a timing record for a song holds no record')
        songs[sid] = song
    if list(doc['songs']) != sorted(doc['songs']):
        raise _corrupt('timing songs are not in canonical order')
    prov = {}
    if not isinstance(prov_doc, dict) or len(prov_doc) > MAX_PROVENANCE_SONGS or list(prov_doc) != sorted(prov_doc):
        raise _corrupt('the retained song provenance is invalid or not in canonical order')
    for sid, rec in prov_doc.items():
        if not isinstance(sid, str) or bad_id(sid) or sid not in song_ids:
            raise _corrupt('a retained provenance names a song that is not retained')
        _exact(rec, ('required', 'reserved'), 'a song provenance')
        check_provenance(rec['required'], rec['reserved'])
        prov[sid] = SongProvenance(tuple(rec['required']), MappingProxyType(dict(rec['reserved'])))
    tc = TimingCatalog(MappingProxyType(songs), MappingProxyType(prov), ledger)
    if role_conflict(tc) is not None:
        raise _corrupt('a content identity is recorded under two incompatible document kinds')
    if (problem := bounds_problem(tc)) is not None:
        raise _corrupt('the timing section exceeds a confirmed limit', constraint=problem)
    return tc


def check_working(working) -> None:
    """The one definition of a valid working association: known passage keys, a cue id (or None for the song-level key `p0` only)."""
    for key, cue in working.items():
        if (key not in _KEY_OK or not (cue is None or (isinstance(cue, str) and not bad_id(cue))) or (key == 'p0') != (cue is None)):
            raise _corrupt('a working association is invalid')


def check_export_song(s: TimingSong, sid: str, profile: str) -> None:
    """The referential integrity of the timing records ONE export carries (T4 PR 38 F05); `StoreError(STORE_CORRUPT)` when invalid. The
    same semantics as the catalog, applied to the part of it the profile reconstructs:

    * `full`: the complete retained state, so every relationship resolves INSIDE the export (`_check_song`: ordering, uniqueness, supersession
      to an earlier carried revision, candidate lineage to a carried revision, the current candidate and the working association together),
      consecutive revision indexes, valid passage keys.
    * `performance`: only the immutable revisions a published build pins. A revision's `index` and `supersedes` are historical provenance
      of the store it came from and need not resolve inside the archive; the immutable relationships are already committed by the revision
      document. Identities, digests, states and uniqueness are still validated; observations, candidates and working state must be absent.

    A state outside `STATES`, an invalid identity or digest, a duplicate, or a dangling reference is never accepted because its digests are
    otherwise correct."""
    for r in s.revisions:
        if not is_uuid(r.revision_id) or not is_sha(r.revision_digest) or not is_sha(r.profile_digest) or r.state not in STATES \
                or not (r.supersedes is None or is_uuid(r.supersedes)) or type(r.index) is not int or r.index < 1:
            raise _corrupt('a revision record is invalid', song=sid)
    for c in s.candidates:
        if not is_uuid(c.candidate_id) or not is_sha(c.digest) or not (c.based_on is None or is_uuid(c.based_on)):
            raise _corrupt('a candidate record is invalid', song=sid)
    for o in s.observations:
        if not is_sha(o.digest) or not is_uuid(o.run_id):
            raise _corrupt('an observation record is invalid', song=sid)
    if profile == 'full':
        _check_song(s, sid)                  # indexes: consecutive without a lineage, strictly increasing and explained with one
        check_working(s.working)
        return
    ids = [r.revision_id for r in s.revisions]
    if len(set(ids)) != len(ids) or len({r.index for r in s.revisions}) != len(ids):
        raise _corrupt('duplicate logical revision', song=sid)
    if s.candidates or s.observations or s.working or s.current or s.lineage is not None:
        raise _corrupt('a performance export carries no working material or lineage', song=sid)


def limits() -> dict:
    """The confirmed retention limits (ADR 0043 section 7) for display; read-only copies of the one source of truth, never a second constant."""
    return {'observations': T.MAX_OBSERVATIONS_PER_SONG, 'candidates': T.MAX_CANDIDATES_PER_SONG, 'revisions': T.MAX_REVISIONS_PER_SONG,
            'category_ceiling_bytes': T.TIMING_CATEGORY_CEILING_BYTES}


def _check_song(s: TimingSong, sid: str) -> None:
    """Uniqueness, order and referential integrity inside one song (shared by decode and by the store before commit)."""
    for lst, name in ((s.observations, 'observation'), (s.candidates, 'candidate'), (s.revisions, 'revision')):
        seqs = [x.seq for x in lst]
        if seqs != sorted(seqs) or len(set(seqs)) != len(seqs):
            raise _corrupt(f'{name} records are not strictly ordered by commit sequence', song=sid)
    if len({o.digest for o in s.observations}) != len(s.observations) or len({o.run_id for o in s.observations}) != len(s.observations):
        raise _corrupt('duplicate observation record', song=sid)
    if len({c.candidate_id for c in s.candidates}) != len(s.candidates) or len({c.digest for c in s.candidates}) != len(s.candidates):
        raise _corrupt('duplicate candidate record', song=sid)
    ids = [r.revision_id for r in s.revisions]
    if len(set(ids)) != len(ids):
        raise _corrupt('duplicate logical revision', song=sid)       # equal document bytes are allowed; equal identities are not
    _check_lineage(s, sid, ids)
    if s.working and not s.candidates:
        raise _corrupt('a working association exists without a candidate', song=sid)
    if s.current is not None and s.current not in {c.candidate_id for c in s.candidates}:
        raise _corrupt('the current candidate is not a retained candidate', song=sid)
    if bool(s.working) != (s.current is not None):
        raise _corrupt('a working association and a current candidate exist together or not at all', song=sid)


def canonical(s: 'TimingSong') -> 'TimingSong':
    """PR 40 F11: the ONE canonicalisation of a song's lineage, applied at the mutation boundary of EVERY accepted change before the strict validator
    runs (decoding stays strict and never repairs). A removal marker exists only while a retained revision's `supersedes` or a retained candidate's
    `based_on` names it, so any mutation that changes those references (discarding a candidate, a reset, an approval that retires a candidate, a
    retention eviction, a removal) may leave a marker unreferenced; it is dropped here. The allocation high-water mark, every retained identity and
    number, every supersession and every candidate provenance are untouched; nothing is fabricated; the result is deterministic and never larger.
    A lineage that explains nothing and equals the legacy numbering becomes None (the exact legacy form); a lineage-only song (no revision at all)
    keeps its high-water mark."""
    lin = s.lineage
    if lin is None:
        return s
    named = {r.supersedes for r in s.revisions if r.supersedes} | {c.based_on for c in s.candidates if c.based_on}
    keep = tuple(m for m in lin.removed if m.revision_id in named)
    idx = [r.index for r in s.revisions]
    new = None if (not keep and idx == list(range(1, len(idx) + 1)) and lin.next_index == len(idx) + 1) else Lineage(lin.next_index, keep)
    if new == lin:
        return s
    return TimingSong(s.observations, s.candidates, s.revisions, s.working, s.current, s.context, new)


def advance_lineage(lin: Lineage | None, allocated: int) -> Lineage | None:
    """The lineage after `allocated` was just given to a new revision: unchanged for a song that never removed one (the legacy rule stays exact),
    otherwise the high-water mark moves past it. It never decreases."""
    return None if lin is None else Lineage(allocated + 1, lin.removed)


def _check_lineage(s: TimingSong, sid: str, ids: list) -> None:
    """Revision numbering and provenance (ADR 0046 / D-T6-1). Without a lineage the legacy rule is exact: indexes are 1..n in order and every
    reference names a retained earlier record. With one: indexes are strictly increasing and below the high-water mark; a removed predecessor is
    accepted ONLY when an explicit marker states it was removed on purpose (and only while a retained record names it); anything else that is
    missing is an unexplained dangling reference and is corrupt. Nothing is renumbered, rewritten or fabricated to make a list look contiguous."""
    idx = [r.index for r in s.revisions]
    lin = s.lineage
    if lin is None:
        if idx != list(range(1, len(idx) + 1)):
            raise _corrupt('revision indexes are not consecutive', song=sid)
        marks: dict = {}
    else:
        if idx != sorted(set(idx)) or (idx and idx[-1] >= lin.next_index):
            raise _corrupt('revision indexes are not strictly increasing below the allocation high-water mark', song=sid)
        mi = [m.index for m in lin.removed]
        if mi != sorted(set(mi)) or set(mi) & set(idx) or (mi and mi[-1] >= lin.next_index) or len({m.revision_id for m in lin.removed}) != len(mi) \
                or {m.revision_id for m in lin.removed} & set(ids) or len(mi) > MAX_REMOVED_MARKERS:
            raise _corrupt('removed-revision markers are inconsistent with the retained revisions', song=sid)
        if idx == list(range(1, len(idx) + 1)) and lin.next_index == len(idx) + 1 and not lin.removed:
            raise _corrupt('a revision lineage that explains nothing is not the canonical form', song=sid)
        marks = {m.revision_id: m for m in lin.removed}
    index_of = {r.revision_id: r.index for r in s.revisions}
    seen: set = set()
    named: set = set()
    for r in s.revisions:
        if r.supersedes is not None:
            if r.supersedes in marks:
                if marks[r.supersedes].index >= r.index:
                    raise _corrupt('a revision supersedes a removed one that is not earlier', song=sid)
                named.add(r.supersedes)
            elif r.supersedes not in seen:
                raise _corrupt('a revision supersedes one that is not an earlier record', song=sid)
        seen.add(r.revision_id)
    for c in s.candidates:
        if c.based_on is not None:
            if c.based_on in marks:
                named.add(c.based_on)
            elif c.based_on not in index_of:
                raise _corrupt('a candidate is based on a revision that is not retained', song=sid)
    if set(marks) != named:
        raise _corrupt('a removed-revision marker is named by no retained record (or a reference is unexplained)', song=sid)


def role_conflict(tc: TimingCatalog) -> str | None:
    """The first digest recorded under two incompatible document kinds, else None: a content identity has exactly one role."""
    roles: dict = {}
    for ts in tc.songs.values():
        for kind, digests in ((T.OBSERVATION, [o.digest for o in ts.observations]), (T.CANDIDATE, [c.digest for c in ts.candidates]),
                              (T.PROFILE, [r.profile_digest for r in ts.revisions]), (T.REVISION, [r.revision_digest for r in ts.revisions])):
            for d in digests:
                if roles.setdefault(d, kind) != kind:
                    return d
    return None


def bounds_problem(tc: TimingCatalog) -> str | None:
    """The first confirmed limit (ADR 0043 section 7) the records exceed, by stable constraint name, else None. The byte limits
    of documents belong to the documents (`cue.domain.timing`); the catalog size ceilings belong to the store."""
    for s in tc.songs.values():
        if len(s.observations) > T.MAX_OBSERVATIONS_PER_SONG:
            return OBSERVATIONS_PER_SONG
        if len(s.candidates) > T.MAX_CANDIDATES_PER_SONG:
            return CANDIDATES_PER_SONG
        if len(s.revisions) > T.MAX_REVISIONS_PER_SONG:
            return REVISIONS_PER_SONG
        if len(s.digests()) > T.UNIQUE_DOCUMENTS_PER_SONG:
            return DOCUMENTS_PER_SONG
        if len(s.working) > T.MAX_ASSOCIATIONS:
            return DOCUMENTS_PER_SONG
    if len(tc.songs) > T.MAX_TIMING_SONGS_PER_STORE:
        return SONGS_PER_STORE
    if tc.logical_references() > T.MAX_LOGICAL_DOCUMENT_REFERENCES:
        return REFERENCES_PER_STORE
    return None


# -- the meaning of a working association against the song structures that exist (ADR 0043 T5; owner decision O-T5-1) ----------------------
CURRENT, STALE, UNRECONSTRUCTABLE, NONE = 'current', 'stale', 'unreconstructable', 'none'


def _meanings(song, library) -> tuple:
    """({cue_id: {meaning}} over every retained structure, {cue_id: meaning} in the CURRENT structure, {meaning digest: portable cue description}). The meaning of a cue in one structure is
    what the portable structure contract (`timing.structure_description`) says it is: its ordinal in that structure and its portable
    description (termination and layers by CONTENT digest, bus and extent), never its local identity or label. A structure whose portable
    description cannot be established contributes the meaning `None` (unknown) for each of its cues, which is never equal to anything."""
    from ..domain import timing as T
    from ..domain.model import SongRevision
    digests = {a.asset_id: a.digest for a in library.assets}
    structures = [SongRevision(r.revision_id, r.cues) for r in song.revisions]
    if song.draft is not None:
        structures.append(SongRevision('draft', song.draft.cues))
    seen: dict = {}
    current: dict = {}
    described: dict = {}
    for n, st in enumerate(structures):
        try:
            desc = T.structure_description(st, digests)['cues']
        except T.TimingError:
            desc = None
        for i, c in enumerate(st.cues):
            m = None if desc is None else (i, hashlib.sha256(T.canonical_json(desc[i])).hexdigest())
            seen.setdefault(c.cue_id, set()).add(m)
            if m is not None:
                described[m[1]] = desc[i]
            if n == len(structures) - 1:
                current[c.cue_id] = m
    return seen, current, described


def context_of(song, library, assoc) -> dict:
    """D-T5-6: the portable musical context of an association being ESTABLISHED or explicitly changed, taken from the song's CURRENT structure (the
    draft when one exists, else the latest published revision): {passage key: (cue ordinal, meaning digest)} for each named cue. A cue whose
    structure cannot be described, or that is not in the current structure, gets none: a context is never invented."""
    _, current, described = _meanings(song, library)
    out = {}
    for k, c in assoc.items():
        if c is None or current.get(c) is None:
            continue
        ordinal, meaning = current[c]
        d = described.get(meaning)
        keep = d if d is not None and len(T.canonical_json(d)) <= MAX_CONTEXT_DESCRIPTION_BYTES else None
        out[k] = (ordinal, meaning, keep)
    return out


def association_status(ts, song, library) -> dict:
    """Whether the working association of `ts` still means what it said, judged by MUSICAL MEANING and never by identifier membership (PR 39 F03).

    A working association records only passage key -> local cue id, and not the structure it was made against. Its meaning is therefore
    established only where the retained structures of the song (every published revision and the draft; the CURRENT structure is the draft when
    one exists, else the latest published revision) leave no doubt: a cue identity that is reused, moved, reordered or edited carries more than
    one portable meaning across those structures, and nothing retained says which one the association was made against. That context is never
    invented.

    * `none`: no working association.
    * `current`: every named cue exists in the current structure and has the SAME portable meaning (ordinal and description) in every retained
      structure that holds it.
    * `stale`: every named cue either satisfies that, or exists only in historical structures with ONE portable meaning, so the association is
      faithfully reconstructable as historical knowledge. It is preserved, recognisable as historical, INACTIVE (a working association is never
      active in Performance and never approved) and never silently re-pointed at another cue.
    * `unreconstructable`: some named cue is in no retained structure, or has more than one portable meaning across them (ambiguous), or its
      structure cannot be described: the meaning cannot be reconstructed faithfully.
    Pure and total; it never changes, adopts, remaps or discards anything.
    Returns {state, stale: [passage keys], unresolved: [passage keys], ambiguous: [passage keys], active: False}."""
    if ts is None or not ts.working:
        return {'state': NONE, 'stale': [], 'unresolved': [], 'ambiguous': [], 'active': False, 'contextual': [], 'structure_not_retained': []}
    seen, current, _ = _meanings(song, library)
    stale, unresolved, ambiguous, contextual, unretained = [], [], [], [], []
    held = {m for ms in seen.values() for m in ms if m is not None}
    for key, cue in ts.working.items():
        if cue is None:
            continue
        ctx = ts.context.get(key) if getattr(ts, 'context', None) else None
        if ctx is not None:
            # D-T5-6: the association recorded WHAT it meant when it was made. It is current only while the cue still means that; otherwise it is
            # historical knowledge (inactive), and its meaning is known from the record itself, never inferred from an identifier. Whether a retained
            # structure still shows that meaning is reported, not assumed: a digest alone is not proof that the structure is recoverable.
            contextual.append(key)
            if current.get(cue) != tuple(ctx[:2]):
                stale.append(key)
                # D-T5-8: the meaning is RECONSTRUCTABLE when the record itself retains its description, or a retained structure still shows it. A
                # digest alone identifies a structure and is not proof that the structure is recoverable.
                if (len(ctx) < 3 or ctx[2] is None) and tuple(ctx[:2]) not in held:
                    unretained.append(key)
            continue
        ms = seen.get(cue)
        if not ms or None in ms:
            unresolved.append(key)                    # no retained structure holds it, or its structure cannot be described
        elif len(ms) > 1:
            ambiguous.append(key)                     # one identity, several musical meanings: which one was meant is not recorded
        elif cue not in current:
            stale.append(key)                         # one established meaning, held only by historical structures
    bad = unresolved + ambiguous + unretained
    state = UNRECONSTRUCTABLE if bad else STALE if stale else CURRENT
    return {'state': state, 'stale': stale, 'unresolved': sorted(bad, key=lambda k: int(k[1:]) if k[1:].isdigit() else 0),
            'ambiguous': ambiguous, 'active': False, 'contextual': contextual, 'structure_not_retained': unretained}


def rebase(ts: TimingSong, base: int) -> TimingSong:
    """A song's records re-sequenced for a RESTORE commit: the catalog's own rule (`seq` is a commit generation, strictly ordered within a
    list) is kept by giving the n records of each list the generations base+1 .. base+n in their canonical order; the restore commit consumes
    as many generations as its longest list needs. Order, identities, digests, states and lineage are untouched."""
    from dataclasses import replace
    return TimingSong(tuple(replace(o, seq=base + 1 + i) for i, o in enumerate(ts.observations)),
                      tuple(replace(c, seq=base + 1 + i) for i, c in enumerate(ts.candidates)),
                      tuple(replace(r, seq=base + 1 + i) for i, r in enumerate(ts.revisions)), ts.working, ts.current, ts.context,
                      None if ts.lineage is None else Lineage(ts.lineage.next_index, tuple(replace(m, generation=min(m.generation, base))
                                                                                             for m in ts.lineage.removed)))
