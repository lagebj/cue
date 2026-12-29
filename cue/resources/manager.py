"""Lifecycle, artifact-bound evidence, derived availability and management operations of the creative sound-resource catalogue (ADR 0045; CR-04,
CR-07, CR-08; D-CR-9, D-CR-10).

Separate state dimensions are recorded and EFFECTIVE availability is derived from them; it is never stored or editable and there is no force flag.

Artifact-bound evidence (D-CR-9). Licence verification, integrity, technical qualification and audition approval each record the exact artifact (and,
for qualification, the renderer or adapter identity and version) they were established for. Evidence that does not match what is installed now is
inapplicable: it cannot make anything available and it is cleared when the installed artifact is replaced or removed. A repair that reinstalls the very
same artifact (identical archive and content digests) keeps its still-valid evidence; identity equivalence is demonstrated by the digests, never assumed
from a version label. Only the operator's enablement preferences survive a replacement.

Authoritative storage (D-CR-10). Nothing here keeps its own accounting. Ceiling, pending reservations, reserve and filesystem health come from the
creative authority of `cue.storage.domains.StorageDomains` (ledger, sampler, identity-bound state). The persistent state document lives on the verified
INDEPENDENT creative filesystem only: before anything is created or written, `StorageDomains.creative_root` re-verifies the mount identity, and when the
creative filesystem is absent, substituted, unsafe or deliberately shared with the system filesystem, nothing is read, created or written and every
operation refuses with the real reason. A provisioning plan is read-only; execution (not implemented here) begins with `reserve_provisioning`, which
revalidates the domain the plan was made for and acquires the authoritative reservation.

Nothing here plays audio, fetches, renders or evicts, and disabling is reversible and never touches installed files, renders or published audio."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field

from ..storage import domains as D
from ..storage.ledger import Request
from .catalogue import DIRECT_ROUTES, Catalogue

SCHEMA = 2
CATEGORY = 'instruments'                 # the sound-resource category of the creative authority's policy (ceiling 50 GiB, owner decision CR-04)
STATE_PATH = ('sound-resources', 'state.json')
SHA = re.compile(r'[0-9a-f]{64}')

INTEGRITY = ('unknown', 'verified', 'invalid')
LICENCE_VERDICTS = ('permitted', 'restricted', 'rejected')
TECHNICAL = ('pass', 'fail')
AUDITION = ('approved', 'rejected')

# reasons an effective availability is withheld (each a real, specific cause: never a placeholder)
NOT_INSTALLED = 'not_installed'
INTEGRITY_NOT_VERIFIED = 'integrity_not_verified'
LICENCE_NOT_PERMITTED = 'licence_not_permitted'
LICENCE_EVIDENCE_FOR_OTHER_ARTIFACT = 'licence_evidence_for_other_artifact'
NOT_QUALIFIED = 'not_qualified'
QUALIFICATION_FOR_OTHER_ARTIFACT_OR_RENDERER = 'qualification_for_other_artifact_or_renderer'
AUDITION_NOT_APPROVED = 'audition_not_approved'
NO_SUPPORTED_ENGINE = 'no_supported_engine'
DISABLED_BY_OPERATOR = 'disabled_by_operator'
PACKAGE_DISABLED = 'package_disabled'
CREATIVE_STORAGE_UNAVAILABLE = 'creative_storage_unavailable'
RESOURCE_STATE_UNREADABLE = 'resource_state_unreadable'
UNKNOWN_RESOURCE = 'unknown_resource'

# refusals of an operation
NOT_MANAGEMENT = 'NOT_MANAGEMENT'
NOT_IDLE = 'NOT_IDLE'
STALE_REVISION = 'REVISION_CONFLICT'
UNKNOWN_ID = 'SELECTION_INVALID'
CONFIRMATION_REQUIRED = 'CONFIRMATION_REQUIRED'
STATE_UNREADABLE = 'STATE_UNREADABLE'
CAPABILITY_UNAVAILABLE = 'CAPABILITY_UNAVAILABLE'
STORAGE_ADMISSION_REFUSED = 'STORAGE_ADMISSION_REFUSED'
STORAGE_UNAVAILABLE = 'STORAGE_DOMAIN_UNAVAILABLE'
PLAN_STALE = 'PLAN_STALE'
PLAN_MODIFIED = 'PLAN_MODIFIED'
MAX_ISSUED_PLANS = 32
EVIDENCE_INVALID = 'EVIDENCE_INVALID'


class ResourceError(Exception):
    def __init__(self, code: str, detail: str = ''):
        self.code = code
        self.detail = detail
        super().__init__(f'{code}: {detail}' if detail else code)


@dataclass(frozen=True)
class Context:
    """What the caller (the appliance's mode and activity authority) says about now. The manager never decides it. Storage health is NOT here: it is
    read from the storage-domain authority, never supplied as a flag."""
    mode: str
    idle: bool
    playing: bool = False


@dataclass(frozen=True)
class Artifact:
    """The installed artifact: a version LABEL plus the digests that actually identify it."""
    version: str
    archive_sha256: str
    content_sha256: str
    bytes: int


@dataclass(frozen=True)
class LicenceEvidence:
    verdict: str
    evidence: str
    attribution: str | None
    archive_sha256: str
    content_sha256: str


@dataclass(frozen=True)
class Evidence:
    """A technical qualification or an audition approval, for ONE installed content and ONE renderer/adapter identity and version."""
    result: str
    content_sha256: str
    adapter_id: str
    adapter_version: str
    note: str | None = None


@dataclass(frozen=True)
class PackageState:
    installed: Artifact | None = None
    integrity: str = 'unknown'
    licence: LicenceEvidence | None = None
    enabled: bool = True                       # package-group intent (an operator preference: survives replacement); a child's own flag still applies


@dataclass(frozen=True)
class SourceState:
    technical: Evidence | None = None
    audition: Evidence | None = None
    enabled: bool | None = None                # None: the default; False: the operator excluded it (an operator preference: survives replacement)


@dataclass(frozen=True)
class State:
    revision: int = 0
    packages: dict = field(default_factory=dict)
    sources: dict = field(default_factory=dict)

    def package(self, pid: str) -> PackageState:
        return self.packages.get(pid) or PackageState()

    def source(self, sid: str) -> SourceState:
        return self.sources.get(sid) or SourceState()


# -- persistence: strict, fail closed -----------------------------------------------------------------------------------------------
def _sha(v) -> bool:
    return isinstance(v, str) and bool(SHA.fullmatch(v))


def _text(v, hi=2000) -> bool:
    return isinstance(v, str) and 0 < len(v) <= hi and v == v.strip()


def _encode(st: State) -> dict:
    def art(a):
        return None if a is None else {'version': a.version, 'archive_sha256': a.archive_sha256, 'content_sha256': a.content_sha256, 'bytes': a.bytes}

    def lic(l):
        return None if l is None else {'verdict': l.verdict, 'evidence': l.evidence, 'attribution': l.attribution, 'archive_sha256': l.archive_sha256,
                                       'content_sha256': l.content_sha256}

    def ev(e):
        return None if e is None else {'result': e.result, 'content_sha256': e.content_sha256, 'adapter_id': e.adapter_id,
                                       'adapter_version': e.adapter_version, 'note': e.note}
    return {'schema': SCHEMA, 'revision': st.revision,
            'packages': {k: {'installed': art(v.installed), 'integrity': v.integrity, 'licence': lic(v.licence), 'enabled': v.enabled}
                         for k, v in sorted(st.packages.items())},
            'sources': {k: {'technical': ev(v.technical), 'audition': ev(v.audition), 'enabled': v.enabled} for k, v in sorted(st.sources.items())}}


def _exact(d, keys, what):
    if not (isinstance(d, dict) and set(d) == set(keys)):
        raise ValueError(f'{what}: unexpected or missing fields')


def _decode(doc, cat: Catalogue | None = None) -> State:
    try:
        _exact(doc, ('schema', 'revision', 'packages', 'sources'), 'the document')
        if doc['schema'] != SCHEMA or type(doc['revision']) is not int or doc['revision'] < 0:
            raise ValueError('schema or revision')
        pk, sr = {}, {}
        for k, v in doc['packages'].items():
            _exact(v, ('installed', 'integrity', 'licence', 'enabled'), f'package {k}')
            a = v['installed']
            art = None
            if a is not None:
                _exact(a, ('version', 'archive_sha256', 'content_sha256', 'bytes'), 'installed artifact')
                if not (_text(a['version'], 100) and _sha(a['archive_sha256']) and _sha(a['content_sha256']) and type(a['bytes']) is int and a['bytes'] > 0):
                    raise ValueError(f'installed artifact of {k}')
                art = Artifact(a['version'], a['archive_sha256'], a['content_sha256'], a['bytes'])
            if v['integrity'] not in INTEGRITY or type(v['enabled']) is not bool or (art is None and v['integrity'] != 'unknown'):
                raise ValueError(f'package {k} lifecycle')
            lc = v['licence']
            lic = None
            if lc is not None:
                _exact(lc, ('verdict', 'evidence', 'attribution', 'archive_sha256', 'content_sha256'), 'licence evidence')
                if not (lc['verdict'] in LICENCE_VERDICTS and _text(lc['evidence']) and (lc['attribution'] is None or _text(lc['attribution'], 800))
                        and _sha(lc['archive_sha256']) and _sha(lc['content_sha256'])):
                    raise ValueError(f'licence evidence of {k}')
                lic = LicenceEvidence(lc['verdict'], lc['evidence'], lc['attribution'], lc['archive_sha256'], lc['content_sha256'])
            pk[k] = PackageState(art, v['integrity'], lic, v['enabled'])
        for k, v in doc['sources'].items():
            _exact(v, ('technical', 'audition', 'enabled'), f'source {k}')
            evs = []
            for name, allowed in (('technical', TECHNICAL), ('audition', AUDITION)):
                e = v[name]
                if e is None:
                    evs.append(None)
                    continue
                _exact(e, ('result', 'content_sha256', 'adapter_id', 'adapter_version', 'note'), f'{name} evidence')
                if not (e['result'] in allowed and _sha(e['content_sha256']) and _text(e['adapter_id'], 100) and _text(e['adapter_version'], 100)
                        and (e['note'] is None or _text(e['note']))):
                    raise ValueError(f'{name} evidence of {k}')
                evs.append(Evidence(e['result'], e['content_sha256'], e['adapter_id'], e['adapter_version'], e['note']))
            if v['enabled'] not in (None, False, True):
                raise ValueError(f'source {k} enablement')
            if evs[1] is not None and evs[0] is None:
                raise ValueError(f'source {k} has an audition without a technical qualification')
            sr[k] = SourceState(evs[0], evs[1], v['enabled'])
        if cat is not None:
            unknown = sorted((set(pk) - set(cat.packages)) | (set(sr) - set(cat.sources)))
            if unknown:
                raise ValueError(f'records for entries the catalogue does not hold: {unknown[:4]}')
    except (ValueError, TypeError, KeyError, AttributeError) as e:
        raise ResourceError(STATE_UNREADABLE, str(e)) from None
    return State(doc['revision'], pk, sr)


class Store:
    """The persistent state document on the verified independent creative filesystem. It has no path of its own: every operation asks the storage-domain
    authority for the verified creative root first, and never touches the filesystem when there is none."""

    def __init__(self, domains: D.StorageDomains, cat: Catalogue | None = None):
        self.domains, self.cat = domains, cat

    def _root(self) -> str:
        root, why = self.domains.creative_root()
        if root is None:
            raise ResourceError(STORAGE_UNAVAILABLE, why or 'creative storage is unavailable')
        return root

    def path(self) -> str:
        return os.path.join(self._root(), *STATE_PATH)

    def load(self) -> State:
        path = self.path()
        try:
            with open(path, encoding='utf-8') as f:
                return _decode(json.load(f), self.cat)
        except FileNotFoundError:
            return State()
        except (OSError, ValueError) as e:
            raise ResourceError(STATE_UNREADABLE, str(e)) from None

    def save(self, st: State) -> None:
        auth = self.domains.authority(D.CREATIVE)
        with auth.writers:
            root = self._root()                                    # re-verified under the writers mutex, immediately before anything is created
            path = os.path.join(root, *STATE_PATH)
            d = os.path.dirname(path)
            real = os.path.realpath(root)
            if os.path.lexists(d) and not (os.path.realpath(d) + os.sep).startswith(real + os.sep):
                raise ResourceError(STORAGE_UNAVAILABLE, 'the state directory resolves outside the creative filesystem')
            os.makedirs(d, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix='.state-', dir=d)
            try:
                with os.fdopen(fd, 'w', encoding='utf-8') as f:
                    json.dump(_encode(st), f, sort_keys=True, separators=(',', ':'))
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, path)
                dfd = os.open(d, os.O_RDONLY)
                try:
                    os.fsync(dfd)
                finally:
                    os.close(dfd)
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise


# -- derivation -----------------------------------------------------------------------------------------------------------------
def licence_applies(p: PackageState) -> bool:
    return p.licence is not None and p.installed is not None and (p.licence.archive_sha256, p.licence.content_sha256) == (p.installed.archive_sha256,
                                                                                                                         p.installed.content_sha256)


def evidence_applies(p: PackageState, e: Evidence | None, adapters) -> bool:
    """`adapters`: the set of (adapter id, version) pairs the appliance has qualified renderers for."""
    return e is not None and p.installed is not None and e.content_sha256 == p.installed.content_sha256 and (e.adapter_id, e.adapter_version) in set(adapters)


def qualification(p: PackageState, s: SourceState, adapters=()) -> str:
    """DERIVED: pending / technical_pass / audition_pending / qualified / failed, from the evidence that applies to what is installed now."""
    if not evidence_applies(p, s.technical, adapters):
        return 'pending'
    if s.technical.result == 'fail':
        return 'failed'
    if s.audition is None or not evidence_applies(p, s.audition, adapters) or (s.audition.adapter_id, s.audition.adapter_version) != \
            (s.technical.adapter_id, s.technical.adapter_version):
        return 'audition_pending'
    return 'qualified' if s.audition.result == 'approved' else 'failed'


def effective(cat: Catalogue, st: State, source_id: str, *, adapters=(), storage_ok: bool = True) -> tuple:
    """(available, reasons), DERIVED from valid evidence. There is no force flag and no stored availability."""
    src = cat.sources.get(source_id)
    if src is None:
        return False, (UNKNOWN_RESOURCE,)
    p, s = st.package(src['package_id']), st.source(source_id)
    why = []
    if not storage_ok:
        why.append(CREATIVE_STORAGE_UNAVAILABLE)
    if p.installed is None:
        why.append(NOT_INSTALLED)
    elif p.integrity != 'verified':
        why.append(INTEGRITY_NOT_VERIFIED)
    if p.installed is not None:
        if p.licence is None:
            why.append(LICENCE_NOT_PERMITTED)
        elif not licence_applies(p):
            why.append(LICENCE_EVIDENCE_FOR_OTHER_ARTIFACT)
        elif p.licence.verdict != 'permitted':
            why.append(LICENCE_NOT_PERMITTED)
    else:
        why.append(LICENCE_NOT_PERMITTED)
    q = qualification(p, s, adapters)
    if q == 'pending':
        why.append(QUALIFICATION_FOR_OTHER_ARTIFACT_OR_RENDERER if (s.technical is not None and p.installed is not None) else NOT_QUALIFIED)
    elif q == 'audition_pending':
        why.append(AUDITION_NOT_APPROVED)
    elif q == 'failed':
        why.append(NOT_QUALIFIED)
    if not adapters:
        why.append(NO_SUPPORTED_ENGINE)
    if not p.enabled:
        why.append(PACKAGE_DISABLED)
    if s.enabled is False:
        why.append(DISABLED_BY_OPERATOR)
    return not why, tuple(dict.fromkeys(why))


def _valid_size(v) -> bool:
    return type(v) is int and v >= 0


def _obligations(facts: dict) -> tuple:
    """(final bytes, largest coexisting archive) of registered per-package measurements: the single derivation, used by planning and again by reservation."""
    return sum(f['expanded'] - f['shared'] for f in facts.values()), max((f['archive'] for f in facts.values()), default=0)


class Hold:
    """The authoritative reservation of a provisioning plan (a thin handle over the storage-domain `Reservation`). An executor (not implemented here)
    must `recheck` before each large write, treat ENOSPC as normal, and `release` with what it left behind or `commit` the actual bytes."""

    def __init__(self, reservation, request: Request):
        self._r, self.request = reservation, request

    def recheck(self, remaining: int):
        return self._r.recheck(remaining)

    def release(self, remaining=0, residue=None):
        return self._r.release(remaining, residue)

    def commit(self, actual_bytes=None, residue=0):
        return self._r.commit(actual_bytes, residue)


class Manager:
    """The MANAGEMENT-mode "Sound resources" operations. Pure of audio: nothing here plays, auditions, renders or fetches."""

    def __init__(self, cat: Catalogue, domains: D.StorageDomains, *, supported_adapters=()):
        self.cat, self.domains = cat, domains
        self.supported = frozenset(tuple(a) for a in supported_adapters)
        self.store = Store(domains, cat)
        self._lock = threading.RLock()
        self._plans = OrderedDict()          # plans this manager issued that fit, by unguessable id (single use, bounded)

    # -- storage facts, from the authority and nowhere else -----------------------------------------------------------------------
    def _creative_state(self):
        return self.domains.state(D.CREATIVE)

    def storage_ok(self) -> bool:
        st = self._creative_state()
        return st.state == D.AVAILABLE and self.domains.creative_root()[0] is not None

    def ceiling(self) -> int | None:
        auth = self.domains.authority(D.CREATIVE)
        c = auth.policy.categories.get(CATEGORY) if auth else None
        return c.ceiling if c else None

    def reserve(self) -> int | None:
        auth = self.domains.authority(D.CREATIVE)
        return auth.policy.reserve_bytes if auth else None

    def footprint(self) -> int | None:
        """What the authoritative ledger holds for the category (scanned usage plus unobserved writes); None when the creative filesystem is unavailable."""
        if not self.storage_ok():
            return None
        return self.domains.authority(D.CREATIVE).ledger.usage().get(CATEGORY, 0)

    def _state(self) -> State:
        return self.store.load()

    # -- reads -------------------------------------------------------------------------------------------------------------------
    def _view(self):
        """(state or None, why). `None` is UNKNOWN, never empty: with unavailable creative storage, or a persisted document that cannot be read, nothing is
        read as installed or qualified, nothing is reset or recreated, and every source is unavailable for the real reason. The catalogue itself needs no
        storage."""
        if not self.storage_ok():
            return None, CREATIVE_STORAGE_UNAVAILABLE
        try:
            return self._state(), None
        except ResourceError as e:
            if e.code in (STATE_UNREADABLE, STORAGE_UNAVAILABLE):
                return None, CREATIVE_STORAGE_UNAVAILABLE if e.code == STORAGE_UNAVAILABLE else RESOURCE_STATE_UNREADABLE
            raise

    def _storage_facts(self) -> dict:
        st = self._creative_state()
        return {'state': st.state, 'reason': st.reason}

    def _unknown(self, source_id: str, why: str) -> tuple:
        return False, ((UNKNOWN_RESOURCE,) if source_id not in self.cat.sources else (why,))

    def overview(self, ctx: Context) -> dict:
        st, why = self._view()
        ceiling, reserve = self.ceiling(), self.reserve()
        ok = self.storage_ok()
        base = {'creative_storage': 'available' if ok else 'unavailable', 'ceiling_bytes': ceiling, 'creative_reserve_bytes': reserve,
                'packages': len(self.cat.packages), 'sources': len(self.cat.sources), 'state_known': st is not None, 'storage': self._storage_facts()}
        if st is None:
            n = len(self.cat.sources)
            return {**base, 'storage_state': base['storage']['state'], 'storage_reason': base['storage']['reason'], 'footprint_bytes': None,
                    'pending_bytes': None, 'creative_free_bytes': None, 'available_sources': 0, 'unavailable_sources': n,
                    'unavailable_reasons': {why: n}, 'installed_packages': None, 'recorded_installed_bytes': None, 'families': {}}
        ledger = self.domains.authority(D.CREATIVE).ledger
        used = self.footprint()
        health = ledger.health()
        pend_total, pend_by = ledger.pending()
        fam: dict = {}
        avail = 0
        reasons: dict = {}
        for sid, src in self.cat.sources.items():
            okk, why_ = effective(self.cat, st, sid, adapters=self.supported, storage_ok=True)
            f = fam.setdefault(src['family'], {'sources': 0, 'available': 0})
            f['sources'] += 1
            if okk:
                avail += 1
                f['available'] += 1
            else:
                for w in why_:
                    reasons[w] = reasons.get(w, 0) + 1
        pend = pend_by.get(CATEGORY, 0)
        return {**base, 'revision': st.revision, 'footprint_bytes': used, 'pending_bytes': pend,
                'ceiling_headroom_bytes': None if ceiling is None else max(0, ceiling - used - pend), 'over_ceiling': ceiling is not None and used > ceiling,
                'creative_free_bytes': health.free, 'filesystem_level': health.level,
                'recorded_installed_bytes': sum(p.installed.bytes for p in st.packages.values() if p.installed),
                'installed_packages': sum(1 for p in st.packages.values() if p.installed), 'available_sources': avail,
                'unavailable_sources': len(self.cat.sources) - avail, 'unavailable_reasons': dict(sorted(reasons.items())),
                'disabled_sources': sum(1 for s in st.sources.values() if s.enabled is False), 'disabled_packages': sum(1 for p in st.packages.values() if not p.enabled),
                'pending_qualification': sum(1 for sid in self.cat.sources if qualification(st.package(self.cat.sources[sid]['package_id']), st.source(sid), self.supported) != 'qualified'),
                'families': dict(sorted(fam.items()))}

    def list_sources(self, ctx: Context, *, family=None, tonal=None, character=None, role=None, text=None, available_only: bool = True) -> list:
        """Musical meaning first (display name and summary); original names are searchable aliases only. The catalogue is application data and is browsable
        whether or not creative storage is mounted: without it every source is unavailable with the real reason (`state_known` False: the installed and
        qualified state is UNKNOWN, not empty), and `available_only` therefore returns nothing."""
        st, why = self._view()
        rows = []
        needle = (text or '').casefold()
        for sid, s in sorted(self.cat.sources.items()):
            avail, reasons = self._unknown(sid, why) if st is None else effective(self.cat, st, sid, adapters=self.supported, storage_ok=True)
            if available_only and not avail:
                continue
            if family and s['family'] != family or tonal and s['tonal'] != tonal or character and character not in s['character'] or role and role not in s['roles']:
                continue
            if needle and not any(needle in x.casefold() for x in (s['display_name'], s['summary'], *s['upstream_names'], self.cat.packages[s['package_id']]['display_name'])):
                continue
            rows.append({'source_id': sid, 'label': s['display_name'], 'summary': s['summary'], 'family': s['family'], 'tonal': s['tonal'], 'available': avail,
                         'reasons': list(reasons), 'state_known': st is not None})
        return rows

    def detail(self, source_id: str, ctx: Context) -> dict:
        s = self.cat.sources.get(source_id)
        if s is None:
            raise ResourceError(UNKNOWN_ID, source_id)
        st, why = self._view()
        pk = self.cat.packages[s['package_id']]
        known = st is not None
        avail, reasons = effective(self.cat, st, source_id, adapters=self.supported, storage_ok=True) if known else self._unknown(source_id, why)
        ps, ss = (st.package(pk['package_id']), st.source(source_id)) if known else (PackageState(), SourceState())
        lic_ok = known and licence_applies(ps) and ps.licence.verdict == 'permitted'
        unknown = 'unknown'
        return {'source_id': source_id, 'label': s['display_name'], 'summary': s['summary'], 'upstream_names': list(s['upstream_names']), 'package': pk['display_name'],
                'package_id': pk['package_id'], 'publisher': pk['publisher'], 'capabilities': s['capabilities'], 'recommended_use': s['recommended_use'], 'avoid_when': s['avoid_when'],
                'state_known': known, 'storage': self._storage_facts(),
                'state': {'acquisition': (('installed' if ps.installed else 'not_installed') if known else unknown), 'integrity': ps.integrity if known else unknown,
                          'licence': (('permitted' if lic_ok else 'pending') if known else unknown),
                          'qualification': qualification(ps, ss, self.supported) if known else unknown,
                          'operator_enabled': ss.enabled if known else None, 'package_enabled': ps.enabled if known else None,
                          'installed_version': (ps.installed.version if ps.installed else None) if known else None},
                'effective_available': avail, 'unavailable_reasons': list(reasons),
                'licence_review': {'claimed': pk['licence']['claimed'], 'evidence_url': pk['licence']['evidence_url'],
                                   'attribution': ((ps.licence.attribution if ps.licence else None) or pk['licence']['attribution']) if known else pk['licence']['attribution'],
                                   'exact_artifact_verdict': ps.licence.verdict if known and licence_applies(ps) else None,
                                   'verified_for_exact_artifact': bool(lic_ok)},
                'acquisition': {'route': pk['acquisition']['route'], 'unattended': pk['acquisition']['unattended'], 'official_page': pk['acquisition']['official_page'],
                                'instructions': pk['acquisition']['instructions']}}

    # -- operations ----------------------------------------------------------------------------------------------------------------
    def _admit(self, ctx: Context, *, mutating: bool = True) -> None:
        if ctx.mode != 'MANAGEMENT':
            raise ResourceError(NOT_MANAGEMENT, 'sound resources are managed in MANAGEMENT mode')
        if mutating and (not ctx.idle or ctx.playing):
            raise ResourceError(NOT_IDLE, 'nothing is changed during playback or other activity')

    def _mutate(self, ctx: Context, expected_revision, change) -> State:
        """Mode, idle state, storage health and concurrency boundaries for EVERY state change: the verified creative root is required before anything is
        read or written, the read-modify-write is serialised, and a stale revision is refused."""
        self._admit(ctx)
        with self._lock:
            st = self._state()                                       # raises STORAGE_DOMAIN_* when the creative filesystem is not usable: nothing written
            if expected_revision is not None and st.revision != expected_revision:
                raise ResourceError(STALE_REVISION, 'the resource state changed since it was shown')
            packages, sources = change(st)
            new = State(st.revision + 1, packages, sources)
            self.store.save(new)
            return new

    def set_source_enabled(self, source_id: str, enabled: bool, ctx: Context, expected_revision: int | None = None) -> State:
        if source_id not in self.cat.sources:
            self._admit(ctx)
            raise ResourceError(UNKNOWN_ID, source_id)

        def change(st):
            s = st.source(source_id)
            return st.packages, {**st.sources, source_id: SourceState(s.technical, s.audition, None if enabled else False)}
        return self._mutate(ctx, expected_revision, change)

    def set_package_enabled(self, package_id: str, enabled: bool, ctx: Context, expected_revision: int | None = None) -> State:
        """A group switch. It records only the package flag: a child the operator disabled by itself stays disabled when the group is re-enabled."""
        if package_id not in self.cat.packages:
            self._admit(ctx)
            raise ResourceError(UNKNOWN_ID, package_id)

        def change(st):
            p = st.package(package_id)
            return {**st.packages, package_id: PackageState(p.installed, p.integrity, p.licence, bool(enabled))}, st.sources
        return self._mutate(ctx, expected_revision, change)

    def _clear_package_evidence(self, st: State, package_id: str):
        sources = dict(st.sources)
        for s in self.cat.sources_of(package_id):
            cur = st.source(s['source_id'])
            if cur.technical is not None or cur.audition is not None:
                sources[s['source_id']] = SourceState(None, None, cur.enabled)     # preferences kept, evidence cleared
        return sources

    def record_installed(self, package_id: str, *, version: str, installed_bytes: int, archive_sha256: str, content_sha256: str, ctx: Context,
                         expected_revision: int | None = None) -> State:
        """Recorded by the provisioning transaction after a verified install. A DIFFERENT artifact (other archive or content digest, whatever the version
        label says) clears every piece of evidence that was established for the previous one; the identical artifact (a repair) keeps its still-valid
        evidence. Enablement preferences always survive. An installed package is not available: licence and qualification are separate evidence."""
        if package_id not in self.cat.packages:
            self._admit(ctx)
            raise ResourceError(UNKNOWN_ID, package_id)
        if not (_text(version, 100) and _sha(archive_sha256) and _sha(content_sha256) and type(installed_bytes) is int and installed_bytes > 0):
            self._admit(ctx)
            raise ResourceError(EVIDENCE_INVALID, 'an installed artifact needs a version, both digests and a positive size')
        art = Artifact(version, archive_sha256, content_sha256, installed_bytes)

        def change(st):
            p = st.package(package_id)
            same = p.installed is not None and (p.installed.archive_sha256, p.installed.content_sha256) == (archive_sha256, content_sha256)
            if same:
                return {**st.packages, package_id: PackageState(art, 'verified', p.licence, p.enabled)}, st.sources
            return {**st.packages, package_id: PackageState(art, 'verified', None, p.enabled)}, self._clear_package_evidence(st, package_id)
        return self._mutate(ctx, expected_revision, change)

    def record_licence(self, package_id: str, verdict: str, evidence: str, ctx: Context, attribution: str | None = None,
                       expected_revision: int | None = None) -> State:
        """Licence evidence for the EXACT installed artifact. Without an installed artifact there is nothing to have verified (no evidence is fabricated)."""
        if package_id not in self.cat.packages or verdict not in LICENCE_VERDICTS or not isinstance(evidence, str) or not evidence.strip():
            self._admit(ctx)
            raise ResourceError(UNKNOWN_ID, 'a verdict, with the reviewed evidence, for a catalogue package')

        def change(st):
            p = st.package(package_id)
            if p.installed is None:
                raise ResourceError(EVIDENCE_INVALID, 'a licence is verified for an acquired artifact; none is installed')
            lic = LicenceEvidence(verdict, evidence.strip(), attribution, p.installed.archive_sha256, p.installed.content_sha256)
            return {**st.packages, package_id: PackageState(p.installed, p.integrity, lic, p.enabled)}, st.sources
        return self._mutate(ctx, expected_revision, change)

    def record_technical(self, source_id: str, result: str, adapter: tuple, ctx: Context, expected_revision: int | None = None, note: str | None = None) -> State:
        """Technical qualification of ONE source for the installed content and ONE supported renderer/adapter identity and version."""
        if source_id not in self.cat.sources or result not in TECHNICAL:
            self._admit(ctx)
            raise ResourceError(UNKNOWN_ID, source_id)
        adapter = tuple(adapter)
        pid = self.cat.sources[source_id]['package_id']

        def change(st):
            p, s = st.package(pid), st.source(source_id)
            if p.installed is None or p.integrity != 'verified':
                raise ResourceError(EVIDENCE_INVALID, 'qualification needs a verified installed artifact')
            if adapter not in self.supported:
                raise ResourceError(EVIDENCE_INVALID, 'the renderer or adapter identity and version are not a supported one')
            ev = Evidence(result, p.installed.content_sha256, adapter[0], adapter[1], note)
            return st.packages, {**st.sources, source_id: SourceState(ev, None, s.enabled)}       # a new technical result restarts the audition
        return self._mutate(ctx, expected_revision, change)

    def record_audition(self, source_id: str, result: str, ctx: Context, expected_revision: int | None = None, note: str | None = None) -> State:
        """Audition approval, bound to the content and renderer of the technical pass it follows."""
        if source_id not in self.cat.sources or result not in AUDITION:
            self._admit(ctx)
            raise ResourceError(UNKNOWN_ID, source_id)
        pid = self.cat.sources[source_id]['package_id']

        def change(st):
            p, s = st.package(pid), st.source(source_id)
            if not evidence_applies(p, s.technical, self.supported) or s.technical.result != 'pass':
                raise ResourceError(EVIDENCE_INVALID, 'an audition follows an applicable technical pass for this artifact and renderer')
            ev = Evidence(result, s.technical.content_sha256, s.technical.adapter_id, s.technical.adapter_version, note)
            return st.packages, {**st.sources, source_id: SourceState(s.technical, ev, s.enabled)}
        return self._mutate(ctx, expected_revision, change)

    def uninstall_preview(self, package_id: str, ctx: Context, dependents=()) -> dict:
        """What an uninstall would do, for the operator to confirm. `dependents` are editable drafts and recipes that pin this package (supplied by the
        creative store). Approved audio and published builds are never affected: they do not depend on the package."""
        self._admit(ctx, mutating=False)
        if package_id not in self.cat.packages:
            raise ResourceError(UNKNOWN_ID, package_id)
        st = self._state()
        p = st.package(package_id)
        return {'package_id': package_id, 'reclaims_bytes': p.installed.bytes if p.installed else 0, 'sources_lost': sorted(s['source_id'] for s in self.cat.sources_of(package_id)),
                'editable_dependents': sorted(dependents), 'approved_audio_affected': False, 'published_builds_affected': False,
                'evidence_cleared': True, 'preferences_kept': True, 'needs_confirmation': True, 'revision': st.revision}

    def uninstall(self, package_id: str, ctx: Context, *, confirmed: bool, expected_revision: int, remover) -> State:
        """Explicit and confirmed. `remover(package_id)` deletes the installed bytes (injected: the filesystem work is the provisioning transaction's);
        the state changes only after it succeeded. All evidence of the removed artifact is cleared; enablement preferences are kept."""
        self._admit(ctx)
        if not confirmed:
            raise ResourceError(CONFIRMATION_REQUIRED, 'an uninstall is destructive and needs explicit confirmation')
        if package_id not in self.cat.packages:
            raise ResourceError(UNKNOWN_ID, package_id)
        with self._lock:
            st = self._state()
            if st.revision != expected_revision:
                raise ResourceError(STALE_REVISION, 'the resource state changed since the preview')
            remover(package_id)
            p = st.package(package_id)
            return self._mutate(ctx, None, lambda cur: ({**cur.packages, package_id: PackageState(None, 'unknown', None, p.enabled)},
                                                          self._clear_package_evidence(cur, package_id)))

    # -- provisioning: a read-only plan, then the authoritative reservation --------------------------------------------------------
    def plan_provisioning(self, package_ids, ctx: Context, *, measured: dict, sharing_verifier=None) -> dict:
        """READ-ONLY (it reserves, creates and writes nothing). One authoritative decision for the whole selection: the creative ledger's own `probe` of
        a single request whose final bytes are every package's expansion and whose peak adds the largest archive that coexists with its extraction
        (staging is serial). Installed bytes, retained versions and pending reservations are the ledger's own (nothing is counted twice or left out); the
        50 GiB category ceiling and the creative reserve are the policy's. Sizes that are unknown or invalid, an unmeasurable filesystem or an unavailable,
        unsafe or unverified creative domain are never a fit. It never raises the ceiling, never drops a package and never evicts.

        PROVISIONAL CONTRACT (CR1 owns acquisition): `measured[package] = {'archive': bytes, 'expanded': bytes, 'archive_sha256'/'content_sha256': optional,
        'shared': bytes}` is what the CALLER says; no executor exists yet to measure it. A `shared` deduction (bytes physically shared with content already
        held) is honoured only when `sharing_verifier(package_id, shared_bytes)` establishes it; otherwise it is ignored and reported, so a plan never
        understates what an executor may write. Artifact digests are recorded only when supplied and well formed, never invented. A plan that fits is
        REGISTERED here and receives an unguessable identifier; `reserve_provisioning` trusts only that registration, never the dictionary it is handed."""
        self._admit(ctx, mutating=False)
        ids = list(dict.fromkeys(package_ids))
        for pid in ids:
            if pid not in self.cat.packages:
                raise ResourceError(UNKNOWN_ID, pid)
        st = self._creative_state()
        reasons, unknown, invalid, ignored = [], [], [], {}
        facts = {}
        for pid in ids:
            m = measured.get(pid)
            if not m:
                unknown.append(pid)
                continue
            a, x, sh = m.get('archive'), m.get('expanded'), m.get('shared', 0)
            digests = {k: m.get(k) for k in ('archive_sha256', 'content_sha256') if m.get(k) is not None}
            if not (_valid_size(a) and _valid_size(x) and _valid_size(sh)) or a == 0 or x == 0 or sh > x or not all(_sha(v) for v in digests.values()):
                invalid.append(pid)
                continue
            if sh:
                if sharing_verifier is not None and sharing_verifier(pid, sh) is True:
                    pass
                else:
                    ignored[pid] = sh
                    sh = 0
            facts[pid] = {'archive': a, 'expanded': x, 'shared': sh, **digests}
        final, archive = _obligations(facts)
        request = Request(CATEGORY, final, final + archive, None)
        decision = None
        if unknown:
            reasons.append('SIZE_UNKNOWN')
        if invalid:
            reasons.append('SIZE_INVALID')
        if not self.storage_ok():
            reasons.append(CREATIVE_STORAGE_UNAVAILABLE)
        if not unknown and not invalid and self.storage_ok():
            decision = self.domains.probe(D.CREATIVE, [request])
            if not decision.ok:
                reasons.extend(decision.reasons)
        fits = not reasons and decision is not None and decision.ok
        public = {'selected': ids, 'packages': {k: dict(v) for k, v in sorted(facts.items())}, 'final_bytes': final, 'peak_bytes': final + archive,
                  'size_unknown': unknown, 'size_invalid': invalid, 'shared_bytes_ignored': dict(sorted(ignored.items())),
                  'operator_assisted': [p for p in ids if self.cat.packages[p]['acquisition']['route'] not in DIRECT_ROUTES],
                  'ceiling_bytes': self.ceiling(), 'creative_reserve_bytes': self.reserve(),
                  'binding': {'device': st.device, 'generation': st.generation},
                  'measurements': 'caller_supplied_provisional: an executor must re-measure and never write beyond final_bytes and peak_bytes',
                  'fits': fits, 'fit_asserted': fits, 'conflicts': list(reasons), 'detail': dict(decision.detail) if decision is not None else {},
                  'ceiling_changed': False, 'evicts_anything': False, 'writes_anything': False,
                  'note': 'a read-only plan: nothing was reserved, fetched or written'}
        plan_id = uuid.uuid4().hex
        public = {**public, 'plan_id': plan_id}
        if fits:
            with self._lock:
                self._plans[plan_id] = {'public': json.loads(json.dumps(public)), 'facts': {k: dict(v) for k, v in facts.items()}, 'ids': tuple(ids)}
                while len(self._plans) > MAX_ISSUED_PLANS:
                    self._plans.popitem(last=False)
        return public

    def reserve_provisioning(self, plan, ctx: Context) -> Hold:
        """Begin execution of a plan THIS manager issued: the amounts to reserve are re-derived from the registered measurements, never read from what the
        caller holds. A plan that is unregistered, already used, evicted, or different in ANY field from what was issued (`PLAN_MODIFIED`), whose
        creative domain is no longer the one it was made for, or whose policy assumptions changed (`PLAN_STALE`), is refused. The authoritative
        reservation (the ledger's `admit`, which counts installed bytes, every pending reservation and the reserve) is then acquired for exactly the
        re-derived bytes; the hold must be released or committed by whatever executes the plan (no executor exists in this build). A plan is single-use."""
        self._admit(ctx)
        pid = plan.get('plan_id') if isinstance(plan, dict) else plan
        with self._lock:
            rec = self._plans.get(pid) if isinstance(pid, str) else None
            if rec is None:
                raise ResourceError(PLAN_STALE, 'this plan was not issued by this manager, was already used or has expired; plan again')
            if isinstance(plan, dict) and json.loads(json.dumps(plan, default=str)) != rec['public']:
                raise ResourceError(PLAN_MODIFIED, 'the plan differs from the one that was issued')
            final, archive = _obligations(rec['facts'])
            pub = rec['public']
            if (final, final + archive) != (pub['final_bytes'], pub['peak_bytes']) or not pub['fits']:
                raise ResourceError(PLAN_MODIFIED, 'the plan does not match its registered measurements')
            root, why = self.domains.creative_root()
            st = self._creative_state()
            if root is None:
                raise ResourceError(STORAGE_UNAVAILABLE, why or '')
            if pub['binding'] != {'device': st.device, 'generation': st.generation}:
                raise ResourceError(PLAN_STALE, 'the creative storage domain changed since the plan was made')
            if (pub['ceiling_bytes'], pub['creative_reserve_bytes']) != (self.ceiling(), self.reserve()):
                raise ResourceError(PLAN_STALE, 'the storage policy changed since the plan was made')
            request = Request(CATEGORY, final, final + archive, None)
            d = self.domains.admit(D.CREATIVE, request)
            if not d.ok:
                raise ResourceError(STORAGE_ADMISSION_REFUSED, ','.join(d.reasons))
            del self._plans[pid]
            return Hold(d.reservation, request)

    def reduce_ceiling(self, new_ceiling: int) -> dict:
        """A ceiling lowered below what is held is reported as a needed operator resolution; nothing is evicted."""
        used = self.footprint()
        if used is None:
            return {'needs_operator_resolution': None, 'over_by_bytes': None, 'evicts_anything': False, 'reason': CREATIVE_STORAGE_UNAVAILABLE}
        return {'needs_operator_resolution': used > new_ceiling, 'over_by_bytes': max(0, used - new_ceiling), 'evicts_anything': False}

    def unavailable(self, row: str) -> tuple:
        """Operations of the management surface that have no executor on this build report their real reason and never success."""
        return (False, CAPABILITY_UNAVAILABLE)
