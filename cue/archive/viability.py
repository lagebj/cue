"""The ONE backup-viability evaluator (ADR 0043 section 11; V4T T2; decisions D1, D2, D5).

A retained scope is BACKUP-VIABLE when every structural dimension of its would-be Full archive is within the bound the archive writer,
the archive validator and the evidence/intent readers enforce. The dimensions are independent: a pass on one says nothing about
another. T2 decides, BEFORE a timing change commits, whether the projected state would leave a viable scope unrecoverable, would
leave a newly created scope unrecoverable, or would worsen an already oversized one (11.2). T3 (publication), T5 (export planning,
grouping, verification, restore) and the backup service's planning reuse this module; none copies it.

Every limit is READ from its authoritative definition (`archive.schema`, `store.evidence`, `store.layout`), never restated.

How each quantity is measured (every figure is EXACT for the selection it describes, or a proven maximum where a later stage chooses it)
  Counts (digests, logical asset identities, songs, chunks, gains, payload bytes) are arithmetic over the actual closure at the shared
  chunk size, with the real chunk count and short final chunk of every asset. The manifest is the real `manifest_document` serialised by
  the real canonical serialiser, with ONE exception that is arithmetic and not an approximation: the per-asset chunk lists are not
  materialised (an impossible chunk count would be an impossible allocation) but added as their exact serialised length,
  `chunk_list_bytes` (fixed record bytes read from the serialiser + the decimal widths of the indexes by width range + the widths of
  the full-chunk size and of the final short chunk + the commas). It is therefore valid, and comparable dimension by dimension, for a
  scope that already exceeds a count limit: nothing is ever a lower bound. The evidence document and the intent are the real encoders.
  Where a value is chosen at write time the PROVEN MAXIMUM SERIALISED BYTES are used, not characters: the canonical serialiser is ASCII,
  a BMP character costs at most 6 bytes (`\\uXXXX`) and a supplementary character 12 (a surrogate pair), so an N-character printable text
  costs at most 12 N bytes (`_wide`). Applied to the writer version (32 characters, the validator accepts any printable text), the media
  label (64), the archive name (128) and failure and partial names (64, 128) of the receipt; the clock word is the longest of the three;
  counters use `MAX_COUNTER` (2^53 - 1, the largest integer a JSON reader keeps exactly) and the exported byte count its format maximum.
  Values that ARE known (labels, ids, asset names, capability provenance, reserved metadata) are the real ones, measured as serialised.
  The prospective FORMAT 2 manifest also carries `capabilities.stated` (the stated or inherited names, as in a published build): exact when
  the source knows it, otherwise the proven upper bound `required` (`stated ⊆ required`; a subset's serialised list is never longer).
  A scope that cannot be measured at all (an unknown size, an invalid structure) is `NotEvaluable`: the caller refuses.

Logical asset identities and content digests are different things and are counted separately: `assets` is the number of DISTINCT
library asset identities (what the validator bounds; many identities may share one digest and are never collapsed), `digests` the
number of unique content digests (audio and timing documents together), `timing_references` the logical timing document references,
independent of physical deduplication. Pure: no I/O, no state."""
from dataclasses import dataclass

from ..domain import capabilities as CAP
from ..domain import reconstruction as RC
from ..domain.model import Library
from ..store import evidence as EV
from ..store import fsio
from ..store import layout as L
from ..store import schema as S
from ..store import timing_records as TR
from . import performance as PF
from . import schema as A
from . import timing_block as TB
from . import writer as W

DIMENSIONS = ('digests', 'assets', 'songs', 'manifest', 'evidence', 'intent', 'chunks', 'chunk_size', 'asset_bytes', 'payload_bytes',
              'gains', 'required_capabilities', 'reserved_bytes', 'creative_bytes')
