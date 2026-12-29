"""Format 1 of the durable store: strictly validated JSON documents and their immutable in-memory forms (V4.2).

The musical content reuses the existing logical manifest (`cue.domain.manifest`, schema_version 1) unchanged, so there
is one domain schema and one validator (`Library.validate`, `validate_build`); this module adds only what persistence
needs: object sizes and categories, published-build records, pins, retention extensions, the selection and the
transaction intent. Every document carries an integer `format`; every unknown key is refused. A newer format is
UNSUPPORTED (preserved, never rewritten); no older format has ever existed in production, so there is no migration."""
from dataclasses import dataclass, field
from types import MappingProxyType

from .. import normalization as N
from ..domain import capabilities as CAP
from ..domain import manifest as M
from ..domain.model import (Asset, Build, ContentDigest, Library, Setlist, Song, bad_id)
from . import errors as E
from . import fsio
from . import timing_records as TR
from .layout import BUILD_FORMAT_TIMING, CATALOG_FORMAT_LINEAGE, CATALOG_FORMAT_TIMING, FORMAT, RESERVED_KINDS, TIMING_CATEGORY, is_category, is_sha, is_uuid

MIGRATIONS: dict = {}       # {from_format: callable} - empty: no durable V2 format other than 1 has ever existed
GAIN_STATES = ('disabled', 'applied', 'unity', 'bypassed')   # the playable states of cue.normalization


def _corrupt(msg, **detail):
    return E.StoreError(E.STORE_CORRUPT, msg, detail)


def _exact(doc, keys, what, optional=()):
    if not isinstance(doc, dict):
        raise _corrupt(f'{what} is not an object')
    extra = set(doc) - set(keys) - set(optional)
    missing = set(keys) - set(doc)
    if extra or missing:
        raise _corrupt(f'{what} has unexpected or missing fields', unexpected=sorted(map(str, extra))[:4],
                       missing=sorted(missing)[:4])


def check_format(doc, what: str, supported: int = FORMAT) -> int:
    """The document's format, which must be understood by this release (`supported` is the highest format of THAT document
    kind: 1 everywhere except the catalog, which may be 2 once the explicit timing transition has been made)."""
    f = doc.get('format') if isinstance(doc, dict) else None
    if type(f) is not int:
        raise _corrupt(f'{what} has no format version')
    if f > supported:
        raise E.StoreError(E.UNSUPPORTED_FORMAT, f'{what} is format {f}; this release understands format {supported}. '
                           'Update Cue; the data is preserved unchanged', {'found': f, 'supported': supported})
    if f < FORMAT and f not in MIGRATIONS:
        raise E.StoreError(E.UNSUPPORTED_FORMAT, f'{what} has format {f} and no migration exists', {'found': f})
    return f


# -- catalog -------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class ObjectInfo:
    size: int
    category: str


@dataclass(frozen=True)
class BuildRecord:
    build_id: str
    setlist_id: str
    manifest_sha256: str
    manifest_bytes: int
    library_generation: int
    digests: tuple


@dataclass(frozen=True)
class Catalog:
    store_id: str
    generation: int
    library: Library
    objects: object                    # Mapping[digest, ObjectInfo]
    builds: tuple = ()
    pins: tuple = ()
    extensions: object = field(default_factory=lambda: MappingProxyType({}))   # kind -> id -> tuple of digests
    timing: TR.TimingCatalog | None = None     # None: format 1 (timing never enabled); a TimingCatalog (possibly empty): format 2, for ever

    def build(self, build_id: str) -> BuildRecord | None:
        return next((b for b in self.builds if b.build_id == build_id), None)


def library_digests(lib: Library) -> set:
    return {a.digest.value for a in lib.assets}


def extension_digests(ext) -> set:
    return {d for ids in ext.values() for ds in ids.values() for d in ds}


def timing_digests(cat: Catalog) -> set:
    return cat.timing.digests() if cat.timing is not None else set()


def root_digests(cat: Catalog) -> set:
    out = library_digests(cat.library) | set(cat.pins) | extension_digests(cat.extensions) | timing_digests(cat)
    for b in cat.builds:
        out |= set(b.digests)
    return out


