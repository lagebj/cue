"""V4T T6: the per-song timing RETENTION view of the durable library, and the working-timing entities the storage review selects.

Pure functions of an immutable `Snapshot` (and the `Inventory` derived from it): no I/O, no lock, no hashing, no scan, so serving the view
can never wait for a transaction, compete with playback or touch a device. There is NO shadow inventory: every figure derives from the
snapshot's authoritative records and its derived retention roots (`snap.roots`, the graph the collector, the inventory, the backup closure
and the build protection also use), and recovery coverage is the ONE rule `inventory.coverage` (mapped, never recomputed).

The vocabulary is the operator's (rehearsal observations, working and approved timing profiles, used by published performances,
protected, backed up, estimated storage freed). Digests and record names appear only under `technical`, for diagnostics.

What this view never does: offer an action that does not exist (every `removal.available` is decided by the same review the removal
uses), promise storage that sharing would keep, conflate current with approved, retired with deleted, unused with unprotected, archived
with verified, recoverable with playable, or a timing revision with a rendered cue."""
from ..domain import reconstruction as RC
from ..storage import inventory as I
from ..storage import timing_review as TRV
from . import timing_records as TR

LIM = TR.limits()
MAX_ROWS = 64                      # songs shown; the same bound as the rest of inspect.library (a `truncated` flag says so)

# stable reason codes ---------------------------------------------------------------------------------------------------------------
TIMING_NOT_ENABLED = 'TIMING_NOT_ENABLED'                      # the store has not made the explicit one-way transition: no statement about knowledge
STORE_UNAVAILABLE = 'STORE_UNAVAILABLE'
RETENTION_NOT_UNDERSTOOD = 'RETENTION_NOT_UNDERSTOOD'          # no reclaimable figure and no coverage claim is made
# why an approved revision is protected (any of them; none is overridable by a confirmation)
USED_BY_PERFORMANCE = 'USED_BY_PUBLISHED_PERFORMANCE'
IN_ACTIVE_PERFORMANCE = 'IN_ACTIVE_PERFORMANCE'
IN_PREVIOUS_PERFORMANCE = 'IN_PREVIOUS_PERFORMANCE'
CURRENT_APPROVED = 'CURRENT_APPROVED_PROFILE'
SHARES_PINNED_DOCUMENTS = 'SHARES_DOCUMENTS_WITH_PINNED_REVISION'
RETAINED_KNOWLEDGE = 'APPROVED_KNOWLEDGE_IS_RETAINED'          # approved knowledge is never automatically removed, condensed or replaced
# why removal of an approved revision is not offered: the ONE open contract conflict (ADR 0043 "T6 implementation record", D-T6-1)
D_T6_1 = 'D-T6-1'


def song_labels(snap) -> dict:
    return {s.song_id: (s.label or s.song_id) for s in snap.library.songs} if snap.library else {}


def pins_by_revision(snap) -> dict:
    """(song_id, revision_id) -> sorted build ids of every RETAINED build that pins it (published, active, previous alike)."""
    out: dict = {}
    for bid, (_entries, pins) in sorted(snap.build_timing.items()):
        for p in RC.pins_of(pins):
            out.setdefault((p.song_id, p.revision_id), []).append(bid)
    return out


