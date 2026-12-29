"""Operator-facing views of the durable library (V4.2): the inspection content a management device may show, and the
logical `Inventory` the existing storage contracts (V4.1) review. Pure functions of an immutable `Snapshot`: no I/O, no
lock, no hashing, so serving them can never wait for a transaction or touch playback.

A device sees songs, setlists, builds and states; never paths, digests, manifests or directories. Capability is stated
honestly: what exists (inspection) and what does not (publish, activate and rollback have no controller operation yet;
export, restore and archival are V4.3)."""
from ..domain import fingerprint as FP
from ..domain import reconstruction as RC
from ..storage import inventory as I
from . import errors as E
from . import timing_records as TR
from . import timing_retention as TRT
from .store import Snapshot

# Problems that mean the retention graph is NOT fully understood: no reclaimable figure may then be offered.
RETENTION_UNCERTAIN = (E.PENDING_UNREADABLE, E.BUILD_CORRUPT, E.BUILD_MISSING, E.SELECTION_DANGLING, E.SELECTION_CORRUPT,
                       E.UNSAFE_LAYOUT, E.CATALOG_CORRUPT, E.CATALOG_UNSUPPORTED, E.COMMIT_UNCONFIRMED, E.UNEXPLAINED_MANIFEST,
                       E.TIMING_DOCUMENT_INVALID)
# What each kind of derived root is called to an operator (never a path or an identity).
_ROOT_NAMES = (('pin', 'pinned'), ('pending:', 'in_transaction'), ('build:', 'in_published_build'),
               ('active', 'selected'), ('previous', 'selected'), ('capture:', 'retained_capture'),
               ('take:', 'retained_take'), ('timing-observation:', 'retained_timing'), ('timing-candidate:', 'retained_timing'),
               ('timing-profile:', 'retained_timing'), ('timing-revision:', 'retained_timing'), ('arrangement:', 'retained_arrangement'), ('layer_stem:', 'retained_stem'))


def retention_understood(snap: Snapshot) -> tuple:
    """(understood, reason codes). Pure read of the snapshot."""
    bad = sorted({p.code for p in snap.problems if p.code in RETENTION_UNCERTAIN})
    return (not bad and not snap.unreconciled and snap.state != 'unavailable'), tuple(bad)

MAX_ROWS = 64
MAX_PROBLEMS = 8


def _build_label(snap: Snapshot, rec) -> str:
    sl = next((s for s in snap.library.setlists if s.setlist_id == rec.setlist_id), None) if snap.library else None
    return sl.label if sl else rec.setlist_id


_MEMO: tuple = (None, None)       # (snapshot, inventory), replaced as ONE value so a concurrent reader never pairs them wrongly


def _inventory_of(snap: Snapshot):
    """The inventory of a snapshot, derived once per snapshot (pure and in memory; a stale snapshot is never reused)."""
    global _MEMO
    memo = _MEMO
    if memo[0] is not snap:
        memo = _MEMO = (snap, inventory_from_snapshot(snap))
    return memo[1]


def timing_page_of(store):
    """The bounded `inspect.timing_retention` page of ONE snapshot (the inventory is memoised per snapshot)."""
    def page(cursor, song_id):
        snap = store.snapshot()
        return TRT.timing_page(snap, _inventory_of(snap), cursor=cursor, song_id=song_id)
    return page


def library_view(snap: Snapshot, capabilities: dict | None = None) -> dict:
    """The content of `inspect.library` over the real store. `capabilities` overrides what the wiring actually provides
    (V4.3: export, restore and archival are 'available' only when a backup service is attached)."""
    lib = snap.library
    probs = [{'code': p.code, 'subject': p.subject} for p in snap.problems[:MAX_PROBLEMS]]
    builds = []
    for rec in snap.builds:
        ok, why = snap.playback.get(rec.build_id, (False, ('UNKNOWN',)))
        state, reasons = snap.readiness.get(rec.build_id, ('damaged', ('UNKNOWN',)))
        missing, pinned = snap.build_capabilities.get(rec.build_id, ((), 0))
        builds.append({'build_id': rec.build_id, 'setlist_id': rec.setlist_id, 'label': _build_label(snap, rec),
                       'library_generation': rec.library_generation, 'active': rec.build_id == snap.active,
                       'previous': rec.build_id == snap.previous,
                       # four independent facts, never one flag: can the engine represent it (format), is it intact
                       # (integrity), has it passed preparation in this session, and is playback implemented here
                       'playback_supported': ok, 'playback_unavailable_because': list(why),
                       'integrity': 'damaged' if state == 'damaged' else 'intact_or_unverified',
                       'prepared': state == 'prepared', 'playback_ready': ok and state == 'prepared',
                       'not_ready_because': list(reasons),
                       # which required capabilities this release lacks (named, never implied) and how many approved timing revisions the build
                       # pins (T3): a pinned build is verifiable and retained, and still not playable until adaptive timing is implemented
                       'missing_capabilities': list(missing), 'timing_pins': pinned})

    def selected(bid):
        rec = next((b for b in snap.builds if b.build_id == bid), None)
        if rec is None:
            return None
        row = next(b for b in builds if b['build_id'] == bid)
        return {'build_id': bid, 'label': row['label'], 'playback_supported': row['playback_supported'],
                'prepared': row['prepared'], 'playback_ready': row['playback_ready'],
                'integrity': row['integrity'], 'not_ready_because': row['not_ready_because']}
    songs = [] if lib is None else [{'id': s.song_id, 'label': s.label, 'published_revisions': len(s.revisions),
                                      'has_draft': s.draft is not None,
                                      # V4T T6: 'unavailable' (timing not enabled: nothing claimed), 'none' (no knowledge), 'knowledge' (see `timing`)
                                      'timing': TRT.song_state(snap, s.song_id)}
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
        'retention': {'understood': retention_understood(snap)[0], 'uncertain_because': list(retention_understood(snap)[1])},
        'unreconciled_commit': snap.unreconciled,
        'pending_transactions': len(snap.pending),
        'timing': TRT.timing_view(snap, _inventory_of(snap)),
        'capabilities': {'inspect': 'available', 'publish_build': 'unavailable', 'activate': 'unavailable',
                         'rollback': 'unavailable', 'export': 'unavailable', 'restore': 'unavailable',
                         'archive': 'unavailable', 'remove': 'unavailable', **(capabilities or {})},
    }


