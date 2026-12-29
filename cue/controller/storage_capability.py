"""The storage capability provider of the controller protocol (ADR 0023, ADR 0020, V4.1). It lives in the controller
package, which may use the pure `cue.storage` package; nothing in `cue.storage` imports the controller.

It serves the READ-ONLY storage inspections from a `StorageView` (in-memory, collector-fed, never a scan) and
refuses every destructive operation as unavailable unless an `executor` is supplied. No executor exists on the
deployed appliance: archival, removal, export and restore are not implemented yet (V4.3), so they never report
success. A test, or a later milestone, supplies an executor behind the same boundary.

V4.3 adds an optional `backup` service (cue.backup.service.BackupService): backup status and plans, backup and restore
jobs, removable-media preparation and the real archival executor. A job is asynchronous: the controller is answered
`in_progress` and reads the outcome with `inspect.transaction`. A running job makes the appliance not idle (so the mode
cannot change under it) and is never a foreground (creative) activity. Nothing here starts audio.
"""
from typing import Mapping

from ..storage import review as R
from ..storage import timing_review as TRV
from ..storage.view import StorageView
from .core import CapabilityProvider, Handled

INSPECTIONS = ('inspect.storage', 'inspect.storage_entities', 'inspect.storage_review', 'inspect.backup_review')
LIBRARY_INSPECTION = 'inspect.library'
BACKUP_OPS = ('storage.reconcile', 'inspect.media', 'inspect.archives', 'inspect.backup_plan', 'inspect.restore_plan', 'inspect.backup_status',
              'inspect.transaction', 'media.prepare', 'media.release', 'storage.backup', 'storage.restore',
              'storage.cancel')
BACKUP_ROWS = ('storage_inspect', 'media', 'backup', 'storage_job')


class ArchiveExecutor:
    """Executes an already revalidated, doubly confirmed archival through the durable store. Removal of disposable drafts has
    no durable representation (documented): it never reports success."""

    def __init__(self, backup):
        self.backup = backup

    def execute(self, op: str, entity_ids, review_id: str) -> Handled:
        if op != R.ARCHIVE:
            return Handled('rejected', 'SELECTION_INVALID')
        try:
            r = self.backup.start_archive(entity_ids, review_id)      # admission only: the slow work is the storage job's
        except Exception as e:
            if not getattr(e, 'is_refusal', False):
                raise
            return Handled('rejected', _reason(e.code), e.message)
        done = r.get('state') not in (None, 'running')
        return Handled('accepted' if done else 'in_progress', None,
                       'Started. Read the outcome with inspect.transaction.' if not done else 'Done.', r)


