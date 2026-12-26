"""I15 evidence prototype, corrected model (V4.1 remediation F04). NOT runtime code.

Five distinct things, kept apart (they were conflated in the first prototype, where "visible" meant "named by the
active/previous pointer"):

  A. RETAINED LIBRARY STATE: `library.json`, one atomically replaced catalog of committed musical entities (songs,
     setlists, captures/takes, editable arrangements and layer stems, pins) and the digests each one holds.
  B. PUBLISHED IMMUTABLE REVISIONS: `revisions/<id>.json`, written once, validated, independent of activation.
  C. ACTIVE selection and D. PREVIOUS selection: `selection.json`, a separate atomically replaced pointer.
  E. PENDING TRANSACTIONS: `pending/<txn>.json` intents that protect the digests an admitted operation needs until
     it completes or is abandoned.

Reference accounting is DERIVED: the retention roots are A, B, C/D and E; nothing is a stored counter. Garbage
collection fails conservatively: any file it cannot read or does not understand aborts it with nothing removed
(a failure to understand a reference is never read as the absence of a reference). Only objects named by no root
are ever removed, and nothing removes operator material (that is an explicit, reviewed operator action, not GC).
"""
import hashlib
import json
import os
import shutil
import time

FORMAT = 1


class Unreadable(Exception):
    """Metadata that cannot be read or understood: the closure cannot be established."""


class Crash(BaseException):
    pass


class Faults:
    def __init__(self, crash_at=None):
        self.crash_at, self.seen = crash_at, []

    def __call__(self, name):
        self.seen.append(name)
        if name == self.crash_at:
            raise Crash(name)


