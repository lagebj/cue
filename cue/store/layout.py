"""Store layout, format version and identity syntax (ADR 0036; docs/STORAGE.md "Durable store").

Format 1 layout under the managed root:

    CUE-STORE      ownership marker (written LAST on initialisation; its absence means "not initialised")
    lock           flock: one owner process
    catalog.json   the authoritative retained library (atomically replaced; one rename is the commit)
    selection.json active and previous selected build (atomically replaced)
    objects/<sha256>          immutable content-addressed assets
    builds/<uuid>.json        immutable published build manifests (written once)
    pending/<uuid>.json       transaction intents (protect their digests, tell recovery what was in flight)
    staging/<uuid>/           transaction staging (disposable)
    receipts/<uuid>.json      backup receipts, restore records, tombstones (V4.3; bounded history, no retention)

No user-controlled text (titles, filenames, domain ids) ever becomes a path component: object names are digests,
build and transaction names are store-allocated UUIDv4.
"""
import re
import uuid

from . import errors as E

FORMAT = 1                          # the marker, selection, builds and ordinary intents (and every catalog that carries no timing)
CATALOG_FORMAT_TIMING = 2           # a catalog that carries the `timing` section: reached only by the explicit one-way `enable_timing`
CATALOG_FORMAT_LINEAGE = 3         # ADR 0046: a catalog in which some song's revision lineage has gaps (a revision was removed on purpose). Written ONLY then;
                                   # a store that never removed a revision stays format 1 or 2 byte for byte. An older release refuses it as UNSUPPORTED_FORMAT
                                   # ("update Cue; the data is preserved unchanged") instead of reading numbering it cannot explain as corruption or as ordinary.
CATALOG_FORMATS = (FORMAT, CATALOG_FORMAT_TIMING, CATALOG_FORMAT_LINEAGE)
BUILD_FORMAT_TIMING = 2             # a published build that carries the `timing` pin block (the lowest compatible format: no pin, format 1)
TIMING_CATEGORY = 'timing'
MAX_INTENT_BYTES = 1 << 20          # the read cap of one transaction intent (also bounds the export closure an intent may name)
MARKER_KIND = 'cue-managed-store'
MARKER = 'CUE-STORE'
LOCK = 'lock'
CATALOG = 'catalog.json'
SELECTION = 'selection.json'
OBJECTS, BUILDS, PENDING, STAGING = 'objects', 'builds', 'pending', 'staging'
RECEIPTS = 'receipts'             # V4.3: backup receipts, restore records, archival tombstones (history, never a retention root)
DIRS = (OBJECTS, BUILDS, PENDING, STAGING, RECEIPTS)
TOP_LEVEL = frozenset((MARKER, LOCK, CATALOG, SELECTION) + DIRS)

MAX_JSON_BYTES = 32 << 20           # a catalog or manifest larger than this is refused unread
MAX_OBJECT_BYTES = 4 << 30          # default bound of one asset write
CHUNK = 1 << 20
RECHECK_EVERY = 64 << 20            # re-judge the free-space reserve at least this often while streaming
ALLOC_BLOCK = 4096

# Retention roots of entity types that do not exist yet (V7+). The store accepts them as roots and protects what
# they name; it implements none of their behaviour (documented extension contract).
RESERVED_KINDS = ('capture', 'take', 'arrangement', 'layer_stem')

_UUID = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}')
_SHA = re.compile(r'[0-9a-f]{64}')
_CATEGORY = re.compile(r'[a-z][a-z_]{0,31}')


def new_id() -> str:
    """A new opaque entity identity (UUIDv4). Content identity is SHA-256 and never doubles as entity identity."""
    return str(uuid.uuid4())


def is_uuid(v) -> bool:
    return isinstance(v, str) and bool(_UUID.fullmatch(v))


def is_sha(v) -> bool:
    return isinstance(v, str) and bool(_SHA.fullmatch(v))


def is_category(v) -> bool:
    return isinstance(v, str) and bool(_CATEGORY.fullmatch(v))


def need_uuid(v) -> str:
    if not is_uuid(v):
        raise E.StoreError(E.INVALID_IDENTITY, 'an identifier is not a valid UUIDv4')
    return v


def need_sha(v) -> str:
    if not is_sha(v):
        raise E.StoreError(E.INVALID_IDENTITY, 'a content identity is not a SHA-256 digest')
    return v


def alloc(n: int) -> int:
    """Physical bytes a file of `n` bytes occupies (whole allocation blocks), like the cache's accounting."""
    return -(-int(n) // ALLOC_BLOCK) * ALLOC_BLOCK
