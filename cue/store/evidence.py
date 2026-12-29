"""Persistent backup and archival evidence of the durable store (V4.3, ADR 0031, ADR 0036).

Three small, strictly validated, immutable-in-meaning documents live in `receipts/<uuid>.json` (one file each, written by
the same stage-and-rename pattern as every other store file; no database):

* a **receipt** - one export attempt: `started` (written BEFORE the first byte goes to the medium, so a process that
  dies leaves evidence of an interrupted attempt), then once `verified`, `failed`, `cancelled` or `interrupted`;
* a **restore record** - which archive was restored, under which identities ("restored from archive");
* a **tombstone** - a song removed locally by explicit archival (the record that it once existed and what covered it).

None of these is a retention root: they name no content the store must keep, so they can never keep, release or delete
audio. They only record history. A receipt proves what was verified THEN; it says nothing about the medium now.

Bounds (ADR 0031): the latest verified receipt per (profile, scope, exact song revisions) plus the five most recent
failed attempts; restore records and tombstones are bounded as well, oldest first. Losing an old record can only make the
appliance LESS willing to offer removal (coverage shrinks), never more.

A document's `seq` is monotonic and never reused (the newest document is never compacted away), so the maximum `seq` is a
durable counter that raises the store's single domain revision by exactly one for every evidence write."""
from dataclasses import dataclass

from ..domain.model import bad_id
from . import errors as E
from . import fsio
from .layout import FORMAT, is_sha, is_uuid

RECEIPTS = 'receipts'
KIND_RECEIPT, KIND_RESTORE, KIND_TOMBSTONE = 'receipt', 'restore', 'tombstone'

STARTED, VERIFIED, FAILED, CANCELLED, INTERRUPTED = 'started', 'verified', 'failed', 'cancelled', 'interrupted'
STATUSES = (STARTED, VERIFIED, FAILED, CANCELLED, INTERRUPTED)
PROFILES = ('performance', 'full')
SCOPES = ('setlist', 'songs')
CLOCKS = ('reliable', 'unreliable', 'unavailable')

MAX_DOC_BYTES = 2 << 20          # one evidence document
MAX_SONGS = 1024
MAX_CLOSURE = 8192
KEEP_FAILED = 5                  # ADR 0031: the five most recent failed attempts
KEEP_VERIFIED = 512              # absolute bound on retained verified receipts
KEEP_RESTORES = 64
KEEP_TOMBSTONES = 512


def _bad(msg, **d):
    return E.StoreError(E.STORE_CORRUPT, msg, d)


def _nat(v):
    return type(v) is int and v >= 0


def _text(v, n=200):
    return isinstance(v, str) and len(v) <= n and v.isprintable()


def _exact(doc, keys, what):
    if not isinstance(doc, dict) or set(doc) != set(keys):
        raise _bad(f'{what} has unexpected or missing fields')


def _date(v):
    return v is None or (isinstance(v, str) and len(v) == 20 and v[4] == v[7] == '-' and v[10] == 'T' and v[-1] == 'Z'
                         and v[:4].isdigit() and v[5:7].isdigit() and v[8:10].isdigit())


@dataclass(frozen=True)
class Receipt:
    receipt_id: str
    seq: int
    status: str
    profile: str
    scope: str                       # 'setlist' | 'songs'
    setlist_id: str | None
    songs: tuple                     # ((song_id, revision_index, revision_id), ...) the EXACT revisions exported
    closure: tuple                   # sha256 digests the export covers (dependency closure of the profile)
    export_id: str
    media_id: str | None             # appliance-assigned media identity (never a path)
    media_label: str
    archive: dict | None             # {'name', 'format', 'manifest_sha256', 'manifest_bytes'} once complete
    exported_bytes: int
    completed: str | None            # UTC time, only when the clock was trustworthy
    clock: str
    failure: str | None = None       # stable code of the failure, when there was one
    partial: str | None = None       # name of the visibly incomplete archive left on the medium
    fingerprints: tuple = ()         # ((song_id, playback_fp, editable_fp | None), ...) structure the archive reconstructs
    identity: str | None = None      # sha256 of the approved performance (published build, gains, capabilities) it carries
    build_id: str | None = None      # PR 40 F14: the published build this export carries, when it is a performance export of one (never inferred)

    @property
    def verified(self) -> bool:
        return self.status == VERIFIED


