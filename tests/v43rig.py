"""Shared helpers of the V4T T0 evidence: the golden V4.3 fixtures, the frozen V4.3 reader driver (a separate, isolated
interpreter) and the synthetic 'future writer' constructions (format 2 catalogs, archives) that exist ONLY inside tests.
Nothing here writes production code paths; format 2 is modelled as a file a newer release would leave, never produced
by `cue/`."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
GOLDEN = os.path.join(HERE, 'fixtures', 'v43', 'golden')
FROZEN_DIR = os.path.join(HERE, 'frozen', 'v43')
DRIVER = os.path.join(HERE, 'frozen', 'v43_driver.py')
GENERATOR = os.path.join(HERE, 'fixtures', 'v43', 'generate.py')
SOURCE_COMMIT = 'c028bb32a266a9acd106d085729df0d85345ea83'


def generated() -> dict:
    with open(os.path.join(GOLDEN, 'GENERATED.json')) as f:
        return json.load(f)


def sha_file(path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        h.update(f.read())
    return h.hexdigest()


def tree_hashes(root, prefix='') -> dict:
    out = {}
    for d, _, fs in os.walk(root):
        for n in fs:
            p = os.path.join(d, n)
            out[os.path.join(prefix, os.path.relpath(p, root))] = sha_file(p)
    return dict(sorted(out.items()))


class Work:
    """A scratch directory holding writable copies of the golden store and archives (git keeps no empty directory, so the
    store's empty `pending` and `staging` are recreated exactly as the store itself would)."""

    def __init__(self):
        self.tmp = tempfile.mkdtemp(prefix='cue-v43-')
        self.store = os.path.join(self.tmp, 'library')
        self.archives = os.path.join(self.tmp, 'archives')
        shutil.copytree(os.path.join(GOLDEN, 'store'), self.store)
        shutil.copytree(os.path.join(GOLDEN, 'archives'), self.archives)
        for d in ('pending', 'staging'):
            os.makedirs(os.path.join(self.store, d), exist_ok=True)

    def archive(self, key) -> str:
        return generated()['archives'][key]

    def cleanup(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


def frozen(req: dict) -> dict:
    """Ask the frozen V4.3 reader (its own interpreter, `-I`, only the frozen modules) one question."""
    r = subprocess.run([sys.executable, '-I', DRIVER, json.dumps(req)], capture_output=True, text=True, timeout=120,
                       cwd=tempfile.gettempdir())
    if r.returncode != 0:
        raise RuntimeError(f'frozen driver failed: {r.stderr[-800:]}')
    out = json.loads(r.stdout)
    if out['frozen_cue'] != os.path.join(FROZEN_DIR, 'cue'):
        raise RuntimeError('the frozen reader did not use the frozen modules: ' + out['frozen_cue'])
    return out


def canonical(doc) -> bytes:
    return json.dumps(doc, sort_keys=True, separators=(',', ':')).encode()


# -- the synthetic "future writer" (tests only) ---------------------------------------------------------------------------
def make_format2_catalog(store_root, timing=None) -> None:
    """Rewrite catalog.json exactly as the accepted ADR 0043 transition would: the same document, `format` 2 and a `timing`
    key. Everything else in the store is left byte for byte as it was."""
    p = os.path.join(store_root, 'catalog.json')
    with open(p, 'rb') as f:
        doc = json.loads(f.read())
    doc['format'] = 2
    doc['generation'] += 1
    doc['timing'] = timing if timing is not None else {'songs': {}}
    with open(p, 'wb') as f:
        f.write(canonical(doc))


def make_format2_archive(archive_dir, *, marker_format=2, manifest_format=2) -> None:
    """Turn a copied V4.3 archive into what a newer writer would produce: a `timing` block, format 2 in the manifest and the
    completion marker (whose digest binds the new manifest). Chunks are untouched."""
    mp = os.path.join(archive_dir, 'manifest.json')
    with open(mp, 'rb') as f:
        m = json.loads(f.read())
    m['format'] = manifest_format
    m['timing'] = {'profiles': [], 'candidates': [], 'observations': [], 'working': {}, 'pins': []}
    data = canonical(m)
    with open(mp, 'wb') as f:
        f.write(data)
    with open(os.path.join(archive_dir, 'COMPLETE'), 'wb') as f:
        f.write(canonical({'format': marker_format, 'manifest_sha256': hashlib.sha256(data).hexdigest(),
                           'manifest_bytes': len(data)}))
