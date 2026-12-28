"""V4T T0 remediation (F01): the backup viability predicate, the admission invariant and closure-aware grouping, as a PURE prototype.

Nothing here is production code and nothing here changes a production module. It models what T2 to T5 must implement and gives the
boundary workloads the review asked for. Every limit is READ FROM THE MERGED CODE (`cue.archive.schema`, `cue.store.evidence`,
`cue.backup.service`); the manifest size model is a least-squares fit to the REAL writer's manifests (see `MANIFEST_MODEL`, checked
against real archives in the tests). Status words: the closure arithmetic is exact; the manifest and receipt sizes are a MODEL
validated against the real writer at reduced scale; the destination allocation figures are a MODEL (no physical USB media measured).

Vocabulary (kept distinct everywhere): a LOGICAL reference is one record naming a document; a UNIQUE digest is one physical object;
SERIALISED bytes are the size of a document; ALLOCATED bytes are what the destination filesystem reserves for it.
"""
from dataclasses import dataclass, field

from cue.archive import schema as ASCH
from cue.backup import service as BS
from cue.store import evidence as EV

# -- the limits, from the code -------------------------------------------------------------------------------------------------------------
MAX_DIGESTS = min(ASCH.MAX_ASSETS, EV.MAX_CLOSURE)            # archive assets and receipt closure are both 8192
MAX_SONGS = min(ASCH.MAX_SONGS, BS.MAX_SONGS_PER_EXPORT)      # 64 per export plan
MAX_MANIFEST = ASCH.MAX_MANIFEST                              # 16 MiB
MAX_CHUNKS = ASCH.MAX_CHUNKS
MAX_RECEIPT = EV.MAX_DOC_BYTES                                # 2 MiB
INTENT_READ_CAP = 1 << 20                                     # Store._read_intents

# Manifest bytes ~ BASE + UNIQUE*U + EXTRA_CHUNK*(K-U) + REF*R + CUE*C + SONG*S, a least-squares fit to 17 REAL archives written by the
# real writer (U unique digests, K chunks, R the SUM over songs of the song's closure, C cues, S songs); worst residual 0.2 %.
# The per-song `assets` list repeats a shared digest once per song, so a shared digest is cheap in the object store and NOT cheap in the manifest.
MANIFEST_MODEL = {'base': 449.46, 'unique': 400.82, 'extra_chunk': 105.07, 'ref': 66.57, 'cue': 145.21, 'song': 178.63}
RECEIPT_PER_DIGEST, RECEIPT_PER_SONG = 68, 400                # measured by t0_limits.receipt_cost (559,865 B at 8192 digests, 64 songs)
FORMAT2_TIMING_REF = 67        # ASSUMPTION for the T5 `timing` block: one digest string per song reference, like `songs[].assets`


@dataclass(frozen=True)
class SongScope:
    """One song's dependency closure, as unique digest names. `audio` is what V4.3 already counts; `timing` is what T4/T5 add."""
    song_id: str
    audio: frozenset
    timing: frozenset = frozenset()
    cues: int = 8

    @property
    def closure(self) -> frozenset:
        return self.audio | self.timing


def digests(prefix: str, n: int, start: int = 0) -> frozenset:
    return frozenset(f'{prefix}{i}' for i in range(start, start + n))


def manifest_bytes(unique: int, refs: int, cues: int, songs: int, chunks: int | None = None) -> int:
    m = MANIFEST_MODEL
    k = unique if chunks is None else chunks
    return int(m['base'] + m['unique'] * unique + m['extra_chunk'] * (k - unique) + m['ref'] * refs + m['cue'] * cues + m['song'] * songs)


def report(scopes) -> dict:
    """Every archive-format predicate for one archive holding `scopes`. Digest count alone is NOT the viability predicate."""
    scopes = list(scopes)
    union = frozenset().union(*(s.closure for s in scopes)) if scopes else frozenset()
    refs = sum(len(s.closure) for s in scopes)
    cues = sum(s.cues for s in scopes)
    u = len(union)
    timing_refs_extra = FORMAT2_TIMING_REF * sum(len(s.timing) for s in scopes)    # format 2 `timing` block (modelled)
    mb = manifest_bytes(u, refs, cues, len(scopes)) + timing_refs_extra
    rb = RECEIPT_PER_DIGEST * u + RECEIPT_PER_SONG * len(scopes)
    checks = {
        'digests': (u, MAX_DIGESTS), 'songs': (len(scopes), MAX_SONGS), 'manifest_bytes': (mb, MAX_MANIFEST),
        'receipt_bytes': (rb, MAX_RECEIPT), 'intent_bytes': (RECEIPT_PER_DIGEST * u + 2000, INTENT_READ_CAP), 'chunks': (u, MAX_CHUNKS)}
    violated = sorted(k for k, (v, lim) in checks.items() if v > lim)
    return {'unique_digests': u, 'references': refs, 'songs': len(scopes), 'manifest_bytes': mb, 'receipt_bytes': rb,
            'checks': checks, 'viable': not violated, 'violated': violated}


