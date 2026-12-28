"""The ONE backup-viability evaluator (ADR 0043 section 11; V4T T2).

A retained scope is BACKUP-VIABLE when every dimension of its would-be backup is within its confirmed bound. The bounds interact
(timing documents are ordinary assets, D3) and are evaluated INDEPENDENTLY: a scope can pass one and fail another, and a pass on one
says nothing about the others. T2 uses this to decide, BEFORE any timing change commits, whether the projected retained state would
leave a scope that was backup-viable unrecoverable, would leave a newly created scope unrecoverable, or would make an already
oversized scope worse. Later stages (T3 pins, T5 export planning, archive verification and restore) reuse this module; none may copy it.

The measure is EXACT for what format 1 can say today and CONSERVATIVE where the archive format 2 representation of timing is not yet
decided (it is not implemented in T2): the manifest is the REAL `manifest_document` over the real library subset, with a maximal-width
chunk list for every asset (audio and timing documents alike) at the given chunk size, plus the canonical encoding of the song's
timing records as a block the future format may carry. The evidence document and the export intent are the real encoders over maximal
width fields. A reading that cannot be established (an unknown size, an unreadable library) is a FAILURE to evaluate, and the
caller fails closed. Pure: no I/O, no state."""
from dataclasses import dataclass, replace

from ..domain import timing as T
from ..domain.model import Library
from ..store import evidence as EV
from ..store import fsio
from ..store import schema as S
from ..store import timing_records as TR
from . import schema as A
from . import writer as W

DIMENSIONS = ('digests', 'assets', 'songs', 'manifest', 'evidence', 'intent', 'chunks')
SONGS_PER_PLAN = 64                    # one export plan (the backup service's selection bound)
SONGS_PER_ARCHIVE = A.MAX_SONGS
INTENT_READ_CAP = 1 << 20              # the store reads a transaction intent with this cap
LIMITS = {'digests': A.MAX_ASSETS, 'assets': A.MAX_ASSETS, 'songs': SONGS_PER_ARCHIVE, 'manifest': A.MAX_MANIFEST,
          'evidence': EV.MAX_DOC_BYTES, 'intent': INTENT_READ_CAP, 'chunks': A.MAX_CHUNKS}
_ID = 'f' * 36
_SHA = 'f' * 64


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

    def get(self, dim: str) -> int:
        return getattr(self, dim)

    def violations(self, songs_limit: int = SONGS_PER_ARCHIVE) -> tuple:
        lim = dict(LIMITS, songs=songs_limit)
        return tuple(d for d in DIMENSIONS if self.get(d) > lim[d])

    def as_dict(self) -> dict:
        return {d: self.get(d) for d in DIMENSIONS}


def measure(library: Library, song_ids, sizes, timing: TR.TimingCatalog | None, *, chunk_size: int = A.CHUNK_MAX,
            store_id: str = _ID) -> Measure:
    """The `full`-profile export of `song_ids` (every revision and the draft, plus every retained timing document as an ordinary
    asset), measured on the real encoders."""
    ids = list(song_ids)
    try:
        songs = [library.song(i) for i in ids]
        need = {l.asset_id for s in songs for r in s.revisions for c in r.cues for l in c.layers}
        need |= {l.asset_id for s in songs if s.draft for c in s.draft.cues for l in c.layers}
        sub = Library(tuple(a for a in library.assets if a.asset_id in need), tuple(songs), ())
        out, logical = [], 0
        for s in songs:
            audio = set(A.song_closure(sub, s.song_id, 'full'))
            tds = timing.song(s.song_id).digests() if timing is not None else set()
            logical += len(audio) + (_references(timing.song(s.song_id)) if timing is not None else 0)
            out.append(A.SongOut(s.song_id, s.label or s.song_id, s.revisions[-1].revision_id, len(s.revisions),
                                 tuple(sorted(audio | tds))))
        closure = sorted({d for so in out for d in so.assets})
        if any(d not in sizes for d in closure):
            raise NotEvaluable('a retained size is unknown')
        assets = {d: {'size': sizes[d], 'chunks': [{'index': k, 'size': min(chunk_size, max(1, sizes[d])), 'sha256': _SHA}
                                                   for k in range(_chunks(sizes[d], chunk_size))]} for d in closure}
        src = W.ExportSource('full', 'songs', None, sub, tuple(out), dict(sizes), None, {}, {}, {}, A.required_capabilities(sub), '1')
        doc = W.manifest_document(src, assets, _ID, '2000-01-01T00:00:00Z', 'reliable')
        manifest = len(fsio.dumps(doc))
        if timing is not None:         # the records the format 2 manifest may carry for these songs (conservative model)
            manifest += len(fsio.dumps(TR.encode(TR.TimingCatalog({i: timing.song(i) for i in ids if not timing.song(i).empty}))))
        receipt = EV.Receipt(_ID, 2 ** 40, 'verified', 'full', 'songs', None, tuple((s.song_id, len(s.revisions), s.revisions[-1].revision_id)
                                                                              for s in songs),
                             tuple(closure), _ID, _ID, 'x' * 200, {'name': 'x' * 200, 'format': A.FORMAT, 'manifest_sha256': _SHA,
                                                                  'manifest_bytes': A.MAX_MANIFEST}, 2 ** 43, '2000-01-01T00:00:00Z',
                             'reliable', 'x' * 64, 'x' * 200, tuple((s.song_id, _SHA, _SHA) for s in songs), _SHA)
        evidence = len(EV.encode_receipt(receipt, store_id))
        intent = len(S.encode_intent(S.Intent(_ID, 'export', 2 ** 40, 2 ** 40, tuple(closure), None), store_id))
    except NotEvaluable:
        raise
    except Exception as e:
        raise NotEvaluable(f'the scope cannot be measured: {e.__class__.__name__}') from e
    return Measure(len(closure), max(len(closure), logical), len(ids), manifest, evidence, intent,
                   sum(_chunks(sizes[d], chunk_size) for d in closure))


def _references(ts) -> int:
    return len(ts.observations) + len(ts.candidates) + 2 * len(ts.revisions)


def _chunks(size: int, chunk_size: int) -> int:
    return max(1, -(-size // chunk_size)) if size else 0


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
