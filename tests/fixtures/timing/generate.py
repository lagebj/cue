"""Regenerates the golden timing vectors of V4T T1 (docs/TIMING-DOCUMENTS.md section 10). Deterministic: no clock, no randomness.

    python3 -I tests/fixtures/timing/generate.py --out <directory>

The committed files are a long-lived compatibility contract: any later reader, in any language, must decode these exact bytes to the
documented meaning and hash them to the digests in MANIFEST.json. Changing a committed vector is a format change (a new schema),
never a fixture update."""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, ROOT)

from cue.domain import timing as T            # noqa: E402
from tests import timingrig as R              # noqa: E402

FILES = {T.OBSERVATION: 'observation.json', T.CANDIDATE: 'candidate.json', T.PROFILE: 'profile.json', T.REVISION: 'revision.json'}
PASSAGE_ONLY = {T.OBSERVATION: 'observation-passage-only.json', T.CANDIDATE: 'candidate-passage-only.json',
                T.PROFILE: 'profile-passage-only.json', T.REVISION: 'revision-passage-only.json'}


def vectors():
    docs = R.all_documents()
    lib = R.library()
    structure = T.song_revision_structure(lib, 'alpha', 'r1')
    desc = T.canonical_json(T.structure_description(lib.song('alpha').revision('r1'), {a.asset_id: a.digest for a in lib.assets}))
    files = {FILES[k]: T.encode_document(d) for k, d in docs.items()}
    files['structure.json'] = desc
    only = {PASSAGE_ONLY[k]: T.encode_document(d) for k, d in R.passage_only_documents().items()}
    files.update(only)
    manifest = {'schema': 1, 'documents': {FILES[k]: {'kind': k, 'bytes': len(files[FILES[k]]), 'sha256': T.content_digest(files[FILES[k]])}
                                           for k in T.KINDS},
                'structure': {'file': 'structure.json', 'version': T.STRUCTURE_IDENTITY_VERSION, 'bytes': len(desc),
                              'sha256': structure.digest, 'cue_count': structure.cue_count}}
    manifest['passage_only'] = {PASSAGE_ONLY[k]: {'kind': k, 'bytes': len(only[PASSAGE_ONLY[k]]), 'sha256': T.content_digest(only[PASSAGE_ONLY[k]])}
                                for k in T.KINDS}
    files['MANIFEST.json'] = (json.dumps(manifest, sort_keys=True, indent=1) + '\n').encode()
    return files


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True)
    out = ap.parse_args().out
    os.makedirs(out, exist_ok=True)
    for name, data in vectors().items():
        with open(os.path.join(out, name), 'wb') as f:
            f.write(data)
