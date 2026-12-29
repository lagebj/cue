"""The portable directory archive, format 1 (ADR 0037; V4.3): constants, stable error codes and the STRICT manifest
validator. Everything read from a medium is untrusted: the validator accepts exactly the documented schema, bounds every
collection, and never lets a value from the archive become a path (file names are generated from a validated digest and a
computed index).

Layout of a complete archive (a directory named `<name>`; while it is being written it is `<name>.partial`):

    manifest.json                  the structure and the per-asset chunk lists (below)
    assets/<aa>/<digest>.<NNNNN>   content-addressed chunks of at most 1 GiB; lowercase hex, five-digit index
    COMPLETE                       written last: {"format", "manifest_sha256", "manifest_bytes"}

Manifest (all keys required; unknown keys are refused; `format` is an integer, a NEWER one is refused with
UNSUPPORTED_FORMAT, an older one is restored):

    format, kind ('cue-archive'), profile ('performance' | 'full'),
    export   {id (UUIDv4), created (UTC 'YYYY-MM-DDTHH:MM:SSZ' | null), clock ('reliable' | 'unreliable' | 'unavailable')}
    writer   {application ('cue'), version (text)}
    scope    {kind ('setlist' | 'songs'), setlist_id | null}
    library  the existing logical domain manifest (schema_version 1), self-contained: the exported songs, exactly the
             assets they need, and for a setlist export the setlist; never builds
    songs    [{song_id, label, revision_id, revision_index, assets[]}]  the EXACT revision exported and its closure
    gains    {asset_id: pinned playback gain record}  (a published build's approved gains; may be empty)
    capabilities {required [names], reserved {name: small JSON}}  what playback needs / reserved future metadata, never
             interpreted here and never silently dropped
    creative {name: small JSON}  retained creative material (`full` only; empty for `performance`)
    assets   {digest: {size, chunks[{index, size, sha256}]}}
    receipt  {export_id, profile, songs {song_id: revision_index}, closure[]}  the description the appliance's receipt binds

Dates are informational and never identities. The manifest is never rewritten after completion."""
import re
from dataclasses import dataclass
from types import MappingProxyType

from ..domain import capabilities as CAP
from ..domain import manifest as M
from ..domain import reconstruction as RC
from ..domain.model import Extent, Termination, bad_id
from ..store import errors as E
from . import timing_block as TB

FORMAT = 1                           # the LOWEST format: what a timing-independent export is written as, byte for byte as V4.3 wrote it
FORMAT_TIMING = 2                    # T5 (ADR 0043 section 5): an export that carries timing knowledge, a coverage scope or timing capability provenance
FORMAT_LINEAGE = 3                   # ADR 0046 (D-T6-1): FORMAT_TIMING plus the lineage of a song whose approved revisions have explained gaps. Written ONLY then.
                                     # An older release refuses it as ARCHIVE_UNSUPPORTED_FORMAT ("Update Cue"), never as corruption and never as an ordinary lineage.
TIMING_FORMATS = (FORMAT_TIMING, FORMAT_LINEAGE)
LATEST_FORMAT = FORMAT_LINEAGE       # the newest format this release reads (it reads every format it ever wrote)
KIND = 'cue-archive'
APPLICATION = 'cue'
MANIFEST, COMPLETE, ASSETS, PARTIAL = 'manifest.json', 'COMPLETE', 'assets', '.partial'
PROFILES = ('performance', 'full')
SCOPES = ('setlist', 'songs')
CLOCKS = ('reliable', 'unreliable', 'unavailable')

CHUNK_MAX = 1 << 30                  # ADR 0037: well below the FAT32 file limit (4 GiB - 1)
CHUNK_SIZE = CHUNK_MAX               # THE chunk size: admission, planning and the writer share this one contract (ADR 0043 D2)
FAT32_MAX_FILE = (1 << 32) - 1
BLOCK = 1 << 20                      # streaming block: nothing larger is ever buffered

# Bounded parsing: a hostile manifest cannot make the parser allocate without limit.
MAX_MANIFEST = 16 << 20
MAX_COMPLETE = 4096
MAX_SONGS = 1024
MAX_ASSETS = 8192
MAX_CHUNKS = 100_000
MAX_ASSET_BYTES = 1 << 42
MAX_TOTAL_BYTES = 1 << 43
MAX_GAINS = MAX_ASSETS
MAX_REQUIRED_CAPABILITIES = 32
MAX_JSON_EXTRA = 64 << 10            # capabilities.reserved and creative, each

