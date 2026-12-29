"""The allow-list of semantic controller operations and their ONE machine-readable admission representation.

`ROWS` mirrors the authoritative operation admission matrix of spec 10.4 (each row names the first words of its
operation text and the reason codes it lists; tests/test_controller_admission.py compares both against the
spec so they cannot drift) plus the contracts authorised elsewhere (navigation, mode change, configuration,
inspection). `OPERATIONS` binds every allowed operation to a row, a typed payload, revision requirements and a
permission. Enforcement (`admit`) and advertisement (the availability map of the snapshot) both call the same
`admit`, so what a controller is told is what the appliance enforces.

Default deny applies within the matrix scope only: an operation that is not in this table is UNKNOWN_OPERATION
because no accepted contract authorises it; GO and STOP are listed to say explicitly that controllers are not
offered them (they stay physical, ADR 0012).
"""
import math
import re
import unicodedata
from dataclasses import dataclass
from types import MappingProxyType
from typing import Callable

from .messages import valid_id

# Mode values are the lowercase names of ADR 0016. The controller package never imports the mode mechanism: it
# reads the mode as text from the application and hands text back for the application to normalise.
P, C, M = 'performance', 'creative', 'management'
ALL_MODES = frozenset((P, C, M))

# Permissions a controller may be granted at admission (simulated boundary; no pairing or credentials yet).
PERMISSIONS = ('inspect', 'navigate', 'mode', 'creative', 'management', 'configure')


@dataclass(frozen=True)
class Row:
    key: str
    modes: frozenset
    spec: str | None             # first words of the matrix row's operation text; None: authorised elsewhere
    refusals: tuple              # reason codes the contract lists (matrix rows: exactly the spec's)
    idle: bool = False           # needs a safely idle appliance (NOT_IDLE)
    no_playback: bool = False    # refused while playback is active (PLAYBACK_ACTIVE, evaluated first)
    needs_revision: bool = False  # mutating domain operations carry an expected domain revision
    capability: bool = True      # served by a capability provider (False: served by the core itself)


