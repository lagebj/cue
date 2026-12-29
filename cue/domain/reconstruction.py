"""The ONE canonical interpretation of timing state for structural fingerprints and export reconstruction identity (V4T T4; ADR 0043
section 8). Pure: no I/O, no clock, no filesystem, no hashing of documents, no store access. T4 establishes the identity MACHINERY; the
format 2 archive writer, reader and restore that will feed `ExportTiming` from a verified manifest are T5.

Why one module. The intended export source, the verified manifest of an archive and the song as the store holds it NOW are three views
of the same facts. They must reach the same component from the same logical state, so every one of them calls the functions here and
nothing else interprets timing for identity. The representation is the existing canonical archive format 2 `timing` block (`archive.timing_block`, built from `song_records` here), normalised only by removing what is incidental: the catalog sequence numbers (`seq`, a generation counter that a
restore re-assigns) are replaced by the list order they define, which every list already has.

Four component kinds, each ABSENT (never `null`, never empty) when its timing dependencies do not exist, so a song or an export without
timing keeps its V4.3 value byte for byte:

* `playback_component(pins)`: the pinned `(revision_id, revision_digest)` set. The revision digest already commits to the profile
  document, the association and the structure context. Independent of every observation, candidate and working association, and
  independent of whether a pinned revision is later retired (a retirement changes catalog state, not the immutable pinned meaning).
* `full_component(song_id, records, pins)`: the playback scope (the pins, with their profile digests) AND the complete retained timing state of
  the song: every revision (index, state, supersession, both digests), candidate, observation and the working association.
* `export_component(...)`: what a whole export binds: the exact pins of the exported build (never the song's current working profile,
  the latest approved revision or the aggregate of other builds' pins), the records the export carries, and the STATED and DERIVED
  capability names as separate facts, so two exports with equal effective requirements but different provenance are different.

Equal document bytes never imply equal logical state: identities here are `revision_id`s and records, and a document digest is only an
attribute of one. A pin that does not match the records it claims, a performance export that carries editable material, a timing-aware
export that does not require `adaptive_timing`, or stated names that are not required, are INCONSISTENT: `TimingIdentityError` is raised
and no identity is produced, so the caller fails conservatively instead of recording evidence for a state that does not exist."""
from dataclasses import dataclass

from . import capabilities as CAP


class TimingIdentityError(ValueError):
    """The timing facts are missing or contradict one another; no identity can be derived from them."""


class Pin(tuple):
    """One published timing pin: `(song_id, revision_id, revision_digest, profile_digest)`. A plain, ordered, hashable tuple so that sets,
    sorting and equality are the canonical ones; the field names are read-only views."""
    __slots__ = ()

    def __new__(cls, song_id, revision_id, revision_digest, profile_digest):
        return tuple.__new__(cls, (song_id, revision_id, revision_digest, profile_digest))

    song_id = property(lambda self: self[0])
    revision_id = property(lambda self: self[1])
    revision_digest = property(lambda self: self[2])
    profile_digest = property(lambda self: self[3])

    def _replace(self, **changes):
        names = ('song_id', 'revision_id', 'revision_digest', 'profile_digest')
        return Pin(*(changes.get(n, v) for n, v in zip(names, self)))


@dataclass(frozen=True)
class ExportTiming:
    """The timing facts of ONE export, however they were obtained (from the store for the intended source; from the verified format 2
    manifest in T5). `songs`: {song_id: TimingSong} the export carries (a Performance export: ONLY the pinned approved revisions; a
    Full export: the complete retained state of its songs). `pins`: the exported build's pins (empty for an export of songs).
    `stated`: the capability names explicitly stated or inherited as provenance (the rest of `required` is derived)."""
    songs: dict
    pins: tuple = ()
    stated: tuple = ()
    scope: tuple | None = None       # T5 (D-T4-1): the playback COVERAGE scope of a Full export (song-level pins of every retained build that
                                     # references the song's latest revision). None = not declared (the T4 behaviour: a Full export of a build
                                     # fingerprints its own pins); a tuple (possibly empty) = declared for every exported song. NEVER a build pin.
    provenance: object = None        # D-T5-5: {song_id: (unsupported capability names, reserved metadata)} a Full export carries PER SONG, independently of
                                     # any published build (non-empty entries only). None or empty: none, and every earlier identity is unchanged