def working_inventory(snap, key) -> tuple:
    """(WorkingSong tuple, timing_roots, timing_refs) for the storage review: the removable working records of every song, its approved revisions
    as separately reviewable items (ADR 0046), and for every timing document EVERY derived root name that keeps it and how many retained records
    name it. Empty when timing is not enabled or the song holds nothing removable."""
    if snap.timing is None or snap.library is None:
        return (), {}, {}
    labels = song_labels(snap)
    pinned = pins_by_revision(snap)
    out, roots, refs = [], {}, {}
    for sid, ts in sorted(snap.timing.songs.items()):
        for d in ts.digests():
            roots[key(d)] = tuple(snap.roots.get(d, ()))
        for o in ts.observations:
            refs[key(o.digest)] = refs.get(key(o.digest), 0) + 1
        for c in ts.candidates:
            refs[key(c.digest)] = refs.get(key(c.digest), 0) + 1
        for r in ts.revisions:
            for d in (r.revision_digest, r.profile_digest):
                refs[key(d)] = refs.get(key(d), 0) + 1
    for sid, ts in sorted(snap.timing.songs.items()):
        if sid not in labels:
            continue
        items = []
        for n, o in enumerate(ts.observations, 1):
            items.append(I.WorkingItem(TRV.handle('observation', sid, o.digest), sid, 'observation', o.digest, key(o.digest),
                                       f'timing-observation:{sid}', n))
        for n, c in enumerate(ts.candidates, 1):
            items.append(I.WorkingItem(TRV.handle('candidate', sid, c.candidate_id), sid, 'candidate', c.candidate_id, key(c.digest),
                                       f'timing-candidate:{sid}', n, current=(c.candidate_id == ts.current)))
        cur = ts.current_approved
        revs = []
        for r in ts.revisions:
            builds = tuple(sorted(pinned.get((sid, r.revision_id), ())))
            revs.append(I.WorkingItem(TRV.handle('revision', sid, r.revision_id), sid, 'revision', r.revision_id, key(r.revision_digest),
                                      f'timing-revision:{sid}', r.index, digests=(key(r.revision_digest), key(r.profile_digest)),
                                      approved_current=(r is cur), pinned_by=builds, in_active=snap.active in builds,
                                      in_previous=snap.previous in builds,
                                      candidates_based_on=sum(1 for c in ts.candidates if c.based_on == r.revision_id), state=r.state))
        if not items and not revs:
            continue
        out.append(I.WorkingSong(sid, labels[sid], tuple(items), TRV.handle('reset', sid, '') if items else '', bool(snap.pending),
                                 len(ts.revisions), sum(1 for r in ts.revisions if (sid, r.revision_id) in pinned),
                                 sum(1 for v in ts.working.values() if v is not None), tuple(revs)))
    return tuple(out), roots, refs


def song_state(snap, song_id: str) -> str:
    """'unavailable' (timing not enabled: nothing is claimed either way), 'none' (the song holds no timing knowledge), 'knowledge'."""
    if snap.timing is None:
        return 'unavailable'
    ts = snap.timing.songs.get(song_id)
    return 'knowledge' if ts is not None and not ts.empty else 'none'


def _recovery_view(inv, entry) -> dict:
    """Recovery obligations are reported INDEPENDENTLY (F01, F14) and every name says what it proves; all of them come from `inventory.coverage` (the
    one rule, one receipt at a time, never combined):

    * `covers_playback`: a verified applicable backup covers the song's playback material and its applicable timing obligations. It does NOT
      mean the song is completely recoverable and it says nothing about any published performance.
    * `complete_song_recovery`: ONE verified Full backup covers the complete CURRENT retained song state (editable material, working timing
      knowledge, every approved revision, association, provenance). An older Full archive that still covers playback never makes this true.
    * `covers_editing`: the same Full evidence for editable material and working timing knowledge (`working_timing_recovery` is its alias for clients).
    * `playback_covered_by_archive_profile`: which kinds of verified archive cover PLAYBACK (a statement about playback, never about completeness).
    * published performances are separate (`published_performances.builds[]`, from `inventory.build_coverage`): only a verified archive of that exact
      build proves it; a song archive never does.
    """
    rc = TRV.recovery(inv, entry)
    return {'state': rc['state'], 'complete_song_recovery': rc['state'] == TRV.FULL,
            'covers_playback': rc['covers_playback'], 'covers_editing': rc['covers_editing'],
            'working_timing_recovery': rc['covers_editing'],
            'playback_covered_by_archive_profile': {'performance': rc['by_profile'].get('performance') is not None,
                                                    'full': rc['by_profile'].get('full') is not None},
            'obligations': {'song_playback': rc['covers_playback'], 'complete_song_recovery': rc['state'] == TRV.FULL,
                            'editable_material': rc['covers_editing'], 'working_timing_knowledge': rc['covers_editing'],
                            'approved_revisions': 'per_revision', 'published_performances': 'per_build'},
            'not_covered': list(rc['unbacked']), 'archive_kind': rc['profile']}


