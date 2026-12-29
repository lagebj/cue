"""Storage domains: which filesystem an allocation really lands on (ADR 0044; optional secondary SSD).

Two logical domains, never physical names: `performance` (everything a published performance depends on) and `creative`
(an OPTIONAL, independent filesystem for working material). This module adds no second admission policy and no second
reservation system: each filesystem has exactly one **accounting authority** (`Authority`: one `Ledger`, one `Sampler`, one
writers mutex) built from the existing `Policy`, `Sampler` and `Ledger` of ADR 0020, and a reservation is a thin handle bound
for life to the ledger that created it.

One accounting authority per filesystem (composition with the existing `SharedStorage` of cue/store/shared.py)
    `SharedStorage` is the authority of the performance filesystem (cache + durable store: one ledger, one sampler, one
    usage collector, one writers mutex). `StorageDomains` never builds a second ledger beside it: pass
    `performance=Authority.from_shared(shared)` and the performance domain IS that ledger, sampler and mutex. Only the
    creative filesystem gets its own authority, because it is a different filesystem. Usage collection (`set_usage`, managed
    sources) stays with the owner of each authority. Nothing here is wired into production yet.

Placement versus physical accounting (one registry)
    The registered `Policy` is the only category registry: ids, labels, ownership, ceilings and item ceilings are used as
    registered, never replaced by defaults. `Placement` says, per category, where NEW material may be directed (`new`, first
    entry preferred) and where retained material may already reside and be maintained (`retained`). A request names its domain;
    nothing is ever rerouted. `creative_working` is new work in creative storage, but retained drafts already in the primary
    store stay accounted and manageable there (`retained=True`); instruments, synthesis assets and models never spill onto
    primary storage. A future category (the V4T timing category) is registered with `Policy.with_category` plus a `Placement`.
    A category's ceiling is enforced per accounting authority (a category placed in both domains is bounded separately on
    each filesystem); that is a documented limit, not a combined cap.

No fallback, explicit shared
    Routing is fixed when the object is built. An independent creative domain ALWAYS uses its own authority: when the
    filesystem is absent, substituted or unmeasurable the domain is unavailable and requests refuse; it never falls back to
    primary storage. A deliberately `shared` creative path is a stable configuration: the creative domain is the performance
    authority (one reserve, one ledger) whatever the path later does; if the path stops being on the performance filesystem
    the domain becomes unsafe, it never turns independent.

Identity-bound measurement
    The creative reading comes from ONE open directory: identity (device, mount point, filesystem UUID) and capacity are
    taken from the same descriptor by `Probes.measure`, then the path is re-checked. A reading is published only together
    with an expected identity, atomically and in measurement order (a delayed collector never restores an older state or
    sample), and a failed or mismatching measurement removes both. The primary filesystem is never read as creative.
    A fresh reading says what the filesystem looked like when it was taken. It is NOT permission to write: a mount can vanish
    afterwards. A future creative writer must revalidate the destination identity (`Authority`-level `identify`) and
    `Reservation.recheck` before each large write and treat ENOSPC and ESTALE as normal failures; this PR claims no physical
    write safety beyond that contract.

Reservations
    `admit` returns a `Reservation` holding the originating `Ledger`, its token, the authority name, the filesystem device and
    the mount generation at admission. `recheck`, `expand`, `commit` and `release` go to that ledger whatever the domain's
    state is now, so unmounting, remounting, substitution or a routing change can never make a reservation disappear, migrate
    or settle against another ledger; an unavailable filesystem's pending and unresolved accounting is preserved.
    `admit_many` takes domains in the fixed order (performance, creative) and is all-or-none, rolling back exactly the
    reservations it acquired, also on an exception.

Concurrency and lock order
    ledger lock, then sampler lock (the sampler never calls the ledger); this module holds no lock of its own while it calls a
    ledger, and probes (blocking filesystem calls) run only in `refresh`, a collector entry point, outside every lock. Only the
    collector calls `refresh`; GO, STOP, navigation, HID and playback never touch this module, and Cue Core never requires the
    creative domain.

Not implemented here (planned, ADR 0044): promotion between domains and any cross-filesystem durable transaction.
"""
import threading
import time
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Callable, Mapping

