"""Operator-facing views of the durable library (V4.2): the inspection content a management device may show, and the
logical `Inventory` the existing storage contracts (V4.1) review. Pure functions of an immutable `Snapshot`: no I/O, no
lock, no hashing, so serving them can never wait for a transaction or touch playback.

A device sees songs, setlists, builds and states; never paths, digests, manifests or directories. Capability is stated
honestly: what exists (inspection) and what does not (publish, activate and rollback have no controller operation yet;
export, restore and archival are V4.3)."""
from ..storage import inventory as I
from .store import Snapshot

MAX_ROWS = 64
MAX_PROBLEMS = 8


def _build_label(snap: Snapshot, rec) -> str:
    sl = next((s for s in snap.library.setlists if s.setlist_id == rec.setlist_id), None) if snap.library else None
    return sl.label if sl else rec.setlist_id


def library_view(snap: Snapshot) -> dict:
    """The content of `inspect.library` over the real store."""
    lib = snap.library
    probs = [{'code': p.code, 'subject': p.subject} for p in snap.problems[:MAX_PROBLEMS]]
    builds = []
    for rec in snap.builds:
        ok, why = snap.playback.get(rec.build_id, (False, ('UNKNOWN',)))
        builds.append({'build_id': rec.build_id, 'setlist_id': rec.setlist_id, 'label': _build_label(snap, rec),
                       'library_generation': rec.library_generation, 'active': rec.build_id == snap.active,
                       'previous': rec.build_id == snap.previous, 'playback_supported': ok,
                       'playback_unavailable_because': list(why)})

    def selected(bid):
        rec = next((b for b in snap.builds if b.build_id == bid), None)
        if rec is None:
            return None
        row = next(b for b in builds if b['build_id'] == bid)
        return {'build_id': bid, 'label': row['label'], 'playback_supported': row['playback_supported']}
    songs = [] if lib is None else [{'id': s.song_id, 'label': s.label, 'published_revisions': len(s.revisions),
                                      'has_draft': s.draft is not None}
                                     for s in sorted(lib.songs, key=lambda x: (x.label or '', x.song_id))]
    sls = [] if lib is None else [{'id': s.setlist_id, 'label': s.label, 'songs': len(s.songs)}
                                  for s in sorted(lib.setlists, key=lambda x: (x.label, x.setlist_id))]
    return {
        'available': snap.state != 'unavailable',
        'state': snap.state,
        'revision': snap.revision,                      # the ONE domain revision: library generation + selection sequence
        'library_generation': snap.generation,
        'selection': {'active': selected(snap.active), 'previous': selected(snap.previous), 'starts_audio': False},
        'total': {'songs': len(songs), 'setlists': len(sls), 'builds': len(builds)},
        'truncated': max(len(songs), len(sls), len(builds)) > MAX_ROWS,
        'songs': songs[:MAX_ROWS], 'setlists': sls[:MAX_ROWS], 'builds': builds[:MAX_ROWS],
        'integrity': {'ok': not snap.problems, 'recovery_required': snap.state == 'unavailable',
                      'problems': probs, 'problems_total': len(snap.problems)},
        'pending_transactions': len(snap.pending),
        'capabilities': {'inspect': 'available', 'publish_build': 'unavailable', 'activate': 'unavailable',
                         'rollback': 'unavailable', 'export': 'unavailable', 'restore': 'unavailable',
                         'archive': 'unavailable', 'remove': 'unavailable'},
    }


def inventory_from_snapshot(snap: Snapshot) -> I.Inventory | None:
    """The logical inventory of retained material the V4.1 contracts review: songs with the digests they hold, the
    performances the active and previous builds pin (protected even if the retained setlist has since changed), pins and
    outstanding transactions. Sizes are the catalog's recorded physical sizes; each stored asset appears once."""
    lib = snap.library
    if lib is None or snap.state == 'unavailable':
        return None
    key = lambda d: f'sha256:{d}'
    stored = {key(d): I.StoredAsset(key(d), o.size, o.category) for d, o in snap.objects.items()}
    by_id = {a.asset_id: a for a in lib.assets}
    pinned = {d for d in snap.pins}
    held_by_txn = {d for d, roots in snap.roots.items() if any(r.startswith('pending:') for r in roots)}
    songs = []
    for s in lib.songs:
        play = {key(by_id[l.asset_id].digest.value) for r in s.revisions for c in r.cues for l in c.layers}
        edit = {key(by_id[l.asset_id].digest.value) for c in (s.draft.cues if s.draft else ()) for l in c.layers} - play
        assets = {d: I.PLAYBACK for d in play} | {d: I.EDITABLE for d in edit}
        raw = {d[7:] for d in assets}
        songs.append(I.SongEntry(s.song_id, s.label or s.song_id, len(s.revisions), assets, False, s.draft is not None,
                                 bool(raw & pinned), bool(raw & held_by_txn)))
    drafts = ()
    sls = []
    in_build = {}
    for role, bid in ((I.CURRENT, snap.active), (I.PREVIOUS, snap.previous)):
        rec = next((b for b in snap.builds if b.build_id == bid), None)
        if rec is not None:
            in_build[bid] = role
    # the performances a selection pins: song identities from the published build, regardless of the retained setlist
    for bid, role in in_build.items():
        rec = next(b for b in snap.builds if b.build_id == bid)
        sls.append(I.SetlistEntry(f'build:{bid}', _build_label(snap, rec), tuple(snap.build_songs.get(bid, ())), role))
    for x in lib.setlists:
        sls.append(I.SetlistEntry(x.setlist_id, x.label, tuple(x.songs), None))
    return I.Inventory(snap.revision, stored, tuple(songs), tuple(sls), drafts, ())


def storage_view(store, shared):
    """A V4.1 `StorageView` over the real store: the inventory is rebuilt only when the snapshot changes (in memory;
    the revision it carries is the store's one domain revision) and the health comes from the shared ledger. Pair it
    with `lambda: library_view(store.snapshot())` as the `library` argument of the controller's StorageProvider."""
    from ..storage.view import StorageView
    memo = {}

    def inventory():
        snap = store.snapshot()
        if memo.get('snap') is not snap:
            memo['snap'], memo['inv'] = snap, inventory_from_snapshot(snap)
        return memo['inv']

    def parts():
        use = shared.ledger.usage()
        return {'temporary': use.get('temporary', 0), 'disposable': use.get('temporary', 0)}
    return StorageView(shared.ledger, inventory, parts)