def pins_of(pinned) -> tuple:
    """Canonical, de-duplicated, sorted pins from any iterable of objects with the four pin fields (or 4-tuples)."""
    out = set()
    for p in pinned:
        out.add(p if isinstance(p, Pin) else Pin(*(p if isinstance(p, tuple) else (p.song_id, p.revision_id, p.revision_digest,
                                                                                  p.profile_digest))))
    return tuple(sorted(out))


def scope_pins(builds, song_id: str, latest_revision_id: str) -> tuple:
    """The playback scope of a song: the union of the pins of EVERY retained build whose entry for the song is the song's LATEST revision.
    `builds`: iterable of (entries, pins) where `entries` is {song_id: song_revision_id}. A build of an older song revision contributes
    nothing here (it keeps protecting its own dependencies through its own retention roots). Two pins that name one logical revision with
    different digests are a contradiction."""
    found = {}
    for entries, pins in builds:
        if entries.get(song_id) != latest_revision_id:
            continue
        for p in pins_of(pins):
            if p.song_id != song_id:
                continue
            prior = found.setdefault(p.revision_id, p)
            if prior != p:
                raise TimingIdentityError(f'a logical revision is pinned with two different identities: {p.revision_id}')
    return tuple(sorted(found.values()))


def _as_pin(p) -> Pin:
    return p if isinstance(p, Pin) else Pin(*(p if isinstance(p, tuple) else (p.song_id, p.revision_id, p.revision_digest, p.profile_digest)))


def declared_pins(raw) -> tuple:
    """The pins ONE export declares, validated BEFORE any normalisation: an identical pin declared twice is invalid (unlike the legitimate
    aggregation of the same immutable pin across several retained builds, `scope_pins`, where repeats collapse)."""
    out = [_as_pin(p) for p in raw]
    if len(set(out)) != len(out):
        raise TimingIdentityError('a pin is declared more than once in one export')
    return tuple(sorted(out))


def check_closures(actual: dict, audio: dict, timing) -> None:
    """The EXACT per-song dependency closure: `actual[song] == audio[song] + the timing documents the export's own records declare for that
    song`, in both directions. Every required document is present; every included document is explained by the selected profile (`audio`,
    computed by the caller from the one canonical audio closure) or by a declared record. A song's timing documents in another song's closure,
    documents with no record, and records with no documents are all refused. `timing` None or empty declares nothing, so a closure
    that carries any unexplained document is refused here, before the legacy (timing-independent) identity can be returned. An opaque
    legacy capability declaration is not timing content and is not consulted. Pure; physical sharing between songs stays permitted."""
    if set(actual) != set(audio):
        raise TimingIdentityError('the exported songs and their audio closures disagree')
    declared = {sid: set(ts.digests()) for sid, ts in (timing.songs if timing is not None else {}).items() if ts is not None and not ts.empty}
    for sid in declared:
        if sid not in actual:
            raise TimingIdentityError(f'timing records name a song outside the export scope: {sid}')
    for sid, have in actual.items():
        want = set(audio[sid]) | declared.get(sid, set())
        if set(have) != want:
            raise TimingIdentityError(f'the dependency closure of song {sid} is not exactly what its profile and its timing records explain')


def same_timing(expected, actual, stated: bool = True) -> bool:
    """Whether two `ExportTiming` (or None) describe the same timing facts: the same pins, the same records per song (canonical, without
    sequence numbers) and, when `stated`, the same stated capability names. None and an ExportTiming without content are equal."""
    def norm(t):
        if t is None:
            return None
        songs = {sid: _state(ts, sid) for sid, ts in sorted(t.songs.items()) if ts is not None and not ts.empty}
        pins = tuple(sorted(_as_pin(p) for p in t.pins))
        scope = None if t.scope is None else tuple(sorted(_as_pin(p) for p in t.scope))
        return None if not songs and not pins and not scope else (pins, songs, tuple(sorted(t.stated)) if stated else (), scope)
    return norm(expected) == norm(actual)


