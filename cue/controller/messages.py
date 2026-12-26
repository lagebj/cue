"""Logical request, response and snapshot models of the controller protocol (ADR 0023, protocol version 1).

LOGICAL representation only: JSON-compatible Python values (dict, list, str, int, float, bool, None). This is
not the wire encoding; transport-level byte, framing and encoding limits are a V11 / ADR 0026 decision and are
not proved by anything here. Untrusted input is measured iteratively against fixed bounds BEFORE any structure
is interpreted, so a hostile message cannot recurse, loop, or allocate beyond the bounds.

What the identities mean (they must not be conflated; docs/CONTROLLER-PROTOCOL.md):
  version   protocol version of the message format; changes only with this contract
  session   one admitted connection; new on every connect, invalid after disconnect
  seq       per-session ordering, strictly increasing; the only thing that blocks replay and reordering
  request   per-session request identity, used for correlation and duplicate detection
  epoch     control epoch of the mode mechanism (ADR 0016); changes on every mode transition
  expect    optional expected revisions: state (cue state), config (configuration), domain (authoring data)
"""
import math
import re
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping

from .diagnostics import safe_text

PROTOCOL = 'cue.controller'
VERSION = 1
SUPPORTED_VERSIONS = (1,)

@dataclass(frozen=True)
class Limits:
    nodes: int      # values in one message, containers included
    depth: int      # nesting depth, the top-level container being 1
    string: int     # characters in any string
    key: int
    items: int      # entries in any list
    keys: int       # entries in any mapping
    size: int       # sum of string and key lengths plus 8 per number, boolean and null


# Provisional logical bounds (rationale: docs/CONTROLLER-PROTOCOL.md). Requests are untrusted input and are
# kept small: the largest legitimate request is a configuration proposal of a few settings. Snapshots come from
# the appliance, are larger by nature (they carry the operation availability) and are bounded for the consumer.
REQUEST = Limits(nodes=128, depth=4, string=256, key=64, items=16, keys=16, size=2048)
SNAPSHOT = Limits(nodes=1024, depth=6, string=256, key=64, items=256, keys=128, size=16384)
MAX_NODES, MAX_DEPTH, MAX_STRING, MAX_KEY = REQUEST.nodes, REQUEST.depth, REQUEST.string, REQUEST.key
MAX_LIST, MAX_MAP, MAX_SIZE = REQUEST.items, REQUEST.keys, REQUEST.size
MAX_INT = 2 ** 53        # largest integer a JSON number carries exactly

OUTCOMES = ('accepted', 'rejected', 'in_progress', 'unavailable')
ID_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,63}')
_EXPECT_KEYS = ('state', 'config', 'domain')
_REQUIRED = ('protocol', 'version', 'session', 'request', 'seq', 'epoch', 'operation')
_ALLOWED = _REQUIRED + ('payload', 'expect', 'confirmation')


def valid_id(v) -> bool:
    return type(v) is str and ID_RE.fullmatch(v) is not None and '..' not in v


def freeze(v):
    """Deeply immutable copy of validated JSON-compatible data (mappings read-only, lists tuples)."""
    if type(v) is dict:
        return MappingProxyType({k: freeze(x) for k, x in v.items()})
    if type(v) is list:
        return tuple(freeze(x) for x in v)
    return v


