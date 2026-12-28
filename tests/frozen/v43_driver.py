"""Older-reader reference driver (V4T T0). Runs ONLY the frozen V4.3 modules under `tests/frozen/v43` (byte-exact copies of
the merged V4.3 implementation, see `tests/frozen/v43/MANIFEST.json`), in its own interpreter:

    python3 -I tests/frozen/v43_driver.py '<json request>'

`-I` ignores PYTHONPATH, the working directory and the user site, and the frozen tree is the only `cue` this process can
import; the process refuses to continue if `cue` resolves anywhere else, and reports the module path it used. The driver
is test infrastructure and contains no reader logic: every answer comes from the real V4.3 `Store`, archive reader and
backup service. Operations (request key `op`): probe_store, mutate_store, probe_archive, restore. A request names
directories the caller has copied to a temporary location first: this driver may write to them (a mutation attempt is
exactly what the tests observe), so the golden fixtures themselves are never passed to it."""
import dataclasses
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
FROZEN = os.path.join(HERE, 'v43')
sys.path.insert(0, FROZEN)

import cue  # noqa: E402

assert os.path.dirname(os.path.abspath(cue.__file__)) == os.path.join(FROZEN, 'cue'), 'the frozen reader is not in use'

from cue.archive import reader as AR  # noqa: E402
from cue.archive import schema as ASCH  # noqa: E402
from cue.backup.service import BackupService, ServiceError  # noqa: E402
from cue.media import model as MM  # noqa: E402
from cue.media.prepare import MediaManager  # noqa: E402
from cue.media.system import FakeMediaSystem  # noqa: E402
from cue.storage import policy as P  # noqa: E402
from cue.store.errors import StoreError  # noqa: E402
from cue.store.shared import SharedStorage  # noqa: E402
from cue.store.store import Store  # noqa: E402


def _open(root, create=False):
    shared = SharedStorage(os.path.dirname(root), P.Policy.build(0), None)
    return Store.open(root, shared, create=create), shared


def _view(st):
    snap = st.snapshot()
    lib = snap.library
    sel = st.selection
    return {'state': snap.state, 'problems': sorted({p.code for p in st._problems}),
            'generation': st.catalog.generation if st.catalog else None,
            'songs': [s.song_id for s in lib.songs] if lib else None,
            'assets': len(lib.assets) if lib else None, 'objects': len(snap.objects) if lib else None,
            'builds': sorted(b.build_id for b in snap.builds) if lib else None,
            'active': sel.active if sel else None, 'previous': sel.previous if sel else None,
            'intents': len(st._intents)}


def probe_store(req):
    try:
        st, _ = _open(req['root'])
    except StoreError as e:
        return {'ok': False, 'code': e.code}
    out = {'ok': True, **_view(st)}
    try:
        out['verify'] = sorted({p.code for p in st.verify()}) if st.state != 'unavailable' else None
    finally:
        st.close()
    return out


def mutate_store(req):
    """Try the most ordinary library edit (rename the first song) and report the outcome."""
    try:
        st, _ = _open(req['root'])
    except StoreError as e:
        return {'ok': False, 'stage': 'open', 'code': e.code}
    try:
        before = _view(st)
        if st.state == 'unavailable':
            sid = None
        else:
            sid = before['songs'][0]
        try:
            cat = st.commit_library(edit=lambda lib, new: lib.rename_song(sid, 'Renamed by the older reader'))
            return {'ok': True, 'mutated': True, 'generation_before': before['generation'], 'generation': cat.generation,
                    'state_before': before['state']}
        except StoreError as e:
            return {'ok': True, 'mutated': False, 'code': e.code, 'state_before': before['state']}
    finally:
        st.close()


