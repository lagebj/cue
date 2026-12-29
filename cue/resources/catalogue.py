"""The machine-readable creative resource catalogue: strict loading and validation of `resources/catalogue/*.yaml` (ADR 0045, owner decisions CR-01
to CR-08).

Two kinds of entry, never conflated: a PROVIDER PACKAGE is an acquisition and installation unit (stored once); a SOUND SOURCE is one selectable
musical capability a package provides. Documented upstream facts are kept apart from proposed Cue settings. A fact nobody has verified is the
literal `unknown` (never a guess). Nothing here is evidence that anything is installed, licensed, supported or qualified."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass

import yaml

UNKNOWN = 'unknown'
SCHEMA = 1
CATALOGUE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'resources', 'catalogue')

ID = re.compile(r'[a-z0-9][a-z0-9._-]{0,95}')
URL = re.compile(r'https://[^\s]+')
SHA256 = re.compile(r'[0-9a-f]{64}')

RESOURCE_KINDS = ('sfz', 'sf2', 'sf3', 'wav', 'flac', 'dspreset', 'dslibrary', 'kontakt_library', 'plugin_profile', 'native_synthesis',
                  'physical_model', 'preset_collection', 'mixed', UNKNOWN)
# how an eligible package would be obtained (CR-02, CR-03): direct acquisition needs no human; the others need an operator on a preparation host
ROUTES = ('official_direct_archive', 'official_versioned_archive', 'operator_assisted_checkout', 'manual_acquisition', 'unresolved')
DIRECT_ROUTES = ('official_direct_archive', 'official_versioned_archive')
# the licence facts are separate (CR-03): commercial-use permission implies none of the others
PERMISSIONS = ('claimed_permitted', 'claimed_restricted', 'claimed_not_permitted', 'unverified')
LICENCE_FACTS = ('commercial_use', 'redistribution', 'shared_use', 'modification', 'model_training')
TONAL = ('tonal', 'non_tonal', 'mixed', UNKNOWN)
CAPABILITY_FIELDS = ('note_range', 'articulations', 'tuning', 'stereo', 'dynamics', 'controllers', 'round_robins', 'sustain_release', 'loop',
                     'tempo', 'polyphony')
FAMILIES = ('acoustic_piano', 'felt_piano', 'processed_piano', 'strings', 'cello_bass', 'brass', 'woodwind_reed', 'harp_plucked', 'organ_harmonium',
            'choir_voice', 'organic_drone', 'sampled_synth', 'analogue_synth', 'ambient_texture', 'industrial_mechanical', 'environmental',
            'resonant_percussion', 'tuned_percussion', 'drums_percussion', 'rhythmic_pulse', 'rhythmic_loop', 'native_synthesis',
            'physical_modelling', 'sound_design_one_shots', 'world_folk_instrument', 'other')
ARCHIVE_TYPES = ('zip', 'tar', 'tar.gz', '7z', 'rar', 'sfz_folder', 'single_file', 'dspreset_bundle', 'installer_exe', 'manual', UNKNOWN)


class CatalogueError(Exception):
    def __init__(self, problems):
        self.problems = list(problems)
        super().__init__('; '.join(self.problems[:8]))


@dataclass(frozen=True)
class Catalogue:
    packages: dict            # package_id -> package document
    sources: dict             # source_id -> source document (each carries `package_id`)
    engines: dict             # candidate id -> engine/renderer candidate document
    profiles: dict            # creative profile id -> document
    completeness: tuple       # ({'section', 'name', 'kind', 'id'}, ...) mapping every concrete entry of the owner catalogue to a structured entry
    qualification_tasks: tuple

    def sources_of(self, package_id: str) -> list:
        return [s for s in self.sources.values() if s['package_id'] == package_id]


def _is_text(v, lo=1, hi=2000) -> bool:
    return isinstance(v, str) and lo <= len(v) <= hi and v == v.strip()


def _known_or_text(v) -> bool:
    return v == UNKNOWN or _is_text(v, 1, 4000) or isinstance(v, (int, float, bool, list, dict))


def _check_package(p, where, out) -> None:
    need = ('package_id', 'section', 'display_name', 'summary', 'publisher', 'upstream_names', 'resource_kind', 'engine', 'acquisition', 'licence',
            'install', 'sources')
    if not isinstance(p, dict) or set(p) - set(need) - {'notes'} or set(need) - set(p):
        out.append(f'{where}: a package has exactly the fields {need} (and optional notes)')
        return
    if not (isinstance(p['package_id'], str) and ID.fullmatch(p['package_id'])):
        out.append(f'{where}: invalid package_id')
    for k in ('section', 'display_name', 'summary', 'publisher'):
        if not _is_text(p[k], 1, 600):
            out.append(f'{where}: {k} must be plain text')
    if not (isinstance(p['upstream_names'], list) and p['upstream_names'] and all(_is_text(x, 1, 200) for x in p['upstream_names'])):
        out.append(f'{where}: upstream_names must list the original names (provenance and search aliases)')
    if p['resource_kind'] not in RESOURCE_KINDS:
        out.append(f'{where}: resource_kind {p["resource_kind"]!r} is not one of {RESOURCE_KINDS}')
    e = p['engine']
    if not (isinstance(e, dict) and set(e) == {'candidates', 'selected', 'note'} and isinstance(e['candidates'], list)
            and all(_is_text(x, 1, 100) for x in e['candidates']) and e['selected'] is None and _is_text(e['note'], 1, 1200)):
        out.append(f'{where}: engine = {{candidates: [...], selected: null, note}} (no engine is selected by the catalogue)')
    a = p['acquisition']
    akeys = {'route', 'unattended', 'official_page', 'artifact_url', 'version', 'expected_digest', 'instructions'}
    if not (isinstance(a, dict) and set(a) == akeys):
        out.append(f'{where}: acquisition has exactly {sorted(akeys)}')
    else:
        if a['route'] not in ROUTES:
            out.append(f'{where}: acquisition.route must be one of {ROUTES}')
        if type(a['unattended']) is not bool or (a['unattended'] and a['route'] not in DIRECT_ROUTES):
            out.append(f'{where}: only a direct official archive may be unattended; anything needing an operator is not')
        for k in ('official_page', 'artifact_url'):
            if a[k] is not None and not (isinstance(a[k], str) and URL.fullmatch(a[k])):
                out.append(f'{where}: acquisition.{k} must be an https URL or null')
        if a['route'] in DIRECT_ROUTES and not a['artifact_url']:
            out.append(f'{where}: a direct route needs a published artifact URL')
        if a['route'] == 'unresolved' and a['unattended']:
            out.append(f'{where}: an unresolved source is not acquirable')
        if a['version'] is not None and not _is_text(a['version'], 1, 100):
            out.append(f'{where}: acquisition.version must be text or null')
        if a['expected_digest'] is not None and not (isinstance(a['expected_digest'], str) and SHA256.fullmatch(a['expected_digest'])):
            out.append(f'{where}: expected_digest is a publisher sha256 or null (a locally derived digest is never recorded here)')
        if not _is_text(a['instructions'], 1, 4000):
            out.append(f'{where}: acquisition.instructions are required')
        if a['artifact_url'] and re.search(r'[?&](token|sig|signature|expires|x-amz-[a-z-]+)=', a['artifact_url'], re.I):
            out.append(f'{where}: a temporary signed or session URL is never a permanent source')
    lc = p['licence']
    lkeys = {'claimed', 'evidence_url', 'attribution', *LICENCE_FACTS, 'verified_for_exact_artifact', 'notes'}
    if not (isinstance(lc, dict) and set(lc) == lkeys):
        out.append(f'{where}: licence has exactly {sorted(lkeys)}')
    else:
        if not _is_text(lc['claimed'], 1, 200):
            out.append(f'{where}: licence.claimed')
        if lc['evidence_url'] is not None and not (isinstance(lc['evidence_url'], str) and URL.fullmatch(lc['evidence_url'])):
            out.append(f'{where}: licence.evidence_url must be an https URL or null')
        for k in LICENCE_FACTS:
            if lc[k] not in PERMISSIONS:
                out.append(f'{where}: licence.{k} must be one of {PERMISSIONS}')
        if lc['verified_for_exact_artifact'] is not False:
            out.append(f'{where}: no exact artifact has been verified by catalogue authoring; verification is recorded in the runtime state')
        if lc['attribution'] is not None and not _is_text(lc['attribution'], 1, 800):
            out.append(f'{where}: licence.attribution')
        if not _is_text(lc['notes'], 1, 2000):
            out.append(f'{where}: licence.notes')
    i = p['install']
    if not (isinstance(i, dict) and set(i) == {'archive_type', 'expected_bytes', 'notes'} and i['archive_type'] in ARCHIVE_TYPES
            and (i['expected_bytes'] is None or (type(i['expected_bytes']) is int and i['expected_bytes'] > 0)) and _is_text(i['notes'], 1, 2000)):
        out.append(f'{where}: install = {{archive_type in {ARCHIVE_TYPES}, expected_bytes: null|int, notes}}')
    if not (isinstance(p['sources'], list) and p['sources']):
        out.append(f'{where}: a package provides at least one sound source')


def _check_source(s, where, out) -> None:
    need = ('source_id', 'display_name', 'summary', 'upstream_names', 'family', 'tonal', 'character', 'roles', 'recommended_use', 'avoid_when',
            'registers', 'density', 'capabilities', 'defaults')
    if not isinstance(s, dict) or set(s) - set(need) - {'notes'} or set(need) - set(s):
        out.append(f'{where}: a sound source has exactly the fields {need} (and optional notes)')
        return
    if not (isinstance(s['source_id'], str) and ID.fullmatch(s['source_id'])):
        out.append(f'{where}: invalid source_id')
    for k in ('display_name', 'summary'):
        if not _is_text(s[k], 1, 300):
            out.append(f'{where}: {k} must be a meaningful plain-text label')
    if not (isinstance(s['upstream_names'], list) and s['upstream_names'] and all(_is_text(x, 1, 200) for x in s['upstream_names'])):
        out.append(f'{where}: upstream_names (provenance, aliases) are required')
    if s['display_name'] in s['upstream_names']:
        out.append(f'{where}: the display name must explain the sound, not merely repeat the upstream name')
    if s['family'] not in FAMILIES:
        out.append(f'{where}: family {s["family"]!r} is not one of the controlled families')
    if s['tonal'] not in TONAL:
        out.append(f'{where}: tonal must be one of {TONAL}')
    for k in ('character', 'roles'):
        if not (isinstance(s[k], list) and s[k] and all(isinstance(x, str) and re.fullmatch(r'[a-z][a-z0-9_]{0,40}', x) for x in s[k])):
            out.append(f'{where}: {k} are controlled lowercase tags')
    for k in ('recommended_use', 'avoid_when', 'registers', 'density'):
        if not (s[k] == UNKNOWN or _is_text(s[k], 1, 1500)):
            out.append(f'{where}: {k} is text or the literal "unknown"')
    c = s['capabilities']
    if not (isinstance(c, dict) and set(c) == set(CAPABILITY_FIELDS)):
        out.append(f'{where}: capabilities has exactly {CAPABILITY_FIELDS} (each a documented fact or the literal "unknown")')
    elif not all(_known_or_text(v) for v in c.values()):
        out.append(f'{where}: a capability is not a fact or "unknown"')
    d = s['defaults']
    if d is not None and not (isinstance(d, dict) and set(d) == {'status', 'proposal'} and d['status'] == 'proposal' and _is_text(d['proposal'], 1, 1500)):
        out.append(f'{where}: defaults are null or a labelled proposal {{status: proposal, proposal: text}}, never a documented upstream fact')


def _check_completeness(rows, packages, sources, engines, profiles, out) -> None:
    ids = set(packages) | set(sources) | set(engines) | set(profiles)
    seen = set()
    for n, r in enumerate(rows):
        w = f'completeness[{n}]'
        if not (isinstance(r, dict) and set(r) == {'section', 'name', 'kind', 'id', 'note'} and _is_text(r['section'], 1, 40)
                and _is_text(r['name'], 1, 300) and r['kind'] in ('package', 'source', 'engine', 'profile', 'reference', 'excluded')
                and (r['id'] is None or isinstance(r['id'], str)) and (r['note'] is None or _is_text(r['note'], 1, 600))):
            out.append(f'{w}: invalid row')
            continue
        key = (r['section'], r['name'])
        if key in seen:
            out.append(f'{w}: {key} is mapped twice')
        seen.add(key)
        if r['kind'] in ('package', 'source', 'engine', 'profile') and r['id'] not in ids:
            out.append(f'{w}: {r["name"]!r} maps to {r["id"]!r}, which is not a structured entry')
        if r['kind'] in ('reference', 'excluded') and not r['note']:
            out.append(f'{w}: a reference or an exclusion states why')


def validate(doc: dict) -> list:
    """All problems of an assembled catalogue document `{packages, engines, profiles, completeness, qualification_tasks}`; [] when valid."""
    out: list = []
    pk, srcs = {}, {}
    for n, p in enumerate(doc.get('packages') or []):
        where = f'packages[{n}]'
        _check_package(p, where, out)
        if not isinstance(p, dict) or not isinstance(p.get('package_id'), str):
            continue
        if p['package_id'] in pk:
            out.append(f'{where}: duplicate package {p["package_id"]}')
        pk[p['package_id']] = p
        for m, s in enumerate(p.get('sources') or []):
            sw = f'{p["package_id"]}.sources[{m}]'
            _check_source(s, sw, out)
            if isinstance(s, dict) and isinstance(s.get('source_id'), str):
                if s['source_id'] in srcs:
                    out.append(f'{sw}: duplicate source {s["source_id"]}')
                if not s['source_id'].startswith(p['package_id'] + '.'):
                    out.append(f'{sw}: a source id is namespaced by its package')
                srcs[s['source_id']] = {**s, 'package_id': p['package_id']}
    eng = {}
    for n, e in enumerate(doc.get('engines') or []):
        if not (isinstance(e, dict) and set(e) == {'engine_id', 'display_name', 'formats', 'status', 'notes', 'section'} and isinstance(e['engine_id'], str)
                and ID.fullmatch(e['engine_id']) and e['status'] in ('investigation_candidate', 'compatibility_candidate', 'native_candidate', 'rejected_as_requirement')
                and isinstance(e['formats'], list) and _is_text(e['notes'], 1, 3000) and _is_text(e['section'], 1, 40)
                and _is_text(e['display_name'], 1, 200)):
            out.append(f'engines[{n}]: invalid engine candidate (no catalogue entry accepts an engine)')
            continue
        eng[e['engine_id']] = e
    prof = {}
    for n, e in enumerate(doc.get('profiles') or []):
        if not (isinstance(e, dict) and set(e) == {'profile_id', 'display_name', 'summary', 'proposed_sources', 'parameters', 'section', 'version'}
                and isinstance(e['profile_id'], str) and ID.fullmatch(e['profile_id']) and _is_text(e['summary'], 1, 1500)
                and isinstance(e['proposed_sources'], list) and e['version'] == 1 and _is_text(e['section'], 1, 40) and _is_text(e['display_name'], 1, 200)
                and isinstance(e['parameters'], dict)):
            out.append(f'profiles[{n}]: invalid creative profile')
            continue
        for sid in e['proposed_sources']:
            if sid not in srcs:
                out.append(f'profiles[{n}]: references an unknown sound source {sid!r}')
        text = yaml.safe_dump(e['parameters'])
        if re.search(r'\b(key|bpm|tempo)\s*[:=]\s*[\"\']?(C\s*major|\d{2,3})', text, re.I):
            out.append(f'profiles[{n}]: a profile never hardcodes a key or a BPM')
        prof[e['profile_id']] = e
    _check_completeness(doc.get('completeness') or [], pk, srcs, eng, prof, out)
    tasks = doc.get('qualification_tasks') or []
    if not all(isinstance(t, dict) and set(t) == {'task_id', 'summary', 'applies_to'} and _is_text(t['summary'], 1, 1000) for t in tasks):
        out.append('qualification_tasks: invalid')
    return out


def _load_yaml(path):
    with open(path, encoding='utf-8') as f:
        return yaml.safe_load(f) or {}


def assemble(directory: str = CATALOGUE_DIR) -> dict:
    """Merge every `*.yaml` of the catalogue directory (sorted by name) into one document. Unknown top-level keys are an error."""
    doc = {'packages': [], 'engines': [], 'profiles': [], 'completeness': [], 'qualification_tasks': []}
    problems = []
    for name in sorted(os.listdir(directory)):
        if not name.endswith('.yaml'):
            continue
        d = _load_yaml(os.path.join(directory, name))
        if d.get('schema') != SCHEMA:
            problems.append(f'{name}: schema must be {SCHEMA}')
        for k, v in d.items():
            if k == 'schema':
                continue
            if k not in doc:
                problems.append(f'{name}: unknown top-level key {k!r}')
            elif isinstance(v, list):
                doc[k].extend(v)
            else:
                problems.append(f'{name}: {k} must be a list')
    if problems:
        raise CatalogueError(problems)
    return doc


def load(directory: str = CATALOGUE_DIR) -> Catalogue:
    doc = assemble(directory)
    problems = validate(doc)
    if problems:
        raise CatalogueError(problems)
    packages = {p['package_id']: p for p in doc['packages']}
    sources = {s['source_id']: {**s, 'package_id': p['package_id']} for p in doc['packages'] for s in p['sources']}
    return Catalogue(packages, sources, {e['engine_id']: e for e in doc['engines']}, {e['profile_id']: e for e in doc['profiles']},
                     tuple(doc['completeness']), tuple(doc['qualification_tasks']))


def counts(cat: Catalogue) -> dict:
    """Facts computed from the catalogue DATA (never asserted): everything a report may state about it."""
    pk = cat.packages.values()
    return {
        'packages': len(cat.packages), 'sources': len(cat.sources), 'engine_candidates': len(cat.engines), 'creative_profiles': len(cat.profiles),
        'direct_acquisition_packages': sum(1 for p in pk if p['acquisition']['route'] in DIRECT_ROUTES),
        'operator_assisted_packages': sum(1 for p in pk if p['acquisition']['route'] == 'operator_assisted_checkout'),
        'manual_acquisition_packages': sum(1 for p in pk if p['acquisition']['route'] == 'manual_acquisition'),
        'unresolved_packages': sum(1 for p in pk if p['acquisition']['route'] == 'unresolved'),
        'resource_kinds': dict(sorted({k: sum(1 for p in pk if p['resource_kind'] == k) for k in {p['resource_kind'] for p in pk}}.items())),
        'licence_declared_not_verified': sum(1 for p in pk if not p['licence']['verified_for_exact_artifact']),
        'licence_verified_for_exact_artifact': sum(1 for p in pk if p['licence']['verified_for_exact_artifact']),
        'completeness_rows': len(cat.completeness),
        'completeness_by_kind': dict(sorted({k: sum(1 for r in cat.completeness if r['kind'] == k) for k in {r['kind'] for r in cat.completeness}}.items())),
        'qualification_tasks': len(cat.qualification_tasks),
    }


def _main(argv) -> int:
    """`python3 -m cue.resources.catalogue [file.yaml ...]`: validate the given catalogue files together (default: the whole catalogue) and report counts."""
    import json
    import sys
    paths = argv or [os.path.join(CATALOGUE_DIR, n) for n in sorted(os.listdir(CATALOGUE_DIR)) if n.endswith('.yaml')]
    doc = {'packages': [], 'engines': [], 'profiles': [], 'completeness': [], 'qualification_tasks': []}
    for p in paths:
        d = _load_yaml(p)
        for k, v in d.items():
            if k != 'schema':
                doc.setdefault(k, []).extend(v)
    problems = validate(doc)
    for p in problems:
        print('PROBLEM', p)
    print(json.dumps({'files': len(paths), 'packages': len(doc['packages']), 'sources': sum(len(p.get('sources') or []) for p in doc['packages']),
                      'completeness_rows': len(doc['completeness']), 'problems': len(problems)}))
    return 1 if problems else 0


if __name__ == '__main__':
    import sys
    sys.exit(_main(sys.argv[1:]))
