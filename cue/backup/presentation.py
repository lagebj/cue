"""V4T T6: the management-facing PRESENTATION of backup plans (stable reason codes and operator descriptions); the data a later screen (V11)
shows. Pure functions of an already computed plan: no I/O, no store, no medium, no second viability rule.

Every fact comes from the sanctioned planner (`BackupService.plan_backup` / `plan_backup_groups`) and the one viability evaluator
(`cue.archive.viability`): the exact closure, the exact manifest and the exact chunk counts, never an average. This module only NAMES what
those already decided, in stable codes with understandable descriptions, and says what can resolve it. It adds no command and no transport.

Three situations are never conflated:
* a splittable Full setlist backup: songs that can be divided into independently valid Full backup groups;
* an oversized individual song: one song that cannot fit the archive contract (or the destination) as a single unit;
* an indivisible published performance: its semantics (setlist order, pinned song revisions and timing revisions, approved gains and policy,
  required capabilities) cannot be preserved by splitting it, so a split is never offered and never described as a performance backup."""

SPLITTABLE_FULL_SETLIST = 'splittable_full_setlist'
OVERSIZED_INDIVIDUAL_SONG = 'oversized_individual_song'
INDIVISIBLE_PUBLISHED_PERFORMANCE = 'indivisible_published_performance'
ORDINARY = 'ordinary'

# resolutions an operator can actually take (never an action the appliance does not offer)
FEWER_SONGS, OTHER_USB, REDUCE_SONG_CONTENT, NO_RESOLUTION = 'choose_fewer_songs', 'choose_another_usb_destination', 'reduce_song_content', 'none_available'

ARCHIVE_LIMIT = 'ARCHIVE_LIMIT_'
# archive contract dimension (cue.archive.viability.DIMENSIONS) -> operator description. The wording is not contractual; the codes are.
_DIMENSION = {
    'digests': 'This song holds too many separate recordings and timing records for one backup.',
    'assets': 'This selection holds too many separate recordings for one backup.',
    'songs': 'This selection holds more songs than one backup can carry.',
    'manifest': 'The description of this backup would be larger than one backup may carry.',
    'evidence': 'The record that proves this backup would be larger than the appliance can keep.',
    'intent': 'The record of this operation would be larger than the appliance can keep.',
    'chunks': 'This selection would need more pieces than one backup may hold.',
    'chunk_size': 'The backup piece size is outside what one backup may use.',
    'asset_bytes': 'One recording is larger than one backup may carry.',
    'payload_bytes': 'The audio in this selection is larger than one backup may carry.',
    'gains': 'This selection carries more approved level decisions than one backup may hold.',
    'required_capabilities': 'This selection needs more capabilities than one backup may declare.',
    'reserved_bytes': 'The reserved metadata of this selection is larger than one backup may carry.',
    'creative_bytes': 'The creative metadata of this selection is larger than one backup may carry.',
    'not_evaluable': 'The appliance cannot measure this selection safely, so it will not be written.',
}
DESTINATION_TOO_SMALL = 'DESTINATION_TOO_SMALL'
DESTINATION_SPACE_UNKNOWN = 'DESTINATION_SPACE_UNKNOWN'
DESTINATION_UNUSABLE = 'DESTINATION_UNUSABLE'
NOT_RECOVERABLE = 'NOT_RECOVERABLE_BY_THIS_ARCHIVE'
PERFORMANCE_SPLIT_REFUSED = 'PERFORMANCE_CANNOT_BE_SPLIT'
SEMANTICS_UNREPRESENTABLE = 'PERFORMANCE_SEMANTICS_UNREPRESENTABLE'
NOTHING_WRITTEN = 'Nothing was written: the selected backup cannot be completed safely.'

_MEDIA = {'MEDIA_NOT_ELIGIBLE': 'This USB device cannot be used as a backup destination.',
          'MEDIA_NOT_PREPARED': 'This USB device has not been prepared for Cue backups.',
          'MEDIA_NOT_MOUNTED': 'This USB device is not available for writing.',
          'MEDIA_READ_ONLY': 'This USB device is read-only, so nothing can be written to it.'}
# which resolutions cure which kind of constraint. An archive limit is a property of the selection, so another USB stick never cures it.
_CURES = {'archive_limit': (FEWER_SONGS, REDUCE_SONG_CONTENT), 'destination_size': (FEWER_SONGS, OTHER_USB), 'destination': (OTHER_USB,),
          'recoverability': (), 'performance': ()}