def _rows():
    mna = 'MODE_NOT_ADMITTED'
    return {r.key: r for r in (
        Row('nav', frozenset((P,)), None, ('MODE_NOT_ADMITTED', 'PLAYBACK_ACTIVE', 'OPERATION_STATE_INVALID',
                                           'STALE_EPOCH', 'REVISION_CONFLICT'), no_playback=True, capability=False),
        Row('mode', ALL_MODES, None, ('NOT_IDLE', 'MODE_INVALID', 'MODE_NOT_ENABLED', 'ALREADY_IN_MODE',
                                      'AUDIO_ACTIVE', 'CANNOT_QUIESCE', 'CONFIRMATION_REQUIRED'),
            idle=True, capability=False),
        Row('config', frozenset((M,)), None, (mna, 'NOT_IDLE', 'INVALID_CONFIGURATION', 'CONFIG_APPLY_FAILED',
                                              'SETTING_NOT_MANAGEABLE', 'STAGED_CHANGE_EXISTS', 'NO_STAGED_CHANGE',
                                              'NO_PREVIOUS_CONFIGURATION', 'REVISION_CONFLICT',
                                              'CONFIRMATION_REQUIRED'), idle=True, capability=False),
        Row('inspect_core', ALL_MODES, None, (), capability=False),
        Row('inspect', ALL_MODES, 'Read-only inspection', ()),
        Row('instrument_select', frozenset((C,)), 'Select an instrument or synthesis profile',
            (mna, 'INSTRUMENT_UNAVAILABLE', 'CAPABILITY_UNSUPPORTED')),
        Row('layer_edit', frozenset((C,)), 'Add, remove (from the draft)', (mna, 'LAYER_LOCKED', 'REVISION_CONFLICT'),
            needs_revision=True),
        Row('layer_lock', frozenset((C,)), 'Lock or unlock draft layers', (mna, 'REVISION_CONFLICT'),
            needs_revision=True),
        Row('context', frozenset((C,)), 'Change musical context', (mna, 'CONTEXT_CONFLICT', 'REVISION_CONFLICT'),
            needs_revision=True),
        Row('generate_layer', frozenset((C,)), 'Generate, regenerate or request an alternative',
            (mna, 'LAYER_LOCKED', 'JOB_ALREADY_RUNNING', 'STORAGE_ADMISSION_REFUSED')),
        Row('audition', frozenset((C,)), 'Creative audition', (mna, 'PLAYBACK_ACTIVE', 'AUDITION_ROUTE_UNSAFE'),
            no_playback=True),
        Row('draft_name', frozenset((C, M)), 'Create or name (rename) a provisional song draft',
            (mna, 'NAME_CONFLICT')),
        Row('draft_assoc', frozenset((C,)), 'Associate captures and takes with a draft',
            (mna, 'REVISION_CONFLICT', 'ASSET_REFERENCED'), needs_revision=True),
        Row('publish', frozenset((M,)), 'Publish a song revision', (mna, 'NOT_IDLE', 'STORAGE_ADMISSION_REFUSED'),
            idle=True),
        Row('setlist', frozenset((M,)), 'Manage performance setlists', (mna, 'NOT_IDLE'), idle=True),
        Row('session', frozenset((C,)), 'Create, arm, suspend, resume or close a creative session',
            (mna, 'SESSION_STATE_INVALID', 'ASSET_REFERENCED', 'CONFIRMATION_REQUIRED')),
        Row('capture', frozenset((C,)), 'Start or stop a capture',
            (mna, 'NOT_ARMED', 'CAPTURE_BOUND_EXCEEDED', 'STORAGE_ADMISSION_REFUSED', 'INPUT_UNAVAILABLE')),
        Row('queue', frozenset((C,)), 'Request or queue generation',
            (mna, 'QUEUE_FULL', 'RECIPE_INCOMPLETE', 'SOURCE_INVALID', 'REVISION_STALE', 'STORAGE_ADMISSION_REFUSED'),
            needs_revision=True),
        Row('cancel', frozenset((C,)), 'Cancel a selected pending job', (mna, 'JOB_NOT_FOUND', 'JOB_NOT_CANCELLABLE')),
        Row('route', frozenset((C,)), 'Select an audition route', (mna, 'PLAYBACK_ACTIVE', 'AUDITION_ROUTE_UNSAFE'),
            no_playback=True),
        Row('approve', frozenset((C,)), 'Approve a draft or creative arrangement', (mna,)),
        Row('provision_instrument', frozenset((M,)), 'Provision factory instruments',
            (mna, 'NOT_IDLE', 'STORAGE_ADMISSION_REFUSED'), idle=True),
        Row('provision_synthesis', frozenset((M,)), 'Provision synthesis engines, presets and wavetables',
            (mna, 'NOT_IDLE', 'STORAGE_ADMISSION_REFUSED'), idle=True),
        Row('remove_instrument', frozenset((M,)), 'Remove or replace installed instruments',
            (mna, 'NOT_IDLE', 'CONFIRMATION_REQUIRED'), idle=True),
        Row('remove_synthesis', frozenset((M,)), 'Remove or replace installed synthesis engines',
            (mna, 'NOT_IDLE', 'CONFIRMATION_REQUIRED'), idle=True),
        Row('reclaim', frozenset((M,)), 'Archive or remove reviewed material from local storage',
            (mna, 'NOT_IDLE', 'ASSET_REFERENCED', 'REVIEW_STALE', 'SELECTION_INVALID',
             'BACKUP_ACKNOWLEDGEMENT_REQUIRED', 'REVISION_CONFLICT', 'CONFIRMATION_REQUIRED'), idle=True,
            needs_revision=True),
        # V4.3 (ADR 0031, 0037, 0042): authorised by those ADRs and docs/CONTROLLER-PROTOCOL.md, not by a matrix row
        Row('reclaim_remove', frozenset((M,)), None,
            (mna, 'CAPABILITY_UNAVAILABLE'), idle=True, needs_revision=True),
        Row('storage_inspect', frozenset((M,)), None, (mna, 'MEDIA_UNAVAILABLE', 'MEDIA_NOT_PREPARED', 'SELECTION_INVALID',
                                                      'ARCHIVE_UNAVAILABLE', 'ARCHIVE_INVALID', 'ARCHIVE_UNSUPPORTED_FORMAT',
                                                      'CAPABILITY_UNAVAILABLE')),
        Row('media', frozenset((M,)), None, (mna, 'NOT_IDLE', 'MEDIA_UNAVAILABLE', 'MEDIA_NOT_ELIGIBLE', 'MEDIA_BUSY',
                                            'MEDIA_CHANGED', 'PRIVILEGE_UNAVAILABLE', 'TRANSACTION_ACTIVE',
                                            'CONFIRMATION_REQUIRED', 'DESTRUCTIVE_CONFIRMATION_REQUIRED'), idle=True),
        Row('backup', frozenset((M,)), None, (mna, 'NOT_IDLE', 'SELECTION_INVALID', 'MEDIA_UNAVAILABLE', 'MEDIA_NOT_PREPARED',
                                             'MEDIA_BUSY', 'MEDIA_CHANGED', 'TARGET_INSUFFICIENT', 'ARCHIVE_UNAVAILABLE',
                                             'ARCHIVE_INVALID', 'ARCHIVE_UNSUPPORTED_FORMAT', 'TRANSACTION_ACTIVE',
                                             'PLAN_STALE', 'STORAGE_ADMISSION_REFUSED', 'STORAGE_RECOVERY_REQUIRED',
                                             'REVISION_CONFLICT', 'CONFIRMATION_REQUIRED'), idle=True, needs_revision=True),
        Row('storage_job', frozenset((M,)), None, (mna, 'OPERATION_STATE_INVALID')),
        Row('delete_asset', frozenset((M,)), 'Permanently delete a retained stem or asset',
            (mna, 'NOT_IDLE', 'ASSET_REFERENCED', 'CONFIRMATION_REQUIRED'), idle=True),
    )}


