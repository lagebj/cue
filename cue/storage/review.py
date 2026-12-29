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
TIMING_NOT_COVERED = 'TIMING_KNOWLEDGE_NOT_COVERED_BY_FULL_BACKUP'      # D-T6-2: never acknowledged away
TIMING_UNRECOVERABLE = 'TIMING_KNOWLEDGE_NOT_FAITHFULLY_RECOVERABLE'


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
    reclaimable_bytes: int     # physical bytes freed if this item alone were removed NOW; 0 when it is not eligible
    capabilities_lost: tuple   # 'editing', 'playback'
    ack_required: bool = False  # created or approved content with no verified backup of this revision
    total_bytes: int = 0       # everything the item holds locally
    protected_bytes: int = 0   # bytes that cannot currently be removed (whole item when protected; shared bytes a protected holder keeps)
    shared_bytes: int = 0      # bytes also held by another ELIGIBLE item: freed only when that one is selected too
    reclaimable_backed_bytes: int = 0     # of reclaimable_bytes, bytes in a verified backup of the current revision
    reclaimable_unbacked_bytes: int = 0   # of reclaimable_bytes, bytes in no verified backup of the current revision

    def view(self) -> dict:
        return {'id': self.entity_id, 'kind': self.kind, 'label': self.label, 'eligible': self.eligible,
                'protected_by': list(self.protected_by), 'backup': self.backup, 'covered_by': self.covered_by,
                'unbacked': list(self.unbacked_roles), 'reclaimable_bytes': self.reclaimable_bytes,
                'total_bytes': self.total_bytes, 'protected_bytes': self.protected_bytes,
                'shared_with_other_eligible_bytes': self.shared_bytes,
                'reclaimable_backed_up_bytes': self.reclaimable_backed_bytes,
                'reclaimable_not_backed_up_bytes': self.reclaimable_unbacked_bytes,
                'would_lose': list(self.capabilities_lost), 'ack_required': self.ack_required}


@dataclass(frozen=True)
class Plan:
    operation: str
    inventory_revision: int
    items: tuple
    freed_bytes: int           # physical bytes freed if this exact selection executes (shared once); 0 unless executable
    review_id: str             # digest of everything the decision rests on
    requires_acknowledgement: bool
    freed_backed_bytes: int = 0       # of freed_bytes: in a verified backup of the current revision
    freed_unbacked_bytes: int = 0     # of freed_bytes: in no verified backup (lost for good if removed)
    eligible_subset_bytes: int = 0    # information only: what the eligible items alone would free (needs a NEW review)

    @property
    def executable(self) -> bool:
        return bool(self.items) and all(i.eligible for i in self.items)

    def view(self) -> dict:
        return {'operation': self.operation, 'inventory_revision': self.inventory_revision, 'review': self.review_id,
                'items': [i.view() for i in self.items], 'freed_bytes': self.freed_bytes,
                'freed_backed_up_bytes': self.freed_backed_bytes, 'freed_not_backed_up_bytes': self.freed_unbacked_bytes,
                'eligible_subset_bytes': self.eligible_subset_bytes,
                'blocked': [i.entity_id for i in self.items if not i.eligible],
                'executable': self.executable, 'requires_backup_acknowledgement': self.requires_acknowledgement,
                'preselected': [], 'default_action': None}


def eligibility(inv: I.Inventory) -> dict:
    """The ONE eligibility rule: key -> eligible, over every entity that holds local bytes. Reviews, listings, the
    overview and the post-backup review all use it, so they cannot disagree."""
    out = {}
    for s in inv.songs:
        if not s.archived:
            out[('song', s.song_id)] = not I.protections(inv, s)
    for d in inv.drafts:
        out[('draft', d.draft_id)] = bool(d.disposable and not d.in_use)
    return out