class WorkingTimingExecutor:
    """V4T T6: executes an already revalidated, confirmed removal of WORKING timing data through the existing store operations (`Store.discard`
    and `Store.reset`: the one mutation path, with their own authority, idle, generation and review checks). It owns no policy: it
    re-derives the review from the CURRENT snapshot immediately before the first mutation, refuses any difference, and reports what really
    happened (committed metadata, physical reclamation, actual bytes freed), never the estimate. Each record is its own durable
    transaction, so an interruption leaves a prefix removed and the rest intact, which the result states exactly. Approved revisions are
    unreachable from here. The reclaim row is MANAGEMENT-only (the operation table), so the store receives mode 'management'."""

    def __init__(self, store, inventory_of, idle=lambda: True):
        self.store, self.inventory_of, self.idle = store, inventory_of, idle

    def execute(self, op: str, entity_ids, review_id: str) -> Handled:
        if op != R.REMOVE or not TRV.is_timing_selection(entity_ids):
            return Handled('rejected', 'SELECTION_INVALID')
        snap = self.store.snapshot()
        inv = self.inventory_of(snap)
        if inv is None:
            return Handled('rejected', 'CAPABILITY_UNAVAILABLE')
        why = R.revalidate(inv, op, list(entity_ids), review_id, acknowledged=True)
        if why:
            return Handled('rejected', why)
        plan = R.plan(inv, op, list(entity_ids))
        steps = TRV.selected_records(inv, list(entity_ids))
        done, reclaimed, documents, physical, reason, gen = [], 0, 0, 'complete', None, snap.generation
        for h, sid, kind, ref in steps:
            try:
                if kind == 'reset':
                    ws = inv.working_song(sid)
                    reviewed = sorted(it.digest[7:] for it in ws.items)
                    cat = self.store.reset(sid, reviewed=reviewed, mode='management', authorised=True, idle=self.idle,
                                           expected_generation=gen)
                elif kind == 'observation':
                    cat = self.store.discard(sid, observation=ref, mode='management', authorised=True, idle=self.idle,
                                             expected_generation=gen)
                else:
                    cat = self.store.discard(sid, candidate_id=ref, mode='management', authorised=True, idle=self.idle,
                                             expected_generation=gen)
            except Exception as e:                      # a store refusal carries a stable `code` and `message`; anything else is a defect and propagates
                if not isinstance(getattr(e, 'code', None), str) or not hasattr(e, 'detail'):
                    raise
                stale = {'TIMING_STALE': 'REVIEW_STALE', 'REVISION_CONFLICT': 'REVIEW_STALE', 'NOT_IDLE': 'NOT_IDLE',
                                                          'TIMING_UNKNOWN': 'REVIEW_STALE'}.get(e.code)
                if not done:
                    return Handled('rejected', stale or 'OPERATION_STATE_INVALID', e.message)
                return Handled('accepted', None, 'Stopped part way; what was removed is listed. Nothing else was changed.',
                               {'metadata': 'partly_committed', 'removed': done, 'not_removed': [h for h in entity_ids if h not in done],
                                'stopped_because': stale or e.code, 'reclaimed_bytes': reclaimed, 'documents_removed': documents,
                                'estimated_bytes': plan.freed_bytes, 'physical': physical})
            gen = cat.generation
            done.append(h)
            last = getattr(self.store, 'last_removal', None) or {}
            reclaimed += int(last.get('reclaimed_bytes', 0))
            documents += int(last.get('documents_removed', 0))
            if last.get('physical') != 'complete':
                physical, reason = 'pending', last.get('reason')
        out = {'metadata': 'committed', 'physical': physical, 'removed': done, 'reclaimed_bytes': reclaimed,
               'estimated_bytes': plan.freed_bytes, 'documents_removed': documents, 'generation': gen,
               # `estimated_bytes` is the recorded size of the documents the review promised; `reclaimed_bytes` is what the collector really
               # freed on the filesystem (allocated blocks, so it is normally at least the estimate). Never the estimate presented as a result.
               'reclaimed_basis': 'allocated filesystem bytes freed by collection',
               'approved_revisions_removed': 0, 'performances_changed': 0}
        if reason:
            out['reason'] = reason
        return Handled('accepted', None, 'Removed. The result states what was really freed.', out)


def _reason(code: str) -> str:
    from . import codes
    return code if code in codes.REASONS else 'CAPABILITY_UNAVAILABLE'


