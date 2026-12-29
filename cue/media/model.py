"""Stable codes, media roles, the Cue backup-media marker and the classification of raw device facts (V4.3).

`RawDevice` is what a `MediaSystem` observed (never a controller input). `classify` turns it into a
`MediaDescriptor`; only `MediaDescriptor.public_view()` may be shown to a controller: no path, no kernel name, no
hardware serial, no filesystem hash."""
import hashlib
import json
import re
import uuid
from dataclasses import dataclass, field

# -- roles --------------------------------------------------------------------------------------------------------
SETLIST, PREPARED_BACKUP, UNPREPARED, DAMAGED_OR_UNSUPPORTED, PROTECTED, UNKNOWN = (
    'setlist', 'prepared_backup', 'unprepared', 'damaged_or_unsupported', 'protected', 'unknown')
ROLES = (SETLIST, PREPARED_BACKUP, UNPREPARED, DAMAGED_OR_UNSUPPORTED, PROTECTED, UNKNOWN)

# -- preparation states (the bounded vocabulary an operator sees) --------------------------------------------------
AVAILABLE, PREPARING, VERIFYING, READY, REFUSED, FAILED, INTERRUPTED, DEVICE_REMOVED = (
    'available_for_preparation', 'preparing', 'verifying', 'ready_for_backup', 'preparation_refused',
    'preparation_failed', 'interrupted', 'device_removed')
STATES = (AVAILABLE, PREPARING, VERIFYING, READY, REFUSED, FAILED, INTERRUPTED, DEVICE_REMOVED)

# -- stable refusal / failure codes ---------------------------------------------------------------------------------
# eligibility (reasons a device may never be prepared)
BOOT_DEVICE, INTERNAL_DISK, STORE_DEVICE, SYSTEM_MOUNT, SWAP_ACTIVE = (
    'BOOT_DEVICE', 'INTERNAL_DISK', 'STORE_DEVICE', 'SYSTEM_MOUNT', 'SWAP_ACTIVE')
LVM_MEMBER, RAID_MEMBER, DEPENDENT_DEVICE = 'LVM_MEMBER', 'RAID_MEMBER', 'DEPENDENT_DEVICE'
IDENTITY_AMBIGUOUS, TOPOLOGY_UNREADABLE, NOT_USB, NO_CAPACITY = (
    'IDENTITY_AMBIGUOUS', 'TOPOLOGY_UNREADABLE', 'NOT_USB', 'NO_CAPACITY')
INSTANCE_UNKNOWN, HELPER_CONFIG = 'INSTANCE_UNKNOWN', 'HELPER_CONFIG_UNAVAILABLE'
MECHANISM_NOT_QUALIFIED = 'MECHANISM_NOT_QUALIFIED'
IMPORT_SOURCE, IN_TRANSACTION = 'IMPORT_SOURCE', 'IN_TRANSACTION'
# operation refusals / failures
MEDIA_UNKNOWN, NOT_IDLE, CONFIRMATION_INVALID, CONFIRMATION_STALE = (
    'MEDIA_UNKNOWN', 'NOT_IDLE', 'CONFIRMATION_INVALID', 'CONFIRMATION_STALE')
DEVICE_REPLACED, DEVICE_GONE, PRIVILEGE_UNAVAILABLE, UTILITY_MISSING = (
    'DEVICE_REPLACED', 'DEVICE_REMOVED', 'PRIVILEGE_UNAVAILABLE', 'UTILITY_MISSING')
FORMAT_FAILED, VERIFY_FAILED, REQUEST_INVALID, HELPER_FAILED, NOT_PREPARED, NOT_MOUNTED = (
    'FORMAT_FAILED', 'VERIFICATION_FAILED', 'REQUEST_INVALID', 'HELPER_FAILED', 'NOT_PREPARED', 'NOT_MOUNTED')
