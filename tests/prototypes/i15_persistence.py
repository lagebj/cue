"""I15 evidence prototype (V4.1): two ways to publish immutable builds atomically. NOT runtime code.

A. `FileStore`: content-addressed immutable assets, an immutable per-build manifest, and one atomically replaced
   pointer file (the ADR 0006 stage / verify / rename pattern, extended). Reference accounting is DERIVED from the
   manifests; no counter is stored, so a counter cannot drift.
B. `SqliteStore`: the same data model in one SQLite database (stdlib `sqlite3`), publication in one transaction.

Both run only in a caller-supplied temporary directory. Faults are injected deterministically at named boundaries
(`Crash`, a BaseException so no handler can absorb it, standing for "the process died here") and ENOSPC is injected as
a real OSError at a named write. This is software evidence: a simulated crash is NOT power loss on the OptiPlex SSD
(A21/A22 stay NOT RUN). Run `python3 -m tests.prototypes.i15_persistence` to print the measurements quoted in
docs/INVESTIGATIONS-I15.md.
"""
import errno
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import time

FORMAT = 1


class Crash(BaseException):
    pass


class Die:
    """Fault hook for a CHILD process: the process ends at the named boundary (os._exit: no handler, no flush, no
    close), leaving exactly the files and the database journal a killed process leaves."""
    def __init__(self, at):
        self.at = at

    def __call__(self, name):
        if name == self.at:
            os._exit(9)


class Faults:
    def __init__(self, crash_at=None, enospc_at=None):
        self.crash_at, self.enospc_at, self.seen = crash_at, enospc_at, []

    def __call__(self, name):
        self.seen.append(name)
        if name == self.enospc_at:
            raise OSError(errno.ENOSPC, 'No space left on device (injected)')
        if name == self.crash_at:
            raise Crash(name)