from . import policy as P
from .ledger import Decision, Ledger, Request

PERFORMANCE, CREATIVE = 'performance', 'creative'
DOMAINS = (PERFORMANCE, CREATIVE)          # fixed order: reservations are taken in this order
LABELS = MappingProxyType({PERFORMANCE: 'Performance storage', CREATIVE: 'Creative storage'})


@dataclass(frozen=True)
class Placement:
    """`new`: domains where NEW material of the category may be directed (first = preferred). `retained`: domains where
    existing retained material may reside and be maintained (defaults to `new`). Never a fallback list."""
    new: tuple
    retained: tuple | None = None

    @property
    def resides(self) -> tuple:
        return tuple(dict.fromkeys(self.new + (self.retained if self.retained is not None else self.new)))


DEFAULT_PLACEMENT = MappingProxyType({
    'usb_cache': Placement((PERFORMANCE,)),
    'created': Placement((PERFORMANCE,)),
    'published': Placement((PERFORMANCE,)),                    # D04: every dependency of a performance is primary
    'timing': Placement((PERFORMANCE,)),                       # ADR 0043: canonical timing documents are performance storage, never creative
    'creative_working': Placement((CREATIVE,), (PERFORMANCE, CREATIVE)),   # retained drafts already in the primary store stay there
    'instruments': Placement((CREATIVE,)),
    'synthesis': Placement((CREATIVE,)),
    'models': Placement((CREATIVE,)),
    'temporary': Placement((PERFORMANCE, CREATIVE)),
})


def domain_categories(domain: str, placement: Mapping[str, Placement] = DEFAULT_PLACEMENT, retained: bool = False) -> tuple:
    return tuple(c for c, p in placement.items() if domain in (p.resides if retained else p.new))


DOMAIN_CATEGORIES = MappingProxyType({d: domain_categories(d) for d in DOMAINS})    # where new material may go (defaults)

# availability states
AVAILABLE = 'available'
NOT_CONFIGURED = 'not_configured'          # single-SSD installation (D09): not an error
ABSENT = 'absent'                          # configured, but the filesystem is not mounted (or the path is missing)
UNSAFE = 'unsafe'                          # something is there that is not the expected filesystem, or identity cannot be established
SHARED = 'shared'                          # deliberately the same filesystem as performance: one ledger, one reserve

# why a domain is not usable (stable codes)
NOT_MOUNTED = 'NOT_MOUNTED'
PATH_MISSING = 'PATH_MISSING'
NOT_A_MOUNT_POINT = 'NOT_A_MOUNT_POINT'
IDENTITY_UNKNOWN = 'IDENTITY_UNKNOWN'
IDENTITY_MISMATCH = 'IDENTITY_MISMATCH'
PERFORMANCE_IDENTITY_UNKNOWN = 'PERFORMANCE_IDENTITY_UNKNOWN'
SHARED_PATH_NOT_ON_PERFORMANCE = 'SHARED_PATH_NOT_ON_PERFORMANCE'
MEASUREMENT_FAILED = 'MEASUREMENT_FAILED'
PERFORMANCE_PATH_MISMATCH = 'PERFORMANCE_PATH_MISMATCH'      # the declared path, the authority's path and what its sampler measures are not one filesystem

# additional admission refusals (stable, with policy.REFUSAL_REASONS)
STORAGE_DOMAIN_UNAVAILABLE = 'STORAGE_DOMAIN_UNAVAILABLE'
STORAGE_DOMAIN_UNSAFE = 'STORAGE_DOMAIN_UNSAFE'
CATEGORY_NOT_IN_DOMAIN = 'CATEGORY_NOT_IN_DOMAIN'
STORAGE_DOMAIN_UNKNOWN = 'STORAGE_DOMAIN_UNKNOWN'
STORAGE_DOMAIN_CHANGED = 'STORAGE_DOMAIN_CHANGED'                  # the domain changed while the request was being admitted: nothing is held
STORAGE_AUTHORITY_INCONSISTENT = 'STORAGE_AUTHORITY_INCONSISTENT'  # the performance authority contradicts the declared path or filesystem
DOMAIN_REFUSAL_REASONS = (STORAGE_DOMAIN_UNAVAILABLE, STORAGE_DOMAIN_UNSAFE, CATEGORY_NOT_IN_DOMAIN, STORAGE_DOMAIN_UNKNOWN,
                          STORAGE_DOMAIN_CHANGED, STORAGE_AUTHORITY_INCONSISTENT)

