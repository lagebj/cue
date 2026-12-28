"""V4T T0 prototype: synthetic timing documents and the COMBINED storage, catalog, archive and receipt limits (ADR 0043 section 11).
INVESTIGATION CODE, NOT RUNTIME CODE and NOT a format: nothing here selects an estimator, a learning algorithm or a DSP
runtime, and the documents model storage and relationship complexity, not musical intelligence. Limits are read from the
merged implementation, never copied from documentation; real files and real filesystem operations are used wherever the
filesystem matters (catalog commit, archive writer, restore); everything else is arithmetic over measured per-item costs and
is labelled as a model. Measurements are from the development container, NOT the OptiPlex (A21, A22 NOT RUN).

    python3 -m tests.prototypes.t0_limits            # the report (markdown) used in docs/INVESTIGATIONS-V4T-T0.md
    python3 -m tests.prototypes.t0_limits --quick    # small scale, seconds (what the unit tests run)
    python3 -m tests.prototypes.t0_limits --json F   # also write the raw results"""
import argparse
import functools
import gc
import hashlib
import json
import math
import os
import platform
import shutil
import statistics
import sys
import tempfile
import time
import tracemalloc
import uuid

from cue.archive import schema as ASCH
from cue.archive import writer as W
from cue.backup import service as BS
from cue.domain.model import Asset, ContentDigest, Cue, Extent, Layer, Library, Setlist, Song, SongRevision, Termination
from cue.storage import policy as P
from cue.store import evidence as EV
from cue.store import fsio
from cue.store import layout as L
from cue.store import schema as S

KiB, MiB, GiB = 1 << 10, 1 << 20, 1 << 30

# -- 1. the limits of the MERGED implementation, read from the code -----------------------------------------------------------
def code_limits() -> dict:
    return {
        'catalog_or_store_document_max_bytes': L.MAX_JSON_BYTES,
        'object_max_bytes': L.MAX_OBJECT_BYTES,
        'alloc_block_bytes': L.ALLOC_BLOCK,
        'archive_manifest_max_bytes': ASCH.MAX_MANIFEST,
        'archive_max_songs': ASCH.MAX_SONGS,
        'archive_max_assets': ASCH.MAX_ASSETS,
        'archive_max_chunks': ASCH.MAX_CHUNKS,
        'archive_chunk_max_bytes': ASCH.CHUNK_MAX,
        'archive_max_asset_bytes': ASCH.MAX_ASSET_BYTES,
        'archive_max_total_bytes': ASCH.MAX_TOTAL_BYTES,
        'archive_extra_json_max_bytes': ASCH.MAX_JSON_EXTRA,
        'receipt_closure_max_digests': EV.MAX_CLOSURE,
        'receipt_max_songs': EV.MAX_SONGS,
        'evidence_document_max_bytes': EV.MAX_DOC_BYTES,
        'verified_receipts_retained': EV.KEEP_VERIFIED,
        'failed_receipts_retained': EV.KEEP_FAILED,
        'restore_records_retained': EV.KEEP_RESTORES,
        'tombstones_retained': EV.KEEP_TOMBSTONES,
        'export_plan_max_songs': BS.MAX_SONGS_PER_EXPORT,
        'export_plans_retained': BS.MAX_PLANS,
        'health_low_percent': P.LOW_PERCENT,
        'health_critical_percent': P.CRITICAL_PERCENT,
        'storage_categories': sorted(P.Policy.build(0).categories),
        'intent_document_max_bytes_read': 1 << 20,       # `Store._read_intents` reads at most 1 MiB per intent
    }


def alloc(n: int) -> int:
    return L.alloc(n)


