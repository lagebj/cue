"""Timing knowledge as pure, immutable domain values, strict canonical documents and portable structural identity (V4T step T1).

ADR 0043 (Accepted), ADR 0038 to 0041. Normative shapes, units, ranges, refusal codes and the structure digest are specified in
docs/TIMING-DOCUMENTS.md; this module is the implementation of that contract and nothing else.

Purity. No filesystem, store, archive, audio, hardware, network, clock or controller access, and no dependency beyond the standard
library and `cue.domain.model` (consumed read-only). Importing this module starts, reads and writes nothing. It estimates no tempo,
tracks no beat, learns nothing and plays nothing; it neither selects nor configures an estimator, and it advertises no playback
capability.

The six kinds of timing knowledge stay apart (ADR 0043 section 1, 2a):
  * raw working knowledge       `TimingObservation`  (one completed rehearsal run, compact)
  * candidate knowledge         `CandidateProfile`   (working knowledge, never approved by itself)
  * approved musical knowledge  `ApprovedProfile`    (self-contained, immutable)
  * immutable approved meaning  `ApprovedRevisionDocument` (profile digest + structure context + passage associations)
  * logical revision identity   `LogicalRevision`    (a UUIDv4 `revision_id`; NEVER derived from a digest)
  * published dependency        `PublishedTimingPin` ({song_id, revision_id, revision_digest}; local, never inside a document)

No field of any document can hold a beat phase, a beat anchor, a sample position, a live tempo or tracking state, a device
identifier, a local cue, song, layer or asset identity, a path or audio: the schema is closed (an unknown field is a refusal).

Integers only. Every value is an exact integer (`type(v) is int`: a bool, float, numeric string or null in an integer position is a
refusal). Nothing is ever clamped, rounded, normalised, sorted or repaired: a value or a collection that is not already valid and in
canonical order is refused with a stable code (`TimingError.code`, see REFUSAL_CODES).

Two different things are checked and never confused: the STRUCTURAL limits (counts of passages, transitions, associations, ...)
and the SERIALISED byte limits of the canonical bytes. Each is enforced on its own and has its own refusal code.
"""
import hashlib
import json
import re
from dataclasses import dataclass

from cue.domain.model import ID_PATTERN, ContentDigest, Cue, Extent, Layer, Library, SongRevision, Termination

# ---------------------------------------------------------------------------------------------------------------------------------
# Versions, kinds and closed vocabularies
# ---------------------------------------------------------------------------------------------------------------------------------
SUPPORTED_SCHEMA = 1                     # the only document `schema` this reader interprets; a newer one is refused whole
STRUCTURE_IDENTITY_VERSION = 1           # bound to document schema 1 (a different structure version needs a newer schema)

OBSERVATION, CANDIDATE, PROFILE, REVISION = 'timing-observation', 'timing-candidate', 'timing-profile', 'timing-revision'
KINDS = (OBSERVATION, CANDIDATE, PROFILE, REVISION)

CLOCKS = ('reliable', 'unreliable', 'unavailable')                      # the archive's own convention
SOURCE_MODES = ('reference_only', 'reference_with_playback')            # how the run was made
# What the declared rhythmic reference carries, as a class of musical signal. Never a device, a port or an interface identity.
REFERENCE_CLASSES = ('kick', 'kick_and_snare', 'drum_submix', 'band_mix', 'other')
TRANSITION_KINDS = ('unknown', 'continues', 'speeds_up', 'slows_down', 'changes', 'pauses')
UNCERTAINTY_CODES = ('contradictory', 'insufficient_evidence', 'unsupported_situation')   # ascending: the canonical order

# ---------------------------------------------------------------------------------------------------------------------------------
# Units and ranges (inclusive). Passing these bounds says the VALUE is representable, never that an estimator is qualified for it.
# ---------------------------------------------------------------------------------------------------------------------------------
TEMPO_MBPM = (20_000, 400_000)           # milli-beats per minute: 20 to 400 BPM, exact
PPT = (0, 1000)                          # parts per thousand: confidence, variation and proportions
RUN_DURATION_MS = (1, 86_400_000)        # one completed run: 1 ms to one day
COUNT = (0, 1_000_000)                   # evidence counts
PULSES_PER_BEAT = (1, 16)
CUE_COUNT = (1, 4096)                    # cues of the exact song revision an approval was made against
TEXT_LENGTH = (1, 64)                    # provenance text: printable ASCII, no leading or trailing space

# ---------------------------------------------------------------------------------------------------------------------------------
# Structural limits (owner decisions D1, D2 of ADR 0043, confirmed after T0)
# ---------------------------------------------------------------------------------------------------------------------------------
MAX_PASSAGES = 40                        # p0 (the whole song) and p1 to p39
MAX_ASSOCIATIONS = 40
MAX_TRANSITIONS = 4                      # per passage
MAX_UNCERTAINTY = 3                      # per passage
MAX_SOURCE_DIGESTS = 64                  # informational, never retention dependencies
MAX_JSON_DEPTH = 8                       # a valid document nests five levels deep; anything deeper is hostile

# Serialised limits, enforced independently of the structural ones. A constant: nothing in the code ever mutates it (the domain
# package may import only dataclasses, enum, re, json and hashlib, so there is no read-only mapping type to wrap it in).
BYTE_LIMITS = {OBSERVATION: 32 * 1024, CANDIDATE: 32 * 1024, PROFILE: 32 * 1024, REVISION: 4 * 1024}

# Retention policy (ADR 0043 sections 7 and 11): pure constants. T1 ENFORCES NONE OF THESE; aggregate retention, accounting and
# admission belong to T2 and later. They are here so those packages share one definition.
MAX_OBSERVATIONS_PER_SONG = 12
MAX_CANDIDATES_PER_SONG = 3
MAX_REVISIONS_PER_SONG = 16              # including retired revisions
MAX_TIMING_SONGS_PER_STORE = 512
UNIQUE_DOCUMENTS_PER_SONG = (MAX_OBSERVATIONS_PER_SONG + MAX_CANDIDATES_PER_SONG + 2 * MAX_REVISIONS_PER_SONG)   # 47
MAX_LOGICAL_DOCUMENT_REFERENCES = MAX_TIMING_SONGS_PER_STORE * UNIQUE_DOCUMENTS_PER_SONG                         # 24,064
TIMING_CATEGORY_CEILING_BYTES = 1 << 30
CATALOG_ENGINEERING_TARGET_BYTES = 8 << 20
CATALOG_ADMISSION_CEILING_BYTES = 16 << 20
CATALOG_HARD_FORMAT_LIMIT_BYTES = 32 << 20