def empty_catalog(store_id: str) -> Catalog:
    return Catalog(store_id, 0, Library(), MappingProxyType({}), (), (), MappingProxyType({}))


def encode_catalog(cat: Catalog) -> bytes:
    doc = {
        'format': FORMAT if cat.timing is None else (CATALOG_FORMAT_LINEAGE if any(s.lineage is not None for s in cat.timing.songs.values())
                                                     else CATALOG_FORMAT_TIMING), 'kind': 'catalog', 'store_id': cat.store_id, 'generation': cat.generation,
        'library': M.dump_manifest(cat.library),
        'objects': {d: {'size': o.size, 'category': o.category} for d, o in sorted(cat.objects.items())},
        'builds': [{'build_id': b.build_id, 'setlist_id': b.setlist_id, 'manifest_sha256': b.manifest_sha256,
                    'manifest_bytes': b.manifest_bytes, 'library_generation': b.library_generation,
                    'digests': list(b.digests)} for b in cat.builds],
        'pins': list(cat.pins),
        'extensions': {k: {i: {'assets': list(ds)} for i, ds in sorted(v.items())}
                       for k, v in sorted(cat.extensions.items())}}
    if cat.timing is not None:
        doc['timing'] = TR.encode(cat.timing)
    return fsio.dumps(doc)


def _natural(v) -> bool:
    return type(v) is int and v >= 0


def decode_catalog(doc: dict, store_id: str) -> Catalog:
    """Validate and freeze. Raises StoreError: UNSUPPORTED_FORMAT for a newer format, STORE_CORRUPT otherwise."""
    fmt = check_format(doc, 'the catalog', CATALOG_FORMAT_LINEAGE)
    has_timing = fmt in (CATALOG_FORMAT_TIMING, CATALOG_FORMAT_LINEAGE)
    _exact(doc, ('format', 'kind', 'store_id', 'generation', 'library', 'objects', 'builds', 'pins', 'extensions')
           + (('timing',) if has_timing else ()), 'the catalog')
    if doc['kind'] != 'catalog' or doc['store_id'] != store_id or not _natural(doc['generation']):
        raise _corrupt('the catalog identity or generation is invalid')
    try:
        loaded = M.load_manifest(doc['library'])
    except M.ManifestError as e:
        raise E.StoreError(E.STORE_CORRUPT, 'the retained library is invalid',
                           {'violations': [f'{v.code} {v.path}' for v in e.violations][:8]}) from e
    if loaded.builds:
        raise _corrupt('the retained library must not embed builds')
    objects = {}
    if not isinstance(doc['objects'], dict):
        raise _corrupt('objects is not an object')
    for d, o in doc['objects'].items():
        _exact(o, ('size', 'category'), 'an object record')
        if not is_sha(d) or not _natural(o['size']) or not is_category(o['category']):
            raise _corrupt('an object record is invalid')
        objects[d] = ObjectInfo(o['size'], o['category'])
    builds, seen = [], set()
    if not isinstance(doc['builds'], list):
        raise _corrupt('builds is not a list')
    for b in doc['builds']:
        _exact(b, ('build_id', 'setlist_id', 'manifest_sha256', 'manifest_bytes', 'library_generation', 'digests'),
               'a build record')
        ds = b['digests']
        if (not is_uuid(b['build_id']) or b['build_id'] in seen or bad_id(b['setlist_id'])
                or not is_sha(b['manifest_sha256']) or not _natural(b['manifest_bytes'])
                or not _natural(b['library_generation']) or b['library_generation'] > doc['generation']
                or not isinstance(ds, list) or not all(is_sha(x) for x in ds) or ds != sorted(set(ds))):
            raise _corrupt('a build record is invalid')
        seen.add(b['build_id'])
        builds.append(BuildRecord(b['build_id'], b['setlist_id'], b['manifest_sha256'], b['manifest_bytes'],
                                  b['library_generation'], tuple(ds)))
    pins = doc['pins']
    if not isinstance(pins, list) or not all(is_sha(x) for x in pins) or pins != sorted(set(pins)):
        raise _corrupt('pins must be a sorted list of distinct digests')
    ext = {}
    if not isinstance(doc['extensions'], dict):
        raise _corrupt('extensions is not an object')
    for kind, ids in doc['extensions'].items():
        if kind not in RESERVED_KINDS or not isinstance(ids, dict):
            raise E.StoreError(E.UNSUPPORTED_FORMAT, 'a retention root of an unknown kind is present; its references '
                               'cannot be understood, so the store refuses to collect', {'kind': str(kind)[:32]})
        sub = {}
        for i, e in ids.items():
            _exact(e, ('assets',), 'an extension record')
            a = e['assets']
            if bad_id(i) or not isinstance(a, list) or not all(is_sha(x) for x in a) or a != sorted(set(a)):
                raise _corrupt('an extension record is invalid')
            sub[i] = tuple(a)
        ext[kind] = MappingProxyType(sub)
    timing = (TR.decode(doc['timing'], doc['generation'], {s.song_id for s in loaded.library.songs})
              if has_timing else None)
    if timing is not None and any(x.lineage is not None for x in timing.songs.values()) != (fmt == CATALOG_FORMAT_LINEAGE):
        raise _corrupt('the catalog format does not match the revision lineage it holds')       # one canonical form: format 3 exactly when a lineage exists
    cat = Catalog(store_id, doc['generation'], loaded.library, MappingProxyType(objects), tuple(builds), tuple(pins),
                  MappingProxyType(ext), timing)
    tdig = timing_digests(cat)
    if any((objects[d].category == TIMING_CATEGORY) != (d in tdig) for d in objects if d in objects):
        raise _corrupt('a timing object is not recorded under the timing category, or another object is')
    if set(objects) != root_digests(cat):
        raise _corrupt('the object records do not match the retained roots (a root names an object with no record, '
                       'or a record has no root)', extra=sorted(set(objects) - root_digests(cat))[:3],
                       missing=sorted(root_digests(cat) - set(objects))[:3])
    return cat


