"""Operator-facing storage views (V4.1): the logical content of the future management storage screen.

This is a logical contract, not a user interface and not a file manager: it speaks of songs, setlists, drafts and
backups, never paths, hashes, manifests or directories. Every function reads in-memory state that a collector has
already filled (a `Sampler` reading, the ledger's usage, an `Inventory` snapshot), so serving a view never scans a
disk, hashes a file or waits on I/O, and cannot disturb playback or the HID path.
"""
from typing import Callable

from . import inventory as I
from . import policy as P
from . import review as R
from .ledger import Ledger

MAX_ENTITIES = 64


def _gib(n):
    return P.human(n)


def categories(policy: P.Policy, usage: dict, temporary_within_cache: int = 0) -> list[dict]:
    """Each stored byte appears in exactly one category. The cache ceiling counts everything under the cache root
    (ADR 0007), so its staging and measurement files are shown under 'Temporary and cache data', not twice."""
    use = {k: usage.get(k, 0) for k in policy.categories}
    t = min(max(temporary_within_cache, 0), use.get('usb_cache', 0))
    if 'temporary' in use:
        use['usb_cache'] -= t
        use['temporary'] += t
    out = []
    for c in policy.categories.values():
        out.append({'id': c.id, 'label': c.label, 'managed_by': c.managed, 'bytes': use[c.id], 'text': _gib(use[c.id]),
                    'ceiling_bytes': c.ceiling, 'ceiling_text': None if c.ceiling is None else _gib(c.ceiling)})
    return out


def _protected_and_reclaimable(inv: I.Inventory):
    """Overview figures from the one eligibility rule: bytes some non-removable holder keeps, and bytes held only by
    removable holders (what removing ALL of them would free)."""
    holders, elig = inv.holders(), R.eligibility(inv)
    protected = {d for d, hs in holders.items() if any(not elig.get(h, False) for h in hs)}
    reclaim = {d for d, hs in holders.items() if hs and all(elig.get(h, False) for h in hs)}
    size = lambda ds: sum(inv.assets[d].size for d in ds if d in inv.assets)
    return size(protected), size(reclaim)


class StorageView:
    """Assembles the logical storage views from collector-fed, in-memory sources.

    `inventory`: returns the current `Inventory` or None (not yet collected). `parts`: returns measured parts of the
    cache root, e.g. {'temporary': bytes, 'disposable': bytes} (staging, measurements, obsolete generations), or {}."""

    def __init__(self, ledger: Ledger, inventory: Callable[[], I.Inventory | None],
                 parts: Callable[[], dict] | None = None):
        self.ledger = ledger
        self._inventory = inventory
        self._parts = parts or (lambda: {})

    def revision(self) -> int | None:
        inv = self._inventory()
        return None if inv is None else inv.revision

    def summary(self) -> dict:
        """Indicator, overview and categories. Health comes only from the fresh filesystem reading; the figures
        about content come from the last inventory and say so (`inventory_revision`)."""
        h = self.ledger.health()
        inv, parts = self._inventory(), self._parts()
        usage = self.ledger.usage()
        cats = categories(self.ledger.policy, usage, parts.get('temporary', 0))
        managed = sum(c['bytes'] for c in cats)
        used = None if h.capacity is None else h.capacity - h.free
        prot, reclaim = _protected_and_reclaimable(inv) if inv is not None else (None, None)
        disposable = parts.get('disposable', 0)
        out = {'indicator': h.indicator(),
               'overview': {'capacity_bytes': h.capacity, 'used_bytes': used, 'free_bytes': h.free,
                            'protected_reserve_bytes': h.reserve, 'pending_reservation_bytes': h.pending,
                            'available_for_new_work_bytes': h.admissible,
                            'cue_managed_bytes': managed,
                            'outside_cue_bytes': None if used is None else max(0, used - managed),
                            'outside_cue_reclaimable': False,   # Cue cannot free what it does not manage
                            'protected_material_bytes': prot,
                            'reclaimable_material_bytes': reclaim,
                            'disposable_technical_bytes': disposable,   # the appliance removes these by itself
                            'inventory_revision': None if inv is None else inv.revision},
               'categories': cats + [{'id': 'system_other', 'label': 'System and other storage',
                                      'managed_by': 'none', 'bytes': None if used is None else max(0, used - managed),
                                      'text': 'unknown' if used is None else _gib(max(0, used - managed)),
                                      'ceiling_bytes': None, 'ceiling_text': None}],
               'admission': {'state': h.admission, 'cause': h.cause, 'new_work_possible': h.admission == 'open'}}
        return out

    def entities(self) -> dict:
        inv = self._inventory()
        if inv is None:
            return {'available': False, 'songs': [], 'setlists': [], 'drafts': []}
        holders, elig = inv.holders(), R.eligibility(inv)
        songs = []
        for s in sorted(inv.songs, key=lambda x: (x.label, x.song_id)):
            cov = I.coverage(inv, s)
            fg = R.figures(inv, ('song', s.song_id), {} if s.archived else s.assets, cov['covered'], elig, holders)
            songs.append({'id': s.song_id, 'label': s.label, 'states': list(I.song_states(inv, s)),
                          'bytes': fg['total'], 'protected_bytes': fg['protected'],
                          'reclaimable_bytes': fg['reclaimable'],            # zero whenever it cannot be removed now
                          'shared_with_other_eligible_bytes': fg['shared'],
                          'unbacked': list(cov['unbacked_roles'])})
        drafts = []
        for d in sorted(inv.drafts, key=lambda x: (x.label, x.draft_id)):
            fg = R.figures(inv, ('draft', d.draft_id), d.assets, frozenset(), elig, holders)
            drafts.append({'id': d.draft_id, 'label': d.label, 'disposable': d.disposable, 'in_use': d.in_use,
                           'bytes': fg['total'], 'protected_bytes': fg['protected'], 'reclaimable_bytes': fg['reclaimable']})
        sl = [{'id': x.setlist_id, 'label': x.label, 'role': x.role, 'songs': len(x.songs)}
              for x in sorted(inv.setlists, key=lambda x: (x.label, x.setlist_id))]
        return {'available': True, 'inventory_revision': inv.revision,
                'total': {'songs': len(songs), 'setlists': len(sl), 'drafts': len(drafts)},
                'truncated': len(songs) > MAX_ENTITIES or len(drafts) > MAX_ENTITIES or len(sl) > MAX_ENTITIES,
                'songs': songs[:MAX_ENTITIES], 'setlists': sl[:MAX_ENTITIES], 'drafts': drafts[:MAX_ENTITIES]}

    def review(self, operation: str, selection) -> dict | None:
        inv = self._inventory()
        p = None if inv is None else R.plan(inv, operation, selection)
        return None if p is None else p.view()

    def backup(self, receipt_id: str) -> dict | None:
        inv = self._inventory()
        s = None if inv is None else R.backup_summary(inv, receipt_id)
        if s is None:
            return None
        p = R.review_from_receipt(inv, receipt_id)
        s['review'] = None if p is None else p.view()
        return s
