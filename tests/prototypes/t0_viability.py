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
MANIFEST_MODEL = {'base': 449.46, 'unique': 400.82, 'extra_chunk': 105.07, 'ref': 66.57, 'cue': 145.21, 'song': 178.63, 'record': 155.0}
RECEIPT_PER_DIGEST, RECEIPT_PER_SONG = 68, 400                # measured by t0_limits.receipt_cost (559,865 B at 8192 digests, 64 songs)
FORMAT2_TIMING_REF = 67        # ASSUMPTION for the T5 `timing` block: one digest string per song reference, like `songs[].assets`


@dataclass(frozen=True)
class SongScope:
    """One song's dependency closure, as unique digest names. `audio` is what V4.3 already counts; `timing` is what T4/T5 add."""
    song_id: str
    audio: frozenset
    timing: frozenset = frozenset()
    cues: int = 8
    records: frozenset | None = None      # LOGICAL library asset records (asset ids) the song's cues use; None = one per audio digest (the minimum)

    @property
    def asset_records(self) -> frozenset:
        """Logical asset records. Several records may name one content digest (domain behaviour, confirmed with the real writer), so
        this is NOT derived from the digests unless the caller does not know better; the default is the smallest possible value."""
        return self.records if self.records is not None else frozenset('rec:' + d for d in self.audio)

    @property
    def closure(self) -> frozenset:
        return self.audio | self.timing


def digests(prefix: str, n: int, start: int = 0) -> frozenset:
    return frozenset(f'{prefix}{i}' for i in range(start, start + n))


def manifest_bytes(unique: int, refs: int, cues: int, songs: int, chunks: int | None = None, records: int | None = None,
                   audio_unique: int | None = None) -> int:
    """MODELLED manifest size (never an exact serialised size). `records` is the number of logical library asset records and
    `audio_unique` the audio digests among the `unique` ones; each record beyond one per audio digest costs `record` bytes."""
    m = MANIFEST_MODEL
    k = unique if chunks is None else chunks
    au = unique if audio_unique is None else audio_unique
    extra_records = max(0, (au if records is None else records) - au)
    return int(m['base'] + m['unique'] * unique + m['extra_chunk'] * (k - unique) + m['ref'] * refs + m['cue'] * cues + m['song'] * songs
               + m['record'] * extra_records)