ROWS = MappingProxyType(_rows())
CONFIRMING_ROWS = frozenset(('remove_instrument', 'remove_synthesis', 'delete_asset', 'reclaim', 'reclaim_remove', 'media',
                             'backup'))

# -- payload vocabulary: one global type per field name, so no operation can invent a free-form field --------
_ENUMS = {
    'target': ('performance', 'creative', 'management'),
    'scope': ('capture', 'cue', 'subset', 'all_eligible'),
    'action': ('create', 'rename', 'add_song', 'remove_song', 'reorder'),
    # session ORGANISATION (how capture targets are organised) and RENDERING POLICY (when generation takes place) are
    # independent (spec 8.10.7): all four combinations exist and neither is inferred from the other
    'kind': ('planned', 'exploratory'),
    'rendering': ('immediate', 'deferred'),
    'disposition': ('archive', 'remove'),     # which reclamation a storage review is for (V4.1)
    'profile': ('performance', 'full'),       # backup profile (ADR 0031, V4.3)
    'conflict': ('copy', 'skip'),             # restore conflict choice (ADR 0031, V4.3)
}
_NUMBERS = {'gain_db': (-60.0, 12.0), 'prominence': (0.0, 1.0), 'placement': (-1.0, 1.0)}
_INTS = {'position': (0, 1000)}
_BOOLS = ('enabled', 'foreground')
_NAMES = ('name',)
_IDS = ('draft_id', 'session_id', 'slot_id', 'capture_id', 'take_id', 'layer_id', 'instrument_id', 'profile_id',
        'candidate_id', 'job_id', 'route_id', 'song_id', 'setlist_id', 'build_id', 'asset_id', 'proposal_id', 'material_id', 'cursor',
        'cue_id', 'strategy_id', 'effect_id', 'replacement_id', 'receipt_id', 'review_id', 'media_id', 'archive_id')
_ID_LISTS = {'job_ids': 16, 'cue_ids': 16, 'candidate_ids': 4, 'entity_ids': 16}
FIELDS = frozenset(_ENUMS) | frozenset(_NUMBERS) | frozenset(_INTS) | frozenset(_BOOLS) | frozenset(_NAMES) \
    | frozenset(_IDS) | frozenset(_ID_LISTS) | {'changes'}


@dataclass(frozen=True)
class Operation:
    id: str
    row: str
    required: tuple = ()
    optional: tuple = ()
    permission: str = 'creative'
    exposed: bool = True
    expects: tuple = ()          # expected-revision keys the operation REQUIRES ('state' | 'config' | 'domain')
    expects_optional: tuple = ()
    confirm: bool = False
    note: str = ''

    @property
    def resource(self) -> str | None:
        """The mutable simulated state this operation decides (None: it decides none, e.g. read-only inspection or an
        operation whose effect is fenced by the domain revision). Two operations on the same resource conflict: the
        one admitted later wins and an earlier one that commits after it is superseded."""
        return RESOURCE_OF.get(self.id)

    @property
    def spec(self) -> Row:
        return ROWS[self.row]

    @property
    def kind(self) -> str:
        return {'nav': 'existing', 'mode': 'existing', 'config': 'configuration',
                'inspect_core': 'inspection', 'inspect': 'inspection'}.get(self.row, 'simulated-capability')


