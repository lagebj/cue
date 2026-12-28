"""Golden V4.3 fixture generator (V4T T0). RUN ONLY AGAINST THE FROZEN V4.3 READER/WRITER:

    python3 -I tests/fixtures/v43/generate.py --out <empty directory>

It puts `tests/frozen/v43` (byte-exact copies of the merged V4.3 modules, source commit in its MANIFEST.json) first on the
module path and refuses to run if `cue` resolves anywhere else, so a later reader can never regenerate the golden
fixtures by accident. Deterministic: identities (UUIDv4) come from a counter, the clock is fixed, content is synthetic
and generated from seeds. Synthetic only: no real audio, no private recordings, no appliance identifier or credential."""
import argparse
import dataclasses
import hashlib
import json
import os
import sys
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
FROZEN = os.path.normpath(os.path.join(HERE, '..', '..', 'frozen', 'v43'))
sys.path.insert(0, FROZEN)

import cue  # noqa: E402

assert os.path.dirname(os.path.abspath(cue.__file__)) == os.path.join(FROZEN, 'cue'), 'the frozen reader is not in use'

_n = [0]


def _uuid4():
    _n[0] += 1
    return uuid.UUID(bytes=hashlib.sha256(b'cue-v43-golden-%d' % _n[0]).digest()[:16], version=4)


uuid.uuid4 = _uuid4          # deterministic identities, for byte-reproducible fixtures
import secrets  # noqa: E402

_t = [0]


def _token_hex(n=32):
    _t[0] += 1
    return hashlib.sha256(b'cue-v43-golden-name-%d' % _t[0]).hexdigest()[:2 * n]


secrets.token_hex = _token_hex      # the archive name suffix is random in production; fixed here

from cue import loudness as LD  # noqa: E402
from cue import normalization as N  # noqa: E402
from cue.backup import service as BS  # noqa: E402
from cue.backup.service import BackupService  # noqa: E402
from cue.domain.model import Cue, Extent, Layer, Setlist, Song, SongRevision, Termination  # noqa: E402
from cue.media import model as MM  # noqa: E402
from cue.media.prepare import MediaManager  # noqa: E402
from cue.media.system import FakeMediaSystem  # noqa: E402
from cue.storage import policy as P  # noqa: E402
from cue.store.shared import SharedStorage  # noqa: E402
from cue.store.store import AssetSource, Store  # noqa: E402

GiB = 1 << 30
CLOCK = ('2026-12-27T10:00:00Z', 'reliable')


def audio(seed, n=2400):
    out, h = b'', hashlib.sha256(b'cue-synthetic-%d' % seed).digest()
    while len(out) < n:
        h = hashlib.sha256(h).digest()
        out += h
    return out[:n]


def write(path, data):
    with open(path, 'wb') as f:
        f.write(data)


def sha(b):
    return hashlib.sha256(b).hexdigest()


def cue_of(song, n, label, layers, term=Termination.LEGACY):
    return Cue(f'{song}-c{n}', label, term, tuple(Layer(f'{song}-c{n}-l{i}', aid, bus, ext)
                                                  for i, (aid, bus, ext) in enumerate(layers, 1)))


def build_store(work):
    """The format 1 store: retained audio, several songs and revisions, a draft, setlists, published builds with pinned
    gains and reserved capability metadata, an active and a previous selection, verified receipts."""
    src = os.path.join(work, 'src')
    os.makedirs(src)
    root = os.path.join(work, 'library')
    shared = SharedStorage(work, P.Policy.build(0), None)
    st = Store.open(root, shared, create=True)
    srcs = []
    for seed in range(1, 6):
        p = os.path.join(src, f'a{seed}.wav')
        write(p, audio(seed, 2000 + 137 * seed))
        srcs.append(AssetSource(p, 2000 + 137 * seed, f'synthetic-{seed}.wav', None))

    def first(lib, new):
        A = [a.asset_id for a in new]
        songs = (
            Song('alpha', 'Alpha', (SongRevision('r1', (cue_of('alpha', 1, 'Intro', [(A[0], 'A', Extent.FINITE)]),
                                                         cue_of('alpha', 2, 'Verse', [(A[2], 'A', Extent.FINITE)]))),)),
            Song('beta', 'Beta', (SongRevision('r1', (cue_of('beta', 1, 'Song', [(A[3], 'A', Extent.FINITE)]),)),)),
            Song('gamma', 'Gamma', (SongRevision('r1', (cue_of('gamma', 1, 'Song', [(A[1], 'A', Extent.FINITE)]),)),)),
        )
        lib = dataclasses.replace(lib, songs=lib.songs + songs)
        return lib.with_setlist(Setlist('show', 'Show', ('alpha', 'beta', 'gamma'))).with_setlist(
            Setlist('encore', 'Encore', ('gamma', 'alpha')))
    try:
        st.commit_library(sources=srcs[:4], edit=first, category='created')
    except Exception as e:
        print(getattr(e, 'detail', None)); raise

    def revise(lib, new):                                       # a second approved revision of alpha
        lib = lib.begin_revision('alpha')
        c = cue_of('alpha', 1, 'Intro (v2)', [(new[0].asset_id, 'A', Extent.FINITE)])
        return lib.edit_draft('alpha', (c,)).publish_draft('alpha', 'r2')
    st.commit_library(sources=[srcs[4]], edit=revise)

    def draft(lib, new):                                        # unapproved musical material: a draft, never published
        aid = lib.assets[0].asset_id
        return lib.create_draft('idea', 'Idea', (cue_of('idea', 1, 'Take 1', [(aid, 'A', Extent.FINITE)]),))
    st.commit_library(edit=draft)
    b1 = st.publish_build('show')                               # unity pinned (normalisation disabled)
    pol = N.NormalizationPolicy(True, -18.0, -2.0)
    dec = {}
    for k, a in enumerate(st.snapshot().library.assets):
        data = audio(k + 1 if k < 4 else 5, 2000 + 137 * (k + 1 if k < 4 else 5))
        dec[a.asset_id] = N.decide(a.label, LD.Measurement(LD.Kind.VALID, sha(data), -12.0 - 2 * k, -1.0 - k, 1.0,
                                                         tool='ffmpeg 7.1.6'), pol)
    b2 = st.publish_build('show', policy=pol, decisions=dec)    # approved gains pinned with their provenance
    st.activate(b1, idle=True)
    st.activate(b2, idle=True)                                  # active b2, previous b1
    return work, root, shared, st, {'build_unity': b1, 'build_gains': b2, 'build_reserved': None}