# -- selection ---------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Selection:
    store_id: str
    seq: int = 0
    active: str | None = None
    previous: str | None = None


def encode_selection(s: Selection) -> bytes:
    return fsio.dumps({'format': FORMAT, 'kind': 'selection', 'store_id': s.store_id, 'seq': s.seq,
                       'active': s.active, 'previous': s.previous})


def decode_selection(doc: dict, store_id: str) -> Selection:
    check_format(doc, 'the selection')
    _exact(doc, ('format', 'kind', 'store_id', 'seq', 'active', 'previous'), 'the selection')
    a, p = doc['active'], doc['previous']
    if (doc['kind'] != 'selection' or doc['store_id'] != store_id or not _natural(doc['seq'])
            or not all(x is None or is_uuid(x) for x in (a, p)) or (a is not None and a == p) or (a is None and p)):
        raise E.StoreError(E.STORE_CORRUPT, 'the selection record is invalid')
    return Selection(store_id, doc['seq'], a, p)


# -- transaction intent -------------------------------------------------------------------------------------------
TIMING_INTENT_KINDS = ('observe', 'candidate', 'approve', 'retire', 'discard', 'reset')   # written only under a format 2 catalog
INTENT_KINDS = ('commit', 'publish', 'activate', 'rollback', 'archive', 'export') + TIMING_INTENT_KINDS


@dataclass(frozen=True)
class Intent:
    txn: str
    kind: str
    base_generation: int
    base_seq: int
    digests: tuple = ()          # objects this transaction needs or created: protected until it is resolved
    build_id: str | None = None


def encode_intent(i: Intent, store_id: str) -> bytes:
    return fsio.dumps({'format': CATALOG_FORMAT_TIMING if i.kind in TIMING_INTENT_KINDS else FORMAT, 'kind': 'intent',
                       'store_id': store_id, 'txn': i.txn, 'op': i.kind,
                       'base_generation': i.base_generation, 'base_seq': i.base_seq, 'digests': list(i.digests),
                       'build_id': i.build_id})