# ---------------------------------------------------------------------------------------------------------------------------------
# Stable refusal codes (the vocabulary is part of the contract; a code is never reused for another meaning)
# ---------------------------------------------------------------------------------------------------------------------------------
INVALID_JSON = 'INVALID_JSON'                          # not JSON, NaN or infinity, trailing content, not a JSON text at all
INVALID_UTF8 = 'INVALID_UTF8'
DUPLICATE_KEY = 'DUPLICATE_KEY'                        # a JSON object repeats a key
NESTING_TOO_DEEP = 'NESTING_TOO_DEEP'
NOT_CANONICAL = 'NOT_CANONICAL'                        # valid content, but not the one canonical byte string or collection order
UNKNOWN_KIND = 'UNKNOWN_KIND'
WRONG_KIND = 'WRONG_KIND'                              # a known kind, but not the kind the caller required
UNSUPPORTED_SCHEMA = 'UNSUPPORTED_SCHEMA'              # newer than this reader: refused whole, never downgraded
UNKNOWN_FIELD = 'UNKNOWN_FIELD'
MISSING_FIELD = 'MISSING_FIELD'
INVALID_OBJECT = 'INVALID_OBJECT'                      # a nested value is not the object (or the root is not an object) required
INVALID_TYPE = 'INVALID_TYPE'                          # float, bool, string, null or any wrong type, never coerced
INVALID_ENUM = 'INVALID_ENUM'
INVALID_UUID = 'INVALID_UUID'
INVALID_DIGEST = 'INVALID_DIGEST'
INVALID_DATE = 'INVALID_DATE'                          # date or clock convention
OUT_OF_RANGE = 'OUT_OF_RANGE'
INVALID_TEMPO_ORDER = 'INVALID_TEMPO_ORDER'
INVALID_OPENING_PRIOR = 'INVALID_OPENING_PRIOR'
INVALID_PASSAGE_KEY = 'INVALID_PASSAGE_KEY'
DUPLICATE_PASSAGE_KEY = 'DUPLICATE_PASSAGE_KEY'
MISSING_SONG_PASSAGE = 'MISSING_SONG_PASSAGE'          # no whole-song passage p0
DANGLING_TRANSITION_TARGET = 'DANGLING_TRANSITION_TARGET'
INVALID_TRANSITION = 'INVALID_TRANSITION'
INVALID_ASSOCIATION = 'INVALID_ASSOCIATION'            # key set, duplicate, p0 rule or profile correspondence
INVALID_ORDINAL = 'INVALID_ORDINAL'                    # negative, or not below the declared cue count
STRUCTURAL_LIMIT = 'STRUCTURAL_LIMIT'
BYTE_LIMIT = 'BYTE_LIMIT'
INVALID_PROVENANCE = 'INVALID_PROVENANCE'              # provenance text outside the bounded convention
# Song structure context and approved revision verification
UNKNOWN_SONG = 'UNKNOWN_SONG'
UNKNOWN_SONG_REVISION = 'UNKNOWN_SONG_REVISION'        # the exact revision; the latest is never substituted
MISSING_ASSET = 'MISSING_ASSET'
INVALID_CONTENT_REFERENCE = 'INVALID_CONTENT_REFERENCE'
INVALID_STRUCTURE = 'INVALID_STRUCTURE'
INVALID_IDENTITY = 'INVALID_IDENTITY'                  # a local identity (song id) that is not a valid identity
DOCUMENT_MISSING = 'DOCUMENT_MISSING'
DIGEST_MISMATCH = 'DIGEST_MISMATCH'
STRUCTURE_MISMATCH = 'STRUCTURE_MISMATCH'
IDENTITY_MISMATCH = 'IDENTITY_MISMATCH'

REFUSAL_CODES = (INVALID_JSON, INVALID_UTF8, DUPLICATE_KEY, NESTING_TOO_DEEP, NOT_CANONICAL, UNKNOWN_KIND, WRONG_KIND,
                 UNSUPPORTED_SCHEMA, UNKNOWN_FIELD, MISSING_FIELD, INVALID_OBJECT, INVALID_TYPE, INVALID_ENUM, INVALID_UUID,
                 INVALID_DIGEST, INVALID_DATE, OUT_OF_RANGE, INVALID_TEMPO_ORDER, INVALID_OPENING_PRIOR, INVALID_PASSAGE_KEY,
                 DUPLICATE_PASSAGE_KEY, MISSING_SONG_PASSAGE, DANGLING_TRANSITION_TARGET, INVALID_TRANSITION, INVALID_ASSOCIATION,
                 INVALID_ORDINAL, STRUCTURAL_LIMIT, BYTE_LIMIT, INVALID_PROVENANCE, UNKNOWN_SONG, UNKNOWN_SONG_REVISION,
                 MISSING_ASSET, INVALID_CONTENT_REFERENCE, INVALID_STRUCTURE, INVALID_IDENTITY, DOCUMENT_MISSING, DIGEST_MISMATCH,
                 STRUCTURE_MISMATCH, IDENTITY_MISMATCH)


class TimingError(ValueError):
    """The one refusal type of this module: a stable `code` (REFUSAL_CODES), the `path` of the offending value and a message for
    people. Expected malformed input never surfaces as TypeError, KeyError, ValueError, OverflowError or RecursionError."""

    def __init__(self, code: str, path: str = '', detail: str = ''):
        self.code, self.path, self.detail = code, path, detail
        super().__init__(f'{code} at {path or "document"}: {detail}' if detail else f'{code} at {path or "document"}')


def _fail(code, path='', detail=''):
    raise TimingError(code, path, detail)


# ---------------------------------------------------------------------------------------------------------------------------------
# Primitive validators (no coercion anywhere)
# ---------------------------------------------------------------------------------------------------------------------------------
_SHA = re.compile(r'[0-9a-f]{64}')
_UUID4 = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}')
_KEY = re.compile(r'p(?:0|[1-9]|[1-3][0-9])')                      # p0 to p39, no leading zeros
_TEXT = re.compile(r'[\x21-\x7e](?:[\x20-\x7e]{0,62}[\x21-\x7e])?')   # 1 to 64 printable ASCII, no edge space
_UTC = re.compile(r'([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})Z')
_DAYS = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)


def _int(v, rng, path):
    if type(v) is not int:
        _fail(INVALID_TYPE, path, 'an integer is required (no bool, float, string or null)')
    if not rng[0] <= v <= rng[1]:
        _fail(OUT_OF_RANGE, path, f'{rng[0]} to {rng[1]} required')
    return v


def _str(v, path):
    if type(v) is not str:
        _fail(INVALID_TYPE, path, 'a string is required')
    return v


def _sha(v, path):
    if not (type(v) is str and _SHA.fullmatch(v)):
        _fail(INVALID_DIGEST, path, 'a lowercase 64 digit SHA-256 is required')
    return v


def _uuid(v, path):
    if not (type(v) is str and _UUID4.fullmatch(v)):
        _fail(INVALID_UUID, path, 'a lowercase UUIDv4 is required')
    return v


def _enum(v, allowed, path):
    if type(v) is not str:
        _fail(INVALID_TYPE, path, 'a string is required')
    if v not in allowed:
        _fail(INVALID_ENUM, path, f'one of {", ".join(allowed)}')
    return v


def _text(v, path):
    if type(v) is not str:
        _fail(INVALID_TYPE, path, 'a string is required')
    if not _TEXT.fullmatch(v):
        _fail(INVALID_PROVENANCE, path, 'provenance text is 1 to 64 printable ASCII characters without edge spaces')
    return v


