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
ALREADY_ACTIVE = 'ALREADY_ACTIVE'
COLLECTION_REFUSED = 'COLLECTION_REFUSED'

# Integrity problems (Problem.code): reported, never repaired by guessing
OBJECT_MISSING = 'OBJECT_MISSING'
OBJECT_CORRUPT = 'OBJECT_CORRUPT'
OBJECT_SIZE = 'OBJECT_SIZE'
STRAY_ENTRY = 'STRAY_ENTRY'
CATALOG_CORRUPT = 'CATALOG_CORRUPT'
CATALOG_UNSUPPORTED = 'CATALOG_UNSUPPORTED'
BUILD_MISSING = 'BUILD_MISSING'
BUILD_CORRUPT = 'BUILD_CORRUPT'
SELECTION_CORRUPT = 'SELECTION_CORRUPT'
SELECTION_DANGLING = 'SELECTION_DANGLING'
PENDING_UNREADABLE = 'PENDING_UNREADABLE'
UNSAFE_LAYOUT = 'UNSAFE_LAYOUT'
MARKER_CORRUPT = 'MARKER_CORRUPT'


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

INTEGRITY_FAILED = 'INTEGRITY_FAILED'         # an object or manifest needed by the operation is missing or damaged
CLEANUP_FAILED = 'CLEANUP_FAILED'           # residue that could not be removed; stays accounted until it is