def _build_rows(snap, inv, sid, pinned) -> list:
    """The retained published performances that contain the song, each with its OWN recoverability (F14): a verified archive that carries exactly
    that build (`inventory.build_coverage`). Bounded; the count of the rest is stated."""
    from ..storage import inventory as I
    using = {b for (s, _), bs in pinned.items() if s == sid for b in bs}
    rows = []
    for rec in snap.builds:
        if sid not in snap.build_songs.get(rec.build_id, ()):
            continue
        cov = I.build_coverage(inv, rec.build_id) if inv is not None else {'covered': False, 'receipt': None, 'profile': None}
        rows.append({'build': rec.build_id, 'active': rec.build_id == snap.active, 'previous': rec.build_id == snap.previous,
                     'uses_timing': rec.build_id in using, 'recoverable': bool(cov['covered']), 'covered_by_archive_profile': cov['profile'],
                     'recovery_evidence': cov['receipt']})
    return rows[:16]


def _size(snap, d) -> int:
    o = snap.objects.get(d)
    return o.size if o is not None else 0


def _revision_removal(inv, sid, r, builds) -> dict:
    ws = inv.working_song(sid) if inv is not None else None
    item = next((i for i in ws.revisions if i.ref == r.revision_id), None) if ws is not None else None
    if inv is None or item is None:
        return {'eligible': False, 'reasons': [RETENTION_NOT_UNDERSTOOD], 'handle': None, 'estimated_freed_bytes': 0, 'decision': D_T6_1,
                'requires': list(REMOVAL_REQUIRES)}
    p = TRV.plan(inv, [item.handle])
    it = p.items[0]
    return {'eligible': bool(it.eligible), 'reasons': list(it.protected_by), 'handle': item.handle, 'estimated_freed_bytes': it.reclaimable_bytes,
            'shared_documents_retained_bytes': it.protected_bytes, 'covered_by_verified_full_backup': it.detail['covered_by_verified_backup'],
            'candidate_dependencies': item.candidates_based_on, 'build_dependencies': list(builds), 'requires': list(REMOVAL_REQUIRES),
            'preselected': False, 'decision': D_T6_1}


REMOVAL_REQUIRES = ('retired_or_superseded', 'not_current', 'no_retained_build_uses_it', 'verified_full_backup_of_the_song_as_it_is_now',
                    'explicit_review', 'separate_confirmation_of_approved_knowledge_removal')


def _revision_rows(snap, inv, entry, sid, ts, pinned, scope, rc) -> list:
    rows = []
    cur = ts.current_approved
    by_id = {r.revision_id: r for r in ts.revisions}
    in_scope = {p.revision_id for p in scope}
    pinned_digests = {d for r in ts.revisions if (sid, r.revision_id) in pinned for d in (r.revision_digest, r.profile_digest)}
    for r in reversed(ts.revisions):                                       # newest first
        builds = pinned.get((sid, r.revision_id), [])
        reasons = [RETAINED_KNOWLEDGE]
        if builds:
            reasons.append(USED_BY_PERFORMANCE)
        if snap.active in builds:
            reasons.append(IN_ACTIVE_PERFORMANCE)
        if snap.previous in builds:
            reasons.append(IN_PREVIOUS_PERFORMANCE)
        if r is cur:
            reasons.append(CURRENT_APPROVED)
        if not builds and {r.revision_digest, r.profile_digest} & pinned_digests:
            reasons.append(SHARES_PINNED_DOCUMENTS)
        playback = r.revision_id in in_scope
        covered = None if rc is None else (rc['covers_playback'] if playback else rc['covers_editing'])
        from ..storage import inventory as I
        full_ok = rc is not None and TRV.revision_protection(inv, sid, {f'sha256:{d}' if not d.startswith('sha256:') else d
                                                                         for d in (r.revision_digest, r.profile_digest)},
                                                              rc['editing_receipt']) is None
        perf_ok = any(I.build_coverage(inv, b)['covered'] for b in builds) if inv is not None else False
        sup = by_id.get(r.supersedes) if r.supersedes else None
        rows.append({
            'revision_id': r.revision_id, 'revision': r.index, 'state': r.state, 'current': r is cur,
            'retired': r.state == 'retired', 'supersedes_revision': sup.index if sup else None,
            'used_by_published_performances': len(builds), 'in_active_performance': snap.active in builds,
            'in_previous_performance': snap.previous in builds,
            'protected': True, 'protected_because': reasons,
            'stored_bytes': _size(snap, r.revision_digest) + _size(snap, r.profile_digest),
            'backup': None if rc is None else {'obligation': 'playback' if playback else 'editing', 'covered': bool(covered),
                                               'recovery': rc['state'],
                                               # F14: this logical revision, judged independently per kind of archive (ADR 0043)
                                               'covered_by_full_archive': bool(full_ok),
                                               'covered_by_performance_archive': bool(perf_ok)},
            # An approved revision is NEVER removed automatically. `removal` states ELIGIBILITY under the accepted rules (ADR 0046): retired or
            # superseded, not current, pinned by no retained build, one verified Full backup of the song as it is now, and an explicit reviewed,
            # separately confirmed removal. Whether the appliance can perform it is the provider's `management` overlay, not this view's claim.
            'removal': _revision_removal(inv, sid, r, builds),
            'technical': {'revision_digest': r.revision_digest, 'profile_digest': r.profile_digest}})
    return rows