_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}')
_SHA = re.compile(r'[0-9a-f]{64}')
_UUID = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}')
_CAP = re.compile(r'[a-z][a-z0-9_]{0,47}')
_CHUNK = re.compile(r'([0-9a-f]{64})\.([0-9]{5})')

# What this release can PLAY. A required capability outside it is reported, never ignored (spec 11.6, V4.3).
PLAYBACK_CAPABILITIES = CAP.PLAYBACK_CAPABILITIES

# Stable codes: refusals of archive validation and of export.
UNSUPPORTED_FORMAT = 'ARCHIVE_UNSUPPORTED_FORMAT'
NOT_AN_ARCHIVE = 'NOT_AN_ARCHIVE'
INCOMPLETE = 'ARCHIVE_INCOMPLETE'
MANIFEST_TOO_LARGE = 'MANIFEST_TOO_LARGE'
MANIFEST_INVALID = 'MANIFEST_INVALID'
MANIFEST_MISMATCH = 'MANIFEST_DIGEST_MISMATCH'
UNSAFE_ENTRY = 'UNSAFE_ENTRY'
UNEXPECTED_ENTRY = 'UNEXPECTED_ENTRY'
CHUNK_MISSING = 'CHUNK_MISSING'
CHUNK_CORRUPT = 'CHUNK_CORRUPT'
ASSET_CORRUPT = 'ASSET_CORRUPT'
LIMIT_EXCEEDED = 'ARCHIVE_LIMIT_EXCEEDED'
DEPENDENCY_MISSING = 'DEPENDENCY_MISSING'
MEDIA_CHANGED = 'MEDIA_CHANGED'
NAME_EXISTS = 'NAME_EXISTS'
BAD_NAME = 'BAD_ARCHIVE_NAME'
TARGET_INSUFFICIENT = 'TARGET_INSUFFICIENT'
TARGET_FULL = 'TARGET_FULL'
TARGET_REMOVED = 'TARGET_REMOVED'
TARGET_NOT_WRITABLE = 'TARGET_NOT_WRITABLE'
SOURCE_CORRUPT = 'SOURCE_CORRUPT'
SOURCE_MISSING = 'SOURCE_MISSING'
CANCELLED = 'CANCELLED'
VERIFICATION_FAILED = 'VERIFICATION_FAILED'
SYNC_FAILED = 'SYNC_FAILED'
ARCHIVE_CHANGED = 'ARCHIVE_CHANGED'     # the archive is not, at the completion boundary, the one that was verified
IO_FAILED = 'IO_FAILED'


class ArchiveError(Exception):
    """`code` is stable; `stage` says how far the operation got; `detail` is bounded, never audio, never a raw path.
    `uncertain` is True only when the archive may be complete but its durability could not be confirmed."""

    def __init__(self, code: str, message: str = '', detail=None, *, stage: str = '', uncertain: bool = False,
                 partial: str | None = None):
        self.code, self.message, self.detail = code, message or code, dict(detail or {})
        self.stage, self.uncertain, self.partial = stage, uncertain, partial
        super().__init__(f'{code}: {self.message}')


def bad(code: str, msg: str, **detail) -> ArchiveError:
    return ArchiveError(code, msg, detail)


def valid_name(name) -> bool:
    return isinstance(name, str) and bool(_NAME.fullmatch(name)) and not name.endswith(PARTIAL) and '..' not in name


def chunk_name(digest: str, index: int) -> str:
    return f'{digest}.{index:05d}'


def chunk_relpath(digest: str, index: int) -> tuple:
    """Generated, never read from an archive: ('assets', '<aa>', '<digest>.<NNNNN>')."""
    if not _SHA.fullmatch(digest) or not 0 <= index < MAX_CHUNKS:
        raise bad(UNSAFE_ENTRY, 'a chunk path cannot be generated from this identity')
    return (ASSETS, digest[:2], chunk_name(digest, index))


@dataclass(frozen=True)
class SongOut:
    song_id: str
    label: str
    revision_id: str
    revision_index: int
    assets: tuple                # digests, sorted: the closure of this song under the profile


