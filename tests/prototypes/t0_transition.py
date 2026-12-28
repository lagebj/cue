"""V4T T0 prototype: the explicit one-way store format transition of ADR 0043 section 4.1 and the first synthetic timing
transaction. INVESTIGATION CODE, NOT RUNTIME CODE: nothing under `cue/` is modified and nothing here is a production
`enable_timing`. It exists so that the accepted protocol can be exercised, with genuine child-process death and injected
EIO/ENOSPC, against the REAL durable-store plumbing and the FROZEN V4.3 reader before T1 to T6 are authorised.

What is real: the format 1 store (golden fixture), `cue.store.store.Store` (opening, recovery of format 1 states, the writer
lock, staging, the format 1 `commit` intent writer, the atomic catalog replace `_commit_point` with its CommitUnconfirmed
outcome contract, post-commit clearing) and `cue.store.fsio` primitives. What is a MODEL (a statement of what T2 must
build, not evidence that it exists): reading and recovering a FORMAT 2 catalog (the production reader refuses format 2 by
design), the format 2 timing intents, and the format 2 object/catalog commit of the first timing transaction.

Protocol (ADR 0043 section 4.1):  admission (idle, format 1, nothing unresolved) -> ordinary format 1 `commit` intent ->
semantically identical format 2 catalog with an empty `timing` section -> the existing atomic catalog rename ->
confirmed durability -> only then may a format 2 timing intent exist. Run `python3 -m tests.prototypes.t0_transition`
for the state table quoted in docs/INVESTIGATIONS-V4T-T0.md."""
import errno
import fcntl
import hashlib
import json
import os
import shutil
import sys
import tempfile

from cue.storage import policy as P
from cue.store import fsio
from cue.store import layout as L
from cue.store import schema as S
from cue.store.errors import StoreError
from cue.store.shared import SharedStorage
from cue.store.store import Store, _Uncertain

TIMING_NOT_ENABLED = 'TIMING_NOT_ENABLED'
TIMING_UNRECONCILED = 'STORE_UNRECONCILED'


def raw_catalog(root) -> dict:
    with open(os.path.join(root, L.CATALOG), 'rb') as f:
        return json.loads(f.read())


def pending(root) -> list:
    """[(file name, parsed intent document)] without any interpretation beyond JSON."""
    out = []
    d = os.path.join(root, L.PENDING)
    for n in sorted(os.listdir(d)) if os.path.isdir(d) else ():
        with open(os.path.join(d, n), 'rb') as f:
            out.append((n, json.loads(f.read())))
    return out


def observe(root) -> dict:
    """What a person with a shell could establish about a store directory, without interpreting it."""
    cat = raw_catalog(root)
    intents = [(doc['format'], doc['op'], doc['base_generation']) for _, doc in pending(root)]
    staging = os.listdir(os.path.join(root, L.STAGING)) if os.path.isdir(os.path.join(root, L.STAGING)) else []
    return {'catalog_format': cat['format'], 'generation': cat['generation'], 'intents': intents,
            'staging': len(staging), 'timing_songs': sorted((cat.get('timing') or {}).get('songs', {})),
            'format2_intent': any(i[0] > 1 for i in intents)}


def shared_for(root) -> SharedStorage:
    return SharedStorage(os.path.dirname(os.path.abspath(root)), P.Policy.build(0), None)