def check_pins(ts, pins) -> None:
    """Every pin must be a retained approved or retired revision record of the song with exactly the pinned digests."""
    for p in pins:
        rec = ts.revision(p.revision_id) if ts is not None else None
        if rec is None or rec.revision_digest != p.revision_digest or rec.profile_digest != p.profile_digest:
            raise TimingIdentityError(f'a pin does not match a retained revision record: {p.revision_id}')


def song_records(song_id: str, ts) -> dict:
    """THE canonical representation of one song's retained timing records (the per-song content of the archive format 2 `timing` block;
    `cue.archive.timing_block.block` is built from this function, so the archive and the identities cannot interpret timing differently):
    `profiles`, `candidates` and `observations` (each ordered by its commit sequence, which each record still carries as `seq`) and
    `working` (the one current candidate's association, or None). Duck-typed over the store's `TimingSong` record (this module imports nothing from the store)."""
    out = {
        'profiles': [{'song_id': song_id, 'revision_id': r.revision_id, 'index': r.index, 'revision_digest': r.revision_digest,
                      'profile_digest': r.profile_digest, 'state': r.state, 'supersedes': r.supersedes}
                     for r in sorted(ts.revisions, key=lambda r: r.index)],
        'candidates': [{'song_id': song_id, 'candidate_id': c.candidate_id, 'digest': c.digest, 'based_on': c.based_on, 'seq': c.seq}
                       for c in sorted(ts.candidates, key=lambda c: c.seq)],
        'observations': [{'song_id': song_id, 'digest': o.digest, 'run_id': o.run_id, 'seq': o.seq}
                         for o in sorted(ts.observations, key=lambda o: o.seq)],
        'working': ({'candidate_id': ts.current, 'cues': dict(ts.working),
                     **({'context': {k: TR_context_document(c) for k, c in sorted(ts.context.items())}} if getattr(ts, 'context', None) else {})}
                    if ts.current is not None else None)}
    lin = getattr(ts, 'lineage', None)
    if lin is not None:          # ADR 0046: present ONLY for a song whose lineage has gaps; every other song's records (and identities) are unchanged
        out['lineage'] = {'song_id': song_id, 'next_index': lin.next_index,
                          'removed': [{'revision_id': m.revision_id, 'index': m.index} for m in lin.removed]}
    return out


def TR_context_document(c) -> dict:
    """One association context as the canonical record (D-T5-8: the retained description is part of the identity when present)."""
    out = {'ordinal': c[0], 'meaning': c[1]}
    if len(c) > 2 and c[2] is not None:
        out['description'] = c[2]
    return out


def editable_obligations(ts, scope) -> frozenset:
    """The digests of the song's EDITABLE timing obligations: retained observations, candidates (and through them the working association)
    and every approved or retired revision that is NOT in the playback scope `scope` (the pins). A pinned revision is a playback
    obligation, not an additional editable one, however a Full archive would also carry it. Selection is by LOGICAL identity
    (`revision_id`), not by bytes: an unpinned logical revision whose documents equal a pinned one's is its own obligation."""
    if ts is None:
        return frozenset()
    pinned = {p.revision_id for p in pins_of(scope)}
    out = {o.digest for o in ts.observations} | {c.digest for c in ts.candidates}
    for r in ts.revisions:
        if r.revision_id not in pinned:
            out |= {r.revision_digest, r.profile_digest}
    return frozenset(out)


def _state(ts, song_id: str) -> dict:
    """The song's records for IDENTITY: the canonical records minus the incidental sequence numbers (a catalog generation counter that a
    restore re-assigns); the order they define is kept by the lists."""
    rec = song_records(song_id, ts)
    for k in ('candidates', 'observations'):
        rec[k] = [{f: v for f, v in e.items() if f != 'seq'} for e in rec[k]]
    return rec


