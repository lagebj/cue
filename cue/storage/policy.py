"""Shared storage policy foundations (ADR 0020, V4.1): measurement, categories, health and the one limit rule.

Pure policy plus one cheap measurement (`statvfs`). No directory walk, no hashing and no write happens here, so
nothing in this module can sit on the GO, STOP, navigation or HID path. The USB cache (ADR 0007) is a category of
this policy and its limit rule is this module's `limit_shortfalls`; there is no second authority.

Units: bytes everywhere inside; GiB/MiB only in `human`, for presentation; percentages are derived from the
MEASURED filesystem capacity, never from the nominal size of the SSD.
"""
import os
import threading
import time
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Callable, Mapping

# Owner-approved display thresholds (V4.1): NORMAL below 85 % used, LOW from 85 %, CRITICAL from 95 %.
LOW_PERCENT = 85
CRITICAL_PERCENT = 95
NORMAL, LOW, CRITICAL, UNKNOWN = 'NORMAL', 'LOW', 'CRITICAL', 'UNKNOWN'
# A storage reading is as fresh as a cue.status v1 / controller snapshot: stale after 2 s (docs/DISPLAY.md).
STALE_AFTER = 2.0

# Stable, machine-readable refusal reasons of the admission decision.
STORAGE_STATE_UNKNOWN = 'STORAGE_STATE_UNKNOWN'
RESERVE_WOULD_BE_BREACHED = 'RESERVE_WOULD_BE_BREACHED'
CATEGORY_CEILING_EXCEEDED = 'CATEGORY_CEILING_EXCEEDED'
ITEM_CEILING_EXCEEDED = 'ITEM_CEILING_EXCEEDED'
CATEGORY_UNKNOWN = 'CATEGORY_UNKNOWN'
COMMIT_EXCEEDS_RESERVATION = 'COMMIT_EXCEEDS_RESERVATION'
RECHECK_EXCEEDS_RESERVATION = 'RECHECK_EXCEEDS_RESERVATION'
RELEASE_EXCEEDS_RESERVATION = 'RELEASE_EXCEEDS_RESERVATION'
RECONCILIATION_REQUIRED = 'RECONCILIATION_REQUIRED'
RESERVATION_UNKNOWN = 'RESERVATION_UNKNOWN'
REQUEST_INVALID = 'REQUEST_INVALID'
TOO_MANY_PENDING = 'TOO_MANY_PENDING'
REFUSAL_REASONS = (STORAGE_STATE_UNKNOWN, RESERVE_WOULD_BE_BREACHED, CATEGORY_CEILING_EXCEEDED, ITEM_CEILING_EXCEEDED,
                   CATEGORY_UNKNOWN, REQUEST_INVALID, TOO_MANY_PENDING, COMMIT_EXCEEDS_RESERVATION, RESERVATION_UNKNOWN,
                   RECHECK_EXCEEDS_RESERVATION, RELEASE_EXCEEDS_RESERVATION, RECONCILIATION_REQUIRED)

GiB = 1 << 30
MiB = 1 << 20


def human(n: int | None) -> str:
    """Operator presentation of a byte count (GiB, MiB or bytes). Internal arithmetic never uses it."""
    if n is None:
        return 'unknown'
    if n >= GiB:
        return f'{n / GiB:.1f} GiB'
    if n >= MiB:
        return f'{n / MiB:.0f} MiB'
    return f'{n} bytes'


def limit_shortfalls(usage: int, free: int, need: int, max_total: int, min_free: int) -> list[str]:
    """The ONE limit rule (ADR 0007, ADR 0020): what stops `need` more allocated bytes being admitted. The texts
    are the cache's historical messages, so existing behaviour and logs keep their meaning."""
    out = []
    if usage + need > max_total:
        out.append(f'cache would reach {usage + need} bytes, over the {max_total} byte limit')
    if free - need < min_free:
        out.append(f'only {free - need} bytes would remain free, below the {min_free} byte reserve')
    return out


@dataclass(frozen=True)
class Sample:
    """One measurement of the filesystem holding the appliance data. `free` is the physical free space and
    `available` what an unprivileged writer may still use (Cue admits against `available`, as the cache always did)."""
    total: int
    free: int
    available: int
    taken: float      # monotonic seconds

    def valid(self) -> bool:
        ints = all(type(v) is int for v in (self.total, self.free, self.available))
        return ints and self.total > 0 and 0 <= self.available <= self.free <= self.total


