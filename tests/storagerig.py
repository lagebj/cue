"""Test infrastructure for the shared storage policy (V4.1). SIMULATED storage only: no filesystem, no hardware.

`Disk` is a controllable filesystem reading; `Clock` a controllable monotonic clock; `inventory()` builds a small
musical library from plain facts. Nothing here is evidence about a real SSD or real removable media."""
import threading

from cue.controller.core import Handled
from cue.storage import inventory as I
from cue.storage import policy as P
from cue.storage import review as R
from cue.storage.ledger import Ledger
from cue.storage.policy import GiB, Policy, Sampler
from cue.storage.view import StorageView


class Clock:
    def __init__(self, now=100.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, s):
        self.now += s


class Disk:
    """A fake filesystem reading. `used_pct` is of the MEASURED total, whatever the nominal SSD size."""

    def __init__(self, clock, total=100 * GiB, free=None, available=None):
        self.clock, self.total = clock, total
        self.free = total if free is None else free
        self.available = self.free if available is None else available
        self.fail = False
        self.gate = None          # a threading.Event the measurement waits on (a stalled filesystem)
        self.calls = 0

    def set_used(self, pct_x10):      # per mille, exact boundaries
        self.free = self.total - -(-self.total * pct_x10 // 1000)
        self.available = self.free

    def measure(self, path):
        self.calls += 1
        if self.gate is not None:
            self.gate.wait(10)
        if self.fail:
            raise OSError(5, 'simulated I/O error')
        return P.Sample(self.total, self.free, self.available, self.clock())


def make_ledger(total=100 * GiB, used_pm=100, reserve=15 * GiB, policy=None, now=100.0):
    clock = Clock(now)
    disk = Disk(clock, total)
    disk.set_used(used_pm)
    sampler = Sampler('/sim', disk.measure, clock)
    sampler.refresh()
    return Ledger(policy or Policy.build(reserve), sampler), disk, sampler, clock


def asset(d, size, cat='created'):
    return I.StoredAsset(d, size, cat)


def inventory(revision=1, **kw):
    """songs: a (shared with b), b, c; setlists: show (current) holds a; old (previous) holds nothing yet."""
    assets = {d: asset(d, n) for d, n in (('sha256:a', 100), ('sha256:shared', 400), ('sha256:b', 200),
                                          ('sha256:c', 300), ('sha256:csrc', 1000))}
    songs = (I.SongEntry('a', 'Alpha', 1, {'sha256:a': I.PLAYBACK, 'sha256:shared': I.PLAYBACK}),
             I.SongEntry('b', 'Bravo', 1, {'sha256:b': I.PLAYBACK, 'sha256:shared': I.PLAYBACK}),
             I.SongEntry('c', 'Charlie', 1, {'sha256:c': I.PLAYBACK, 'sha256:csrc': I.EDITABLE}, created=True,
                         kept_for_editing=True))
    setlists = (I.SetlistEntry('show', 'Show', ('a',), I.CURRENT), I.SetlistEntry('old', 'Old show', (), I.PREVIOUS))
    base = dict(assets=assets, songs=songs, setlists=setlists)
    base.update(kw)
    return I.Inventory(revision, **base)


def receipt(rid='r1', songs=None, profile='full', status='verified', closure=(), **kw):
    return I.Receipt(rid, songs or {'c': 1}, profile, status, frozenset(closure), 'BACKUP-USB', 1300, **kw)


class Executor:
    """Simulated destructive capability: applies a reviewed plan to an in-memory inventory. Not an
    implementation of archival; it exists so the controller contract can be tested end to end."""

    def __init__(self, holder):
        self.holder = holder
        self.calls = []

    def execute(self, op, ids, review_id):
        self.calls.append((op, tuple(ids), review_id))
        inv = self.holder['inv']
        p = R.plan(inv, op, ids)
        gone = set(ids)
        if op == R.ARCHIVE:
            songs = tuple(I.SongEntry(s.song_id, s.label, s.revision, {}, archived=True) if s.song_id in gone else s
                          for s in inv.songs)
            inv2 = I.Inventory(inv.revision + 1, inv.assets, songs, inv.setlists, inv.drafts, inv.receipts)
        else:
            inv2 = I.Inventory(inv.revision + 1, inv.assets, inv.songs, inv.setlists,
                               tuple(d for d in inv.drafts if d.draft_id not in gone), inv.receipts)
        holders = inv2.holders()
        inv2 = I.Inventory(inv2.revision, {d: a for d, a in inv2.assets.items() if d in holders}, inv2.songs,
                           inv2.setlists, inv2.drafts, inv2.receipts)
        self.holder['inv'] = inv2
        return Handled('accepted', None, 'Done.', {'freed_bytes': p.freed_bytes, 'inventory_revision': inv2.revision})