def _build():
    ops = []

    def add(row, ids, required=(), optional=(), perm=None, **kw):
        perm = perm or {'nav': 'navigate', 'mode': 'mode', 'config': 'configure', 'inspect_core': 'inspect',
                        'inspect': 'inspect'}.get(row) or ('management' if M in ROWS[row].modes and C not in ROWS[row].modes
                                                          else 'creative')
        for i in ids.split():
            ops.append(Operation(i, row, tuple(required), tuple(optional), perm, **kw))

    add('nav', 'cue.next cue.previous cue.reset', expects_optional=('state',))
    ops.append(Operation('cue.go', 'nav', permission='navigate', exposed=False,
                         note='GO is physical only (ADR 0012); controllers are not offered it'))
    ops.append(Operation('cue.stop', 'nav', permission='navigate', exposed=False,
                         note='STOP is physical only (ADR 0012); controllers are not offered it'))
    add('mode', 'mode.request', ['target'], confirm=True)
    add('config', 'config.stage', ['changes'], expects=('config',))
    add('config', 'config.apply', ['proposal_id'], expects=('config',), confirm=True)
    add('config', 'config.discard')
    add('config', 'config.rollback', expects=('config',), confirm=True)
    add('inspect_core', 'inspect.status inspect.operations inspect.config inspect.normalization')
    add('inspect', 'inspect.catalogue inspect.registry inspect.layers inspect.context inspect.sessions '
                   'inspect.library inspect.storage', optional=['draft_id'])
    add('inspect', 'inspect.storage_entities')
    add('inspect', 'inspect.timing_retention', optional=['cursor', 'song_id'])
    add('inspect', 'inspect.storage_review', ['disposition', 'entity_ids'])
    add('inspect', 'inspect.backup_review', ['receipt_id'])
    add('reclaim', 'storage.archive', ['entity_ids', 'review_id'], [], expects=('domain',), confirm=True)
    # F07: removal without a durable archive has no representation yet; it is listed as unavailable, never as an offer
    add('reclaim_remove', 'storage.remove', ['entity_ids', 'review_id'], [], expects=('domain',), confirm=True)
    # V4.3: backup, restoration and removable-media preparation. Controllers name musical entities, a profile and an opaque
    # media/archive identity; they never name a path, a device node, a command or a file.
    add('inspect', 'inspect.backup_status inspect.transaction')
    add('storage_inspect', 'inspect.media', perm='inspect')
    add('storage_inspect', 'inspect.archives', ['media_id'], perm='inspect')
    add('storage_inspect', 'inspect.backup_plan', ['profile', 'media_id'], ['entity_ids', 'setlist_id', 'build_id'], perm='inspect')
    add('storage_inspect', 'inspect.restore_plan', ['media_id', 'archive_id'], ['entity_ids', 'conflict'], perm='inspect')
    add('media', 'media.prepare', ['media_id'], confirm=True)
    add('media', 'media.release', ['media_id'])
    add('backup', 'storage.backup', ['profile', 'media_id', 'review_id'], ['entity_ids', 'setlist_id', 'build_id'],
        expects=('domain',), confirm=True)
    add('backup', 'storage.restore', ['media_id', 'archive_id', 'review_id'], ['entity_ids', 'conflict'],
        expects=('domain',), confirm=True)
    add('storage_job', 'storage.cancel')
    add('storage_job', 'storage.reconcile', ['media_id'])
    add('instrument_select', 'layer.select_instrument', ['layer_id', 'instrument_id'])
    add('instrument_select', 'layer.select_profile', ['layer_id', 'profile_id'])
    add('layer_edit', 'layer.add', ['draft_id'], ['instrument_id', 'profile_id'], expects=('domain',))
    add('layer_edit', 'layer.remove layer.disable layer.enable layer.duplicate', ['layer_id'], expects=('domain',))
    add('layer_edit', 'layer.replace_instrument', ['layer_id', 'instrument_id'], expects=('domain',))
    add('layer_edit', 'layer.set_gain', ['layer_id', 'gain_db'], expects=('domain',))
    add('layer_edit', 'layer.set_placement', ['layer_id', 'placement'], expects=('domain',))
    add('layer_edit', 'layer.set_prominence', ['layer_id', 'prominence'], expects=('domain',))
    add('layer_edit', 'layer.set_effect', ['layer_id', 'effect_id'], expects=('domain',))
    add('layer_lock', 'layer.lock layer.unlock', ['layer_id'], expects=('domain',))
    add('context', 'context.set_profile', ['draft_id', 'profile_id'], expects=('domain',))
    add('context', 'context.set_override', ['draft_id', 'strategy_id'], ['layer_id', 'cue_id'], expects=('domain',))
    add('context', 'context.select_strategy', ['draft_id', 'strategy_id'], expects=('domain',))
    add('generate_layer', 'layer.generate layer.regenerate layer.alternative', ['layer_id'])
    add('audition', 'audition.select_material', ['material_id'])
    add('audition', 'audition.select_layer', ['layer_id'])
    add('audition', 'audition.start audition.stop audition.restart audition.repeat audition.previous '
                    'audition.next')
    add('audition', 'audition.solo audition.mute', ['layer_id', 'enabled'])
    add('audition', 'candidate.compare', ['candidate_ids'])
    add('audition', 'candidate.restore', ['candidate_id'])
    add('draft_name', 'draft.create', ['name'])
    add('draft_name', 'draft.rename', ['draft_id', 'name'])
    add('draft_assoc', 'draft.associate_capture', ['draft_id', 'capture_id'], ['take_id'], expects=('domain',))
    add('draft_assoc', 'draft.create_cue draft.refine_cue', ['draft_id', 'name'], ['cue_id'], expects=('domain',))
    add('approve', 'draft.approve', ['draft_id'], ['cue_id'], expects=('domain',))
    add('publish', 'song.publish', ['draft_id'], expects=('domain',), confirm=True)
    add('setlist', 'setlist.manage', ['action'], ['setlist_id', 'song_id', 'name', 'position'], expects=('domain',))
    add('session', 'session.create', [], ['session_id', 'name', 'kind', 'rendering'])
    add('session', 'session.arm session.suspend session.resume session.close', ['session_id'])
    add('session', 'slot.define', ['session_id', 'name'])
    add('session', 'slot.rename', ['session_id', 'slot_id', 'name'])
    add('session', 'slot.reorder', ['session_id', 'slot_id', 'position'])
    add('session', 'slot.arm', ['session_id', 'slot_id'])
    add('session', 'capture.rename', ['capture_id', 'name'])
    add('session', 'capture.associate', ['capture_id', 'draft_id'], ['cue_id'])
    add('session', 'capture.retain', ['capture_id'])
    add('session', 'capture.reorder', ['capture_id', 'position'])
    add('session', 'capture.discard', ['capture_id'], expects=('domain',), confirm=True)
    add('capture', 'capture.start', [], ['slot_id'])
    add('capture', 'capture.stop')
    add('queue', 'generation.queue', ['scope'], ['capture_id', 'cue_ids', 'foreground'], expects=('domain',))
    add('cancel', 'job.cancel', ['job_id'])
    add('cancel', 'job.cancel_pending', ['job_ids'])
    add('route', 'audition.select_route', ['route_id'])
    add('route', 'audition.preview_stereo', [], ['material_id'])
    add('provision_instrument', 'instrument.provision', ['asset_id'])
    add('provision_synthesis', 'synthesis.provision', ['asset_id'])
    add('remove_instrument', 'instrument.remove', ['asset_id'], expects=('domain',), confirm=True)
    add('remove_instrument', 'instrument.replace', ['asset_id', 'replacement_id'], expects=('domain',), confirm=True)
    add('remove_synthesis', 'synthesis.remove', ['asset_id'], expects=('domain',), confirm=True)
    add('remove_synthesis', 'synthesis.replace', ['asset_id', 'replacement_id'], expects=('domain',), confirm=True)
    add('delete_asset', 'asset.delete', ['asset_id'], expects=('domain',), confirm=True)
    return {o.id: o for o in ops}


