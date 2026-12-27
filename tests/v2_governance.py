"""Lifecycle-aware governance checks for the V2 documents, ADRs and scenarios (stdlib only).

Every function takes a repository root so that tests can run it against a temporary fixture tree. Nothing
here hardcodes how many ADRs exist, which numbers are V2, or which decisions are accepted.
"""
import glob
import importlib
import os
import re

from tests import gherkin

ADR_STATUSES = ('proposed', 'accepted', 'rejected', 'deprecated', 'superseded')
LIFECYCLE = ('implemented', 'planned', 'proposed')
CLASSES = ('experimental', 'hardware')          # independent classifications
STATUSES = LIFECYCLE + CLASSES
TAG_PREFIXES = ('@status:', '@spec:', '@decision:', '@adr:', '@test:', '@requires-hardware')
INACTIVE = ('rejected', 'deprecated', 'superseded')


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def adrs(root):
    """Return ({number: record}, problems)."""
    recs, problems = {}, []
    for path in sorted(glob.glob(os.path.join(root, 'docs', 'adr', '*.md'))):
        base = os.path.basename(path)
        m = re.match(r'(\d{4})-.+\.md$', base)
        if not m:
            problems.append(f'{base}: ADR filename must start with a four digit number')
            continue
        num, text = m.group(1), read(path)
        if num in recs:
            problems.append(f'{base}: duplicate ADR number {num}')
        h = re.search(r'(?m)^# ADR (\d{4}):', text)
        if not h or h.group(1) != num:
            problems.append(f'{base}: heading must be "# ADR {num}: ..."')
        s = re.search(r'(?m)^Status:\s*(\w+)(.*)$', text)
        word = s.group(1).lower() if s else None
        if word not in ADR_STATUSES:
            problems.append(f'{base}: unrecognised or missing Status ({word!r})')
        recs[num] = {
            'path': path, 'text': text, 'status': word, 'status_line': s.group(0) if s else '',
            'supersedes': re.findall(r'ADR (\d{4})', ' '.join(re.findall(r'(?m)^Supersedes:(.*)$', text))),
            'depends': re.findall(r'ADR (\d{4})', ' '.join(re.findall(r'(?m)^Depends on:(.*)$', text))),
            'proposal': bool(re.search(r'(?m)^Proposal reference:', text)),
        }
    return recs, problems


def check_adrs(root):
    recs, problems = adrs(root)
    for num, r in recs.items():
        for ref in set(re.findall(r'\bADR (\d{4})\b', r['text'])):
            if ref not in recs:
                problems.append(f'ADR {num}: references ADR {ref}, which does not exist')
        for d in r['depends']:
            if d == num:
                problems.append(f'ADR {num}: depends on itself')
            elif d in recs and r['status'] == 'accepted' and recs[d]['status'] != 'accepted':
                problems.append(f'ADR {num} is Accepted but depends on ADR {d} ({recs[d]["status"]})')
        for t in r['supersedes']:
            if t not in recs:
                problems.append(f'ADR {num}: supersedes missing ADR {t}')
            elif t == num:
                problems.append(f'ADR {num}: supersedes itself')
            elif recs[t]['status'] != 'superseded' or num not in re.findall(r'ADR (\d{4})', recs[t]['status_line']):
                problems.append(f'ADR {t} must be Superseded by ADR {num} (bidirectional link)')
        if r['status'] == 'superseded':
            by = [x for x in re.findall(r'ADR (\d{4})', r['status_line']) if x != num]
            if not by:
                problems.append(f'ADR {num}: Superseded without naming the superseding ADR')
            for b in by:
                if b in recs and num not in recs[b]['supersedes']:
                    problems.append(f'ADR {num} says it is superseded by ADR {b}, which has no "Supersedes: ADR {num}"')
    return problems + check_adr_graph(root)


def investigations(root):
    path = os.path.join(root, 'docs', 'INVESTIGATIONS.md')
    out, cols = {}, None
    if not os.path.exists(path):
        return out
    for line in read(path).splitlines():
        cells = [c.strip() for c in line.strip().strip('|').split('|')]
        if line.startswith('| ID'):
            cols = [c.lower() for c in cells]
        elif cols and re.fullmatch(r'I\d\d', cells[0]) and len(cells) == len(cols):
            out[cells[0]] = dict(zip(cols, cells))
    return out