def viable(scopes) -> bool:
    return report(scopes)['viable']


# -- closure-aware grouping (F01 section 3.4) ----------------------------------------------------------------------------------------------
def plan_groups(scopes) -> dict:
    """Deterministic first-fit in the operator's selection order over the ACTUAL closures. Never silently omits a song: a song that does
    not fit alone is reported `oversized` and the result is `complete: False`. Optimal packing is not attempted."""
    groups, current, oversized = [], [], []
    for s in scopes:
        if not viable([s]):
            oversized.append(s.song_id)
            continue
        if viable(current + [s]):
            current.append(s)
        else:
            groups.append(current)
            current = [s]
    if current:
        groups.append(current)
    return {'groups': [[x.song_id for x in g] for g in groups], 'oversized': oversized, 'complete': not oversized,
            'group_count': len(groups), 'archives_are_each_complete_for_their_songs': True, 'is_a_published_performance': False}


def average_grouping(scopes) -> dict:
    """The REJECTED strategy (group size from the average closure): shown only to demonstrate that it can produce an invalid archive."""
    avg = sum(len(s.closure) for s in scopes) / max(1, len(scopes))
    size = max(1, int(MAX_DIGESTS // avg))
    groups = [scopes[i:i + size] for i in range(0, len(scopes), size)]
    return {'group_size': size, 'invalid_groups': [i for i, g in enumerate(groups) if not viable(g)], 'groups': len(groups)}


# -- the admission invariant (F01 section 3.2) ---------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class State:
    """The retained content as far as dependency closures are concerned. `songs` maps id -> SongScope (Full closure: every retained
    document); `builds` maps build id -> {song_id: (pinned timing docs of that song's pinned revision, audio digests of the pinned
    revision)}: the Performance closure of a build is exactly those, never the working history."""
    songs: dict = field(default_factory=dict)
    builds: dict = field(default_factory=dict)


def build_scopes(state: State, build_id: str) -> list:
    return [SongScope(sid, audio, timing, 8) for sid, (audio, timing) in state.builds[build_id].items()]


def scope_closures(state: State) -> dict:
    """Every scope the supported mechanisms must be able to back up completely: a song's Full backup and a published build's Performance backup."""
    out = {('song', sid): [s] for sid, s in state.songs.items()}
    out.update({('build', bid): build_scopes(state, bid) for bid in state.builds})
    return out


def _size(scopes) -> int:
    return report(scopes)['unique_digests']


def admit(before: State, after: State, *, timing_enabled: bool = True) -> dict:
    """The invariant. Evaluate the PROJECTED state against its ACTUAL unique closures (never maxima, averages or counts of songs):

    * a scope that was recoverable before must be recoverable after; a newly created scope (a new build) must be recoverable;
    * a scope that is ALREADY unrecoverable (pre-existing oversized legacy content) may not be made worse by a timing-enabled operation
      (an operation that shrinks it, or does not touch it, is allowed: remediation is never blocked);
    * a legacy operation (`timing_enabled=False`) on content that carries no timing dependency is never refused by this invariant: format 1
      behaviour is unchanged.
    A refusal returns the BEFORE state untouched: nothing is committed, built or removed."""
    if not timing_enabled:
        return {'admitted': True, 'state': after, 'reasons': []}
    b, a = scope_closures(before), scope_closures(after)
    reasons = []
    for key, scopes in a.items():
        ok_after = viable(scopes)
        if key not in b:
            if not ok_after:
                reasons.append((key, 'new scope is not recoverable', report(scopes)['violated']))
            continue
        ok_before = viable(b[key])
        if ok_before and not ok_after:
            reasons.append((key, 'would make a recoverable scope unrecoverable', report(scopes)['violated']))
        elif not ok_before and _size(scopes) > _size(b[key]):
            reasons.append((key, 'would enlarge an already oversized scope', report(scopes)['violated']))
    return {'admitted': not reasons, 'state': after if not reasons else before, 'reasons': reasons}


# -- destination allocation (F01/D3): refusal, never optimism ------------------------------------------------------------------------------
DEFAULT_GRANULARITY = 128 << 10          # ASSUMED conservative figure for unknown FAT32/exFAT media; NOT measured on any medium (A42, A46)
EXISTING_PER_CHUNK_OVERHEAD = 4224       # cue.backup / archive writer preflight today (a 4 KiB allocation unit plus directory slack)


def allocated(size: int, granularity: int) -> int:
    return max(1, -(-size // granularity)) * granularity


def destination_requirement(file_sizes, granularity: int | None = None, *, manifest: int = 0, slack_fraction: float = 0.02) -> dict:
    """What a destination must hold: each file rounded up to the allocation unit (the documented conservative default when the
    granularity is unknown), plus the manifest, plus a slack fraction. Insufficient free space is a safe refusal; an archive without its
    COMPLETE marker never counts as coverage (V4.3 rule, unchanged)."""
    g = granularity or DEFAULT_GRANULARITY
    total = sum(allocated(s, g) for s in file_sizes) + allocated(manifest, g) + allocated(64, g)
    return {'granularity': g, 'assumed': granularity is None, 'files': len(file_sizes), 'allocated_bytes': int(total * (1 + slack_fraction)),
            'serialised_bytes': sum(file_sizes) + manifest}


# -- the boundary workloads of the review ---------------------------------------------------------------------------------------------------
def boundary_workloads() -> list:
    """A to F. Each row: the construction, the exact closure, the verdict from `report`, and what the real code does (stated, not computed)."""
    rows = []

    def add(case, scopes, note, expect_viable):
        r = report(scopes)
        rows.append({'case': case, 'unique_digests': r['unique_digests'], 'references': r['references'], 'songs': r['songs'],
                     'manifest_bytes_model': r['manifest_bytes'], 'viable': r['viable'], 'violated': r['violated'], 'expected_viable': expect_viable,
                     'note': note})
    # A. one song, Full: 8,160 audio + 47 timing (12 + 3 + 16 profiles + 16 revisions)
    add('A single-song Full: 8,160 audio + 47 timing', [SongScope('s', digests('a', 8160), digests('t', 47))],
        'closure 8,207 > 8,192: a single song is NOT unconditionally exportable', False)
    # B. the published Performance: 64 songs x (127 audio + 2 pinned timing documents)
    add('B published Performance: 64 x (127 audio + 2 timing)', [SongScope(f's{i}', digests(f'a{i}-', 127), digests(f't{i}-', 2)) for i in range(64)],
        'closure 8,256 > 8,192: not exportable as ONE complete published performance', False)
    add('B2 published Performance: 64 x (126 audio + 2 timing)', [SongScope(f's{i}', digests(f'a{i}-', 126), digests(f't{i}-', 2)) for i in range(64)],
        'closure 8,192: exactly at the limit', True)
    # C. exact boundary
    add('C1 closure exactly 8,192 (one song)', [SongScope('s', digests('a', 8192 - 47), digests('t', 47))], 'accepted by the real writer (measured)', True)
    add('C2 closure 8,193 (one song)', [SongScope('s', digests('a', 8193 - 47), digests('t', 47))], 'refused by the real writer ARCHIVE_LIMIT_EXCEEDED (measured)', False)
    # D. uneven songs, shared audio, shared timing
    small = [SongScope(f'small{i}', digests('x', 40, i * 5), digests('t', 6, i)) for i in range(40)]      # overlapping audio and timing
    big = [SongScope(f'big{i}', digests(f'b{i}-', 3500), digests(f'bt{i}-', 40)) for i in range(2)]
    add('D1 uneven mix: 40 small (shared) + 2 big', small + big, 'viable only if the unique union fits', viable(small + big))
    add('D2 one individually oversized song among small ones', small[:10] + [SongScope('huge', digests('h', 8300), digests('ht', 30))],
        'that song fits no archive alone; the others are unaffected', False)
    # E. legacy content close to or beyond the limits, then timing introduced
    legacy_close = SongScope('legacy', digests('a', 8170))
    add('E1 legacy song, no timing, 8,170 audio', [legacy_close], 'exportable today (format 1) and must stay so', True)
    add('E2 the same song after a timing approval adds 2 documents', [SongScope('legacy', digests('a', 8170), digests('t', 2))],
        'closure 8,172: admitted (20 more documents would still fit)', True)
    add('E3 the same song after 30 timing documents', [SongScope('legacy', digests('a', 8170), digests('t', 30))],
        'would exceed: this operation is REFUSED before commit', False)
    legacy_over = SongScope('legacy-over', digests('a', 8300))
    add('E4 legacy song already beyond the limit (8,300 audio)', [legacy_over], 'already unexportable today; preserved and inspectable, never altered', False)
    # F. predicates other than the digest count
    shared = digests('s', 8000)
    many = [SongScope(f'p{i}', shared | digests(f'u{i}-', 2), cues=8) for i in range(64)]
    r = report(many)
    add('F1 64 songs all sharing the SAME 8,000 digests', many, 'unique digests 8,128 fit, but the manifest repeats every shared digest per song', False)
    add('F2 1,100 songs, 1 digest each', [SongScope(f'q{i}', digests(f'q{i}-', 1), cues=1) for i in range(1100)], 'songs > archive and plan limits', False)
    add('F3 receipt/intent: 8,192 digests', [SongScope('s', digests('a', 8192))], 'receipt 559 KB (27 % of 2 MiB), intent 549 KB (52 % of the 1 MiB read cap): not binding', True)
    rows[-1]['manifest_note'] = f"manifest {rows[-1]['manifest_bytes_model']:,} B"
    rows[-4]['manifest_shared_8000_bytes'] = r['manifest_bytes']
    return rows


def recommended_bounds_closure(audio_per_song: int, songs: int = 64) -> dict:
    """The Performance and per-song Full closures at the CONFIRMED bounds (12 + 3 + 16 profiles + 16 revisions = 47 documents per
    song; a published build pins two). Used by the tables; no deduplication assumed."""
    full = SongScope('s', digests('a', audio_per_song), digests('t', 12 + 3 + 16 + 16))
    perf = [SongScope(f's{i}', digests(f'a{i}-', audio_per_song), digests(f't{i}-', 2)) for i in range(songs)]
    return {'audio_per_song': audio_per_song, 'full_song_closure': len(full.closure), 'full_song_viable': viable([full]),
            'performance_closure': report(perf)['unique_digests'], 'performance_viable': viable(perf),
            'max_audio_per_song_full': MAX_DIGESTS - 47, 'max_audio_per_song_performance_64': MAX_DIGESTS // songs - 2}


# -- the REAL writer, for validating the model at reduced scale ----------------------------------------------------------------------------
def real_archive(songs: int, cues: int, pool: int, *, reuse: int = 1, size: int = 3000) -> dict:
    """Export a synthetic library through the REAL writer. Song s cue c uses pool asset (s*cues + c//reuse) % pool, so songs SHARE
    digests when `pool` is small. Returns the real manifest size, the real closure and the real refusal code, if any."""
    import hashlib
    import json
    import os
    import shutil
    import tempfile
    from cue.archive import writer as W
    from cue.domain.model import Asset, ContentDigest, Cue, Extent, Layer, Library, Song, SongRevision, Termination
    from cue.store import layout as L
    from tests.archiverig import make_source
    from tests.prototypes.t0_limits import _Target, digest_of
    data, assets, ss = {}, [], []
    for p in range(pool):
        b = (hashlib.sha256(b'p%d' % p).digest() * (size // 32 + 1))[:size]
        d = digest_of(b)
        data[d] = b
        assets.append(Asset(f'a{p:05d}', f'x{p}.wav', ContentDigest('sha256', d)))
    for s in range(songs):
        cs = tuple(Cue(f's{s:04d}-c{c:02d}', 'C', Termination.LEGACY,
                       (Layer(f's{s:04d}-c{c:02d}-l', f'a{(s * cues + c // reuse) % pool:05d}', 'A', Extent.FINITE),)) for c in range(cues))
        ss.append(Song(f's{s:04d}', f'Song {s}', (SongRevision('r1', cs),)))
    src = make_source(Library(tuple(assets), tuple(ss), ()), data, profile='full', scope='songs')
    scopes = [SongScope(so.song_id, frozenset(so.assets), cues=cues) for so in src.songs]
    tmp = tempfile.mkdtemp(prefix='cue-t0-viab-')
    try:
        try:
            res = W.export(src, _Target(tmp), 'CUE_2026-12-28_v001_aaaaaa', export_id=L.new_id(), created='2026-12-28T00:00:00Z',
                           clock='reliable', chunk_size=1 << 20)
        except ASCH.ArchiveError as e:
            return {'refused': e.code, 'model': report(scopes), 'scopes': scopes}
        real = os.path.getsize(os.path.join(tmp, res.name, 'manifest.json'))
        return {'refused': None, 'manifest_bytes': real, 'unique': res.assets, 'chunks': res.chunks, 'model': report(scopes), 'scopes': scopes}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
