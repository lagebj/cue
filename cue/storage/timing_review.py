"""V4T T6: the reclamation review of WORKING timing data (rehearsal observations and candidate versions), by the established V4 review
model (explicit selection, authoritative review, presented consequences, confirmation, revalidation at commit, actual result).

Pure functions of an `Inventory`, like `cue.storage.review`: no I/O, no lock, no store. It reuses `review.Item` / `review.Plan` and
`inventory.coverage` (the ONE backup-coverage rule), and decides what a removal really frees from the authoritative derived retention
roots (`Inventory.timing_roots`), never from the size of logical references.

Scope, stated once: only working data is removable here. An approved timing revision (current, superseded or retired) is deliberately
retained knowledge and is NEVER a selectable entity (see ADR 0043 "T6 implementation record": removal of an individual approved revision
conflicts with the accepted lineage contracts and stays unavailable until the owner decides D-T6-1). A song-level reset removes working
data only and never an approved revision, a build, a rendered cue, an unrelated asset or USB setlist content. Nothing is preselected."""
import hashlib
import json
from dataclasses import dataclass, field

from . import inventory as I
from . import review as R

OBSERVATION, CANDIDATE, RESET, REVISION = 'timing_observation', 'timing_candidate', 'timing_reset', 'timing_revision'
HANDLE_PREFIXES = ('tw-', 'tr-', 'tv-')   # tw: one working record; tr: the whole working set of a song; tv: ONE approved revision (ADR 0046)

# stable operator-facing recovery coverage vocabulary (never a receipt, a path or a digest)
FULL, PERFORMANCE, PARTIAL, MISSING, STALE, UNRECOVERABLE = 'full', 'performance', 'partial', 'missing', 'stale', 'unrecoverable'

# stable reasons
NOTHING_TO_REMOVE = 'NOTHING_TO_REMOVE'
CURRENT_APPROVED = 'CURRENT_APPROVED_REVISION'
USED_BY_PERFORMANCE = 'USED_BY_PUBLISHED_PERFORMANCE'
IN_ACTIVE = 'IN_ACTIVE_PERFORMANCE'
IN_PREVIOUS = 'IN_PREVIOUS_PERFORMANCE'
FULL_BACKUP_REQUIRED = 'FULL_BACKUP_REQUIRED'          # never overridable by an acknowledgement
UNRECOVERABLE_ASSOCIATION = 'UNRECOVERABLE_ASSOCIATION'
IN_TRANSACTION = I.IN_USE
SONG_NOT_RETAINED = 'song_not_retained'


def handle(kind: str, song_id: str, ref: str) -> str:
    """The opaque, stable identifier of a removable working record (`tw-`) or of a song's whole working set (`tr-`). It is derived from the
    record itself, so it never denotes a different record after a change, and it carries no digest, path or internal structure."""
    h = hashlib.sha256(json.dumps([kind, song_id, ref], separators=(',', ':')).encode()).hexdigest()[:24]
    return ('tr-' if kind == RESET else 'tv-' if kind == 'revision' else 'tw-') + h


def is_timing_selection(selection) -> bool:
    return isinstance(selection, (list, tuple)) and bool(selection) and all(isinstance(s, str) and s.startswith(HANDLE_PREFIXES) for s in selection)