def table(path, first_header):
    """Rows of the first markdown table whose header starts with `first_header`, as dicts."""
    rows, cols = [], None
    for line in read(path).splitlines():
        if not line.startswith('|'):
            if cols and rows:
                break
            continue
        cells = [c.strip() for c in line.strip().strip('|').split('|')]
        if cells[0] == first_header and cols is None:
            cols = [c.lower() for c in cells]
        elif cols and not set(line) <= set('|-: '):
            if len(cells) == len(cols):
                rows.append(dict(zip(cols, cells)))
    return rows


def check_register(root):
    problems = []
    recs, _ = adrs(root)
    inv = investigations(root)
    path = os.path.join(root, 'docs', 'V2-DECISIONS.md')
    rows = table(path, 'Proposal')
    listed = set()
    for r in rows:
        m = re.search(r'\[(\d{4})\]\(([^)]+)\)', r.get('adr', ''))
        if not m:
            continue
        num = m.group(1)
        listed.add(num)
        if num not in recs:
            problems.append(f'register: ADR {num} does not exist')
            continue
        if not os.path.exists(os.path.normpath(os.path.join(os.path.dirname(path), m.group(2)))):
            problems.append(f'register: link for ADR {num} is broken')
        word = re.sub(r'[*`]', '', r.get('status', '')).split(' ')[0].strip(',;').lower()
        if word != recs[num]['status']:
            problems.append(f'register: ADR {num} listed as {word!r} but its file says {recs[num]["status"]!r}')
        for i in re.findall(r'\bI\d\d\b', r.get('contract gate', '')):
            if i not in inv:
                problems.append(f'register: ADR {num} contract gate names unknown investigation {i}')
            elif inv[i].get('class') != 'software':
                problems.append(f'register: ADR {num} contract gate {i} needs hardware; move it to the technology or qualification gate')
    for num, r in recs.items():
        if r['proposal'] and num not in listed:
            problems.append(f'register: proposal ADR {num} is missing from docs/V2-DECISIONS.md')
    for i, r in inv.items():
        if r.get('class') not in ('software', 'hardware'):
            problems.append(f'investigations: {i} has no Class (software or hardware)')
    return problems


def milestones(root):
    path = os.path.join(root, 'docs', 'ROADMAP.md')
    return {r['id']: r for r in table(path, 'ID') if re.fullmatch(r'V\d+', r['id'])}


def ids(cell, pat):
    return re.findall(pat, cell)


def closure(ms, start):
    seen, todo = set(), [start]
    while todo:
        cur = todo.pop()
        for d in ids(ms[cur].get('depends on', ''), r'V\d+'):
            if d not in seen:
                seen.add(d)
                todo.append(d)
    return seen


def check_roadmap(root):
    problems = []
    ms = milestones(root)
    recs, _ = adrs(root)
    inv = investigations(root)
    register = {}
    for r in table(os.path.join(root, 'docs', 'V2-DECISIONS.md'), 'Proposal'):
        m = re.search(r'\[(\d{4})\]', r.get('adr', ''))
        if m:
            register[m.group(1)] = r
    for mid, r in ms.items():
        for d in ids(r.get('depends on', ''), r'V\d+'):
            if d not in ms:
                problems.append(f'roadmap: {mid} depends on unknown milestone {d}')
        for a in ids(r.get('contract adrs', ''), r'\b\d{4}\b'):
            if a not in recs:
                problems.append(f'roadmap: {mid} names missing ADR {a}')
        for i in ids(r.get('gating investigations', ''), r'\bI\d\d\b'):
            if i not in inv:
                problems.append(f'roadmap: {mid} names unknown investigation {i}')
            elif inv[i].get('class') != 'software':
                problems.append(f'roadmap: {mid} gates on hardware investigation {i}; put it in the qualification column')
        if r.get('hardware to progress', '').lower().startswith('none'):
            for a in ids(r.get('contract adrs', ''), r'\b\d{4}\b'):
                gate = register.get(a, {}).get('contract gate', '')
                for i in ids(gate, r'\bI\d\d\b'):
                    if inv.get(i, {}).get('class') == 'hardware':
                        problems.append(f'roadmap: hardware-free {mid} has ADR {a} with hardware gate {i}')
    for mid in ms:
        try:
            if mid in closure(ms, mid):
                problems.append(f'roadmap: {mid} depends on itself (cycle)')
        except KeyError as e:
            problems.append(f'roadmap: unknown milestone {e}')
    problems += check_subwaves(root)
    return problems