@dataclass(frozen=True)
class RestoreRecord:
    restore_id: str
    seq: int
    export_id: str
    profile: str
    manifest_sha256: str
    songs: tuple                     # ((archived song id, local song id, revision_index), ...)
    as_copy: bool
    completed: str | None
    clock: str


@dataclass(frozen=True)
class Tombstone:
    tombstone_id: str
    seq: int
    song_id: str
    label: str
    revision_index: int
    effective_generation: int        # only effective once the catalog has reached this generation
    backed_by: str | None            # receipt that covered the song's current revision when it was archived
    completed: str | None
    clock: str
    # PR 40 F13: which ARCHIVE recovers the archived state exactly. Receipts are compacted; the archive's own export identity is therefore kept here, so
    # that restoring an OLDER archive of the same song identity is recognised as historical long after the receipt is gone. None on a legacy tombstone.
    archive_export_id: str | None = None
    # PR 40 F13: a single bounded SUMMARY tombstone stands for every tombstone compaction has dropped ("an unknown number of identities were archived here
    # before"); it names no song. A destination holding it cannot prove that a song identity was never archived, so it restores that identity as a copy.
    summary: bool = False


def _songs_ok(v, restore=False):
    """Receipts: [song id, revision index, revision id]. Restore records: [archived song id, local song id, index]."""
    if not isinstance(v, list) or len(v) > MAX_SONGS:
        return False
    for r in v:
        if not (isinstance(r, list) and len(r) == 3):
            return False
        if restore:
            if bad_id(r[0]) or bad_id(r[1]) or not _nat(r[2]):
                return False
        elif bad_id(r[0]) or not _nat(r[1]) or bad_id(r[2]):
            return False
    return True


def _fps_ok(v, songs) -> bool:
    """Structural fingerprints (F02): one row per exported song, lowercase sha256 hex; the editable one only for `full`."""
    if not isinstance(v, list) or len(v) > MAX_SONGS:
        return False
    for r in v:
        if not (isinstance(r, list) and len(r) == 3 and not bad_id(r[0]) and is_sha(r[1])
                and (r[2] is None or is_sha(r[2]))):
            return False
    return not v or sorted(r[0] for r in v) == sorted(x[0] for x in songs)


def encode_receipt(r: Receipt, store_id: str) -> bytes:
    return fsio.dumps({
        'format': FORMAT, 'kind': KIND_RECEIPT, 'store_id': store_id, 'receipt_id': r.receipt_id, 'seq': r.seq,
        'status': r.status, 'profile': r.profile, 'scope': r.scope, 'setlist_id': r.setlist_id,
        'songs': [list(s) for s in r.songs], 'closure': list(r.closure), 'export_id': r.export_id,
        'media_id': r.media_id, 'media_label': r.media_label, 'archive': r.archive,
        'exported_bytes': r.exported_bytes, 'completed': r.completed, 'clock': r.clock, 'failure': r.failure,
        'partial': r.partial, 'fingerprints': [list(f) for f in r.fingerprints], 'export_identity': r.identity,
        **({'build_id': r.build_id} if r.build_id is not None else {})})


def encode_restore(r: RestoreRecord, store_id: str) -> bytes:
    return fsio.dumps({
        'format': FORMAT, 'kind': KIND_RESTORE, 'store_id': store_id, 'restore_id': r.restore_id, 'seq': r.seq,
        'export_id': r.export_id, 'profile': r.profile, 'manifest_sha256': r.manifest_sha256,
        'songs': [list(s) for s in r.songs], 'as_copy': r.as_copy, 'completed': r.completed, 'clock': r.clock})