@dataclass(frozen=True)
class BuildInfo:
    """The identity of the immutable published build an archive was exported from: what a restore needs to re-create it
    exactly (the pinned gains travel in `Manifest.gains`, the capability metadata in required/reserved)."""
    build_id: str
    setlist_id: str
    library_generation: int
    policy: dict                 # {enabled, revision, target_lufs, true_peak_ceiling_dbtp}
    entries: tuple               # ((song_id, revision_id), ...) in setlist order: the EXACT revisions pinned
    # format 2 only (T5 F02): the capability semantics of THIS immutable performance, kept apart from the archive-level `capabilities` (which also
    # account for the working material of a Full archive and for the restoration of timing knowledge). None in a format 1 archive, whose
    # `capabilities.required` is the performance's own.
    required: tuple | None = None
    stated: tuple | None = None
    reserved: object = None      # format 2 only (F07): the published performance's OWN opaque reserved metadata, apart from the archive aggregate


@dataclass(frozen=True)
class Manifest:
    profile: str
    export_id: str
    created: str | None
    clock: str
    version: str
    scope: str
    setlist_id: str | None
    library: object              # cue.domain.model.Library
    songs: tuple                 # SongOut
    gains: object
    required: tuple
    reserved: object
    creative: object
    assets: object               # digest -> {'size': int, 'chunks': tuple[(index, size, sha256)]}
    receipt: object
    build: object = None         # BuildInfo when the export is of a PUBLISHED BUILD (F03), else None
    format: int = 1              # the manifest's own format (1: no timing; 2: the `timing`, `coverage` and `capabilities.stated` of T5)
    timing: object = None        # `reconstruction.ExportTiming` (format 2 only): the records, the pins, the coverage scope and the stated names
    stated: tuple = ()           # format 2 only: the capability names STATED or INHERITED (the rest of `required` is derived)

    @property
    def total_bytes(self) -> int:
        return sum(a['size'] for a in self.assets.values())

    @property
    def chunk_count(self) -> int:
        return sum(len(a['chunks']) for a in self.assets.values())

    @property
    def closure(self) -> tuple:
        return tuple(sorted(self.assets))


def _nat(v):
    return type(v) is int and v >= 0


def _text(v, n):
    return isinstance(v, str) and 0 < len(v) <= n and v.isprintable()


def _exact(doc, keys, what):
    if not isinstance(doc, dict) or set(doc) != set(keys):
        raise bad(MANIFEST_INVALID, f'{what} has unexpected or missing fields')


def _small_json(v, budget, depth=0):
    """Bounded generic JSON (shared with the durable store); an invalid structure is a manifest error."""
    try:
        return CAP.small_json(v, budget, depth)
    except (ValueError, RecursionError) as e:
        raise bad(MANIFEST_INVALID, f'a reserved structure is invalid: {e}') from None


def _date(v):
    return v is None or (isinstance(v, str) and len(v) == 20 and v[4] == v[7] == '-' and v[10] == 'T' and v[-1] == 'Z'
                         and v[:4].isdigit() and v[5:7].isdigit() and v[8:10].isdigit())


_GAIN_KEYS = frozenset(('state', 'gain_db', 'digest', 'policy_revision', 'target_lufs', 'ceiling_dbtp', 'lufs',
                        'true_peak_dbtp', 'true_peak_bound_dbtp', 'method', 'tool'))


def song_closure(library, song_id: str, profile: str) -> tuple:
    """The digests a song needs under `profile`: its published revisions (playback), and for `full` its draft too."""
    by_id = {a.asset_id: a.digest.value for a in library.assets}
    s = library.song(song_id)
    cues = [c for r in s.revisions for c in r.cues]
    if profile == 'full' and s.draft is not None:
        cues += list(s.draft.cues)
    return tuple(sorted({by_id[l.asset_id] for c in cues for l in c.layers}))


def required_capabilities(library) -> tuple:
    """What PLAYBACK of the exported revisions needs beyond a legacy cue (derived from the content)."""
    return CAP.required_for_library(library)