def probe_archive(req):
    try:
        v = AR.open_archive(req['dir'], req['name'], full=True)
    except ASCH.ArchiveError as e:
        return {'ok': False, 'code': e.code}
    try:
        m = v.manifest
        return {'ok': True, 'format': v.format, 'profile': m.profile, 'scope': m.scope,
                'songs': [s.song_id for s in m.songs], 'assets': len(m.assets), 'required': list(m.required),
                'reserved': dict(m.reserved), 'manifest_sha256': v.manifest_sha256}
    finally:
        v.close()


def identities(req):
    """The reconstruction identity and the per-song structural fingerprints of an archive, by the V4.3 functions."""
    from cue.domain import fingerprint as FP
    v = AR.open_archive(req['dir'], req['name'], full=False)
    try:
        m = v.manifest
        ident = FP.export_identity(m.profile, m.export_id, m.scope, m.setlist_id, m.songs, m.library, m.build, m.gains,
                                   m.required, m.reserved)
        fps = {s.song_id: list(FP.song_fingerprints(m.library, s.song_id)) for s in m.songs}
        return {'ok': True, 'identity': ident, 'fingerprints': fps, 'manifest_sha256': v.manifest_sha256}
    finally:
        v.close()


def restore(req):
    """Restore one archive into a fresh, empty store through the real V4.3 backup service (never activates or plays)."""
    work = tempfile.mkdtemp(prefix='cue-frozen-')
    root = os.path.join(work, 'library')
    st, shared = _open(root, create=True)
    try:
        system = FakeMediaSystem()
        system.add(MM.RawDevice('sdb', 'usb:0781:5567:B1', 16 << 30, 'usb', True,
                                (MM.RawPartition('sdb1', 8 << 30, 'exfat', MM.BACKUP_LABEL, ('/media/backup',)),),
                                diskseq='2001', devt='8:16', mount_root=req['dir'],
                                marker_bytes=MM.encode_marker(MM.new_media_uuid(), '2026-12-27'),
                                root_names=(MM.MARKER_NAME,), has_archives=True))
        mgr = MediaManager(system, None, import_identities=lambda: set())
        svc = BackupService(st, shared, mgr, idle=lambda: True, clock=lambda: ('2026-12-27T10:00:00Z', 'reliable'),
                            chunk_size=1000, synchronous=True)
        mid = mgr.scan()[0].media_id
        try:
            plan = svc.plan_restore(mid, req['name'])
        except ServiceError as e:
            return {'ok': False, 'stage': 'plan', 'code': e.code}
        res = {'ok': True, 'executable': plan['executable'], 'activates': plan['activates'], 'starts_audio': plan['starts_audio'],
               'unsupported_required': list(plan['playback']['unsupported_required']), 'format': plan['format']}
        if plan['executable']:
            try:
                svc.start_restore(plan['plan'], mid, req['name'])
                tx = svc.status()['transaction']
                res['restored'] = bool(tx['result']['ok'])
            except ServiceError as e:
                res['restored'], res['code'] = False, e.code
        after = _view(st)
        res['after'] = {k: after[k] for k in ('state', 'songs', 'builds', 'active', 'previous', 'problems')}
        snap = st.snapshot()
        res['build_readiness'] = {b: (snap.playback[b][0], list(snap.playback[b][1:2])) for b in sorted(snap.playback)} \
            if getattr(snap, 'playback', None) else {}
        return res
    finally:
        st.close()


OPS = {'probe_store': probe_store, 'mutate_store': mutate_store, 'probe_archive': probe_archive, 'restore': restore,
       'identities': identities}

if __name__ == '__main__':
    req = json.loads(sys.argv[1])
    out = OPS[req['op']](req)
    out['frozen_cue'] = os.path.dirname(os.path.abspath(cue.__file__))
    out['foreign_modules'] = sorted(n for n, m in sys.modules.items() if n.startswith('cue') and getattr(m, '__file__', None)
                                    and not os.path.abspath(m.__file__).startswith(FROZEN + os.sep))
    print(json.dumps(out, sort_keys=True, default=str))