def encode_tombstone(t: Tombstone, store_id: str) -> bytes:
    return fsio.dumps({
        'format': FORMAT, 'kind': KIND_TOMBSTONE, 'store_id': store_id, 'tombstone_id': t.tombstone_id, 'seq': t.seq,
        'song_id': t.song_id, 'label': t.label, 'revision_index': t.revision_index,
        'effective_generation': t.effective_generation, 'backed_by': t.backed_by, 'completed': t.completed,
        'clock': t.clock, **({'archive_export_id': t.archive_export_id} if t.archive_export_id is not None else {}),
        **({'summary': True} if t.summary else {})})


def _check_format(doc):
    f = doc.get('format') if isinstance(doc, dict) else None
    if type(f) is not int:
        raise _bad('an evidence document has no format version')
    if f > FORMAT:
        raise E.StoreError(E.UNSUPPORTED_FORMAT, f'an evidence document is format {f}; update Cue (it is preserved)',
                           {'found': f, 'supported': FORMAT})
    if f != FORMAT:
        raise E.StoreError(E.UNSUPPORTED_FORMAT, f'an evidence document has format {f} and no migration exists')


def decode(doc: dict, store_id: str, name_id: str):
    """Strictly validate one evidence document and return the immutable value. `name_id` is the identity in the file
    name: a document that names itself differently is refused."""
    _check_format(doc)
    kind = doc.get('kind')
    if doc.get('store_id') != store_id:
        raise _bad('an evidence document belongs to another store')
    if kind == KIND_RECEIPT:
        doc.setdefault('export_identity', None)
        _exact(doc, ('format', 'kind', 'store_id', 'receipt_id', 'seq', 'status', 'profile', 'scope', 'setlist_id',
                     'songs', 'closure', 'export_id', 'media_id', 'media_label', 'archive', 'exported_bytes',
                     'completed', 'clock', 'failure', 'partial', 'fingerprints', 'export_identity') + (('build_id',) if 'build_id' in doc else ()), 'a receipt')
        if 'build_id' in doc and not is_uuid(doc['build_id']):
            raise _bad('a receipt is invalid')
        arc = doc['archive']
        if arc is not None:
            _exact(arc, ('name', 'format', 'manifest_sha256', 'manifest_bytes'), 'a receipt archive')
            if not (_text(arc['name'], 128) and _nat(arc['format']) and is_sha(arc['manifest_sha256'])
                    and _nat(arc['manifest_bytes'])):
                raise _bad('a receipt archive record is invalid')
        cl = doc['closure']
        if (doc['receipt_id'] != name_id or not is_uuid(name_id) or not _nat(doc['seq']) or doc['seq'] < 1
                or doc['status'] not in STATUSES or doc['profile'] not in PROFILES or doc['scope'] not in SCOPES
                or not (doc['setlist_id'] is None or not bad_id(doc['setlist_id'])) or not _songs_ok(doc['songs'])
                or not isinstance(cl, list) or len(cl) > MAX_CLOSURE or not all(is_sha(x) for x in cl)
                or cl != sorted(set(cl)) or not is_uuid(doc['export_id'])
                or not (doc['media_id'] is None or (isinstance(doc['media_id'], str) and not bad_id(doc['media_id']))) or not _text(doc['media_label'], 64)
                or not _nat(doc['exported_bytes']) or not _date(doc['completed']) or doc['clock'] not in CLOCKS
                or not (doc['failure'] is None or _text(doc['failure'], 64))
                or not (doc['partial'] is None or _text(doc['partial'], 128))
                or not (doc['export_identity'] is None or is_sha(doc['export_identity']))
                or not _fps_ok(doc['fingerprints'], doc['songs'] if isinstance(doc['songs'], list) else [])
                or (doc['status'] == VERIFIED and doc['profile'] == 'full' and any(f[2] is None for f in doc['fingerprints']))
                or (doc['status'] == VERIFIED and (arc is None or doc['failure'] is not None or not doc['songs']))):
            raise _bad('a receipt is invalid')
        return Receipt(name_id, doc['seq'], doc['status'], doc['profile'], doc['scope'], doc['setlist_id'],
                       tuple((a, b, c) for a, b, c in doc['songs']), tuple(cl), doc['export_id'], doc['media_id'],
                       doc['media_label'], arc, doc['exported_bytes'], doc['completed'], doc['clock'],
                       doc['failure'], doc['partial'], tuple((a, b, c) for a, b, c in doc['fingerprints']),
                       doc['export_identity'], doc.get('build_id'))
    if kind == KIND_RESTORE:
        _exact(doc, ('format', 'kind', 'store_id', 'restore_id', 'seq', 'export_id', 'profile', 'manifest_sha256',
                     'songs', 'as_copy', 'completed', 'clock'), 'a restore record')
        if (doc['restore_id'] != name_id or not is_uuid(name_id) or not _nat(doc['seq']) or doc['seq'] < 1
                or not is_uuid(doc['export_id']) or doc['profile'] not in PROFILES or not is_sha(doc['manifest_sha256'])
                or not _songs_ok(doc['songs'], True) or type(doc['as_copy']) is not bool or not _date(doc['completed'])
                or doc['clock'] not in CLOCKS):
            raise _bad('a restore record is invalid')
        return RestoreRecord(name_id, doc['seq'], doc['export_id'], doc['profile'], doc['manifest_sha256'],
                             tuple((a, b, c) for a, b, c in doc['songs']), doc['as_copy'], doc['completed'], doc['clock'])
    if kind == KIND_TOMBSTONE:
        base = ('format', 'kind', 'store_id', 'tombstone_id', 'seq', 'song_id', 'label', 'revision_index',
                'effective_generation', 'backed_by', 'completed', 'clock')
        _exact(doc, base + tuple(k for k in ('archive_export_id', 'summary') if k in doc), 'a tombstone')
        if (('archive_export_id' in doc and not is_uuid(doc['archive_export_id'])) or ('summary' in doc and doc['summary'] is not True)
                or doc['tombstone_id'] != name_id or not is_uuid(name_id) or not _nat(doc['seq']) or doc['seq'] < 1
                or bad_id(doc['song_id']) or not _text(doc['label'], 200) or not _nat(doc['revision_index'])
                or not _nat(doc['effective_generation']) or not (doc['backed_by'] is None or is_uuid(doc['backed_by']))
                or not _date(doc['completed']) or doc['clock'] not in CLOCKS):
            raise _bad('a tombstone is invalid')
        return Tombstone(name_id, doc['seq'], doc['song_id'], doc['label'], doc['revision_index'],
                         doc['effective_generation'], doc['backed_by'], doc['completed'], doc['clock'], doc.get('archive_export_id'),
                         doc.get('summary', False))
    raise _bad('an evidence document of an unknown kind')