def _retained_by_roots(snap: Snapshot) -> dict:
    """digest -> operator-facing names of the NON-entity roots that keep it (pins, transactions, retained builds,
    selections, reserved extension roots), derived from the authoritative retention graph the collector also uses."""
    out = {}
    for d, roots in snap.roots.items():
        names = set()
        for r in roots:
            for prefix, name in _ROOT_NAMES:
                if r == prefix or (prefix.endswith(':') and r.startswith(prefix)):
                    names.add(name)
        if names:
            out[f'sha256:{d}'] = tuple(sorted(names))
    return out


def _song_provenance(snap: Snapshot, song_id: str) -> tuple:
    """The capability provenance that applies to a song NOW (D-T5-5, F06): the unsupported required names and reserved metadata of every retained
    build that includes it plus what the song itself retains. A conflict between two sources is not provenance anybody can restore, so it is
    represented by a value no archive can carry (coverage is then conservatively withheld). Pure, from the snapshot."""
    names, reserved, conflict = set(), {}, False
    sources = [(n, r) for b, (n, r) in snap.build_provenance.items() if song_id in snap.build_songs.get(b, ())]
    tc = getattr(snap, 'timing', None)
    if tc is not None and song_id in tc.provenance:
        sources.append((tc.provenance[song_id].names, tc.provenance[song_id].reserved))
    for n, r in sources:
        names.update(n)
        for k, v in r.items():
            if k in reserved and reserved[k] != v:
                conflict = True
            reserved[k] = v
    return (tuple(sorted(names)) + (('!conflict',) if conflict else ()), reserved)