def _key(v, path):
    if type(v) is not str:
        _fail(INVALID_TYPE, path, 'a string is required')
    if not _KEY.fullmatch(v):
        _fail(INVALID_PASSAGE_KEY, path, 'passage keys are p0 to p39')
    return v


def _knum(key):
    return int(key[1:])


def _date(v, path):
    """UTC 'YYYY-MM-DDTHH:MM:SSZ' (the archive's convention, one second resolution) that is a real calendar instant."""
    if type(v) is not str:
        _fail(INVALID_TYPE, path, 'a string or null is required')
    m = _UTC.fullmatch(v)
    if not m:
        _fail(INVALID_DATE, path, "UTC 'YYYY-MM-DDTHH:MM:SSZ' required")
    y, mo, d, h, mi, s = (int(g) for g in m.groups())
    leap = y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)
    if not (1 <= y and 1 <= mo <= 12 and 1 <= d <= _DAYS[mo - 1] + (1 if mo == 2 and leap else 0) and h < 24 and mi < 60 and s < 60):
        _fail(INVALID_DATE, path, 'not a calendar instant')
    return v


def _seq(v, path, limit=None):
    """A list or tuple becomes a tuple (the caller keeps no mutable alias); anything else is refused."""
    if type(v) not in (list, tuple):
        _fail(INVALID_TYPE, path, 'a list is required')
    if limit is not None and len(v) > limit:
        _fail(STRUCTURAL_LIMIT, path, f'at most {limit} entries')
    return tuple(v)


def _members(items, cls, path):
    for i, x in enumerate(items):
        if not isinstance(x, cls):
            _fail(INVALID_TYPE, f'{path}[{i}]', f'a {cls.__name__} is required')


def _set(obj, **fields):
    for k, v in fields.items():
        object.__setattr__(obj, k, v)


# ---------------------------------------------------------------------------------------------------------------------------------
# Passage timing: the compact musical summary shared by observations, candidates and approved profiles
# ---------------------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class TempoRange:
    """A tempo is always a range with a median, never one fixed BPM. minimum <= median <= maximum."""
    min_mbpm: int
    median_mbpm: int
    max_mbpm: int

    def __post_init__(self):
        lo, md, hi = (_int(getattr(self, f), TEMPO_MBPM, f) for f in ('min_mbpm', 'median_mbpm', 'max_mbpm'))
        if not lo <= md <= hi:
            _fail(INVALID_TEMPO_ORDER, 'tempo', 'min_mbpm <= median_mbpm <= max_mbpm is required')

    def as_document(self):
        return {'min_mbpm': self.min_mbpm, 'median_mbpm': self.median_mbpm, 'max_mbpm': self.max_mbpm}


@dataclass(frozen=True)
class OpeningPrior:
    """A TEMPO prior only. It carries no beat phase, no downbeat, no alignment and no permission to start adaptive playback.
    Absent means tempo_mbpm is None and the pulse confidence is 0."""
    tempo_mbpm: int | None
    pulse_confidence_ppt: int

    def __post_init__(self):
        if self.tempo_mbpm is not None:
            _int(self.tempo_mbpm, TEMPO_MBPM, 'tempo_mbpm')
        _int(self.pulse_confidence_ppt, PPT, 'pulse_confidence_ppt')
        if self.tempo_mbpm is None and self.pulse_confidence_ppt != 0:
            _fail(INVALID_OPENING_PRIOR, 'opening', 'an absent prior has no pulse confidence')

    @property
    def present(self) -> bool:
        return self.tempo_mbpm is not None

    def as_document(self):
        return {'tempo_mbpm': self.tempo_mbpm, 'pulse_confidence_ppt': self.pulse_confidence_ppt}


@dataclass(frozen=True)
class Subdivision:
    pulses_per_beat: int
    confidence_ppt: int

    def __post_init__(self):
        _int(self.pulses_per_beat, PULSES_PER_BEAT, 'pulses_per_beat')
        _int(self.confidence_ppt, PPT, 'confidence_ppt')

    def as_document(self):
        return {'pulses_per_beat': self.pulses_per_beat, 'confidence_ppt': self.confidence_ppt}


@dataclass(frozen=True)
class Transition:
    """Evidence of how the band moved from this passage to `to` (a document-local key). Evidence, never an instruction."""
    to: str
    kind: str
    confidence_ppt: int

    def __post_init__(self):
        _key(self.to, 'to')
        _enum(self.kind, TRANSITION_KINDS, 'kind')
        _int(self.confidence_ppt, PPT, 'confidence_ppt')

    def sort_key(self):
        return (_knum(self.to), self.kind)

    def as_document(self):
        return {'to': self.to, 'kind': self.kind, 'confidence_ppt': self.confidence_ppt}


@dataclass(frozen=True)
class EvidenceQuality:
    beats_observed: int
    dropouts: int
    usable_ppt: int

    def __post_init__(self):
        _int(self.beats_observed, COUNT, 'beats_observed')
        _int(self.dropouts, COUNT, 'dropouts')
        _int(self.usable_ppt, PPT, 'usable_ppt')

    def as_document(self):
        return {'beats_observed': self.beats_observed, 'dropouts': self.dropouts, 'usable_ppt': self.usable_ppt}


@dataclass(frozen=True)
class PassageTiming:
    """The timing summary of one passage. `key` is document-local (p0 is the whole song, p1 to p39 other passages); it names no
    cue, song or layer. Collections are in canonical order: transitions by (target number, kind), uncertainty ascending."""
    key: str
    opening: OpeningPrior
    tempo: TempoRange
    variation_ppt: int
    subdivision: Subdivision
    transitions: tuple
    confidence_ppt: int
    quality: EvidenceQuality
    uncertainty: tuple

    def __post_init__(self):
        _key(self.key, 'key')
        for f, cls in (('opening', OpeningPrior), ('tempo', TempoRange), ('subdivision', Subdivision), ('quality', EvidenceQuality)):
            if not isinstance(getattr(self, f), cls):
                _fail(INVALID_TYPE, f, f'a {cls.__name__} is required')
        _int(self.variation_ppt, PPT, 'variation_ppt')
        _int(self.confidence_ppt, PPT, 'confidence_ppt')
        tr = _seq(self.transitions, 'transitions', MAX_TRANSITIONS)
        _members(tr, Transition, 'transitions')
        ks = [t.sort_key() for t in tr]
        if any(a >= b for a, b in zip(ks, ks[1:])):
            _fail(NOT_CANONICAL, 'transitions', 'transitions are unique and ordered by (target number, kind)')
        if self.key == 'p0' and tr:
            _fail(INVALID_TRANSITION, 'transitions', 'the whole-song passage takes part in no transition')
        if any(t.to == 'p0' for t in tr):
            _fail(INVALID_TRANSITION, 'transitions', 'no transition leads to the whole-song passage')
        un = _seq(self.uncertainty, 'uncertainty', MAX_UNCERTAINTY)
        for i, u in enumerate(un):
            _enum(u, UNCERTAINTY_CODES, f'uncertainty[{i}]')
        if any(a >= b for a, b in zip(un, un[1:])):
            _fail(NOT_CANONICAL, 'uncertainty', 'uncertainty codes are unique and ascending')
        o = self.opening.tempo_mbpm
        if o is not None and not self.tempo.min_mbpm <= o <= self.tempo.max_mbpm:
            _fail(INVALID_OPENING_PRIOR, 'opening', 'the opening tempo lies within the passage tempo range')
        _set(self, transitions=tr, uncertainty=un)

    def as_document(self):
        return {'key': self.key, 'opening': self.opening.as_document(), 'tempo': self.tempo.as_document(),
                'variation_ppt': self.variation_ppt, 'subdivision': self.subdivision.as_document(),
                'transitions': [t.as_document() for t in self.transitions], 'confidence_ppt': self.confidence_ppt,
                'quality': self.quality.as_document(), 'uncertainty': list(self.uncertainty)}