class StorageProvider(CapabilityProvider):
    def __init__(self, view: StorageView, executor=None, library=None, backup=None, timing=None):
        self.view = view
        self.timing = timing         # V4T T6: a WorkingTimingExecutor, or None (working timing data cannot then be removed)
        self.backup = backup         # None: no backup, restore or media capability exists
        self.executor = executor or (ArchiveExecutor(backup) if backup is not None else None)
        self.observe_timeout = 2.0   # seconds the device scan may take before the request is refused (F06)
        self.library = library       # None: no durable library; else a callable returning the in-memory library view

    def available(self, row: str) -> bool:
        if row in BACKUP_ROWS:
            return self.backup is not None
        # F07: `reclaim_remove` (removal that is not an archival) has no durable representation in the production executor
        if row == 'reclaim_remove':
            return self.timing is not None or (self.executor is not None and not isinstance(self.executor, ArchiveExecutor))
        return row == 'inspect' or (row == 'reclaim' and self.executor is not None)

    def foreground_active(self) -> bool:
        """A running storage transaction keeps the appliance not idle: no mode change or other idle-only operation may start
        under it (a transaction is never a creative job, but it IS something that must not be interleaved)."""
        return self.backup is not None and self.backup.busy()

    def activity(self):
        return None if self.backup is None else {'storage_transaction': self.backup.busy()}

    def is_quiescent(self) -> bool:
        return self.backup is None or not self.backup.busy()

    def quiesce(self) -> bool:
        return self.backup is None or not self.backup.busy()

    def observe(self, operation: str, payload: Mapping):
        """SLOW and bounded by the core, outside the arbitration lock: the one scan of the medium the confirmation is bound to.
        `preflight` and `confirmation_context` only read this result (F06: a stalled device scan never holds the lock)."""
        if operation != 'media.prepare' or self.backup is None or self.backup.media is None:
            return None
        return self.backup.observe_media(payload.get('media_id'), self.observe_timeout)

    def confirmation_context(self, operation: str, payload: Mapping, observed=None):
        if operation != 'media.prepare' or not observed or observed == self.backup.UNRESPONSIVE:
            return None
        raw = observed.raw
        return {'op': operation, 'media': observed.media_id, 'topology': observed.topology_revision,
                'diskseq': getattr(raw, 'diskseq', None), 'devt': getattr(raw, 'devt', None),
                'capacity': observed.capacity_bytes}

    def preflight(self, operation: str, payload: Mapping, observed=None):
        if operation != 'media.prepare' or self.backup is None or self.backup.media is None:
            return None
        if not self.backup.media.preparation_enabled():
            return 'PRIVILEGE_UNAVAILABLE'      # the capability gate: never offered for confirmation when it cannot run
        if observed == self.backup.UNRESPONSIVE:
            return 'STORAGE_UNRESPONSIVE'
        if not observed:
            return 'MEDIA_UNAVAILABLE'
        return None if observed.eligible_for_preparation else 'MEDIA_NOT_ELIGIBLE'

    def second_stage_reason(self, operation: str) -> str:
        return 'DESTRUCTIVE_CONFIRMATION_REQUIRED' if operation == 'media.prepare' else super().second_stage_reason(operation)

    def domain_revision(self) -> int | None:
        return self.view.revision()

    def prepare_confirmed(self, operation: str, payload: Mapping, context):
        if operation == 'media.prepare' and self.backup is not None:
            # R01: the destructive staging is bound to the instance the operator confirmed; a fresh discovery may only validate it
            try:
                if not context or context.get('op') != operation or context.get('media') != payload.get('media_id'):
                    return {'_refused': 'MEDIA_CHANGED', '_message': 'no confirmed device instance'}
                return {'token': self.backup.stage_prepare(payload['media_id'], authorised=dict(context))}
            except Exception as e:
                if not getattr(e, 'is_refusal', False):
                    raise
                return {'_refused': _reason(e.code), '_message': e.message}
        return self.prepare(operation, payload)

    def prepare(self, operation: str, payload: Mapping):
        """Assembly outside the arbitration lock. It never changes anything; for the V4.3 operations it is where the medium
        and the archive are read and the reviewed plan is compared with the present state."""
        if operation in BACKUP_OPS and self.backup is not None:
            return self._prepare_backup_op(operation, payload)
        if operation == 'inspect.storage':
            return self.view.summary()
        if operation == 'inspect.storage_entities':
            return self.view.entities()
        if operation == 'inspect.storage_review':
            return self.view.review(payload['disposition'], list(payload['entity_ids']))
        if operation == 'inspect.backup_review':
            return self.view.backup(payload['receipt_id'])
        if operation == LIBRARY_INSPECTION and self.library is not None:
            return self.library()     # an immutable snapshot of the durable library: no I/O, no lock
        return None

    def _prepare_backup_op(self, op: str, p: Mapping):
        b = self.backup
        try:
            if op == 'inspect.media':
                return b.media_view()
            if op == 'inspect.archives':
                return b.list_archives(p['media_id'])
            if op == 'inspect.backup_status':
                return b.backup_status()
            if op == 'inspect.transaction':
                return b.status()
            if op == 'media.release':        # a real filesystem synchronisation: SLOW, so never under the arbitration lock
                return b.release_media(p['media_id'])
            if op == 'storage.reconcile':
                return {'token': True}
            if op == 'inspect.backup_plan':
                return b.plan_backup(p['profile'], p['media_id'], entity_ids=_ids(p), setlist_id=p.get('setlist_id'), build_id=p.get('build_id'))
            if op == 'inspect.restore_plan':
                return b.plan_restore(p['media_id'], p['archive_id'], entity_ids=_ids(p), conflict=p.get('conflict', 'copy'))
            if op == 'storage.backup':
                b.check_backup(p['review_id'], p['profile'], p['media_id'], entity_ids=_ids(p), setlist_id=p.get('setlist_id'), build_id=p.get('build_id'))
            elif op == 'storage.restore':
                b.check_restore(p['review_id'], p['media_id'], p['archive_id'], entity_ids=_ids(p),
                                conflict=p.get('conflict', 'copy'))
            elif op == 'media.prepare':
                return {'_refused': 'MEDIA_CHANGED', '_message': 'a destructive preparation needs its confirmed instance'}
            return {}
        except Exception as e:
            if not getattr(e, 'is_refusal', False):
                raise
            return {'_refused': _reason(e.code), '_message': e.message}

    def _handle_backup_op(self, op: str, p: Mapping, prepared) -> Handled:
        b = self.backup
        if prepared is None:
            return Handled('rejected', 'CAPABILITY_UNAVAILABLE')
        if '_refused' in prepared:
            return Handled('rejected', prepared['_refused'], prepared.get('_message', ''))
        try:
            if op.startswith('inspect.'):
                return Handled('accepted', None, 'Read-only storage information.', prepared)
            if op == 'storage.cancel':
                if not b.cancel():
                    return Handled('rejected', 'OPERATION_STATE_INVALID', 'No cancellable storage transaction is running.')
                return Handled('accepted', None, 'Cancellation requested; the transaction stops at its next safe boundary.')
            if op == 'media.release':
                return Handled('accepted', None, 'Removal status.', {**prepared, 'media': p['media_id']})
            if op == 'storage.reconcile':
                r = b.reconcile_evidence(p['media_id'])
                return Handled('in_progress', None, 'Started. Read the outcome with inspect.transaction.', r)
            if op == 'storage.backup':
                r = b.launch_backup(p['review_id'], p['profile'], p['media_id'], entity_ids=_ids(p), setlist_id=p.get('setlist_id'), build_id=p.get('build_id'))
            elif op == 'storage.restore':
                r = b.launch_restore(p['review_id'], p['media_id'], p['archive_id'], entity_ids=_ids(p),
                                     conflict=p.get('conflict', 'copy'))
            else:
                r = b.launch_prepare(prepared['token'])
        except Exception as e:
            if not getattr(e, 'is_refusal', False):
                raise
            return Handled('rejected', _reason(e.code), e.message)
        done = r.get('state') not in (None, 'running')
        return Handled('accepted' if done else 'in_progress', None,
                       'Started. Read the outcome with inspect.transaction.' if not done else 'Done.', r)

    def handle(self, operation: str, payload: Mapping, prepared=None) -> Handled:
        if operation in BACKUP_OPS and self.backup is not None:
            return self._handle_backup_op(operation, payload, prepared)
        if operation in INSPECTIONS or (operation == LIBRARY_INSPECTION and self.library is not None):
            if prepared is None:      # a review or receipt the appliance does not hold
                return Handled('rejected', 'SELECTION_INVALID')
            return Handled('accepted', None, 'Read-only storage information.', prepared)
        if operation in ('storage.archive', 'storage.remove') and (self.executor is not None or self.timing is not None):
            op = R.ARCHIVE if operation == 'storage.archive' else R.REMOVE
            inv = self.view._inventory()
            if inv is None:
                return Handled('rejected', 'CAPABILITY_UNAVAILABLE')
            if TRV.is_timing_selection(payload.get('entity_ids')) and op == R.REMOVE:
                if self.timing is None:
                    return Handled('rejected', 'CAPABILITY_UNAVAILABLE')
                return self.timing.execute(op, list(payload['entity_ids']), payload['review_id'])      # revalidates again, on the live snapshot
            # The core owns the confirmation sequence (`confirmation_stages`): a request reaches this commit only after
            # every stage it needs was confirmed and consumed, so the acknowledgement is not a field a caller can set.
            why = R.revalidate(inv, op, list(payload['entity_ids']), payload['review_id'], acknowledged=True)
            if why:
                return Handled('rejected', why)
            return self.executor.execute(op, list(payload['entity_ids']), payload['review_id'])
        return Handled('rejected', 'CAPABILITY_UNAVAILABLE')

    def confirmation_stages(self, operation: str, payload: Mapping) -> int:
        if operation == 'media.prepare':
            return 2            # select, then a distinct "Erase and prepare" confirmation bound to this exact device
        if operation not in ('storage.archive', 'storage.remove'):
            return 1
        inv = self.view._inventory()
        p = None if inv is None else R.plan(inv, R.ARCHIVE if operation == 'storage.archive' else R.REMOVE,
                                            list(payload.get('entity_ids', ())))
        return 2 if p is not None and p.requires_acknowledgement else 1

    def consequences(self, operation: str, payload: Mapping) -> str:
        if operation == 'media.prepare':
            return ('Preparing this device ERASES everything on it and creates a Cue backup volume. This is formatting, '
                    'not secure erasure. Nothing local is changed and no audio starts.')
        if operation == 'storage.backup':
            return 'Copies the reviewed selection to the medium and verifies it. Nothing local is deleted or changed.'
        if operation == 'storage.restore':
            return ('Copies the reviewed material into this appliance. Nothing is overwritten, activated or played, and '
                    'existing material is never changed.')
        inv = self.view._inventory()
        op = R.ARCHIVE if operation == 'storage.archive' else R.REMOVE
        p = None if inv is None else R.plan(inv, op, list(payload.get('entity_ids', ())))
        if p is None:
            return 'The selection could not be reviewed.'
        if TRV.is_timing_selection(payload.get('entity_ids')):
            w = sum(1 for i in p.items)
            text = (f'{w} item(s) of rehearsal and working timing data would be removed, estimated to free {p.freed_bytes} bytes '
                    '(the result reports what was really freed). Approved timing revisions, published performances and rendered cues are not changed.')
            if p.requires_acknowledgement:
                text += ' Not covered by a verified Full backup of the song as it is now: ' + ', '.join(i.label for i in p.items if i.ack_required)[:200] + '.'
            return text
        lost = sorted({x for i in p.items for x in i.capabilities_lost})
        unb = [i.label for i in p.items if i.unbacked_roles]
        text = f'{len(p.items)} item(s) would be removed locally, freeing {p.freed_bytes} bytes.'
        if lost:
            text += ' This ends: ' + ', '.join(lost) + '.'
        if unb:
            text += ' Not covered by a verified backup of this revision: ' + ', '.join(unb[:4]) + '.'
        return text


def _ids(p):
    v = p.get('entity_ids')
    return list(v) if v else None