def song_row(snap, inv, sid, label, ts, pinned, build_info) -> dict:
    entry = inv.song(sid) if inv is not None else None
    rc = TRV.recovery(inv, entry) if inv is not None and entry is not None else None
    lib_song = next((s for s in snap.library.songs if s.song_id == sid), None)
    try:
        scope = RC.scope_pins(tuple(snap.build_timing.values()), sid, lib_song.revisions[-1].revision_id) if lib_song and lib_song.revisions else ()
    except RC.TimingIdentityError:
        scope = ()
    own = {f'timing-{k}:{sid}' for k in ('observation', 'candidate', 'profile', 'revision')}
    refs: dict = {}
    for o in ts.observations:
        refs[o.digest] = refs.get(o.digest, 0) + 1
    for c in ts.candidates:
        refs[c.digest] = refs.get(c.digest, 0) + 1
    for r in ts.revisions:
        for d in (r.revision_digest, r.profile_digest):
            refs[d] = refs.get(d, 0) + 1
    approved_docs = {d for r in ts.revisions for d in (r.revision_digest, r.profile_digest)}
    working_docs = {o.digest for o in ts.observations} | {c.digest for c in ts.candidates}
    external = {d: set(snap.roots.get(d, ())) - own for d in refs}
    sz = lambda ds: sum(_size(snap, d) for d in ds)
    shared = {d for d in refs if refs[d] > 1 or external[d]}
    protected = {d for d in refs if d in approved_docs or any(not TRV._is_working_root(r) for r in external[d])}
    # what a reset would really free: the review's own classification (shared once; kept by anything else stays), never a sum of references
    ws = inv.working_song(sid) if inv is not None else None
    plan = TRV.plan(inv, [ws.reset_handle]) if ws is not None else None
    reset_item = plan.items[0] if plan is not None else None
    removal_reasons = []
    if inv is None:
        removal_reasons.append(RETENTION_NOT_UNDERSTOOD)
    elif ws is None or not ws.items:
        removal_reasons.append(TRV.NOTHING_TO_REMOVE)
    elif reset_item is not None:
        removal_reasons += list(reset_item.protected_by)
    obs = [{'number': n, 'handle': (ws.items[n - 1].handle if ws else None), 'stored_bytes': _size(snap, o.digest)}
           for n, o in enumerate(ts.observations, 1)]
    nobs = len(ts.observations)
    revs = {r.revision_id: r.index for r in ts.revisions}
    cands = []
    for n, c in enumerate(ts.candidates, 1):
        cands.append({'version': n, 'current': c.candidate_id == ts.current, 'based_on_revision': revs.get(c.based_on) if c.based_on else None,
                      'handle': (ws.items[nobs + n - 1].handle if ws else None), 'stored_bytes': _size(snap, c.digest)})
    assoc = TR.association_status(ts, lib_song, snap.library) if lib_song is not None else {'state': 'none', 'active': False}
    prov = build_info['provenance'](sid)
    row = {
        'song_id': sid, 'label': label, 'state': 'knowledge',
        'working': {
            'rehearsal_observations': {'count': nobs, 'limit': LIM['observations'], 'stored_bytes': sz({o.digest for o in ts.observations}),
                                       'items': obs},
            'working_profiles': {'count': len(ts.candidates), 'limit': LIM['candidates'],
                                 'stored_bytes': sz({c.digest for c in ts.candidates}),
                                 'current_version': next((x['version'] for x in cands if x['current']), None), 'versions': cands},
            'association': {'state': assoc['state'], 'cues': len([v for v in ts.working.values() if v is not None]), 'active': False,
                            # the meaning of each part of the association, as the one `association_status` rule decided it (never recomputed here)
                            'stale': list(assoc.get('stale', ())), 'unreconstructable': list(assoc.get('unresolved', ())),
                            'ambiguous': list(assoc.get('ambiguous', ())), 'contextual': list(assoc.get('contextual', ())),
                            'structure_not_retained': list(assoc.get('structure_not_retained', ()))},
            'removal': {'eligible': bool(ws is not None and reset_item is not None and reset_item.eligible and inv is not None),
                        'reasons': removal_reasons, 'reset_handle': ws.reset_handle if ws else None,
                        'estimated_freed_bytes': reset_item.reclaimable_bytes if reset_item else 0,
                        'frees_storage': bool(reset_item and reset_item.reclaimable_bytes),
                        'shared_with_other_working_bytes': reset_item.shared_bytes if reset_item else 0,
                        'protected_bytes': reset_item.protected_bytes if reset_item else 0,
                        'covered_by_verified_backup': bool(reset_item and not reset_item.ack_required) if reset_item else None,
                        'removes_approved_knowledge': False, 'preselected': False}},
        'approved': {'count': len(ts.revisions), 'limit': LIM['revisions'], 'current_revision': (ts.current_approved.index if ts.current_approved else None),
                     'revisions': _revision_rows(snap, inv, entry, sid, ts, pinned, scope, rc)},
        'published_performances': {'builds': _build_rows(snap, inv, sid, pinned),
                                   'using_timing': len({b for (s, _), bs in pinned.items() if s == sid for b in bs}),
                                   'pinned_revisions': sum(1 for r in ts.revisions if (sid, r.revision_id) in pinned),
                                   'active': any(snap.active in bs for (s, _), bs in pinned.items() if s == sid),
                                   'previous': any(snap.previous in bs for (s, _), bs in pinned.items() if s == sid)},
        'backup': None if rc is None else {**_recovery_view(inv, entry),
                                           'unrecoverable_association': bool(entry.association_unreconstructable),
                                           'capability_provenance': {'bound': bool(entry.provenance_bound), 'names': list(prov)}},
        'storage': {'logical_references': sum(refs.values()), 'unique_documents': len(refs), 'unique_bytes': sz(refs),
                    'working_bytes': sz(working_docs), 'approved_bytes': sz(approved_docs),
                    'shared_bytes': sz(shared), 'protected_bytes': sz(protected),
                    'potentially_reclaimable_bytes': sz(working_docs - protected),
                    'reclaimable_now_bytes': reset_item.reclaimable_bytes if reset_item else 0},
        'at_limit': [name for name, hit in (('rehearsal_observations', nobs >= LIM['observations']),
                                            ('working_profiles', len(ts.candidates) >= LIM['candidates']),
                                            ('approved_revisions', len(ts.revisions) >= LIM['revisions'])) if hit],
    }
    return row