# -- 1. the transition (real machine, driven from outside) ------------------------------------------------------------------
def enable_timing(root, fault=fsio.no_fault) -> dict:
    """The accepted protocol. Returns {'outcome': committed|refused|failed|uncertain, ...}; process death passes through."""
    if raw_catalog(root)['format'] != 1:             # T2: production opens format 2, so the prototype states the one-way rule itself
        return {'outcome': 'refused', 'code': 'ALREADY_ENABLED'}
    try:
        st = Store.open(root, shared_for(root), fault=fault)
    except StoreError as e:
        return {'outcome': 'refused', 'code': e.code}
    try:
        with st._mutex, st.shared.writers:
            if st.state != 'ready' or st.catalog is None or st.selection is None:
                return {'outcome': 'refused', 'code': 'STORE_NOT_READY'}
            if st._intents or st._uncertain or st._problems:
                return {'outcome': 'refused', 'code': 'TRANSITION_UNRESOLVED'}      # existing reconcile() contract
            base = st.catalog.generation
            try:
                txn, sdir = st._begin()
            except Exception as e:                       # staging could not be created: nothing exists but an empty directory
                for d in os.listdir(os.path.join(root, L.STAGING)):
                    shutil.rmtree(os.path.join(root, L.STAGING, d), ignore_errors=True)
                return {'outcome': 'failed', 'code': errno.errorcode.get(getattr(e, 'errno', 0), type(e).__name__)}
            try:
                st._write_intent(S.Intent(txn, 'commit', base, st.selection.seq, ()), sdir, 'intent')   # FORMAT 1 intent
                doc = raw_catalog(root)
                doc['format'], doc['generation'], doc['timing'] = 2, base + 1, {'songs': {}}
                fault('catalog.before')
                st._commit_point(os.path.join(root, L.CATALOG), fsio.dumps(doc), sdir, 'catalog')
            except _Uncertain as u:
                return {'outcome': 'uncertain', 'boundary': u.cu.label, 'txn': txn}   # intent kept: it is the evidence
            except Exception as e:                       # PRE-commit failure: nothing was committed
                st._failed_residue(txn, sdir, [])
                return {'outcome': 'failed', 'code': errno.errorcode.get(getattr(e, 'errno', 0), type(e).__name__)}
            st._after_commit(txn, sdir)                  # clears the intent and the staging, total
            return {'outcome': 'committed', 'generation': base + 1}
    finally:
        st.close()


# -- 2. opening and recovery (format 1: the REAL machine; format 2: a MODEL of what T2 must provide) -------------------------
def open_and_recover(root, sync=fsio.fsync_dir) -> dict:
    """Bring a store directory to a committed, understood state the way the accepted design requires. `sync` is the
    directory synchronisation (injectable to model a failing disk). Returns the observed state plus
    {'uncertain': bool, 'boundary': bool, 'recovered': 'real'|'model'}."""
    fmt = raw_catalog(root)['format']
    if fmt == 1:                                         # a format 1 catalog: the production machine, unchanged
        st = Store.open(root, shared_for(root))
        try:
            return {**observe(root), 'uncertain': bool(st._uncertain), 'boundary': False, 'recovered': 'real',
                    'state': st.state}
        finally:
            st.close()
    return {**_recover_format2(root, sync), 'recovered': 'model'}


def _recover_format2(root, sync) -> dict:
    cat = raw_catalog(root)
    referenced = set(cat['objects'])
    uncertain = False
    committed = [(n, d) for n, d in pending(root) if cat['generation'] > d['base_generation']]
    abandoned = [(n, d) for n, d in pending(root) if cat['generation'] <= d['base_generation']]
    if committed:                                        # visible: it may not be durable. Sync BEFORE clearing any evidence
        try:
            for d in ('', L.OBJECTS, L.BUILDS, L.PENDING, L.STAGING, L.RECEIPTS):
                sync(os.path.join(root, d) if d else root)
        except OSError:
            uncertain = True
    for n, d in abandoned:                               # a commit that did not happen: dispose of exactly what it owned
        for dg in d['digests']:
            p = os.path.join(root, L.OBJECTS, dg)
            if dg not in referenced and os.path.exists(p):
                os.chmod(p, 0o600)
                os.unlink(p)
    if not uncertain:
        owned = {n[:-5] for n, _ in committed + abandoned}
        for s in os.listdir(os.path.join(root, L.STAGING)):        # staging nothing explains is disposable residue
            if s not in owned:
                shutil.rmtree(os.path.join(root, L.STAGING, s), ignore_errors=True)
        for n, d in committed + abandoned:
            os.unlink(os.path.join(root, L.PENDING, n))
            shutil.rmtree(os.path.join(root, L.STAGING, n[:-5]), ignore_errors=True)
        fsio.fsync_dir(os.path.join(root, L.PENDING))
    return {**observe(root), 'uncertain': uncertain, 'boundary': not uncertain}


