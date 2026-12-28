"""Storage domains: which filesystem an allocation really lands on (ADR 0044; optional secondary SSD).

Two logical domains, never physical names: `performance` (everything a published performance depends on; the existing
single filesystem) and `creative` (an OPTIONAL, independent filesystem for working material). This module adds no second
admission policy: each domain is judged by the existing `Policy`, `Sampler` and `Ledger` of ADR 0020, and **one ledger exists
per physical filesystem**, so two configured paths on one filesystem share one reading and one reserve and capacity is never
counted twice. Free space of one domain can never satisfy a request of the other.

Availability is judged by an injected probe (stat, mount point, filesystem UUID). Only a collector calls `refresh`; GO, STOP,
navigation, HID and playback never touch this module, and Cue Core never requires the creative domain: absent, unmounted,
substituted or full creative storage only makes creative requests refuse. The deployed runtime does not use this module yet
(no V2 dependency of ordinary playback).

Not implemented here (planned, ADR 0044): promotion of material between domains and any cross-filesystem durable transaction.
`admit_many` only establishes the reservation contract for such an operation: every affected filesystem is reserved, or none.
"""
import time
from dataclasses import dataclass
from types import MappingProxyType
from typing import Callable

from . import policy as P
from .ledger import Decision, Ledger, Request

PERFORMANCE, CREATIVE = 'performance', 'creative'
DOMAINS = (PERFORMANCE, CREATIVE)          # fixed order: reservations are taken in this order, so they cannot deadlock
LABELS = MappingProxyType({PERFORMANCE: 'Performance storage', CREATIVE: 'Creative storage'})

# Which technical categories may be allocated in which domain (D04: a published performance and everything it depends on is
# performance storage; D05: creative work happens in creative storage). `temporary` exists in both.
DOMAIN_CATEGORIES = MappingProxyType({
    PERFORMANCE: ('usb_cache', 'created', 'published', 'temporary'),
    CREATIVE: ('creative_working', 'instruments', 'synthesis', 'models', 'temporary'),
})

# availability states
AVAILABLE = 'available'
NOT_CONFIGURED = 'not_configured'          # single-SSD installation (D09): not an error
ABSENT = 'absent'                          # configured, but the filesystem is not mounted (or the path is missing)
UNSAFE = 'unsafe'                          # something is mounted there that is not the expected filesystem
SHARED = 'shared'                          # deliberately the same filesystem as performance: one ledger, one reserve

# why a domain is not usable (stable codes)
NOT_MOUNTED = 'NOT_MOUNTED'
PATH_MISSING = 'PATH_MISSING'
NOT_A_MOUNT_POINT = 'NOT_A_MOUNT_POINT'
IDENTITY_UNKNOWN = 'IDENTITY_UNKNOWN'
IDENTITY_MISMATCH = 'IDENTITY_MISMATCH'
SAME_FILESYSTEM_AS_PERFORMANCE = 'SAME_FILESYSTEM_AS_PERFORMANCE'

# additional admission refusals (stable, with policy.REFUSAL_REASONS)
STORAGE_DOMAIN_UNAVAILABLE = 'STORAGE_DOMAIN_UNAVAILABLE'
STORAGE_DOMAIN_UNSAFE = 'STORAGE_DOMAIN_UNSAFE'
CATEGORY_NOT_IN_DOMAIN = 'CATEGORY_NOT_IN_DOMAIN'
STORAGE_DOMAIN_UNKNOWN = 'STORAGE_DOMAIN_UNKNOWN'
DOMAIN_REFUSAL_REASONS = (STORAGE_DOMAIN_UNAVAILABLE, STORAGE_DOMAIN_UNSAFE, CATEGORY_NOT_IN_DOMAIN, STORAGE_DOMAIN_UNKNOWN)

DEFAULT_CREATIVE_RESERVE = 10 * P.GiB      # proposed (ADR 0044), independently configurable, subject to appliance measurement


@dataclass(frozen=True)
class CreativeSpec:
    """The optional creative configuration (`/etc/cue/storage.yaml`, read by `cue.storage_host`). `filesystem_uuid` is the expected filesystem identity: without it no
    filesystem is ever trusted, except a deliberately `shared` one (development, or a single disk)."""
    directory: str
    filesystem_uuid: str | None = None
    reserve_bytes: int = DEFAULT_CREATIVE_RESERVE
    shared: bool = False


@dataclass(frozen=True)
class DomainState:
    domain: str
    state: str
    reason: str | None = None
    device: int | None = None                  # st_dev of the filesystem, when known

    @property
    def usable(self) -> bool:
        return self.state in (AVAILABLE, SHARED)