PAGE = 32                          # songs per page of `inspect.timing_retention`: compact rows; full detail is one song at a time
MAX_SONGS = 512                    # ADR 0043: the accepted maximum number of songs holding retained timing knowledge
CURSOR_INVALID = 'SELECTION_INVALID'
CURSOR_STALE = 'REVIEW_STALE'


def _known(snap) -> list:
    labels = song_labels(snap)
    return sorted(((labels.get(s, s), s) for s, ts in snap.timing.songs.items() if not ts.empty and s in labels))


def _compact(row: dict) -> dict:
    """One browsable line of the library: enough to choose a song, none of its per-document detail (`song_id` selects that)."""
    w, a = row['working'], row['approved']
    b = row.get('backup')
    return {'song_id': row['song_id'], 'label': row['label'], 'state': row['state'],
            'rehearsal_observations': w['rehearsal_observations']['count'], 'working_profiles': w['working_profiles']['count'],
            'approved_revisions': a['count'], 'current_revision': a['current_revision'],
            'at_limit': row['at_limit'], 'unique_bytes': row['storage']['unique_bytes'],
            'reclaimable_now_bytes': row['storage']['reclaimable_now_bytes'],
            'recovery': None if b is None else b['state'], 'covers_playback': None if b is None else b['covers_playback'],
            'covers_editing': None if b is None else b['covers_editing'],
            'published_performances': row['published_performances']['using_timing'],
            'working_removal_eligible': row['working']['removal']['eligible']}