def decode_intent(doc: dict, store_id: str) -> Intent:
    fmt = check_format(doc, 'a transaction intent', CATALOG_FORMAT_TIMING)
    _exact(doc, ('format', 'kind', 'store_id', 'txn', 'op', 'base_generation', 'base_seq', 'digests', 'build_id'),
           'a transaction intent')
    if (doc['op'] in TIMING_INTENT_KINDS) != (fmt == CATALOG_FORMAT_TIMING):
        raise _corrupt('a transaction intent names an operation its format does not have')
    ds = doc['digests']
    if (doc['kind'] != 'intent' or doc['store_id'] != store_id or not is_uuid(doc['txn']) or doc['op'] not in INTENT_KINDS
            or not _natural(doc['base_generation']) or not _natural(doc['base_seq'])
            or not isinstance(ds, list) or not all(is_sha(x) for x in ds)
            or not (doc['build_id'] is None or is_uuid(doc['build_id']))):
        raise _corrupt('a transaction intent is invalid')
    return Intent(doc['txn'], doc['op'], doc['base_generation'], doc['base_seq'], tuple(sorted(set(ds))),
                  doc['build_id'])


# -- published builds ----------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class PinnedGain:
    """The approved playback gain of one asset in one published build, with the provenance that produced it. This is
    the build's own fact: it is read back, never recomputed (ADR 0020, ADR 0022)."""
    asset_id: str
    digest: str
    state: str
    gain_db: float
    policy_revision: str
    target_lufs: float | None = None
    ceiling_dbtp: float | None = None
    lufs: float | None = None
    true_peak_dbtp: float | None = None
    true_peak_bound_dbtp: float | None = None
    method: str | None = None
    tool: str | None = None


@dataclass(frozen=True)
class PinnedPolicy:
    enabled: bool
    revision: str
    target_lufs: float | None = None
    true_peak_ceiling_dbtp: float | None = None


@dataclass(frozen=True)
class PinnedRevision:
    """One published timing dependency (ADR 0043 section 6): the exact approved logical revision a song of the build depends on. The
    identity is the existing pin `{song_id, revision_id, revision_digest}`; `profile_digest` completes the immutable closure (the revision
    document commits to the profile, and the catalog's retention digests of this build name both documents without reading either)."""
    song_id: str
    revision_id: str
    revision_digest: str
    profile_digest: str

    def as_document(self) -> dict:
        return {'song_id': self.song_id, 'revision_id': self.revision_id, 'revision_digest': self.revision_digest,
                'profile_digest': self.profile_digest}


_PIN_KEYS = ('song_id', 'revision_id', 'revision_digest', 'profile_digest')


def pin_digests(pins) -> set:
    """The two immutable documents of every pin: retention dependencies of the build that names them."""
    return {d for p in pins for d in (p.revision_digest, p.profile_digest)}


@dataclass(frozen=True)
class PublishedBuild:
    build_id: str
    setlist_id: str
    build: Build
    gains: object                      # Mapping[asset_id, PinnedGain]
    policy: PinnedPolicy
    objects: object                    # Mapping[digest, size]
    library_generation: int
    manifest_sha256: str = ''
    manifest_bytes: int = 0
    snapshot: object = None            # the self-contained Library the build was written with (labels, setlist as published)
    required: tuple = ('legacy_cue',)  # playback capabilities it needs; a stated capability is never dropped (F03)
    reserved: object = None            # reserved capability metadata, opaque, preserved; Mapping[str, json]
    pins: tuple = ()                   # PinnedRevision, sorted by song; non-empty only in a format 2 build (T3); `required` then names adaptive_timing
    stated: tuple = ()                 # format 2 only: the names STATED or INHERITED as provenance (as opposed to derived from content or pins)

    def gain_for(self, asset_id: str) -> PinnedGain:
        return self.gains[asset_id]


_GAIN_KEYS = ('state', 'gain_db', 'digest', 'policy_revision', 'target_lufs', 'ceiling_dbtp', 'lufs', 'true_peak_dbtp',
              'true_peak_bound_dbtp', 'method', 'tool')