def _passages(v):
    """The passage set of one document: 1 to 40 passages, p0 first and present, unique and ascending, every transition target a
    passage of this same document. The whole-song passage (p0) is the song-level timing; p1 to p39 are cue-associated at approval."""
    ps = _seq(v, 'passages', MAX_PASSAGES)
    _members(ps, PassageTiming, 'passages')
    if not ps:
        _fail(MISSING_SONG_PASSAGE, 'passages', 'the whole-song passage p0 is required')
    keys = [p.key for p in ps]
    if len(set(keys)) != len(keys):
        _fail(DUPLICATE_PASSAGE_KEY, 'passages', 'passage keys are unique')
    nums = [_knum(k) for k in keys]
    if nums != sorted(nums):
        _fail(NOT_CANONICAL, 'passages', 'passages are in ascending key order')
    if keys[0] != 'p0':
        _fail(MISSING_SONG_PASSAGE, 'passages', 'the whole-song passage p0 is required')
    present = set(keys)
    for i, p in enumerate(ps):
        for j, t in enumerate(p.transitions):
            if t.to not in present:
                _fail(DANGLING_TRANSITION_TARGET, f'passages[{i}].transitions[{j}].to', f'{t.to} is not a passage of this document')
    return ps


# ---------------------------------------------------------------------------------------------------------------------------------
# Provenance and lineage (informational: never an instruction, never a retention dependency)
# ---------------------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Algorithm:
    """Name and version of whatever produced a document. Provenance text only: it never tells Cue what to load or run."""
    name: str
    version: str

    def __post_init__(self):
        _text(self.name, 'name')
        _text(self.version, 'version')

    def as_document(self):
        return {'name': self.name, 'version': self.version}


def _sources(v, path='sources'):
    s = _seq(v, path, MAX_SOURCE_DIGESTS)
    for i, d in enumerate(s):
        _sha(d, f'{path}[{i}]')
    if any(a >= b for a, b in zip(s, s[1:])):
        _fail(NOT_CANONICAL, path, 'source digests are unique and ascending')
    return s


@dataclass(frozen=True)
class CandidateLineage:
    """Where candidate knowledge came from. `based_on` is the digest of the approved REVISION document it evolved from, or None;
    `sources` are informational observation digests that need not resolve (observations are bounded and may be condensed)."""
    based_on: str | None
    algorithm: Algorithm
    observation_count: int
    usable_ppt: int
    sources: tuple

    def __post_init__(self):
        if self.based_on is not None:
            _sha(self.based_on, 'based_on')
        if not isinstance(self.algorithm, Algorithm):
            _fail(INVALID_TYPE, 'algorithm', 'an Algorithm is required')
        _int(self.observation_count, COUNT, 'observation_count')
        _int(self.usable_ppt, PPT, 'usable_ppt')
        _set(self, sources=_sources(self.sources))

    def as_document(self):
        return {'based_on': self.based_on, 'algorithm': self.algorithm.as_document(), 'observation_count': self.observation_count,
                'usable_ppt': self.usable_ppt, 'sources': list(self.sources)}


@dataclass(frozen=True)
class ApprovedProvenance:
    """How approved knowledge came about. Informational: `sources` (candidate and observation digests) need not resolve, and an
    approved profile is valid, complete and interpretable without any of them."""
    algorithm: Algorithm
    observation_count: int
    usable_ppt: int
    sources: tuple

    def __post_init__(self):
        if not isinstance(self.algorithm, Algorithm):
            _fail(INVALID_TYPE, 'algorithm', 'an Algorithm is required')
        _int(self.observation_count, COUNT, 'observation_count')
        _int(self.usable_ppt, PPT, 'usable_ppt')
        _set(self, sources=_sources(self.sources))

    def as_document(self):
        return {'algorithm': self.algorithm.as_document(), 'observation_count': self.observation_count,
                'usable_ppt': self.usable_ppt, 'sources': list(self.sources)}


@dataclass(frozen=True)
class RevisionProvenance:
    algorithm: Algorithm
    observation_count: int

    def __post_init__(self):
        if not isinstance(self.algorithm, Algorithm):
            _fail(INVALID_TYPE, 'algorithm', 'an Algorithm is required')
        _int(self.observation_count, COUNT, 'observation_count')

    def as_document(self):
        return {'algorithm': self.algorithm.as_document(), 'observation_count': self.observation_count}


# ---------------------------------------------------------------------------------------------------------------------------------
# A. Timing observation: the compact result of one explicitly initiated, explicitly completed rehearsal run
# ---------------------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class RunEnd:
    """When the run completed and how far the appliance clock could be trusted. Informational, never an identity.
    reliable: `date` required; unavailable: `date` is None; unreliable: either (the value is then only a hint)."""
    clock: str
    date: str | None

    def __post_init__(self):
        _enum(self.clock, CLOCKS, 'clock')
        if self.date is None:
            if self.clock == 'reliable':
                _fail(INVALID_DATE, 'date', 'a reliable clock carries a date')
        else:
            _date(self.date, 'date')
            if self.clock == 'unavailable':
                _fail(INVALID_DATE, 'date', 'an unavailable clock carries no date')

    def as_document(self):
        return {'clock': self.clock, 'date': self.date}


@dataclass(frozen=True)
class ObservationRun:
    run_id: str
    duration_ms: int
    ended: RunEnd

    def __post_init__(self):
        _uuid(self.run_id, 'run_id')
        _int(self.duration_ms, RUN_DURATION_MS, 'duration_ms')
        if not isinstance(self.ended, RunEnd):
            _fail(INVALID_TYPE, 'ended', 'a RunEnd is required')

    def as_document(self):
        return {'run_id': self.run_id, 'duration_ms': self.duration_ms, 'ended': self.ended.as_document()}


@dataclass(frozen=True)
class ReferenceSource:
    """Which kind of run and which CLASS of reference signal it observed. Never a device, port, interface or channel identity."""
    mode: str
    reference_class: str

    def __post_init__(self):
        _enum(self.mode, SOURCE_MODES, 'mode')
        _enum(self.reference_class, REFERENCE_CLASSES, 'reference_class')

    def as_document(self):
        return {'mode': self.mode, 'reference_class': self.reference_class}