def _cursor(generation: int, offset: int) -> str:
    return f'g{generation}-{offset}'


def _parse(cursor: str, generation: int):
    import re
    m = re.fullmatch(r'g(\d{1,12})-(\d{1,6})', cursor or '')
    if m is None:
        return CURSOR_INVALID, None
    if int(m.group(1)) != generation:
        return CURSOR_STALE, None                       # the library changed since the page was read: browse again from the start
    return None, int(m.group(2))


def timing_page(snap, inv, *, cursor=None, song_id=None) -> dict:
    """`inspect.timing_retention`: bounded, deterministic access to EVERY song that retains timing knowledge (up to `MAX_SONGS`), derived from ONE
    snapshot. Songs are ordered by (label, song id); a page is `PAGE` compact rows and carries `next_cursor` (bound to the snapshot generation:
    a cursor from another generation is refused as stale, never silently continued, so no row is skipped or repeated). `song_id` selects the full
    detail of one song and says exactly why it is absent when it is: `no_timing_knowledge` (retained song without timing), `not_retained` (not in
    the library), or `not_in_page` is never used: a selection is independent of paging. Capability `unavailable` is distinct from enabled-and-empty."""
    gen = snap.generation
    base = {'generation': gen, 'page_size': PAGE, 'maximum_songs': MAX_SONGS, 'automatic_removal': False, 'preselected': []}
    if snap.state == 'unavailable' or snap.library is None or snap.timing is None:
        why = STORE_UNAVAILABLE if snap.state == 'unavailable' or snap.library is None else TIMING_NOT_ENABLED
        return {'capability': 'unavailable', 'unavailable_because': [why], 'songs': [], 'total_songs': 0, 'next_cursor': None, **base}
    known = _known(snap)
    pinned = pins_by_revision(snap)
    prov = {sid: tuple(snap.timing.provenance[sid].names) if sid in snap.timing.provenance else () for sid in {s for _, s in known}}
    info = {'provenance': lambda sid: prov.get(sid, ())}
    if song_id is not None:
        labels = song_labels(snap)
        if song_id not in labels:
            state, row = 'not_retained', None
        elif song_id not in snap.timing.songs or snap.timing.songs[song_id].empty:
            state, row = 'no_timing_knowledge', None
        else:
            state = 'knowledge'
            row = song_row(snap, inv, song_id, labels[song_id], snap.timing.songs[song_id], pinned, info)
        return {'capability': 'available', 'unavailable_because': [], 'selected': song_id, 'song_state': state, 'song': row,
                'songs': [], 'total_songs': len(known), 'next_cursor': None, **base}
    off = 0
    if cursor is not None:
        bad, off = _parse(cursor, gen)
        if bad:
            return {'refused': bad, 'detail': 'the continuation is malformed' if bad == CURSOR_INVALID
                    else 'the library changed since this page; start again from the first page'}
        if off > len(known):
            return {'refused': CURSOR_INVALID, 'detail': 'the continuation is outside the library'}
    page = known[off:off + PAGE]
    rows = [_compact(song_row(snap, inv, sid, label, snap.timing.songs[sid], pinned, info)) for label, sid in page]
    nxt = off + len(page)
    return {'capability': 'available', 'unavailable_because': [], 'retention_understood': inv is not None, 'songs': rows,
            'total_songs': len(known), 'offset': off, 'next_cursor': _cursor(gen, nxt) if nxt < len(known) else None, **base}