def thaw(v):
    if isinstance(v, Mapping):
        return {k: thaw(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [thaw(x) for x in v]
    return v


def measure(message, limits: Limits = REQUEST) -> str | None:
    """None when `message` is within every logical bound and made only of JSON-compatible values; otherwise the
    reason code. Iterative: cyclic or enormous structures stop at the node budget."""
    nodes = size = 0
    stack = [(message, 1)]
    while stack:
        v, depth = stack.pop()
        nodes += 1
        if nodes > limits.nodes or depth > limits.depth:
            return 'MESSAGE_LIMIT_EXCEEDED'
        t = type(v)
        if t is str:
            if len(v) > limits.string:
                return 'MESSAGE_LIMIT_EXCEEDED'
            size += len(v)
        elif t is bool or v is None:
            size += 8
        elif t is int:
            if abs(v) > MAX_INT:
                return 'MALFORMED_MESSAGE'
            size += 8
        elif t is float:
            if not math.isfinite(v) or abs(v) > MAX_INT:
                return 'MALFORMED_MESSAGE'
            size += 8
        elif t is dict:
            if len(v) > limits.keys:
                return 'MESSAGE_LIMIT_EXCEEDED'
            for k, x in v.items():
                if type(k) is not str:
                    return 'MALFORMED_MESSAGE'
                if len(k) > limits.key:
                    return 'MESSAGE_LIMIT_EXCEEDED'
                size += len(k)
                stack.append((x, depth + 1))
        elif t is list:
            if len(v) > limits.items:
                return 'MESSAGE_LIMIT_EXCEEDED'
            stack.extend((x, depth + 1) for x in v)
        else:
            return 'MALFORMED_MESSAGE'
        if size > limits.size:
            return 'MESSAGE_LIMIT_EXCEEDED'
    return None


@dataclass(frozen=True)
class Request:
    version: int
    session: str
    request: str
    seq: int
    epoch: int
    operation: str
    payload: Mapping = field(default_factory=lambda: MappingProxyType({}))
    expect: Mapping = field(default_factory=lambda: MappingProxyType({}))
    confirmation: str | None = None


@dataclass(frozen=True)
class Rejected:
    """A message refused before it became a Request. `session` and `request` are present only if they were
    themselves valid identifiers, so nothing controller-supplied is echoed otherwise."""
    reason: str
    detail: str
    session: str | None = None
    request: str | None = None
    seq: int | None = None


def _correlation(message):
    if type(message) is not dict:
        return None, None, None
    s, r, q = message.get('session'), message.get('request'), message.get('seq')
    return (s if valid_id(s) else None, r if valid_id(r) else None,
            q if type(q) is int and 0 < q <= MAX_INT else None)


def _bad(reason, detail, message):
    s, r, q = _correlation(message)
    return Rejected(reason, detail, s, r, q)


def parse_request(message) -> Request | Rejected:
    """Envelope validation. Never raises. Operation and payload semantics are validated later against the
    operation table; this stage fixes structure, version, identities and bounds only."""
    limit = measure(message)
    if limit:
        return _bad(limit, 'The message is outside the logical bounds.' if limit == 'MESSAGE_LIMIT_EXCEEDED'
                    else 'The message is not made of plain values.', message)
    if type(message) is not dict:
        return _bad('MALFORMED_MESSAGE', 'The message must be a mapping.', message)
    if message.get('protocol') != PROTOCOL:
        return _bad('MALFORMED_MESSAGE', 'The protocol name is missing or wrong.', message)
    version = message.get('version')
    if type(version) is not int:
        return _bad('MALFORMED_MESSAGE', 'The protocol version is missing or not an integer.', message)
    if version not in SUPPORTED_VERSIONS:
        return _bad('UNSUPPORTED_PROTOCOL_VERSION', 'This appliance supports protocol version 1.', message)
    for k in message:
        if k not in _ALLOWED:
            return _bad('MALFORMED_MESSAGE', 'The message has an unsupported field.', message)
    for k in _REQUIRED:
        if k not in message:
            return _bad('MALFORMED_MESSAGE', f'The field "{k}" is required.', message)
    if not valid_id(message['session']) or not valid_id(message['request']):
        return _bad('MALFORMED_MESSAGE', 'The session and request identities must be valid identifiers.', message)
    seq, epoch = message['seq'], message['epoch']
    if type(seq) is not int or not 0 < seq <= MAX_INT:
        return _bad('MALFORMED_MESSAGE', 'The field "seq" must be a positive integer.', message)
    if type(epoch) is not int or not 0 <= epoch <= MAX_INT:
        return _bad('MALFORMED_MESSAGE', 'The field "epoch" must be a non-negative integer.', message)
    op = message['operation']
    if type(op) is not str or not 0 < len(op) <= 48:
        return _bad('MALFORMED_MESSAGE', 'The field "operation" must be a short text.', message)
    payload = message.get('payload', {})
    if type(payload) is not dict:
        return _bad('MALFORMED_MESSAGE', 'The payload must be a mapping.', message)
    expect = message.get('expect', {})
    if type(expect) is not dict:
        return _bad('MALFORMED_MESSAGE', 'The field "expect" must be a mapping.', message)
    for k, v in expect.items():
        if k not in _EXPECT_KEYS:
            return _bad('MALFORMED_MESSAGE', 'The field "expect" has an unsupported key.', message)
        if k == 'config':
            ok = type(v) is str and re.fullmatch(r'[0-9a-f]{8,32}', v) is not None
        else:
            ok = type(v) is int and 0 <= v <= MAX_INT
        if not ok:
            return _bad('MALFORMED_MESSAGE', f'The expected "{k}" revision is malformed.', message)
    token = None
    if 'confirmation' in message:
        c = message['confirmation']
        if type(c) is not dict or set(c) != {'token'} or type(c['token']) is not str \
                or not re.fullmatch(r'[0-9a-f]{16,64}', c['token']):
            return _bad('MALFORMED_MESSAGE', 'The confirmation is malformed.', message)
        token = c['token']
    return Request(version, message['session'], message['request'], seq, epoch, op,
                   freeze(payload), freeze(expect), token)


@dataclass(frozen=True)
class Response:
    """Outcome of one request. `outcome` says what the appliance did with the REQUEST:
      accepted     admitted, and its synchronous effect was applied
      in_progress  admitted; asynchronous work continues and has NOT completed (never read as success)
      rejected     refused with `reason`; nothing changed
      unavailable  admitted by mode, state and permission, but the capability does not exist on this
                   appliance yet; nothing was executed
    `reason` is a registry code, `detail` a safe sentence; `mode`, `epoch`, `state_revision` and
    `config_revision` are the authoritative values at the time of the answer."""
    outcome: str
    reason: str | None
    detail: str
    session: str | None = None
    request: str | None = None
    seq: int | None = None
    operation: str | None = None
    mode: str | None = None
    epoch: int | None = None
    state_revision: int | None = None
    config_revision: str | None = None
    domain_revision: int | None = None   # None: this appliance has no domain capability (never a fictional value)
    state: Mapping = field(default_factory=lambda: MappingProxyType({}))
    result: Mapping = field(default_factory=lambda: MappingProxyType({}))
    duplicate_of: str | None = None   # for DUPLICATE_REQUEST: the outcome of the first, only execution

    def to_message(self) -> dict:
        m = {'protocol': PROTOCOL, 'version': VERSION, 'type': 'response', 'session': self.session,
             'request': self.request, 'seq': self.seq, 'operation': self.operation, 'outcome': self.outcome,
             'reason': self.reason, 'detail': safe_text(self.detail), 'mode': self.mode, 'epoch': self.epoch,
             'state_revision': self.state_revision, 'config_revision': self.config_revision,
             'domain_revision': self.domain_revision,
             'state': thaw(self.state), 'result': thaw(self.result)}
        if self.duplicate_of is not None:
            m['duplicate_of'] = self.duplicate_of
        return m


# -- snapshot validation (receiver side) ---------------------------------------------------------------------
_MODES = ('performance', 'creative', 'management')
_STATES = ('empty', 'ready', 'starting', 'playing', 'stopping', 'complete', 'error')


def _int(v, lo=0) -> bool:
    return type(v) is int and lo <= v <= MAX_INT


def _opt_int(v) -> bool:
    return v is None or _int(v)


def _opt_str(v, limit=256) -> bool:
    return v is None or (type(v) is str and len(v) <= limit)


def _id_list(v) -> bool:
    return type(v) is list and all(type(i) is str and len(i) <= 64 for i in v)


_EFFECTS = ('restart', 'idle')
MAX_JOBS = 16          # logical bound on each job list a snapshot carries
MAX_CHANGES = 64       # logical bound on the changes of one staged proposal


def _job_list(v) -> bool:
    return type(v) is list and len(v) <= MAX_JOBS and all(type(i) is str and 0 < len(i) <= 64 for i in v)


def _valid_activity(a) -> bool:
    """Activity: `supported` False carries nothing else; True carries the foreground slot (empty or exactly one
    operation of a kind and an identity) and the distinct, bounded background, pending and cancelling lists."""
    if type(a) is not dict or type(a.get('supported')) is not bool:
        return False
    if not a['supported']:
        return set(a) == {'supported'}
    if set(a) != {'supported', 'foreground', 'background', 'pending', 'cancelling'}:
        return False
    fg = a['foreground']
    if fg is not None and not (type(fg) is dict and set(fg) == {'kind', 'id'}
                               and all(type(fg[k]) is str and 0 < len(fg[k]) <= 64 for k in fg)):
        return False
    return all(_job_list(a[k]) for k in ('background', 'pending', 'cancelling'))


def _scalar(v) -> bool:
    return v is None or type(v) in (bool, str) and (type(v) is bool or len(v) <= 256) \
        or (type(v) is int and abs(v) <= MAX_INT) or (type(v) is float and v == v and abs(v) != float('inf'))


def _valid_change(c) -> bool:
    return (type(c) is dict and set(c) == {'key', 'from', 'to', 'effect'}
            and type(c['key']) is str and 0 < len(c['key']) <= 128 and c['effect'] in _EFFECTS
            and _scalar(c['from']) and _scalar(c['to']))


def _valid_config(c, top_revision) -> bool:
    """Configuration support: unsupported carries no revision, proposal or recovery state; supported carries the
    revision (equal to the snapshot's own), at most one well-formed staged proposal and a real boolean flag."""
    if type(c) is not dict or set(c) != {'supported', 'revision', 'staged', 'recovery_required'} \
            or type(c['supported']) is not bool or type(c['recovery_required']) is not bool:
        return False
    rev, st = c['revision'], c['staged']
    if not c['supported']:
        return rev is None and st is None and c['recovery_required'] is False and top_revision is None
    if rev != top_revision or not (rev is None or (type(rev) is str and re.fullmatch(r'[0-9a-f]{8,32}', rev))):
        return False
    if st is None:
        return True
    return (type(st) is dict and set(st) == {'proposal', 'base_revision', 'changes'} and valid_id(st['proposal'])
            and type(st['base_revision']) is str and re.fullmatch(r'[0-9a-f]{8,32}', st['base_revision']) is not None
            and type(st['changes']) is list and 0 < len(st['changes']) <= MAX_CHANGES
            and all(_valid_change(x) for x in st['changes']))


def validate_snapshot(message) -> str | None:
    """None when `message` is a well-formed controller snapshot of a supported version; else 'invalid' or
    'incompatible' (an unsupported version is never confused with a malformed message). Structure and types are
    checked completely BEFORE anything is retained or presented, so no accepted snapshot can make presentation
    raise. Size and depth bounds are the caller's `measure(message, SNAPSHOT)`."""
    if type(message) is not dict or message.get('protocol') != PROTOCOL or message.get('type') != 'snapshot' \
            or type(message.get('version')) is not int:
        return 'invalid'
    if message['version'] not in SUPPORTED_VERSIONS:
        return 'incompatible'
    m = message
    if not (valid_id(m.get('instance')) and valid_id(m.get('session')) and _int(m.get('seq'), 1)
            and _int(m.get('epoch')) and _int(m.get('state_revision')) and m.get('mode') in _MODES
            and (m.get('config_revision') is None or (type(m['config_revision']) is str
                                                      and re.fullmatch(r'[0-9a-f]{8,32}', m['config_revision'])))
            and type(m.get('safely_idle')) is bool):
        return 'invalid'
    a = m.get('appliance')
    if type(a) is not dict or a.get('state') not in _STATES or not _opt_int(a.get('position')) \
            or not _opt_int(a.get('total')) or not _opt_str(a.get('filename')) \
            or not _opt_str(a.get('next_filename')) or not _opt_str(a.get('error'), 160):
        return 'invalid'
    d = m.get('domain')
    if type(d) is not dict or set(d) != {'supported', 'revision'} or type(d['supported']) is not bool \
            or (d['supported'] and not _int(d['revision'])) or (not d['supported'] and d['revision'] is not None):
        return 'invalid'
    caps = m.get('capabilities')
    if type(caps) is not dict or not all(type(k) is str and type(v) is bool for k, v in caps.items()):
        return 'invalid'
    ops = m.get('operations')
    if type(ops) is not dict or not _id_list(ops.get('admitted')) or type(ops.get('refused')) is not dict \
            or not all(type(k) is str and _id_list(v) for k, v in ops['refused'].items()):
        return 'invalid'
    if not _valid_activity(m.get('activity')):
        return 'invalid'
    d_ok = m.get('config_revision')
    if not _valid_config(m.get('config'), d_ok):
        return 'invalid'
    return None
