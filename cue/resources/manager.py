"""Lifecycle, effective availability and management operations of the creative sound-resource catalogue (ADR 0045; CR-04, CR-07, CR-08).

Separate state dimensions are recorded; EFFECTIVE availability is derived from them and is never stored or editable. The only operator-editable
facts are the enablement flags of individual sources and of whole packages (a package-level flag never overwrites a child's own choice).
Disabling is reversible and non-destructive: it only changes whether a source is offered for FUTURE creative work. It never touches an installed file,
a rendered stem, an approved audio file or a published build, and nothing here starts audio.

Persistence is one small JSON document on the CREATIVE filesystem (atomic replace, revisioned). Its absence is an empty state, never an error; a
corrupt document is reported and never silently reset. Nothing outside the creative domain reads it: PERFORMANCE and REHEARSAL do not."""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field

from .catalogue import DIRECT_ROUTES, UNKNOWN, Catalogue

SCHEMA = 1
ACQUISITION = ('not_installed', 'fetching', 'staged', 'installed', 'failed')
INTEGRITY = ('unknown', 'verified', 'invalid')
LICENCE = ('pending', 'permitted', 'restricted', 'rejected')
QUALIFICATION = ('pending', 'technical_pass', 'audition_pending', 'qualified', 'failed')

# reasons an effective availability is withheld (each a real, specific cause: never a placeholder)
NOT_INSTALLED = 'not_installed'
INTEGRITY_NOT_VERIFIED = 'integrity_not_verified'
LICENCE_NOT_PERMITTED = 'licence_not_permitted'
NOT_QUALIFIED = 'not_qualified'
NO_SUPPORTED_ENGINE = 'no_supported_engine'
DISABLED_BY_OPERATOR = 'disabled_by_operator'
PACKAGE_DISABLED = 'package_disabled'
CREATIVE_STORAGE_UNAVAILABLE = 'creative_storage_unavailable'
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


class ResourceError(Exception):
    def __init__(self, code: str, detail: str = ''):
        self.code = code
        super().__init__(f'{code}: {detail}' if detail else code)


@dataclass(frozen=True)
class Context:
    """What the caller (the appliance's mode and activity authority) says about now. The manager never decides it."""
    mode: str
    idle: bool
    playing: bool = False
    creative_storage_ok: bool = True


@dataclass(frozen=True)
class PackageState:
    acquisition: str = 'not_installed'
    integrity: str = 'unknown'
    licence: str = 'pending'
    installed_version: str | None = None
    installed_bytes: int = 0
    archive_sha256: str | None = None
    content_sha256: str | None = None
    adapter: str | None = None                 # the renderer/adapter identity this package was qualified against; None when no engine is selected
    enabled: bool = True                       # package-group intent; a child's own flag still applies
    licence_evidence: str | None = None        # reviewer-recorded evidence for the EXACT downloaded edition
    attribution: str | None = None


@dataclass(frozen=True)
class SourceState:
    qualification: str = 'pending'
    enabled: bool | None = None                # None: the default (available once everything else is satisfied); False: the operator excluded it
    audition_note: str | None = None


@dataclass(frozen=True)
class State:
    revision: int = 0
    packages: dict = field(default_factory=dict)
    sources: dict = field(default_factory=dict)

    def package(self, pid: str) -> PackageState:
        return self.packages.get(pid) or PackageState()

    def source(self, sid: str) -> SourceState:
        return self.sources.get(sid) or SourceState()


def _encode(st: State) -> dict:
    return {'schema': SCHEMA, 'revision': st.revision,
            'packages': {k: vars(v) for k, v in sorted(st.packages.items())},
            'sources': {k: vars(v) for k, v in sorted(st.sources.items())}}


