"""PR 39 fourth remediation negative controls (F14, F15). Run with the repository root as the argument against c18864e and against the corrected
tree. Synthetic catalogue; real temporary directories and the real storage-domain authority; nothing is fetched or installed."""
import sys
root = sys.argv[1]
sys.path.insert(0, root)
from cue.resources import manager as M  # noqa: E402
from tests.resourcerig import Rig  # noqa: E402
from tests.test_resources_manager import catalogue, package  # noqa: E402

GiB = 1 << 30
cat = catalogue(package('fx.one', ('a',)))
ctx = M.Context('MANAGEMENT', idle=True)
rig = Rig()
mgr = M.Manager(cat, rig.domains, supported_adapters=(('fx-engine', '1.0'),))
plan = mgr.plan_provisioning(['fx.one'], ctx, measured={'fx.one': {'archive': GiB, 'expanded': GiB}})
print('F14 valid plan: final', plan['final_bytes'], 'peak', plan['peak_bytes'], 'fits', plan['fits'])
forged = {**plan, 'final_bytes': 0, 'peak_bytes': 0}
try:
    h = mgr.reserve_provisioning(forged, ctx)
    print('F14 forged plan (0 bytes): RESERVED', h.request.final_bytes, 'final /', h.request.peak_bytes, 'peak; ledger pending', rig.ledger().pending()[0])
    h.release()
except M.ResourceError as e:
    print('F14 forged plan (0 bytes): refused', e.code, '; ledger pending', rig.ledger().pending()[0])
rig.unmount()
try:
    rows = mgr.list_sources(ctx, available_only=False)
    print('F15 unmounted creative storage: listed', len(rows), 'sources; reasons of the first', rows[0]['reasons'])
except Exception as e:
    print('F15 unmounted creative storage:', type(e).__name__, e)