def figures(inv: I.Inventory, key, assets, covered=frozenset(), elig=None, holders=None) -> dict:
    """Byte figures of one entity from the single eligibility rule. A protected entity reclaims nothing; an asset an
    eligible entity shares with a protected one stays; an asset it shares with another eligible one is freed only
    when both go (`shared`)."""
    elig = eligibility(inv) if elig is None else elig
    holders = inv.holders() if holders is None else holders
    f = dict(total=0, protected=0, reclaimable=0, shared=0, backed=0, unbacked=0)
    for d in assets:
        if d not in inv.assets:
            continue
        n, hs = inv.assets[d].size, set(holders.get(d, ()))
        f['total'] += n
        if not elig.get(key, False):
            f['protected'] += n
        elif hs == {key}:
            f['reclaimable'] += n
            f['backed' if d in covered else 'unbacked'] += n
        elif any(not elig.get(h, False) for h in hs if h != key):
            f['protected'] += n
        else:
            f['shared'] += n
    return f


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
    from . import timing_review as TR                  # V4T T6: working timing data is reviewed by the same model (handles never name a song or draft)
    if any(isinstance(s, str) and s.startswith(TR.HANDLE_PREFIXES) for s in selection):
        return TR.plan(inv, selection) if operation == REMOVE and TR.is_timing_selection(selection) else None
    found = [(i, _entity(inv, operation, i)) for i in selection]
    if any(e is None for _, e in found):
        return None
    holders = inv.holders()
    elig = eligibility(inv)
    chosen = {(kind, e.song_id if kind == 'song' else e.draft_id) for _, (kind, e) in found}
    items, eligible_keys, covered_all = [], set(), set()
    for eid, (kind, e) in found:
        if kind == 'song':
            prot = () if e.archived else I.protections(inv, e)
            if e.archived:
                prot = ('already_archived',)
            cov = I.coverage(inv, e)
            if e.has_timing and not e.archived:
                # D-T6-2: a song with timing knowledge is archivable ONLY with complete replacement protection: ONE verified Full backup of the
                # song as it is now (judged by the one coverage rule, never combined, never a Performance archive) from which the whole of it,
                # its approved and working timing knowledge and its history included, can be recovered. An acknowledgement can never replace it.
                if not cov['covers_editing']:
                    prot = tuple(prot) + (TIMING_NOT_COVERED,)
                if cov['unrecoverable'] or e.association_unreconstructable:
                    prot = tuple(prot) + (TIMING_UNRECOVERABLE,)
            ok = not prot
            backup, cov_by, unbacked = cov['state'], (cov['editing_receipt'] if e.has_timing and cov['covers_editing'] else cov['receipt']), cov['unbacked_roles']
            lost = tuple(x for x in ('editing' if (e.has_editable or I.EDITABLE in e.assets.values()) else None,
                                     'playback' if I.PLAYBACK in e.assets.values() else None) if x)
            ack = bool(unbacked) and e.created and ok
            key, assets = ('song', e.song_id), e.assets
        else:
            prot = ('currently_in_use',) if e.in_use else (() if e.disposable else ('retained_take',))
            ok, backup, cov_by, unbacked, lost, ack = not prot, None, None, (), (), False
            key, assets = ('draft', e.draft_id), e.assets
        if ok:
            eligible_keys.add(key)
        cov_set = cov['covered'] if kind == 'song' else frozenset()
        covered_all |= cov_set
        fg = figures(inv, key, assets, cov_set, elig, holders)
        items.append(Item(eid, kind, e.label, ok, prot, backup, cov_by, tuple(unbacked), fg['reclaimable'], lost, ack,
                          fg['total'], fg['protected'], fg['shared'], fg['backed'], fg['unbacked']))
    freed = {d for d, hs in holders.items() if hs and all(h in eligible_keys for h in hs)
             and any(h in chosen for h in hs)}
    subset = sum(inv.assets[d].size for d in freed if d in inv.assets)
    executable = bool(items) and all(i.eligible for i in items)
    freed_bytes = subset if executable else 0
    fb = sum(inv.assets[d].size for d in freed if d in inv.assets and d in covered_all) if executable else 0
    ack = any(i.ack_required for i in items)
    basis = {'op': operation, 'rev': inv.revision,
             'items': [[i.entity_id, i.eligible, list(i.protected_by), i.backup, i.covered_by, list(i.unbacked_roles),
                        _revision(inv, i)] for i in items],
             'freed': sorted(freed), 'bytes': subset, 'backed': sorted(d for d in freed if d in covered_all)}
    rid = hashlib.sha256(json.dumps(basis, sort_keys=True, separators=(',', ':')).encode()).hexdigest()[:32]
    return Plan(operation, inv.revision, tuple(items), freed_bytes, rid, ack, fb, freed_bytes - fb, subset)


