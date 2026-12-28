"""The ONE backup-viability evaluator (ADR 0043 section 11; V4T T2; decisions D1, D2, D5).

A retained scope is BACKUP-VIABLE when every structural dimension of its would-be Full archive is within the bound the archive writer,
the archive validator and the evidence/intent readers enforce. The dimensions are independent: a pass on one says nothing about
another. T2 decides, BEFORE a timing change commits, whether the projected state would leave a viable scope unrecoverable, would
leave a newly created scope unrecoverable, or would worsen an already oversized one (11.2). T3 (publication), T5 (export planning,
grouping, verification, restore) and the backup service's planning reuse this module; none copies it.

Every limit is READ from its authoritative definition (`archive.schema`, `store.evidence`, `store.layout`), never restated.

How each quantity is measured
  EXACT (real serialisers over the real values, maximal-width values only where a later stage chooses them): the manifest is the real
  `manifest_document` serialised with `fsio.dumps` plus the canonical format 2 `timing` block (`archive.timing_block`), the one
  representation T5 will write; the evidence document is the real `EV.encode_receipt` and the intent the real `S.encode_intent`.
  Counts (digests, logical asset identities, songs, chunks, gains, payload bytes) are arithmetic over the actual closure, using the
  real chunk count of every asset at the shared chunk size, including its short last chunk.
  MAXIMAL WIDTH where the value is chosen at write time: export id, timestamp and clock; writer version (32 characters); receipt
  counters; media label and name. Each is the longest the format allows, so the measurement cannot be below any valid export.
  A LOWER BOUND, reported as such (`exact=False`), only for a scope that ALREADY violates the count it depends on (more chunks or
  digests than the format accepts): it is never materialised (the evaluator allocates in proportion to what the format accepts, not
  to the adversarial input), and the violated dimension itself refuses the operation.

Logical asset identities and content digests are different things and are counted separately: `assets` is the number of DISTINCT
library asset identities (what the validator bounds; many identities may share one digest and are never collapsed), `digests` the
number of unique content digests (audio and timing documents together), `timing_references` the logical timing document references,
independent of physical deduplication. Pure: no I/O, no state."""
from dataclasses import dataclass

from ..domain import capabilities as CAP
from ..domain.model import Library
from ..store import evidence as EV
from ..store import fsio
from ..store import layout as L
from ..store import schema as S
from ..store import timing_records as TR
from . import schema as A
from . import timing_block as TB
from . import writer as W

DIMENSIONS = ('digests', 'assets', 'songs', 'manifest', 'evidence', 'intent', 'chunks', 'chunk_size', 'asset_bytes', 'payload_bytes',
              'gains', 'required_capabilities', 'reserved_bytes', 'creative_bytes')
SONGS_PER_PLAN = 64                    # one export plan (the backup service's selection bound)
SONGS_PER_ARCHIVE = min(A.MAX_SONGS, EV.MAX_SONGS)
CHUNK_SIZE = A.CHUNK_SIZE              # THE chunk size (ADR 0043 D2): admission, planning and the writer share this one contract
LIMITS = {'digests': min(A.MAX_ASSETS, EV.MAX_CLOSURE), 'assets': A.MAX_ASSETS, 'songs': SONGS_PER_ARCHIVE,
          'manifest': A.MAX_MANIFEST, 'evidence': EV.MAX_DOC_BYTES, 'intent': L.MAX_INTENT_BYTES, 'chunks': A.MAX_CHUNKS,
          'chunk_size': A.CHUNK_MAX, 'asset_bytes': A.MAX_ASSET_BYTES, 'payload_bytes': A.MAX_TOTAL_BYTES, 'gains': A.MAX_GAINS,
          'required_capabilities': A.MAX_REQUIRED_CAPABILITIES, 'reserved_bytes': A.MAX_JSON_EXTRA,
          'creative_bytes': A.MAX_JSON_EXTRA}
_ID = 'f' * 36
_SHA = 'f' * 64
_VERSION = 'x' * 32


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
    exact: bool = True                  # False: a lower bound, because a count above already violates its limit (see module doc)
    timing_references: int = 0          # logical timing document references (information; bounded through the manifest)
    timing_records: int = 0
    timing_digests: int = 0
    audio_digests: int = 0

    def get(self, dim: str) -> int:
        return getattr(self, dim)

    def violations(self, songs_limit: int = SONGS_PER_ARCHIVE) -> tuple:
        lim = dict(LIMITS, songs=songs_limit)
        return tuple(d for d in DIMENSIONS if self.get(d) > lim[d])

    def as_dict(self) -> dict:
        out = {d: self.get(d) for d in DIMENSIONS}
        out.update(exact=self.exact, timing_references=self.timing_references, timing_records=self.timing_records,
                   timing_digests=self.timing_digests, audio_digests=self.audio_digests,
                   physical_deduplication=max(0, self.timing_references + self.assets - self.digests))
        return out