def report(scopes) -> dict:
    """Every archive-format predicate for one archive holding `scopes`. Digest count alone is NOT the viability predicate."""
    scopes = list(scopes)
    union = frozenset().union(*(s.closure for s in scopes)) if scopes else frozenset()
    refs = sum(len(s.closure) for s in scopes)
    recs = frozenset().union(*(s.asset_records for s in scopes)) if scopes else frozenset()
    cues = sum(s.cues for s in scopes)
    u = len(union)
    timing_refs_extra = FORMAT2_TIMING_REF * sum(len(s.timing) for s in scopes)    # format 2 `timing` block (modelled)
    mb = manifest_bytes(u, refs, cues, len(scopes), records=len(recs), audio_unique=len(frozenset().union(*(s.audio for s in scopes)) if scopes else frozenset())) + timing_refs_extra
    rb = RECEIPT_PER_DIGEST * u + RECEIPT_PER_SONG * len(scopes)
    checks = {
        'digests': (u, MAX_DIGESTS), 'asset_records': (len(recs), ASCH.MAX_ASSETS), 'songs': (len(scopes), MAX_SONGS), 'manifest_bytes': (mb, MAX_MANIFEST),
        'receipt_bytes': (rb, MAX_RECEIPT), 'intent_bytes': (RECEIPT_PER_DIGEST * u + 2000, INTENT_READ_CAP), 'chunks': (u, MAX_CHUNKS)}
    violated = sorted(k for k, (v, lim) in checks.items() if v > lim)
    return {'unique_digests': u, 'asset_records': len(recs), 'references': refs, 'songs': len(scopes), 'manifest_bytes': mb, 'receipt_bytes': rb,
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


def excess(scopes) -> dict:
    """The amount by which each BOUNDED dimension exceeds its limit (only violated dimensions appear). Dimensions are never summed or
    weighted: a scope's state is the whole vector."""
    return {k: v - lim for k, (v, lim) in report(scopes)['checks'].items() if v > lim}


def non_worsening(before, after) -> dict:
    """For a scope that is ALREADY unrecoverable: every dimension's excess must be no larger after than before, and no dimension that was
    within its limit may become violated. Unchanged, reduced and fully restored scopes pass; a reduction in one dimension never pays for
    growth of another; growth inside a limit is not a worsened violation."""
    e0, e1 = excess(before), excess(after)
    worse = {k: (e0.get(k, 0), e1[k]) for k in e1 if e1[k] > e0.get(k, 0)}
    return {'ok': not worse, 'worse': worse, 'before': e0, 'after': e1}


def admit(before: State, after: State, *, timing_enabled: bool = True) -> dict:
    """The invariant, evaluated on the PROJECTED state and its actual closures with the COMPLETE viability report of each scope:

    * a scope viable before must be viable after;
    * a newly created scope (a new build) must be viable;
    * a scope ALREADY unrecoverable (pre-existing oversized legacy content) must not be worsened: `non_worsening` over every dimension.
      An operation that leaves it alone, reduces it without worsening any other dimension, or restores viability is allowed, so the
      operator can always remediate; an unrelated oversized scope never blocks an operation on other scopes;
    * an immutable published build is never modified by an operation (only added);
    * a legacy operation (`timing_enabled=False`) is never refused by this invariant: format 1 behaviour is unchanged.
    A refusal returns the BEFORE state (the same object): nothing is committed, built or removed."""
    if not timing_enabled:
        return {'admitted': True, 'state': after, 'reasons': []}
    b, a = scope_closures(before), scope_closures(after)
    reasons = []
    for bid, entry in before.builds.items():
        if bid in after.builds and after.builds[bid] != entry:
            reasons.append((('build', bid), 'an immutable published build would be modified', []))
    for key, scopes in a.items():
        rep = report(scopes)
        if key not in b:
            if not rep['viable']:
                reasons.append((key, 'new scope is not recoverable', rep['violated']))
        elif report(b[key])['viable']:
            if not rep['viable']:
                reasons.append((key, 'would make a recoverable scope unrecoverable', rep['violated']))
        else:
            nw = non_worsening(b[key], scopes)
            if not nw['ok']:
                reasons.append((key, 'would worsen or add to an existing violation', sorted(nw['worse'])))
    return {'admitted': not reasons, 'state': after if not reasons else before, 'reasons': reasons}


# -- constraint-specific operator guidance (F01 round 2) ------------------------------------------------------------------------------------
_PHRASE = {
    'digests': 'too many separate recordings and timing items',
    'asset_records': 'too many separate audio entries (a recording added under several names counts once for every name)',
    'songs': 'too many songs for one backup',
    'manifest_bytes': 'the project structure is too large for one backup (many songs reuse many of the same recordings)',
    'receipt_bytes': 'the backup record would be too large',
    'intent_bytes': 'the backup request would be too large',
    'chunks': 'the audio would be split into too many pieces'}


def refusal(scopes, kind: str, *, free_bytes: int | None = None, required_bytes: int | None = None, name: str = 'this') -> dict | None:
    """Operator-facing guidance for the BINDING constraint(s), in musical and project terms (no digests, manifests or internal ids); the
    technical diagnostics keep the exact constraint, measured value and limit. `kind`: 'full_setlist' (splittable into song groups),
    'song' (one song's complete Full backup), 'performance' (an indivisible approved published performance). Returns None if nothing
    prevents the backup. Never recommends an invalid group, never calls a partial backup complete, never removes anything."""
    scopes = list(scopes)
    if free_bytes is not None and required_bytes is not None and free_bytes < required_bytes:
        return {'kind': 'space', 'binding': ['destination_space'], 'diagnostics': {'required_bytes': required_bytes, 'free_bytes': free_bytes},
                'operator': 'There is not enough free space on this medium for the whole backup. Nothing was written.',
                'safe_next_steps': ['Use a larger medium', 'Back up fewer songs'], 'groups': None, 'complete': False}
    rep = report(scopes)
    if rep['viable']:
        return None
    binding = rep['violated']
    reasons = ' and '.join(_PHRASE[k] for k in binding)
    diag = {k: {'value': rep['checks'][k][0], 'limit': rep['checks'][k][1]} for k in binding}
    out = {'binding': binding, 'diagnostics': diag, 'complete': False, 'groups': None}
    if kind == 'full_setlist':
        plan = plan_groups(scopes)
        if plan['oversized']:
            out.update(kind='oversized_song_in_setlist', groups=plan['groups'], oversized=plan['oversized'],
                       operator=f'Some songs cannot be backed up completely even on their own: {", ".join(plan["oversized"])}. Nothing was written for them. '
                                f'The other songs can be backed up in groups, and each group is a complete backup of its songs only.',
                       safe_next_steps=['Reduce what those songs contain (you choose what to remove)', 'Back up the other songs in groups'])
        else:
            out.update(kind='needs_song_groups', groups=plan['groups'],
                       operator=f'This setlist is larger than one backup can hold ({reasons}). It can be backed up in {plan["group_count"]} groups of songs; '
                                f'each group is a complete backup of its songs and does not replace a backup of the published performance.',
                       safe_next_steps=['Back up each group'])
    elif kind == 'song':
        out.update(kind='oversized_song',
                   operator=f'{name} cannot be backed up completely: {reasons}. Nothing was written and nothing was removed.',
                   safe_next_steps=['Remove working timing data or recordings you no longer need (you choose which), then try again'])
    elif kind == 'performance':
        out.update(kind='indivisible_performance',
                   operator=f'This performance cannot be backed up as one complete approved performance: {reasons}. A performance is never split. '
                            f'Nothing was changed.',
                   safe_next_steps=['Reduce the songs or recordings in it', 'Retire timing revisions it does not pin and you no longer need'])
    else:
        raise ValueError(kind)
    return out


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
    add('F1 64 songs all sharing the SAME 8,000 digests', many, 'unique digests 8,128 fit, but the manifest repeats every shared digest per song', False)
    add('F2 1,100 songs, 1 digest each', [SongScope(f'q{i}', digests(f'q{i}-', 1), cues=1) for i in range(1100)], 'songs > archive and plan limits', False)
    add('F3 receipt/intent: 8,192 digests', [SongScope('s', digests('a', 8192))], 'receipt 559 KB (27 % of 2 MiB), intent 549 KB (52 % of the 1 MiB read cap): not binding', True)
    add('F4 4,000 digests named by 9,000 distinct asset records (digests fit)', [SongScope('s', digests('a', 4000), records=frozenset(f'r{i}' for i in range(9000)))],
        'the existing validator also limits LOGICAL asset records to 8192: refused although the unique digests fit (confirmed with the real writer at a reduced limit)', False)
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
def real_archive(songs: int, cues: int, pool: int, *, reuse: int = 1, size: int = 3000, dup: int = 1, gain_all: bool = False) -> dict:
    """Export a synthetic library through the REAL writer. `pool` distinct audio objects; each is named by `dup` DISTINCT asset records
    (the domain allows several asset identities for one content digest). Song s cue c uses record (s*cues + c//reuse) % (pool*dup), so
    songs SHARE records and digests when the pool is small. Returns the real manifest size, the real counts and the real refusal code."""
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
    data, assets, ss, rec_digest = {}, [], [], {}
    for p in range(pool):
        b = (hashlib.sha256(b'p%d' % p).digest() * (size // 32 + 1))[:size]
        d = digest_of(b)
        data[d] = b
        for k in range(dup):
            aid = f'a{p:05d}-{k}'
            assets.append(Asset(aid, f'x{p}-{k}.wav', ContentDigest('sha256', d)))
            rec_digest[aid] = d
    order = [a.asset_id for a in assets]
    scopes = []
    for s in range(songs):
        used = [order[(s * cues + c // reuse) % len(order)] for c in range(cues)]
        cs = tuple(Cue(f's{s:04d}-c{c:02d}', 'C', Termination.LEGACY, (Layer(f's{s:04d}-c{c:02d}-l', used[c], 'A', Extent.FINITE),))
                   for c in range(cues))
        ss.append(Song(f's{s:04d}', f'Song {s}', (SongRevision('r1', cs),)))
        scopes.append(SongScope(f's{s:04d}', frozenset(rec_digest[u] for u in used), cues=cues, records=frozenset(used)))
    src = make_source(Library(tuple(assets), tuple(ss), ()), data, profile='full', scope='songs')
    tmp = tempfile.mkdtemp(prefix='cue-t0-viab-')
    try:
        try:
            res = W.export(src, _Target(tmp), 'CUE_2026-12-28_v001_aaaaaa', export_id=L.new_id(), created='2026-12-28T00:00:00Z',
                           clock='reliable', chunk_size=1 << 20)
        except ASCH.ArchiveError as e:
            return {'refused': e.code, 'message': str(e), 'model': report(scopes), 'scopes': scopes}
        real = os.path.getsize(os.path.join(tmp, res.name, 'manifest.json'))
        man = json.load(open(os.path.join(tmp, res.name, 'manifest.json')))
        return {'refused': None, 'manifest_bytes': real, 'unique': res.assets, 'chunks': res.chunks,
                'records': len(man['library']['assets']), 'references': sum(len(x['assets']) for x in man['songs']),
                'cues': songs * cues, 'songs': songs, 'model': report(scopes), 'scopes': scopes}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