def spec_ids(spec):
    return (set(re.findall(r'(?m)^\| (A\d{2,3}) \|', spec)), set(re.findall(r'(?m)^\| ((?:SP|AI)-\d\d) \|', spec)))


def v2_scenarios(root):
    out = []
    for path in sorted(glob.glob(os.path.join(root, 'features', 'v2', '*.feature'))):
        out += gherkin.parse_file(path)
    return out


def resolve_test(dotted):
    try:
        module, cls, method = dotted.rsplit('.', 2)
        return callable(getattr(getattr(importlib.import_module(module), cls), method, None))
    except Exception:
        return False


def check_scenarios(root, scenarios=None, require_all_acceptance_rows=True):
    problems = []
    recs, _ = adrs(root)
    spec_path = os.path.join(root, 'docs', 'specs', 'creative-performance-appliance.md')
    spec = read(spec_path) if os.path.exists(spec_path) else ''
    rows, reqs = spec_ids(spec)
    scenarios = v2_scenarios(root) if scenarios is None else scenarios
    seen, covered = set(), set()
    for s in scenarios:
        w = f'{os.path.basename(s.file)}: {s.name}'
        if (s.file, s.name) in seen:
            problems.append(f'{w}: duplicate scenario name')
        seen.add((s.file, s.name))
        for t in s.tags:
            if not t.startswith(TAG_PREFIXES):
                problems.append(f'{w}: unknown tag {t}')
        st = s.tagged('@status:')
        if len(st) != 1 or st[0] not in STATUSES:
            problems.append(f'{w}: needs exactly one @status in {STATUSES}')
            continue
        st = st[0]
        tests, decisions, adr_tags = s.tagged('@test:'), s.tagged('@decision:'), s.tagged('@adr:')
        for d in decisions + adr_tags:
            if d not in recs:
                problems.append(f'{w}: references ADR {d}, which does not exist')
        if st == 'implemented':
            if not tests:
                problems.append(f'{w}: implemented but names no @test')
            for t in tests:
                if not resolve_test(t):
                    problems.append(f'{w}: test {t} does not exist')
            if decisions:
                problems.append(f'{w}: implemented scenarios cannot carry an unresolved @decision')
            for a in adr_tags:
                if a in recs and recs[a]['status'] != 'accepted':
                    problems.append(f'{w}: implemented but governed by ADR {a} which is {recs[a]["status"]}')
        else:
            if tests:
                problems.append(f'{w}: {st} scenarios must not claim @test (only implemented ones do)')
            if st == 'proposed':
                if not decisions:
                    problems.append(f'{w}: proposed scenarios must name the unresolved @decision')
                for d in decisions:
                    if d in recs and recs[d]['status'] != 'proposed':
                        problems.append(f'{w}: @decision {d} is {recs[d]["status"]}; resolve the scenario (planned, or remove it)')
            elif decisions:
                problems.append(f'{w}: only proposed scenarios may carry @decision (use @adr for governing ADRs)')
            for a in adr_tags:
                if a in recs and recs[a]['status'] in INACTIVE:
                    problems.append(f'{w}: governed by ADR {a} which is {recs[a]["status"]}')
        if '@requires-hardware' in s.tags and st == 'hardware':
            problems.append(f'{w}: @requires-hardware is redundant on a hardware scenario')
        specs = s.tagged('@spec:')
        if not specs:
            problems.append(f'{w}: no @spec tag')
        for x in specs:
            covered.add(x)
            if re.fullmatch(r'A\d{2,3}', x):
                if x not in rows:
                    problems.append(f'{w}: {x} is not an acceptance row')
            elif re.fullmatch(r'(SP|AI)-\d\d', x):
                if x not in reqs:
                    problems.append(f'{w}: {x} is not a requirement ID')
            elif x.startswith('§'):
                if not re.search(rf'(?m)^#+ {re.escape(x[1:])}\b', spec):
                    problems.append(f'{w}: no specification section {x}')
            elif re.fullmatch(r'ADR\d{4}', x):
                if x[3:] not in recs:
                    problems.append(f'{w}: {x} does not exist')
            else:
                problems.append(f'{w}: unknown @spec {x}')
    if require_all_acceptance_rows:
        for r in sorted(rows - covered):
            problems.append(f'acceptance row {r} has no scenario')
    return problems


