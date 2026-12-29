"""PR 39 negative controls: the five reviewed behaviours, reproduced through the production path (real stores, simulated medium). Not a test: run `python3 tests/prototypes/pr39_negative_controls.py <repository root>` against 8c26887 (reproduces F01 to F05) and against the corrected tree (shows the corrected result)."""
import sys, os, json, dataclasses
root = sys.argv[1]
sys.path.insert(0, root)
from unittest import mock
from dataclasses import replace
from cue.domain.model import Setlist, Cue, Draft, Layer, Extent, Termination
from cue.domain import timing as T
from cue.storage import inventory as I
from cue.store import schema as S
from cue.store import timing_records as TR
from tests.timingarchiverig import ArchRig
from tests.pinrig import POL
import tests.pinrig as P

def rig():
    a = ArchRig(); a.t.observe(1); a.rec = a.t.approved('alpha', 0); return a

def opaque(a, setlist, required, reserved=None):
    st = a.st
    pb = st.published_build(a.t.publish(setlist=setlist))
    return st.restore_build(setlist, [(e.song_id, e.revision.revision_id) for e in pb.build.entries],
                            {x: {k: getattr(g, k) for k in S._GAIN_KEYS} for x, g in pb.gains.items()}, dataclasses.asdict(pb.policy),
                            required=tuple(required), reserved=reserved)

# F01
a = rig()
a.st.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('beta-only', 'B', ('beta',))), expected_generation=a.t.gen)
opaque(a, 'beta-only', ('future_cap',), {'future_cap': {'ref': 'x'}})
a.t.publish(a.t.pin(a.rec))
name, _ = a.export('full', entity_ids=['alpha'])
cov = a.coverage('alpha')
d = a.dest(); plan = a.plan(d, name)
print('F01 coverage state=%s receipt=%s | restore executable=%s' % (cov['state'], bool(cov['receipt']), plan['executable']))
a.cleanup()

# F02
a = rig(); a.t.add_candidate(9, song='alpha')
bid = a.t.publish(); orig = a.st.published_build(bid)
name, _ = a.export('full', setlist_id='both', build_id=bid)
d = a.dest(); a.restore(d, name)
(b,) = d.r.store.snapshot().builds; got = d.r.store.published_build(b.build_id)
print('F02 original required=%s pins=%d | restored required=%s pins=%d' % (tuple(orig.required), len(orig.pins), tuple(got.required), len(got.pins)))
a.cleanup()

# F03
a = rig(); a.t.add_candidate(5, song='alpha')
c1, c2 = a.st.catalog.library.song('alpha').revisions[0].cues
a.st.commit_library(edit=lambda lib, new: replace(lib, songs=tuple(replace(s, draft=Draft('r1', (c2, c1))) if s.song_id == 'alpha' else s for s in lib.songs)), expected_generation=a.t.gen)
lib = a.st.catalog.library
try:
    r = TR.association_status(a.st.catalog.timing.song('alpha'), lib.song('alpha'), lib)
except TypeError:
    r = TR.association_status(a.st.catalog.timing.song('alpha'), lib.song('alpha'))
print('F03 reversed cue order -> state=%s stale=%s unresolved=%s' % (r['state'], r['stale'], r['unresolved']))
a.cleanup()

# F04
a = rig()
try:
    a.life.system.mutate('sdb', allocation_unit=128 << 10)      # a destination that reports 128 KiB allocation units (simulated)
except Exception:
    pass
plan = a.life.service.plan_backup('full', a.life.media_id, entity_ids=['alpha', 'beta'])
name, _ = a.export('full', entity_ids=['alpha', 'beta'])
unit = 128 << 10; tot = 0; n = 0
for base, dirs, files in os.walk(os.path.join(a.media, name)):
    tot += unit * max(1, -(-(len(dirs) + len(files)) * 256 // unit))
    for f in files:
        n += 1; sz = os.path.getsize(os.path.join(base, f)); tot += -(-sz // unit) * unit if sz else 0
print('F04 files=%d planned required=%d simulated 128KiB allocation=%d ratio=%.1fx' % (n, plan['required_bytes'], tot, tot / plan['required_bytes']))
a.cleanup()

# F05
a = rig(); a.t.add_candidate(5, song='alpha')
name, _ = a.export('full', entity_ids=['alpha'])
d, _ = a.dest_with_timing()
with mock.patch.object(T, 'MAX_TIMING_SONGS_PER_STORE', 1):
    plan = a.plan(d, name)
    ex = None
    if plan['executable']:
        d.service.start_restore(plan['plan'], d.media_id, name)
        tx = d.service.status()['transaction']; ex = (tx['state'], (tx.get('error') or {}).get('code'), (tx.get('error') or {}).get('detail'))
print('F05 plan executable=%s | execution=%s' % (plan['executable'], ex))
a.cleanup()