class Probes:
    """The only questions this module asks the system. The storage package performs no filesystem calls of its own besides
    the one `statvfs` of `policy`; the real implementation is `cue.storage_host.HostProbes` (read-only, collector-side), and tests
    substitute fakes."""

    def stat_dev(self, path: str) -> int:
        """st_dev of `path` (OSError if it does not exist)."""
        raise NotImplementedError

    def is_mount(self, path: str) -> bool:
        raise NotImplementedError

    def fs_uuid(self, dev: int) -> str | None:
        """Lowercase UUID of the filesystem on the block device `dev` (a st_dev), or None if it cannot be known."""
        raise NotImplementedError


def assess_creative(spec: CreativeSpec | None, performance_dev: int | None, probes: Probes) -> DomainState:
    """Is the creative filesystem the one that was configured, mounted, and distinct from the performance filesystem?"""
    if spec is None:
        return DomainState(CREATIVE, NOT_CONFIGURED)
    try:
        dev = probes.stat_dev(spec.directory)
    except OSError:
        return DomainState(CREATIVE, ABSENT, PATH_MISSING)
    if performance_dev is not None and dev == performance_dev:
        if spec.shared:
            return DomainState(CREATIVE, SHARED, None, dev)
        # the directory is on the primary filesystem: the mount is absent. Never measure or write here.
        return DomainState(CREATIVE, ABSENT, NOT_MOUNTED)
    if not probes.is_mount(spec.directory):
        return DomainState(CREATIVE, UNSAFE, NOT_A_MOUNT_POINT, dev)
    if spec.filesystem_uuid is None:
        return DomainState(CREATIVE, UNSAFE, IDENTITY_UNKNOWN, dev)
    found = probes.fs_uuid(dev)
    if found is None:
        return DomainState(CREATIVE, UNSAFE, IDENTITY_UNKNOWN, dev)
    if found != spec.filesystem_uuid.lower():
        return DomainState(CREATIVE, UNSAFE, IDENTITY_MISMATCH, dev)
    return DomainState(CREATIVE, AVAILABLE, None, dev)


@dataclass(frozen=True)
class MultiDecision:
    ok: bool
    reasons: tuple = ()
    decisions: dict = None            # domain -> ledger Decision (or None when not reached)
    tokens: dict = None               # domain -> reservation token, when admitted

    def __bool__(self) -> bool:
        return self.ok


def creative_policy(reserve_bytes: int) -> P.Policy:
    cats = [c for c in P.DEFAULT_CATEGORIES if c.id in DOMAIN_CATEGORIES[CREATIVE]]
    return P.Policy.build(reserve_bytes, cats)


def performance_policy(policy: P.Policy) -> P.Policy:
    """The existing performance policy, restricted to the categories of this domain. Its reserve and ceilings are unchanged."""
    cats = {k: v for k, v in policy.categories.items() if k in DOMAIN_CATEGORIES[PERFORMANCE]}
    return P.Policy(policy.reserve_bytes, cats)


