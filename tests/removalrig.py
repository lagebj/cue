"""PR 40 F10 test infrastructure: removal of an approved revision needs REAL verified Full recovery evidence, exactly as in production. A helper
creates it (a real Full backup to a simulated medium, verified, recorded as a receipt) and returns the receipt the coverage evaluator accepts.
No production bypass exists; a pure representation test that must not run a destructive operation builds an immutable fixture instead."""
import atexit
import shutil

from cue.storage import inventory as I
from cue.store import view as V
from tests.backuprig import Lifecycle


def life(r) -> Lifecycle:
    if not hasattr(r, '_removal_life'):
        l = Lifecycle(store_rig=r)
        l.service.synchronous = True
        atexit.register(shutil.rmtree, l.tmp, True)
        r._removal_life = l
    return r._removal_life


def current_receipt(r, song='alpha'):
    inv = V.inventory_from_snapshot(r.store.snapshot())
    return I.coverage(inv, inv.song(song))['editing_receipt']


def full_receipt(r, song='alpha'):
    """Back the song up (Full) now and return the receipt id that covers its CURRENT state."""
    l = life(r)
    plan, tx = l.backup('full', entity_ids=[song])
    assert tx['state'] == 'succeeded', tx
    rid = current_receipt(r, song)
    assert rid is not None
    return rid


def clean_dest(a, songs=('gamma',)):
    """A genuinely clean appliance with timing enabled, a rig that can approve revisions and no `alpha`: the destination of a restore under the
    archived song identity. Returns (Lifecycle, PinRig)."""
    from tests.pinrig import PinRig
    pr = PinRig(songs=songs)
    d = Lifecycle(store_rig=pr, media_dir=a.media)
    a.dests.append(d)
    return d, pr