def fsync_dir(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# -- A: directory and pointer ---------------------------------------------------------------------------------
class FileStore:
    BOUNDARIES = ('asset_tmp_written', 'asset_renamed', 'manifest_tmp_written', 'manifest_renamed',
                  'pointer_tmp_written', 'pointer_renamed', 'dir_synced')

    def __init__(self, root, fault=None):
        self.root, self.fault = root, fault or (lambda n: None)
        self.fsyncs = 0
        for d in ('objects', 'builds', 'tmp'):
            os.makedirs(os.path.join(root, d), exist_ok=True)

    def _write(self, path, data, tag, sync_dir=True):
        tmp = os.path.join(self.root, 'tmp', f'{tag}-{os.getpid()}-{time.monotonic_ns()}')
        with open(tmp, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            self.fsyncs += 1
        self.fault(f'{tag}_tmp_written')
        os.replace(tmp, path)
        self.fault(f'{tag}_renamed')
        if sync_dir:
            fsync_dir(os.path.dirname(path))
            self.fsyncs += 1

    def put_asset(self, data: bytes, sync_dir=True) -> str:
        d = digest(data)
        path = os.path.join(self.root, 'objects', d)
        if not os.path.exists(path):
            self._write(path, data, 'asset', sync_dir)
        return d

    def publish(self, build_id, assets: dict, gains: dict | None = None, batch=False):
        """assets: label -> bytes. The build is visible only when the pointer names it. `batch`: one directory sync
        for all assets (each file is still fsynced) instead of one per asset."""
        entries = {label: self.put_asset(b, not batch) for label, b in assets.items()}
        if batch:
            fsync_dir(os.path.join(self.root, 'objects'))
            self.fsyncs += 1
        manifest = json.dumps({'format': FORMAT, 'build': build_id, 'assets': entries, 'gains': gains or {},
                               'self': None}, sort_keys=True).encode()
        self._write(os.path.join(self.root, 'builds', build_id + '.json'), manifest, 'manifest')
        old = self.pointer()
        ptr = {'format': FORMAT, 'active': build_id, 'previous': old.get('active') if old else None}
        self._write(os.path.join(self.root, 'pointer.json'), json.dumps(ptr, sort_keys=True).encode(), 'pointer')
        self.fault('dir_synced')

    def pointer(self):
        try:
            with open(os.path.join(self.root, 'pointer.json'), 'rb') as f:
                return json.loads(f.read())
        except FileNotFoundError:
            return None

    def manifest(self, build_id):
        with open(os.path.join(self.root, 'builds', build_id + '.json'), 'rb') as f:
            return json.loads(f.read())

    def recover(self):
        """Idempotent: drop staging files; verify that the pointer's builds and their assets are whole. Returns the
        verified state and a list of problems; never modifies a committed build."""
        shutil.rmtree(os.path.join(self.root, 'tmp'), ignore_errors=True)
        os.makedirs(os.path.join(self.root, 'tmp'))
        p, problems = self.pointer(), []
        for role in ('active', 'previous'):
            b = p.get(role) if p else None
            if not b:
                continue
            try:
                for label, d in self.manifest(b)['assets'].items():
                    with open(os.path.join(self.root, 'objects', d), 'rb') as f:
                        if digest(f.read()) != d:
                            problems.append(f'{role}:{label}:digest')
            except (OSError, ValueError, KeyError) as e:
                problems.append(f'{role}:{type(e).__name__}')
        return p, problems

    def references(self):
        """digest -> number of retained builds that name it, derived from the manifests (no stored counter)."""
        refs = {}
        p = self.pointer() or {}
        for role in ('active', 'previous'):
            if p.get(role):
                for d in self.manifest(p[role])['assets'].values():
                    refs[d] = refs.get(d, 0) + 1
        return refs

    def collect_garbage(self):
        refs = self.references()
        removed = 0
        for d in os.listdir(os.path.join(self.root, 'objects')):
            if d not in refs:
                os.unlink(os.path.join(self.root, 'objects', d))
                removed += 1
        return removed


# -- B: SQLite ------------------------------------------------------------------------------------------------
class SqliteStore:
    SCHEMA = ('CREATE TABLE IF NOT EXISTS asset(digest TEXT PRIMARY KEY, size INTEGER NOT NULL)',
              'CREATE TABLE IF NOT EXISTS build(id TEXT PRIMARY KEY, manifest TEXT NOT NULL)',
              'CREATE TABLE IF NOT EXISTS build_asset(build TEXT, label TEXT, digest TEXT)',
              'CREATE TABLE IF NOT EXISTS pointer(k INTEGER PRIMARY KEY CHECK(k=1), active TEXT, previous TEXT)')

    def __init__(self, root, fault=None, max_pages=None):
        self.root, self.fault = root, fault or (lambda n: None)
        os.makedirs(root, exist_ok=True)
        self.db = sqlite3.connect(os.path.join(root, 'cue.db'), isolation_level=None)
        self.db.execute('PRAGMA journal_mode=DELETE')
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.execute('PRAGMA user_version=%d' % FORMAT)
        for s in self.SCHEMA:
            self.db.execute(s)
        if max_pages:
            self.db.execute(f'PRAGMA max_page_count={max_pages}')
        os.makedirs(os.path.join(root, 'objects'), exist_ok=True)

    def publish(self, build_id, assets: dict, gains: dict | None = None):
        self.db.execute('BEGIN IMMEDIATE')
        try:
            entries = {}
            for label, b in assets.items():
                d = digest(b)
                path = os.path.join(self.root, 'objects', d)
                if not os.path.exists(path):          # asset bytes stay in files: a database holds no audio
                    tmp = path + '.tmp'
                    with open(tmp, 'wb') as f:
                        f.write(b)
                        f.flush()
                        os.fsync(f.fileno())
                    os.replace(tmp, path)
                self.fault('asset_renamed')
                self.db.execute('INSERT OR IGNORE INTO asset VALUES(?,?)', (d, len(b)))
                self.db.execute('INSERT INTO build_asset VALUES(?,?,?)', (build_id, label, d))
                entries[label] = d
            self.fault('rows_written')
            self.db.execute('INSERT INTO build VALUES(?,?)', (build_id, json.dumps({'assets': entries, 'gains': gains or {}})))
            row = self.db.execute('SELECT active FROM pointer WHERE k=1').fetchone()
            self.db.execute('INSERT OR REPLACE INTO pointer VALUES(1,?,?)', (build_id, row[0] if row else None))
            self.fault('before_commit')
            self.db.execute('COMMIT')
            self.fault('after_commit')
        except Crash:
            raise                                      # a "dead process": nothing runs, SQLite's journal decides
        except BaseException:
            try:
                self.db.execute('ROLLBACK')
            except sqlite3.OperationalError:
                pass                                   # SQLITE_FULL already rolled the transaction back
            raise

    def pointer(self):
        r = self.db.execute('SELECT active, previous FROM pointer WHERE k=1').fetchone()
        return {'active': r[0], 'previous': r[1]} if r else None

    def close(self):
        self.db.close()


# -- measurements ---------------------------------------------------------------------------------------------
def child(kind, root, boundary):
    """Publish b2 over an existing b1 in a separate process that dies at `boundary` (exit status 9)."""
    import subprocess
    import sys
    code = ('from tests.prototypes.i15_persistence import *\n'
            'cls = FileStore if %r == "files" else SqliteStore\n'
            'cls(%r, Die(%r)).publish("b2", {"two.wav": b"BBBB" * 100})\n') % (kind, root, boundary)
    return subprocess.run([sys.executable, '-c', code], cwd=os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), capture_output=True).returncode


def crash_matrix_files(tmp):
    """A real child process dies at every boundary of a publish over an existing valid build."""
    out = {}
    for boundary in FileStore.BOUNDARIES:
        root = os.path.join(tmp, 'f-' + boundary)
        FileStore(root).publish('b1', {'one.wav': b'AAAA' * 100})
        code = child('files', root, boundary)
        p, problems = FileStore(root).recover()
        out[boundary] = (code, p['active'], problems)
    return out


def crash_matrix_sqlite(tmp):
    out = {}
    for boundary in ('asset_renamed', 'rows_written', 'before_commit', 'after_commit'):
        root = os.path.join(tmp, 's-' + boundary)
        s = SqliteStore(root)
        s.publish('b1', {'one.wav': b'AAAA' * 100})
        s.close()
        code = child('sqlite', root, boundary)
        s2 = SqliteStore(root)               # the next opener recovers a hot journal on its own
        out[boundary] = (code, s2.pointer()['active'], s2.db.execute('PRAGMA integrity_check').fetchone()[0])
        s2.close()
    return out


def enospc_files(tmp):
    root = os.path.join(tmp, 'f-enospc')
    FileStore(root).publish('b1', {'one.wav': b'A' * 64})
    res = {}
    for boundary in ('asset_tmp_written', 'manifest_tmp_written', 'pointer_tmp_written'):
        s = FileStore(root, Faults(enospc_at=boundary))
        try:
            s.publish('b2', {'two.wav': b'B' * 64})
            res[boundary] = 'published'
        except OSError as e:
            res[boundary] = errno.errorcode[e.errno]
        res[boundary] += ' active=' + FileStore(root).recover()[0]['active']
    return res


def enospc_sqlite(tmp):
    root = os.path.join(tmp, 's-enospc')
    s = SqliteStore(root)
    s.publish('b1', {'one.wav': b'A' * 64})
    s.close()
    s = SqliteStore(root, max_pages=8)         # a database that cannot grow: SQLITE_FULL, the in-database ENOSPC
    try:
        for i in range(200):
            s.publish(f'x{i}', {f'{i}.wav': bytes([i]) * 64})
        r = 'no error'
    except sqlite3.OperationalError as e:
        r = str(e)
    intact = s.pointer()['active'] is not None
    s.close()
    return r, intact


def scale(tmp, n_assets=10000):
    """Open, verify-pointer and reference-derivation cost with many assets (metadata only, small assets)."""
    out = {}
    data = {f'a{i:05d}.wav': (b'%d' % i) * 8 for i in range(n_assets)}
    f = FileStore(os.path.join(tmp, 'f-scale'))
    t = time.perf_counter()
    f.publish('big', data)
    out['files_publish_s'] = round(time.perf_counter() - t, 2)
    out['files_fsyncs'] = f.fsyncs
    fb = FileStore(os.path.join(tmp, 'f-scale-batch'))
    t = time.perf_counter()
    fb.publish('big', data, batch=True)
    out['files_publish_batched_s'] = round(time.perf_counter() - t, 2)
    out['files_batched_fsyncs'] = fb.fsyncs
    t = time.perf_counter()
    FileStore(os.path.join(tmp, 'f-scale')).recover()
    out['files_recover_s'] = round(time.perf_counter() - t, 2)
    t = time.perf_counter()
    refs = f.references()
    out['files_refs_s'] = round(time.perf_counter() - t, 3)
    out['files_manifest_bytes'] = os.path.getsize(os.path.join(tmp, 'f-scale', 'builds', 'big.json'))
    s = SqliteStore(os.path.join(tmp, 's-scale'))
    t = time.perf_counter()
    s.publish('big', data)
    out['sqlite_publish_s'] = round(time.perf_counter() - t, 2)
    s.close()
    t = time.perf_counter()
    s = SqliteStore(os.path.join(tmp, 's-scale'))
    s.db.execute('PRAGMA integrity_check').fetchall()
    out['sqlite_open_check_s'] = round(time.perf_counter() - t, 3)
    t = time.perf_counter()
    s.db.execute('SELECT digest, COUNT(*) FROM build_asset GROUP BY digest').fetchall()
    out['sqlite_refs_s'] = round(time.perf_counter() - t, 3)
    out['sqlite_db_bytes'] = os.path.getsize(os.path.join(tmp, 's-scale', 'cue.db'))
    s.close()
    out['assets'] = len(refs)
    return out


def main():
    with tempfile.TemporaryDirectory() as tmp:
        print(json.dumps({'files_crash': crash_matrix_files(tmp), 'sqlite_crash': crash_matrix_sqlite(tmp),
                          'files_enospc': enospc_files(tmp), 'sqlite_enospc': enospc_sqlite(tmp),
                          'scale': scale(tmp)}, indent=1, default=str))


if __name__ == '__main__':
    main()