@dataclass(frozen=True)
class TimingObservation:
    kind = OBSERVATION
    run: ObservationRun
    source: ReferenceSource
    estimator: Algorithm          # provenance only: what produced this document, never what Cue loads or runs
    passages: tuple

    def __post_init__(self):
        for f, cls in (('run', ObservationRun), ('source', ReferenceSource), ('estimator', Algorithm)):
            if not isinstance(getattr(self, f), cls):
                _fail(INVALID_TYPE, f, f'a {cls.__name__} is required')
        _set(self, passages=_passages(self.passages))

    def as_document(self):
        return {'schema': SUPPORTED_SCHEMA, 'kind': OBSERVATION, 'run': self.run.as_document(), 'source': self.source.as_document(),
                'estimator': self.estimator.as_document(), 'passages': [p.as_document() for p in self.passages]}


# ---------------------------------------------------------------------------------------------------------------------------------
# B. Candidate profile and C. approved profile
# ---------------------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class CandidateProfile:
    """Working knowledge. It never becomes approved by itself: approval is an explicit act of a later work package."""
    kind = CANDIDATE
    lineage: CandidateLineage
    passages: tuple

    def __post_init__(self):
        if not isinstance(self.lineage, CandidateLineage):
            _fail(INVALID_TYPE, 'lineage', 'a CandidateLineage is required')
        _set(self, passages=_passages(self.passages))

    def as_document(self):
        return {'schema': SUPPORTED_SCHEMA, 'kind': CANDIDATE, 'lineage': self.lineage.as_document(),
                'passages': [p.as_document() for p in self.passages]}


@dataclass(frozen=True)
class ApprovedProfile:
    """Self-contained, immutable musical knowledge. Nothing it needs is in an observation, a candidate or a recording."""
    kind = PROFILE
    provenance: ApprovedProvenance
    passages: tuple

    def __post_init__(self):
        if not isinstance(self.provenance, ApprovedProvenance):
            _fail(INVALID_TYPE, 'provenance', 'an ApprovedProvenance is required')
        _set(self, passages=_passages(self.passages))

    @property
    def passage_keys(self) -> tuple:
        return tuple(p.key for p in self.passages)

    def as_document(self):
        return {'schema': SUPPORTED_SCHEMA, 'kind': PROFILE, 'provenance': self.provenance.as_document(),
                'passages': [p.as_document() for p in self.passages]}


# ---------------------------------------------------------------------------------------------------------------------------------
# D. Immutable approved revision document (approved MEANING) and the identities around it
# ---------------------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class PassageAssociation:
    """A document-local passage key and the ZERO-BASED ordinal of a cue in the exact song revision's ordered cue list; None only
    for the whole-song passage p0. No cue identity, no landmark (the richer landmark model belongs to V7T)."""
    key: str
    cue_ordinal: int | None

    def __post_init__(self):
        _key(self.key, 'key')
        if self.cue_ordinal is not None:
            if type(self.cue_ordinal) is not int:
                _fail(INVALID_TYPE, 'cue_ordinal', 'an integer or null is required')
            if not 0 <= self.cue_ordinal < CUE_COUNT[1]:
                _fail(INVALID_ORDINAL, 'cue_ordinal', f'0 to {CUE_COUNT[1] - 1}')

    def as_document(self):
        return {'key': self.key, 'cue_ordinal': self.cue_ordinal}


@dataclass(frozen=True)
class RevisionContext:
    """The exact song structure the associations were approved against: its portable structure digest and its cue count."""
    structure: str
    cue_count: int

    def __post_init__(self):
        _sha(self.structure, 'structure')
        _int(self.cue_count, CUE_COUNT, 'cue_count')

    def as_document(self):
        return {'structure': self.structure, 'cue_count': self.cue_count}


@dataclass(frozen=True)
class ApprovedRevisionDocument:
    """Approved meaning: which profile document (`profile`, its SHA-256), about which song structure (`context`), with which
    passage associations. Changing any of them is a different document, so a different approved meaning identity. Equal profile
    bytes under different associations are two distinct revision documents."""
    kind = REVISION
    profile: str
    context: RevisionContext
    associations: tuple
    provenance: RevisionProvenance

    def __post_init__(self):
        _sha(self.profile, 'profile')
        if not isinstance(self.context, RevisionContext):
            _fail(INVALID_TYPE, 'context', 'a RevisionContext is required')
        if not isinstance(self.provenance, RevisionProvenance):
            _fail(INVALID_TYPE, 'provenance', 'a RevisionProvenance is required')
        a = _seq(self.associations, 'associations', MAX_ASSOCIATIONS)
        _members(a, PassageAssociation, 'associations')
        keys = [x.key for x in a]
        if len(set(keys)) != len(keys):
            _fail(INVALID_ASSOCIATION, 'associations', 'every passage key is associated once')
        if [_knum(k) for k in keys] != sorted(_knum(k) for k in keys):
            _fail(NOT_CANONICAL, 'associations', 'associations are in ascending key order')
        if not a or a[0].key != 'p0':
            _fail(INVALID_ASSOCIATION, 'associations', 'the whole-song passage p0 is associated (with null)')
        for i, x in enumerate(a):
            if (x.key == 'p0') != (x.cue_ordinal is None):
                _fail(INVALID_ASSOCIATION, f'associations[{i}]', 'p0 is associated with null and every other passage with a cue ordinal')
            if x.cue_ordinal is not None and x.cue_ordinal >= self.context.cue_count:
                _fail(INVALID_ORDINAL, f'associations[{i}].cue_ordinal', 'the ordinal is below the declared cue count')
        _set(self, associations=a)

    def as_document(self):
        return {'schema': SUPPORTED_SCHEMA, 'kind': REVISION, 'profile': self.profile, 'context': self.context.as_document(),
                'associations': [a.as_document() for a in self.associations], 'provenance': self.provenance.as_document()}


@dataclass(frozen=True)
class LogicalRevision:
    """Logical approved revision identity: a stable UUIDv4 and the digests of its two documents. The UUID is never derived from,
    and never compared as, a content digest: two logical revisions may share identical document bytes and stay two revisions."""
    revision_id: str
    revision_digest: str
    profile_digest: str

    def __post_init__(self):
        _uuid(self.revision_id, 'revision_id')
        _sha(self.revision_digest, 'revision_digest')
        _sha(self.profile_digest, 'profile_digest')


@dataclass(frozen=True)
class PublishedTimingPin:
    """The published dependency of a build: local and catalog-side, never embedded in a portable document. It commits to the
    revision document, which in turn commits to the profile, the structure context and the associations; never to a profile alone."""
    song_id: str
    revision_id: str
    revision_digest: str

    def __post_init__(self):
        if not (type(self.song_id) is str and ID_PATTERN.fullmatch(self.song_id)):
            _fail(INVALID_IDENTITY, 'song_id', 'a valid song identity is required')
        _uuid(self.revision_id, 'revision_id')
        _sha(self.revision_digest, 'revision_digest')

    def as_document(self):
        return {'song_id': self.song_id, 'revision_id': self.revision_id, 'revision_digest': self.revision_digest}