def constraint(code: str, kind: str, message: str, **detail) -> dict:
    return {'code': code, 'kind': kind, 'message': message, 'resolvable_by': list(_CURES.get(kind, ())), **detail}


def _violation(dim: str, cures=None, measurement: dict | None = None) -> dict:
    """An archive limit. `cures` narrows what can resolve it: a single song or an indivisible performance is not cured by choosing fewer songs.
    `measurement` is the authoritative evaluator's own figure for this dimension (measured, limit, excess); it is carried, never computed here."""
    m = measurement or {}
    c = constraint(ARCHIVE_LIMIT + dim.upper(), 'archive_limit', _DIMENSION.get(dim, _DIMENSION['not_evaluable']), dimension=dim,
                   measured=m.get('measured'), limit=m.get('limit'), excess=m.get('excess'), structural=True)
    if cures is not None:
        c['resolvable_by'] = list(cures)
    return c


def allocation_facts(allocation: dict | None, free, free_basis: str) -> dict:
    """Whether capacity information is measured, reported or assumed: the allocation unit is `reported` by the filesystem or `assumed`
    (the documented conservative estimate); the free space is `reported` by the media subsystem, `measured` by the filesystem, or unknown."""
    a = dict(allocation or {})
    return {'allocation_unit_bytes': a.get('unit_bytes'), 'allocation_basis': a.get('basis'),
            'free_bytes': free, 'free_space_basis': free_basis if free is not None else 'unknown',
            'conservative': a.get('basis') == 'assumed'}


def binding(constraints: list) -> dict | None:
    """The constraint that remains whatever else is changed: a property of the selection first (no other USB stick cures it), then the
    recoverability of its archive, then the destination's size, then the destination's state."""
    order = ('performance', 'archive_limit', 'recoverability', 'destination_size', 'destination')
    for kind in order:
        for c in constraints:
            if c['kind'] == kind:
                return c
    return None


def plan_presentation(plan: dict, *, free_basis: str, allocation: dict | None, song_count: int) -> dict:
    """The presentation of ONE backup plan (the `plan_backup` view). `classification` names which of the three situations applies."""
    cs, refusals = [], list(plan.get('refusals') or [])
    meas = {m['dimension']: m for m in plan.get('structural_measurements') or ()}
    for dim in plan.get('structural_violations') or ():
        cs.append(_violation(dim, measurement=meas.get(dim)))
    free = (plan.get('target') or {}).get('free_bytes')
    need = plan.get('required_bytes')
    if 'TARGET_INSUFFICIENT' in refusals:
        short = None if free is None or need is None else max(0, need - free)
        cs.append(constraint(DESTINATION_TOO_SMALL if free is not None else DESTINATION_SPACE_UNKNOWN, 'destination_size',
                             'This backup needs more space than is available on the USB device.' if free is not None
                             else 'The free space of this USB device is not known, so the backup cannot be shown to fit.',
                             required_bytes=need, free_bytes=free, shortfall_bytes=short))
    for r in refusals:
        if r in _MEDIA:
            cs.append(constraint(DESTINATION_UNUSABLE, 'destination', _MEDIA[r], refusal=r))
    lost = (plan.get('recoverability') or {}).get('not_recoverable') or []
    if lost:
        cs.append(constraint(NOT_RECOVERABLE, 'recoverability',
                             'This backup would be verified, but it cannot restore these songs faithfully; it is not a complete backup of them.',
                             songs=[x['song'] if isinstance(x, dict) else x for x in lost],
                             reasons=[{'song': x['song'], 'code': x['reason']} for x in lost if isinstance(x, dict)]))
    profile, scope = plan.get('profile'), plan.get('scope')
    if profile == 'performance' and scope == 'setlist':
        klass = INDIVISIBLE_PUBLISHED_PERFORMANCE
    elif scope == 'setlist' and song_count > 1:
        klass = SPLITTABLE_FULL_SETLIST if profile == 'full' else ORDINARY
    elif any(c['kind'] == 'archive_limit' for c in cs) and song_count == 1:
        klass = OVERSIZED_INDIVIDUAL_SONG
    else:
        klass = ORDINARY
    if klass == INDIVISIBLE_PUBLISHED_PERFORMANCE:
        # the performance cannot be split without losing its structure: choosing fewer songs would no longer be this performance, and a
        # different (smaller) performance is a new publication, not a resolution of this plan
        for c in cs:
            if c['kind'] == 'archive_limit':
                c['resolvable_by'] = []
            else:
                c['resolvable_by'] = [r for r in c['resolvable_by'] if r != FEWER_SONGS]      # never a remedy for the same published performance
        if any(c['kind'] == 'archive_limit' for c in cs):
            cs.append(constraint(PERFORMANCE_SPLIT_REFUSED, 'performance',
                                 'This published performance cannot be split without losing its performance structure, so it cannot be '
                                 'backed up in parts.'))
    elif klass == OVERSIZED_INDIVIDUAL_SONG:
        for c in cs:
            if c['kind'] == 'archive_limit':
                c['resolvable_by'] = [REDUCE_SONG_CONTENT]            # one song is not cured by choosing fewer songs or another USB device
    # what resolves the plan is what resolves the constraint that remains whatever else is changed (the binding one)
    resolutions = sorted((binding(cs) or {}).get('resolvable_by', []))
    if klass == SPLITTABLE_FULL_SETLIST and any(c['kind'] == 'archive_limit' for c in cs):
        resolutions = sorted(set(resolutions) | {'use_grouped_full_backup'})
    return {'classification': klass, 'executable': bool(plan.get('executable')), 'constraints': cs, 'binding': binding(cs),
            'resolvable_by': resolutions, 'capacity': allocation_facts(allocation, free, free_basis),
            'nothing_written': not plan.get('executable'), 'summary': None if plan.get('executable') else NOTHING_WRITTEN,
            'is_performance_backup': profile == 'performance' and scope == 'setlist',
            'preserves': plan.get('preserves')}