def _chunks(size: int, chunk_size: int) -> int:
    return max(1, -(-size // chunk_size)) if size else 0


def _json_len(v) -> int:
    return len(fsio.dumps(v))


def _extra(v) -> int:
    """The size the validator charges against its budget for opaque reserved or creative JSON (`small_json`'s own accounting)."""
    try:
        return CAP.small_json(dict(v or {}), 1 << 62)
    except (ValueError, RecursionError) as e:
        raise NotEvaluable('opaque capability metadata is not valid bounded JSON') from e


def measure_source(src: W.ExportSource, timing_songs: dict | None = None, pins=(), *, chunk_size: int = CHUNK_SIZE,
                   store_id: str = _ID) -> Measure:
    """The measurement of one export source. `timing_songs` ({song_id: TimingSong}) is the format 2 `timing` block the archive would
    carry (None: a format 1 archive); its documents must already be in `src` (the song dependency lists and `sizes`)."""
    if type(chunk_size) is not int or not 1 <= chunk_size <= A.CHUNK_MAX:
        raise NotEvaluable('the chunk size is outside the supported contract')
    try:
        closure = src.closure()
        if any(d not in src.sizes for d in closure):
            raise NotEvaluable('a retained size is unknown')
        sizes = {d: src.sizes[d] for d in closure}
        counts = {d: _chunks(sizes[d], chunk_size) for d in closure}
        chunks, payload, biggest = sum(counts.values()), sum(sizes.values()), max(sizes.values(), default=0)
        assets_n, gains_n = len(src.library.assets), len(src.gains or {})
        required = list(src.required or A.required_capabilities(src.library))
        if timing_songs is not None and TB.CAPABILITY not in required:
            required = sorted(set(required) | {TB.CAPABILITY})
        exact = chunks <= A.MAX_CHUNKS and len(closure) <= A.MAX_ASSETS
        # chunk records are materialised only for a scope the format could accept (bounded by MAX_CHUNKS); a larger one is measured
        # with a single representative record per asset and reported as a lower bound (its `chunks` dimension is already violated)
        assets = {d: {'size': sizes[d], 'chunks': [{'index': k, 'size': min(chunk_size, max(1, sizes[d])), 'sha256': _SHA}
                                                   for k in range(counts[d] if exact else min(1, counts[d]))]} for d in closure}
        doc = W.manifest_document(src, assets, _ID, '2000-01-01T00:00:00Z', 'unreliable')
        doc['writer']['version'] = _VERSION
        doc['capabilities']['required'] = required
        if timing_songs is not None:
            doc['format'] = 2
            doc['timing'] = TB.block(timing_songs, pins)
        manifest = _json_len(doc)
        songs = list(src.songs)
        # the evidence and intent encoders refuse a closure or song list above their own bound: a scope above it is measured on the
        # bound (a lower bound; its own dimension is violated)
        cl = list(closure)[:EV.MAX_CLOSURE]
        sg = songs[:EV.MAX_SONGS]
        receipt = EV.Receipt(_ID, 2 ** 40, 'verified', src.profile, src.scope, src.setlist_id,
                             tuple((x.song_id, x.revision_index, x.revision_id) for x in sg), tuple(cl), _ID, _ID, 'x' * 200,
                             {'name': 'x' * 200, 'format': 2, 'manifest_sha256': _SHA, 'manifest_bytes': A.MAX_MANIFEST}, 2 ** 43,
                             '2000-01-01T00:00:00Z', 'unreliable', 'x' * 64, 'x' * 200,
                             tuple((x.song_id, _SHA, _SHA) for x in sg), _SHA)
        evidence = len(EV.encode_receipt(receipt, store_id))
        intent = len(S.encode_intent(S.Intent(_ID, 'export', 2 ** 40, 2 ** 40, tuple(cl), None), store_id))
    except NotEvaluable:
        raise
    except Exception as e:
        raise NotEvaluable(f'the scope cannot be measured: {e.__class__.__name__}') from e
    tdig = set().union(*TB.documents(timing_songs).values()) if timing_songs else set()
    return Measure(len(closure), assets_n, len(songs), manifest, evidence, intent, chunks, chunk_size, biggest, payload, gains_n,
                   len(required), _extra(src.reserved), _extra(src.creative), exact,
                   TB.references(timing_songs) if timing_songs else 0, TB.records(timing_songs) if timing_songs else 0, len(tdig),
                   len(set(closure) - tdig))


def measure(library: Library, song_ids, sizes, timing: TR.TimingCatalog | None, *, chunk_size: int = CHUNK_SIZE,
            store_id: str = _ID, required=(), reserved=None) -> Measure:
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
        src = W.ExportSource('full', 'songs', None, sub, tuple(out), dict(sizes), None, {}, {}, dict(reserved or {}), caps, _VERSION)
    except NotEvaluable:
        raise
    except Exception as e:
        raise NotEvaluable(f'the scope cannot be measured: {e.__class__.__name__}') from e
    return measure_source(src, held if timing is not None else None, (), chunk_size=chunk_size, store_id=store_id)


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
