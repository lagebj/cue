"""Minimal Gherkin reader for traceability tests (stdlib only; not a BDD framework).

It recognises Feature, Rule, Background, Scenario, Example, Scenario Outline / Template, Examples, steps, tags,
comments and doc strings, and fails loudly on anything that looks like a scenario keyword but is not one, so a
scenario can never be silently omitted from a traceability check.
"""
import re
from dataclasses import dataclass, field

SCENARIO = re.compile(r'^(Scenario Outline|Scenario Template|Scenario|Example)\s*:\s*(.*)$')
OTHER = re.compile(r'^(Feature|Rule|Background|Examples|Scenarios)\s*:')
STEP = re.compile(r'^(Given|When|Then|And|But|\*)\s')


class GherkinError(ValueError):
    pass


@dataclass
class Scenario:
    file: str
    line: int
    kind: str
    name: str
    tags: list = field(default_factory=list)
    steps: list = field(default_factory=list)
    example_rows: int = 0

    def tagged(self, prefix):
        return [t[len(prefix):] for t in self.tags if t.startswith(prefix)]


def parse(text, file='<text>'):
    out, cur, inherited = [], None, []
    pending, in_doc, in_examples, header_seen = [], False, False, False
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if line.startswith('"""') or line.startswith('```'):
            in_doc = not in_doc
            continue
        if in_doc or not line or line.startswith('#'):
            continue
        if line.startswith('@'):
            toks = line.split()
            bad = [t for t in toks if not re.fullmatch(r'@[^\s@]+', t)]
            if bad:
                raise GherkinError(f'{file}:{n}: malformed tag line {line!r}')
            pending += toks
            continue
        m = SCENARIO.match(line)
        if m:
            cur = Scenario(file, n, m.group(1), m.group(2).strip(), inherited + pending)
            out.append(cur)
            pending, in_examples, header_seen = [], False, False
            continue
        if line.startswith('Scenario') or line.startswith('Example'):
            if not line.startswith('Examples'):
                raise GherkinError(f'{file}:{n}: unrecognised scenario keyword {line!r}')
        m = OTHER.match(line)
        if m:
            kw = m.group(1)
            if kw == 'Feature':
                inherited, cur = list(pending), None
            elif kw == 'Rule':
                inherited = inherited + pending
            elif kw == 'Background':
                cur = None
            elif kw in ('Examples', 'Scenarios'):
                if cur is None or cur.kind not in ('Scenario Outline', 'Scenario Template'):
                    raise GherkinError(f'{file}:{n}: Examples outside a Scenario Outline')
                in_examples, header_seen = True, False
            pending = []
            continue
        if line.startswith('|'):
            if cur is not None and in_examples:
                if header_seen:
                    cur.example_rows += 1
                header_seen = True
            continue
        if STEP.match(line) and cur is not None:
            cur.steps.append(line)
            continue
        if cur is None:
            continue  # feature description text
        # free-text continuation of a step or description: ignored
    for s in out:
        if s.kind in ('Scenario Outline', 'Scenario Template') and s.example_rows < 1:
            raise GherkinError(f'{s.file}:{s.line}: outline {s.name!r} has no Examples rows')
    return out


def parse_file(path):
    with open(path, encoding='utf-8') as f:
        return parse(f.read(), path)