def receipt_key(r: Receipt) -> tuple:
    """What a verified receipt is the 'latest' of: profile, scope and the exact song revisions."""
    return (r.profile, r.scope, r.setlist_id, tuple(sorted((s, i) for s, i, _ in r.songs)))


def compaction_victims(docs) -> list:
    """Identities (file stems) of documents that exceed the ADR 0031 bounds, oldest first. Pure. A verified receipt is
    superseded only by a NEWER verified receipt of the same key; the newest document of any kind is never a victim, so
    `seq` stays monotonic."""
    docs = list(docs)
    victims = []
    receipts = [d for d in docs if isinstance(d, Receipt)]
    newest = {}
    for r in receipts:
        if r.verified and r.seq > newest.get(receipt_key(r), (0,))[0]:
            newest[receipt_key(r)] = (r.seq, r.receipt_id)
    verified = []
    for r in receipts:
        if r.verified:
            if newest[receipt_key(r)][1] != r.receipt_id:
                victims.append(r)
            else:
                verified.append(r)
    verified.sort(key=lambda r: r.seq)
    victims += verified[:max(0, len(verified) - KEEP_VERIFIED)]
    failed = sorted((r for r in receipts if not r.verified), key=lambda r: r.seq)
    victims += failed[:max(0, len(failed) - KEEP_FAILED)]
    restores = sorted((d for d in docs if isinstance(d, RestoreRecord)), key=lambda d: d.seq)
    victims += restores[:max(0, len(restores) - KEEP_RESTORES)]
    tombs = sorted((d for d in docs if isinstance(d, Tombstone) and not d.summary), key=lambda d: d.seq)
    victims += tombs[:max(0, len(tombs) - KEEP_TOMBSTONES)]
    summaries = sorted((d for d in docs if isinstance(d, Tombstone) and d.summary), key=lambda d: d.seq)
    victims += summaries[:-1]                                                  # one summary only: the newest
    top = max((d.seq for d in docs), default=0)
    out, seen = [], set()
    for v in sorted(victims, key=lambda d: d.seq):
        ident = getattr(v, 'receipt_id', None) or getattr(v, 'restore_id', None) or v.tombstone_id
        if v.seq != top and ident not in seen:
            seen.add(ident)
            out.append(ident)
    return out