def check_associations(revision: ApprovedRevisionDocument, profile: ApprovedProfile) -> None:
    """The associations cover exactly the profile's passages: none missing, none extra. No unassociated passage is permitted, so an
    ambiguous or incomplete mapping is never interpreted as an approved one."""
    if not isinstance(revision, ApprovedRevisionDocument) or not isinstance(profile, ApprovedProfile):
        _fail(INVALID_TYPE, '', 'an approved revision and an approved profile are required')
    have = tuple(a.key for a in revision.associations)
    if have != profile.passage_keys:
        _fail(INVALID_ASSOCIATION, 'associations', 'associations correspond one to one with the profile passages')


# ---------------------------------------------------------------------------------------------------------------------------------
# Canonical serialisation
# ---------------------------------------------------------------------------------------------------------------------------------
def canonical_json(value) -> bytes:
    """THE canonical encoding of timing documents (and of the structure description): UTF-8 / ASCII-escaped JSON, keys sorted,
    no insignificant whitespace, integers only. Valid documents contain no escape other than \\" and \\\\ (text is printable ASCII)."""
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode('ascii')


def content_digest(data: bytes) -> str:
    """SHA-256 (lowercase hex) of exactly these bytes: a document's content identity."""
    if type(data) not in (bytes, bytearray):
        _fail(INVALID_TYPE, '', 'bytes are required')
    return hashlib.sha256(bytes(data)).hexdigest()


def verify_content_digest(data: bytes, expected: str) -> None:
    if content_digest(data) != _sha(expected, 'expected'):
        _fail(DIGEST_MISMATCH, '', 'the bytes do not hash to the expected digest')


_CLASSES = {OBSERVATION: TimingObservation, CANDIDATE: CandidateProfile, PROFILE: ApprovedProfile, REVISION: ApprovedRevisionDocument}
DOCUMENT_TYPES = (TimingObservation, CandidateProfile, ApprovedProfile, ApprovedRevisionDocument)


def _check_size(kind, n):
    if n > BYTE_LIMITS[kind]:
        _fail(BYTE_LIMIT, '', f'{kind} documents are at most {BYTE_LIMITS[kind]} bytes (this one is {n})')


def encode_document(document) -> bytes:
    """Encode a NEWLY CONSTRUCTED valid domain object to its canonical bytes. The object is re-validated from its document form
    (nothing is trusted because it is an instance), and refused if its canonical bytes exceed the kind's byte limit. Nothing is
    truncated and nothing is dropped to fit."""
    if not isinstance(document, DOCUMENT_TYPES):
        _fail(INVALID_TYPE, '', 'a timing document is required')
    doc = document.as_document()
    _build(doc)                                                            # revalidate through the single decode path
    data = canonical_json(doc)
    _check_size(document.kind, len(data))
    return data


def validate_document(document) -> None:
    """Validate a logical timing document (structure and serialised size) without keeping its bytes."""
    encode_document(document)


def document_digest(document) -> str:
    """Content identity of a newly constructed document: the SHA-256 of its canonical bytes."""
    return content_digest(encode_document(document))


# ---------------------------------------------------------------------------------------------------------------------------------
# Strict decoding of untrusted bytes
# ---------------------------------------------------------------------------------------------------------------------------------
class _Dup(Exception):
    pass


class _Const(Exception):
    pass


