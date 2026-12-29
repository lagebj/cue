"""Stable refusal and problem codes of the durable store. Text never contains audio content or controller input."""

# Operation refusals (StoreError.code)
STORE_UNAVAILABLE = 'STORE_UNAVAILABLE'       # not ready: unsupported, foreign, corrupt or recovery required
NOT_A_STORE = 'NOT_A_STORE'                   # a directory that Cue does not manage is never adopted
UNSUPPORTED_FORMAT = 'UNSUPPORTED_FORMAT'     # newer (or unknown older) format: preserved, refused, never rewritten
STORE_BUSY = 'STORE_BUSY'                     # another process owns the store
STORE_CORRUPT = 'STORE_CORRUPT'
INVALID_LIBRARY = 'INVALID_LIBRARY'           # domain validation failed (violations in detail)
REVISION_CONFLICT = 'REVISION_CONFLICT'       # the expected library generation is not the committed one
STORAGE_REFUSED = 'STORAGE_REFUSED'           # shared admission refused (reasons in detail)
STORAGE_FULL = 'STORAGE_FULL'                 # ENOSPC or EDQUOT while writing
DIGEST_MISMATCH = 'DIGEST_MISMATCH'
OBJECT_TOO_LARGE = 'OBJECT_TOO_LARGE'
ASSET_UNKNOWN = 'ASSET_UNKNOWN'
NOT_IDLE = 'NOT_IDLE'
BUILD_UNKNOWN = 'BUILD_UNKNOWN'
ACTIVATION_REFUSED = 'ACTIVATION_REFUSED'     # closure, integrity or structure (reason in detail)
NO_PREVIOUS = 'NO_PREVIOUS'
GAIN_NOT_PLAYABLE = 'GAIN_NOT_PLAYABLE'
UNSAFE_PATH = 'UNSAFE_PATH'
INVALID_IDENTITY = 'INVALID_IDENTITY'
PLAYBACK_UNSUPPORTED = 'PLAYBACK_UNSUPPORTED'
SOURCE_UNSAFE = 'SOURCE_UNSAFE'
BUILD_EXISTS = 'BUILD_EXISTS'
CAPABILITY_PROVENANCE = 'CAPABILITY_PROVENANCE'   # required-capability provenance is unknown or in conflict: refused, never guessed
ALREADY_ACTIVE = 'ALREADY_ACTIVE'
COLLECTION_REFUSED = 'COLLECTION_REFUSED'
COMMIT_UNCERTAIN = 'COMMIT_UNCERTAIN'         # the commit point may have been passed; durability is not confirmed (detail says what is visible)
STORE_UNRECONCILED = 'STORE_UNRECONCILED'     # a mutation is refused until an uncertain commit has been reconciled
IO_FAILED = 'IO_FAILED'                       # a filesystem operation failed before any commit point: nothing was committed
DESTRUCTIVE_TRANSITION = 'DESTRUCTIVE_TRANSITION'   # an ordinary library edit would remove or rewrite retained material
LIMIT_EXCEEDED = 'LIMIT_EXCEEDED'             # a document would exceed a bound or schema rule enforced when the store is read
EVIDENCE_FAILED = 'EVIDENCE_FAILED'           # backup evidence could not be persisted (V4.3): the external archive, if any, is unaffected
ARCHIVED_IDENTITY_REFUSED = 'ARCHIVED_IDENTITY_REFUSED'   # F15: restoring under an original song identity is not proven safe (reasons and songs in detail)
ARCHIVAL_REFUSED = 'ARCHIVAL_REFUSED'         # an explicit archival would release a retention root (reasons in detail)
ATTEMPT_UNKNOWN = 'ATTEMPT_UNKNOWN'
TIMING_NOT_ENABLED = 'TIMING_NOT_ENABLED'     # a timing operation on a format 1 store: the explicit one-way transition has not been made (ADR 0043 4.1)
TIMING_WRITE_FORBIDDEN = 'TIMING_WRITE_FORBIDDEN'   # PERFORMANCE (or an unknown mode) has no timing write path; defence in depth
TIMING_BOUND_EXCEEDED = 'TIMING_BOUND_EXCEEDED'     # a confirmed timing limit would be exceeded; detail.constraint says which
TIMING_INVALID = 'TIMING_INVALID'             # a timing document or association was refused (detail.reason is the stable timing code)
TIMING_STALE = 'TIMING_STALE'                 # the candidate, association, structure or review is not the one the operator reviewed
TIMING_UNKNOWN = 'TIMING_UNKNOWN'             # the named song, candidate, observation or revision is not retained
TIMING_REFUSED = 'TIMING_REFUSED'             # another explicit precondition (authorisation, state, duplicate, transition) is not met
TIMING_IDENTITY_INCONSISTENT = 'TIMING_IDENTITY_INCONSISTENT'   # the timing facts of an export contradict one another or are missing (T4): no identity is derived
TIMING_BACKUP_UNSUPPORTED = 'TIMING_BACKUP_UNSUPPORTED'   # timing-bearing material cannot yet be backed up completely (T2 staging guard)
TIMING_DOCUMENT_INVALID = 'TIMING_DOCUMENT_INVALID'   # a retained timing object is missing its kind, schema, canonical form or identity: retention fails closed
TIMING_PIN_INVALID = 'TIMING_PIN_INVALID'     # a requested or retained published timing pin is not an exact, eligible, verified approved revision (detail.reason is the stable code)
BACKUP_NOT_VIABLE = 'BACKUP_NOT_VIABLE'       # the projected closure would not be backup-viable or would worsen an existing violation (ADR 0043 11.2)
PLAYBACK_NOT_READY = 'PLAYBACK_NOT_READY'     # the build is not prepared (verified in this session) or is damaged