SONGS_PER_PLAN = 64                    # THE operational song limit of one export plan and of an indivisible Performance (the format's own maximum is SONGS_PER_ARCHIVE)
SONGS_PER_ARCHIVE = min(A.MAX_SONGS, EV.MAX_SONGS)
CHUNK_SIZE = A.CHUNK_SIZE              # THE chunk size (ADR 0043 D2): admission, planning and the writer share this one contract
LIMITS = {'digests': min(A.MAX_ASSETS, EV.MAX_CLOSURE), 'assets': A.MAX_ASSETS, 'songs': SONGS_PER_ARCHIVE,
          'manifest': A.MAX_MANIFEST, 'evidence': EV.MAX_DOC_BYTES, 'intent': L.MAX_INTENT_BYTES, 'chunks': A.MAX_CHUNKS,
          'chunk_size': A.CHUNK_MAX, 'asset_bytes': A.MAX_ASSET_BYTES, 'payload_bytes': A.MAX_TOTAL_BYTES, 'gains': A.MAX_GAINS,
          'required_capabilities': A.MAX_REQUIRED_CAPABILITIES, 'reserved_bytes': A.MAX_JSON_EXTRA,
          'creative_bytes': A.MAX_JSON_EXTRA}
_ID = 'f' * 36
_SHA = 'f' * 64
MAX_COUNTER = (1 << 53) - 1             # the largest integer every JSON reader keeps exactly: bounds every store counter in a document


class NotEvaluable(Exception):
    """The scope cannot be measured (fail closed; never read as viable)."""


@dataclass(frozen=True)
class Measure:
    digests: int
    assets: int
    songs: int
    manifest: int
    evidence: int
    intent: int
    chunks: int
    chunk_size: int
    asset_bytes: int
    payload_bytes: int
    gains: int
    required_capabilities: int
    reserved_bytes: int
    creative_bytes: int
    timing_references: int = 0          # logical timing document references (information; bounded through the manifest)
    timing_records: int = 0
    timing_digests: int = 0
    audio_digests: int = 0

    def get(self, dim: str) -> int:
        return getattr(self, dim)

    def violations(self, songs_limit: int = SONGS_PER_ARCHIVE) -> tuple:
        lim = dict(LIMITS, songs=songs_limit)
        return tuple(d for d in DIMENSIONS if self.get(d) > lim[d])

    def excesses(self, songs_limit: int = SONGS_PER_ARCHIVE) -> tuple:
        """Every violated dimension WITH its measurement: ({'dimension', 'measured', 'limit', 'excess'}, ...). The same evaluation as
        `violations` (nothing is recomputed elsewhere); all simultaneous violations are preserved."""
        lim = dict(LIMITS, songs=songs_limit)
        return tuple({'dimension': d, 'measured': self.get(d), 'limit': lim[d], 'excess': self.get(d) - lim[d]}
                     for d in DIMENSIONS if self.get(d) > lim[d])

    def as_dict(self) -> dict:
        out = {d: self.get(d) for d in DIMENSIONS}
        out.update(timing_references=self.timing_references, timing_records=self.timing_records,
                   timing_digests=self.timing_digests, audio_digests=self.audio_digests,
                   physical_deduplication=max(0, self.timing_references + self.assets - self.digests))
        return out


def _json_len(v) -> int:
    return len(fsio.dumps(v))


def _extra(v) -> int:
    """The size the validator charges against its budget for opaque reserved or creative JSON (`small_json`'s own accounting)."""
    try:
        return CAP.small_json(dict(v or {}), 1 << 62)
    except (ValueError, RecursionError) as e:
        raise NotEvaluable('opaque capability metadata is not valid bounded JSON') from e


