"""Deterministic reason-code registry of the controller protocol (ADR 0023).

A reason code is a stable machine-readable token; it is never derived from an exception message and is kept
apart from human text (`meaning` is a fixed, safe sentence, the only text the protocol ever adds). Names that
an accepted contract already established are reused: the mode mechanism (ADR 0016, `cue.modes`) and the
operation admission matrix (spec 10.4). `source` records where a name comes from.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Reason:
    code: str
    category: str
    source: str       # 'modes' (ADR 0016 mechanism) | 'matrix' (spec 10.4) | 'protocol' (this contract)
    meaning: str


def _r(category, source, *rows):
    return [Reason(code, category, source, meaning) for code, meaning in rows]


_ALL = (
    _r('envelope', 'protocol',
       ('UNSUPPORTED_PROTOCOL_VERSION', 'The protocol version is not supported by the appliance.'),
       ('MALFORMED_MESSAGE', 'The message is not a well-formed request envelope.'),
       ('MESSAGE_LIMIT_EXCEEDED', 'The message exceeds a logical size, depth or collection bound.'),
       ('UNKNOWN_OPERATION', 'The operation is not on the appliance allow-list.'),
       ('OPERATION_NOT_EXPOSED', 'The operation exists but is deliberately not offered to controllers.'),
       ('INVALID_PAYLOAD', 'The operation payload failed validation.'),
       ('INTERNAL_ERROR', 'The appliance could not process the request; nothing was executed.')) +
    _r('authority', 'protocol',
       ('UNAUTHORIZED', 'This controller is not authorised for the operation.')) +
    _r('session', 'protocol',
       ('SESSION_INVALID', 'The session is unknown, closed or expired; connect again.'),
       ('SESSION_LIMIT_EXCEEDED', 'The appliance cannot admit another controller session.'),
       ('DUPLICATE_REQUEST', 'This request identity was already received; it was not executed again.'),
       ('OUT_OF_ORDER_REQUEST', 'The request is older than one already received in this session.'),
       ('OUTSTANDING_LIMIT', 'Too many requests of this session are in flight.')) +
    _r('mode', 'modes',
       ('STALE_EPOCH', 'The request belongs to an earlier control epoch.'),
       ('MODE_NOT_ADMITTED', 'The operation is not admitted in the current mode.'),
       ('COMMAND_NOT_ADMITTED', 'The command is not part of the admitted vocabulary.'),
       ('MODE_INVALID', 'The requested mode is not a known mode.'),
       ('MODE_NOT_ENABLED', 'The requested mode is not enabled on this appliance.'),
       ('ALREADY_IN_MODE', 'The appliance is already in the requested mode.'),
       ('AUDIO_ACTIVE', 'Audio is active; the mode cannot change.'),
       ('CANNOT_QUIESCE', 'Creative work could not be quiesced; the mode did not change.')) +
    _r('state', 'protocol',
       ('OPERATION_STATE_INVALID', 'The operation is not valid in the current operational state.'),
       ('OPERATION_SUPERSEDED', 'A newer operation on the same state was admitted and committed first; this one was discarded and nothing was applied.'),
       ('CAPABILITY_UNAVAILABLE', 'The operation is admitted but its capability is not available on this appliance.')) +
    _r('state', 'matrix',
       ('PLAYBACK_ACTIVE', 'Playback is active.'),
       ('NOT_IDLE', 'The appliance is not safely idle.'),
       ('CAPABILITY_UNSUPPORTED', 'The selected capability does not support the request.'),
       ('INSTRUMENT_UNAVAILABLE', 'The instrument or synthesis profile is not available.'),
       ('LAYER_LOCKED', 'The layer is locked.'),
       ('CONTEXT_CONFLICT', 'The musical context conflicts with the request.'),
       ('JOB_ALREADY_RUNNING', 'A job is already running.'),
       ('NAME_CONFLICT', 'The name is already in use.'),
       ('ASSET_REFERENCED', 'The asset is still referenced.'),
       ('SESSION_STATE_INVALID', 'The creative session is not in a state that admits the operation.'),
       ('NOT_ARMED', 'No capture target is armed.'),
       ('CAPTURE_BOUND_EXCEEDED', 'A configured capture bound would be exceeded.'),
       ('INPUT_UNAVAILABLE', 'The input is not available.'),
       ('QUEUE_FULL', 'The job queue is full.'),
       ('RECIPE_INCOMPLETE', 'The recipe is incomplete.'),
       ('SOURCE_INVALID', 'The source material is not valid for the request.'),
       ('JOB_NOT_FOUND', 'The job does not exist.'),
       ('JOB_NOT_CANCELLABLE', 'The job cannot be cancelled in its current state.'),
       ('STORAGE_ADMISSION_REFUSED', 'Storage admission refused the request.'),
       ('AUDITION_ROUTE_UNSAFE', 'The audition route is not qualified or not valid.')) +
    _r('storage', 'protocol',
       ('REVIEW_STALE', 'The reviewed selection no longer matches the appliance; review it again.'),
       ('SELECTION_INVALID', 'The selection is empty, too long, duplicated or names material the appliance does not hold.'),
       ('BACKUP_ACKNOWLEDGEMENT_REQUIRED', 'Material is not covered by a verified backup of its current revision; acknowledge this separately.'),
       ('DESTRUCTIVE_CONFIRMATION_REQUIRED', 'Preparing this device erases its contents; confirm "Erase and prepare" for exactly this device.'),
       ('PLAN_STALE', 'What was reviewed no longer matches the appliance or the medium; review it again. Nothing was changed.'),
       ('TRANSACTION_ACTIVE', 'Another storage transaction is running.'),
       ('STORAGE_RECOVERY_REQUIRED', 'Storage needs recovery before this can continue; nothing was changed.'),
       ('MEDIA_UNAVAILABLE', 'The medium is not present or is not the one that was selected.'),
       ('MEDIA_NOT_ELIGIBLE', 'This device may not be used for that purpose.'),
       ('MEDIA_NOT_PREPARED', 'The medium is not prepared for backup; prepare it first.'),
       ('MEDIA_BUSY', 'The medium is in use by another transaction.'),
       ('MEDIA_CHANGED', 'The medium changed after it was reviewed; nothing was changed.'),
       ('TARGET_INSUFFICIENT', 'The medium does not have the space this needs.'),
       ('ARCHIVE_UNAVAILABLE', 'The archive is not present, or never completed.'),
       ('ARCHIVE_INVALID', 'The archive failed validation; nothing was restored.'),
       ('ARCHIVE_UNSUPPORTED_FORMAT', 'This archive was written by a newer release; update Cue to restore it.'),
       ('PRIVILEGE_UNAVAILABLE', 'Preparing media is not available on this appliance.'),
       ('MEDIA_READ_ONLY', 'The medium is read-only: it can be restored from but not backed up to.'),
       ('NO_PUBLISHED_BUILD', 'This setlist has no published build to back up; publish one first.'),
       ('EVIDENCE_NOT_RECORDED', 'The archive is complete but the appliance could not record it; it is not counted as a backup.'),
       ('PERFORMANCE_SEMANTICS_UNREPRESENTABLE', 'This published performance cannot be written exactly as approved by the archive format available here; nothing was written.'),
       ('CAPABILITY_PROVENANCE', 'The musical requirements of this material could not be established or conflict; nothing was changed.'),
       ('STORAGE_UNRESPONSIVE', 'The storage or media subsystem did not answer in time; nothing was changed.')) +
    _r('revision', 'matrix',
       ('REVISION_CONFLICT', 'The expected revision is not the current one.'),
       ('REVISION_STALE', 'The revision a queued target was built on is stale.')) +
    _r('revision', 'protocol',
       ('REVISION_REQUIRED', 'The operation needs an expected revision that was not supplied.')) +
    _r('confirmation', 'matrix',
       ('CONFIRMATION_REQUIRED', 'Explicit confirmation is required; nothing was changed.')) +
    _r('confirmation', 'protocol',
       ('CONFIRMATION_INVALID', 'The confirmation does not match this exact request, session, epoch and revision.')) +
    _r('configuration', 'protocol',
       ('INVALID_CONFIGURATION', 'The resulting configuration is not valid; nothing was changed.'),
       ('CONFIG_APPLY_FAILED', 'The configuration could not be applied; the detail states what was verified.'),
       ('CONFIG_RECOVERY_REQUIRED', 'The outcome of a configuration change could not be established; no further change is accepted until it is reconciled.'),
       ('SETTING_NOT_MANAGEABLE', 'The setting is not manageable through the protocol.'),
       ('STAGED_CHANGE_EXISTS', 'A staged change already exists; discard it first.'),
       ('NO_STAGED_CHANGE', 'There is no matching staged change.'),
       ('NO_PREVIOUS_CONFIGURATION', 'There is no valid previous configuration to roll back to.'))
)

REASONS: dict[str, Reason] = {}
for _reason in _ALL:
    assert _reason.code not in REASONS, _reason.code
    REASONS[_reason.code] = _reason

# Reasons the deployed ModeState already produces; the protocol relays them unchanged.
MODE_REASONS = frozenset(r.code for r in REASONS.values() if r.source == 'modes')


def meaning(code: str) -> str:
    r = REASONS.get(code)
    return r.meaning if r else REASONS['INTERNAL_ERROR'].meaning