def check_all(root):
    return check_adrs(root) + check_register(root) + check_roadmap(root) + check_scenarios(root)


# ---- Adaptive timing refinement: dependency graph, pending-row exemption, sub-wave graph ---------------------------
# These are lifecycle-aware: they hold in every legal state of an ADR (Proposed, Accepted, Rejected, ...) and say nothing
# about which state the repository is in.

LIVE_STATUSES = ('proposed', 'accepted')
PENDING = re.compile(r'\*\((proposed|accepted, not implemented), ADR (\d{4})')


def adr_cycle(graph):
    """Return one dependency cycle (list of numbers, first == last) of {node: [deps]} or None."""
    state, stack = {}, []

    def visit(n):
        state[n] = 1
        stack.append(n)
        for d in graph.get(n, ()):
            if state.get(d) == 1:
                return stack[stack.index(d):] + [d]
            if d not in state:
                cyc = visit(d)
                if cyc:
                    return cyc
        state[n] = 2
        stack.pop()
        return None

    for n in sorted(graph):
        if n not in state:
            cyc = visit(n)
            if cyc:
                return cyc
    return None


def check_adr_graph(root):
    """The normative acceptance dependency graph (the `Depends on:` lines) must be acyclic and name only live ADRs."""
    recs, _ = adrs(root)
    problems = []
    graph = {n: [d for d in r['depends'] if d in recs and d != n] for n, r in recs.items()}
    cyc = adr_cycle(graph)
    if cyc:
        problems.append('ADR dependency cycle: ' + ' -> '.join(cyc))
    for n, r in recs.items():
        if r['status'] in LIVE_STATUSES:
            for d in r['depends']:
                if d in recs and recs[d]['status'] not in LIVE_STATUSES:
                    problems.append(f'ADR {n} ({r["status"]}) depends on ADR {d}, which is {recs[d]["status"]}')
    return problems


SUBWAVE = re.compile(r'(?m)^\| (V\d+T\w*)\b(.*)$')


def subwaves(root):
    """{id: row dict} of the adaptive timing sub-wave table of the roadmap (not milestones; ids do not match V\\d+)."""
    return {r['sub-wave'].split(' ')[0]: r for r in table(os.path.join(root, 'docs', 'ROADMAP.md'), 'Sub-wave')}


def implementing_waves(root, adr):
    """Milestones or sub-waves that name the ADR: the defined implementation point of a pending operation row."""
    waves = [m for m, r in milestones(root).items() if adr in ids(r.get('contract adrs', ''), r'\b\d{4}\b')]
    waves += [w for w, r in subwaves(root).items() if f'ADR {adr}' in ' '.join(r.values())]
    return sorted(set(waves))