def _pin_docs(pins, with_profile: bool) -> list:
    return [[p.revision_id, p.revision_digest, p.profile_digest] if with_profile else [p.revision_id, p.revision_digest] for p in pins]


def playback_component(pins) -> dict | None:
    pins = pins_of(pins)
    return {'pins': _pin_docs(pins, False)} if pins else None


def full_component(song_id: str, ts, pins) -> dict | None:
    """None unless the song holds any timing record or the scope has any pin."""
    pins = pins_of(pins)
    if (ts is None or ts.empty) and not pins:
        return None
    if pins:
        check_pins(ts, pins)
    return {'scope': _pin_docs(pins, True), 'state': None if ts is None or ts.empty else _state(ts, song_id)}


def song_components(profile: str, t: ExportTiming | None, song_id: str) -> tuple:
    """(playback, full) timing components of ONE song as an export `t` reconstructs it: absent for a song the export carries no timing
    for. A Performance export carries the pins of its build and nothing else."""
    if t is None:
        return None, None
    ts = t.songs.get(song_id)
    pins = declared_pins(t.pins)
    if profile == 'full' and t.scope is not None:
        # D-T4-1: a Full export fingerprints the song-level PLAYBACK COVERAGE scope it declares, exactly as the store fingerprints the song now
        pins = declared_pins(t.scope)
    mine = tuple(p for p in pins if p.song_id == song_id)
    play = playback_component(mine)
    if (ts is None or ts.empty) and not mine:
        return None, None
    return play, full_component(song_id, ts, mine)


def _validate_records(songs: dict, scope: dict) -> None:
    """Records only for songs of the export, no duplicate or ambiguous logical record, one logical revision under one song."""
    seen_rev = {}
    for sid, ts in songs.items():
        if sid not in scope:
            raise TimingIdentityError(f'timing records name a song outside the export scope: {sid}')
        for what, ids in (('revision', [r.revision_id for r in ts.revisions]), ('candidate', [c.candidate_id for c in ts.candidates]),
                          ('candidate document', [c.digest for c in ts.candidates]), ('observation', [o.digest for o in ts.observations]),
                          ('observation run', [o.run_id for o in ts.observations])):
            if len(set(ids)) != len(ids):
                raise TimingIdentityError(f'a {what} is recorded more than once for song {sid}')
        for r in ts.revisions:
            if seen_rev.setdefault(r.revision_id, sid) != sid:
                raise TimingIdentityError('one logical revision is recorded under two songs')


def _validate_pins(pins: tuple, scope: dict, build) -> None:
    """A pin belongs to a song of the export AND to the published build the export is of (one pin per song)."""
    if not pins:
        return
    if build is None:
        raise TimingIdentityError('pins exist without a published build')
    in_build = {e[0] for e in build.entries}
    per_song = {}
    for p in pins:
        if p.song_id not in scope or p.song_id not in in_build:
            raise TimingIdentityError(f'a pin names a song that is not in the exported build: {p.song_id}')
        per_song[p.song_id] = per_song.get(p.song_id, 0) + 1
    if any(n > 1 for n in per_song.values()):
        raise TimingIdentityError('a published build pins one revision per song')