def gain_problems(g: PinnedGain, policy: PinnedPolicy) -> list:
    out = []
    num = N.is_number
    if g.state not in GAIN_STATES:
        return ['state']
    if not num(g.gain_db) or g.gain_db > 0 or g.gain_db < N.MAX_GAIN_DB:
        out.append('gain')
    if (g.state == 'applied') != (num(g.gain_db) and g.gain_db < 0):
        out.append('gain/state')
    if g.state in ('disabled', 'unity', 'bypassed') and num(g.gain_db) and g.gain_db != 0:
        out.append('gain/state')
    if not is_sha(g.digest) or not isinstance(g.policy_revision, str) or not g.policy_revision:
        out.append('identity')
    measured = (g.lufs, g.true_peak_dbtp, g.true_peak_bound_dbtp, g.target_lufs, g.ceiling_dbtp)
    if g.state in ('applied', 'unity'):
        if not all(num(x) for x in measured) or not all(isinstance(x, str) and x for x in (g.method, g.tool)):
            out.append('provenance')
    elif any(x is not None for x in measured + (g.method, g.tool)):
        out.append('provenance')
    if policy.enabled is not (g.state != 'disabled'):
        out.append('policy')
    elif policy.enabled and g.policy_revision != policy.revision:
        out.append('policy_revision')
    return out


def encode_build(pb: PublishedBuild, store_id: str, library: Library) -> bytes:
    """`library` is the snapshot (only the pinned revisions, the closure assets, the setlist) the build was resolved
    from; the domain manifest dumper proves the build is reconstructible from it."""
    doc = {
        'format': BUILD_FORMAT_TIMING if pb.pins else FORMAT, 'kind': 'build', 'store_id': store_id, 'build_id': pb.build_id, 'setlist_id': pb.setlist_id,
        'library_generation': pb.library_generation,
        'manifest': M.dump_manifest(library, (pb.build,)),
        'objects': {d: n for d, n in sorted(pb.objects.items())},
        'policy': {'enabled': pb.policy.enabled, 'revision': pb.policy.revision, 'target_lufs': pb.policy.target_lufs,
                   'true_peak_ceiling_dbtp': pb.policy.true_peak_ceiling_dbtp},
        'gains': {a: {k: getattr(g, k) for k in _GAIN_KEYS} for a, g in sorted(pb.gains.items())},
        'capabilities': {'required': list(pb.required), 'reserved': dict(pb.reserved or {})}}
    if pb.pins:                                    # lowest compatible format: a build without a pin is byte-identical to format 1
        doc['capabilities']['stated'] = list(pb.stated)      # why a name is required: derived from content or pins, or stated or inherited
        doc['timing'] = {'pins': [p.as_document() for p in pb.pins]}
    return fsio.dumps(doc)


