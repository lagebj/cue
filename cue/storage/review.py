"""Reclamation review, revalidation and the post-backup review contract (ADR 0020, ADR 0031, V4.1).

Everything here is a pure function of an `Inventory`: the appliance decides protection, backup coverage and the
bytes a removal would really free; a management device only shows the result and never calculates eligibility.
Nothing is selected for the operator, nothing is deleted by a review and no backup creates eligibility by itself.
"""
import hashlib
import json
from dataclasses import dataclass

from . import inventory as I

ARCHIVE, REMOVE = 'archive', 'remove'      # archive: songs, with a record kept; remove: disposable drafts/candidates
MAX_SELECTION = 16

# Stable refusal reasons of a review or of its revalidation.
REVIEW_STALE = 'REVIEW_STALE'
SELECTION_INVALID = 'SELECTION_INVALID'
ASSET_REFERENCED = 'ASSET_REFERENCED'
ACK_REQUIRED = 'BACKUP_ACKNOWLEDGEMENT_REQUIRED'


@dataclass(frozen=True)
class Item:
    entity_id: str
    kind: str                  # 'song' | 'draft'
    label: str
    eligible: bool
    protected_by: tuple        # states that forbid it; no confirmation overrides them
    backup: str | None         # backed_up | partly_backed_up | changed_since_backup | not_backed_up (songs)
    covered_by: str | None     # receipt that covers the CURRENT revision
    unbacked_roles: tuple      # 'playback' / 'editable' material not in any verified backup of this revision
    reclaimable_bytes: int     # physical bytes freed if this item alone were removed
    capabilities_lost: tuple   # 'editing', 'playback'
    ack_required: bool = False  # created or approved content with no verified backup of this revision

    def view(self) -> dict:
        return {'id': self.entity_id, 'kind': self.kind, 'label': self.label, 'eligible': self.eligible,
                'protected_by': list(self.protected_by), 'backup': self.backup, 'covered_by': self.covered_by,
                'unbacked': list(self.unbacked_roles), 'reclaimable_bytes': self.reclaimable_bytes,
                'would_lose': list(self.capabilities_lost), 'ack_required': self.ack_required}


@dataclass(frozen=True)
class Plan:
    operation: str
    inventory_revision: int
    items: tuple
    freed_bytes: int           # physical bytes actually freed by the WHOLE selection (shared assets counted once)
    review_id: str             # digest of everything the decision rests on
    requires_acknowledgement: bool

    @property
    def executable(self) -> bool:
        return bool(self.items) and all(i.eligible for i in self.items)

    def view(self) -> dict:
        return {'operation': self.operation, 'inventory_revision': self.inventory_revision, 'review': self.review_id,
                'items': [i.view() for i in self.items], 'freed_bytes': self.freed_bytes,
                'executable': self.executable, 'requires_backup_acknowledgement': self.requires_acknowledgement,
                'preselected': [], 'default_action': None}


def _entity(inv, operation, entity_id):
    if operation == ARCHIVE:
        s = inv.song(entity_id)
        return ('song', s) if s else None
    d = inv.draft(entity_id)
    return ('draft', d) if d else None


