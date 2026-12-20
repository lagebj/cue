"""Golden scenarios that pin the Android presentation implementation to the Python reference (cue.presentation).

The reference runs every scenario here with StatusLink(same_host=False) (a remote display shares no clock) and
records what it decides. tests/fixtures/display/parity.json is that record; the Android unit tests replay the same
inputs through the Java implementation and must reach the same link, headline, level, note, age, issues and setlist
lines. Regenerate deliberately: CUE_UPDATE_FIXTURES=1 python3 -m unittest tests.test_display_parity
"""
import copy
import json
import os

from cue import presentation as pr

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(ROOT, 'tests', 'fixtures', 'status')
BASE = 'state_playing'
BOGUS_OBJECT = {'x': 1}
VALID_OUTCOME = {'result': 'failed', 'ok': False, 'detail': 'd', 'previous_setlist_retained': True}


def fixture_names():
    return sorted(f[:-5] for f in os.listdir(FIXTURES) if f.endswith('.json'))


def load(name):
    with open(os.path.join(FIXTURES, name + '.json'), 'rb') as f:
        return f.read()


def apply_patch(tree, patch):
    for op, path, *value in patch:
        keys = path.split('.')
        node = tree
        for k in keys[:-1]:
            node = node.get(k) if isinstance(node, dict) else None
        if not isinstance(node, dict):
            continue
        if op == 'del':
            node.pop(keys[-1], None)
        else:
            node[keys[-1]] = copy.deepcopy(value[0])
    return tree


def build(inp: dict, last: bytes | None) -> bytes | None:
    """The bytes an input stands for (None: no file). The Java test harness implements the same recipe."""
    if 'fixture' in inp:
        return load(inp['fixture'])
    if 'base' in inp:
        tree = json.loads(load(inp['base']))
        apply_patch(tree, inp.get('patch', []))
        if 'seq' in inp:
            tree['seq'] = inp['seq']
        if 'instance' in inp:
            tree['app']['instance'] = inp['instance']
        return json.dumps(tree, ensure_ascii=True).encode('ascii')
    if 'raw' in inp:
        return inp['raw'].encode('utf-8')
    if 'raw_hex' in inp:
        return bytes.fromhex(inp['raw_hex'])
    if 'oversize' in inp:
        return b'{' + b' ' * inp['oversize'] + b'}'
    if 'none' in inp:
        return None
    if 'dup' in inp:
        return last
    raise ValueError(inp)


def summary(view: pr.View) -> dict:
    p = view.payload
    return {'link': view.link, 'headline': view.assessment.headline, 'level': view.assessment.level, 'note': view.note,
            'age': None if view.age is None else round(view.age, 3),
            'issues': [[i.severity, i.area, i.text] for i in view.assessment.issues],
            'payload': None if p is None else {'instance': p['app']['instance'], 'seq': p['seq'], 'state': p['playback']['state']},
            'setlist': None if p is None else pr.setlist_status(p)}


class Scenario:
    def __init__(self, name):
        self.name, self.steps = name, []
        self.link = pr.StatusLink(same_host=False)
        self.last = None

    def at(self, t, **inp):
        raw = build(inp, self.last)
        if 'dup' not in inp:
            self.last = raw
        self.steps.append({'at': t, 'input': inp, 'expect': summary(self.link.update(raw, t))})
        return self

    def done(self):
        return {'name': self.name, 'steps': self.steps}


def leaf_paths(spec=pr._SPEC, prefix=()):
    for key, rule in spec.items():
        if key == '_nullable':
            continue
        if isinstance(rule, dict):
            yield prefix + (key,), None, rule
            yield from leaf_paths(rule, prefix + (key,))
        else:
            yield prefix + (key,), rule, None