def digest(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


class Library:
    BOUNDARIES = ('assets_written', 'revision_written', 'catalog_written', 'selection_written')

    def __init__(self, root, fault=None):
        self.root, self.fault = root, fault or (lambda n: None)
        for d in ('objects', 'revisions', 'pending', 'tmp'):
            os.makedirs(os.path.join(root, d), exist_ok=True)

    # -- atomic files ---------------------------------------------------------------------------------------
    def _atomic(self, path, data: bytes):
        tmp = os.path.join(self.root, 'tmp', f'{os.getpid()}-{time.monotonic_ns()}')
        with open(tmp, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)

    def _json(self, name, default=None):
        path = os.path.join(self.root, name)
        try:
            with open(path, 'rb') as f:
                doc = json.loads(f.read())
        except FileNotFoundError:
            return default
        except (OSError, ValueError) as e:
            raise Unreadable(name) from e
        if not isinstance(doc, dict) or doc.get('format') != FORMAT:       # newer or malformed: not understood
            raise Unreadable(name)
        return doc

    def _put(self, path, doc):
        self._atomic(path, json.dumps({'format': FORMAT, **doc}, sort_keys=True).encode())

    def put_object(self, data: bytes) -> str:
        d = digest(data)
        p = os.path.join(self.root, 'objects', d)
        if not os.path.exists(p):
            self._atomic(p, data)
        return d

    # -- A: retained library --------------------------------------------------------------------------------
    def catalog(self):
        return self._json('library.json', {'format': FORMAT, 'generation': 0, 'songs': {}, 'setlists': {},
                                           'captures': {}, 'pins': []})

    def retain(self, kind, ident, entry: dict, blobs: dict | None = None):
        """Commit one retained entity (song, setlist, capture, ...) and the objects it holds. One atomic catalog
        replacement is the commit; the objects are written first and are protected by a pending intent meanwhile."""
        txn = f'retain-{kind}-{ident}'
        digests = {label: self.put_object(b) for label, b in (blobs or {}).items()}
        self.intent(txn, digests.values())
        self.fault('assets_written')
        cat = self.catalog()
        cat[kind][ident] = {**entry, 'assets': digests}
        cat['generation'] += 1
        self._put(os.path.join(self.root, 'library.json'), cat)
        self.fault('catalog_written')
        self.clear_intent(txn)
        return digests

    # -- B: published immutable revisions ---------------------------------------------------------------------
    def publish(self, rev_id, songs: list, gains: dict | None = None):
        """Publish a validated, immutable revision naming the retained songs (and so their digests) it needs.
        Publication does NOT activate it."""
        cat = self.catalog()
        missing = [s for s in songs if s not in cat['songs']]
        if missing:
            raise ValueError(f'unknown songs {missing}')
        path = os.path.join(self.root, 'revisions', rev_id + '.json')
        if os.path.exists(path):
            raise ValueError('a published revision is immutable')
        closure = {s: cat['songs'][s]['assets'] for s in songs}
        self.fault('assets_written')
        self._put(path, {'revision': rev_id, 'songs': closure, 'gains': gains or {}})
        self.fault('revision_written')
        cat['revisions'] = sorted(set(cat.get('revisions', [])) | {rev_id})
        cat['generation'] += 1
        self._put(os.path.join(self.root, 'library.json'), cat)      # visible in the library, still inactive
        self.fault('catalog_written')

    def revision(self, rev_id):
        return self._json(f'revisions/{rev_id}.json')

    # -- C / D: selection --------------------------------------------------------------------------------------
    def selection(self):
        return self._json('selection.json', {'format': FORMAT, 'active': None, 'previous': None})

    def activate(self, rev_id):
        if rev_id not in self.catalog().get('revisions', []):
            raise ValueError('only a published revision can be activated')
        sel = self.selection()
        if sel['active'] == rev_id:
            return
        self._put(os.path.join(self.root, 'selection.json'), {'active': rev_id, 'previous': sel['active']})
        self.fault('selection_written')

    # -- E: pending transactions -------------------------------------------------------------------------------
    def intent(self, txn, digests):
        self._put(os.path.join(self.root, 'pending', txn + '.json'), {'txn': txn, 'digests': sorted(digests)})

    def clear_intent(self, txn):
        try:
            os.unlink(os.path.join(self.root, 'pending', txn + '.json'))
        except FileNotFoundError:
            pass

    def abandon_pending(self):
        """Recovery of interrupted work: an intent that was never completed is dropped (its objects, if nothing else
        names them, become ordinary unreferenced objects). Committed state is never touched."""
        n = 0
        for f in os.listdir(os.path.join(self.root, 'pending')):
            os.unlink(os.path.join(self.root, 'pending', f))
            n += 1
        shutil.rmtree(os.path.join(self.root, 'tmp'), ignore_errors=True)
        os.makedirs(os.path.join(self.root, 'tmp'))
        named = set(self.catalog().get('revisions', []))
        for f in os.listdir(os.path.join(self.root, 'revisions')):      # a revision file the catalog never committed
            if f[:-5] not in named:
                os.unlink(os.path.join(self.root, 'revisions', f))
        return n

    # -- derived references and garbage collection -------------------------------------------------------------
    def roots(self):
        """digest -> sorted list of the roots that retain it. Raises Unreadable when any root cannot be understood."""
        refs = {}

        def add(d, why):
            refs.setdefault(d, set()).add(why)
        cat = self.catalog()
        for kind in ('songs', 'captures'):
            for ident, e in cat[kind].items():
                for d in e['assets'].values():
                    add(d, f'{kind}:{ident}')
        for ident, e in cat['setlists'].items():
            for s in e.get('songs', []):
                if s not in cat['songs']:
                    raise Unreadable(f'setlist {ident} names unknown song {s}')
        for rev in cat.get('revisions', []):
            doc = self.revision(rev)
            if doc is None:
                raise Unreadable(f'revision {rev}')
            for s, assets in doc['songs'].items():
                for d in assets.values():
                    add(d, f'revision:{rev}')
        sel = self.selection()
        for role in ('active', 'previous'):
            if sel[role]:
                if sel[role] not in cat.get('revisions', []):
                    raise Unreadable(f'{role} selection names an unpublished revision')
                for assets in self.revision(sel[role])['songs'].values():
                    for d in assets.values():
                        add(d, role)
        for d in cat.get('pins', []):
            add(d, 'pin')
        for f in sorted(os.listdir(os.path.join(self.root, 'pending'))):
            doc = self._json('pending/' + f)
            for d in doc['digests']:
                add(d, 'pending')
        return {d: sorted(v) for d, v in refs.items()}

    def collect_garbage(self):
        """Remove objects that NO root names. If the closure cannot be established nothing is removed."""
        refs = self.roots()                     # may raise Unreadable: fail closed, delete nothing
        removed = []
        for d in sorted(os.listdir(os.path.join(self.root, 'objects'))):
            if d not in refs:
                os.unlink(os.path.join(self.root, 'objects', d))
                removed.append(d)
        return removed

    def verify(self):
        problems = []
        for d in self.roots():
            try:
                with open(os.path.join(self.root, 'objects', d), 'rb') as f:
                    if digest(f.read()) != d:
                        problems.append(f'{d}:digest')
            except OSError:
                problems.append(f'{d}:missing')
        return problems