DEFAULT_CREATIVE_RESERVE = 10 * P.GiB      # proposed (ADR 0044), independently configurable, subject to appliance measurement


@dataclass(frozen=True)
class CreativeSpec:
    """The optional creative configuration (`/etc/cue/storage.yaml`, read by `cue.storage_host`). `filesystem_uuid` is the
    expected filesystem identity: without it no filesystem is ever trusted, except a deliberately `shared` one."""
    directory: str
    filesystem_uuid: str | None = None
    reserve_bytes: int = DEFAULT_CREATIVE_RESERVE
    shared: bool = False


@dataclass(frozen=True)
class Identity:
    """What a probe established about one directory: its filesystem's device number, whether the path is the root of a
    mount (not merely a directory on the parent filesystem) and the filesystem UUID (None when it cannot be established)."""
    dev: int
    mount_point: bool
    uuid: str | None = None


@dataclass(frozen=True)
class DomainState:
    domain: str
    state: str
    reason: str | None = None
    device: int | None = None                  # st_dev of the filesystem, when known
    generation: int = 0                        # mount generation: changes when the state or device changes

    @property
    def usable(self) -> bool:
        return self.state in (AVAILABLE, SHARED)


class Probes:
    """The only questions this module asks the system (all blocking, collector side only). The real implementation is
    `cue.storage_host.HostProbes`; tests substitute fakes."""

    def identify(self, path: str) -> Identity:
        """Identity of the directory at `path` (OSError when it does not exist or is not a plain directory path)."""
        raise NotImplementedError

    def measure(self, path: str) -> tuple:
        """(Identity, Sample) taken from ONE open directory, so the capacity is the capacity of the identified filesystem;
        OSError if the mount changed while measuring."""
        raise NotImplementedError


def assess_creative(spec: CreativeSpec | None, perf: Identity | None, found: Identity | None) -> DomainState:
    """Pure judgement. `perf`: identity of the performance filesystem (None: could not be established, so independence
    cannot be assumed). `found`: identity at the creative path (None: missing)."""
    if spec is None:
        return DomainState(CREATIVE, NOT_CONFIGURED)
    if perf is None:
        return DomainState(CREATIVE, UNSAFE, PERFORMANCE_IDENTITY_UNKNOWN)
    if found is None:
        return DomainState(CREATIVE, ABSENT, PATH_MISSING)
    if spec.shared:
        if found.dev == perf.dev:
            return DomainState(CREATIVE, SHARED, None, found.dev)
        return DomainState(CREATIVE, UNSAFE, SHARED_PATH_NOT_ON_PERFORMANCE, found.dev)    # never becomes independent
    if found.dev == perf.dev:
        return DomainState(CREATIVE, ABSENT, NOT_MOUNTED)          # a directory on the primary filesystem: the mount is absent
    if not found.mount_point:
        return DomainState(CREATIVE, UNSAFE, NOT_A_MOUNT_POINT, found.dev)
    if spec.filesystem_uuid is None or found.uuid is None:
        return DomainState(CREATIVE, UNSAFE, IDENTITY_UNKNOWN, found.dev)
    if found.uuid.lower() != spec.filesystem_uuid.lower():
        return DomainState(CREATIVE, UNSAFE, IDENTITY_MISMATCH, found.dev)
    return DomainState(CREATIVE, AVAILABLE, None, found.dev)