def decode_build(doc: dict, store_id: str, build_id: str) -> PublishedBuild:
    fmt = check_format(doc, 'a published build', BUILD_FORMAT_TIMING)
    _exact(doc, ('format', 'kind', 'store_id', 'build_id', 'setlist_id', 'library_generation', 'manifest', 'objects',
                 'policy', 'gains', 'capabilities') + (('timing',) if fmt == BUILD_FORMAT_TIMING else ()), 'a published build')
    if (doc['kind'] != 'build' or doc['store_id'] != store_id or doc['build_id'] != build_id
            or not _natural(doc['library_generation'])):
        raise _corrupt('the published build identity is invalid')
    try:
        loaded = M.load_manifest(doc['manifest'])
    except M.ManifestError as e:
        raise E.StoreError(E.STORE_CORRUPT, 'the published build manifest is invalid',
                           {'violations': [f'{v.code} {v.path}' for v in e.violations][:8]}) from e
    if len(loaded.builds) != 1 or loaded.builds[0].build_id != build_id or loaded.builds[0].setlist_id != doc['setlist_id']:
        raise _corrupt('the manifest does not hold exactly this build')
    build = loaded.builds[0]
    p = doc['policy']
    _exact(p, ('enabled', 'revision', 'target_lufs', 'true_peak_ceiling_dbtp'), 'the pinned policy')
    policy = PinnedPolicy(p['enabled'], p['revision'], p['target_lufs'], p['true_peak_ceiling_dbtp'])
    if (type(policy.enabled) is not bool or not isinstance(policy.revision, str) or not policy.revision
            or (not policy.enabled and (policy.revision != 'off' or policy.target_lufs is not None
                                        or policy.true_peak_ceiling_dbtp is not None))
            or (policy.enabled and not (N.is_number(policy.target_lufs) and N.is_number(policy.true_peak_ceiling_dbtp)))):
        raise _corrupt('the pinned policy is invalid')
    needed = {a.asset_id: a for a in build.assets}
    gains = {}
    if not isinstance(doc['gains'], dict) or set(doc['gains']) != set(needed):
        raise _corrupt('the pinned gains do not cover exactly the build closure')
    for aid, g in doc['gains'].items():
        _exact(g, _GAIN_KEYS, 'a pinned gain')
        pg = PinnedGain(aid, **{k: g[k] for k in _GAIN_KEYS})
        bad = gain_problems(pg, policy)
        if bad or pg.digest != needed[aid].digest.value:
            raise _corrupt('a pinned gain is invalid or belongs to other content', fields=bad[:3])
        gains[aid] = pg
    objs = doc['objects']
    want = {a.digest.value for a in build.assets}
    if (not isinstance(objs, dict) or set(objs) != want or not all(_natural(n) for n in objs.values())):
        raise _corrupt('the object list does not match the build closure')
    cap = doc['capabilities']
    _exact(cap, ('required', 'reserved') + (('stated',) if fmt == BUILD_FORMAT_TIMING else ()), 'the build capabilities')
    pins = _decode_pins(doc['timing'], build) if fmt == BUILD_FORMAT_TIMING else ()
    derived = set(CAP.required_for_revisions(e.revision for e in build.entries)) | set(CAP.required_for_pins(pins))
    if not CAP.valid_capabilities(cap['required'], cap['reserved']) or not derived - {'legacy_cue'} <= set(cap['required']):
        raise _corrupt('the build capabilities are invalid or state less than the content needs')
    stated = ()
    if fmt == BUILD_FORMAT_TIMING:        # the two reasons for a requirement are both kept, and they must account for it exactly
        stated = cap['stated']
        if (not isinstance(stated, list) or not CAP.valid_names(stated, 0)
                or set(cap['required']) != set(stated) | derived):
            raise _corrupt('the stated capability provenance is invalid or does not account for the required capabilities')
        stated = tuple(stated)
    return PublishedBuild(build_id, doc['setlist_id'], build, MappingProxyType(gains), policy,
                          MappingProxyType(dict(objs)), doc['library_generation'], '', 0, loaded.library,
                          tuple(cap['required']), MappingProxyType(dict(cap['reserved'])), pins, stated)


def _decode_pins(t, build: Build) -> tuple:
    """The `timing` block of a format 2 build, strictly: exactly `pins`, at least one, one per song of the build, in song order, every
    identity well formed. A format 2 build without a pin, an unknown key or a pin of a song the build does not hold is corruption."""
    _exact(t, ('pins',), 'the build timing block')
    raw = t['pins']
    if not isinstance(raw, list) or not raw:
        raise _corrupt('a format 2 build carries at least one timing pin')
    songs = {e.song_id for e in build.entries}
    out = []
    for p in raw:
        _exact(p, _PIN_KEYS, 'a timing pin')
        if (not isinstance(p['song_id'], str) or bad_id(p['song_id']) or p['song_id'] not in songs or not is_uuid(p['revision_id'])
                or not is_sha(p['revision_digest']) or not is_sha(p['profile_digest']) or p['revision_digest'] == p['profile_digest']):
            raise _corrupt('a timing pin is invalid or names a song the build does not hold')
        out.append(PinnedRevision(p['song_id'], p['revision_id'], p['revision_digest'], p['profile_digest']))
    if [p.song_id for p in out] != sorted({p.song_id for p in out}):
        raise _corrupt('timing pins are duplicated or not in canonical song order')
    return tuple(out)


def snapshot_library(library: Library, build: Build) -> Library:
    """The self-contained library a published build is written with: the pinned revisions only, exactly the closure
    assets, and the setlist as it was (a later rename or edit can never alter it)."""
    songs, seen = [], set()
    for e in build.entries:
        if e.song_id not in seen:
            seen.add(e.song_id)
            s = library.song(e.song_id)
            songs.append(Song(s.song_id, s.label, (e.revision,), None))
    sl = library.setlist(build.setlist_id)
    return Library(tuple(build.assets), tuple(songs), (Setlist(sl.setlist_id, sl.label, tuple(sl.songs)),))