def scenarios() -> list[dict]:
    out = []
    for name in fixture_names():           # every real fixture: live, still live at exactly 2.0 s, stale after
        out.append(Scenario(f'fixture {name}').at(0.0, fixture=name).at(1.0, dup=True).at(2.0, dup=True).at(2.25, dup=True).done())
    out.append(Scenario('no file at all').at(0.0, none=True).at(5.0, none=True).done())
    out.append(Scenario('file disappears after being live').at(0.0, fixture='state_ready').at(1.0, none=True).at(2.5, none=True).done())
    out.append(Scenario('reordered and duplicate messages never replace newer state')
               .at(0.0, base='state_ready', seq=10).at(0.25, base='state_playing', seq=11)
               .at(0.5, base='state_ready', seq=10).at(0.75, base='state_ready', seq=11).at(1.0, base='state_ready', seq=9).done())
    out.append(Scenario('duplicates do not refresh freshness')
               .at(0.0, base='state_ready', seq=5).at(1.0, base='state_ready', seq=5).at(2.0, base='state_ready', seq=5)
               .at(2.5, base='state_ready', seq=5).at(2.75, base='state_ready', seq=6).done())
    out.append(Scenario('a new instance is adopted at once even with a lower sequence')
               .at(0.0, base='state_playing', seq=50, instance='a' * 32).at(0.25, base='state_ready', seq=1, instance='b' * 32)
               .at(0.5, base='state_playing', seq=40, instance='a' * 32).done())
    out.append(Scenario('malformed message invalidates until a strictly newer sequence')
               .at(0.0, base='state_ready', seq=5).at(0.25, raw='{"schema": "cue.status", nope')
               .at(0.5, base='state_ready', seq=5).at(0.6, base='state_ready', seq=4).at(0.75, base='state_ready', seq=6).done())
    out.append(Scenario('malformed first then valid').at(0.0, raw='[]').at(0.25, base='state_ready', seq=1).done())
    out.append(Scenario('shutting down is final and never ready').at(0.0, fixture='shutdown').at(5.0, dup=True).done())
    out.append(Scenario('initialising then operational')
               .at(0.0, fixture='startup').at(0.25, base='state_ready', seq=43).done())
    specials = {
        'not json': {'raw': 'hello'}, 'empty': {'raw': ''}, 'bad utf8': {'raw_hex': 'ff7b7d'},
        'oversize': {'oversize': 40000}, 'at the size limit is parsed': {'oversize': 100},
        'nan': {'raw': '{"schema": "cue.status", "schema_version": 1, "x": NaN}'},
        'infinity': {'raw': '{"schema": "cue.status", "schema_version": 1, "x": -Infinity}'},
        'trailing comma': {'raw': '{"schema": "cue.status", "schema_version": 1,}'},
        'deep nesting': {'raw': '[' * 20000},
        'wrong schema': {'raw': '{"schema": "other", "schema_version": 1}'},
        'schema is a number': {'raw': '{"schema": 1, "schema_version": 1}'},
        'no version': {'raw': '{"schema": "cue.status"}'},
        'boolean version': {'raw': '{"schema": "cue.status", "schema_version": true}'},
        'float version': {'raw': '{"schema": "cue.status", "schema_version": 1.0}'},
        'future version': {'raw': '{"schema": "cue.status", "schema_version": 2}'},
        'huge version': {'raw': '{"schema": "cue.status", "schema_version": 1' + '0' * 400 + '}'},
        'version zero': {'raw': '{"schema": "cue.status", "schema_version": 0}'},
        'bom': {'raw_hex': 'efbbbf7b7d'},
    }
    for name, inp in specials.items():
        out.append(Scenario(f'special {name}').at(0.0, **inp).done())
    huge = json.dumps(json.loads(load(BASE))).replace('"progress": 0.4', '"progress": 1' + '0' * 400)
    for name, text in {'integer beyond float range': huge,
                       'exponent beyond float range': json.dumps(json.loads(load(BASE))).replace('"progress": 0.4', '"progress": 1e999'),
                       'boolean is not a number': json.dumps(json.loads(load(BASE))).replace('"seq": 42', '"seq": true'),
                       'float is not an integer': json.dumps(json.loads(load(BASE))).replace('"seq": 42', '"seq": 42.0'),
                       'negative zero': json.dumps(json.loads(load(BASE))).replace('"seq": 42', '"seq": -0'),
                       'duplicate keys: the last wins': json.dumps(json.loads(load(BASE))).replace('"seq": 42', '"seq": 1, "seq": 43'),
                       'unknown fields are ignored': json.dumps(json.loads(load(BASE))).replace('"seq": 42', '"seq": 42, "future": {"a": [1, 2e999]}'),
                       }.items():
        out.append(Scenario(f'raw {name}').at(0.0, raw=text).done())
    # every field of the contract: absent, wrongly typed, out of range
    for path, rule, nested in leaf_paths():
        dotted = '.'.join(path)
        sc = Scenario(f'field {dotted}')
        pre = [['set', 'import.last_outcome', VALID_OUTCOME]] if dotted.startswith('import.last_outcome.') else []
        sc.at(0.0, base=BASE, patch=pre + [['del', dotted]])
        sc.at(0.25, base=BASE, patch=pre + [['set', dotted, BOGUS_OBJECT]], seq=44)
        if nested is not None:
            sc.at(0.5, base=BASE, patch=pre + [['set', dotted, 5]], seq=45)
        out.append(sc.done())
    enums = {'playback.state': 'bogus', 'import.state': 'bogus', 'audio.state': 'bogus', 'controller.state': 'bogus',
             'setlist.origin': 'bogus', 'app.lifecycle': 'bogus', 'playback.position': 99, 'playback.progress': 1.5,
             'playback.duration': -1, 'seq': -1, 'mono': -1, 'heartbeat_interval': 0, 'setlist.warnings': ['x'] * 65,
             'playback.filename': 'x' * 1025, 'app.instance': '', 'playback.total': 1000001, 'playback.session': 2 ** 53 + 1}
    for dotted, value in enums.items():
        out.append(Scenario(f'value {dotted}={json.dumps(value)[:20]}').at(0.0, base=BASE, patch=[['set', dotted, value]]).done())
    out.append(Scenario('text at exactly the limit is valid').at(0.0, base=BASE, patch=[['set', 'playback.filename', 'x' * 1024]]).done())
    out.append(Scenario('astral characters count once').at(0.0, base=BASE, patch=[['set', 'playback.filename', '\U0001F3B5' * 1024]]).done())
    # operational readiness and warnings
    sem = {
        'controller down': [['set', 'controller.configured', True], ['set', 'controller.available', False], ['set', 'controller.state', 'permission_denied']],
        'controller searching no detail': [['set', 'controller.configured', True], ['set', 'controller.available', False], ['set', 'controller.state', 'searching'], ['set', 'controller.detail', None]],
        'audio missing': [['set', 'audio.missing', True], ['set', 'audio.state', 'unavailable']],
        'audio ambiguous': [['set', 'audio.ambiguous', True], ['set', 'audio.state', 'ambiguous']],
        'audio unknown': [['set', 'audio.state', 'unknown']],
        'audio null output': [['set', 'audio.null_output', True]],
        'audio indeterminate while playing': [['set', 'audio.indeterminate', True], ['set', 'audio.missing', True], ['set', 'audio.state', 'unavailable']],
        'import failed retained': [['set', 'import.last_outcome', {'result': 'failed', 'ok': False, 'detail': 'bad file', 'previous_setlist_retained': True}]],
        'import failed not retained': [['set', 'import.last_outcome', {'result': 'empty', 'ok': False, 'detail': None, 'previous_setlist_retained': False}]],
        'import ok': [['set', 'import.last_outcome', {'result': 'activated', 'ok': True, 'detail': None, 'previous_setlist_retained': False}]],
        'import pending and in progress': [['set', 'import.pending', True], ['set', 'import.in_progress', True], ['set', 'import.phase', 'copying']],
        'import in progress no phase': [['set', 'import.in_progress', True], ['set', 'import.phase', None]],
        'import warnings and errors duplicated': [['set', 'import.warnings', ['w1', 'w1']], ['set', 'import.errors', ['e1']], ['set', 'setlist.warnings', ['w1']]],
        'storage warning': [['set', 'storage.warnings', ['cleanup removed an old generation']]],
        'setlist cache unconfirmed': [['set', 'setlist.origin', 'cache'], ['set', 'setlist.confirmed_this_session', False]],
        'setlist development source': [['set', 'setlist.origin', 'development_source']],
        'setlist invalid': [['set', 'setlist.valid', False]],
        'engine error': [['set', 'playback.state', 'error'], ['set', 'playback.error', 'playback failed (see the journal)']],
        'engine error no text': [['set', 'playback.state', 'error'], ['set', 'playback.error', None]],
        'engine complete': [['set', 'playback.state', 'complete'], ['set', 'playback.armed', False]],
        'engine ready': [['set', 'playback.state', 'ready'], ['set', 'playback.armed', True]],
        'engine stopping': [['set', 'playback.state', 'stopping']],
        'engine empty': [['set', 'playback.state', 'empty'], ['set', 'playback.position', None]],
        'multiple at once': [['set', 'audio.missing', True], ['set', 'controller.configured', True], ['set', 'controller.available', False],
                             ['set', 'storage.warnings', ['s']], ['set', 'playback.state', 'ready']],
    }
    for name, patch in sem.items():
        out.append(Scenario(f'readiness {name}').at(0.0, base=BASE, patch=patch).at(2.5, dup=True).done())
    return out


def document() -> dict:
    return {'stale_after': pr.STALE_AFTER, 'max_bytes': pr.MAX_BYTES, 'scenarios': scenarios()}