class _IdentitySampler(P.Sampler):
    """A `Sampler` whose reading is published together with the domain state it was taken under, in one step, ordered by
    the same logical counter: an older, delayed result never overwrites a newer one, and a reading exists only while the
    state is usable. The reading and the identity come from one `Probes.measure` call (one open directory)."""

    def __init__(self, spec: CreativeSpec, probes: Probes, perf_identify: Callable[[], Identity | None], measure_sample: bool,
                 clock: Callable[[], float]):
        super().__init__(spec.directory, None, clock)
        self._spec, self._probes, self._perf_identify, self._measure_sample = spec, probes, perf_identify, measure_sample
        self._dstate = DomainState(CREATIVE, ABSENT, NOT_MOUNTED)
        self._gen = 0

    def domain_state(self) -> DomainState:
        with self._lock:
            return self._dstate

    def refresh(self) -> P.Sample | None:
        k = self.tick()
        sample, found, denied = None, None, False
        perf1 = self._perf_identify()
        try:
            if self._measure_sample:
                found, sample = self._probes.measure(self._spec.directory)
            else:
                found = self._probes.identify(self._spec.directory)
        except OSError as e:
            sample, denied = None, isinstance(e, PermissionError)
            try:
                found = self._probes.identify(self._spec.directory)       # a failed reading is not an absent disk
            except OSError as e2:
                found, denied = None, denied or isinstance(e2, PermissionError)
        perf2 = self._perf_identify()
        if perf1 != perf2:
            perf1 = None                                   # the performance filesystem changed under us: nothing can be trusted
        st = assess_creative(self._spec, perf1, found)
        if denied and found is None and st.state == ABSENT:
            st = DomainState(CREATIVE, UNSAFE, IDENTITY_UNKNOWN)          # present but unreadable: identity cannot be established
        fail = None
        if st.state == AVAILABLE:
            if not isinstance(sample, P.Sample) or not sample.valid():
                sample, fail = None, MEASUREMENT_FAILED
        else:
            sample, fail = None, st.reason
        with self._lock:
            if k > self._k:                                # ordered by measurement start, state and sample together
                if (st.state, st.device) != (self._dstate.state, self._dstate.device):
                    self._gen += 1
                reason = st.reason or (fail if st.state == AVAILABLE else None)
                self._dstate = DomainState(st.domain, st.state, reason, st.device, self._gen)
                self._sample, self._k, self.failure = sample, k, fail
        return sample


@dataclass(eq=False)
class Authority:
    """The ONE accounting authority of a physical filesystem: its ledger, sampler and physical-writer mutex."""
    name: str
    path: str
    policy: P.Policy
    sampler: P.Sampler
    ledger: Ledger
    writers: threading.RLock = field(default_factory=threading.RLock)

    def __post_init__(self):
        """One coherent authority: its ledger judges with THIS policy against THIS sampler. A mixed-up combination would let an
        object that looks like one authority contradict itself (a ledger with weaker ceilings than the policy that is declared)."""
        if self.ledger.sampler is not self.sampler or self.ledger.policy is not self.policy:
            raise ValueError(f'the {self.name} authority is incoherent: its ledger does not use its policy and sampler')

    @classmethod
    def from_shared(cls, shared, name: str = PERFORMANCE) -> 'Authority':
        """Adopt the existing `SharedStorage` of the performance filesystem: no second ledger, sampler or mutex."""
        return cls(name, shared.path, shared.ledger.policy, shared.sampler, shared.ledger, shared.writers)


@dataclass(frozen=True, eq=False)
class Reservation:
    """A reservation, bound for life to the accounting authority that created it. The ledger-local token alone identifies
    nothing (two ledgers both hand out token 1); this handle carries the ledger itself."""
    domain: str                  # the logical domain the caller asked for
    authority: str               # the accounting authority that holds it
    device: int | None           # the filesystem it was admitted on
    generation: int              # the mount generation at admission
    token: int
    _ledger: Ledger = field(repr=False)

    def recheck(self, remaining: int) -> Decision:
        return self._ledger.recheck(self.token, remaining)

    def expand(self, request: Request) -> Decision:
        return self._ledger.expand(self.token, request)

    def commit(self, actual_bytes: int | None = None, residue=0) -> Decision:
        return self._ledger.commit(self.token, actual_bytes, residue)

    def release(self, remaining=0, residue=None) -> Decision:
        """`remaining=None` (or an unknown report) accounts the whole admitted footprint as unresolved residue: the
        conservative form when the actual bytes on disk cannot be established, for example while the disk is gone."""
        return self._ledger.release(self.token, remaining, residue)


