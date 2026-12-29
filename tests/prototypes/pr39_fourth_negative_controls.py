"""PR 39 fourth remediation negative controls (F13). Run with the repository root as the argument, against c18864e (the reviewed behaviour) and
against the corrected tree. Real store, backup service, archive writer, reader and restore path on a temporary directory standing in for a medium."""
import sys
root = sys.argv[1]
sys.path.insert(0, root)
from dataclasses import replace  # noqa: E402

from cue import normalization as N  # noqa: E402
from cue.domain.model import SongRevision  # noqa: E402
from tests.backuprig import Lifecycle  # noqa: E402
from tests.test_backup_published_build import decisions  # noqa: E402

src = Lifecycle()
src.seed(2, setlist=True)
store = src.r.store
pol = N.NormalizationPolicy(True, -18.0, -2.0)
bid = store.publish_build('show', policy=pol, decisions=decisions(store, pol))
orig = store.published_build(bid)


def edit(lib, new):
    out = []
    for s in lib.songs:
        if s.song_id == 's1':
            cues = tuple(replace(c, layers=tuple(replace(l, bus='B') for l in c.layers)) for c in s.revisions[0].cues)
            s = replace(s, revisions=s.revisions + (SongRevision('r9', cues),))
        out.append(s)
    return replace(lib, songs=tuple(out))


store.commit_library(edit=edit, expected_generation=store.catalog.generation)     # a LATER retained revision routed to bus B; no build publishes it
print('original build requires:', tuple(orig.required))
try:
    plan, tx = src.backup('full', setlist_id='show', build_id=bid)
    res = tx['result']
    if not res.get('ok'):
        print('F13 Full export: refused', res.get('code'))
    else:
        import json
        m = json.load(open(f"{src.media_dir}/{res['archive']}/manifest.json"))
        dest = Lifecycle(media_dir=src.media_dir)
        p = dest.service.plan_restore(dest.media_id, res['archive'])
        dest.service.start_restore(p['plan'], dest.media_id, res['archive'])
        (b,) = dest.r.store.snapshot().builds
        got = dest.r.store.published_build(b.build_id)
        print('F13 Full export: archive format', m['format'], '| restored build requires:', tuple(got.required))
except Exception as e:                                                          # the corrected tree refuses at planning
    print('F13 Full export: refused', getattr(e, 'code', type(e).__name__))