def reconcile(root) -> dict:
    return open_and_recover(root)


# -- 3. the first timing transaction (model: format 2 intents and documents exist only after the durable boundary) ------------
def timing_transaction(root, doc_bytes: bytes, song_id='alpha', fault=fsio.no_fault) -> dict:
    """One synthetic observation: a content-addressed timing document in `objects/` (category `timing`), a format 2 intent
    and a format 2 catalog commit. Refuses unless the format boundary is established and nothing is unresolved."""
    state = observe(root)
    if state['catalog_format'] != 2:
        return {'outcome': 'refused', 'code': TIMING_NOT_ENABLED}
    if state['intents']:
        return {'outcome': 'refused', 'code': TIMING_UNRECONCILED}
    fd = os.open(os.path.join(root, L.LOCK), os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        cat = raw_catalog(root)
        digest = hashlib.sha256(doc_bytes).hexdigest()
        txn = L.new_id()
        sdir = os.path.join(root, L.STAGING, txn)
        os.mkdir(sdir, 0o700)
        fault('staging.created')
        intent = {'format': 2, 'kind': 'intent', 'store_id': cat['store_id'], 'txn': txn, 'op': 'observe',
                  'base_generation': cat['generation'], 'base_seq': 0, 'digests': [digest], 'build_id': None}
        obj = os.path.join(root, L.OBJECTS, digest)
        existed = os.path.exists(obj)
        try:
            fsio.replace_noncommit(os.path.join(root, L.PENDING, txn + '.json'), fsio.dumps(intent), sdir, fault, 'intent')
            if not existed:
                fsio.create_noreplace(obj, doc_bytes, sdir, fault, 'object', 0o444)
            new = json.loads(json.dumps(cat))
            new['generation'] = cat['generation'] + 1
            new['objects'][digest] = {'size': len(doc_bytes), 'category': 'timing'}
            new['timing']['songs'].setdefault(song_id, {'observations': [], 'candidates': [], 'revisions': [], 'working': {}})
            new['timing']['songs'][song_id]['observations'].append(
                {'digest': digest, 'run_id': str(hashlib.sha256(txn.encode()).hexdigest()[:8]), 'seq': new['generation']})
            fault('catalog.before')
            try:
                fsio.atomic_replace(os.path.join(root, L.CATALOG), fsio.dumps(new), sdir, fault, 'catalog')
            except fsio.CommitUnconfirmed as cu:
                if not cu.durable:
                    return {'outcome': 'uncertain', 'boundary': cu.label, 'txn': txn}
        except Exception as e:
            if observe(root)['generation'] == cat['generation']:      # not committed: dispose of what this transaction owned
                _dispose(root, txn, [] if existed else [obj])
            return {'outcome': 'failed', 'code': errno.errorcode.get(getattr(e, 'errno', 0), type(e).__name__)}
        _dispose(root, txn, [])
        return {'outcome': 'committed', 'generation': cat['generation'] + 1, 'digest': digest}
    finally:
        os.close(fd)


def _dispose(root, txn, objects) -> None:
    for p in objects:
        if os.path.exists(p):
            os.chmod(p, 0o600)
            os.unlink(p)
    p = os.path.join(root, L.PENDING, txn + '.json')
    if os.path.exists(p):
        os.unlink(p)
    shutil.rmtree(os.path.join(root, L.STAGING, txn), ignore_errors=True)


def reset_timing(root) -> dict:
    """Remove every synthetic timing record (the working data). The one-way rule: the catalog STAYS format 2."""
    cat = raw_catalog(root)
    keep = {d: o for d, o in cat['objects'].items() if o['category'] != 'timing'}
    for d in set(cat['objects']) - set(keep):
        p = os.path.join(root, L.OBJECTS, d)
        if os.path.exists(p):
            os.chmod(p, 0o600)
            os.unlink(p)
    cat['objects'], cat['timing'], cat['generation'] = keep, {'songs': {}}, cat['generation'] + 1
    fsio.atomic_replace(os.path.join(root, L.CATALOG), fsio.dumps(cat), os.path.join(root, L.STAGING), fsio.no_fault, 'catalog')
    return observe(root)


# -- 4. synthetic state builders -----------------------------------------------------------------------------------------------
def synthetic_timing_document(seed: int = 1, size: int = 600) -> bytes:
    """A canonical integer-only observation-shaped document (storage shape only; no musical meaning)."""
    body = {'schema': 1, 'kind': 'timing-observation', 'run': {'duration_ms': 60000 + seed, 'ended': {'clock': 'unavailable',
            'date': None}}, 'source': {'class': 'reference_only'}, 'estimator': {'name': 'synthetic', 'version': '0'},
            'passages': [{'key': 'p0', 'opening': {'tempo_mbpm': None, 'pulse_confidence_ppt': 0},
                          'tempo': {'min_mbpm': 100000, 'median_mbpm': 100000 + seed, 'max_mbpm': 101000},
                          'confidence_ppt': 500, 'pad': 'x' * max(0, size - 420)}]}
    return json.dumps(body, sort_keys=True, separators=(',', ':')).encode()


def format1_intent_beside_format2_catalog(root) -> None:
    """The F01 NEGATIVE CONTROL arrangement: the ORIGINAL proposal's failure state (a format 1 catalog with a format 2 intent),
    built only inside an isolated copy. The accepted protocol never produces it."""
    cat = raw_catalog(root)
    txn = L.new_id()
    intent = {'format': 2, 'kind': 'intent', 'store_id': cat['store_id'], 'txn': txn, 'op': 'observe',
              'base_generation': cat['generation'], 'base_seq': 0, 'digests': ['0' * 64], 'build_id': None}
    with open(os.path.join(root, L.PENDING, txn + '.json'), 'wb') as f:
        f.write(fsio.dumps(intent))


# -- 5. the state table (reproducible report) ------------------------------------------------------------------------------------
def announcements(fn) -> list:
    names = []
    fn(lambda n: names.append(n))
    return names


def _hook_die(k):
    seen = [0]

    def hook(name):
        if seen[0] == k:
            os._exit(9)
        seen[0] += 1
    return hook


def main(argv=None) -> int:
    """Print the state table of the transition: for a crash at every announced boundary, what is visible, what the frozen V4.3
    reader does and what recovery ends in."""
    from tests import v43rig as V
    from tests.storerig import run_child
    w = V.Work()
    try:
        names = announcements(lambda f: enable_timing(_copy(w.store, w.tmp, 'rec'), f))
        print(f'format transition: {len(names)} announced boundaries\n')
        print('| killed before announcement | visible catalog | intents | frozen V4.3 reader | recovery ends |')
        print('|---|---|---|---|---|')
        for k in range(len(names)):
            root = _copy(w.store, w.tmp, 'k')
            run_child(lambda: enable_timing(root, _hook_die(k)))
            obs = observe(root)
            probe = V.frozen({'op': 'probe_store', 'root': _copy(root, w.tmp, 'p')})
            mut = V.frozen({'op': 'mutate_store', 'root': _copy(root, w.tmp, 'm')})
            rec = open_and_recover(root)
            seen = 'refuses (UNSUPPORTED), no edit' if obs['catalog_format'] == 2 else \
                f"opens {probe['state']}, edit {'allowed' if mut['mutated'] else 'refused'}"
            print(f"| `{names[k]}` | format {obs['catalog_format']} gen {obs['generation']} | "
                  f"{', '.join(f'f{a} {b}' for a, b, _ in obs['intents']) or '-'} | {seen} | "
                  f"format {rec['catalog_format']} gen {rec['generation']}, {rec['recovered']} recovery |")
        return 0
    finally:
        w.cleanup()


def _copy(src, tmp, name):
    dst = os.path.join(tmp, name + str(len(os.listdir(tmp))))
    shutil.copytree(src, dst)
    return dst


if __name__ == '__main__':
    sys.exit(main())