@dataclass(frozen=True)
class DomainDecision:
    ok: bool
    reasons: tuple = ()
    detail: Mapping = field(default_factory=dict)
    reservation: Reservation | None = None

    def __bool__(self) -> bool:
        return self.ok

    @property
    def reason(self) -> str | None:
        return self.reasons[0] if self.reasons else None


@dataclass(frozen=True)
class MultiAdmission:
    ok: bool
    reasons: tuple = ()
    decisions: dict = field(default_factory=dict)         # domain -> DomainDecision (those reached)
    reservations: dict = field(default_factory=dict)      # domain -> Reservation, only when ok

    def __bool__(self) -> bool:
        return self.ok

    def release_all(self, remaining=0) -> None:
        for r in self.reservations.values():
            r.release(remaining)


class StorageDomains:
    """The routing and judgement layer over the per-filesystem authorities. `refresh()` is the collector entry point.

    One source of truth for the performance side. When an existing authority is adopted (`performance=`), the registry policy
    and the path are DERIVED from it (pass `None`), or, if passed, validated strictly against it at construction: the same
    reserve and, for every category that may reside on the performance filesystem, the very same registered definition
    (label, ownership, ceiling, item ceiling); any difference is a `ValueError`, never a silent weakening. At the first collector
    pass the declared path, the authority's path and the filesystem its sampler measures must be one filesystem (compared by
    device identity, not by string); until that is established, and whenever it stops being true, nothing is admitted in either
    domain (`STORAGE_AUTHORITY_INCONSISTENT`) and the creative domain is `unsafe`. A creative filesystem that is the same as the
    one the performance authority measures can never have an authority of its own (it is `absent: NOT_MOUNTED`).

    Admission linearisation. `admit` captures ONE coherent view (domain state with its generation and the consistency verdict),
    acquires the reservation from the originating ledger, then validates that the captured view is still current; otherwise it
    releases exactly the reservation it acquired and refuses with `STORAGE_DOMAIN_CHANGED`. The linearisation point is that
    validation: a reservation is only ever returned for a view that was current immediately after it was acquired, and it
    records the device and generation of that view. No lock is held across a ledger call (lock order: ledger, then sampler)."""

    def __init__(self, performance_path: str | None, policy: P.Policy | None, probes: Probes, creative: CreativeSpec | None = None,
                 measure: Callable[[str], P.Sample] | None = None, clock: Callable[[], float] = time.monotonic,
                 placement: Mapping[str, Placement] | None = None, performance: Authority | None = None):
        self.probes = probes
        self.creative_spec = creative
        self.placement = MappingProxyType({**DEFAULT_PLACEMENT, **(placement or {})})
        self._shared = creative is not None and creative.shared
        self._owns_perf = performance is None
        if performance is None:
            if policy is None or performance_path is None:
                raise ValueError('a performance path and a policy are required unless an existing authority is adopted')
        else:
            performance_path = performance_path or performance.path
            policy = self._validated_policy(policy, performance)
        self._perf_path = performance_path
        unplaced = sorted(set(policy.categories) - set(self.placement))
        self.unplaced_categories = tuple(unplaced)           # registered but placed nowhere: refused everywhere (conservative)
        if performance is None:
            perf_ids = set(policy.categories) if self._shared else set(domain_categories(PERFORMANCE, self.placement, True))
            pol = P.Policy(policy.reserve_bytes, {k: v for k, v in policy.categories.items() if k in perf_ids})
            sampler = P.Sampler(performance_path, measure, clock)
            performance = Authority(PERFORMANCE, performance_path, pol, sampler, Ledger(pol, sampler))
        self.performance = performance
        self._perf_ident: Identity | None = None
        self._fault: str | None = None if self._owns_perf else PERFORMANCE_IDENTITY_UNKNOWN   # adopted: unverified until a pass
        self._perf_lock = threading.Lock()
        self.creative: Authority | None = None
        self._tracker: _IdentitySampler | None = None
        if creative is not None:
            self._tracker = _IdentitySampler(creative, probes, self._identify_perf, not self._shared, clock)
            if self._shared:
                self.creative = performance                    # the same authority, by configuration, for ever
            else:
                ids = set(domain_categories(CREATIVE, self.placement, True)) & set(policy.categories)
                pol = P.Policy(creative.reserve_bytes, {k: v for k, v in policy.categories.items() if k in ids})
                self.creative = Authority(CREATIVE, creative.directory, pol, self._tracker, Ledger(pol, self._tracker))

    def _validated_policy(self, declared: P.Policy | None, auth: Authority) -> P.Policy:
        if declared is None:
            return auth.policy                                  # derived: no second source of truth
        if declared.reserve_bytes != auth.policy.reserve_bytes:
            raise ValueError(f'the declared reserve ({declared.reserve_bytes}) contradicts the adopted authority ({auth.policy.reserve_bytes})')
        need = set(declared.categories) if self._shared else set(domain_categories(PERFORMANCE, self.placement, True)) & set(declared.categories)
        for cid in sorted(need):
            have = auth.policy.categories.get(cid)
            if have != declared.categories[cid]:
                raise ValueError(f'category "{cid}" is registered differently in the adopted authority ({have}) than declared ({declared.categories[cid]})')
        return declared

    # -- identity and consistency ------------------------------------------------------------------------------------------
    def _identify_perf(self) -> Identity | None:
        """The identity of the filesystem the performance authority actually MEASURES."""
        try:
            ident = self.probes.identify(self.performance.sampler.path)
        except OSError:
            ident = None
        with self._perf_lock:
            self._perf_ident = ident
        return ident

    def _consistency(self, measured: Identity | None) -> str | None:
        """Collector side. An owned authority measures the declared path by construction. An adopted one must describe the same
        filesystem as the declared path and as its own path, established by device identity."""
        if self._owns_perf:
            return None
        if measured is None:
            return PERFORMANCE_IDENTITY_UNKNOWN
        try:
            others = [self.probes.identify(p) for p in {self._perf_path, self.performance.path}]
        except OSError:
            return PERFORMANCE_IDENTITY_UNKNOWN
        if any(o.dev != measured.dev for o in others):
            return PERFORMANCE_PATH_MISMATCH
        return None

    # -- state -----------------------------------------------------------------------------------------------------------
    def authority(self, domain: str) -> Authority | None:
        """The accounting authority that holds the domain, whether or not its filesystem is available now (None: not
        configured). It never changes after construction."""
        if domain == PERFORMANCE:
            return self.performance
        if domain == CREATIVE:
            return self.creative
        raise KeyError(domain)

    def ledger(self, domain: str) -> Ledger | None:
        a = self.authority(domain)
        return a.ledger if a else None

    @property
    def performance_policy(self) -> P.Policy:
        return self.performance.policy

    def _view(self, domain: str) -> tuple:
        """One coherent (state, consistency verdict) pair. Each half is read atomically; a verdict change between the two
        reads is caught by the admission validation, never trusted."""
        with self._perf_lock:
            fault = self._fault
        if domain == PERFORMANCE:
            with self._perf_lock:
                dev = self._perf_ident.dev if self._perf_ident else None
            st = DomainState(PERFORMANCE, UNSAFE if fault else AVAILABLE, fault, dev)
        elif domain == CREATIVE:
            st = self._tracker.domain_state() if self._tracker else DomainState(CREATIVE, NOT_CONFIGURED)
            if fault and st.state != NOT_CONFIGURED:
                st = DomainState(CREATIVE, UNSAFE, fault, st.device, st.generation)
        else:
            raise KeyError(domain)
        return st, fault

    def state(self, domain: str) -> DomainState:
        return self._view(domain)[0]

    def refresh(self) -> None:
        """Collector only (may block): re-measure the performance filesystem if this object owns its authority, then judge the
        consistency of an adopted one, then judge and measure the creative filesystem from one open directory and publish state
        and reading together."""
        if self._owns_perf:
            self.performance.sampler.refresh()
        fault = self._consistency(self._identify_perf())
        with self._perf_lock:
            self._fault = fault
        if self._tracker is not None:
            self._tracker.refresh()

    # -- admission --------------------------------------------------------------------------------------------------
    def _refusal(self, domain: str, request: Request, retained: bool, view: tuple):
        if domain not in DOMAINS:
            return STORAGE_DOMAIN_UNKNOWN
        st, fault = view
        if fault:
            return STORAGE_AUTHORITY_INCONSISTENT
        for c in {request.category, request.staging_category} - {None}:
            p = self.placement.get(c)
            if p is None or domain not in (p.resides if retained else p.new):
                return CATEGORY_NOT_IN_DOMAIN
        if domain == CREATIVE and (st.state == NOT_CONFIGURED or not st.usable):
            return STORAGE_DOMAIN_UNSAFE if st.state == UNSAFE else STORAGE_DOMAIN_UNAVAILABLE
        return None

    def admit(self, domain: str, request: Request, retained: bool = False) -> DomainDecision:
        """Admit against the filesystem the allocation will really occur on; free space elsewhere is irrelevant. Never
        reroutes. `retained=True` states that the allocation maintains material already residing in that domain. A successful
        admission is a decision, not permission for a later physical write: a writer revalidates at its write boundaries."""
        view = self._view(domain) if domain in DOMAINS else None
        why = self._refusal(domain, request, retained, view) if view else STORAGE_DOMAIN_UNKNOWN
        if why:
            detail = {'domain': domain}
            if view and domain == CREATIVE:
                detail.update(state=view[0].state, cause=view[0].reason)
            return DomainDecision(False, (why,), detail)
        st = view[0]
        auth = self.authority(domain)
        d = auth.ledger.admit(request)
        if not d.ok:
            return DomainDecision(False, d.reasons, dict(d.detail))
        # linearisation point: the view that justified the admission must still be current now that the reservation exists
        if self._view(domain) != view:
            auth.ledger.release(d.token, 0)                    # exactly the reservation acquired here; nothing was written
            now = self._view(domain)[0]
            return DomainDecision(False, (STORAGE_DOMAIN_CHANGED,), {'domain': domain, 'state': now.state, 'cause': now.reason})
        return DomainDecision(True, (), {}, Reservation(domain, auth.name, st.device, st.generation, d.token, auth.ledger))

    def probe(self, domain: str, requests, retained: bool = False) -> DomainDecision:
        """READ-ONLY planning twin of `admit` (D-CR-10): would these requests be admitted TOGETHER right now, by the very same refusals and the very
        same ledger decision, with nothing reserved afterwards. A domain that is not usable, a category the domain does not hold or an inconsistent
        authority refuses exactly as `admit` does; nothing is rerouted."""
        view = self._view(domain) if domain in DOMAINS else None
        reqs = list(requests)
        if view is None:
            return DomainDecision(False, (STORAGE_DOMAIN_UNKNOWN,), {'domain': domain})
        for r in reqs or [None]:
            why = self._refusal(domain, r, retained, view) if r is not None else None
            if why:
                detail = {'domain': domain}
                if domain == CREATIVE:
                    detail.update(state=view[0].state, cause=view[0].reason)
                return DomainDecision(False, (why,), detail)
        d = self.authority(domain).ledger.probe(reqs)
        return DomainDecision(d.ok, d.reasons, dict(d.detail))

    def creative_root(self) -> tuple:
        """(directory, None) ONLY when the creative filesystem is an INDEPENDENT, currently verified one, else (None, reason). The authority a writer of
        creative material must ask immediately before it creates or writes anything (ADR 0044: a fresh reading is not permission to write): the
        domain must be `available` (a deliberately shared creative path is refused here, so creative resources can never land on the system SSD) and the
        directory must still be the mount point of the filesystem the domain was admitted on. Blocking filesystem identity probe: call at a write
        boundary, never on the playback path."""
        view = self._view(CREATIVE)
        st, fault = view
        if fault or st.state != AVAILABLE:
            return None, STORAGE_AUTHORITY_INCONSISTENT if fault else STORAGE_DOMAIN_UNSAFE if st.state == UNSAFE else STORAGE_DOMAIN_UNAVAILABLE
        auth = self.authority(CREATIVE)
        try:
            ident = self.probes.identify(auth.path)
        except OSError:
            return None, STORAGE_DOMAIN_UNAVAILABLE
        with self._perf_lock:
            perf_dev = self._perf_ident.dev if self._perf_ident else None
        if not ident.mount_point or ident.dev != st.device or ident.dev == perf_dev or perf_dev is None:
            return None, STORAGE_DOMAIN_CHANGED
        return auth.path, None

    def admit_many(self, requests: Mapping[str, Request], retained=()) -> MultiAdmission:
        """All-or-none reservation of every affected filesystem (the future contract of a cross-filesystem operation; nothing
        here moves data). Fixed order; the first refusal, a domain that changed while the others were being admitted, or an
        exception releases exactly the reservations acquired."""
        unknown = [d for d in requests if d not in DOMAINS]
        if unknown:
            return MultiAdmission(False, (STORAGE_DOMAIN_UNKNOWN,))
        got, decisions = {}, {}
        try:
            for d in DOMAINS:
                if d not in requests:
                    continue
                dec = self.admit(d, requests[d], retained=d in retained)
                decisions[d] = dec
                if not dec.ok:
                    for r in got.values():
                        r.release(0)
                    return MultiAdmission(False, dec.reasons, decisions)
                got[d] = dec.reservation
            for d, r in got.items():                           # each domain must still be the one its reservation was admitted for
                st, fault = self._view(d)
                if fault or (st.generation, st.device) != (r.generation, r.device) or (d == CREATIVE and not st.usable):
                    for rr in got.values():
                        rr.release(0)
                    return MultiAdmission(False, (STORAGE_DOMAIN_CHANGED,), decisions)
        except BaseException:
            for r in got.values():
                try:
                    r.release(0)
                except Exception:
                    pass
            raise
        return MultiAdmission(True, (), decisions, got)

    # -- views: never combined ----------------------------------------------------------------------------------------
    def health(self, domain: str) -> P.Health | None:
        """Health of the filesystem behind the domain; None when the domain is unavailable (never zero use)."""
        st = self.state(domain)
        auth = self.authority(domain)
        return auth.ledger.health() if st.usable and auth else None

    def summary(self) -> dict:
        """One entry per domain, built from ONE state snapshot per domain so a concurrent change can never make it raise or
        mix two states; non-blocking (no probe, no filesystem access). A missing or unsafe domain is `unavailable` with a
        reason, never 0 % used, and no combined percentage exists. Pending reservations survive unavailability and are reported."""
        out = {}
        for d in DOMAINS:
            st = self.state(d)
            auth = self.authority(d)
            entry = {'domain': d, 'label': LABELS[d], 'availability': st.state, 'reason': st.reason,
                     'categories': list(domain_categories(d, self.placement)), 'blocking': False}
            if auth is not None:
                entry['pending_bytes'] = auth.ledger.pending()[0]
                entry['unresolved'] = auth.ledger.unresolved()
            if st.state == NOT_CONFIGURED:
                entry['level'] = 'NOT_CONFIGURED'
                entry['indicator'] = None
            elif not st.usable or auth is None:
                entry['level'] = 'UNAVAILABLE'
                entry['indicator'] = None
            else:
                h = auth.ledger.health()
                entry['level'] = h.level
                entry['indicator'] = h.indicator()
                if st.state == SHARED:
                    entry['shares_filesystem_with'] = PERFORMANCE
            out[d] = entry
        return out