def validate_manifest(doc) -> Manifest:
    """Strict validation of a parsed manifest. Raises ArchiveError (UNSUPPORTED_FORMAT for a newer format,
    MANIFEST_INVALID, LIMIT_EXCEEDED or DEPENDENCY_MISSING otherwise). Nothing here touches a filesystem."""
    if not isinstance(doc, dict):
        raise bad(MANIFEST_INVALID, 'the manifest is not an object')
    f = doc.get('format')
    if type(f) is not int:
        raise bad(MANIFEST_INVALID, 'the manifest has no format version')
    if f > LATEST_FORMAT:
        raise bad(UNSUPPORTED_FORMAT, f'this archive is format {f}; this release understands format {LATEST_FORMAT}. '
                  'Update Cue to restore it; nothing was read further', found=f, supported=LATEST_FORMAT)
    if f < 1:
        raise bad(MANIFEST_INVALID, 'an unsupported format version')
    _exact(doc, ('format', 'kind', 'profile', 'export', 'writer', 'scope', 'library', 'songs', 'gains', 'capabilities',
                 'creative', 'assets', 'receipt', 'build') + (('timing', 'coverage') if f in TIMING_FORMATS else ()), 'the manifest')
    if doc['kind'] != KIND or doc['profile'] not in PROFILES:
        raise bad(MANIFEST_INVALID, 'the manifest is not a Cue archive manifest of a known profile')
    profile = doc['profile']
    e = doc['export']
    _exact(e, ('id', 'created', 'clock'), 'the export block')
    if not (isinstance(e['id'], str) and _UUID.fullmatch(e['id'])) or not _date(e['created']) or e['clock'] not in CLOCKS:
        raise bad(MANIFEST_INVALID, 'the export block is invalid')
    w = doc['writer']
    _exact(w, ('application', 'version'), 'the writer block')
    if w['application'] != APPLICATION or not _text(w['version'], 32):
        raise bad(MANIFEST_INVALID, 'the writer block is invalid')
    sc = doc['scope']
    _exact(sc, ('kind', 'setlist_id'), 'the scope block')
    if sc['kind'] not in SCOPES or (sc['kind'] == 'setlist') != (sc['setlist_id'] is not None) \
            or (sc['setlist_id'] is not None and bad_id(sc['setlist_id'])):
        raise bad(MANIFEST_INVALID, 'the scope block is invalid')
    # --- the structure: the existing domain manifest, validated by the existing domain validator -----------------------
    try:
        loaded = M.load_manifest(doc['library'])
    except M.ManifestError as ex:
        raise bad(MANIFEST_INVALID, 'the embedded library is invalid',
                  violations=[f'{v.code} {v.path}' for v in ex.violations][:6]) from ex
    lib = loaded.library
    if loaded.builds:
        raise bad(MANIFEST_INVALID, 'an archive library must not embed builds')
    if len(lib.songs) > MAX_SONGS or len(lib.assets) > MAX_ASSETS:
        raise bad(LIMIT_EXCEEDED, 'the archive names more songs or assets than a restore accepts')
    songs_doc = doc['songs']
    if not isinstance(songs_doc, list) or len(songs_doc) != len(lib.songs) or not songs_doc:
        raise bad(MANIFEST_INVALID, 'the song list does not match the embedded library')
    t_songs, t_pins, t_scope = {}, (), None
    if f in TIMING_FORMATS:            # T5: the timing block and the coverage scope, strictly, BEFORE any dependency is trusted
        try:
            t_songs, t_pins = TB.parse(doc['timing'], profile)
            t_scope = TB.parse_coverage(doc['coverage'], profile)
            if (f == FORMAT_LINEAGE) != any(getattr(x, 'lineage', None) is not None for x in t_songs.values()):
                raise bad(MANIFEST_INVALID, 'the archive format does not match the revision lineage it carries')
        except TB.BlockError as ex:
            raise bad(MANIFEST_INVALID, str(ex)) from None
        no_timing_songs = not t_songs
        if profile == 'performance' and not t_pins:
            raise bad(MANIFEST_INVALID, 'a Performance archive carries timing only as the pins of its published build')
        if profile == 'full' and t_pins and doc['build'] is None:
            raise bad(MANIFEST_INVALID, 'pins belong to a published build')
        if profile == 'full' and t_scope is None:
            raise bad(MANIFEST_INVALID, 'a Full archive declares its playback coverage scope')
        if any(s_ not in {x['song_id'] for x in songs_doc} for s_ in t_songs):
            raise bad(DEPENDENCY_MISSING, 'timing records name a song the archive does not hold')
    songs, seen = [], set()
    for i, s in enumerate(songs_doc):
        _exact(s, ('song_id', 'label', 'revision_id', 'revision_index', 'assets'), f'songs[{i}]')
        sid = s['song_id']
        if bad_id(sid) or sid in seen or not _text(s['label'], 200) or bad_id(s['revision_id']) \
                or not _nat(s['revision_index']) or s['revision_index'] < 1:
            raise bad(MANIFEST_INVALID, f'songs[{i}] is invalid')
        seen.add(sid)
        try:
            song = lib.song(sid)
        except KeyError:
            raise bad(DEPENDENCY_MISSING, f'songs[{i}] names a song the library does not hold') from None
        # `revision_index` is the exporter's own count of published revisions (what its receipt binds). A full archive
        # carries them all, so it must agree; a performance archive carries only the exported one.
        if len(song.revisions) < 1 or song.revisions[-1].revision_id != s['revision_id'] \
                or (profile == 'full' and s['revision_index'] != len(song.revisions)):
            raise bad(MANIFEST_INVALID, f'songs[{i}] does not name the latest published revision of the library')
        if profile == 'performance' and (song.draft is not None or len(song.revisions) != 1):
            raise bad(MANIFEST_INVALID, 'a performance archive holds exactly the exported revision and no draft')
        want = song_closure(lib, sid, profile)
        if f in TIMING_FORMATS and sid in t_songs:
            want = tuple(sorted(set(want) | set(t_songs[sid].digests())))      # the timing documents are ordinary assets of THEIR song
        if s['assets'] != list(want):
            raise bad(DEPENDENCY_MISSING, f'songs[{i}] does not list exactly its dependency closure')
        songs.append(SongOut(sid, s['label'], s['revision_id'], s['revision_index'], want))
    closure = sorted({d for s in songs for d in s.assets})
    for sl in lib.setlists:
        if sc['kind'] != 'setlist' or sl.setlist_id != sc['setlist_id']:
            raise bad(MANIFEST_INVALID, 'the library holds a setlist the scope does not name')
        if any(x not in seen for x in sl.songs):
            raise bad(DEPENDENCY_MISSING, 'the setlist names a song the archive does not hold')
    if sc['kind'] == 'setlist' and len(lib.setlists) != 1:
        raise bad(MANIFEST_INVALID, 'a setlist archive holds exactly that setlist')
    # --- the published build the export came from (F03) ---------------------------------------------------------------------
    build = _validate_build_block(doc['build'], sc, lib, f)
    # --- gains, capabilities, creative ----------------------------------------------------------------------------------
    gains = doc['gains']
    if not isinstance(gains, dict) or len(gains) > MAX_GAINS:
        raise bad(MANIFEST_INVALID, 'the gains block is invalid')
    by_digest = {a.asset_id: a.digest.value for a in lib.assets}
    for aid, g in gains.items():
        if aid not in by_digest or not isinstance(g, dict) or set(g) != _GAIN_KEYS or g['digest'] != by_digest[aid]:
            raise bad(MANIFEST_INVALID, 'a pinned gain does not belong to an exported asset')
        for k, v in g.items():
            if not (v is None or isinstance(v, (str, int, float)) and not isinstance(v, bool)):
                raise bad(MANIFEST_INVALID, 'a pinned gain holds an unsupported value')
            if isinstance(v, str) and len(v) > 128:
                raise bad(MANIFEST_INVALID, 'a pinned gain text is too long')
            if isinstance(v, float) and (v != v or v in (float('inf'), float('-inf'))):
                raise bad(MANIFEST_INVALID, 'a pinned gain is not finite')
    if build is None and gains:
        raise bad(MANIFEST_INVALID, 'pinned gains belong to a published build and this archive names none')
    if build is not None:
        _validate_build_gains(build, gains, lib)
    cap = doc['capabilities']
    _exact(cap, ('required', 'reserved') + (('stated', 'songs') if f in TIMING_FORMATS else ()), 'the capabilities block')
    req = cap['required']
    if not isinstance(req, list) or not 1 <= len(req) <= MAX_REQUIRED_CAPABILITIES or req != sorted(set(req)) \
            or not all(isinstance(c, str) and _CAP.fullmatch(c) for c in req):
        raise bad(MANIFEST_INVALID, 'the required capabilities are invalid')
    if not isinstance(cap['reserved'], dict) or not all(isinstance(k, str) and _CAP.fullmatch(k) for k in cap['reserved']):
        raise bad(MANIFEST_INVALID, 'the reserved capabilities are invalid')
    _small_json(cap['reserved'], MAX_JSON_EXTRA)
    if build is not None:
        need = set(CAP.required_for_revisions(lib.song(sid).revision(rid) for sid, rid in build.entries))
        if not need - {'legacy_cue'} <= set(req):
            raise bad(MANIFEST_INVALID, 'the required capabilities state less than the pinned revisions need')
    stated = ()
    if f in TIMING_FORMATS:
        # D-T4-2: the two reasons for a requirement are kept apart and must account for it EXACTLY: what is stated or inherited, what the exported
        # content derives and what the timing dependency derives (`adaptive_timing`, only because timing content exists)
        stated = cap['stated']
        if not CAP.valid_names(stated, 0):
            raise bad(MANIFEST_INVALID, 'the stated capability provenance is invalid')
        derived = set(CAP.required_for_library(lib)) | {CAP.ADAPTIVE_TIMING}
        if set(req) - {'legacy_cue'} != (set(stated) | derived) - {'legacy_cue'}:
            raise bad(MANIFEST_INVALID, 'the stated capability provenance does not account for the required capabilities')
    if f in TIMING_FORMATS and build is not None:
        if not set(build.required) - {'legacy_cue'} <= set(req) or not set(build.stated) <= set(stated):
            raise bad(MANIFEST_INVALID, 'the performance requires more than the archive that carries it states')
        if any(k not in cap['reserved'] or cap['reserved'][k] != v for k, v in build.reserved.items()):
            raise bad(MANIFEST_INVALID, 'the performance carries reserved metadata the archive does not state')
    song_prov = {}
    if f in TIMING_FORMATS:
        sp = cap['songs']
        if not isinstance(sp, dict) or len(sp) > MAX_SONGS or (profile == 'performance' and sp) or list(sp) != sorted(sp):
            raise bad(MANIFEST_INVALID, 'the song-level capability provenance is invalid')
        in_archive = {x.song_id for x in songs}
        for sid, rec in sp.items():
            _exact(rec, ('required', 'reserved'), 'a song provenance')
            names, rsv = rec['required'], rec['reserved']
            if sid not in in_archive or not CAP.valid_names(names, 0) or not isinstance(rsv, dict) or not (names or rsv) \
                    or not all(isinstance(k, str) and _CAP.fullmatch(k) for k in rsv):
                raise bad(MANIFEST_INVALID, 'a song provenance is invalid or names a song the archive does not hold')
            _small_json(rsv, MAX_JSON_EXTRA)
            if not set(names) <= set(stated) or any(k not in cap['reserved'] or cap['reserved'][k] != v for k, v in rsv.items()):
                raise bad(MANIFEST_INVALID, 'a song provenance states more than the archive aggregate accounts for')
            song_prov[sid] = (tuple(names), MappingProxyType(dict(rsv)))
        # F13: a format 2 archive with no timing content is also the representation of a published performance whose semantics differ from what the
        # archive as a whole requires (the one list of format 1 cannot state both); `archive.writer.build_semantics_differ` is that decision
        separate = profile == 'full' and build is not None and (set(req) != set(build.required) or dict(cap['reserved']) != dict(build.reserved or {}))
        if no_timing_songs and not song_prov and not separate:
            raise bad(MANIFEST_INVALID, 'a format 2 archive carries timing records or song-level provenance; an export without them is written as format 1')
    cr = doc['creative']
    if not isinstance(cr, dict) or not all(isinstance(k, str) and _CAP.fullmatch(k) for k in cr):
        raise bad(MANIFEST_INVALID, 'the creative block is invalid')
    if profile == 'performance' and cr:
        raise bad(MANIFEST_INVALID, 'a performance archive holds no creative working data')
    _small_json(cr, MAX_JSON_EXTRA)
    # --- assets and chunks ------------------------------------------------------------------------------------------------
    ad = doc['assets']
    if not isinstance(ad, dict) or len(ad) > MAX_ASSETS:
        raise bad(LIMIT_EXCEEDED, 'the archive names more assets than a restore accepts')
    if sorted(ad) != closure:
        raise bad(DEPENDENCY_MISSING, 'the asset table does not match the dependency closure of the songs')
    assets, chunks_total, bytes_total = {}, 0, 0
    for d, a in ad.items():
        _exact(a, ('size', 'chunks'), 'an asset record')
        if not _SHA.fullmatch(d) or not _nat(a['size']) or a['size'] > MAX_ASSET_BYTES or not isinstance(a['chunks'], list):
            raise bad(MANIFEST_INVALID, 'an asset record is invalid')
        got, run = [], 0
        for k, c in enumerate(a['chunks']):
            _exact(c, ('index', 'size', 'sha256'), 'a chunk record')
            if c['index'] != k or not _nat(c['size']) or not 1 <= c['size'] <= CHUNK_MAX or not (
                    isinstance(c['sha256'], str) and _SHA.fullmatch(c['sha256'])):
                raise bad(MANIFEST_INVALID, 'a chunk record is invalid or its indexes are not contiguous')
            run += c['size']
            got.append((c['index'], c['size'], c['sha256']))
        chunks_total += len(got)
        if chunks_total > MAX_CHUNKS:
            raise bad(LIMIT_EXCEEDED, 'the archive holds more chunks than a restore accepts')
        if run != a['size'] or (a['size'] > 0) != bool(got):
            raise bad(MANIFEST_INVALID, 'an asset size does not equal the sum of its chunks')
        bytes_total += a['size']
        if bytes_total > MAX_TOTAL_BYTES:
            raise bad(LIMIT_EXCEEDED, 'the archive is larger than a restore accepts')
        assets[d] = {'size': a['size'], 'chunks': tuple(got)}
    rc = doc['receipt']
    _exact(rc, ('export_id', 'profile', 'songs', 'closure'), 'the receipt description')
    if (rc['export_id'] != e['id'] or rc['profile'] != profile or rc['closure'] != closure
            or rc['songs'] != {s.song_id: s.revision_index for s in songs}):
        raise bad(MANIFEST_INVALID, 'the receipt description does not match the archive')
    timing = None
    if f in TIMING_FORMATS:
        timing = RC.ExportTiming(MappingProxyType(dict(t_songs)), t_pins, tuple(stated), t_scope, MappingProxyType(song_prov))
        _validate_timing(profile, timing, lib, songs, req, build, cap['reserved'])
    return Manifest(profile, e['id'], e['created'], e['clock'], w['version'], sc['kind'], sc['setlist_id'], lib,
                    tuple(songs), MappingProxyType({k: dict(v) for k, v in gains.items()}), tuple(req),
                    MappingProxyType(dict(cap['reserved'])), MappingProxyType(dict(cr)), MappingProxyType(assets),
                    MappingProxyType({'songs': dict(rc['songs']), 'closure': tuple(rc['closure'])}), build, f, timing, tuple(stated))