def timing_view(snap, inv) -> dict:
    """The `timing` section of `inspect.library`. Three states are never confused: `capability: unavailable` (timing is not enabled or the
    store is unavailable: nothing is claimed about knowledge), an available section with no songs (nothing is retained), and a song absent
    from `songs` (it holds no timing knowledge; the library row says `timing: none`)."""
    base = {'bounded_by': MAX_ROWS, 'preselected': [], 'automatic_removal': False}
    if snap.state == 'unavailable' or snap.library is None:
        return {'capability': 'unavailable', 'unavailable_because': [STORE_UNAVAILABLE], 'songs': [], 'total_songs': 0, 'truncated': False,
                **base}
    if snap.timing is None:
        return {'capability': 'unavailable', 'unavailable_because': [TIMING_NOT_ENABLED], 'songs': [], 'total_songs': 0, 'truncated': False,
                **base}
    labels = song_labels(snap)
    known = sorted(((labels.get(s, s), s) for s, ts in snap.timing.songs.items() if not ts.empty and s in labels))
    pinned = pins_by_revision(snap)
    prov = {sid: tuple(snap.timing.provenance[sid].names) if sid in snap.timing.provenance else () for sid in labels}

    def provenance(sid):
        return prov.get(sid, ())
    info = {'provenance': provenance}
    rows = [song_row(snap, inv, sid, label, snap.timing.songs[sid], pinned, info) for label, sid in known[:MAX_ROWS]]
    understood = inv is not None
    # store-wide figures: each unique document once; reclaimable from the review's classification of ALL working records together
    docs = {}
    refs = 0
    for sid, ts in snap.timing.songs.items():
        for d in ts.digests():
            docs[d] = True
        refs += len(ts.observations) + len(ts.candidates) + 2 * len(ts.revisions)
    sz = lambda ds: sum(_size(snap, d) for d in ds)
    store = {'logical_references': refs, 'unique_documents': len(docs), 'unique_bytes': sz(docs)}
    if understood:
        removed: dict = {}
        working_digests = {}
        for w in inv.working:
            for it in w.items:
                removed.setdefault(it.digest, set()).add(it.own_root)
                working_digests[it.digest] = it
        classes = {d: TRV.classify(inv, d, removed[d], removed) for d in removed if d in inv.assets}
        store.update({'working_bytes': sum(inv.assets[d].size for d in classes),
                      'protected_bytes': sum(inv.assets[d].size for d, c in classes.items() if c == 'protected')
                      + sum(_size(snap, d) for d in docs if f'sha256:{d}' not in classes),
                      'potentially_reclaimable_bytes': sum(inv.assets[d].size for d, c in classes.items() if c != 'protected'),
                      'reclaimable_now_bytes': sum(inv.assets[d].size for d, c in classes.items() if c == 'freed'),
                      'basis': 'unique stored bytes; shared content counted once; what a reset of every song would really free'})
    else:
        store.update({'working_bytes': None, 'protected_bytes': None, 'potentially_reclaimable_bytes': None, 'reclaimable_now_bytes': None,
                      'uncertain_because': [RETENTION_NOT_UNDERSTOOD]})
    return {'capability': 'available', 'unavailable_because': [], 'retention_understood': understood, 'songs': rows,
            'total_songs': len(known), 'truncated': len(known) > MAX_ROWS, 'more_via': 'inspect.timing_retention', 'storage': store,
            'limits': {'rehearsal_observations_per_song': LIM['observations'], 'working_profiles_per_song': LIM['candidates'],
                       'approved_revisions_per_song': LIM['revisions'], 'timing_category_ceiling_bytes': LIM['category_ceiling_bytes']},
            'removal_of_approved_revisions': {'decision': D_T6_1, 'lineage': 'explicit_gaps', 'automatic': False,
                                              'numbers_reused': False, 'requires': list(REMOVAL_REQUIRES)},
            **base}