def measure_fs(path: str, clock: Callable[[], float] = time.monotonic) -> Sample:
    st = os.statvfs(path)
    return Sample(st.f_blocks * st.f_frsize, st.f_bfree * st.f_frsize, st.f_bavail * st.f_frsize, clock())


class Sampler:
    """Collects filesystem readings OFF every real-time path. `refresh` is called by a collector (never by GO, STOP,
    navigation or a HID handler): it measures first and holds the lock only to publish, so a stalled measurement can
    never block `current`, which is O(1) and lock-light. A failed or invalid measurement REMOVES the reading: a
    failure is never read as permission to write, nor as an old healthy state.

    Causal identity (V4.1 remediation F02). Age alone does not say whether a reading reflects a write that finished
    after it was taken. Every measurement and every usage scan begins by taking a number from one logical counter
    (`tick`); a reading carries the number it began with, and a result that began earlier than the one already
    published is discarded, so a delayed collector can never restore capacity that a newer reading has shown consumed.
    The ledger compares these numbers with the counter value it recorded at each commit."""

    def __init__(self, path: str, measure: Callable[[str], Sample] | None = None,
                 clock: Callable[[], float] = time.monotonic):
        self.path = path
        self._clock = clock
        self._measure = measure or (lambda p: measure_fs(p, clock))
        self._lock = threading.Lock()
        self._sample: Sample | None = None
        self._k = 0              # the tick the published reading began with
        self._count = 0
        self.failure: str | None = None

    def tick(self) -> int:
        """Begin a measurement or a usage scan: the number that identifies what it can have observed."""
        with self._lock:
            self._count += 1
            return self._count

    def count(self) -> int:
        with self._lock:
            return self._count

    def refresh(self) -> Sample | None:
        k = self.tick()
        try:
            s = self._measure(self.path)
            if not isinstance(s, Sample) or not s.valid():
                raise ValueError('implausible filesystem reading')
            fail = None
        except (OSError, ValueError) as e:
            s, fail = None, f'{type(e).__name__}'
        with self._lock:
            if k > self._k:                  # an older, delayed result never overwrites a newer one
                self._sample, self._k, self.failure = s, k, fail
        return s

    def observed(self, stale_after: float = STALE_AFTER) -> tuple[Sample | None, int]:
        """(reading, the tick it began with); the reading is None when there is none or it is older than the
        snapshot freshness rule. Freshness by age is necessary, not sufficient: see the class note."""
        with self._lock:
            s, k = self._sample, self._k
        if s is None or self._clock() - s.taken > stale_after or self._clock() < s.taken:
            return None, k
        return s, k

    def current(self, stale_after: float = STALE_AFTER) -> Sample | None:
        return self.observed(stale_after)[0]

    def age(self) -> float | None:
        with self._lock:
            s = self._sample
        return None if s is None else max(0.0, self._clock() - s.taken)


@dataclass(frozen=True)
class Category:
    """A logical storage category. Ceilings are limits, never allocations; `None` means no ceiling beyond the
    global reserve (no speculative number is approved as a default). `managed` says who owns retention:
    'appliance' (technical housekeeping) or 'operator' (musical content)."""
    id: str
    label: str
    managed: str
    ceiling: int | None = None
    item_ceiling: int | None = None


# Technical categories of ADR 0020 and their operator-facing names (docs/STORAGE.md). Future categories are
# registered with `Policy.with_category`; none needs an instrument, synthesis engine or model to exist.
# Owner decision CR-04 (2026-12-29, ADR 0045): the downloaded creative sound-resource ceiling is 50 GiB, up from the earlier 10 GiB figure. A ceiling,
# never a preallocation; it is NOT the creative filesystem reserve (10 GiB, ADR 0044), which stays distinct and unchanged.
SOUND_RESOURCE_CEILING_BYTES = 50 * (1 << 30)          # 53,687,091,200

DEFAULT_CATEGORIES = (
    Category('usb_cache', 'Imported audio', 'appliance'),
    Category('created', 'Created songs and cues', 'operator'),
    Category('creative_working', 'Working drafts and retained takes', 'operator'),
    Category('published', 'Published performances', 'operator'),
    Category('instruments', 'Instrument library', 'operator', ceiling=SOUND_RESOURCE_CEILING_BYTES),   # the sound-resource category (ADR 0045)
    Category('synthesis', 'Synthesis assets', 'operator'),
    Category('models', 'AI models', 'operator'),
    Category('timing', 'Timing knowledge', 'operator', ceiling=1 << 30),     # V4T T2: a ceiling, never a reservation (ADR 0043 section 7)
    Category('temporary', 'Temporary and cache data', 'appliance'),
)