def plan(inv: I.Inventory, operation: str, selection) -> Plan | None:
    """Review a selection. None when the request itself is malformed (unknown operation, empty, too long or
    duplicate selection, or an entity the appliance does not hold). An ineligible item is still listed, with its
    reasons, so the operator sees why; the plan is then not executable as a whole (protected material cannot be
    selected for removal)."""
    if operation not in (ARCHIVE, REMOVE) or not isinstance(selection, (list, tuple)) \
            or not 1 <= len(selection) <= MAX_SELECTION or len(set(selection)) != len(selection):
        return None
    found = [(i, _entity(inv, operation, i)) for i in selection]
    if any(e is None for _, e in found):
        return None
    holders = inv.holders()
    chosen = {(kind, e.song_id if kind == 'song' else e.draft_id) for _, (kind, e) in found}
    items, eligible_keys = [], set()
    for eid, (kind, e) in found:
        if kind == 'song':
            prot = () if e.archived else I.protections(inv, e)
            if e.archived:
                prot = ('already_archived',)
            cov = I.coverage(inv, e)
            ok = not prot
            backup, cov_by, unbacked = cov['state'], cov['receipt'], cov['unbacked_roles']
            lost = tuple(x for x in ('editing' if I.EDITABLE in e.assets.values() else None,
                                     'playback' if I.PLAYBACK in e.assets.values() else None) if x)
            ack = bool(unbacked) and e.created and ok
            key, assets = ('song', e.song_id), e.assets
        else:
            prot = ('currently_in_use',) if e.in_use else (() if e.disposable else ('retained_take',))
            ok, backup, cov_by, unbacked, lost, ack = not prot, None, None, (), (), False
            key, assets = ('draft', e.draft_id), e.assets
        if ok:
            eligible_keys.add(key)
        alone = sum(inv.assets[d].size for d in assets if d in inv.assets and set(holders.get(d, ())) == {key})
        items.append(Item(eid, kind, e.label, ok, prot, backup, cov_by, tuple(unbacked), alone, lost, ack))
    freed = {d for d, hs in holders.items() if hs and all(h in eligible_keys for h in hs)
             and any(h in chosen for h in hs)}
    freed_bytes = sum(inv.assets[d].size for d in freed if d in inv.assets)
    ack = any(i.ack_required for i in items)
    basis = {'op': operation, 'rev': inv.revision,
             'items': [[i.entity_id, i.eligible, list(i.protected_by), i.backup, i.covered_by, list(i.unbacked_roles),
                        _revision(inv, i)] for i in items],
             'freed': sorted(freed), 'bytes': freed_bytes}
    rid = hashlib.sha256(json.dumps(basis, sort_keys=True, separators=(',', ':')).encode()).hexdigest()[:32]
    return Plan(operation, inv.revision, tuple(items), freed_bytes, rid, ack)


def _revision(inv, item):
    s = inv.song(item.entity_id) if item.kind == 'song' else None
    return s.revision if s else None


def revalidate(inv: I.Inventory, operation: str, selection, review_id, acknowledged: bool = False) -> str | None:
    """Everything an earlier review rested on is recomputed against the CURRENT inventory immediately before a
    removal: the revision, backup coverage, protection, reference counts and the bytes freed. None means the
    decision still holds; otherwise the stable reason, and nothing is executed. A confirmation can never turn a
    refusal into a removal."""
    p = plan(inv, operation, selection)
    if p is None:
        return SELECTION_INVALID
    if p.review_id != review_id:
        return REVIEW_STALE
    if not p.executable:
        return ASSET_REFERENCED
    if p.requires_acknowledgement and not acknowledged:
        return ACK_REQUIRED
    return None


# -- post-backup review (spec 8.12.6) -----------------------------------------------------------------------------
def backup_summary(inv: I.Inventory, receipt_id: str) -> dict | None:
    """What a finished export tells the operator. It is information only: dismissing it changes nothing, nothing is
    selected, and no deletion is offered unless the backup was verified."""
    r = inv.receipt(receipt_id)
    if r is None:
        return None
    songs, reclaim = [], 0
    out = {'receipt': r.receipt_id, 'profile': r.profile, 'status': r.status, 'verified': r.verified,
           'target': r.target, 'exported_bytes': r.exported_bytes, 'songs': [], 'safe_to_remove_media':
           r.media_safe_to_remove if r.verified else False,
           'media': 'not_rechecked',     # a receipt is history: it does not prove the medium is present or readable
           'dismissable': True, 'preselected': [], 'default_action': None, 'offer': None, 'reclaimable_bytes': None,
           'preserves': 'playback and editable material' if r.profile == 'full' else 'playback only'}
    if r.verified:
        out['offer'] = 'review_material_for_removal'
        p = review_from_receipt(inv, receipt_id)
        out['reclaimable_bytes'] = p.freed_bytes if p else 0
    for sid, rev in sorted(r.songs.items()):
        s = inv.song(sid)
        songs.append({'id': sid, 'exported_revision': rev, 'current': bool(s and s.revision == rev)})
    out['songs'] = songs[:MAX_SELECTION * 4]
    return out


def review_from_receipt(inv: I.Inventory, receipt_id: str) -> Plan | None:
    """The reclamation review that follows a verified backup, limited to the songs and exact revisions that backup
    covers, as context only: the operator must still select, and every removal is revalidated and confirmed on its
    own. Songs modified since, or never covered, are not in it. A failed, interrupted, cancelled or unverified
    backup yields nothing."""
    r = inv.receipt(receipt_id)
    if r is None or not r.verified:
        return None
    ids = [sid for sid, rev in sorted(r.songs.items())[:MAX_SELECTION]
           if (s := inv.song(sid)) is not None and s.revision == rev]
    return plan(inv, ARCHIVE, ids) if ids else None