def _chunks(size: int, chunk_size: int) -> int:
    return max(1, -(-size // chunk_size)) if size else 0


def _digits(n: int) -> int:
    return len(str(n))


def _index_digits(n: int) -> int:
    """The total decimal width of the chunk indexes 0..n-1, by width ranges (O(width), never O(n))."""
    total, low, width = 0, 0, 1
    while low < n:
        high = min(n - 1, 10 ** width - 1)
        total += (high - low + 1) * width
        low, width = high + 1, width + 1
    return total


# The canonical chunk record is `{"index":K,"sha256":"<64 hex>","size":S}` (sorted keys, compact separators, ASCII); its fixed part is read
# from the real serialiser, and only the decimal widths of K and S vary.
_REC_FIXED = len(fsio.dumps({'index': 0, 'sha256': _SHA, 'size': 0})) - 2


def chunk_list_bytes(size: int, chunk_size: int) -> int:
    """The EXACT serialised size of one asset's `chunks` list contents (without the brackets): `n` records, `n - 1` commas, indexes
    0..n-1 of their real decimal widths, `n - 1` full chunks of `chunk_size` and one final short chunk of the remainder (the writer
    cuts exactly so). Arithmetic: no list is materialised, so an impossible chunk count costs the same as one chunk."""
    n = _chunks(size, chunk_size)
    if n == 0:
        return 0
    last = size - (n - 1) * chunk_size
    return n * _REC_FIXED + _index_digits(n) + (n - 1) * _digits(chunk_size) + _digits(last) + (n - 1)


def _wide(n: int) -> str:
    """The worst case of an `n`-character printable text in the canonical ASCII serialisation: a supplementary character is written as
    a surrogate pair of two `\\uXXXX` escapes (12 bytes); no printable character costs more per character, and a BMP character costs 6."""
    return '\U0001F600' * n


def measure_source(src: W.ExportSource, timing_songs: dict | None = None, pins=(), *, chunk_size: int = CHUNK_SIZE,
                   store_id: str = _ID) -> Measure:
    """The EXACT measurement of one export source (see the module doc). `timing_songs` ({song_id: TimingSong}) is the format 2 `timing`
    block the archive would carry; None is the format 1 archive. The caller decides that from the selection (`measure`), never from
    the store's catalog format. Its documents must already be in `src` (the song dependency lists and `sizes`)."""
    if type(chunk_size) is not int or not 1 <= chunk_size <= A.CHUNK_MAX:
        raise NotEvaluable('the chunk size is outside the supported contract')
    try:
        closure = src.closure()
        if any(d not in src.sizes for d in closure):
            raise NotEvaluable('a retained size is unknown')
        sizes = {d: src.sizes[d] for d in closure}
        chunks = sum(_chunks(n, chunk_size) for n in sizes.values())
        payload, biggest = sum(sizes.values()), max(sizes.values(), default=0)
        assets_n, gains_n = len(src.library.assets), len(src.gains or {})
        required = list(src.required or A.required_capabilities(src.library))
        native = W.format_of(src) in A.TIMING_FORMATS       # T5: the export itself carries timing; the REAL writer document is measured
        if native and not timing_songs:
            timing_songs = {sid: ts for sid, ts in src.timing.songs.items() if ts is not None and not ts.empty}
        if timing_songs and TB.CAPABILITY not in required:
            required = sorted(set(required) | {TB.CAPABILITY})
        # the manifest: the real document with EMPTY chunk lists, plus the exact arithmetic of every chunk list
        doc = W.manifest_document(src, {d: {'size': sizes[d], 'chunks': []} for d in closure}, _ID, '2000-01-01T00:00:00Z', 'unreliable')
        doc['writer']['version'] = _wide(32)
        doc['capabilities']['required'] = required
        if timing_songs and not native:      # a source that does not itself carry timing is measured as the format 2 archive it would become
            doc['format'] = 2
            doc['timing'] = TB.block(timing_songs, pins)
            doc['coverage'] = None if src.profile == 'performance' else TB.coverage_block(())
            # the prospective format 2 capability section carries the SAME provenance field as a published build (`stated`, ADR 0043 T3 F02;
            # the T5 writer must emit it). EXACT when the source knows it; otherwise `required`, which is a proven upper bound because the
            # invariant `stated ⊆ required` holds for every admissible build and the serialised size of a sorted list of names is monotone in
            # the set (a subset is never longer): the measurement never under-estimates.
            doc['capabilities']['stated'] = sorted(src.stated if src.stated is not None else required)
        elif native:
            doc['capabilities']['stated'] = sorted(src.stated if src.stated is not None else required)
        manifest = _json_len(doc) + sum(chunk_list_bytes(n, chunk_size) for n in sizes.values())
        songs = list(src.songs)
        label, name = _wide(64), _wide(128)
        receipt = EV.Receipt(_ID, MAX_COUNTER, 'verified', src.profile, src.scope, src.setlist_id,
                             tuple((x.song_id, x.revision_index, x.revision_id) for x in songs), tuple(closure), _ID, _ID, label,
                             {'name': name, 'format': 2, 'manifest_sha256': _SHA, 'manifest_bytes': A.MAX_MANIFEST}, A.MAX_TOTAL_BYTES,
                             '2000-01-01T00:00:00Z', 'unreliable', _wide(64), name,
                             tuple((x.song_id, _SHA, _SHA) for x in songs), _SHA)
        evidence = len(EV.encode_receipt(receipt, store_id))
        intent = len(S.encode_intent(S.Intent(_ID, 'export', MAX_COUNTER, MAX_COUNTER, tuple(closure), None), store_id))
    except NotEvaluable:
        raise
    except Exception as e:
        raise NotEvaluable(f'the scope cannot be measured: {e.__class__.__name__}') from e
    tdig = set().union(*TB.documents(timing_songs).values()) if timing_songs else set()
    return Measure(len(closure), assets_n, len(songs), manifest, evidence, intent, chunks, chunk_size, biggest, payload, gains_n,
                   len(required), _extra(src.reserved), _extra(src.creative),
                   TB.references(timing_songs) if timing_songs else 0, TB.records(timing_songs) if timing_songs else 0, len(tdig),
                   len(set(closure) - tdig))


def measure(library: Library, song_ids, sizes, timing: TR.TimingCatalog | None, *, chunk_size: int = CHUNK_SIZE,
            store_id: str = _ID, required=(), reserved=None, per_song=None) -> Measure:
    """The `full`-profile export of `song_ids` (every revision and the draft, plus every retained timing document of those songs as
    an ordinary asset and the canonical `timing` block). `required` and `reserved` are the capability provenance the songs inherit
    (the caller reads them from the store; a Full archive does not always have empty capabilities)."""
    try:
        songs = [library.song(i) for i in dict.fromkeys(song_ids)]
        need = {l.asset_id for s in songs for r in s.revisions for c in r.cues for l in c.layers}
        need |= {l.asset_id for s in songs if s.draft for c in s.draft.cues for l in c.layers}
        sub = Library(tuple(a for a in library.assets if a.asset_id in need), tuple(songs), ())
        held = {s.song_id: timing.song(s.song_id) for s in songs if timing is not None and not timing.song(s.song_id).empty}
        out = []
        for s in songs:
            audio = set(A.song_closure(sub, s.song_id, 'full'))
            tds = held[s.song_id].digests() if s.song_id in held else set()
            out.append(A.SongOut(s.song_id, s.label or s.song_id, s.revisions[-1].revision_id, len(s.revisions),
                                 tuple(sorted(audio | tds))))
        caps = tuple(sorted(set(A.required_capabilities(sub)) | set(required)))
        stated = tuple(sorted(set(required)))                  # a song archive has no pins: what it states is exactly the inherited provenance
        timing_t = None
        prov = {sid: (tuple(n), dict(r)) for sid, (n, r) in (per_song or {}).items() if sid in {s.song_id for s in songs} and (n or r)}
        if held or prov:
            # the coverage scope is bounded by the song's approved revisions (a scope has at most one pin per logical revision); measuring ALL of
            # them is a proven upper bound of whatever the retained builds actually pin, so the measurement never under-estimates
            scope = tuple(RC.Pin(sid, r.revision_id, r.revision_digest, r.profile_digest) for sid, ts in sorted(held.items()) for r in ts.revisions)
            timing_t = RC.ExportTiming(held, (), stated, scope, prov)
        src = W.ExportSource('full', 'songs', None, sub, tuple(out), dict(sizes), None, {}, {}, dict(reserved or {}), caps, '1', None,
                             stated, timing_t)
    except NotEvaluable:
        raise
    except Exception as e:
        raise NotEvaluable(f'the scope cannot be measured: {e.__class__.__name__}') from e
    return measure_source(src, held or None, (), chunk_size=chunk_size, store_id=store_id)


def measure_performance(library: Library, pb, sizes, timing: TR.TimingCatalog | None, *, chunk_size: int = CHUNK_SIZE,
                        store_id: str = _ID) -> Measure:
    """The `performance`-profile export of ONE immutable published build (V4T T3; ADR 0043 11.2, decision D5): built by the SAME
    construction the backup service writes from (`archive.performance`), from the build itself and nothing else. `pb` may be a build that
    does not exist yet (the PROJECTED build): its pinned song revisions, selected asset records, pinned gains and policy, capability
    requirements and reserved metadata, and, for a timing pin, exactly the pinned approved revisions (their two documents as assets and the
    canonical `timing` block with the pins). Observations, candidates, working associations and unpinned revisions are never part of it, and
    the latest editable song revisions are never consulted. `sizes` must hold every digest of the closure: an unknown size is NotEvaluable."""
    try:
        held, pins = {}, []
        for p in pb.pins:
            rec = timing.song(p.song_id).revision(p.revision_id) if timing is not None else None
            if rec is None or (rec.revision_digest, rec.profile_digest) != (p.revision_digest, p.profile_digest):
                raise NotEvaluable('a pinned revision is not retained as pinned')
            held[p.song_id] = TR.TimingSong(revisions=(rec,))
            pins.append((p.song_id, p.revision_id, p.revision_digest))
        src = PF.source_from_build(library, pb, 'performance', sizes=dict(sizes), timing=held or None)
    except NotEvaluable:
        raise
    except Exception as e:
        raise NotEvaluable(f'the scope cannot be measured: {e.__class__.__name__}') from e
    return measure_source(src, held or None, pins, chunk_size=chunk_size, store_id=store_id)


@dataclass(frozen=True)
class Verdict:
    ok: bool
    reasons: tuple           # (dimension, why) where why is NEWLY_UNRECOVERABLE | WORSENED
    before: tuple            # dimensions violated before
    after: tuple             # dimensions violated after

    def as_dict(self) -> dict:
        return {'ok': self.ok, 'reasons': [list(r) for r in self.reasons], 'before': list(self.before), 'after': list(self.after)}


def judge(before: Measure | None, after: Measure, *, songs_limit: int = SONGS_PER_ARCHIVE) -> Verdict:
    """ADR 0043 11.2, per dimension and independently. `before` is None for a scope that did not exist (newly created): it must be
    recoverable. A recoverable scope stays recoverable; an already-violating dimension may not grow (an equal or improving
    operation is allowed); a dimension that was not violating may not start to."""
    lim = dict(LIMITS, songs=songs_limit)
    v_after = after.violations(songs_limit)
    if before is None:
        return Verdict(not v_after, tuple((d, 'NEWLY_UNRECOVERABLE') for d in v_after), (), v_after)
    v_before = before.violations(songs_limit)
    reasons = []
    for d in DIMENSIONS:
        if d in v_before:
            if after.get(d) > before.get(d):
                reasons.append((d, 'WORSENED'))
        elif after.get(d) > lim[d]:
            reasons.append((d, 'NEWLY_UNRECOVERABLE'))
    return Verdict(not reasons, tuple(reasons), v_before, v_after)