def _no_dupes(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise _Dup(k)
        out[k] = v
    return out


def _reject_constant(name):
    raise _Const(name)


def _big_int(text):
    """Integers longer than any valid field are out of range anyway; never parse a hostile 30,000 digit integer."""
    return int(text) if len(text) <= 24 else (1 << 100) * (-1 if text.startswith('-') else 1)


def _max_depth(data: bytes) -> int:
    depth = peak = 0
    in_str = esc = False
    for b in data:
        if in_str:
            if esc:
                esc = False
            elif b == 0x5C:
                esc = True
            elif b == 0x22:
                in_str = False
        elif b == 0x22:
            in_str = True
        elif b in (0x5B, 0x7B):
            depth += 1
            peak = max(peak, depth)
        elif b in (0x5D, 0x7D):
            depth -= 1
    return peak


def _exact(d, required, path):
    if type(d) is not dict:
        _fail(INVALID_OBJECT, path, 'an object is required')
    extra = sorted(set(d) - set(required))
    if extra:
        shown = ascii(extra[0])[:48]
        _fail(UNKNOWN_FIELD, f'{path}.{shown}' if path else shown, 'this field is not part of the schema')
    for k in required:
        if k not in d:
            _fail(MISSING_FIELD, f'{path}.{k}' if path else k, 'required')
    return d


def _at(path, fn):
    try:
        return fn()
    except TimingError as e:
        raise TimingError(e.code, f'{path}.{e.path}' if e.path and path else (path or e.path), e.detail) from None


def _list(v, path):
    if type(v) is not list:
        _fail(INVALID_TYPE, path, 'a list is required')
    return v


def _each(v, path, fn):
    return tuple(_at(f'{path}[{i}]', lambda x=x: fn(x)) for i, x in enumerate(_list(v, path)))


def _b_passage(d):
    _exact(d, ('key', 'opening', 'tempo', 'variation_ppt', 'subdivision', 'transitions', 'confidence_ppt', 'quality', 'uncertainty'), '')
    o = _at('opening', lambda: _exact(d['opening'], ('tempo_mbpm', 'pulse_confidence_ppt'), ''))
    t = _at('tempo', lambda: _exact(d['tempo'], ('min_mbpm', 'median_mbpm', 'max_mbpm'), ''))
    s = _at('subdivision', lambda: _exact(d['subdivision'], ('pulses_per_beat', 'confidence_ppt'), ''))
    q = _at('quality', lambda: _exact(d['quality'], ('beats_observed', 'dropouts', 'usable_ppt'), ''))
    if len(_list(d['transitions'], 'transitions')) > MAX_TRANSITIONS:
        _fail(STRUCTURAL_LIMIT, 'transitions', f'at most {MAX_TRANSITIONS} entries')
    if len(_list(d['uncertainty'], 'uncertainty')) > MAX_UNCERTAINTY:
        _fail(STRUCTURAL_LIMIT, 'uncertainty', f'at most {MAX_UNCERTAINTY} entries')
    trs = _each(d['transitions'], 'transitions', lambda x: Transition(**_exact(x, ('to', 'kind', 'confidence_ppt'), '')))
    return _at('', lambda: PassageTiming(
        key=d['key'], opening=_at('opening', lambda: OpeningPrior(**o)), tempo=_at('tempo', lambda: TempoRange(**t)),
        variation_ppt=d['variation_ppt'], subdivision=_at('subdivision', lambda: Subdivision(**s)), transitions=trs,
        confidence_ppt=d['confidence_ppt'], quality=_at('quality', lambda: EvidenceQuality(**q)), uncertainty=tuple(d['uncertainty'])))


def _b_passages(v):
    if len(_list(v, 'passages')) > MAX_PASSAGES:
        _fail(STRUCTURAL_LIMIT, 'passages', f'at most {MAX_PASSAGES} entries')
    return _each(v, 'passages', _b_passage)


def _b_algorithm(v, path):
    return _at(path, lambda: Algorithm(**_exact(v, ('name', 'version'), '')))


def _b_sources(v):
    if len(_list(v, 'sources')) > MAX_SOURCE_DIGESTS:
        _fail(STRUCTURAL_LIMIT, 'sources', f'at most {MAX_SOURCE_DIGESTS} entries')
    return v


def _build(d):
    """Build the domain object of a parsed document (envelope already checked). All value validation lives in the dataclasses; this
    only checks object shape, so that expected malformed input is a TimingError and never a KeyError or TypeError."""
    kind = d['kind']
    if kind == OBSERVATION:
        _exact(d, ('schema', 'kind', 'run', 'source', 'estimator', 'passages'), '')
        run = _at('run', lambda: _exact(d['run'], ('run_id', 'duration_ms', 'ended'), ''))
        ended = _at('run.ended', lambda: _exact(run['ended'], ('clock', 'date'), ''))
        src = _at('source', lambda: _exact(d['source'], ('mode', 'reference_class'), ''))
        return TimingObservation(
            run=_at('run', lambda: ObservationRun(run['run_id'], run['duration_ms'], _at('ended', lambda: RunEnd(**ended)))),
            source=_at('source', lambda: ReferenceSource(**src)), estimator=_b_algorithm(d['estimator'], 'estimator'),
            passages=_b_passages(d['passages']))
    if kind == CANDIDATE:
        _exact(d, ('schema', 'kind', 'lineage', 'passages'), '')
        ln = _at('lineage', lambda: _exact(d['lineage'], ('based_on', 'algorithm', 'observation_count', 'usable_ppt', 'sources'), ''))
        lineage = _at('lineage', lambda: CandidateLineage(
            ln['based_on'], _b_algorithm(ln['algorithm'], 'algorithm'), ln['observation_count'], ln['usable_ppt'],
            _at('sources', lambda: _b_sources(ln['sources']))))
        return CandidateProfile(lineage=lineage, passages=_b_passages(d['passages']))
    if kind == PROFILE:
        _exact(d, ('schema', 'kind', 'provenance', 'passages'), '')
        pv = _at('provenance', lambda: _exact(d['provenance'], ('algorithm', 'observation_count', 'usable_ppt', 'sources'), ''))
        prov = _at('provenance', lambda: ApprovedProvenance(
            _b_algorithm(pv['algorithm'], 'algorithm'), pv['observation_count'], pv['usable_ppt'], _at('sources', lambda: _b_sources(pv['sources']))))
        return ApprovedProfile(provenance=prov, passages=_b_passages(d['passages']))
    _exact(d, ('schema', 'kind', 'profile', 'context', 'associations', 'provenance'), '')
    cx = _at('context', lambda: _exact(d['context'], ('structure', 'cue_count'), ''))
    pv = _at('provenance', lambda: _exact(d['provenance'], ('algorithm', 'observation_count'), ''))
    if len(_list(d['associations'], 'associations')) > MAX_ASSOCIATIONS:
        _fail(STRUCTURAL_LIMIT, 'associations', f'at most {MAX_ASSOCIATIONS} entries')
    assoc = _each(d['associations'], 'associations', lambda x: PassageAssociation(**_exact(x, ('key', 'cue_ordinal'), '')))
    return ApprovedRevisionDocument(
        profile=d['profile'], context=_at('context', lambda: RevisionContext(**cx)), associations=assoc,
        provenance=_at('provenance', lambda: RevisionProvenance(_b_algorithm(pv['algorithm'], 'algorithm'), pv['observation_count'])))


def decode_document(data, *, expected_kind: str | None = None):
    """Decode and validate the EXACT bytes of an existing immutable timing document. Untrusted input: any problem is a TimingError
    with a stable code, and nothing is repaired, downgraded or partly interpreted. Bytes that are valid but not the one canonical
    byte string are refused (`NOT_CANONICAL`), so a digest identifies exactly one byte string. Pure: touches nothing."""
    if type(data) not in (bytes, bytearray):
        _fail(INVALID_TYPE, '', 'bytes are required')
    data = bytes(data)
    if len(data) > max(BYTE_LIMITS.values()):
        _fail(BYTE_LIMIT, '', f'no timing document exceeds {max(BYTE_LIMITS.values())} bytes (this input is {len(data)})')
    try:
        data.decode('utf-8')
    except UnicodeDecodeError:
        _fail(INVALID_UTF8, '', 'documents are UTF-8')
    if _max_depth(data) > MAX_JSON_DEPTH:
        _fail(NESTING_TOO_DEEP, '', f'at most {MAX_JSON_DEPTH} levels of nesting')
    try:
        doc = json.loads(data.decode('utf-8'), object_pairs_hook=_no_dupes, parse_constant=_reject_constant, parse_int=_big_int)
    except json.JSONDecodeError:
        _fail(INVALID_JSON, '', 'not a JSON document')
    except _Dup as e:
        _fail(DUPLICATE_KEY, '', f'the key {str(e)[:40]!r} is repeated')
    except _Const:
        _fail(INVALID_JSON, '', 'NaN and infinity are not JSON')
    if type(doc) is not dict:
        _fail(INVALID_OBJECT, '', 'a JSON object is required')
    for k in ('schema', 'kind'):
        if k not in doc:
            _fail(MISSING_FIELD, k, 'required')
    if type(doc['schema']) is not int:
        _fail(INVALID_TYPE, 'schema', 'an integer is required')
    if doc['schema'] > SUPPORTED_SCHEMA:
        _fail(UNSUPPORTED_SCHEMA, 'schema', f'schema {doc["schema"]} needs a newer Cue (this reader understands {SUPPORTED_SCHEMA})')
    if doc['schema'] < 1:
        _fail(OUT_OF_RANGE, 'schema', 'schema starts at 1')
    if type(doc['kind']) is not str:
        _fail(INVALID_TYPE, 'kind', 'a string is required')
    if doc['kind'] not in KINDS:
        _fail(UNKNOWN_KIND, 'kind', 'unknown document kind')
    if expected_kind is not None and doc['kind'] != expected_kind:
        _fail(WRONG_KIND, 'kind', f'{expected_kind} required, found {doc["kind"]}')
    _check_size(doc['kind'], len(data))
    document = _build(doc)
    if canonical_json(document.as_document()) != data:
        _fail(NOT_CANONICAL, '', 'valid content, but not the canonical byte string (sorted keys, no whitespace, ASCII escapes)')
    return document


# ---------------------------------------------------------------------------------------------------------------------------------
# Portable structural identity of one exact song revision (ADR 0043 section 2a)
# ---------------------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class PortableStructure:
    digest: str
    cue_count: int


def structure_description(revision: SongRevision, asset_digests) -> dict:
    """The canonical description hashed by `portable_structure_digest`:

        {"kind": "cue-timing-structure", "version": 1,
         "cues": [ {"termination": <value>, "layers": [ {"content": <sha256 hex>, "bus": <text>, "extent": <value>} ... ]} ... ]}

    Cue order and layer order are part of the meaning and are kept. Everything local is excluded: store, song, song revision, cue,
    layer and asset identities, every label, paths, the rest of the library, catalog generation, publication and restore history.
    Audio is referenced only by CONTENT digest (SHA-256)."""
    if not isinstance(revision, SongRevision):
        _fail(INVALID_TYPE, '', 'a SongRevision is required')
    if not isinstance(revision.cues, tuple) or not CUE_COUNT[0] <= len(revision.cues) <= CUE_COUNT[1]:
        _fail(INVALID_STRUCTURE, 'cues', f'{CUE_COUNT[0]} to {CUE_COUNT[1]} cues are required')
    cues = []
    for i, cue in enumerate(revision.cues):
        if not (isinstance(cue, Cue) and isinstance(cue.termination, Termination) and isinstance(cue.layers, tuple)):
            _fail(INVALID_STRUCTURE, f'cues[{i}]', 'a cue with a termination and layers is required')
        layers = []
        for j, layer in enumerate(cue.layers):
            where = f'cues[{i}].layers[{j}]'
            if not (isinstance(layer, Layer) and isinstance(layer.extent, Extent)):
                _fail(INVALID_STRUCTURE, where, 'a layer with an extent is required')
            cd = asset_digests.get(layer.asset_id)
            if cd is None:
                _fail(MISSING_ASSET, where, 'the layer names an asset the library does not hold')
            if not (isinstance(cd, ContentDigest) and cd.is_valid() and cd.algorithm == 'sha256'):
                _fail(INVALID_CONTENT_REFERENCE, where, 'a SHA-256 content digest is required')
            if type(layer.bus) is not str:
                _fail(INVALID_STRUCTURE, where, 'a layer bus is text')
            layers.append({'content': cd.value, 'bus': layer.bus, 'extent': layer.extent.value})
        cues.append({'termination': cue.termination.value, 'layers': layers})
    return {'kind': 'cue-timing-structure', 'version': STRUCTURE_IDENTITY_VERSION, 'cues': cues}


def portable_structure_digest(revision: SongRevision, asset_digests) -> PortableStructure:
    """SHA-256 over `canonical_json(structure_description(...))`, with the cue count. Pure function of musical structure."""
    desc = structure_description(revision, asset_digests)
    return PortableStructure(hashlib.sha256(canonical_json(desc)).hexdigest(), len(desc['cues']))


def song_revision_structure(library: Library, song_id: str, song_revision_id: str) -> PortableStructure:
    """The portable structure of exactly this published revision of this song. A missing song or revision is a refusal: the latest
    revision is never substituted, and a draft is never a song revision."""
    if not isinstance(library, Library):
        _fail(INVALID_TYPE, '', 'a Library is required')
    song = next((s for s in library.songs if s.song_id == song_id), None)
    if song is None:
        _fail(UNKNOWN_SONG, 'song_id', 'the library holds no such song')
    rev = next((r for r in song.revisions if r.revision_id == song_revision_id), None)
    if rev is None:
        _fail(UNKNOWN_SONG_REVISION, 'song_revision_id', 'the song has no such published revision')
    return portable_structure_digest(rev, {a.asset_id: a.digest for a in library.assets})


# ---------------------------------------------------------------------------------------------------------------------------------
# Approved revision verification (pure; the caller supplies every document and the exact song revision)
# ---------------------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class VerifiedApprovedRevision:
    """Returned only when the COMPLETE approved meaning verified. There is no partial result. It establishes document and
    structural consistency; it does not establish playback readiness, capability support or hardware qualification."""
    revision: ApprovedRevisionDocument
    profile: ApprovedProfile
    revision_digest: str
    profile_digest: str
    structure: PortableStructure


def verify_approved_revision(*, revision_bytes, expected_revision_digest: str, profile_lookup, library: Library,
                             song_id: str, song_revision_id: str, expected_profile_digest: str | None = None,
                             logical: LogicalRevision | None = None, pin: PublishedTimingPin | None = None
                             ) -> VerifiedApprovedRevision:
    """Verify an approved revision against the exact song revision it is used with. Raises TimingError on the first failure; reads,
    repairs and reinterprets nothing, and never needs an observation, a candidate or an informational source digest to resolve.

    `profile_lookup(digest)` returns the bytes of the document with that digest, or None; the caller owns where documents live.
    Failure classes: DOCUMENT_MISSING, WRONG_KIND, UNSUPPORTED_SCHEMA, DIGEST_MISMATCH, INVALID_ASSOCIATION / INVALID_ORDINAL,
    STRUCTURE_MISMATCH, IDENTITY_MISMATCH (plus the refusal of an invalid document, and UNKNOWN_SONG / UNKNOWN_SONG_REVISION /
    MISSING_ASSET / INVALID_CONTENT_REFERENCE for the song context)."""
    _sha(expected_revision_digest, 'expected_revision_digest')
    if expected_profile_digest is not None:
        _sha(expected_profile_digest, 'expected_profile_digest')
    if revision_bytes is None:
        _fail(DOCUMENT_MISSING, 'revision', 'the approved revision document is missing')
    verify_content_digest(revision_bytes, expected_revision_digest)                       # 1. the digest, before any parsing
    revision = decode_document(revision_bytes, expected_kind=REVISION)                    # 2. supported schema and kind; bounds
    profile_digest = revision.profile
    if expected_profile_digest is not None and expected_profile_digest != profile_digest:
        _fail(IDENTITY_MISMATCH, 'profile', 'the revision names a different profile than expected')
    profile_bytes = profile_lookup(profile_digest)                                        # 3. the referenced profile
    if profile_bytes is None:
        _fail(DOCUMENT_MISSING, 'profile', 'the approved profile document is missing')
    verify_content_digest(profile_bytes, profile_digest)                                  # 4. its digest
    profile = decode_document(profile_bytes, expected_kind=PROFILE)                       # 5. kind, schema, bounds
    check_associations(revision, profile)                                                 # 6, 7. keys and ordinals (ordinals vs cue_count
    structure = song_revision_structure(library, song_id, song_revision_id)               #       were checked at decode); the actual song
    if revision.context.cue_count != structure.cue_count:                                 # 8. declared cue count
        _fail(STRUCTURE_MISMATCH, 'context.cue_count', 'the declared cue count differs from the song revision')
    if revision.context.structure != structure.digest:                                    # 9. portable structure
        _fail(STRUCTURE_MISMATCH, 'context.structure', 'approving the same knowledge against a changed song is a NEW approval')
    if logical is not None:                                                               # 10. supplied identity metadata
        if not isinstance(logical, LogicalRevision):
            _fail(INVALID_TYPE, 'logical', 'a LogicalRevision is required')
        if logical.revision_digest != expected_revision_digest or logical.profile_digest != profile_digest:
            _fail(IDENTITY_MISMATCH, 'logical', 'the logical revision names other documents')
    if pin is not None:
        if not isinstance(pin, PublishedTimingPin):
            _fail(INVALID_TYPE, 'pin', 'a PublishedTimingPin is required')
        if pin.song_id != song_id or pin.revision_digest != expected_revision_digest:
            _fail(IDENTITY_MISMATCH, 'pin', 'the pin names another song or another revision document')
        if logical is not None and pin.revision_id != logical.revision_id:
            _fail(IDENTITY_MISMATCH, 'pin.revision_id', 'the pin and the logical revision differ')
    return VerifiedApprovedRevision(revision, profile, expected_revision_digest, profile_digest, structure)