def recovery(inv: I.Inventory, song: I.SongEntry | None) -> dict:
    """The operator-facing recovery coverage of a song, mapped from the ONE coverage rule (`inventory.coverage`); nothing is recomputed here.

    `state` is the overall recovery of the song (complete song recovery): full (one verified Full backup of the song as it is now),
    performance (a verified Performance backup is all that is needed and exists), partial, stale, missing or unrecoverable. It is NEVER a
    substitute for the obligations, which are judged independently, each on a single verified receipt (receipts are never combined):
    `covers_playback` (the playback scope and its pinned approved revisions), `covers_editing` (editable material, working timing knowledge
    and unpinned revisions, which only a Full backup can carry), and `by_profile` (the receipt, if any, whose Performance and whose Full
    archive each satisfies playback). A song can have valid Performance coverage while its overall state is partial. Identity is judged by the
    structural fingerprints the receipts bind (logical revision identities and digests), so equal bytes under another logical identity are
    not covered. Recoverability is never playback readiness."""
    empty = {'state': MISSING, 'receipt': None, 'covers_playback': False, 'covers_editing': False, 'unbacked': [], 'covered': frozenset(),
             'profile': None, 'playback_receipt': None, 'editing_receipt': None, 'by_profile': {'performance': None, 'full': None}}
    if song is None or song.archived:
        return empty
    cov = I.coverage(inv, song)
    receipt = inv.receipt(cov['receipt']) if cov['receipt'] else None
    unbacked = list(cov['unbacked_roles'])
    lost = bool(cov['unrecoverable'] or song.association_unreconstructable)
    if lost:
        state = UNRECOVERABLE
    elif cov['state'] == I.BACKED_UP:
        state = FULL if receipt is not None and receipt.profile == 'full' else PERFORMANCE
    elif cov['state'] == I.PARTLY_BACKED_UP:
        state = PARTIAL
    elif cov['state'] == I.CHANGED:
        state = STALE
    else:
        state = MISSING
    return {'state': state, 'receipt': cov['receipt'], 'unbacked': unbacked, 'covered': cov['covered'],
            'profile': receipt.profile if receipt is not None else None,
            'playback_receipt': cov['playback_receipt'], 'editing_receipt': None if lost else cov['editing_receipt'],
            'by_profile': dict(cov['by_profile']),
            'covers_playback': cov['playback_receipt'] is not None,
            'covers_editing': cov['editing_receipt'] is not None and not lost}


def _is_working_root(name: str) -> bool:
    return name.startswith(('timing-observation:', 'timing-candidate:'))


def classify(inv: I.Inventory, d: str, own: set, removed: dict) -> str:
    """ONE document for a removal: 'freed' (only the removed records keep it), 'joint' (also kept by another WORKING record outside this
    removal: freed only when that one is removed too), 'protected' (kept by anything else: an approved revision, a published build, a pin, a
    transaction, a selection, another song's approved knowledge, or by a retention the appliance does not understand)."""
    roots = set(inv.timing_roots.get(d, ()))
    if not roots:
        return 'protected'
    left = roots - removed.get(d, own)
    if not left:
        return 'freed'
    return 'joint' if all(_is_working_root(r) for r in left) else 'protected'


def _own(r) -> set:
    """The retention root names ONE record contributes: an approved revision names its revision document and its profile document under two
    root names of its song."""
    return {r.own_root, f'timing-profile:{r.song_id}'} if r.kind == 'revision' else {r.own_root}


def _entry(inv, handle_id):
    for w in inv.working:
        if handle_id == w.reset_handle:
            return w, None
        for it in w.items + w.revisions:
            if it.handle == handle_id:
                return w, it
    return None


@dataclass(frozen=True)
class TimingItem(R.Item):
    song_id: str = ''
    detail: dict = field(default_factory=dict)

    def view(self) -> dict:
        v = R.Item.view(self)
        v.update({'song_id': self.song_id, **self.detail})
        return v


def _count_text(recs) -> list:
    obs = sum(1 for r in recs if r.kind == 'observation')
    cand = sum(1 for r in recs if r.kind == 'candidate')
    out = []
    if obs:
        out.append(f'{obs} rehearsal observation(s)')
    if cand:
        out.append(f'{cand} working timing profile version(s)')
    return out