def service_for(work, shared, st, media_dir):
    system = FakeMediaSystem()
    dev = MM.RawDevice('sdb', 'usb:0781:5567:B1', 16 * GiB, 'usb', True,
                       (MM.RawPartition('sdb1', 8 * GiB, 'exfat', MM.BACKUP_LABEL, ('/media/backup',)),), diskseq='2001',
                       devt='8:16', mount_root=media_dir, marker_bytes=MM.encode_marker(MM.new_media_uuid(), '2026-12-27'),
                       root_names=(MM.MARKER_NAME,), has_archives=False)
    system.add(dev)
    mgr = MediaManager(system, None, import_identities=lambda: set())
    svc = BackupService(st, shared, mgr, idle=lambda: True, clock=lambda: CLOCK, chunk_size=1000, synchronous=True)
    return svc, mgr.scan()[0].media_id


def run(out):
    os.makedirs(out)
    work = os.path.join(out, '.work')
    os.makedirs(work)
    work, root, shared, st, ids = build_store(work)
    media = os.path.join(work, 'medium')
    os.makedirs(media)
    svc, mid = service_for(work, shared, st, media)
    made = {}

    def backup(key, profile, **sel):
        plan = svc.plan_backup(profile, mid, **sel)
        svc.start_backup(plan['plan'], profile, mid, **sel)
        tx = svc.status()['transaction']
        assert tx['result']['ok'], tx
        made[key] = tx['result']['archive']
    backup('performance', 'performance', setlist_id='show', build_id=ids['build_gains'])      # no timing requirement
    backup('full', 'full', setlist_id='show')                                                   # every revision and the draft
    # Reserved capability metadata (the V4.3 fixture mechanism): from here on every export of these songs carries the
    # unsupported requirement `future_capability`, which is why the two archives above are made first.
    pb = st.published_build(ids['build_gains'])
    ids['build_reserved'] = st.restore_build('show', [(e.song_id, e.revision.revision_id) for e in pb.build.entries],
                                             {a: {k: getattr(g, k) for k in BS._GAIN_FIELDS} for a, g in pb.gains.items()},
                                             dataclasses.asdict(pb.policy), required=('future_capability', 'legacy_cue'),
                                             reserved={'adaptive_timing': {'profile_ref': 'fixture'}})
    backup('performance_reserved', 'performance', setlist_id='show', build_id=ids['build_reserved'])
    st.close()
    shutil_move(root, os.path.join(out, 'store'))
    arch = os.path.join(out, 'archives')
    os.makedirs(arch)
    for key, name in made.items():
        shutil_move(os.path.join(media, name), os.path.join(arch, name))
    # an empty `lock`, `staging`, `pending` stay as the store left them; git keeps only files, the store recreates directories
    ex = describe(out, ids, made)
    shutil_rmtree(work)
    with open(os.path.join(out, 'GENERATED.json'), 'w') as f:
        json.dump({'builds': ids, 'archives': made, 'tree': ex}, f, indent=1, sort_keys=True)
        f.write('\n')


def describe(out, ids, made):
    tree = {}
    for top in ('store', 'archives'):
        for d, _, fs in os.walk(os.path.join(out, top)):
            for n in fs:
                p = os.path.join(d, n)
                with open(p, 'rb') as f:
                    tree[os.path.relpath(p, out)] = sha(f.read())
    return dict(sorted(tree.items()))


def shutil_move(a, b):
    import shutil
    shutil.move(a, b)


def shutil_rmtree(p):
    import shutil
    shutil.rmtree(p, ignore_errors=True)


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True)
    run(ap.parse_args().out)