# Integrity problems (Problem.code): reported, never repaired by guessing
OBJECT_UNREADABLE = 'OBJECT_UNREADABLE'   # exists but could not be read: damage is NOT established, verification failed
OBJECT_MISSING = 'OBJECT_MISSING'
OBJECT_CORRUPT = 'OBJECT_CORRUPT'
OBJECT_SIZE = 'OBJECT_SIZE'
STRAY_ENTRY = 'STRAY_ENTRY'
UNEXPLAINED_MANIFEST = 'UNEXPLAINED_MANIFEST'   # a published-build manifest nothing explains: it may encode retention
CATALOG_CORRUPT = 'CATALOG_CORRUPT'
CATALOG_UNSUPPORTED = 'CATALOG_UNSUPPORTED'
BUILD_MISSING = 'BUILD_MISSING'
BUILD_CORRUPT = 'BUILD_CORRUPT'
SELECTION_CORRUPT = 'SELECTION_CORRUPT'
SELECTION_DANGLING = 'SELECTION_DANGLING'
PENDING_UNREADABLE = 'PENDING_UNREADABLE'
UNSAFE_LAYOUT = 'UNSAFE_LAYOUT'
MARKER_CORRUPT = 'MARKER_CORRUPT'
COMMIT_UNCONFIRMED = 'COMMIT_UNCONFIRMED'     # a commit is visible but its durability was not confirmed: reconcile before writing
ACCOUNTING_UNRESOLVED = 'ACCOUNTING_UNRESOLVED'   # storage accounting is awaiting a reading and a scan


class StoreError(Exception):
    def __init__(self, code: str, message: str = '', detail=None):
        self.code, self.message, self.detail = code, message or code, dict(detail or {})
        super().__init__(f'{code}: {self.message}')


class Problem:
    """One integrity finding: a stable code, the entity it concerns (never a path outside the store) and a short text."""
    __slots__ = ('code', 'subject', 'message')

    def __init__(self, code: str, subject: str, message: str = ''):
        self.code, self.subject, self.message = code, subject, message

    def __repr__(self):
        return f'Problem({self.code}, {self.subject})'

    def __eq__(self, other):
        return isinstance(other, Problem) and (self.code, self.subject) == (other.code, other.subject)

    def __hash__(self):
        return hash((self.code, self.subject))

    def as_dict(self):
        return {'code': self.code, 'subject': self.subject, 'message': self.message}

EVIDENCE_UNREADABLE = 'EVIDENCE_UNREADABLE'   # a receipt, restore record or tombstone that cannot be read: history only, never retention
INTEGRITY_FAILED = 'INTEGRITY_FAILED'         # an object or manifest needed by the operation is missing or damaged
CLEANUP_FAILED = 'CLEANUP_FAILED'           # residue that could not be removed; stays accounted until it is