def plan(inv: I.Inventory, selection) -> R.Plan | None:
    """Review a selection of working timing records and/or song-level resets. None when the request itself is malformed (unknown handle,
    empty, too long, duplicate, a reset together with a record of the same song, or a handle the appliance does not hold). Nothing is
    selected for the operator, the review removes nothing and an ineligible item is listed with its reasons."""
    if not isinstance(selection, (list, tuple)) or not 1 <= len(selection) <= R.MAX_SELECTION or len(set(selection)) != len(selection):
        return None
    found = []
    for h in selection:
        e = _entry(inv, h) if isinstance(h, str) else None
        if e is None:
            return None
        found.append((h, *e))
    resets = {w.song_id for _, w, it in found if it is None}
    if any(it is not None and w.song_id in resets for _, w, it in found):
        return None                                         # one mutation path per song and review: a reset already includes its records
    if any(it is not None and it.kind == 'revision' for _, _, it in found) and not all(it is not None and it.kind == 'revision' for _, _, it in found):
        return None                                         # approved knowledge is reviewed on its own, never together with working data
    removed: dict = {}                                      # digest -> own roots removed by THIS selection
    taken: dict = {}                                        # digest -> how many retained records THIS selection removes
    chosen = []
    for h, w, it in found:
        recs = w.items if it is None else (it,)
        chosen.append((h, w, it, recs))
        for r in recs:
            for d in (r.digests or (r.digest,)):
                removed.setdefault(d, set()).update(_own(r))
                taken[d] = taken.get(d, 0) + 1
    size = lambda ds: sum(inv.assets[d].size for d in ds if d in inv.assets)
    items, freed_all, backed_all = [], set(), set()
    for h, w, it, recs in chosen:
        song = inv.song(w.song_id)
        rc = recovery(inv, song)
        prot = []
        if song is None or song.archived:
            prot.append(SONG_NOT_RETAINED)
        if w.in_use:
            prot.append(IN_TRANSACTION)
        if not recs:
            prot.append(NOTHING_TO_REMOVE)
        if it is not None and it.kind == 'revision':
            if it.approved_current:
                prot.append(CURRENT_APPROVED)
            if it.pinned_by:
                prot.append(USED_BY_PERFORMANCE)
            if it.in_active:
                prot.append(IN_ACTIVE)
            if it.in_previous:
                prot.append(IN_PREVIOUS)
            if song is not None and (song.association_unreconstructable or rc['state'] == UNRECOVERABLE):
                prot.append(UNRECOVERABLE_ASSOCIATION)
        ok = not prot
        revision = it is not None and it.kind == 'revision'
        digests = {d for r in recs for d in (r.digests or (r.digest,))}
        klass = {d: classify(inv, d, set().union(*(_own(r) for r in recs if d in (r.digests or (r.digest,)))), removed) for d in digests if d in inv.assets}
        if revision:                                         # another retained RECORD (any song) naming a document keeps it, whatever the root names say
            klass = {d: ('protected' if inv.timing_refs.get(d, 0) > taken.get(d, 0) else c) for d, c in klass.items()}
        fr = {d for d, c in klass.items() if c == 'freed'}
        er = inv.receipt(rc['editing_receipt']) if rc['editing_receipt'] else None
        covered = er is not None and rc['covers_editing'] and digests <= set(er.closure)      # ONE verified Full receipt of the exact current state
        name = song.label if song else w.song_id
        if revision and not covered:
            prot.append(FULL_BACKUP_REQUIRED)                # approved musical knowledge: a verified Full backup of the song as it is now, never acknowledged away
            ok = False
        kind = RESET if it is None else REVISION if revision else OBSERVATION if it.kind == 'observation' else CANDIDATE
        if revision:
            label = f'Approved timing revision {it.number} of {name}'
            remove = [f'approved timing revision {it.number} ({"retired" if it.state == "retired" else "superseded"}; its number is never reused)']
        elif it is None:
            label, remove = f'Rehearsal knowledge of {name}', _count_text(recs)
        elif it.kind == 'observation':
            label, remove = f'Rehearsal observation {it.number} of {name}', ['1 rehearsal observation']
        else:
            label, remove = f'Working timing profile version {it.number} of {name}', ['1 working timing profile version']
        clears = any(r.current for r in recs)
        if revision:
            keep = [f'{w.approved_revisions - len(recs)} other approved timing revision(s) of this song; the current one is never removed',
                    'every published performance and its timing pins', 'rehearsal observations and working profiles',
                    'rendered cues and song audio']
            if it.candidates_based_on:
                keep.append(f'{it.candidates_based_on} working profile version(s) that began from this revision keep that history unchanged')
        else:
            keep = [f'{w.approved_revisions} approved timing revision(s); none is removed',
                    'published performances and their timing pins are unchanged', 'rendered cues and song audio are unchanged']
        if w.association_cues and not clears and not revision:
            keep.append('the working association of the current working profile')
        detail = {'removes': remove, 'remains': keep, 'clears_working_association': clears,
                  'recovery': rc['state'], 'covered_by_verified_backup': covered,
                  'frees_storage': bool(fr) and ok,
                  'shared_with_other_working_bytes': size(d for d, c in klass.items() if c == 'joint'),
                  'approved_revisions_untouched': w.approved_revisions - (len(recs) if revision else 0), 'pinned_revisions_untouched': w.pinned_revisions}
        if revision:
            detail.update({'removes_approved_knowledge': True, 'revision': it.number, 'revision_state': it.state,
                           'build_dependencies': list(it.pinned_by), 'candidate_dependencies': it.candidates_based_on,
                           'applicable_backup': {'receipt': rc['editing_receipt'], 'kind': 'full', 'covers_this_revision': covered},
                           'shared_documents_retained_bytes': size(d for d, c in klass.items() if c == 'protected'),
                           'future_recovery': ('The revision can be recovered only from the verified Full backup that covers it. This appliance '
                                               'keeps its number reserved, so a later revision never reuses it.')})
        items.append(TimingItem(h, kind, label, ok, tuple(prot), rc['state'], rc['editing_receipt'] if covered else rc['receipt'], () if covered else tuple(rc['unbacked'] or [I.EDITABLE]),
                                size(fr) if ok else 0, ('approved_timing_revision',) if revision else ('working_timing',), ok and not covered, size(klass),
                                size(d for d, c in klass.items() if c == 'protected'), size(d for d, c in klass.items() if c == 'joint'),
                                size(fr) if ok and covered else 0, size(fr) if ok and not covered else 0, w.song_id, detail))
        if ok:
            freed_all |= fr
            if covered:
                backed_all |= fr
    executable = bool(items) and all(i.eligible for i in items)
    freed = sorted(freed_all)
    subset = size(freed)
    freed_bytes = subset if executable else 0
    fb = size(backed_all) if executable else 0
    ack = any(i.ack_required for i in items) or any(i.kind == REVISION for i in items)     # approved knowledge: a separate, explicit second confirmation
    basis = {'op': R.REMOVE, 'kind': 'timing', 'rev': inv.revision,
             'items': [[i.entity_id, i.eligible, list(i.protected_by), i.backup, i.covered_by, list(i.unbacked_roles),
                        i.detail['covered_by_verified_backup'], i.detail['approved_revisions_untouched'],
                        i.detail['pinned_revisions_untouched']] for i in items],
             'freed': freed, 'bytes': subset, 'backed': sorted(backed_all),
             'removed': sorted([d, sorted(v)] for d, v in removed.items())}
    rid = hashlib.sha256(json.dumps(basis, sort_keys=True, separators=(',', ':')).encode()).hexdigest()[:32]
    return R.Plan(R.REMOVE, inv.revision, tuple(items), freed_bytes, rid, ack, fb, freed_bytes - fb, subset)