OPERATIONS = MappingProxyType(_build())

# Conflict classes: state with an authoritative effect that does NOT advance the published domain revision. A static,
# small set, so the bookkeeping the core keeps for it is bounded by construction.
_RESOURCES = {
    'audition.route': 'audition.select_route audition.preview_stereo',
    'audition.selection': 'audition.select_material audition.select_layer candidate.restore',
    'foreground': 'capture.start capture.stop audition.start audition.stop audition.restart audition.repeat '
                  'audition.previous audition.next',
    'session': 'session.arm session.suspend session.resume session.close slot.arm slot.define slot.rename '
               'slot.reorder',
    'jobs': 'generation.queue job.cancel job.cancel_pending',
}
RESOURCE_OF = MappingProxyType({op: res for res, ops in _RESOURCES.items() for op in ops.split()})
RESOURCES = tuple(_RESOURCES)


# -- admission --------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Context:
    mode: str
    playback_active: bool
    safely_idle: bool
    available: Callable[[str], bool]     # capability row -> provided by this appliance?
    grants: frozenset


def admit(op: Operation, ctx: Context) -> str | None:
    """The single admission decision, independent of payload and revisions: None when the operation is admitted
    now, else the stable reason code. Order is part of the contract: exposure, permission, then (for audition
    rows) active playback, mode, idle, capability. Capability availability is evaluated last so that an operation
    refused by mode is never described as merely unavailable."""
    if not op.exposed:
        return 'OPERATION_NOT_EXPOSED'
    if op.permission not in ctx.grants:
        return 'UNAUTHORIZED'
    row = op.spec
    if row.no_playback and ctx.playback_active:
        return 'PLAYBACK_ACTIVE'
    if ctx.mode not in row.modes:
        return 'MODE_NOT_ADMITTED'
    if row.idle and not ctx.safely_idle:
        return 'NOT_IDLE'
    if row.capability and not ctx.available(row.key):
        return 'CAPABILITY_UNAVAILABLE'
    return None