def _decode(doc) -> State:
    if not (isinstance(doc, dict) and doc.get('schema') == SCHEMA and set(doc) == {'schema', 'revision', 'packages', 'sources'}
            and type(doc['revision']) is int and doc['revision'] >= 0 and isinstance(doc['packages'], dict) and isinstance(doc['sources'], dict)):
        raise ResourceError(STATE_UNREADABLE, 'not a resource state document')
    pk, sr = {}, {}
    try:
        for k, v in doc['packages'].items():
            p = PackageState(**v)
            if p.acquisition not in ACQUISITION or p.integrity not in INTEGRITY or p.licence not in LICENCE or type(p.enabled) is not bool \
                    or type(p.installed_bytes) is not int or p.installed_bytes < 0:
                raise ValueError(k)
            pk[k] = p
        for k, v in doc['sources'].items():
            s = SourceState(**v)
            if s.qualification not in QUALIFICATION or s.enabled not in (None, True, False):
                raise ValueError(k)
            sr[k] = s
    except (TypeError, ValueError) as e:
        raise ResourceError(STATE_UNREADABLE, f'invalid record {e}') from None
    return State(doc['revision'], pk, sr)


class Store:
    """The persistent state on the creative filesystem. Atomic, revisioned, never auto-reset."""

    def __init__(self, path: str):
        self.path = path

    def load(self) -> State:
        try:
            with open(self.path, encoding='utf-8') as f:
                return _decode(json.load(f))
        except FileNotFoundError:
            return State()
        except (OSError, ValueError) as e:
            raise ResourceError(STATE_UNREADABLE, str(e)) from None

    def save(self, st: State) -> None:
        d = os.path.dirname(self.path) or '.'
        os.makedirs(d, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix='.resources-', dir=d)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump(_encode(st), f, sort_keys=True, separators=(',', ':'))
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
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


def effective(cat: Catalogue, st: State, source_id: str, *, supported_adapters=(), creative_storage_ok: bool = True) -> tuple:
    """(available, reasons). DERIVED from the dimensions; there is no field to set and no force flag. `supported_adapters` is the set of qualified
    adapter identities the appliance has (empty while no engine is selected, so nothing can be effective on engine grounds)."""
    src = cat.sources.get(source_id)
    if src is None:
        return False, (UNKNOWN_RESOURCE,)
    p, s = st.package(src['package_id']), st.source(source_id)
    why = []
    if not creative_storage_ok:
        why.append(CREATIVE_STORAGE_UNAVAILABLE)
    if p.acquisition != 'installed':
        why.append(NOT_INSTALLED)
    if p.integrity != 'verified':
        why.append(INTEGRITY_NOT_VERIFIED)
    if p.licence != 'permitted':
        why.append(LICENCE_NOT_PERMITTED)
    if s.qualification != 'qualified':
        why.append(NOT_QUALIFIED)
    if p.adapter is None or p.adapter not in supported_adapters:
        why.append(NO_SUPPORTED_ENGINE)
    if not p.enabled:
        why.append(PACKAGE_DISABLED)
    if s.enabled is False:
        why.append(DISABLED_BY_OPERATOR)
    return not why, tuple(why)