def groups_presentation(plan: dict, *, free_basis: str) -> dict:
    """The presentation of a grouped Full setlist backup (`plan_backup_groups`): which songs back up together, which groups complete on their
    own, which song is too large for any single archive, and what resolves it. A set of groups is NEVER a backup of the published
    performance."""
    free = plan.get('free_bytes')
    groups = []
    for n, g in enumerate(plan.get('groups') or [], 1):
        cs = []
        if not g.get('fits_medium'):
            need = g.get('required_bytes')
            cs.append(constraint(DESTINATION_TOO_SMALL if free is not None else DESTINATION_SPACE_UNKNOWN, 'destination_size',
                                 'This group needs more space than is available on the USB device.' if free is not None
                                 else 'The free space of this USB device is not known, so this group cannot be shown to fit.',
                                 required_bytes=need, free_bytes=free, shortfall_bytes=None if free is None or need is None else max(0, need - free)))
        if not (g.get('recoverability') or {}).get('complete_backup', True):
            cs.append(constraint(NOT_RECOVERABLE, 'recoverability',
                                 'This group would be verified, but a restore cannot keep these songs faithfully.',
                                 songs=[x['song'] if isinstance(x, dict) else x for x in (g.get('recoverability') or {}).get('not_recoverable') or []],
                                 reasons=[{'song': x['song'], 'code': x['reason']} for x in (g.get('recoverability') or {}).get('not_recoverable') or []
                                          if isinstance(x, dict)]))
        groups.append({'group': n, 'songs': list(g['songs']), 'independent': True, 'complete_on_its_own': not cs,
                       'required_bytes': g.get('required_bytes'), 'constraints': cs, 'binding': binding(cs),
                       'resolvable_by': sorted({r for c in cs for r in c['resolvable_by']})})
    oversized = []
    for o in plan.get('oversized') or []:
        om = {m['dimension']: m for m in o.get('measurements') or ()}
        cs = [_violation(v, (REDUCE_SONG_CONTENT,), om.get(v)) for v in o.get('violations') or ()] or [_violation('not_evaluable', (REDUCE_SONG_CONTENT,))]
        oversized.append({'song': o['song'], 'classification': OVERSIZED_INDIVIDUAL_SONG, 'constraints': cs, 'binding': binding(cs),
                          'resolvable_by': [REDUCE_SONG_CONTENT], 'in_any_group': False,
                          'summary': 'This song cannot be backed up as a single unit, so it is in no group.'})
    too_large = []
    for o in plan.get('too_large_for_destination') or []:
        c = constraint(DESTINATION_TOO_SMALL, 'destination_size', 'This song fits the archive format but not the space available on this USB device.',
                       required_bytes=o['required_bytes'], free_bytes=o['free_bytes'], shortfall_bytes=o['shortfall_bytes'])
        too_large.append({'song': o['song'], 'classification': 'song_too_large_for_destination', 'constraints': [c], 'binding': c,
                          'resolvable_by': list(c['resolvable_by']), 'in_any_group': False,
                          'summary': 'This song is valid but does not fit this USB device; use a larger device.'})
    complete = bool(plan.get('complete'))              # ONE meaning, decided by the planner; never recomputed here
    together = bool(plan.get('all_groups_fit_together'))
    return {'classification': SPLITTABLE_FULL_SETLIST, 'groups': groups, 'oversized_songs': oversized,
            'complete': complete, 'independent_groups': len(groups), 'songs_too_large_for_destination': too_large,
            'groups_fitting_individually': plan.get('groups_fitting_individually'), 'all_groups_fit_together': together,
            'cumulative_required_bytes': plan.get('cumulative_required_bytes'), 'max_songs_per_group': plan.get('max_songs_per_group'),
            'each_group_is_a_separate_approved_backup': True, 'capacity_rechecked_before_each_group': True,
            'capacity': allocation_facts(plan.get('allocation'), free, free_basis),
            'is_performance_backup': False,
            'performance_note': 'These are independent Full backups of songs. They are not a backup of the published performance, which is a '
                                'single indivisible unit.',
            'nothing_written': True, 'summary': None if complete else NOTHING_WRITTEN,
            'resolvable_by': sorted({r for x in oversized + too_large for r in x['resolvable_by']} | {r for g in groups for r in g['resolvable_by']})}