@dataclass(frozen=True)
class Policy:
    reserve_bytes: int
    categories: Mapping[str, Category]

    def __post_init__(self):
        object.__setattr__(self, 'categories', MappingProxyType(dict(self.categories)))

    @classmethod
    def build(cls, reserve_bytes: int, categories=DEFAULT_CATEGORIES) -> 'Policy':
        return cls(reserve_bytes, {c.id: c for c in categories})

    @classmethod
    def from_cache(cls, cache) -> 'Policy':
        """The existing `cache.*` keys keep their meaning: `min_free_bytes` is the global reserve,
        `max_total_bytes` the ceiling of the USB cache category and `max_setlist_bytes` its per-setlist limit."""
        p = cls.build(cache.min_free_bytes)
        return p.with_category(replace(p.categories['usb_cache'], ceiling=cache.max_total_bytes,
                                       item_ceiling=cache.max_setlist_bytes))

    def with_category(self, cat: Category) -> 'Policy':
        cats = dict(self.categories)
        cats[cat.id] = cat
        return Policy(self.reserve_bytes, cats)


@dataclass(frozen=True)
class Health:
    level: str                 # NORMAL | LOW | CRITICAL | UNKNOWN
    admission: str             # open | restricted | unknown
    cause: str | None          # percent | reserve | pending | measurement_unavailable | None
    used_percent: float | None
    capacity: int | None
    free: int | None           # physical free space of the filesystem
    available: int | None      # what Cue may still write at all (filesystem `available`)
    reserve: int
    pending: int               # peak bytes reserved for work already admitted
    admissible: int | None     # available - reserve - pending, never negative: what NEW work may use
    age: float | None

    def indicator(self) -> dict:
        """The compact main-display indicator (spec 8.12.4): level, usage, real free space, admission. Persistent and
        non-blocking by contract: it never interrupts audio and never asks for a decision."""
        return {'level': self.level, 'used_percent': self.used_percent, 'capacity_bytes': self.capacity,
                'free_bytes': self.free, 'available_bytes': self.admissible, 'reserve_bytes': self.reserve,
                'pending_bytes': self.pending, 'admission': self.admission, 'cause': self.cause,
                'age_seconds': None if self.age is None else round(self.age, 3), 'blocking': False}


def used_percent(total: int, free: int) -> float:
    """Percentage used, rounded DOWN to 0.1 so a display never shows a threshold that was not crossed."""
    return (total - free) * 1000 // total / 10


def evaluate(sample: Sample | None, policy: Policy, pending: int = 0, age: float | None = None,
             unresolved: bool = False) -> Health:
    """The health of the storage from one fresh reading. No reading (never measured, failed or stale) is UNKNOWN,
    never zero use, unlimited space or a healthy state. The reserve is checked on its own: reaching it is CRITICAL
    and write-restricted at once, long before 95 % on a disk whose reserve is large."""
    if sample is None or not sample.valid():
        return Health(UNKNOWN, 'unknown', 'measurement_unavailable', None, None, None, None, policy.reserve_bytes, pending,
                      None, age)
    used = sample.total - sample.free
    admissible = max(0, sample.available - policy.reserve_bytes - pending)
    reserve_hit = sample.available <= policy.reserve_bytes
    cause = None
    if reserve_hit:                      # the protected reserve binds first, whatever the percentage says
        level, cause = CRITICAL, 'reserve'
    elif used * 100 >= sample.total * CRITICAL_PERCENT:
        level, cause = CRITICAL, 'percent'
    elif used * 100 >= sample.total * LOW_PERCENT:
        level, cause = LOW, 'percent'
    else:
        level = NORMAL
    if reserve_hit:
        admission = 'restricted'
    elif unresolved:                     # physical bytes beyond an authorisation await a later reading and scan
        admission, cause = 'restricted', cause or 'reconciliation'
    elif admissible == 0:
        admission, cause = 'restricted', cause or 'pending'
    else:
        admission = 'open'
    return Health(level, admission, cause, used_percent(sample.total, sample.free), sample.total, sample.free,
                  sample.available, policy.reserve_bytes, pending, admissible, age)