def _validate_timing(profile, timing, lib, songs, req, build, reserved=None) -> None:
    """The pure reconstruction validity of a format 2 manifest: the SAME functions the intended source and the reconciliation use
    (`reconstruction.check_closures`, `timing_records.check_export_song`, `role_conflict`, `export_component`), so the archive on a medium and
    the export that was intended can never be judged by two definitions. Nothing here reads a filesystem."""
    from ..store import timing_records as TR
    held = {sid: ts for sid, ts in timing.songs.items() if not ts.empty}
    try:
        for sid, ts in sorted(held.items()):
            TR.check_export_song(ts, sid, profile)
        if TR.role_conflict(TR.TimingCatalog(MappingProxyType(dict(held)))) is not None:
            raise bad(MANIFEST_INVALID, 'one content digest is declared as incompatible timing document kinds')
        if (problem := TR.bounds_problem(TR.TimingCatalog(MappingProxyType(dict(held))))) is not None:
            raise bad(LIMIT_EXCEEDED, 'the timing records exceed a confirmed limit', constraint=problem)
        audio = {x.song_id: set(song_closure(lib, x.song_id, profile)) for x in songs}
        closures = {x.song_id: set(x.assets) for x in songs}
        RC.check_closures(closures, audio, timing)
        if RC.export_component(profile, timing, req, closures, build, reserved) is None:
            raise bad(MANIFEST_INVALID, 'a format 2 archive carries timing content')
        for sid in held:
            if sid not in closures:
                raise bad(DEPENDENCY_MISSING, 'timing records name a song the archive does not hold')
    except RC.TimingIdentityError as ex:
        raise bad(MANIFEST_INVALID, f'the timing facts are inconsistent: {ex}') from None
    except E.StoreError as ex:
        raise bad(MANIFEST_INVALID, f'the timing records are invalid: {ex.message}') from None