BUSY, TOO_MANY_PENDING = 'MEDIA_BUSY', 'TOO_MANY_PENDING'
READ_ONLY = 'MEDIA_READ_ONLY'
# conditions of media that is not an eligibility problem
MARKER_NEWER, MARKER_MALFORMED = 'MARKER_NEWER', 'MARKER_MALFORMED'
# a protection is a fact about the device that no confirmation or role can override
PROTECTIONS = frozenset((BOOT_DEVICE, INTERNAL_DISK, STORE_DEVICE, SYSTEM_MOUNT, SWAP_ACTIVE, LVM_MEMBER, RAID_MEMBER,
                         DEPENDENT_DEVICE, IDENTITY_AMBIGUOUS, TOPOLOGY_UNREADABLE, NOT_USB, NO_CAPACITY, INSTANCE_UNKNOWN))

BACKUP_LABEL = 'CUE_BACKUP'
MARKER_NAME = '.cue-backup-media'
MARKER_KIND = 'cue-backup-media'
MARKER_FORMAT = 1
MAX_MARKER_BYTES = 1024
SUPPORTED_FS = ('exfat', 'fat32', 'fat16', 'ntfs', 'ext4', 'ext3', 'ext2')
FAT32_MAX_FILE = (4 << 30) - 1
FAT16_MAX_FILE = (2 << 30) - 1
REMOVABLE_MOUNT_ROOTS = ('/media/', '/run/media/', '/mnt/', '/run/cue-media/')
AUDIO_EXTENSIONS = ('.wav', '.flac', '.mp3')       # the V1 import vocabulary (cue.setlist.SUPPORTED_FORMATS)

_UUID4 = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}')
_DATE = re.compile(r'(\d{4})-(\d{2})-(\d{2})')


# -- the marker -----------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Marker:
    media_uuid: str                 # generated identity of the PREPARATION; not the device identity
    prepared: str | None            # informational date, None when the clock was not trustworthy
    format: int = MARKER_FORMAT


def new_media_uuid() -> str:
    return str(uuid.uuid4())


def encode_marker(media_uuid: str, prepared: str | None) -> bytes:
    if not _UUID4.fullmatch(media_uuid or '') or not (prepared is None or _DATE.fullmatch(prepared)):
        raise ValueError('invalid marker content')
    return json.dumps({'format': MARKER_FORMAT, 'kind': MARKER_KIND, 'media': media_uuid, 'prepared': prepared},
                      sort_keys=True, separators=(',', ':')).encode('ascii') + b'\n'


def parse_marker(data: bytes | None) -> tuple:
    """(status, Marker|None); status is 'missing', 'valid', 'malformed' or 'newer'. Strict and bounded: unknown keys,
    wrong types, an oversized or non-JSON file are malformed, never best-effort. A newer format is reported, never
    interpreted. The marker only RECOGNISES prepared media; it grants no authority (identity comes from hardware)."""
    if data is None:
        return 'missing', None
    if len(data) > MAX_MARKER_BYTES:
        return 'malformed', None
    try:
        doc = json.loads(data.decode('ascii'), object_pairs_hook=_no_dupes)
    except (ValueError, UnicodeDecodeError, RecursionError):
        return 'malformed', None
    if not isinstance(doc, dict) or type(doc.get('format')) is not int or doc.get('kind') != MARKER_KIND:
        return 'malformed', None
    if doc['format'] > MARKER_FORMAT:
        return 'newer', None
    if doc['format'] < 1 or set(doc) != {'format', 'kind', 'media', 'prepared'}:
        return 'malformed', None
    m, p = doc['media'], doc['prepared']
    if not isinstance(m, str) or not _UUID4.fullmatch(m) or not (p is None or (isinstance(p, str) and _DATE.fullmatch(p))):
        return 'malformed', None
    return 'valid', Marker(m, p, doc['format'])