def export_component(profile: str, t: ExportTiming | None, required, closures=None, build=None, reserved=None) -> dict | None:
    """The timing component of `export_identity`, or None for a timing-independent export. `required` is the export's effective required
    capability set; `closures` is {song_id: set of digests} the ACTUAL dependency closure of every exported song (the song list of the
    source, or of the verified manifest, and nothing else); `build` is the exported build identity (entries) or None.

    Completeness is part of the contract (PR 38 F01): every timing record belongs to an exported song; every pin belongs to the exported
    build; every document a record names (both documents of every pinned or carried revision, every observation and candidate of a Full
    export) is in the closure of ITS OWN song (presence in another song's closure is not a dependency); nothing is duplicated or
    ambiguous. Anything else raises `TimingIdentityError`: no identity exists for such a source, and a manifest-side reconstruction with
    the same defect never reconciles, whatever the intent says: agreement between two incomplete representations is not completeness."""
    if t is None:
        return None
    # F13: a published performance whose own semantics differ from what the archive as a whole requires is represented in format 2 even with no timing
    # content, and the two scopes are part of what is reconstructed
    separate = profile == 'full' and build is not None and getattr(build, 'required', None) is not None and (
        set(build.required) != set(required or ()) or dict(reserved or {}) != dict(getattr(build, 'reserved', None) or {}))
    songs = {sid: ts for sid, ts in sorted(t.songs.items()) if ts is not None and not ts.empty}
    pins = declared_pins(t.pins)
    scope_pins_ = declared_pins(t.scope) if t.scope else ()
    prov = {sid: (tuple(n), dict(r)) for sid, (n, r) in sorted((t.provenance or {}).items()) if n or r}
    if not songs and not pins and not scope_pins_ and not prov and not separate:
        return None                                   # no actual timing content: an opaque legacy declaration establishes none
    if closures is None:
        raise TimingIdentityError('the dependency closure of the export is not known')
    scope = {sid: set(c) for sid, c in closures.items()}
    required, stated = set(required or ()), set(t.stated or ())
    if CAP.ADAPTIVE_TIMING not in required:
        raise TimingIdentityError('an export that carries timing does not require the adaptive_timing capability')
    if not stated <= required:
        raise TimingIdentityError('a stated capability is not among the required capabilities')
    _validate_records(songs, scope)
    _validate_pins(pins, scope, build)
    for p in pins:
        check_pins(songs.get(p.song_id), (p,))
    if t.scope is not None and profile != 'full':
        raise TimingIdentityError('a coverage scope belongs to a Full export; a Performance export carries pins')
    if prov:
        if profile != 'full':
            raise TimingIdentityError('song-level capability provenance belongs to a Full export; a Performance export carries its own build')
        for sid, (names, _r) in prov.items():
            if sid not in scope:
                raise TimingIdentityError(f'song provenance names a song outside the export: {sid}')
            if not set(names) <= required:
                raise TimingIdentityError('a song provenance names a capability the archive does not require')
    for p in scope_pins_:                            # D-T4-1: coverage never claims an obligation the archive cannot reconstruct exactly
        if p.song_id not in scope:
            raise TimingIdentityError(f'a coverage scope names a song outside the export: {p.song_id}')
        check_pins(songs.get(p.song_id), (p,))
    for sid, ts in songs.items():
        missing = set(ts.digests()) - scope[sid]
        if missing:
            raise TimingIdentityError(f'timing documents of song {sid} are not in its dependency closure')
    if profile == 'performance':
        by = {}
        for p in pins:
            by.setdefault(p.song_id, set()).add(p.revision_id)
        if not pins or set(by) != set(songs):
            raise TimingIdentityError('a performance export carries timing records only for the songs it pins')
        for sid, ts in songs.items():
            if ts.candidates or ts.observations or ts.working or ts.current or {r.revision_id for r in ts.revisions} != by[sid]:
                raise TimingIdentityError('a performance export carries exactly its pinned revisions and no working material')
    out = {'pins': [list(p) for p in pins],
           'songs': {sid: _state(ts, sid) for sid, ts in songs.items()},
           'capabilities': {'stated': sorted(stated), 'derived': sorted(required - stated)}}
    if build is not None and getattr(build, 'required', None) is not None:
        # T5 F02: the performance's OWN capability semantics are part of what is reconstructed, distinct from the archive aggregate above
        out['build_capabilities'] = {'required': sorted(build.required), 'stated': sorted(build.stated or ()),
                                     'reserved': {k: build.reserved[k] for k in sorted(build.reserved or {})}}
    if t.scope is not None:                          # absent (not null) for an export that declares none: T4 identities are unchanged
        out['coverage'] = [list(p) for p in scope_pins_]
    if prov:                                         # absent for an export without independent provenance: every earlier identity is unchanged
        out['song_provenance'] = {sid: {'required': sorted(n), 'reserved': {k: r[k] for k in sorted(r)}} for sid, (n, r) in prov.items()}
    return out