class StorageDomains:
    """One authority over the logical domains. `refresh()` is the collector entry point."""

    def __init__(self, performance_path: str, performance: P.Policy, probes: Probes, creative: CreativeSpec | None = None,
                 measure: Callable[[str], P.Sample] | None = None,
                 clock: Callable[[], float] = time.monotonic):
        self.probes = probes
        self.creative_spec = creative
        self._perf_path = performance_path
        self._measure = measure or (lambda p: P.measure_fs(p, clock))
        shared = creative is not None and creative.shared
        self.performance_policy = performance if shared else performance_policy(performance)   # shared: one ledger serves both
        self.performance_sampler = P.Sampler(performance_path, self._measure, clock)
        self.performance_ledger = Ledger(self.performance_policy, self.performance_sampler)
        self._perf_dev: int | None = None
        self._state = DomainState(CREATIVE, NOT_CONFIGURED)
        self.creative_sampler = self.creative_ledger = self.creative_policy = None
        if creative is not None:
            self.creative_policy = creative_policy(creative.reserve_bytes)
            self.creative_sampler = P.Sampler(creative.directory, self._guarded_measure, clock)
            self.creative_ledger = Ledger(self.creative_policy, self.creative_sampler)

    # -- state ---------------------------------------------------------------------------------------------------------
    def _guarded_measure(self, path: str) -> P.Sample:
        if not self._state.usable or self._state.state == SHARED:
            raise OSError('creative storage is not available')    # never read the underlying primary filesystem as creative
        return self._measure(path)

    def state(self, domain: str) -> DomainState:
        if domain == PERFORMANCE:
            return DomainState(PERFORMANCE, AVAILABLE, None, self._perf_dev)
        if domain == CREATIVE:
            return self._state
        raise KeyError(domain)

    def refresh(self) -> None:
        """Collector only: re-measure the performance filesystem, re-judge the creative filesystem's identity, and measure it
        only if it is the expected, distinct, mounted filesystem. A failure removes its reading (never read as permission)."""
        self.performance_sampler.refresh()
        try:
            self._perf_dev = self.probes.stat_dev(self._perf_path)
        except OSError:
            self._perf_dev = None
        self._state = assess_creative(self.creative_spec, self._perf_dev, self.probes)
        if self.creative_sampler is not None:
            self.creative_sampler.refresh()

    # -- routing: one ledger per physical filesystem ---------------------------------------------------------------------
    def _route(self, domain: str):
        """(ledger, sampler, policy) of the filesystem that really holds this domain, or None when it is not usable."""
        if domain == PERFORMANCE:
            return self.performance_ledger
        if domain == CREATIVE:
            if self._state.state == AVAILABLE:
                return self.creative_ledger
            if self._state.state == SHARED:
                return self.performance_ledger      # the same filesystem: the same reading and the same reserve
            return None
        raise KeyError(domain)

    def ledger(self, domain: str) -> Ledger | None:
        return self._route(domain)

    def _refusal(self, domain: str, request: Request):
        if domain not in DOMAINS:
            return STORAGE_DOMAIN_UNKNOWN
        cats = {request.category, request.staging_category} - {None}
        if not cats <= set(DOMAIN_CATEGORIES[domain]):
            return CATEGORY_NOT_IN_DOMAIN
        if domain == CREATIVE and not self._state.usable:
            return STORAGE_DOMAIN_UNSAFE if self._state.state == UNSAFE else STORAGE_DOMAIN_UNAVAILABLE
        return None

    def admit(self, domain: str, request: Request):
        """Admit against the filesystem the allocation will really occur on. Free space elsewhere is irrelevant."""
        why = self._refusal(domain, request)
        if why:
            return Decision(False, (why,), {'domain': domain, **({'state': self._state.state, 'cause': self._state.reason}
                                                                  if domain == CREATIVE else {})})
        return self._route(domain).admit(request)

    def admit_many(self, requests: dict) -> MultiDecision:
        """Reserve every affected filesystem or none (the future contract of a cross-filesystem operation; nothing here moves
        data). Domains are taken in the fixed order; the first refusal releases everything already reserved."""
        unknown = [d for d in requests if d not in DOMAINS]
        if unknown:
            return MultiDecision(False, (STORAGE_DOMAIN_UNKNOWN,), {}, {})
        got, decisions = {}, {}
        for d in DOMAINS:
            if d not in requests:
                continue
            dec = self.admit(d, requests[d])
            decisions[d] = dec
            if not dec.ok:
                for dd, t in got.items():
                    self._route(dd).release(t, remaining=0)
                return MultiDecision(False, dec.reasons, decisions, {})
            got[d] = dec.token
        return MultiDecision(True, (), decisions, got)

    # -- views: never combined -----------------------------------------------------------------------------------------
    def health(self, domain: str) -> P.Health | None:
        """Health of the filesystem behind the domain; None when the domain is unavailable (never zero use)."""
        if domain == PERFORMANCE:
            led = self.performance_ledger
        elif self._state.usable:
            led = self._route(CREATIVE)
        else:
            return None
        return led.health()

    def summary(self) -> dict:
        """One entry per domain. A missing or unsafe creative domain is `unavailable` with a reason, never 0 % used, and no
        combined percentage exists."""
        out = {}
        for d in DOMAINS:
            st = self.state(d) if d == CREATIVE else DomainState(PERFORMANCE, AVAILABLE)
            h = self.health(d)
            entry = {'domain': d, 'label': LABELS[d], 'availability': st.state, 'reason': st.reason,
                     'categories': list(DOMAIN_CATEGORIES[d]), 'blocking': False}
            if st.state == NOT_CONFIGURED:
                entry['level'] = 'NOT_CONFIGURED'
                entry['indicator'] = None
            elif not st.usable:
                entry['level'] = 'UNAVAILABLE'
                entry['indicator'] = None
            else:
                entry['level'] = h.level
                entry['indicator'] = h.indicator()
                if st.state == SHARED:
                    entry['shares_filesystem_with'] = PERFORMANCE
            out[d] = entry
        return out