class Manager:
    """The MANAGEMENT-mode "Sound resources" operations. Pure of audio: nothing here plays, auditions or renders."""

    def __init__(self, cat: Catalogue, store: Store, *, ceiling: int, reserve: int, supported_adapters=()):
        self.cat, self.store, self.ceiling, self.reserve, self.supported = cat, store, ceiling, reserve, tuple(supported_adapters)

    # reads ---------------------------------------------------------------------------------------------------------------------------------
    def _avail(self, st, sid, ctx):
        return effective(self.cat, st, sid, supported_adapters=self.supported, creative_storage_ok=ctx.creative_storage_ok)

    def footprint(self, st: State | None = None) -> int:
        st = st or self.store.load()
        return sum(p.installed_bytes for p in st.packages.values())

    def overview(self, ctx: Context, free_bytes: int | None = None, pending_bytes: int = 0) -> dict:
        st = self.store.load()
        used = self.footprint(st)
        fam: dict = {}
        avail = unavail = 0
        reasons: dict = {}
        for sid, src in self.cat.sources.items():
            ok, why = self._avail(st, sid, ctx)
            f = fam.setdefault(src['family'], {'sources': 0, 'available': 0})
            f['sources'] += 1
            if ok:
                avail += 1
                f['available'] += 1
            else:
                unavail += 1
                for w in why:
                    reasons[w] = reasons.get(w, 0) + 1
        return {'revision': st.revision, 'footprint_bytes': used, 'ceiling_bytes': self.ceiling, 'ceiling_headroom_bytes': max(0, self.ceiling - used - pending_bytes),
                'over_ceiling': used > self.ceiling, 'creative_free_bytes': free_bytes, 'creative_reserve_bytes': self.reserve, 'pending_bytes': pending_bytes,
                'packages': len(self.cat.packages), 'installed_packages': sum(1 for p in st.packages.values() if p.acquisition == 'installed'),
                'sources': len(self.cat.sources), 'available_sources': avail, 'unavailable_sources': unavail, 'unavailable_reasons': dict(sorted(reasons.items())),
                'disabled_sources': sum(1 for s in st.sources.values() if s.enabled is False), 'disabled_packages': sum(1 for p in st.packages.values() if not p.enabled),
                'pending_qualification': sum(1 for sid in self.cat.sources if st.source(sid).qualification != 'qualified'), 'families': dict(sorted(fam.items()))}

    def list_sources(self, ctx: Context, *, family=None, tonal=None, character=None, role=None, text=None, available_only: bool = True) -> list:
        """Musical meaning first (display name and summary); original names are searchable aliases only. Unavailable sources are hidden by default and
        listed, with their reasons, when `available_only` is false."""
        st = self.store.load()
        rows = []
        needle = (text or '').casefold()
        for sid, s in sorted(self.cat.sources.items()):
            ok, why = self._avail(st, sid, ctx)
            if available_only and not ok:
                continue
            if family and s['family'] != family or tonal and s['tonal'] != tonal or character and character not in s['character'] or role and role not in s['roles']:
                continue
            if needle and not any(needle in x.casefold() for x in (s['display_name'], s['summary'], *s['upstream_names'], self.cat.packages[s['package_id']]['display_name'])):
                continue
            rows.append({'source_id': sid, 'label': s['display_name'], 'summary': s['summary'], 'family': s['family'], 'tonal': s['tonal'], 'available': ok, 'reasons': list(why)})
        return rows

    def detail(self, source_id: str, ctx: Context) -> dict:
        s = self.cat.sources.get(source_id)
        if s is None:
            raise ResourceError(UNKNOWN_ID, source_id)
        st = self.store.load()
        pk = self.cat.packages[s['package_id']]
        ok, why = self._avail(st, source_id, ctx)
        ps, ss = st.package(pk['package_id']), st.source(source_id)
        return {'source_id': source_id, 'label': s['display_name'], 'summary': s['summary'], 'upstream_names': list(s['upstream_names']), 'package': pk['display_name'],
                'package_id': pk['package_id'], 'publisher': pk['publisher'], 'capabilities': s['capabilities'], 'recommended_use': s['recommended_use'], 'avoid_when': s['avoid_when'],
                'state': {'acquisition': ps.acquisition, 'integrity': ps.integrity, 'licence': ps.licence, 'qualification': ss.qualification,
                          'operator_enabled': ss.enabled, 'package_enabled': ps.enabled, 'installed_version': ps.installed_version},
                'effective_available': ok, 'unavailable_reasons': list(why),
                'licence_review': {'claimed': pk['licence']['claimed'], 'evidence_url': pk['licence']['evidence_url'], 'attribution': ps.attribution or pk['licence']['attribution'],
                                   'recorded_evidence': ps.licence_evidence, 'verified_for_exact_artifact': ps.licence == 'permitted' and ps.licence_evidence is not None},
                'acquisition': {'route': pk['acquisition']['route'], 'unattended': pk['acquisition']['unattended'], 'official_page': pk['acquisition']['official_page'],
                                'instructions': pk['acquisition']['instructions']}}

    # operations ----------------------------------------------------------------------------------------------------------------------------
    def _admit(self, ctx: Context, *, mutating: bool = True) -> None:
        if ctx.mode != 'MANAGEMENT':
            raise ResourceError(NOT_MANAGEMENT, 'sound resources are managed in MANAGEMENT mode')
        if mutating and (not ctx.idle or ctx.playing):
            raise ResourceError(NOT_IDLE, 'nothing is changed during playback or other activity')

    def _commit(self, st: State, expected_revision: int | None, **changes) -> State:
        if expected_revision is not None and st.revision != expected_revision:
            raise ResourceError(STALE_REVISION, 'the resource state changed since it was shown')
        new = State(st.revision + 1, changes.get('packages', st.packages), changes.get('sources', st.sources))
        self.store.save(new)
        return new

    def set_source_enabled(self, source_id: str, enabled: bool, ctx: Context, expected_revision: int | None = None) -> State:
        self._admit(ctx)
        if source_id not in self.cat.sources:
            raise ResourceError(UNKNOWN_ID, source_id)
        st = self.store.load()
        s = st.source(source_id)
        sources = {**st.sources, source_id: SourceState(s.qualification, False if not enabled else None, s.audition_note)}
        return self._commit(st, expected_revision, sources=sources)

    def set_package_enabled(self, package_id: str, enabled: bool, ctx: Context, expected_revision: int | None = None) -> State:
        """A group switch. It records only the package flag: a child the operator disabled by itself stays disabled when the group is re-enabled."""
        self._admit(ctx)
        if package_id not in self.cat.packages:
            raise ResourceError(UNKNOWN_ID, package_id)
        st = self.store.load()
        p = st.package(package_id)
        packages = {**st.packages, package_id: PackageState(**{**vars(p), 'enabled': bool(enabled)})}
        return self._commit(st, expected_revision, packages=packages)

    def record_installed(self, package_id: str, *, version: str, installed_bytes: int, archive_sha256: str, content_sha256: str, ctx: Context,
                         expected_revision: int | None = None) -> State:
        """Recorded by the provisioning transaction after a verified install. Integrity becomes verified; licence, qualification and enablement are NOT
        touched: an installed package is not available."""
        self._admit(ctx)
        if package_id not in self.cat.packages:
            raise ResourceError(UNKNOWN_ID, package_id)
        st = self.store.load()
        p = st.package(package_id)
        packages = {**st.packages, package_id: PackageState(**{**vars(p), 'acquisition': 'installed', 'integrity': 'verified', 'installed_version': version,
                                                              'installed_bytes': int(installed_bytes), 'archive_sha256': archive_sha256, 'content_sha256': content_sha256})}
        return self._commit(st, expected_revision, packages=packages)

    def record_licence(self, package_id: str, verdict: str, evidence: str, ctx: Context, attribution: str | None = None,
                       expected_revision: int | None = None) -> State:
        self._admit(ctx)
        if package_id not in self.cat.packages or verdict not in LICENCE or verdict == 'pending' or not evidence.strip():
            raise ResourceError(UNKNOWN_ID, 'a verdict other than pending, with the reviewed evidence, for a catalogue package')
        st = self.store.load()
        p = st.package(package_id)
        packages = {**st.packages, package_id: PackageState(**{**vars(p), 'licence': verdict, 'licence_evidence': evidence.strip(), 'attribution': attribution})}
        return self._commit(st, expected_revision, packages=packages)

    def record_qualification(self, source_id: str, result: str, ctx: Context, expected_revision: int | None = None, note: str | None = None) -> State:
        self._admit(ctx)
        if source_id not in self.cat.sources or result not in QUALIFICATION:
            raise ResourceError(UNKNOWN_ID, source_id)
        st = self.store.load()
        s = st.source(source_id)
        sources = {**st.sources, source_id: SourceState(result, s.enabled, note if note is not None else s.audition_note)}
        return self._commit(st, expected_revision, sources=sources)

    def uninstall_preview(self, package_id: str, ctx: Context, dependents=()) -> dict:
        """What an uninstall would do, for the operator to confirm. `dependents` are editable drafts and recipes that pin this package (supplied by the
        creative store). Approved audio and published builds are never affected: they do not depend on the package."""
        self._admit(ctx, mutating=False)
        if package_id not in self.cat.packages:
            raise ResourceError(UNKNOWN_ID, package_id)
        st = self.store.load()
        p = st.package(package_id)
        return {'package_id': package_id, 'reclaims_bytes': p.installed_bytes, 'sources_lost': sorted(s['source_id'] for s in self.cat.sources_of(package_id)),
                'editable_dependents': sorted(dependents), 'approved_audio_affected': False, 'published_builds_affected': False,
                'needs_confirmation': True, 'revision': st.revision}

    def uninstall(self, package_id: str, ctx: Context, *, confirmed: bool, expected_revision: int, remover) -> State:
        """Explicit and confirmed. `remover(package_id)` deletes the installed bytes (injected: the filesystem work is the provisioning transaction's);
        the state changes only after it succeeded. Source enablement choices are kept (a reinstall restores them)."""
        self._admit(ctx)
        if not confirmed:
            raise ResourceError(CONFIRMATION_REQUIRED, 'an uninstall is destructive and needs explicit confirmation')
        if package_id not in self.cat.packages:
            raise ResourceError(UNKNOWN_ID, package_id)
        st = self.store.load()
        if st.revision != expected_revision:
            raise ResourceError(STALE_REVISION, 'the resource state changed since the preview')
        remover(package_id)
        p = st.package(package_id)
        packages = {**st.packages, package_id: PackageState(**{**vars(p), 'acquisition': 'not_installed', 'integrity': 'unknown', 'installed_version': None,
                                                              'installed_bytes': 0, 'archive_sha256': None, 'content_sha256': None})}
        return self._commit(st, None, packages=packages)

    def plan_provisioning(self, package_ids, ctx: Context, *, measured: dict, free_bytes: int | None, pending_bytes: int = 0) -> dict:
        """A preflight of installing the selected packages together: peak footprint (installed total, every expansion, plus the largest single archive that coexists with its
        extraction because staging is serial), the 50 GiB ceiling, the creative free space and its reserve. `measured` maps a package id
        to `{'archive': bytes, 'expanded': bytes}` for those whose sizes are known; the others are reported unknown and the plan never claims they fit.
        It never raises a ceiling, never drops a package and never starts a download."""
        self._admit(ctx, mutating=False)
        st = self.store.load()
        used = self.footprint(st)
        known, unknown, installed_already, manual = [], [], [], []
        for pid in package_ids:
            if pid not in self.cat.packages:
                raise ResourceError(UNKNOWN_ID, pid)
            if st.package(pid).acquisition == 'installed':
                installed_already.append(pid)
                continue
            if self.cat.packages[pid]['acquisition']['route'] not in DIRECT_ROUTES:
                manual.append(pid)
            m = measured.get(pid)
            (known if m else unknown).append(pid)
        add = sum(measured[p]['expanded'] for p in known)
        staging = max((measured[p]['archive'] for p in known), default=0)       # staged serially: at most one archive awaits extraction beside the expansions
        peak = used + add + staging
        conflicts = []
        if used + add > self.ceiling:
            conflicts.append({'kind': 'ceiling', 'over_by_bytes': used + add - self.ceiling})
        if peak > self.ceiling and used + add <= self.ceiling:
            conflicts.append({'kind': 'ceiling_during_staging', 'over_by_bytes': peak - self.ceiling})
        need = add + staging + pending_bytes
        if free_bytes is not None and need > free_bytes - self.reserve:
            conflicts.append({'kind': 'creative_free_space', 'short_by_bytes': need - max(0, free_bytes - self.reserve)})
        return {'selected': list(package_ids), 'already_installed': installed_already, 'operator_assisted': manual, 'size_unknown': unknown,
                'installed_bytes_now': used, 'added_bytes': add, 'peak_bytes': peak, 'ceiling_bytes': self.ceiling, 'creative_reserve_bytes': self.reserve,
                'fits': not conflicts and not unknown, 'fit_asserted': not unknown, 'conflicts': conflicts, 'ceiling_changed': False, 'revision': st.revision,
                'note': 'nothing was fetched or written; unknown sizes are measured from the archives before any commit' if unknown else 'nothing was fetched or written'}

    def reduce_ceiling(self, new_ceiling: int) -> dict:
        """A ceiling lowered below what is installed is reported as a needed operator resolution; nothing is evicted."""
        used = self.footprint()
        return {'needs_operator_resolution': used > new_ceiling, 'over_by_bytes': max(0, used - new_ceiling), 'evicts_anything': False}

    def unavailable(self, row: str) -> tuple:
        """Operations of the management surface that have no executor on this build report their real reason and never success."""
        return (False, CAPABILITY_UNAVAILABLE)