def inventory_from_snapshot(snap: Snapshot) -> I.Inventory | None:
    """The logical inventory of retained material the V4.1 contracts review, derived from the SAME retention graph as
    physical collection: songs with the digests they hold; every published build as a retained performance (the active
    and previous ones with their role, inactive ones protect their songs as well); and the non-entity roots (pins,
    transactions, builds, selections, reserved extensions) as holders, so content any of them keeps is never reclaimable
    and shared content is counted once. None when the retention graph is not understood: a limitation is exposed
    instead of an estimate, and nothing is then offered as reclaimable. Sizes are the catalog's recorded sizes."""
    lib = snap.library
    if lib is None or snap.state == 'unavailable' or not retention_understood(snap)[0]:
        return None
    key = lambda d: f'sha256:{d}'
    stored = {key(d): I.StoredAsset(key(d), o.size, o.category) for d, o in snap.objects.items()}
    by_id = {a.asset_id: a for a in lib.assets}
    pinned = {d for d in snap.pins}
    held_by_txn = {d for d, roots in snap.roots.items() if any(r.startswith('pending:') for r in roots)}
    songs = []
    pinned_builds = tuple(snap.build_timing.values())            # (entries, pins) of every retained build that pins timing (authoritative; no I/O)
    for s in lib.songs:
        play = {key(by_id[l.asset_id].digest.value) for r in s.revisions for c in r.cues for l in c.layers}
        edit = {key(by_id[l.asset_id].digest.value) for c in (s.draft.cues if s.draft else ()) for l in c.layers} - play
        # V4T T4: the song's timing dependencies. The playback scope is the union of the pins of every retained build that includes the
        # song's LATEST revision (a build of an older revision does not redefine the current scope); every retained timing record is an
        # editable obligation. A physical object is classified once, PLAYBACK first; the editable obligation stays logically separate.
        ts = snap.timing.song(s.song_id) if snap.timing is not None else None
        try:
            scope = RC.scope_pins(pinned_builds, s.song_id, s.revisions[-1].revision_id) if s.revisions else ()
            timing = (RC.playback_component(scope), RC.full_component(s.song_id, ts, scope))
        except RC.TimingIdentityError:
            return None                                          # contradictory timing facts: nothing is offered as reclaimable
        play_t = {key(d) for p in scope for d in (p.revision_digest, p.profile_digest)}
        all_t = {key(d) for d in ts.digests()} if ts is not None else set()
        edit_t = {key(d) for d in RC.editable_obligations(ts, scope)}         # logical editable obligations (not every retained document)
        assets = {d: I.PLAYBACK for d in play | play_t} | {d: I.EDITABLE for d in (edit | all_t) - play - play_t}
        raw = {d[7:] for d in assets}
        # created or approved material (a draft, or content the appliance itself holds as created) is never silently
        # re-obtainable from a USB import, so removing it unbacked needs the separate acknowledgement (ADR 0020)
        extra = FP.has_editable_material(lib, s.song_id)
        made = extra or bool(all_t) or any(snap.objects[d].category == 'created' for d in raw if d in snap.objects)
        unrecon = ts is not None and TR.association_status(ts, s, lib)['state'] == TR.UNRECONSTRUCTABLE
        prov_now = _song_provenance(snap, s.song_id)
        bound = bool(prov_now[0] or prov_now[1])
        pfp, efp = FP.song_fingerprints(lib, s.song_id, timing, prov_now if bound else None)
        songs.append(I.SongEntry(s.song_id, s.label or s.song_id, len(s.revisions), assets, made, s.draft is not None,
                                 bool(raw & pinned), bool(raw & held_by_txn), False, pfp, efp, extra,
                                 bool(ts is not None and not ts.empty), frozenset(edit_t), frozenset(play_t), bound, unrecon))
    sls = []
    # every published build is a retained performance whose songs are those it pinned, regardless of what the editable
    # setlists say now: active and previous with their role, every other one as another retained performance
    for rec in snap.builds:
        role = I.CURRENT if rec.build_id == snap.active else I.PREVIOUS if rec.build_id == snap.previous else None
        sls.append(I.SetlistEntry(f'build:{rec.build_id}', _build_label(snap, rec),
                                  tuple(snap.build_songs.get(rec.build_id, ())), role))
    for x in lib.setlists:
        sls.append(I.SetlistEntry(x.setlist_id, x.label, tuple(x.songs), None))
    live = {s.song_id for s in lib.songs}
    seen_archived = set()
    for t in sorted(snap.tombstones, key=lambda x: -x.seq):                              # an archived song is a record that holds no local bytes
        if t.summary or t.song_id in seen_archived:        # the compaction summary names no song; the latest tombstone of a song speaks for it
            continue
        seen_archived.add(t.song_id)
        if t.song_id not in live:
            songs.append(I.SongEntry(t.song_id, t.label, t.revision_index, {}, True, archived=True))
    receipts = []
    for r in snap.receipts:
        receipts.append(I.Receipt(r.receipt_id, {s: i for s, i, _ in r.songs}, r.profile,
                                  r.status if r.status in ('verified', 'failed', 'cancelled', 'unverified', 'interrupted')
                                  else 'unverified', frozenset(key(d) for d in r.closure), r.media_label,
                                  r.exported_bytes, None, {sid: (p, e) for sid, p, e in r.fingerprints}, r.build_id))
    working, troots, trefs = TRT.working_inventory(snap, key)
    return I.Inventory(snap.revision, stored, tuple(songs), tuple(sls), (), tuple(receipts), {}, _retained_by_roots(snap), working, troots, trefs)


def storage_view(store, shared, cache_parts=None):
    """A V4.1 `StorageView` over the real store: the inventory is rebuilt only when the snapshot changes (in memory;
    the revision it carries is the store's one domain revision) and the health comes from the shared ledger. Pair it
    with `lambda: library_view(store.snapshot())` as the `library` argument of the controller's StorageProvider.

    Category attribution: the ledger's `temporary` category is the STORE's staging and intents only, so it is reported
    as it is. `cache_parts()` (optional, collector-fed) returns the temporary bytes that live INSIDE the cache root
    (`{'temporary': n, 'disposable': n}`); only those are re-attributed out of `usb_cache`. Store staging is never
    re-labelled as cache staging, and no byte is shown in two categories."""
    from ..storage.view import StorageView
    memo = {}

    def inventory():
        snap = store.snapshot()
        if memo.get('snap') is not snap:
            memo['snap'], memo['inv'] = snap, inventory_from_snapshot(snap)
        return memo['inv']

    def parts():
        use = shared.ledger.usage()
        cp = dict(cache_parts()) if cache_parts else {}
        return {'temporary': cp.get('temporary', 0), 'disposable': use.get('temporary', 0) + cp.get('disposable', 0)}
    return StorageView(shared.ledger, inventory, parts)