def refusal(code: str, message: str = '') -> dict:
    """The presentation of a refusal raised before any plan exists (for example the F13 `PERFORMANCE_SEMANTICS_UNREPRESENTABLE`)."""
    if code == SEMANTICS_UNREPRESENTABLE:
        c = constraint(SEMANTICS_UNREPRESENTABLE, 'performance',
                       'This published performance cannot be written exactly as it is approved by the archive format available here, so it is not written.')
        return {'classification': INDIVISIBLE_PUBLISHED_PERFORMANCE, 'constraints': [c], 'binding': c, 'resolvable_by': [],
                'nothing_written': True, 'summary': NOTHING_WRITTEN, 'detail': message}
    c = constraint(code, 'destination', message or code)
    return {'classification': ORDINARY, 'constraints': [c], 'binding': c, 'resolvable_by': [], 'nothing_written': True,
            'summary': NOTHING_WRITTEN, 'detail': message}


# --------------------------------------------------------------------------------------------------------------------------------------------
# Restoration and recoverability (PR 40 F08): the logical, stable-coded contract of what the appliance decided. Nothing here decides anything;
# every fact comes from the restore plan or the backup plan, which already carry the authoritative decision. V11 renders these fields and
# implements no backup, recovery, retention or storage policy of its own.
# --------------------------------------------------------------------------------------------------------------------------------------
_REASONS = {
    'ARCHIVED_SONG_NEWER_STATE_EXISTS': ('destination', 'This song was archived from a newer state; this older archive is restored only as an independent copy, so removed revisions do not return.'),
    'ARCHIVED_STATE_UNPROVEN': ('destination', 'This appliance cannot prove which archive recovered this song, so the archive is restored only as an independent copy.'),
    'ARCHIVE_HISTORY_COMPACTED': ('destination', 'Older archival history was summarised, so this song is restored only as an independent copy.'),
    'ARCHIVE_EVIDENCE_UNREADABLE': ('destination', 'Part of this appliance\'s archival history cannot be read, so this song is restored only as an independent copy.'),
    'ARCHIVE_EVIDENCE_UNCONFIRMED': ('destination', 'A record of an earlier archival is not yet confirmed durable, so this song is restored only as an independent copy.'),
    'TIMING_NOT_ENABLED': ('destination', 'Timing storage must be enabled on this appliance before this song can be restored; nothing was changed.'),
    'TIMING_DOCUMENT_INVALID': ('archive', 'A timing document in the archive is not valid, so this song is not restored.'),
    'TIMING_UNSUPPORTED': ('archive', 'The archive holds timing knowledge this release does not support, so this song is not restored.'),
    'TIMING_ASSOCIATION_UNRECONSTRUCTABLE': ('recoverability', 'The cue association cannot be reconstructed faithfully, so this song is not restored.'),
    'CAPABILITY_PROVENANCE_NOT_CARRIED': ('recoverability', 'This archive cannot carry the musical requirements this song needs, so it is not a faithful backup.'),
    'CAPABILITY_PROVENANCE_DIFFERS': ('recoverability', 'The musical requirements of this song changed since this archive was written.'),
    'CAPABILITY_PROVENANCE': ('recoverability', 'The musical requirements of this material could not be established or conflict.'),
}