def matrix_exemption(root, cell, represented):
    """(exempt, problem) for one operation-matrix cell whose behaviour is not in the code yet.

    A row may be pending only with the exact marker `*(proposed, ADR NNNN` or `*(accepted, not implemented, ADR NNNN`, naming
    an existing ADR whose current status says the same thing, with a defined implementing milestone or sub-wave, and never once
    the row is represented in the code. Arbitrary wording exempts nothing.
    """
    if not re.search(r'\*\((?:proposed|accepted)', cell):
        return False, None
    m = PENDING.search(cell)
    if not m:
        return False, f'malformed pending marker: {cell[:50]}'
    kind, num = m.group(1), m.group(2)
    recs, _ = adrs(root)
    if num not in recs:
        return False, f'pending marker names missing ADR {num}'
    want = 'proposed' if kind == 'proposed' else 'accepted'
    if recs[num]['status'] != want:
        return False, f'marker says {kind!r} but ADR {num} is {recs[num]["status"]}: update the marker with the decision'
    if not implementing_waves(root, num):
        return False, f'ADR {num} has no implementing milestone or sub-wave in the roadmap'
    if represented:
        return False, f'row is implemented in the code: remove the pending marker ({cell[:50]})'
    return True, None


def check_subwaves(root):
    """Sub-wave graph: known ids, acyclic, no dependency on a parent wave's final completion, software-only needs nothing, and
    every appliance experiment is preceded by the minimum safeguards."""
    sw = subwaves(root)
    problems = []
    dep = {}
    for w, r in sw.items():
        cell = next((v for k, v in r.items() if k.startswith('depends on')), '')
        parent = re.match(r'(V\d+)T', w).group(1)
        rest = re.sub(r'deliverable of ' + parent + r'\b', '', cell)
        if re.search(r'\b' + parent + r'\b(?![.\w])', rest):
            problems.append(f'{w} depends on a bare {parent}: name the deliverable it needs, not the parent wave')
        dep[w] = [d for d in re.findall(r'\bV\d+T\w*\b', cell)]
        for d in dep[w]:
            if d not in sw:
                problems.append(f'{w} depends on unknown sub-wave {d}')
        for d in re.findall(r'\bV(\d+)\b(?![.\w])', rest):
            if f'V{d}' not in milestones(root):
                problems.append(f'{w} depends on unknown milestone V{d}')
        cls = r.get('experiment class', '').lower()
        if cls.startswith('software-only') and (dep[w] or re.search(r'\bV\d+\b', cell)):
            problems.append(f'{w} is a software-only experiment and must not wait for a milestone or a sub-wave')
    cyc = adr_cycle({w: [d for d in ds if d in sw] for w, ds in dep.items()})
    if cyc:
        problems.append('sub-wave cycle: ' + ' -> '.join(cyc))

    def reach(w, seen=None):
        seen = set() if seen is None else seen
        for d in dep.get(w, ()):
            if d in sw and d not in seen:
                seen.add(d)
                reach(d, seen)
        return seen

    for w, r in sw.items():
        cls = r.get('experiment class', '').lower()
        if (cls.startswith('appliance') or cls.startswith('real band')) and w not in ('V6T0', 'V6T1') and 'V6T0' in sw:
            if 'V6T0' not in reach(w):
                problems.append(f'{w} is an appliance experiment that is not preceded by the minimum safeguards V6T0')
    return problems


# ---- V4.3 independence: detect wording that makes V4.3 wait for a timing decision ------------------------------------
_WAIT = re.compile(r'(?i)(?:\bbefore|\buntil|\bprior to)\s+(?:the\s+)?V4\.3\s+(?:completes?|is\s+complete|ends?|finishes|begins?|starts?)'
                   r'|V4\.3\s+(?:must|needs? to|has to|should|will)\s+(?:finish|wait|complete)[^.]{0,80}(?:schema|format|timing)'
                   r'|(?:schema|format)[^.]{0,80}(?:must|needs? to|has to)\s+(?:be\s+)?(?:decided|finished|taken|reviewed)[^.]{0,40}before\s+V4\.3')


def v43_independence_problems(texts):
    """{name: text} -> problems. A sentence that makes V4.3 start or complete only after a timing schema or format decision is a defect.

    The decision belongs to V4T and to any real feature that persists timing data, never to V4.3 (owner decision O5).
    """
    problems = []
    for name, body in texts.items():
        for m in _WAIT.finditer(re.sub(r'\s+', ' ', body)):
            problems.append(f'{name}: V4.3 must not wait for a timing schema or format decision: ...{m.group(0)[:80]}...')
    return problems
