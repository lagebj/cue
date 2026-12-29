"""V4T T5 test infrastructure: a real temporary store holding timing knowledge (the PinRig), the production backup service writing REAL archive
files into a directory that stands in for a prepared medium (a FAKE media system: nothing here touches a device), and a clean destination
store sharing that medium. Also the helpers that FORGE archives (rewrite a manifest, replace a timing document) the way a hostile or damaged
medium could present them. Real files and fsync; none of it is hardware or appliance evidence."""
import hashlib
import json
import os

from cue.domain import timing as T
from cue.storage import inventory as I
from cue.store import view as V
from tests.backuprig import Lifecycle
from tests.pinrig import PinRig


def dumps(doc) -> bytes:
    return json.dumps(doc, sort_keys=True, separators=(',', ':')).encode()


def strip_seq(block: dict) -> dict:
    """The timing block without the catalog sequence numbers (a restore re-assigns them; the order they define is kept by the lists)."""
    out = json.loads(json.dumps(block))
    for k in ('candidates', 'observations'):
        for r in out[k]:
            r.pop('seq', None)
    return out


class ArchRig:
    def __init__(self, songs=('alpha', 'beta'), **kw):
        self.t = PinRig(songs=songs, **kw)
        self.life = Lifecycle(store_rig=self.t)
        self.dests = []

    def cleanup(self):
        self.life.cleanup()
        for d in self.dests:
            d.cleanup()

    @property
    def st(self):
        return self.t.store

    @property
    def media(self):
        return self.life.media_dir

    # -- exporting -------------------------------------------------------------------------------------------------------------
    def export(self, profile='full', **sel):
        """(archive name, result) of ONE verified export."""
        before = set(self.life.archives())
        plan, tx = self.life.backup(profile, **sel)
        assert tx['state'] == 'succeeded' and tx['result']['ok'], tx
        (name,) = sorted(set(self.life.archives()) - before)
        return name, tx['result']

    def path(self, name, *parts):
        return os.path.join(self.media, name, *parts)

    def manifest(self, name) -> dict:
        return self.jload(self.path(name, 'manifest.json'))

    @staticmethod
    def jload(path) -> dict:
        with open(path) as f:
            return json.load(f)

    def marker(self, name) -> dict:
        return self.jload(self.path(name, 'COMPLETE'))

    def forge(self, name, mutate) -> dict:
        """Rewrite the manifest of a finished archive and bring its completion marker along (a validly marked archive: the manifest digest
        matches, so only the CONTENT rules can refuse it)."""
        doc = self.manifest(name)
        mutate(doc)
        data = dumps(doc)
        with open(self.path(name, 'manifest.json'), 'wb') as f:
            f.write(data)
        with open(self.path(name, 'COMPLETE'), 'wb') as f:
            f.write(dumps({'format': doc['format'], 'manifest_sha256': hashlib.sha256(data).hexdigest(), 'manifest_bytes': len(data)}))
        return doc

    def document_bytes(self, name, digest: str) -> bytes:
        dirp = self.path(name, 'assets', digest[:2])
        out = b''
        for f in sorted(x for x in os.listdir(dirp) if x.startswith(digest)):
            with open(os.path.join(dirp, f), 'rb') as fh:
                out += fh.read()
        return out

    def replace_document(self, name, old: str, new_bytes: bytes) -> str:
        """Replace one timing document of a finished archive by other bytes and keep the archive self-consistent (digests, chunk records,
        closure lists, completion marker), so that ONLY the document's own validity can refuse it. Returns the new digest."""
        new = hashlib.sha256(new_bytes).hexdigest()
        dirp = self.path(name, 'assets', old[:2])
        for f in os.listdir(dirp):
            if f.startswith(old):
                os.unlink(os.path.join(dirp, f))
        os.makedirs(self.path(name, 'assets', new[:2]), exist_ok=True)
        with open(self.path(name, 'assets', new[:2], f'{new}.00000'), 'wb') as f:
            f.write(new_bytes)
        with open(self.path(name, 'manifest.json')) as fh:
            text = fh.read().replace(old, new)
        doc = json.loads(text)
        doc['assets'][new] = {'size': len(new_bytes), 'chunks': [{'index': 0, 'size': len(new_bytes), 'sha256': new}]}
        for s in doc['songs']:
            s['assets'] = sorted(s['assets'])
        doc['receipt']['closure'] = sorted(doc['receipt']['closure'])
        data = dumps(doc)
        with open(self.path(name, 'manifest.json'), 'wb') as f:
            f.write(data)
        with open(self.path(name, 'COMPLETE'), 'wb') as f:
            f.write(dumps({'format': doc['format'], 'manifest_sha256': hashlib.sha256(data).hexdigest(), 'manifest_bytes': len(data)}))
        return new

    # -- a clean destination ---------------------------------------------------------------------------------------------------
    def dest(self, enable=True) -> Lifecycle:
        d = Lifecycle(media_dir=self.media)
        self.dests.append(d)
        if enable:
            d.r.store.enable_timing(mode='management', authorised=True, idle=True, expected_generation=d.r.store.catalog.generation)
        return d

    def dest_with_timing(self):
        """A destination that already holds a song `alpha` with its OWN approved revision (other documents, other identity)."""
        from tests.pinrig import PinRig
        pr = PinRig()
        d = Lifecycle(store_rig=pr, media_dir=self.media)
        self.dests.append(d)
        pr.add_candidate(21, song='alpha')
        pr.approve('alpha', song_revision_id='r1')
        return d, pr.store.catalog.timing.song('alpha').revisions[-1]

    @staticmethod
    def plan(dest, name, **kw):
        return dest.service.plan_restore(dest.media_id, name, **kw)

    def restore(self, dest, name, **kw) -> dict:
        p = self.plan(dest, name, **kw)
        dest.service.start_restore(p['plan'], dest.media_id, name, **kw)
        tx = dest.service.status()['transaction']
        assert tx['state'] == 'succeeded', tx
        return tx['result']

    # -- reading evidence ------------------------------------------------------------------------------------------------------
    @staticmethod
    def inventory(life):
        return V.inventory_from_snapshot(life.r.store.snapshot())

    def coverage(self, song='alpha', life=None):
        inv = self.inventory(life or self.life)
        return I.coverage(inv, inv.song(song))

    def alpha_candidate_document(self, n=7) -> bytes:
        return self.t.candidate(n)

    @staticmethod
    def schema2(doc_bytes: bytes) -> bytes:
        """The same document under an unsupported (newer) schema, canonically serialised: a validly hashed document no release of this age reads."""
        doc = json.loads(doc_bytes)
        doc['schema'] = T.SUPPORTED_SCHEMA + 1
        return T.canonical_json(doc)


