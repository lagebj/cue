"""The storage capability provider of the controller protocol (ADR 0023, ADR 0020, V4.1). It lives in the controller
package, which may use the pure `cue.storage` package; nothing in `cue.storage` imports the controller.

It serves the READ-ONLY storage inspections from a `StorageView` (in-memory, collector-fed, never a scan) and
refuses every destructive operation as unavailable unless an `executor` is supplied. No executor exists on the
deployed appliance: archival, removal, export and restore are not implemented yet (V4.3), so they never report
success. A test, or a later milestone, supplies an executor behind the same boundary.
"""
from typing import Mapping

from ..storage import review as R
from ..storage.view import StorageView
from .core import CapabilityProvider, Handled

INSPECTIONS = ('inspect.storage', 'inspect.storage_entities', 'inspect.storage_review', 'inspect.backup_review')
LIBRARY_INSPECTION = 'inspect.library'


class StorageProvider(CapabilityProvider):
    def __init__(self, view: StorageView, executor=None, library=None):
        self.view = view
        self.executor = executor     # None: no destructive storage capability exists
        self.library = library       # None: no durable library; else a callable returning the in-memory library view

    def available(self, row: str) -> bool:
        return row == 'inspect' or (row == 'reclaim' and self.executor is not None)

    def domain_revision(self) -> int | None:
        return self.view.revision()

    def prepare(self, operation: str, payload: Mapping):
        """In-memory assembly, outside the arbitration lock; never touches a disk."""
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

    def handle(self, operation: str, payload: Mapping, prepared=None) -> Handled:
        if operation in INSPECTIONS or (operation == LIBRARY_INSPECTION and self.library is not None):
            if prepared is None:      # a review or receipt the appliance does not hold
                return Handled('rejected', 'SELECTION_INVALID')
            return Handled('accepted', None, 'Read-only storage information.', prepared)
        if operation in ('storage.archive', 'storage.remove') and self.executor is not None:
            op = R.ARCHIVE if operation == 'storage.archive' else R.REMOVE
            inv = self.view._inventory()
            if inv is None:
                return Handled('rejected', 'CAPABILITY_UNAVAILABLE')
            # The core owns the confirmation sequence (`confirmation_stages`): a request reaches this commit only after
            # every stage it needs was confirmed and consumed, so the acknowledgement is not a field a caller can set.
            why = R.revalidate(inv, op, list(payload['entity_ids']), payload['review_id'], acknowledged=True)
            if why:
                return Handled('rejected', why)
            return self.executor.execute(op, list(payload['entity_ids']), payload['review_id'])
        return Handled('rejected', 'CAPABILITY_UNAVAILABLE')

    def confirmation_stages(self, operation: str, payload: Mapping) -> int:
        if operation not in ('storage.archive', 'storage.remove'):
            return 1
        inv = self.view._inventory()
        p = None if inv is None else R.plan(inv, R.ARCHIVE if operation == 'storage.archive' else R.REMOVE,
                                            list(payload.get('entity_ids', ())))
        return 2 if p is not None and p.requires_acknowledgement else 1

    def consequences(self, operation: str, payload: Mapping) -> str:
        inv = self.view._inventory()
        op = R.ARCHIVE if operation == 'storage.archive' else R.REMOVE
        p = None if inv is None else R.plan(inv, op, list(payload.get('entity_ids', ())))
        if p is None:
            return 'The selection could not be reviewed.'
        lost = sorted({x for i in p.items for x in i.capabilities_lost})
        unb = [i.label for i in p.items if i.unbacked_roles]
        text = f'{len(p.items)} item(s) would be removed locally, freeing {p.freed_bytes} bytes.'
        if lost:
            text += ' This ends: ' + ', '.join(lost) + '.'
        if unb:
            text += ' Not covered by a verified backup of this revision: ' + ', '.join(unb[:4]) + '.'
        return text