# -- 2. synthetic timing documents (canonical, integer-only; storage shape only) ----------------------------------------------------
def canon(doc) -> bytes:
    return json.dumps(doc, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode('ascii')


def digest_of(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _h(*parts) -> str:
    return hashlib.sha256('|'.join(map(str, parts)).encode()).hexdigest()


def passage(key: str, seed: int, n_transitions: int = 2, of: int = 1) -> dict:
    return {'key': key, 'opening': {'tempo_mbpm': 100000 + seed % 40000, 'pulse_confidence_ppt': 700 + seed % 200},
            'tempo': {'min_mbpm': 98000 + seed % 40000, 'median_mbpm': 100000 + seed % 40000, 'max_mbpm': 103000 + seed % 40000},
            'variation_ppt': 20 + seed % 30, 'subdivision': {'pulses_per_beat': 2, 'confidence_ppt': 800},
            'transitions': [{'to': f'p{(int(key[1:]) + i + 1) % of}', 'kind': 'unknown', 'confidence_ppt': 500 + i}
                            for i in range(n_transitions if of > 1 else 0)],
            'confidence_ppt': 650 + seed % 300, 'quality': {'beats_observed': 300 + seed % 500, 'dropouts': seed % 3,
                                                            'usable_ppt': 900},
            'uncertainty': []}


def _fit(doc: dict, pad_path, target: int) -> bytes:
    """Fill a document to EXACTLY `target` bytes with informational source digests (the 'need not resolve' lists of ADR 0043
    section 2): the worst case a bound allows. A document that is already larger is returned unchanged (and rejected by the bound)."""
    pad_path(doc, 0)
    size = len(canon(doc))
    if size >= target:
        return canon(doc)
    n = (target - size) // 67                                    # 64 hex + quotes + comma
    pad_path(doc, n)
    out = canon(doc)
    while len(out) < target:                                     # sub-67 remainder: lengthen the generator text
        doc['estimator']['version'] += '0'
        out = canon(doc)
    return out


def observation(seed: int, passages: int = 6, fill: int | None = None) -> bytes:
    d = {'schema': 1, 'kind': 'timing-observation',
         'run': {'run_id': str(uuid.UUID(bytes=hashlib.sha256(b'run%d' % seed).digest()[:16], version=4)),
                 'duration_ms': 180000 + seed, 'ended': {'clock': 'unavailable', 'date': None}},
         'source': {'mode': 'reference_only', 'reference_class': 'audio_input'},
         'estimator': {'name': 'synthetic', 'version': '0'}, 'passages': [passage(f'p{i}', seed + i, 2, passages) for i in range(passages)]}
    d['passages'][0]['key'] = 'p0'
    return canon(d) if fill is None else _fit(d, lambda doc, n: doc.__setitem__('sources', [_h('o', seed, i) for i in range(n)]), fill)


def candidate(seed: int, passages: int = 10, fill: int | None = None) -> bytes:
    d = {'schema': 1, 'kind': 'timing-candidate', 'passages': [passage(f'p{i}', seed + i, 2, passages) for i in range(passages)],
         'lineage': {'based_on': None, 'observation_count': 12, 'run_span': 12, 'quality': {'usable_ppt': 880},
                     'algorithm': {'name': 'synthetic', 'version': '0'}}, 'estimator': {'name': 'synthetic', 'version': '0'}}
    d['passages'][0]['key'] = 'p0'
    return canon(d) if fill is None else _fit(d, lambda doc, n: doc.__setitem__('sources', [_h('c', seed, i) for i in range(n)]), fill)


def profile(seed: int, passages: int = 10, fill: int | None = None) -> bytes:
    d = {'schema': 1, 'kind': 'timing-profile', 'passages': [passage(f'p{i}', seed + i, 2, passages) for i in range(passages)],
         'provenance': {'observation_count': 24, 'run_span': 24, 'quality': {'usable_ppt': 900},
                        'algorithm': {'name': 'synthetic', 'version': '0'}}, 'estimator': {'name': 'synthetic', 'version': '0'}}
    d['passages'][0]['key'] = 'p0'
    return canon(d) if fill is None else _fit(d, lambda doc, n: doc.__setitem__('sources', [_h('p', seed, i) for i in range(n)]), fill)


def revision(profile_digest: str, structure: str, cue_count: int, keys: int, seed: int = 0) -> bytes:
    assoc = [{'key': f'p{i}', 'cue_ordinal': (i % cue_count) if cue_count else None} for i in range(keys)]
    return canon({'schema': 1, 'kind': 'timing-revision', 'profile': profile_digest,
                  'context': {'structure': structure, 'cue_count': cue_count}, 'associations': assoc,
                  'provenance': {'observation_count': 24, 'algorithm': {'name': 'synthetic', 'version': '0'}, 'seed': seed}})


# -- 3. the catalog (format 2 shape) -------------------------------------------------------------------------------------------------
def make_library(n_songs: int, cues_per_song: int, setlist_songs: int = 64):
    """A REAL domain library (validated by the production model) of retained songs, one asset per cue: the audio side."""
    assets, songs = [], []
    for s in range(n_songs):
        cues = []
        for c in range(cues_per_song):
            d = _h('audio', s, c)
            aid = f'a{s:04d}-{c:02d}'
            assets.append(Asset(aid, f'synthetic {s}-{c}.wav', ContentDigest('sha256', d)))
            cues.append(Cue(f's{s:04d}-c{c:02d}', f'Cue {c}', Termination.LEGACY,
                            (Layer(f's{s:04d}-c{c:02d}-l', aid, 'A', Extent.FINITE),)))
        songs.append(Song(f's{s:04d}', f'Song {s}', (SongRevision('r1', tuple(cues)),)))
    sl = (Setlist('show', 'Show', tuple(x.song_id for x in songs[:setlist_songs])),) if songs else ()
    return Library(tuple(assets), tuple(songs), sl)


def timing_section(songs, obs: int, cand: int, revs: int, seed: int = 0) -> tuple:
    """(timing dict, objects dict, counts) for `songs` timing-bearing songs, every digest distinct (minimal deduplication)."""
    t, objects = {}, {}
    for sid in songs:
        rec = {'observations': [], 'candidates': [], 'revisions': [], 'working': {f'p{k}': {'cue_id': f'{sid}-c0{k % 3}'}
                                                                                  for k in range(0)}}
        for i in range(obs):
            d = _h('obs', sid, i)
            rec['observations'].append({'digest': d, 'run_id': str(uuid.UUID(bytes=bytes.fromhex(d[:32]), version=4)), 'seq': 10 + i})
            objects[d] = {'size': 3000, 'category': 'timing'}
        for i in range(cand):
            d = _h('cand', sid, i)
            rec['candidates'].append({'candidate_id': str(uuid.UUID(bytes=bytes.fromhex(d[:32]), version=4)), 'digest': d,
                                      'based_on': None, 'seq': 40 + i})
            objects[d] = {'size': 6000, 'category': 'timing'}
        prev = None
        for i in range(revs):
            pd, rd = _h('prof', sid, i), _h('rev', sid, i)
            rid = str(uuid.UUID(bytes=bytes.fromhex(rd[:32]), version=4))
            rec['revisions'].append({'revision_id': rid, 'index': i + 1, 'revision_digest': rd, 'profile_digest': pd,
                                     'seq': 60 + i, 'state': 'approved' if i == revs - 1 else 'retired', 'supersedes': prev})
            prev = rid
            objects[pd] = {'size': 6000, 'category': 'timing'}
            objects[rd] = {'size': 900, 'category': 'timing'}
        t[sid] = rec
    return {'songs': t}, objects


def catalog_document(lib, timing_songs, obs, cand, revs) -> dict:
    """A format 2 catalog as ADR 0043 section 3 describes it, using the PRODUCTION encoder for everything format 1 holds."""
    cat = S.Catalog(store_id=str(uuid.UUID(int=1 << 100, version=4)), generation=1000, library=lib,
                    objects={a.digest.value: S.ObjectInfo(2000, 'created') for a in lib.assets})
    doc = json.loads(S.encode_catalog(cat))
    t, objs = timing_section(timing_songs, obs, cand, revs)
    doc['format'] = 2
    doc['objects'].update(objs)
    doc['timing'] = t
    return doc


def timed(fn, reps: int):
    xs = []
    out = None
    for _ in range(reps):
        gc.collect()
        t = time.perf_counter()
        out = fn()
        xs.append(time.perf_counter() - t)
    xs.sort()
    return out, {'n': reps, 'p50_ms': round(1000 * xs[len(xs) // 2], 3), 'p95_ms': round(1000 * xs[min(len(xs) - 1, int(len(xs) * .95))], 3),
                 'max_ms': round(1000 * xs[-1], 3)}


def catalog_costs(doc: dict, tmp: str, reps: int = 7) -> dict:
    data, ser = timed(lambda: fsio.dumps(doc), reps)
    _, parse = timed(lambda: fsio.parse_json(data), reps)
    tracemalloc.start()
    fsio.parse_json(data)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    stg = os.path.join(tmp, 'stg')
    os.makedirs(stg, exist_ok=True)
    final = os.path.join(tmp, 'catalog.json')
    _, commit = timed(lambda: fsio.atomic_replace(final, data, stg, fsio.no_fault, 'catalog'), reps)
    return {'bytes': len(data), 'of_limit': round(len(data) / L.MAX_JSON_BYTES, 4), 'serialise': ser, 'parse': parse,
            'parse_peak_python_bytes': peak, 'commit_write_fsync_rename_dirsync': commit}


# -- 4. the REAL archive writer, receipt and manifest at scale ---------------------------------------------------------------------------
def real_library(n_songs: int, cues_per_song: int, blob_bytes: int = 3000):
    """A valid library whose every asset is real bytes (so the REAL writer hashes, chunks, writes, reads back and verifies)."""
    data, assets, songs = {}, [], []
    for s in range(n_songs):
        cues = []
        for c in range(cues_per_song):
            b = (hashlib.sha256(b'x%d-%d' % (s, c)).digest() * (blob_bytes // 32 + 1))[:blob_bytes]
            d = digest_of(b)
            data[d] = b
            aid = f'a{s:04d}-{c:02d}'
            assets.append(Asset(aid, f'synthetic {s}-{c}.wav', ContentDigest('sha256', d)))
            cues.append(Cue(f's{s:04d}-c{c:02d}', f'Cue {c}', Termination.LEGACY,
                            (Layer(f's{s:04d}-c{c:02d}-l', aid, 'A', Extent.FINITE),)))
        songs.append(Song(f's{s:04d}', f'Song {s}', (SongRevision('r1', tuple(cues)),)))
    return Library(tuple(assets), tuple(songs), ()), data


def dir_bytes(path: str) -> tuple:
    """(logical bytes, allocated bytes, files) of a tree."""
    logical = phys = files = 0
    for d, _, fs in os.walk(path):
        for n in fs:
            st = os.lstat(os.path.join(d, n))
            logical += st.st_size
            phys += st.st_blocks * 512
            files += 1
    return logical, phys, files


class _Target:
    def __init__(self, root):
        self.root, self.media_id, self.label = root, 'bench', 'BENCH'
        self.present, self.writable, self.max_file_bytes, self.capacity_bytes = True, True, None, 1 << 40

    def free_bytes(self):
        return 1 << 40

    def still_present(self, fresh=False):
        return True


def archive_cost(n_assets: int, cues_per_song: int = 8, blob_bytes: int = 3000, profile: str = 'full') -> dict:
    """Export `n_assets` distinct small assets with the REAL writer (a timing document is, to the archive, exactly such an asset:
    a digest-keyed object of a few KiB in one chunk) and report what it cost."""
    from tests.archiverig import make_source
    songs = max(1, n_assets // cues_per_song)
    lib, data = real_library(songs, cues_per_song, blob_bytes)
    src = make_source(lib, data, profile=profile, scope='songs')
    tmp = tempfile.mkdtemp(prefix='cue-t0-arch-')
    try:
        t0 = time.perf_counter()
        try:
            res = W.export(src, _Target(tmp), 'CUE_2026-12-28_v001_aaaaaa', export_id=L.new_id(), created='2026-12-28T00:00:00Z',
                           clock='reliable', chunk_size=1 << 20)
        except ASCH.ArchiveError as e:
            return {'assets': len(src.closure()), 'refused': e.code}
        dt = time.perf_counter() - t0
        logical, phys, files = dir_bytes(os.path.join(tmp, res.name))
        mbytes = os.path.getsize(os.path.join(tmp, res.name, 'manifest.json'))
        return {'assets': res.assets, 'chunks': res.chunks, 'seconds': round(dt, 3), 'manifest_bytes': mbytes,
                'manifest_bytes_per_asset': round(mbytes / max(1, res.assets), 1), 'payload_bytes': res.exported_bytes,
                'archive_files': files, 'archive_allocated_bytes_4k': phys, 'refused': None}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def receipt_cost(closure_digests: int, songs: int = 64) -> dict:
    """The REAL receipt encoder at a closure size."""
    closure = tuple(sorted(_h('c', i) for i in range(closure_digests)))
    r = EV.Receipt(L.new_id(), 1, EV.VERIFIED, 'full', 'songs', None, tuple((f's{i:04d}', 1, 'r1') for i in range(songs)), closure,
                   L.new_id(), 'm-' + '0' * 16, 'CUE_BACKUP', {'name': 'CUE_2026-12-28_v001_aaaaaa', 'format': 1,
                                                              'manifest_sha256': '0' * 64, 'manifest_bytes': 1}, 123, None,
                   'unavailable', None, None, tuple((f's{i:04d}', _h('p', i), _h('e', i)) for i in range(songs)), _h('ident'))
    sid = L.new_id()
    b, enc = timed(lambda: EV.encode_receipt(r, sid), 5)
    return {'closure': closure_digests, 'bytes': len(b), 'of_limit': round(len(b) / EV.MAX_DOC_BYTES, 4), 'encode': enc,
            'worst_case_retained_bytes': len(b) * EV.KEEP_VERIFIED}


def service_cycle(songs: int, cues_per_song: int, sample_every: int = 40) -> dict:
    """REAL end-to-end cost with the production store, backup service, archive writer and restore (fake media directory, no
    device): seed a store, run a Full backup of `songs` songs (the export plan maximum is 64), restore it into a clean store, and
    sample the physical size of the restoring store at its durability boundaries to find the peak temporary footprint."""
    from tests.backuprig import Lifecycle
    from tests.storerig import Rig as StoreRig
    from cue.store.store import AssetSource
    out = {'songs': songs, 'cues_per_song': cues_per_song, 'assets': songs * cues_per_song}
    src = Lifecycle()
    dst = None
    try:
        n = songs * cues_per_song
        srcs = []
        for i in range(n):
            b = (hashlib.sha256(b'svc%d' % i).digest() * 100)[:3000]
            p = src.r.file(f'a{i}.wav', b)
            srcs.append(AssetSource(p, len(b), f'synthetic-{i}.wav', None))

        def edit(lib, new):
            for s in range(songs):
                cues = tuple(Cue(f's{s:03d}-c{c:03d}', f'Cue {c}', Termination.LEGACY,
                                 (Layer(f's{s:03d}-c{c:03d}-l', new[s * cues_per_song + c].asset_id, 'A', Extent.FINITE),))
                             for c in range(cues_per_song))
                lib = Library(lib.assets, lib.songs + (Song(f's{s:03d}', f'Song {s}', (SongRevision('r1', cues),)),), lib.setlists)
            return lib
        t = time.perf_counter()
        src.r.store.commit_library(sources=srcs, edit=edit)
        out['seed_seconds'] = round(time.perf_counter() - t, 2)
        ids = [f's{s:03d}' for s in range(songs)]
        t = time.perf_counter()
        plan = src.service.plan_backup('full', src.media_id, entity_ids=ids)
        out['plan_seconds'] = round(time.perf_counter() - t, 3)
        out['plan'] = {'asset_count': plan['asset_count'], 'payload_bytes': plan['payload_bytes'],
                       'required_bytes': plan['required_bytes'], 'executable': plan['executable']}
        t = time.perf_counter()
        src.service.start_backup(plan['plan'], 'full', src.media_id, entity_ids=ids)
        tx = src.service.status()['transaction']
        out['backup_seconds'] = round(time.perf_counter() - t, 2)
        out['backup_ok'] = bool(tx['result']['ok'])
        name = tx['result']['archive']
        out['archive'] = dict(zip(('logical_bytes', 'allocated_bytes', 'files'), dir_bytes(os.path.join(src.media_dir, name))))
        out['manifest_bytes'] = os.path.getsize(os.path.join(src.media_dir, name, 'manifest.json'))
        peak, calls = [0], [0]
        holder = {}

        def hook(_name):
            calls[0] += 1
            if calls[0] % sample_every == 0 and 'root' in holder:
                peak[0] = max(peak[0], dir_bytes(holder['root'])[1])
        dst = Lifecycle(media_dir=src.media_dir, store_rig=StoreRig(fault=hook))
        holder['root'] = dst.r.root
        base = dir_bytes(dst.r.root)[1]
        t = time.perf_counter()
        plan = dst.service.plan_restore(dst.media_id, name)
        dst.service.start_restore(plan['plan'], dst.media_id, name)
        rtx = dst.service.status()['transaction']
        out['restore_seconds'] = round(time.perf_counter() - t, 2)
        out['restore_ok'] = bool(rtx['result']['ok'])
        final = dir_bytes(dst.r.root)[1]
        out['restore_store_bytes'] = {'baseline': base, 'final': final, 'sampled_peak': max(peak[0], final),
                                      'peak_over_final': round(max(peak[0], final) / max(1, final), 3), 'samples': calls[0] // sample_every}
        out['restored_assets'] = len(dst.r.store.snapshot().objects)
        return out
    finally:
        for x in (dst, src):
            if x is not None:
                x.cleanup()


# -- 5. the workload matrix (arithmetic over MEASURED per-item costs; labelled as a model) -------------------------------------------------
PROVISIONAL = {'observations': 32, 'obs_bytes': 8 * KiB, 'candidates': 4, 'cand_bytes': 32 * KiB, 'revisions': 64,
               'profile_bytes': 32 * KiB, 'revision_doc_bytes': None}
AUDIO_DIGESTS_PER_SONG = 16        # assumption for the matrix: retained cues/stems per song (distinct audio digests); varied below


@functools.lru_cache(maxsize=None)
def doc_size_table() -> dict:
    """Measured canonical sizes of the synthetic documents: representative and at the provisional bound, and bytes per passage."""
    per = len(candidate(1, passages=20)) - len(candidate(1, passages=10))
    out = {'bytes_per_passage_2_transitions': per // 10,
           'representative': {'observation_6_passages': len(observation(1, 6)), 'candidate_10_passages': len(candidate(1, 10)),
                              'profile_10_passages': len(profile(1, 10)),
                              'revision_10_associations': len(revision(_h('p'), _h('s'), 8, 10))},
           'at_provisional_bound': {'observation': len(observation(1, 6, fill=PROVISIONAL['obs_bytes'])),
                                    'candidate': len(candidate(1, 10, fill=PROVISIONAL['cand_bytes'])),
                                    'profile': len(profile(1, 10, fill=PROVISIONAL['profile_bytes']))},
           'passages_filling_the_bound': {'observation_8KiB': _passages_fitting(observation, 8 * KiB),
                                          'candidate_32KiB': _passages_fitting(candidate, 32 * KiB),
                                          'profile_32KiB': _passages_fitting(profile, 32 * KiB)},
           'revision_by_associations': {n: len(revision(_h('p'), _h('s'), 24, n)) for n in (8, 16, 32, 64, 96, 128, 256)}}
    return out


def _passages_fitting(fn, limit: int) -> int:
    n = 1
    while len(fn(1, n + 1)) <= limit:
        n += 1
    return n


_OBJ_ENTRY = len(json.dumps({_h('x'): {'size': 32768, 'category': 'timing'}}, sort_keys=True, separators=(',', ':'))) - 1


@functools.lru_cache(maxsize=None)
def _base_catalog_bytes(songs: int, cues: int) -> int:
    lib = make_library(songs, cues)
    cat = S.Catalog(store_id=str(uuid.UUID(int=1 << 100, version=4)), generation=1000, library=lib,
                    objects={a.digest.value: S.ObjectInfo(2000, 'created') for a in lib.assets})
    return len(S.encode_catalog(cat))


@functools.lru_cache(maxsize=None)
def _timing_per_song(o: int, k: int, r: int) -> tuple:
    """(bytes of one song's timing record incl. its key, bytes of its object entries) from the model builder."""
    t, objs = timing_section(['s0000'], o, k, r)
    rec = len(json.dumps(t['songs'], sort_keys=True, separators=(',', ':'))) - 2 + 1       # key, value and the comma
    return rec, len(json.dumps(objs, sort_keys=True, separators=(',', ':'))) - 2 + 1


def catalog_bytes_model(songs: int, cues: int, m: int, o: int, k: int, r: int) -> int:
    """Exact-by-construction catalog size: the production encoding of the library plus linear timing records (validated
    against a fully built catalog in the tests)."""
    rec, objs = _timing_per_song(o, k, r) if m else (0, 0)
    return _base_catalog_bytes(songs, cues) + len(',"timing":{"songs":{}}') + m * (rec + objs)


def workload_row(name, songs, cues, m, o, k, r, *, dedup='minimal', sizes='typical', audio_per_song=None, klass='representative') -> dict:
    """One configuration: `songs` retained, `m` of them carrying timing knowledge (o observations, k candidates, r approved
    revisions each); `sizes` is 'typical' or 'max' (every document at the provisional byte bound); `dedup` 'minimal' (every
    document distinct) or 'extensive' (revisions share profile bytes in groups of 4 and half the revision documents repeat
    an earlier one, as after 'return to an earlier revision')."""
    ds = doc_size_table()
    if sizes == 'typical':
        so, sc, sp, sr = (ds['representative']['observation_6_passages'], ds['representative']['candidate_10_passages'],
                          ds['representative']['profile_10_passages'], ds['representative']['revision_10_associations'])
    elif sizes == 'rec_max':        # every document at the RECOMMENDED structural maximum (40 passages: <= 32 KiB; revision <= 4 KiB)
        so = sc = sp = 32 * KiB
        sr = 4 * KiB
    else:
        so, sc, sp, sr = (PROVISIONAL['obs_bytes'], PROVISIONAL['cand_bytes'], PROVISIONAL['profile_bytes'],
                          ds['revision_by_associations'][96])
    uprof = r if dedup == 'minimal' else max(1, -(-r // 4))
    urev = r if dedup == 'minimal' else max(1, r // 2)
    a = audio_per_song if audio_per_song is not None else cues
    per_song_unique = o + k + uprof + urev
    per_song_logical = o + k + 2 * r
    phys = lambda n, size: n * alloc(size)
    song_bytes = phys(o, so) + phys(k, sc) + phys(uprof, sp) + phys(urev, sr)
    cat_bytes = catalog_bytes_model(songs, cues, m, o, k, r)
    if dedup == 'extensive':                      # fewer distinct objects than records: subtract the shared object entries
        shared_objs = m * (2 * r - uprof - urev)
        cat_bytes -= shared_objs * _OBJ_ENTRY
    setlist_songs = min(64, songs)
    t_in_set = min(m, setlist_songs)
    full_set = setlist_songs * a + t_in_set * per_song_unique
    perf_set = setlist_songs * a + t_in_set * 2                     # one pinned revision per song: 2 documents
    one_song = a + (per_song_unique if m else 0)
    per_archive_full = max(1, min(64, ASCH.MAX_ASSETS // (a + per_song_unique)))
    refs_64 = 64 * (o + k + 2 * r)
    return {'name': name, 'class': klass, 'audio_per_song': a, 'songs': songs, 'timing_songs': m, 'obs': o, 'cand': k, 'rev': r, 'sizes': sizes, 'dedup': dedup,
            'logical_timing_documents': m * per_song_logical, 'unique_timing_documents': m * per_song_unique,
            'timing_physical_bytes': m * song_bytes, 'catalog_bytes': cat_bytes, 'catalog_of_32MiB': round(cat_bytes / L.MAX_JSON_BYTES, 3),
            'catalog_fits': cat_bytes <= L.MAX_JSON_BYTES,
            'refs_64_songs': refs_64,
            'full_setlist_assets': full_set, 'full_setlist_fits': full_set <= ASCH.MAX_ASSETS,
            'performance_setlist_assets': perf_set, 'performance_setlist_fits': perf_set <= ASCH.MAX_ASSETS,
            'single_song_full_assets': one_song, 'single_song_full_fits': one_song <= ASCH.MAX_ASSETS,
            'full_songs_per_archive': per_archive_full,
            'archives_for_all_timing_songs': -(-m // per_archive_full) if m else 0,
            'manifest_bytes_est_full_setlist': int(654 * full_set), 'receipt_bytes_est_full_setlist': int(68 * full_set + 400 * setlist_songs)}


def verdict(row) -> str:
    if not row['catalog_fits']:
        return 'REFUSE: catalog exceeds the 32 MiB store-document limit'
    if not row['single_song_full_fits']:
        return 'NOT BACKUP-VIABLE: one song alone exceeds the archive closure'
    if row['full_setlist_fits'] and row['performance_setlist_fits']:
        return 'Full setlist in ONE archive; Performance setlist in one archive'
    if row['performance_setlist_fits']:
        return 'Performance setlist in one archive; Full setlist needs closure-aware song groups (judged on actual closures)'
    return 'NOT exportable as one complete published performance'


def matrix() -> list:
    """Workloads in three explicit classes: `representative` (what a band plausibly holds), `stress` (every provisional bound at its
    maximum; NOT a supported configuration) and `supported_limit` (every CONFIRMED bound at its maximum). `audio_per_song` is explicit in
    every row: it is the number of distinct audio digests one song depends on, never inferred from anything else."""
    rows = []
    add = lambda *a, **kw: rows.append(workload_row(*a, **kw))
    add('small project', 5, 6, 5, 8, 2, 3, audio_per_song=6)
    add('typical band', 24, 6, 24, 16, 3, 6, audio_per_song=6)
    add('typical band (heavy history)', 30, 8, 30, 32, 4, 16, audio_per_song=8)
    add('large setlist, mixed', 64, 6, 48, 16, 3, 6, audio_per_song=6)
    for a in (6, 16):
        add(f'stress: 64 songs, provisional bounds, {a} audio/song', 64, 6, 64, 32, 4, 64, sizes='max', audio_per_song=a, klass='stress')
        add(f'stress: 64 songs, provisional bounds, shared documents, {a} audio/song', 64, 6, 64, 32, 4, 64, sizes='max', dedup='extensive',
            audio_per_song=a, klass='stress')
    for n in (100, 250, 500, 1000):
        add(f'library {n}, half with timing', n, 5, n // 2, 16, 3, 6, audio_per_song=5)
    add('stress: library 1000, all provisional bounds', 1000, 5, 1000, 32, 4, 64, sizes='max', audio_per_song=5, klass='stress')
    add('stress: library 1000, all provisional bounds, shared', 1000, 5, 1000, 32, 4, 64, sizes='max', dedup='extensive', audio_per_song=5, klass='stress')
    for a in (16, 80, 126):
        add(f'supported limit: 64 songs at the confirmed bounds, {a} audio/song', 64, 6, 64, 12, 3, 16, sizes='rec_max', audio_per_song=a, klass='supported_limit')
    add('supported limit: library 1000, 512 timing songs, confirmed bounds', 1000, 5, 512, 12, 3, 16, sizes='rec_max', audio_per_song=5, klass='supported_limit')
    return rows


def recommend_grid(timing_songs_cap: int, retained_songs: int = 1000, cues: int = 5, audio_per_song: int = AUDIO_DIGESTS_PER_SONG,
                   catalog_target: int = 8 * MiB, full_setlist_share: float = 0.5) -> list:
    """Every (observations, candidates, revisions) combination that satisfies the stated criteria; criteria, not taste:
    C1 the catalog of `retained_songs` songs with `timing_songs_cap` timing songs at the bounds stays within `catalog_target`;
    C2 a Full backup of a 64-song setlist at the bounds uses at most `full_setlist_share` of the 8192-digest archive and receipt
    closure budget (minimal deduplication, `audio_per_song` audio digests per song)."""
    out = []
    for o in (8, 12, 16, 24, 32):
        for k in (2, 3, 4):
            for r in (4, 8, 12, 16, 24, 32, 64):
                row = workload_row('grid', retained_songs, cues, timing_songs_cap, o, k, r, sizes='rec_max', audio_per_song=audio_per_song)
                c1 = row['catalog_bytes'] <= catalog_target
                c2 = row['full_setlist_assets'] <= full_setlist_share * ASCH.MAX_ASSETS
                out.append({'obs': o, 'cand': k, 'rev': r, 'catalog_bytes': row['catalog_bytes'], 'c1_catalog': c1,
                            'full_setlist_assets': row['full_setlist_assets'], 'c2_backup': c2, 'ok': c1 and c2,
                            'timing_physical_bytes': row['timing_physical_bytes']})
    return out


# -- 6. further measured costs ------------------------------------------------------------------------------------------------------------
def validate_timing_section(timing: dict, objects: dict) -> int:
    """The strict structural check of the catalog `timing` section (model of the T2 validator): exact keys, digest syntax, every
    digest recorded in `objects` with category `timing`, records append-only ordered. Returns the number of records checked."""
    n = 0
    seen_rev = set()
    for sid, rec in timing['songs'].items():
        if set(rec) != {'observations', 'candidates', 'revisions', 'working'}:
            raise ValueError('timing record keys')
        for o in rec['observations']:
            assert set(o) == {'digest', 'run_id', 'seq'} and L.is_sha(o['digest']) and objects[o['digest']]['category'] == 'timing'
            n += 1
        for c in rec['candidates']:
            assert set(c) == {'candidate_id', 'digest', 'based_on', 'seq'} and L.is_sha(c['digest']) and objects[c['digest']]['category'] == 'timing'
            n += 1
        last = 0
        for v in rec['revisions']:
            assert set(v) == {'revision_id', 'index', 'revision_digest', 'profile_digest', 'seq', 'state', 'supersedes'}
            assert v['index'] == last + 1 and v['revision_id'] not in seen_rev and v['state'] in ('approved', 'retired')
            assert objects[v['revision_digest']]['category'] == 'timing' and objects[v['profile_digest']]['category'] == 'timing'
            last, n = v['index'], n + 1
            seen_rev.add(v['revision_id'])
    return n


def recovery_cost(songs: int, cues: int, reps: int = 3) -> dict:
    """The REAL time to open (and recover) a durable store of `songs` x `cues` retained assets: catalog read, strict decode, every
    object located and sized, derived roots, usage scan. Format 1 today: it is the floor the format 2 timing section adds to."""
    from tests.storerig import Rig
    from cue.store.store import AssetSource
    r = Rig()
    try:
        srcs = []
        for i in range(songs * cues):
            b = (hashlib.sha256(b'rc%d' % i).digest() * 100)[:2400]
            srcs.append(AssetSource(r.file(f'a{i}.wav', b), len(b), f'synthetic-{i}.wav', None))

        def edit(lib, new):
            for s in range(songs):
                cs = tuple(Cue(f's{s:04d}-c{c:02d}', f'Cue {c}', Termination.LEGACY,
                               (Layer(f's{s:04d}-c{c:02d}-l', new[s * cues + c].asset_id, 'A', Extent.FINITE),)) for c in range(cues))
                lib = Library(lib.assets, lib.songs + (Song(f's{s:04d}', f'Song {s}', (SongRevision('r1', cs),)),), lib.setlists)
            return lib
        r.store.commit_library(sources=srcs, edit=edit)
        _, t = timed(lambda: r.reopen(), reps)
        cat_bytes = os.path.getsize(os.path.join(r.root, 'catalog.json'))
        return {'songs': songs, 'assets': songs * cues, 'catalog_bytes': cat_bytes, 'open_and_recover': t}
    finally:
        r.cleanup()


def intent_size(digests: int) -> dict:
    it = S.Intent(L.new_id(), 'export', 1, 1, tuple(sorted(_h('i', i) for i in range(digests))))
    n = len(S.encode_intent(it, L.new_id()))
    return {'digests': digests, 'bytes': n, 'of_1MiB_read_cap': round(n / (1 << 20), 3)}


def environment() -> dict:
    def first(path, key):
        try:
            with open(path) as f:
                for line in f:
                    if line.startswith(key):
                        return line.split(':', 1)[1].strip()
        except OSError:
            return None
    fs = None
    try:
        import subprocess
        fs = subprocess.run(['df', '-T', tempfile.gettempdir()], capture_output=True, text=True).stdout.strip().splitlines()[-1].split()[:2]
    except Exception:
        pass
    return {'machine': platform.machine(), 'cpu': first('/proc/cpuinfo', 'model name') or first('/proc/cpuinfo', 'Hardware'), 'cores': os.cpu_count(), 'mem_total_kib': first('/proc/meminfo', 'MemTotal'),
            'python': sys.version.split()[0], 'platform': platform.platform(), 'tmp_filesystem': fs,
            'storage': 'devcontainer virtual disk; physical characteristics unknown (NOT the OptiPlex SSD; A21, A22 NOT RUN)'}


def timing_costs(songs: int, o: int, k: int, r: int, cues: int = 5) -> dict:
    """Catalog costs for `songs` timing-bearing songs at (o, k, r), with the production encoder for everything format 1 holds and
    the model validator for the timing section."""
    lib = make_library(songs, cues)
    doc = catalog_document(lib, [s.song_id for s in lib.songs], o, k, r)
    tmp = tempfile.mkdtemp(prefix='cue-t0-cat-')
    try:
        c = catalog_costs(doc, tmp)
        _, v = timed(lambda: validate_timing_section(doc['timing'], doc['objects']), 5)
        f1 = json.loads(S.encode_catalog(S.Catalog(store_id=doc['store_id'], generation=1, library=lib,
                                                   objects={a.digest.value: S.ObjectInfo(2000, 'created') for a in lib.assets})))
        _, d1 = timed(lambda: S.decode_catalog(f1, doc['store_id']), 3)
        c['timing_section_validate'] = v
        c['format1_part_production_decode'] = d1
        c['timing_records'] = validate_timing_section(doc['timing'], doc['objects'])
        return c
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run(quick: bool = False) -> dict:
    t0 = time.time()
    res = {'environment': environment(), 'methodology': {'repetitions': 'p50/p95/max over n runs per figure (n shown)', 'clock': 'time.perf_counter',
                                                         'files': 'real temporary files, real fsync, real rename', 'quick': quick},
           'code_limits': code_limits(), 'document_sizes': doc_size_table()}
    res['matrix'] = [{**r, 'verdict': verdict(r)} for r in matrix()]
    res['catalog_costs'] = {f'{s} songs, {o}/{k}/{r}': timing_costs(s, o, k, r) for s, o, k, r in
                            ((24, 16, 3, 6), (64, 32, 4, 64), (500, 12, 3, 16), (512, 12, 3, 16), (1000, 12, 3, 16))
                            if not quick or s <= 64}
    res['archive_cost'] = [archive_cost(n) for n in ((64, 256) if quick else (256, 1024, 4096, 8192, 8200))]
    res['receipt_cost'] = [receipt_cost(n) for n in (64, 1024, 8192)]
    res['intent_cost'] = [intent_size(n) for n in (64, 8192)]
    res['service_cycle'] = [service_cycle(*a) for a in ((4, 8),) if quick] or [service_cycle(*a) for a in ((8, 16), (32, 32), (64, 64))]
    res['recovery_cost'] = [recovery_cost(*a) for a in ((10, 4),)] if quick else [recovery_cost(*a) for a in ((24, 5), (250, 5), (1000, 5))]
    res['recommend_grid'] = {str(cap): recommend_grid(cap) for cap in ((512,) if quick else (256, 512, 1000))}
    from tests.prototypes import t0_viability as VB
    res['viability'] = {'boundary_workloads': VB.boundary_workloads(), 'manifest_model': VB.MANIFEST_MODEL,
                        'confirmed_bounds_closure': [VB.recommended_bounds_closure(a) for a in (16, 80, 126, 127, 150)],
                        'destination_allocation_model': {str(g): VB.destination_requirement([4500] * 4032, g) for g in (4096, 32 << 10, 128 << 10)},
                        'real_writer_manifest_check': [{k: v for k, v in {**VB.real_archive(a[0], a[1], a[2], reuse=ru, dup=dup), 'scopes': None}.items()
                                                        if k != 'scopes'}
                                                       for a, ru, dup in (((16, 8, 64), 1, 1), ((32, 8, 64), 1, 1), ((32, 8, 256), 1, 1),
                                                                          ((10, 20, 50), 4, 1), ((8, 8, 32), 1, 2), ((16, 8, 32), 2, 3), ((10, 12, 20), 1, 5))]}
    import resource
    res['process_peak_rss_kib'] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    res['elapsed_seconds'] = round(time.time() - t0, 1)
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--quick', action='store_true')
    ap.add_argument('--json')
    a = ap.parse_args(argv)
    res = run(a.quick)
    if a.json:
        with open(a.json, 'w') as f:
            json.dump(res, f, indent=1, sort_keys=True, default=str)
            f.write('\n')
    print(json.dumps({k: v for k, v in res.items() if k not in ('recommend_grid', 'matrix')}, indent=1, default=str)[:6000])
    return 0


if __name__ == '__main__':
    sys.exit(main())