def reason(code: str, explanation: str = '') -> dict:
    kind, text = _REASONS.get(code, ('archive', explanation or code))
    return {'code': code, 'kind': kind, 'summary': text, 'detail': explanation or None}


def recoverability_presentation(recoverability: dict | None) -> dict:
    """The recoverable-or-not statement of a backup plan: verified is not recoverable. `songs` names each unrecoverable song with its stable reason."""
    r = recoverability or {}
    lost = r.get('not_recoverable') or []
    rows = [{'song': (x['song'] if isinstance(x, dict) else x), **reason(x['reason'] if isinstance(x, dict) else 'CAPABILITY_PROVENANCE')} for x in lost]
    return {'complete_backup': bool(r.get('complete_backup', not lost)), 'unrecoverable': rows}


def restore_presentation(plan: dict) -> dict:
    """The presentation of a restore plan (`plan_restore`): which kind of recovery the archive is (Full song recovery or Performance recovery), what
    happens to each song and why, the reduced selection, the association states, the local revision numbering and a format 2 archive without timing
    records. Stable codes; messages are not contractual."""
    prof, fmt = plan.get('profile'), plan.get('format')
    t = plan.get('timing')
    rows = []
    by_refusal = {x['song']: x for x in ((t or {}).get('refused') or [])}
    by_admission = {x['song']: x for x in ((plan.get('admission') or {}).get('refused') or [])}
    numbering: dict = {}
    for n in (t or {}).get('local_revision_numbering') or []:
        numbering.setdefault(n['song'], []).append({'revision': n['revision'], 'archived_number': n['archived_index'], 'local_number': n['local_index'],
                                                    'predecessor_not_in_archive': n['predecessor_not_in_archive'], 'exact_reconstruction': False})
    assoc: dict = {}
    for a in (t or {}).get('historical_associations') or []:
        assoc.setdefault(a['song'], []).append({'state': a['state'], 'passages': list(a['passages']), 'active': False})
    for r in plan.get('songs') or []:
        sid, why = r['song'], None
        if sid in by_refusal:
            why = reason(by_refusal[sid]['reason'], by_refusal[sid].get('explanation', ''))
        elif sid in by_admission:
            a = by_admission[sid]
            why = {**reason(a['reason'], a.get('explanation', '')), 'constraint': a.get('constraint')}
        elif r.get('reason'):
            why = reason(r['reason'], r.get('explanation', ''))
        rows.append({'song': sid, 'label': r.get('label'), 'outcome': {'restore': 'restored', 'copy': 'restored_as_a_copy', 'skip': 'not_restored'}.get(r['action'], r['action']),
                     'conflict': bool(r.get('conflict')), 'refusal': why, 'associations': assoc.get(sid, []), 'revision_numbering': numbering.get(sid, []),
                     'revision_numbering_is_local': bool(numbering.get(sid))})
    adm = plan.get('admission') or {}
    carries = t is not None and (t.get('enabled_here') is not None)
    return {'recovery': {'kind': 'full_song_recovery' if prof == 'full' else 'performance_recovery', 'format': fmt,
                         'carries_timing_records': t is not None, 'lineage_gaps': fmt == 3,
                         'restores_editable_material': prof == 'full', 'restores_published_performance': prof == 'performance'},
            'songs': rows, 'reduced_selection': bool(adm.get('reduced_selection')),
            'independent_songs_restorable': list(adm.get('independent_songs_restorable') or []),
            'performance_recoverable': (plan.get('build') or {}).get('performance_recoverable'),
            'executable': bool(plan.get('executable')), 'enables_timing': False, 'approves_anything': False, 'starts_audio': False,
            'timing_enabled_here': (t or {}).get('enabled_here') if carries else None,
            'nothing_changed_by_planning': True}