def _validate_build_block(b, sc, lib, f=1):
    if b is None:
        return None
    _exact(b, ('build_id', 'setlist_id', 'library_generation', 'policy', 'entries') + (('required', 'stated', 'reserved') if f in TIMING_FORMATS else ()),
           'the build block')
    if sc['kind'] != 'setlist' or b['setlist_id'] != sc['setlist_id'] or not (isinstance(b['build_id'], str)
                                                                              and _UUID.fullmatch(b['build_id'])):
        raise bad(MANIFEST_INVALID, 'the build block does not match the archive scope')
    if not _nat(b['library_generation']):
        raise bad(MANIFEST_INVALID, 'the build generation is invalid')
    p = b['policy']
    _exact(p, ('enabled', 'revision', 'target_lufs', 'true_peak_ceiling_dbtp'), 'the build policy')
    num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float('inf')
    if type(p['enabled']) is not bool or not _text(p['revision'], 64) or (
            p['enabled'] and not (num(p['target_lufs']) and num(p['true_peak_ceiling_dbtp']))) or (
            not p['enabled'] and (p['revision'] != 'off' or p['target_lufs'] is not None
                                  or p['true_peak_ceiling_dbtp'] is not None)):
        raise bad(MANIFEST_INVALID, 'the build policy is invalid')
    es = b['entries']
    sl = lib.setlists[0] if len(lib.setlists) == 1 else None
    if sl is None or not isinstance(es, list) or [e[0] if isinstance(e, list) and len(e) == 2 else None for e in es] \
            != list(sl.songs):
        raise bad(MANIFEST_INVALID, 'the build entries do not follow the setlist order')
    rows = []
    for sid, rid in es:
        try:
            lib.song(sid).revision(rid)
        except (KeyError, StopIteration):
            raise bad(DEPENDENCY_MISSING, 'a pinned revision is not in the archive') from None
        rows.append((sid, rid))
    req = stated = own_reserved = None
    if f in TIMING_FORMATS:
        req, stated = b['required'], b['stated']
        own_reserved = b['reserved']
        if not isinstance(own_reserved, dict) or not all(isinstance(k, str) and _CAP.fullmatch(k) for k in own_reserved):
            raise bad(MANIFEST_INVALID, 'the reserved metadata of the published performance is invalid')
        _small_json(own_reserved, MAX_JSON_EXTRA)
        for names in (req, stated):
            if not isinstance(names, list) or names != sorted(set(names)) or len(names) > MAX_REQUIRED_CAPABILITIES \
                    or not all(isinstance(c, str) and _CAP.fullmatch(c) for c in names):
                raise bad(MANIFEST_INVALID, 'the capability requirements of the published performance are invalid')
        req, stated = tuple(req), tuple(stated)
        if not req or not set(stated) <= set(req) or not set(CAP.required_for_revisions(lib.song(sid).revision(rid) for sid, rid in rows)) <= set(req):
            raise bad(MANIFEST_INVALID, 'the capability requirements of the published performance state less than its revisions need')
    return BuildInfo(b['build_id'], b['setlist_id'], b['library_generation'], dict(p), tuple(rows), req, stated,
                     None if own_reserved is None else MappingProxyType(dict(own_reserved)))


def _validate_build_gains(build, gains, lib):
    from ..store import schema as SS
    by_id = {a.asset_id: a for a in lib.assets}
    need = set()
    for sid, rid in build.entries:
        need |= {l.asset_id for c in lib.song(sid).revision(rid).cues for l in c.layers}
    if set(gains) != need:
        raise bad(MANIFEST_INVALID, 'the pinned gains do not cover exactly the pinned revisions')
    pol = SS.PinnedPolicy(**build.policy)
    for aid, g in gains.items():
        pg = SS.PinnedGain(aid, **{k: g[k] for k in SS._GAIN_KEYS})
        if SS.gain_problems(pg, pol) or pg.digest != by_id[aid].digest.value:
            raise bad(MANIFEST_INVALID, 'a pinned gain is not valid for its policy or its content')


def unknown_required(m: Manifest) -> tuple:
    """Required playback capabilities this release cannot provide: reported, never ignored, never a reason to refuse the
    restore of the material itself."""
    return tuple(c for c in m.required if c not in PLAYBACK_CAPABILITIES)
