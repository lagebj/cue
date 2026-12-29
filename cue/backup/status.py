"""Backup freshness and coverage (ADR 0031, V4.3): a pure function of an immutable store snapshot. The device never
calculates it. A receipt is HISTORY: it says what was verified then, never that the medium still exists or is readable."""
from ..storage import inventory as I
from ..store import view as V

NEVER, VERIFIED, PARTIAL, MODIFIED, FAILED = ('never_exported', 'exported_and_verified', 'partially_backed_up',
                                              'modified_since_last_verified_export', 'last_attempt_interrupted_or_failed')
ARCHIVED, REMOVED_UNBACKED, RESTORED, UNKNOWN = ('archived_locally', 'removed_without_backup', 'restored_from_archive',
                                                 'unknown')
MAX_ROWS = 256


def backup_status(snap) -> dict:
    """Per song: the freshness state, which profile covers it and whether editable material is covered. `unknown` for every
    song when the retention graph is not understood (fail closed: nothing is then offered as removable)."""
    inv = V.inventory_from_snapshot(snap)
    if inv is None or snap.library is None:
        return {'revision': snap.revision, 'understood': False, 'songs': [], 'total': 0, 'truncated': False,
                'state': UNKNOWN}
    restored = {local for r in snap.restores for _, local, _ in r.songs}
    latest_failed = {}
    for r in snap.receipts:
        if not r.verified:
            for sid, _, _ in r.songs:
                latest_failed[sid] = max(latest_failed.get(sid, 0), r.seq)
    verified_seq = {}
    for r in snap.receipts:
        if r.verified:
            for sid, _, _ in r.songs:
                verified_seq[sid] = max(verified_seq.get(sid, 0), r.seq)
    rows = []
    for s in sorted(inv.songs, key=lambda x: (x.label or '', x.song_id)):
        if s.archived:
            t = next((t for t in sorted(snap.tombstones, key=lambda x: -x.seq) if t.song_id == s.song_id and not t.summary), None)
            rows.append({'id': s.song_id, 'label': s.label, 'state': ARCHIVED if t and t.backed_by else REMOVED_UNBACKED,
                         'covered_by': t.backed_by if t else None})
            continue
        cov = I.coverage(inv, s)
        if cov['state'] == I.BACKED_UP:
            state = VERIFIED
        elif cov['state'] == I.PARTLY_BACKED_UP:
            state = PARTIAL
        elif cov['state'] == I.CHANGED:
            state = MODIFIED
        else:
            state = NEVER
        if state in (NEVER, MODIFIED) and latest_failed.get(s.song_id, 0) > verified_seq.get(s.song_id, 0):
            state = FAILED
        rows.append({'id': s.song_id, 'label': s.label, 'state': state, 'covered_by': cov['receipt'],
                     'covers_editing': cov['covers_editing'] if cov['covered'] else None,
                     'restored': s.song_id in restored})
    return {'revision': snap.revision, 'understood': True, 'songs': rows[:MAX_ROWS], 'total': len(rows),
            'truncated': len(rows) > MAX_ROWS, 'note': 'A receipt is history: it does not prove the medium still exists.'}