def revision_protection(inv: I.Inventory, song_id: str, digests, receipt) -> str | None:
    """PR 40 F10, the ONE rule for 'a verified Full backup covers this approved revision as the song is now', shared by the review (above) and
    by the store's authoritative mutation boundary. `digests` are the revision's two document keys (inventory form), `receipt` the receipt id the
    caller claims; a claim never establishes protection, only the current coverage evaluation does. A stable reason, or None when protected."""
    song = inv.song(song_id) if inv is not None else None
    if song is None:
        return 'TIMING_KNOWLEDGE_NOT_UNDERSTOOD'
    cov = I.coverage(inv, song)
    if cov['unrecoverable'] or song.association_unreconstructable:
        return 'TIMING_KNOWLEDGE_NOT_FAITHFULLY_RECOVERABLE'
    er = inv.receipt(cov['editing_receipt']) if cov['editing_receipt'] else None
    if er is None or not cov['covers_editing'] or receipt is None or receipt != er.receipt_id or not set(digests) <= set(er.closure):
        return FULL_BACKUP_REQUIRED
    return None


def selected_records(inv: I.Inventory, selection) -> list:
    """[(handle, song_id, kind, ref)] in a deterministic execution order, from handles already validated by `plan`: per song, observations then
    candidates (each by reference); a reset names the whole working set of its song."""
    out = []
    for h in selection:
        w, it = _entry(inv, h)
        out.append((h, w.song_id, 'reset' if it is None else it.kind, None if it is None else it.ref))
    order = {'observation': 0, 'candidate': 1, 'reset': 2, 'revision': 3}
    return sorted(out, key=lambda x: (x[1], order[x[2]], x[3] or ''))