def make_legacy_associations(store) -> None:
    """Present the store as one whose working associations were established BEFORE D-T5-6 (no portable context recorded): the in-memory catalog and
    snapshot lose each association's `context`. This is exactly the state a catalog written by T2 to T5 holds; nothing is invented."""
    from dataclasses import replace
    from types import MappingProxyType
    from cue.store import schema as S
    from cue.store import timing_records as TR
    cat = store.catalog
    tc = TR.TimingCatalog(MappingProxyType({sid: replace(ts, context=MappingProxyType({})) for sid, ts in cat.timing.songs.items()}), cat.timing.provenance)
    store.catalog = S.Catalog(cat.store_id, cat.generation, cat.library, cat.objects, cat.builds, cat.pins, cat.extensions, tc)
    store._publish_snapshot()


def make_digest_only_context(store) -> None:
    """Present the store as one whose associations hold the DIGEST-ONLY context of the second remediation (ordinal and meaning digest, no retained
    description): it identifies a structure but cannot reconstruct it. Nothing is invented; the descriptions are only removed."""
    from dataclasses import replace
    from types import MappingProxyType
    from cue.store import schema as S
    from cue.store import timing_records as TR
    cat = store.catalog
    songs = {sid: replace(ts, context=MappingProxyType({k: tuple(c[:2]) + (None,) for k, c in ts.context.items()})) for sid, ts in cat.timing.songs.items()}
    tc = TR.TimingCatalog(MappingProxyType(songs), cat.timing.provenance)
    store.catalog = S.Catalog(cat.store_id, cat.generation, cat.library, cat.objects, cat.builds, cat.pins, cat.extensions, tc)
    store._publish_snapshot()