# -- payload validation -----------------------------------------------------------------------------------
class Invalid(Exception):
    """Payload problem; the text is fixed vocabulary and never contains controller-supplied content."""


def _valid_name(v) -> bool:
    if type(v) is not str or not 1 <= len(v) <= 64 or v != v.strip():
        return False
    return not any(unicodedata.category(c) in ('Cc', 'Cf', 'Cs', 'Co', 'Cn', 'Zl', 'Zp') for c in v)


def _check_field(name, v):
    if name in _ENUMS:
        if type(v) is not str or v not in _ENUMS[name]:
            raise Invalid(f'"{name}" is not an allowed value')
    elif name in _NUMBERS:
        lo, hi = _NUMBERS[name]
        if type(v) not in (int, float) or not math.isfinite(v) or not lo <= v <= hi:
            raise Invalid(f'"{name}" must be a finite number within its range')
    elif name in _INTS:
        lo, hi = _INTS[name]
        if type(v) is not int or not lo <= v <= hi:
            raise Invalid(f'"{name}" must be an integer within its range')
    elif name in _BOOLS:
        if type(v) is not bool:
            raise Invalid(f'"{name}" must be true or false')
    elif name in _NAMES:
        if not _valid_name(v):
            raise Invalid(f'"{name}" must be a short plain name')
    elif name in _ID_LISTS:
        # element types and identifier syntax are checked BEFORE anything hashes or compares the elements
        if type(v) is not tuple or not 1 <= len(v) <= _ID_LISTS[name] or not all(valid_id(i) for i in v) \
                or len(set(v)) != len(v):
            raise Invalid(f'"{name}" must be a short list of distinct identifiers')
    elif name in _IDS:
        if not valid_id(v):
            raise Invalid(f'"{name}" must be a valid identifier')
    elif name == 'changes':
        if not isinstance(v, type(MappingProxyType({}))) or not 1 <= len(v) <= 8:
            raise Invalid('"changes" must be a short mapping of setting names to values')
        for k, x in v.items():
            if not re.fullmatch(r'[a-z_]{1,24}\.[a-z_]{1,32}', k) or type(x) not in (int, float, str, bool) \
                    or (type(x) is str and len(x) > 64) or (type(x) is float and not math.isfinite(x)):
                raise Invalid('"changes" holds a malformed setting entry')


def validate_payload(op: Operation, payload) -> None:
    """Raise Invalid unless `payload` has exactly the operation's declared fields, each of its vocabulary type."""
    allowed = set(op.required) | set(op.optional)
    for k in payload:
        if k not in FIELDS or k not in allowed:
            raise Invalid('the payload has an unsupported field')
    for k in op.required:
        if k not in payload:
            raise Invalid(f'the field "{k}" is required')
    for k, v in payload.items():
        _check_field(k, v)


def validate_expect(op: Operation, expect) -> str | None:
    """None, or INVALID_PAYLOAD when the supplied expected revisions are not ones the operation can carry."""
    allowed = set(op.expects) | set(op.expects_optional)
    return 'INVALID_PAYLOAD' if any(k not in allowed for k in expect) else None


def missing_revision(op: Operation, expect) -> str | None:
    """REVISION_REQUIRED when a revision the operation depends on was not supplied. Evaluated after admission, so
    an operation that is merely unavailable on this appliance is reported as such, not as a missing revision."""
    return 'REVISION_REQUIRED' if any(k not in expect for k in op.expects) else None