def _no_dupes(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise ValueError('duplicate key')
        out[k] = v
    return out


# -- raw facts ------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class RawPartition:
    name: str
    size_bytes: int = 0
    fstype: str | None = None
    label: str | None = None
    mountpoints: tuple = ()
    mount_ro: bool = False
    swap: bool = False
    lvm_member: bool = False
    raid_member: bool = False
    holders: tuple = ()


@dataclass(frozen=True)
class RawDevice:
    """What a MediaSystem observed about one physical disk. `identity` is the stable hardware identity (None when it
    cannot be established or is shared by another device)."""
    name: str                                   # kernel name: INTERNAL, never shown, never trusted as identity
    identity: str | None
    size_bytes: int
    transport: str = 'usb'
    removable: bool = True
    partitions: tuple = ()
    holders: tuple = ()
    boot: bool = False
    store: bool = False
    unreadable: bool = False
    mount_root: str | None = None               # where the primary volume is mounted (INTERNAL use only)
    root_names: tuple = ()                      # bounded listing of the volume root
    marker_bytes: bytes | None = None
    has_archives: bool = False                  # at least one directory archive with a completion marker
    free_bytes: int | None = None
    allocation_unit: int | None = None          # the volume's reported allocation unit (bytes), when the system can state it (PR 39 F04)
    diskseq: str | None = None                  # kernel disk sequence number: unique per device INSTANCE (never reused)
    devt: str | None = None                     # 'major:minor' of the whole disk (may be reused by a replacement)
    import_active: bool = False                 # the disk carries a mount under the configured import root

    def primary(self):
        return self.partitions[0] if self.partitions else None


def make_media_id(identity: str, size_bytes: int) -> str:
    """Opaque appliance-assigned identity: derived from hardware identity and capacity, never from a /dev path."""
    return 'm-' + hashlib.sha256(f'{identity}|{int(size_bytes)}'.encode()).hexdigest()[:16]


def fs_family(fstype: str | None) -> str:
    f = (fstype or '').lower()
    return {'vfat': 'fat32', 'fat32': 'fat32', 'fat': 'fat32', 'fat16': 'fat16', 'msdos': 'fat16', 'exfat': 'exfat',
            'ntfs': 'ntfs', 'ntfs3': 'ntfs', 'ext4': 'ext4', 'ext3': 'ext3', 'ext2': 'ext2'}.get(f, 'other' if f else 'none')


def max_file_bytes(fs: str) -> int | None:
    return FAT32_MAX_FILE if fs == 'fat32' else FAT16_MAX_FILE if fs == 'fat16' else None


def _under_removable(mp: str) -> bool:
    return any((mp + '/').startswith(r) for r in REMOVABLE_MOUNT_ROOTS)


def topology_revision(raw: RawDevice) -> str:
    """Changes whenever anything relevant to the safety of a destructive operation changes (identity, capacity,
    transport, partition layout, mounts, holders, swap, protections). Not content: file listings are excluded."""
    doc = [raw.identity, raw.diskseq, raw.devt, raw.size_bytes, raw.transport, raw.removable, raw.boot, raw.store, raw.unreadable,
           list(raw.holders),
           [[p.name, p.size_bytes, p.fstype, sorted(p.mountpoints), p.mount_ro, p.swap, p.lvm_member, p.raid_member,
             list(p.holders)] for p in raw.partitions]]
    return hashlib.sha256(json.dumps(doc, sort_keys=True).encode()).hexdigest()[:16]


@dataclass(frozen=True)
class MediaDescriptor:
    media_id: str | None
    role: str
    capacity_bytes: int
    filesystem: str
    label: str
    marker: str                                 # missing | valid | malformed | newer
    media_uuid: str | None
    eligible_for_preparation: bool
    refusal_reasons: tuple
    topology_revision: str
    archive_capable: bool                       # a valid marker, or compatible media already holding valid archives
    busy: str | None = None                     # owner of the transaction that holds it, if any
    max_file_bytes: int | None = None
    raw: RawDevice = field(default=None, repr=False, compare=False)   # internal only

    def public_view(self, state: str | None = None) -> dict:
        """The ONLY representation a controller may see. No path, kernel name, hardware identity or hash."""
        return {'media_id': self.media_id, 'role': self.role, 'capacity_bytes': self.capacity_bytes,
                'filesystem': self.filesystem, 'label': _safe_label(self.label), 'state': state or
                (AVAILABLE if self.eligible_for_preparation else REFUSED if self.role == PROTECTED else self.role),
                'eligible_for_preparation': self.eligible_for_preparation,
                'refusal_reasons': list(self.refusal_reasons), 'archive_capable': self.archive_capable,
                'marker': self.marker, 'in_use': self.busy is not None, 'uses': self.uses()}

    def uses(self) -> dict:
        """What the appliance can do with this medium RIGHT NOW (F04). Read-only media is a valid restore source and never a
        backup destination; only an eligible, idle, unprepared-or-not medium can be prepared; release needs a mounted volume."""
        prim = self.raw.primary() if self.raw is not None else None
        mounted = bool(self.raw is not None and self.raw.mount_root)
        ro = bool(prim and prim.mount_ro)
        usable = self.archive_capable and mounted and self.busy is None
        return {'read': usable, 'restore': usable, 'backup': usable and not ro, 'read_only': ro,
                'prepare': self.eligible_for_preparation, 'release': mounted and self.busy is None}


def _safe_label(s: str | None) -> str:
    return ''.join(c for c in (s or '') if c.isprintable() and c not in '/\\')[:16]


def classify(raw: RawDevice, *, import_identities=frozenset(), busy: dict | None = None) -> MediaDescriptor:
    """Pure classification. Role and eligibility are separate facts: a role never grants eligibility and the marker
    never grants anything. Anything not positively understood is refused (fail closed)."""
    reasons = []
    prim = raw.primary()
    if raw.identity is None:
        reasons.append(IDENTITY_AMBIGUOUS)
    if raw.diskseq is None or raw.devt is None:
        reasons.append(INSTANCE_UNKNOWN)             # without a kernel instance number a replacement cannot be told apart
    if raw.unreadable:
        reasons.append(TOPOLOGY_UNREADABLE)
    if raw.transport != 'usb':
        reasons.append(NOT_USB)
        if not raw.removable:
            reasons.append(INTERNAL_DISK)
    if raw.size_bytes <= 0:
        reasons.append(NO_CAPACITY)
    if raw.boot:
        reasons.append(BOOT_DEVICE)
    if raw.store:
        reasons.append(STORE_DEVICE)
    if raw.holders or any(p.holders for p in raw.partitions):
        reasons.append(DEPENDENT_DEVICE)
    for p in raw.partitions:
        if p.swap:
            reasons.append(SWAP_ACTIVE)
        if p.lvm_member:
            reasons.append(LVM_MEMBER)
        if p.raid_member:
            reasons.append(RAID_MEMBER)
        if any(not _under_removable(mp) for mp in p.mountpoints):
            reasons.append(SYSTEM_MOUNT)
    reasons = list(dict.fromkeys(reasons))
    protected = bool(set(reasons) & PROTECTIONS)
    mid = make_media_id(raw.identity, raw.size_bytes) if raw.identity else None
    mstatus, marker = parse_marker(raw.marker_bytes)
    fs = fs_family(prim.fstype if prim else None)
    audio = any(n.lower().endswith(AUDIO_EXTENSIONS) for n in raw.root_names)
    holder = (busy or {}).get(mid)
    if raw.import_active or (raw.identity is not None and raw.identity in import_identities):
        reasons.append(IMPORT_SOURCE)
    if holder:
        reasons.append(IN_TRANSACTION)
    if protected:
        role = PROTECTED if not (set(reasons) & {IDENTITY_AMBIGUOUS, TOPOLOGY_UNREADABLE, INSTANCE_UNKNOWN}) or raw.boot or raw.store \
            else UNKNOWN
    elif mstatus == 'newer' or fs == 'none' or (fs == 'other'):
        role = DAMAGED_OR_UNSUPPORTED
    elif mstatus == 'valid' and fs in SUPPORTED_FS:
        role = PREPARED_BACKUP
    elif audio and mstatus != 'valid':
        role = SETLIST
    else:
        role = UNPREPARED
    capable = (not protected and fs in SUPPORTED_FS and mstatus != 'newer'
               and (mstatus == 'valid' or raw.has_archives))
    eligible = not (set(reasons) & (PROTECTIONS | {IMPORT_SOURCE, IN_TRANSACTION}))
    return MediaDescriptor(mid, role, raw.size_bytes, fs, (prim.label if prim else '') or '', mstatus,
                           marker.media_uuid if marker else None, eligible, tuple(reasons), topology_revision(raw),
                           capable, holder, max_file_bytes(fs), raw)