def ident(d) -> str:
    return getattr(d, 'receipt_id', None) or getattr(d, 'restore_id', None) or d.tombstone_id


# -- archived-identity verdict (PR 40 F13/F15) ---------------------------------------------------------------------------------------------
HISTORY_COMPLETE, HISTORY_UNREADABLE, HISTORY_UNCONFIRMED = 'complete', 'unreadable', 'unconfirmed'


def archived_identity_verdict(history: str, tombstones, receipts, export_id: str, sid: str, ledger=None) -> str | None:
    """May the archive `export_id` be restored under the song identity `sid`? None only when the archival history POSITIVELY establishes it.
    Otherwise a stable reason, and the restore is offered only as an independent copy. Pure: the service (planning, execution) and the store (commit)
    both call it.
    * `history` (the evidence documents) must be complete: unreadable or unconfirmed evidence could be a NEWER archival (F15).
    * F17: when the catalog carries an archival `ledger` it is the AUTHORITY: it commits atomically with each archival and does not depend on the
      evidence directory, so a lost, quarantined, replaced or compacted document cannot make an archived identity look unused. An identity is
      restorable as itself only if the ledger names exactly this archive; an identity the ledger does not know is unused unless `truncated`.
    * without a ledger (a store that predates it) the evidence documents alone decide, conservatively (the F13/F15 rules)."""
    if history == HISTORY_UNREADABLE:
        return 'ARCHIVE_EVIDENCE_UNREADABLE'
    if history == HISTORY_UNCONFIRMED:
        return 'ARCHIVE_EVIDENCE_UNCONFIRMED'
    if ledger is not None:
        e = ledger.entry(sid)
        if e is not None:
            if e[1] is None:
                return 'ARCHIVED_STATE_UNPROVEN'
            return None if e[1] == export_id else 'ARCHIVED_SONG_NEWER_STATE_EXISTS'
        return 'ARCHIVE_HISTORY_COMPACTED' if ledger.truncated else None
    mine = [t for t in tombstones if not t.summary and t.song_id == sid]
    if mine:
        t = max(mine, key=lambda x: x.seq)
        exp = t.archive_export_id
        if exp is None and t.backed_by:
            r = next((r for r in receipts if r.receipt_id == t.backed_by), None)
            exp = r.export_id if r is not None else None
        if exp is None:
            return 'ARCHIVED_STATE_UNPROVEN'
        return None if exp == export_id else 'ARCHIVED_SONG_NEWER_STATE_EXISTS'
    if any(t.summary for t in tombstones):
        return 'ARCHIVE_HISTORY_COMPACTED'
    return None