def _revision(inv, item):
    s = inv.song(item.entity_id) if item.kind == 'song' else None
    return (s.revision, s.playback_fp, s.editable_fp) if s else None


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
    selected, and no deletion is offered unless the backup was verified. The removable figures are split so a partial
    backup is never presented as full: bytes this backup (or another verified receipt of the same revision) covers,
    bytes nothing covers, and bytes that cannot be removed at all."""
    r = inv.receipt(receipt_id)
    if r is None:
        return None
    out = {'receipt': r.receipt_id, 'profile': r.profile, 'status': r.status, 'verified': r.verified,
           'target': r.target, 'exported_bytes': r.exported_bytes, 'songs': [], 'safe_to_remove_media':
           r.media_safe_to_remove if r.verified else False,
           'media': 'not_rechecked',     # a receipt is history: it does not prove the medium is present or readable
           'dismissable': True, 'preselected': [], 'default_action': None, 'offer': None,
           'removable': None,
           'preserves': 'playback and editable material' if r.profile == 'full' else 'playback only'}
    elig, holders = eligibility(inv), inv.holders()
    this_digests = frozenset(r.closure)
    cands = []        # (song id, song) of the exact revisions this verified backup covers; none for a failed one
    if r.verified:
        for sid, rev in sorted(r.songs.items()):
            s = inv.song(sid)
            if s is not None and not s.archived and s.revision == rev:
                cands.append((sid, s))
    keys = {('song', sid) for sid, _ in cands}
    # PHYSICAL totals are set based: the union of the candidates' assets, each asset classified once by who holds it.
    # (Summing per-song figures double counts shared assets, and under-counts jointly held ones.)
    closure = {d for _, s in cands for d in s.assets if d in inv.assets}
    other_covered = set()
    for _, s in cands:
        other_covered |= I.coverage(inv, s)['covered_any'] - this_digests
    prot, joint, outside = set(), set(), set()
    for d in closure:
        hs = set(holders.get(d, ()))
        if any(not elig.get(h, False) for h in hs):
            prot.add(d)                                 # a protected (or retained, ineligible) holder keeps it
        elif hs <= keys:
            joint.add(d)                                # freed only when every holder here is selected and eligible
        else:
            outside.add(d)                              # an eligible holder outside this backup also needs selecting
    size = lambda ds: sum(inv.assets[d].size for d in ds)
    songs = []
    for sid, rev in sorted(r.songs.items()):
        s = inv.song(sid)
        row = {'id': sid, 'exported_revision': rev, 'current': bool(s and s.revision == rev)}
        if ('song', sid) in keys:
            this = this_digests & set(s.assets)
            cov = I.coverage(inv, s)
            fg = figures(inv, ('song', sid), s.assets, this, elig, holders)
            row.update({'label': s.label, 'removable_now': bool(elig.get(('song', sid))),
                        # INDIVIDUAL figures: what removing this song alone would free. They overlap when songs
                        # share assets and must never be added together; the totals below are set based.
                        'individually_reclaimable_bytes': fg['reclaimable'],
                        'individually_reclaimable_covered_bytes': fg['backed'],
                        'individually_reclaimable_not_covered_bytes': fg['unbacked'],
                        'shared_with_other_eligible_bytes': fg['shared'], 'protected_bytes': fg['protected'],
                        'not_covered_roles': sorted({role for d, role in s.assets.items() if d not in this}),
                        'also_covered_by_another_verified_backup': bool(cov['covered_any'] - this)})
            note = []
            if fg['unbacked']:
                note.append(f'Removing this song also removes {fg["unbacked"]} bytes this backup does not contain'
                            + (' (editable material)' if I.EDITABLE in row['not_covered_roles'] else '') + '.')
            if fg['protected']:
                note.append('Part of it is protected and stays.')
            if fg['shared']:
                note.append('Part of it is shared with another song and is freed only when both are selected.')
            row['consequence'] = ' '.join(note)
        songs.append(row)
    out['songs'] = songs[:MAX_SELECTION * 4]
    out['songs_total'], out['songs_shown'] = len(songs), len(out['songs'])
    out['truncated'] = len(songs) > len(out['songs'])
    if r.verified:
        out['offer'] = 'review_material_for_removal'
        out['removable'] = {
            'basis': 'unique physical bytes across the songs of this backup (shared assets counted once); '
                     'informational only: nothing here is selected or executable',
            'jointly_reclaimable_bytes': size(joint),
            'covered_by_this_backup_bytes': size(joint & this_digests),
            'covered_by_another_verified_backup_bytes': size((joint - this_digests) & other_covered),
            'not_covered_by_this_backup_bytes': size(joint - this_digests),
            'not_covered_by_any_verified_backup_bytes': size((joint - this_digests) - other_covered),
            'needs_other_eligible_entities_bytes': size(outside),
            'protected_bytes': size(prot),
            'note': ('This is a playback-only backup: editable material is not in it.'
                     if r.profile != 'full' else 'This backup holds playback and editable material.'),
            'jointly_note': 'Jointly reclaimable bytes are freed only if every eligible song of this backup is '
                            'selected; selecting one song frees only its individually reclaimable bytes.'}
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
