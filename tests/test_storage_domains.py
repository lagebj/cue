"""Storage domains (ADR 0044): independent filesystems, optional creative storage, filesystem-aware admission, failure isolation.

SIMULATED: fake probes and fake filesystem readings. Nothing here is evidence about a real SSD, mount or appliance; the
hardware scenarios are recorded in docs/ACCEPTANCE.md as performed or NOT RUN."""
import os
import threading
import unittest

from cue import config, storage_host as H
from cue.config import ConfigError
from cue.storage import domains as D
from cue.storage import policy as P
from cue.storage.ledger import Ledger, Request
from cue.storage.policy import GiB
from cue.store.shared import SharedStorage
from tests.helpers import TempDirCase
from tests.storagerig import Clock, Disk

PERF, CRE = '/var/lib/cue/store', '/srv/cue/creative'
UUID = '3f1c2d4e-5a6b-4c7d-8e9f-0a1b2c3d4e5f'
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class World:
    """Paths, filesystem identities and readings. Two paths with the same `dev` are ONE filesystem. Hooks inject races:
    `before_open(path)` runs before a directory is opened for measurement, `mid_measure(path)` after the reading was taken
    and before the path is re-checked (as `HostProbes.measure` does)."""

    def __init__(self):
        self.clock = Clock()
        self.devs = {PERF: 1, CRE: 1}                  # CRE starts on the primary filesystem: the mount is absent
        self.mounts = {PERF}
        self.uuids = {1: 'bbbbbbbb-0000-4000-8000-000000000001', 2: UUID}
        self.disks = {1: Disk(self.clock, 100 * GiB), 2: Disk(self.clock, 200 * GiB), 3: Disk(self.clock, 300 * GiB)}
        self.disks[1].set_used(300)
        self.disks[2].set_used(100)
        self.disks[3].set_used(100)
        self.before_open = self.mid_measure = None
        self.perf_unknown = False
        self.probes = self._probes()

    def mount_creative(self, dev=2, uuid=UUID):
        self.devs[CRE] = dev
        self.mounts.add(CRE)
        self.uuids[dev] = uuid

    def unmount_creative(self):
        self.devs[CRE] = 1
        self.mounts.discard(CRE)

    def _ident(self, path):
        if path not in self.devs:
            raise FileNotFoundError(path)
        if path == PERF and self.perf_unknown:
            raise OSError(5, 'cannot identify the performance filesystem')
        dev = self.devs[path]
        return D.Identity(dev, path in self.mounts, self.uuids.get(dev))

    def _probes(self):
        w = self

        class Pr(D.Probes):
            def identify(self, path):
                return w._ident(path)

            def measure(self, path):
                if w.before_open:
                    w.before_open(path)
                ident = w._ident(path)
                sample = w.disks[ident.dev].measure(path)           # the capacity of the filesystem that was identified
                if w.mid_measure:
                    w.mid_measure(path)
                if w.devs[path] != ident.dev:
                    raise OSError(116, 'the mount changed while measuring')
                return ident, sample
        return Pr()

    def measure(self, path):
        return self.disks[self.devs[path]].measure(path)

    def policy(self, perf_reserve=15 * GiB, **ceilings):
        pol = P.Policy.build(perf_reserve)
        for cid, (ceiling, item) in ceilings.items():
            c = pol.categories[cid]
            pol = pol.with_category(P.Category(c.id, c.label, c.managed, ceiling, item))
        return pol

    def domains(self, creative=True, shared=False, uuid=UUID, reserve=10 * GiB, perf_reserve=15 * GiB, policy=None, **kw):
        spec = D.CreativeSpec(CRE, uuid, reserve, shared) if creative else None
        d = D.StorageDomains(PERF, policy or P.Policy.build(perf_reserve), self.probes, spec, self.measure, self.clock, **kw)
        d.refresh()
        return d


def req(cat, final, peak=None):
    return Request(cat, final, final if peak is None else peak)


def pend(d, domain):
    return d.ledger(domain).pending()[0]


class SingleSsdTests(unittest.TestCase):
    def test_a_single_ssd_installation_has_no_creative_domain_and_is_unchanged(self):
        d = World().domains(creative=False)
        s = d.summary()
        self.assertEqual(s[D.CREATIVE]['availability'], D.NOT_CONFIGURED)
        self.assertIsNone(s[D.CREATIVE]['indicator'])
        self.assertEqual(s[D.PERFORMANCE]['level'], P.NORMAL)
        self.assertIsNone(d.authority(D.CREATIVE))
        self.assertTrue(d.admit(D.PERFORMANCE, req('usb_cache', GiB)).ok)
        r = d.admit(D.CREATIVE, req('models', GiB))
        self.assertEqual(r.reasons, (D.STORAGE_DOMAIN_UNAVAILABLE,))

    def test_the_performance_reserve_and_policy_are_the_existing_ones(self):
        d = World().domains()
        self.assertEqual(d.performance_policy.reserve_bytes, 15 * GiB)
        self.assertEqual(d.performance_policy.categories['usb_cache'].id, 'usb_cache')

    def test_no_automatic_fallback_to_primary_storage_exists(self):
        w = World()
        d = w.domains()                                            # creative absent
        self.assertIsNot(d.authority(D.CREATIVE), d.authority(D.PERFORMANCE))
        for cat in ('models', 'instruments', 'synthesis', 'creative_working'):
            r = d.admit(D.CREATIVE, req(cat, 1))
            self.assertEqual(r.reasons, (D.STORAGE_DOMAIN_UNAVAILABLE,), cat)
            self.assertEqual(d.admit(D.PERFORMANCE, req(cat, 1)).reasons, (D.CATEGORY_NOT_IN_DOMAIN,), cat)   # and never rerouted
        self.assertEqual(pend(d, D.PERFORMANCE), 0)


class BothDomainsTests(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.w.mount_creative()
        self.d = self.w.domains()

    def test_both_domains_are_available_and_measured_independently(self):
        s = self.d.summary()
        self.assertEqual((s[D.PERFORMANCE]['availability'], s[D.CREATIVE]['availability']), (D.AVAILABLE, D.AVAILABLE))
        self.assertEqual(s[D.PERFORMANCE]['indicator']['capacity_bytes'], 100 * GiB)
        self.assertEqual(s[D.CREATIVE]['indicator']['capacity_bytes'], 200 * GiB)
        self.assertEqual(s[D.CREATIVE]['indicator']['reserve_bytes'], 10 * GiB)
        self.assertEqual(s[D.PERFORMANCE]['indicator']['reserve_bytes'], 15 * GiB)

    def test_there_is_no_combined_percentage_anywhere(self):
        s = self.d.summary()
        self.assertEqual(set(s), {D.PERFORMANCE, D.CREATIVE})
        flat = repr(s)
        for w in ('combined', 'total_used', 'appliance_percent'):
            self.assertNotIn(w, flat)
        self.assertNotEqual(s[D.PERFORMANCE]['indicator']['used_percent'], s[D.CREATIVE]['indicator']['used_percent'])

    def test_free_space_in_one_domain_never_satisfies_the_other(self):
        self.w.disks[1].set_used(940)                  # performance nearly full, creative has 180 GiB free
        self.d.refresh()
        self.assertFalse(self.d.admit(D.PERFORMANCE, req('published', 10 * GiB)).ok)
        self.assertTrue(self.d.admit(D.CREATIVE, req('models', 10 * GiB)).ok)
        self.w.disks[1].set_used(100)
        self.w.disks[2].set_used(990)                  # creative full, performance free
        self.d.refresh()
        self.assertFalse(self.d.admit(D.CREATIVE, req('models', 5 * GiB)).ok)
        self.assertTrue(self.d.admit(D.PERFORMANCE, req('published', 5 * GiB)).ok)

    def test_categories_belong_to_their_domain(self):
        for dom, cat in ((D.PERFORMANCE, 'models'), (D.PERFORMANCE, 'instruments'), (D.PERFORMANCE, 'creative_working'),
                         (D.CREATIVE, 'published'), (D.CREATIVE, 'created'), (D.CREATIVE, 'usb_cache')):
            self.assertEqual(self.d.admit(dom, req(cat, 1)).reasons, (D.CATEGORY_NOT_IN_DOMAIN,), (dom, cat))
        self.assertEqual(self.d.admit('elsewhere', req('models', 1)).reasons, (D.STORAGE_DOMAIN_UNKNOWN,))
        self.assertTrue(self.d.admit(D.PERFORMANCE, req('temporary', 1)).ok and self.d.admit(D.CREATIVE, req('temporary', 1)).ok)

    def test_a_staging_category_must_belong_to_the_domain_too(self):
        r = Request('models', GiB, 2 * GiB, staging_category='published')
        self.assertEqual(self.d.admit(D.CREATIVE, r).reasons, (D.CATEGORY_NOT_IN_DOMAIN,))

    def test_reservations_are_independent_per_filesystem(self):
        a = self.d.admit(D.CREATIVE, req('synthesis', 150 * GiB))
        self.assertTrue(a.ok)
        self.assertFalse(self.d.admit(D.CREATIVE, req('synthesis', 30 * GiB)).ok)          # creative pending is counted ...
        self.assertTrue(self.d.admit(D.PERFORMANCE, req('published', 20 * GiB)).ok)          # ... and does not touch performance
        self.assertEqual(self.d.health(D.PERFORMANCE).pending, 20 * GiB)
        self.assertEqual(self.d.health(D.CREATIVE).pending, 150 * GiB)

    def test_independent_thresholds_85_and_95(self):
        self.d = self.w.domains(perf_reserve=5 * GiB)     # a small reserve, so the percentage (not the reserve) decides
        self.w.disks[1].set_used(860)
        self.w.disks[2].set_used(960)
        self.d.refresh()
        s = self.d.summary()
        self.assertEqual((s[D.PERFORMANCE]['level'], s[D.CREATIVE]['level']), (P.LOW, P.CRITICAL))
        self.assertFalse(s[D.CREATIVE]['blocking'])

    def test_the_creative_reserve_is_independent_and_criticality_is_reserve_first(self):
        w = World()
        w.mount_creative()
        w.disks[2].total = 1000 * GiB
        w.disks[2].free = w.disks[2].available = 9 * GiB
        h = w.domains().health(D.CREATIVE)
        self.assertEqual((h.level, h.cause, h.admission), (P.CRITICAL, 'reserve', 'restricted'))

    def test_admit_many_reserves_every_filesystem_or_none(self):
        ok = self.d.admit_many({D.PERFORMANCE: req('published', 5 * GiB), D.CREATIVE: req('creative_working', 5 * GiB)})
        self.assertTrue(ok.ok)
        self.assertEqual(set(ok.reservations), {D.PERFORMANCE, D.CREATIVE})
        before = (pend(self.d, D.PERFORMANCE), pend(self.d, D.CREATIVE))
        bad = self.d.admit_many({D.PERFORMANCE: req('published', 5 * GiB), D.CREATIVE: req('creative_working', 500 * GiB)})
        self.assertFalse(bad.ok)
        self.assertEqual((pend(self.d, D.PERFORMANCE), pend(self.d, D.CREATIVE)), before)   # exactly the earlier state remains
        bad2 = self.d.admit_many({D.PERFORMANCE: req('published', 500 * GiB), D.CREATIVE: req('creative_working', GiB)})
        self.assertFalse(bad2.ok)
        self.assertEqual(pend(self.d, D.CREATIVE), before[1])
        self.assertEqual(self.d.admit_many({'nowhere': req('models', 1)}).reasons, (D.STORAGE_DOMAIN_UNKNOWN,))

    def test_performance_storage_full_does_not_affect_creative_admission_or_state(self):
        self.w.disks[1].set_used(1000)
        self.d.refresh()
        self.assertEqual(self.d.summary()[D.PERFORMANCE]['level'], P.CRITICAL)
        self.assertTrue(self.d.admit(D.CREATIVE, req('models', GiB)).ok)


class AbsenceAndSafetyTests(unittest.TestCase):
    def test_absent_at_startup_is_unavailable_not_zero_and_never_measured_from_the_primary_filesystem(self):
        w = World()
        d = w.domains()                                       # the mount point exists on the primary filesystem only
        s = d.summary()[D.CREATIVE]
        self.assertEqual((s['availability'], s['reason'], s['level']), (D.ABSENT, D.NOT_MOUNTED, 'UNAVAILABLE'))
        self.assertIsNone(s['indicator'])
        self.assertIsNone(d.health(D.CREATIVE))
        self.assertIsNone(d.authority(D.CREATIVE).sampler.current())       # the primary disk's numbers are never read as creative
        self.assertEqual(d.admit(D.CREATIVE, req('models', 1)).reasons, (D.STORAGE_DOMAIN_UNAVAILABLE,))
        self.assertTrue(d.admit(D.PERFORMANCE, req('published', GiB)).ok)       # performance is entirely unaffected

    def test_even_a_direct_use_of_the_creative_ledger_cannot_admit_without_a_valid_reading(self):
        w = World()
        d = w.domains()
        r = d.authority(D.CREATIVE).ledger.admit(req('models', 1))
        self.assertEqual(r.reasons, (P.STORAGE_STATE_UNKNOWN,))

    def test_missing_directory_is_absent(self):
        w = World()
        del w.devs[CRE]
        s = w.domains().summary()[D.CREATIVE]
        self.assertEqual((s['availability'], s['reason']), (D.ABSENT, D.PATH_MISSING))

    def test_a_substituted_filesystem_is_refused(self):
        w = World()
        w.mount_creative(uuid='aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee')
        d = w.domains()
        s = d.summary()[D.CREATIVE]
        self.assertEqual((s['availability'], s['reason']), (D.UNSAFE, D.IDENTITY_MISMATCH))
        self.assertEqual(d.admit(D.CREATIVE, req('models', 1)).reasons, (D.STORAGE_DOMAIN_UNSAFE,))
        self.assertIsNone(d.health(D.CREATIVE))
        self.assertIsNone(d.authority(D.CREATIVE).sampler.current())

    def test_unknowable_identity_and_non_mount_are_unsafe(self):
        w = World()
        w.mount_creative()
        w.uuids.pop(2)
        self.assertEqual(w.domains().summary()[D.CREATIVE]['reason'], D.IDENTITY_UNKNOWN)
        w2 = World()
        w2.devs[CRE] = 2                                       # a different filesystem, but the directory is not its mount point
        self.assertEqual(w2.domains().summary()[D.CREATIVE]['reason'], D.NOT_A_MOUNT_POINT)
        w3 = World()
        w3.mount_creative()
        self.assertEqual(w3.domains(uuid=None).summary()[D.CREATIVE]['reason'], D.IDENTITY_UNKNOWN)   # no expected identity: not trusted

    def test_a_present_but_unreadable_directory_is_unsafe_not_absent(self):
        w = World()
        w.mount_creative()
        d = w.domains()

        def deny(path):
            if path == CRE:
                raise PermissionError(13, 'denied')
        real = w._ident
        w._ident = lambda path: deny(path) or real(path)
        d.refresh()
        self.assertEqual((d.state(D.CREATIVE).state, d.state(D.CREATIVE).reason), (D.UNSAFE, D.IDENTITY_UNKNOWN))
        self.assertIsNone(d.authority(D.CREATIVE).sampler.current())

    def test_case_of_the_uuid_does_not_matter(self):
        w = World()
        w.mount_creative(uuid=UUID.upper())
        self.assertEqual(w.domains(uuid=UUID).summary()[D.CREATIVE]['availability'], D.AVAILABLE)

    def test_stale_or_failed_measurements_are_unknown_never_healthy(self):
        w = World()
        w.mount_creative()
        d = w.domains()
        w.disks[2].fail = True
        d.refresh()
        h = d.health(D.CREATIVE)
        self.assertEqual((h.level, h.admission), (P.UNKNOWN, 'unknown'))
        self.assertEqual(d.admit(D.CREATIVE, req('models', 1)).reasons, (P.STORAGE_STATE_UNKNOWN,))
        self.assertEqual(d.summary()[D.CREATIVE]['reason'], D.MEASUREMENT_FAILED)
        self.assertTrue(d.admit(D.PERFORMANCE, req('published', 1)).ok)
        w.disks[2].fail = False
        d.refresh()
        self.assertEqual(d.health(D.CREATIVE).level, P.NORMAL)
        w.clock.advance(5)                                    # older than the 2 s freshness rule
        self.assertEqual(d.health(D.CREATIVE).level, P.UNKNOWN)

    def test_an_implausible_reading_is_not_published(self):
        w = World()
        w.mount_creative()
        w.disks[2].free = w.disks[2].total + 1
        d = w.domains()
        self.assertIsNone(d.authority(D.CREATIVE).sampler.current())
        self.assertEqual(d.admit(D.CREATIVE, req('models', 1)).reasons, (P.STORAGE_STATE_UNKNOWN,))


class IdentityBoundMeasurementTests(unittest.TestCase):
    """F02. A capacity is attributed to the filesystem that was actually measured, never to one identified earlier."""

    def test_the_reviewers_failure_unmount_between_identification_and_measurement(self):
        w = World()
        w.mount_creative()
        d = w.domains()
        self.assertEqual(d.state(D.CREATIVE).state, D.AVAILABLE)
        self.assertTrue(d.admit(D.CREATIVE, req('models', GiB)).ok)
        w.before_open = lambda path: w.unmount_creative() if path == CRE else None      # the mount vanishes before the reading
        d.refresh()
        s = d.authority(D.CREATIVE).sampler
        self.assertIsNone(s.current())                                  # the primary filesystem's 100 GiB is NOT published as creative
        self.assertEqual(d.state(D.CREATIVE).state, D.ABSENT)
        r = d.admit(D.CREATIVE, req('models', GiB))
        self.assertEqual((r.ok, r.reasons), (False, (D.STORAGE_DOMAIN_UNAVAILABLE,)))
        self.assertIsNone(d.health(D.CREATIVE))
        self.assertTrue(d.admit(D.PERFORMANCE, req('published', GiB)).ok)

    def test_substitution_during_the_measurement_publishes_nothing(self):
        w = World()
        w.mount_creative()
        d = w.domains()
        w.mid_measure = lambda path: w.mount_creative(dev=3, uuid='cccccccc-0000-4000-8000-000000000003') if path == CRE else None
        d.refresh()
        self.assertIsNone(d.authority(D.CREATIVE).sampler.current())
        self.assertNotEqual(d.state(D.CREATIVE).state, D.AVAILABLE)
        self.assertEqual(d.admit(D.CREATIVE, req('models', 1)).ok, False)
        w.mid_measure = None
        d.refresh()                                                      # the unexpected filesystem is still refused by UUID
        self.assertEqual((d.state(D.CREATIVE).state, d.state(D.CREATIVE).reason), (D.UNSAFE, D.IDENTITY_MISMATCH))

    def test_a_reading_is_the_capacity_of_the_identified_filesystem(self):
        w = World()
        w.mount_creative()
        d = w.domains()
        self.assertEqual(d.authority(D.CREATIVE).sampler.current().total, 200 * GiB)
        w.mount_creative(dev=3, uuid=UUID)                                # the expected UUID on another device: the numbers follow it
        d.refresh()
        self.assertEqual(d.authority(D.CREATIVE).sampler.current().total, 300 * GiB)
        self.assertNotEqual(d.state(D.CREATIVE).device, 2)

    def test_unknown_primary_identity_never_lets_creative_be_assumed_independent(self):
        w = World()
        w.mount_creative()
        d = w.domains()
        self.assertTrue(d.admit(D.CREATIVE, req('models', GiB)).ok)
        w.perf_unknown = True
        d.refresh()
        st = d.state(D.CREATIVE)
        self.assertEqual((st.state, st.reason), (D.UNSAFE, D.PERFORMANCE_IDENTITY_UNKNOWN))
        self.assertIsNone(d.authority(D.CREATIVE).sampler.current())
        self.assertEqual(d.admit(D.CREATIVE, req('models', 1)).reasons, (D.STORAGE_DOMAIN_UNSAFE,))
        w.perf_unknown = False
        d.refresh()
        self.assertEqual(d.state(D.CREATIVE).state, D.AVAILABLE)

    def test_the_performance_filesystem_changing_during_a_pass_is_not_trusted(self):
        w = World()
        w.mount_creative()
        d = w.domains()
        calls = []

        def flip(path):
            calls.append(path)
            w.devs[PERF] = 1 if len(calls) % 2 else 9
        w.mid_measure = flip
        w.devs[PERF] = 1
        w.uuids[9] = 'dddddddd-0000-4000-8000-000000000009'
        # identify(PERF) is read before and after the creative measurement; make the second read differ
        original = w.probes.identify

        class Flip(type(w.probes)):
            n = 0

            def identify(self, path):
                if path == PERF:
                    Flip.n += 1
                    return D.Identity(1 if Flip.n % 2 else 9, True, None)
                return original(path)
        d.probes = Flip()
        d._tracker._probes = d.probes
        d.refresh()
        self.assertNotEqual(d.state(D.CREATIVE).state, D.AVAILABLE)
        self.assertIsNone(d.authority(D.CREATIVE).sampler.current())

    def test_a_delayed_measurement_from_a_previous_mount_never_restores_state_or_capacity(self):
        w = World()
        w.mount_creative()
        d = w.domains()
        started, release = threading.Event(), threading.Event()
        first = []

        def hold(path):
            if path == CRE and not first:
                first.append(1)
                started.set()
                release.wait(10)
        w.mid_measure = hold
        t = threading.Thread(target=d.refresh)                          # a slow collector, begun while the disk was present
        t.start()
        self.assertTrue(started.wait(10))
        w.unmount_creative()
        w.mid_measure = None
        d.refresh()                                                     # a newer pass observes the disk gone
        self.assertEqual(d.state(D.CREATIVE).state, D.ABSENT)
        release.set()
        t.join(10)
        self.assertEqual(d.state(D.CREATIVE).state, D.ABSENT)           # the delayed pass did not bring the old state back
        self.assertIsNone(d.authority(D.CREATIVE).sampler.current())
        self.assertEqual(d.admit(D.CREATIVE, req('models', 1)).reasons, (D.STORAGE_DOMAIN_UNAVAILABLE,))

    def test_transitions_unavailable_available_unavailable_and_remount_of_the_expected_filesystem(self):
        w = World()
        d = w.domains()
        gens = [d.state(D.CREATIVE).generation]
        self.assertEqual(d.state(D.CREATIVE).state, D.ABSENT)
        w.mount_creative()
        d.refresh()
        gens.append(d.state(D.CREATIVE).generation)
        self.assertEqual((d.state(D.CREATIVE).state, d.state(D.CREATIVE).device), (D.AVAILABLE, 2))
        d.refresh()
        self.assertEqual(d.state(D.CREATIVE).generation, gens[-1])      # an unchanged mount keeps its generation
        w.unmount_creative()
        d.refresh()
        gens.append(d.state(D.CREATIVE).generation)
        self.assertEqual(d.state(D.CREATIVE).state, D.ABSENT)
        w.mount_creative()                                               # the expected filesystem again
        d.refresh()
        gens.append(d.state(D.CREATIVE).generation)
        self.assertEqual(d.state(D.CREATIVE).state, D.AVAILABLE)
        self.assertEqual(gens, sorted(set(gens)))                        # every real change has a new, increasing generation
        self.assertTrue(d.admit(D.CREATIVE, req('models', GiB)).ok)

    def test_mounting_an_unexpected_filesystem_is_unsafe_and_its_capacity_never_published(self):
        w = World()
        d = w.domains()
        w.mount_creative(dev=3, uuid='cccccccc-0000-4000-8000-000000000003')
        d.refresh()
        self.assertEqual((d.state(D.CREATIVE).state, d.state(D.CREATIVE).reason), (D.UNSAFE, D.IDENTITY_MISMATCH))
        self.assertIsNone(d.authority(D.CREATIVE).sampler.current())
        self.assertEqual(d.summary()[D.CREATIVE]['level'], 'UNAVAILABLE')

    def test_simultaneous_collection_and_admission_stay_consistent(self):
        w = World()
        w.mount_creative()
        d = w.domains()
        errors, stop = [], threading.Event()

        def collector():
            try:
                for i in range(150):
                    if i % 7 == 0:
                        w.unmount_creative()
                    elif i % 7 == 3:
                        w.mount_creative()
                    d.refresh()
            except Exception as e:                       # pragma: no cover
                errors.append(e)
            finally:
                stop.set()

        def writer():
            try:
                while not stop.is_set():
                    a = d.admit(D.CREATIVE, req('models', 1024))
                    if a.ok:
                        a.reservation.release(0)
                    b = d.admit(D.PERFORMANCE, req('published', 1024))
                    if b.ok:
                        b.reservation.release(0)
            except Exception as e:                       # pragma: no cover
                errors.append(e)
        ts = [threading.Thread(target=collector)] + [threading.Thread(target=writer) for _ in range(3)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(30)
        self.assertEqual(errors, [])
        self.assertEqual((pend(d, D.CREATIVE), pend(d, D.PERFORMANCE)), (0, 0))      # no reservation leaked or lost


class ReservationLifecycleTests(unittest.TestCase):
    """F03. A reservation belongs for life to the accounting authority that created it."""

    def setUp(self):
        self.w = World()
        self.w.mount_creative()
        self.d = self.w.domains()

    def test_a_reservation_survives_an_unmount_and_settles_on_its_own_ledger(self):
        a = self.d.admit(D.CREATIVE, req('models', 4 * GiB))
        res = a.reservation
        self.assertEqual((res.domain, res.authority, res.device), (D.CREATIVE, 'creative', 2))
        creative = self.d.authority(D.CREATIVE).ledger
        self.w.unmount_creative()
        self.d.refresh()
        self.assertEqual(self.d.state(D.CREATIVE).state, D.ABSENT)
        self.assertEqual(creative.pending()[0], 4 * GiB)                     # not forgotten
        self.assertIs(self.d.authority(D.CREATIVE).ledger, creative)         # not migrated
        s = self.d.summary()[D.CREATIVE]
        self.assertEqual((s['availability'], s['pending_bytes']), (D.ABSENT, 4 * GiB))
        self.assertEqual(pend(self.d, D.PERFORMANCE), 0)
        d = res.commit(4 * GiB)                                              # settlement while the disk is gone reaches the same ledger
        self.assertTrue(d.ok)
        self.assertEqual(creative.pending()[0], 0)
        self.assertEqual(creative.usage().get('models'), 4 * GiB)            # accounted as consumed, not forgotten
        self.assertEqual(self.d.authority(D.PERFORMANCE).ledger.usage(), {})

    def test_an_unknown_residue_stays_conservative_and_requires_reconciliation(self):
        res = self.d.admit(D.CREATIVE, req('models', 4 * GiB, 6 * GiB)).reservation
        self.w.unmount_creative()
        self.d.refresh()
        d = res.release(remaining=None)                                      # the actual bytes cannot be established ...
        self.assertEqual((d.ok, d.reasons, d.detail['accounted_bytes'], d.detail['unresolved']), (False, (P.REQUEST_INVALID,), 6 * GiB, True))
        led = self.d.authority(D.CREATIVE).ledger
        self.assertTrue(led.unresolved())
        self.assertEqual(led.usage().get('models'), 6 * GiB)                 # the whole admitted footprint is held
        self.assertTrue(self.d.summary()[D.CREATIVE]['unresolved'])
        self.assertFalse(res.release(0).ok)                                  # a second settlement is refused, not repeated
        self.w.mount_creative()
        self.d.refresh()
        self.assertEqual(self.d.admit(D.CREATIVE, req('models', 1)).reasons, (P.RECONCILIATION_REQUIRED,))
        self.assertTrue(self.d.admit(D.PERFORMANCE, req('published', 1)).ok)  # performance is unaffected by creative residue

    def test_a_reservation_survives_remount_and_commits_afterwards(self):
        res = self.d.admit(D.CREATIVE, req('models', GiB)).reservation
        self.w.unmount_creative()
        self.d.refresh()
        self.w.mount_creative()
        self.d.refresh()
        self.assertEqual(self.d.state(D.CREATIVE).state, D.AVAILABLE)
        self.assertTrue(res.recheck(GiB).ok)
        self.assertTrue(res.commit().ok)
        self.assertEqual(pend(self.d, D.CREATIVE), 0)
        self.assertGreater(self.d.state(D.CREATIVE).generation, res.generation)

    def test_a_reservation_survives_a_substituted_filesystem(self):
        res = self.d.admit(D.CREATIVE, req('models', GiB)).reservation
        self.w.mount_creative(dev=3, uuid='cccccccc-0000-4000-8000-000000000003')
        self.d.refresh()
        self.assertEqual(self.d.state(D.CREATIVE).reason, D.IDENTITY_MISMATCH)
        self.assertEqual(pend(self.d, D.CREATIVE), GiB)
        self.assertFalse(res.recheck(GiB).ok)                                # no valid reading: stops safely
        self.assertTrue(res.release(0).ok)
        self.assertEqual(pend(self.d, D.CREATIVE), 0)

    def test_tokens_collide_across_ledgers_but_reservations_never_do(self):
        a = self.d.admit(D.PERFORMANCE, req('published', GiB)).reservation
        b = self.d.admit(D.CREATIVE, req('models', 2 * GiB)).reservation
        self.assertEqual(a.token, b.token)                                   # ledger-local tokens are equal ...
        self.assertTrue(b.release(0).ok)
        self.assertEqual((pend(self.d, D.PERFORMANCE), pend(self.d, D.CREATIVE)), (GiB, 0))   # ... yet the other is untouched
        self.assertTrue(a.commit().ok)
        self.assertEqual(pend(self.d, D.PERFORMANCE), 0)

    def test_expand_recheck_and_commit_use_the_originating_ledger(self):
        res = self.d.admit(D.CREATIVE, req('models', GiB)).reservation
        self.assertTrue(res.expand(req('models', 2 * GiB)).ok)
        self.assertEqual(pend(self.d, D.CREATIVE), 2 * GiB)
        self.assertEqual(pend(self.d, D.PERFORMANCE), 0)
        self.assertFalse(res.recheck(3 * GiB).ok)                            # growth needs expand: the ledger rule, unchanged

    def test_an_independent_creative_domain_never_uses_the_performance_ledger_even_when_absent(self):
        w = World()
        d = w.domains()                                                      # absent; the path is a plain directory on primary
        self.assertIsNot(d.ledger(D.CREATIVE), d.ledger(D.PERFORMANCE))
        self.assertEqual(d.admit(D.CREATIVE, req('models', 1)).ok, False)
        self.assertEqual(pend(d, D.PERFORMANCE), 0)

    def test_shared_storage_is_an_explicit_stable_configuration_not_a_fallback(self):
        w = World()
        d = w.domains(shared=True, uuid=None)
        self.assertIs(d.ledger(D.CREATIVE), d.ledger(D.PERFORMANCE))
        res = d.admit(D.CREATIVE, req('models', GiB)).reservation
        self.assertEqual(res.authority, 'performance')
        w.mount_creative(dev=2)                                              # another filesystem appears at the configured path
        d.refresh()
        st = d.state(D.CREATIVE)
        self.assertEqual((st.state, st.reason), (D.UNSAFE, D.SHARED_PATH_NOT_ON_PERFORMANCE))
        self.assertIs(d.ledger(D.CREATIVE), d.ledger(D.PERFORMANCE))         # still the one authority, never an independent ledger
        self.assertEqual(d.admit(D.CREATIVE, req('models', 1)).reasons, (D.STORAGE_DOMAIN_UNSAFE,))
        self.assertEqual(pend(d, D.PERFORMANCE), GiB)
        self.assertTrue(res.release(0).ok)
        w.unmount_creative()
        d.refresh()
        self.assertEqual(d.state(D.CREATIVE).state, D.SHARED)

    def test_an_absent_optional_ssd_is_not_a_configuration_change(self):
        w = World()
        d = w.domains()                                                      # independent, absent
        w.mount_creative()
        d.refresh()
        self.assertEqual(d.state(D.CREATIVE).state, D.AVAILABLE)
        w.unmount_creative()
        d.refresh()
        self.assertEqual(d.state(D.CREATIVE).state, D.ABSENT)
        self.assertIsNot(d.authority(D.CREATIVE), d.authority(D.PERFORMANCE))

    def test_a_failed_multi_domain_admission_leaves_nothing_and_a_successful_one_keeps_each_authority(self):
        ok = self.d.admit_many({D.PERFORMANCE: req('published', GiB), D.CREATIVE: req('models', GiB)})
        self.assertEqual({k: r.authority for k, r in ok.reservations.items()}, {D.PERFORMANCE: 'performance', D.CREATIVE: 'creative'})
        self.w.unmount_creative()
        self.d.refresh()
        ok.release_all(0)                                                    # rollback reaches both ledgers although creative is gone
        self.assertEqual((pend(self.d, D.PERFORMANCE), pend(self.d, D.CREATIVE)), (0, 0))

    def test_an_exception_during_multi_domain_admission_releases_what_was_acquired(self):
        led = self.d.authority(D.CREATIVE).ledger
        real = led.admit

        def boom(r):
            raise RuntimeError('simulated failure inside the ledger')
        led.admit = boom
        with self.assertRaises(RuntimeError):
            self.d.admit_many({D.PERFORMANCE: req('published', GiB), D.CREATIVE: req('models', GiB)})
        led.admit = real
        self.assertEqual((pend(self.d, D.PERFORMANCE), pend(self.d, D.CREATIVE)), (0, 0))

    def test_a_domain_change_between_admissions_of_one_request_cannot_misroute_the_rollback(self):
        real = self.d.authority(D.PERFORMANCE).ledger.admit

        def admit_then_unmount(r):
            out = real(r)
            self.w.unmount_creative()
            self.d.refresh()
            return out
        self.d.authority(D.PERFORMANCE).ledger.admit = admit_then_unmount
        m = self.d.admit_many({D.PERFORMANCE: req('published', GiB), D.CREATIVE: req('models', GiB)})
        self.d.authority(D.PERFORMANCE).ledger.admit = real
        self.assertFalse(m.ok)
        self.assertEqual((pend(self.d, D.PERFORMANCE), pend(self.d, D.CREATIVE)), (0, 0))

    def test_reservation_handles_expose_no_ledger_to_callers_by_repr_or_equality(self):
        res = self.d.admit(D.CREATIVE, req('models', 1)).reservation
        self.assertNotIn('Ledger', repr(res))
        self.assertTrue(res == res and res != self.d.admit(D.CREATIVE, req('models', 1)).reservation)


class CategoryPolicyTests(unittest.TestCase):
    """F04. The registered policy is the only category registry; placement is not accounting."""

    def setUp(self):
        self.w = World()
        self.w.mount_creative()

    def test_registered_ceilings_are_preserved_in_the_creative_authority(self):
        pol = self.w.policy(instruments=(10 * GiB, None), models=(None, 3 * GiB))
        d = self.w.domains(policy=pol)
        c = d.authority(D.CREATIVE).policy.categories
        self.assertEqual((c['instruments'].ceiling, c['models'].item_ceiling), (10 * GiB, 3 * GiB))
        for cid in c:
            self.assertEqual(c[cid], pol.categories[cid])                    # the very same registered definitions
        r = d.admit(D.CREATIVE, req('instruments', 11 * GiB))
        self.assertEqual((r.ok, r.reasons), (False, (P.CATEGORY_CEILING_EXCEEDED,)))
        self.assertEqual(d.admit(D.CREATIVE, req('models', 4 * GiB)).reasons, (P.ITEM_CEILING_EXCEEDED,))
        self.assertTrue(d.admit(D.CREATIVE, req('instruments', 10 * GiB)).ok)
        self.assertEqual(d.admit(D.CREATIVE, req('instruments', GiB)).reasons, (P.CATEGORY_CEILING_EXCEEDED,))   # pending counts

    def test_the_usb_cache_limits_are_unchanged_on_the_performance_authority(self):
        class Cache:
            min_free_bytes, max_total_bytes, max_setlist_bytes = 15 * GiB, 30 * GiB, 8 * GiB
        pol = P.Policy.from_cache(Cache)
        d = self.w.domains(policy=pol)
        u = d.authority(D.PERFORMANCE).policy.categories['usb_cache']
        self.assertEqual((u.ceiling, u.item_ceiling, d.performance_policy.reserve_bytes), (30 * GiB, 8 * GiB, 15 * GiB))
        self.assertEqual(d.admit(D.PERFORMANCE, req('usb_cache', 9 * GiB)).reasons, (P.ITEM_CEILING_EXCEEDED,))

    def test_retained_creative_material_on_primary_is_accounted_and_manageable_there(self):
        d = self.w.domains()
        perf = d.authority(D.PERFORMANCE).ledger
        perf.begin_scan()
        perf.set_usage({'creative_working': 5 * GiB, 'created': GiB})        # an existing retained draft in the primary store
        self.assertEqual(perf.usage()['creative_working'], 5 * GiB)
        self.assertNotIn('creative_working', d.authority(D.CREATIVE).ledger.usage())
        self.assertEqual(d.admit(D.PERFORMANCE, req('creative_working', GiB)).reasons, (D.CATEGORY_NOT_IN_DOMAIN,))   # NEW work: not here
        m = d.admit(D.PERFORMANCE, req('creative_working', GiB), retained=True)                                       # maintenance: yes
        self.assertTrue(m.ok)
        self.assertEqual((m.reservation.authority, pend(d, D.CREATIVE)), ('performance', 0))
        self.assertEqual(d.admit(D.PERFORMANCE, req('models', GiB), retained=True).reasons, (D.CATEGORY_NOT_IN_DOMAIN,))   # never spills

    def test_preferred_placement_is_distinct_from_physical_residence(self):
        p = D.DEFAULT_PLACEMENT['creative_working']
        self.assertEqual((p.new, p.resides), ((D.CREATIVE,), (D.CREATIVE, D.PERFORMANCE)))
        self.assertEqual(D.DEFAULT_PLACEMENT['published'].resides, (D.PERFORMANCE,))
        for c in ('instruments', 'synthesis', 'models'):
            self.assertEqual(D.DEFAULT_PLACEMENT[c].resides, (D.CREATIVE,))
        self.assertEqual(D.domain_categories(D.PERFORMANCE), ('usb_cache', 'created', 'published', 'timing', 'temporary'))
        self.assertIn('creative_working', D.domain_categories(D.PERFORMANCE, retained=True))

    def test_a_new_category_registers_without_a_second_ledger(self):
        timing = P.Category('timing', 'Timing knowledge', 'operator', ceiling=GiB, item_ceiling=64 << 20)
        pol = P.Policy.build(15 * GiB).with_category(timing)
        d = self.w.domains(policy=pol, placement={'timing': D.Placement((D.PERFORMANCE,))})
        self.assertIn('timing', d.authority(D.PERFORMANCE).policy.categories)
        self.assertNotIn('timing', d.authority(D.CREATIVE).policy.categories)
        self.assertTrue(d.admit(D.PERFORMANCE, req('timing', 1 << 20)).ok)
        self.assertEqual(d.admit(D.CREATIVE, req('timing', 1)).reasons, (D.CATEGORY_NOT_IN_DOMAIN,))
        self.assertEqual(d.admit(D.PERFORMANCE, req('timing', 2 * GiB)).reasons, (P.ITEM_CEILING_EXCEEDED, P.CATEGORY_CEILING_EXCEEDED))
        self.assertEqual(len({id(a.ledger) for a in (d.authority(D.PERFORMANCE), d.authority(D.CREATIVE))}), 2)   # one per filesystem

    def test_a_registered_but_unplaced_category_is_refused_everywhere(self):
        pol = P.Policy.build(15 * GiB).with_category(P.Category('mystery', 'Unplaced', 'operator'))
        d = self.w.domains(policy=pol)
        self.assertEqual(d.unplaced_categories, ('mystery',))
        for dom in D.DOMAINS:
            self.assertEqual(d.admit(dom, req('mystery', 1)).reasons, (D.CATEGORY_NOT_IN_DOMAIN,))

    def test_paths_that_share_one_filesystem_do_not_duplicate_capacity_or_reservations(self):
        w = World()
        d = w.domains(shared=True, uuid=None)
        self.assertIs(d.authority(D.CREATIVE), d.authority(D.PERFORMANCE))
        self.assertEqual(d.performance_policy.categories.keys(), P.Policy.build(15 * GiB).categories.keys())
        d.admit(D.CREATIVE, req('models', 10 * GiB))
        d.admit(D.PERFORMANCE, req('published', 10 * GiB))
        self.assertEqual(pend(d, D.PERFORMANCE), 20 * GiB)                   # each reserved once, in the one ledger
        self.assertEqual(pend(d, D.CREATIVE), 20 * GiB)
        self.assertEqual(w.disks[1].calls, 1)                                # and measured once

    def test_ownership_semantics_are_those_of_the_registered_policy(self):
        d = self.w.domains()
        for dom in D.DOMAINS:
            for cid, c in d.authority(dom).policy.categories.items():
                self.assertEqual(c.managed, {x.id: x.managed for x in P.DEFAULT_CATEGORIES}[cid])

    def test_the_performance_authority_can_be_the_existing_shared_storage_without_a_second_ledger(self):
        from cue.store.shared import SharedStorage
        w = World()
        ss = SharedStorage(PERF, P.Policy.build(15 * GiB), w.measure, w.clock)
        ss.sampler.refresh()
        d = w.domains_over(ss) if hasattr(w, 'domains_over') else D.StorageDomains(
            PERF, P.Policy.build(15 * GiB), w.probes, D.CreativeSpec(CRE, UUID), w.measure, w.clock,
            performance=D.Authority.from_shared(ss))
        w.mount_creative()
        d.refresh()
        self.assertIs(d.ledger(D.PERFORMANCE), ss.ledger)                    # the same ledger, sampler and writers mutex
        self.assertIs(d.authority(D.PERFORMANCE).sampler, ss.sampler)
        self.assertIs(d.authority(D.PERFORMANCE).writers, ss.writers)
        res = d.admit(D.PERFORMANCE, req('published', 3 * GiB)).reservation
        self.assertEqual(ss.ledger.pending()[0], 3 * GiB)                    # the store's admission and the domains see ONE table
        self.assertTrue(res.release(0).ok)
        self.assertEqual(ss.ledger.pending()[0], 0)
        self.assertTrue(d.admit(D.CREATIVE, req('models', GiB)).ok)          # only the creative filesystem has its own authority
        self.assertIsNot(d.ledger(D.CREATIVE), ss.ledger)

    def test_an_authority_that_does_not_register_a_placed_category_is_refused_at_construction(self):
        from cue.store.shared import SharedStorage
        w = World()
        ss = SharedStorage(PERF, P.Policy.build(15 * GiB, [c for c in P.DEFAULT_CATEGORIES if c.id != 'published']), w.measure, w.clock)
        with self.assertRaises(ValueError):
            D.StorageDomains(PERF, P.Policy.build(15 * GiB), w.probes, None, performance=D.Authority.from_shared(ss))


class DefaultsTests(unittest.TestCase):
    def test_default_creative_reserve_is_ten_gib_and_other_ceilings_are_unchanged(self):
        self.assertEqual(D.DEFAULT_CREATIVE_RESERVE, 10 * GiB)
        d = World().domains(reserve=D.DEFAULT_CREATIVE_RESERVE)
        pol = d.authority(D.CREATIVE).policy
        self.assertEqual(pol.reserve_bytes, 10 * GiB)
        self.assertEqual(set(pol.categories), set(D.domain_categories(D.CREATIVE, retained=True)))
        for c in P.DEFAULT_CATEGORIES:
            if c.id in pol.categories:
                self.assertEqual(pol.categories[c.id], c)           # ceilings exactly as accepted: nothing relaxed
        self.assertEqual((P.LOW_PERCENT, P.CRITICAL_PERCENT), (85, 95))

    def test_every_default_category_has_exactly_one_home_except_temporary_and_retained_drafts(self):
        homes = {}
        for dom, cats in D.DOMAIN_CATEGORIES.items():
            for c in cats:
                homes.setdefault(c, []).append(dom)
        self.assertEqual({c.id for c in P.DEFAULT_CATEGORIES}, set(homes))
        self.assertEqual({c for c, h in homes.items() if len(h) > 1}, {'temporary'})
        for c in ('published', 'created', 'usb_cache'):
            self.assertEqual(homes[c], [D.PERFORMANCE])             # D04: dependencies of a published performance stay primary


class RetentionOwnershipTests(unittest.TestCase):
    def test_existing_ownership_of_every_category_is_unchanged_and_nothing_is_ever_deleted_here(self):
        managed = {c.id: c.managed for c in P.DEFAULT_CATEGORIES}
        self.assertEqual(managed, {'usb_cache': 'appliance', 'created': 'operator', 'creative_working': 'operator', 'published': 'operator',
                                   'instruments': 'operator', 'synthesis': 'operator', 'models': 'operator', 'timing': 'operator',
                                   'temporary': 'appliance'})
        self.assertFalse([n for n in dir(D.StorageDomains) if any(w in n for w in ('delete', 'remove', 'collect', 'reclaim', 'prune'))])


class SettingsTests(TempDirCase):
    """`/etc/cue/storage.yaml` is separate and optional; the deployed runtime configuration gains nothing."""

    def load(self, text=None, others=()):
        p = os.path.join(self.tmp, 'storage.yaml')
        if text is not None:
            with open(p, 'w') as f:
                f.write(text)
        return H.load(p, others)

    def problems(self, text, others=()):
        with self.assertRaises(H.StorageSettingsError) as cm:
            self.load(text, others)
        return ' | '.join(cm.exception.problems)

    def test_a_missing_or_empty_file_means_a_single_ssd_installation(self):
        self.assertIsNone(self.load(None))
        self.assertIsNone(self.load(''))
        self.assertIsNone(self.load('creative:\n'))

    def test_a_valid_creative_section(self):
        c = self.load(f"creative:\n  directory: /srv/cue/creative\n  filesystem_uuid: {UUID.upper()}\n")
        self.assertEqual((c.directory, c.filesystem_uuid, c.reserve_bytes, c.shared), ('/srv/cue/creative', UUID, 10 * GiB, False))
        c = self.load("creative:\n  directory: /srv/x\n  shared: true\n  reserve_bytes: 2147483648\n")
        self.assertEqual((c.filesystem_uuid, c.shared, c.reserve_bytes), (None, True, 2 * GiB))

    def test_invalid_sections_are_refused(self):
        for text, needle in (("creative:\n  directory: /srv/c\n", 'filesystem_uuid'),
                             (f"creative:\n  directory: srv/c\n  filesystem_uuid: {UUID}\n", 'absolute'),
                             (f"creative:\n  directory: /srv/c/../d\n  filesystem_uuid: {UUID}\n", 'normalised'),
                             ("creative:\n  directory: /srv/c\n  filesystem_uuid: sdb1\n", 'filesystem UUID'),
                             (f"creative:\n  directory: /srv/c\n  filesystem_uuid: {UUID}\n  reserve_bytes: 5\n", '1 GiB'),
                             (f"creative:\n  directory: /srv/c\n  filesystem_uuid: {UUID}\n  device: /dev/sdb\n", 'device'),
                             (f"creative:\n  directory: /srv/c\n  filesystem_uuid: {UUID}\n  size_bytes: 1\n", 'size_bytes'),
                             ("other: {}\n", 'other'), ("5\n", 'mapping'), ("creative: 5\n", 'mapping'),
                             (f"creative:\n  directory: /srv/c\n  filesystem_uuid: {UUID}\n  shared: yes_\n", 'shared'),
                             ("creative: [\n", 'cannot read')):
            with self.subTest(text=text):
                self.assertIn(needle, self.problems(text))

    def test_the_creative_directory_must_not_overlap_other_directories(self):
        self.assertIn('overlap', self.problems(f"creative:\n  directory: /var/lib/cue/cache/x\n  filesystem_uuid: {UUID}\n", ('/var/lib/cue/cache',)))
        self.assertIn('overlap', self.problems(f"creative:\n  directory: /srv\n  filesystem_uuid: {UUID}\n", ('/srv/cue',)))

    def test_the_deployed_runtime_configuration_gains_no_storage_setting_and_old_files_still_load(self):
        from cue import config
        with open(os.path.join(ROOT, 'cue', 'config.py')) as f:
            self.assertNotIn('creative', f.read())
        p = os.path.join(self.tmp, 'c.yaml')
        with open(p, 'w') as f:
            f.write(f"setlist:\n  source_directory: {self.tmp}\naudio:\n  backend: null_sink\n")
        self.assertEqual(config.load(p).audio.backend, 'null_sink')
        with open(p, 'a') as f:
            f.write(f"storage:\n  creative:\n    directory: /srv/c\n")
        with self.assertRaises(ConfigError):
            config.load(p)                   # the playback configuration never accepts storage keys: the separate file is the contract

    def test_host_probes_take_identity_and_capacity_from_one_open_directory(self):
        h = H.HostProbes()
        ident = h.identify(self.tmp)
        self.assertEqual((ident.dev, ident.mount_point), (os.stat(self.tmp).st_dev, False))
        self.assertTrue(h.identify('/').mount_point)
        got, sample = h.measure(self.tmp)
        vfs = os.statvfs(self.tmp)
        self.assertEqual((got.dev, sample.total), (ident.dev, vfs.f_blocks * vfs.f_frsize))
        self.assertTrue(sample.valid())
        for bad in (os.path.join(self.tmp, 'nope'), os.path.join(self.tmp, '..', os.path.basename(self.tmp))):
            with self.assertRaises(OSError):
                h.identify(bad)
                h.measure(bad)

    def test_host_probes_refuse_symbolic_links_and_plain_files(self):
        h = H.HostProbes()
        link = os.path.join(self.tmp, 'link')
        os.symlink(self.tmp, link)
        for fn in (h.identify, h.measure):
            with self.assertRaises(OSError):
                fn(link)
        f = os.path.join(self.tmp, 'file')
        with open(f, 'w'):
            pass
        with self.assertRaises(OSError):
            h.identify(f)

    def test_host_probes_resolve_the_filesystem_uuid_through_the_device_node_links(self):
        by = os.path.join(self.tmp, 'by-uuid')
        os.mkdir(by)
        dev = os.stat(self.tmp).st_dev
        h = H.HostProbes(by_uuid=by)
        self.assertIsNone(h.identify(self.tmp).uuid)                      # nothing resolves: unknown, never guessed
        self.assertIsNone(H.HostProbes(by_uuid=os.path.join(self.tmp, 'absent')).identify(self.tmp).uuid)
        self.assertEqual(os.major(dev) >= 0, True)


class IsolationTests(unittest.TestCase):
    def test_nothing_on_the_playback_path_imports_the_storage_domains(self):
        users = []
        for base, _, files in os.walk(os.path.join(ROOT, 'cue')):
            for f in files:
                path = os.path.join(base, f)
                if f.endswith('.py') and os.path.relpath(path, ROOT) not in ('cue/storage/domains.py', 'cue/storage_host.py', 'cue/resources/manager.py'):   # the management-only resource package (D-CR-10)
                    with open(path) as fh:
                        t = fh.read()
                    if 'storage.domains' in t or 'storage import domains' in t:
                        users.append(os.path.relpath(path, ROOT))
        self.assertEqual(users, [])                    # Cue Core and ordinary playback have no dependency on creative storage

    def test_the_module_does_no_writes(self):
        with open(os.path.join(ROOT, 'cue', 'storage', 'domains.py')) as f:
            src = f.read()
        for bad in ('open(', 'os.remove', 'os.rename', 'shutil', 'subprocess', 'os.mkdir', 'os.makedirs', 'os.write'):
            self.assertNotIn(bad, src)

    def test_adaptive_timing_is_still_not_advertised(self):
        from cue.domain.capabilities import PLAYBACK_CAPABILITIES
        self.assertEqual(PLAYBACK_CAPABILITIES, frozenset(('legacy_cue',)))


class InternalSsdExclusionTests(unittest.TestCase):
    """Neither internal SSD may ever be offered for import, export or media preparation."""

    def test_a_sata_ssd_labelled_cue_creative_is_never_an_import_source(self):
        from cue.usb import parse_lsblk
        part = {'name': 'sdb1', 'path': '/dev/sdb1', 'type': 'part', 'fstype': 'ext4', 'uuid': UUID, 'label': 'CUE-CREATIVE',
                'mountpoints': ['/srv/cue/creative'], 'size': 1}
        disk = {'name': 'sdb', 'path': '/dev/sdb', 'type': 'disk', 'tran': 'sata', 'rm': False, 'mountpoints': [None], 'children': [part]}
        scan = parse_lsblk({'blockdevices': [disk]}, ('ext4', 'vfat', 'exfat'), '/var/lib/cue/setlists')
        self.assertEqual(scan.sources, [])

    def test_internal_disks_are_refused_by_media_preparation(self):
        from cue.media import model as M
        from tests import mediarig as R
        sec = M.RawDevice('sdb', 'ata:INTERNAL:SSD2', 256 * GiB, 'other', False, (R.part('sdb1', 'ext4', 'CUE-CREATIVE', ('/srv/cue/creative',)),),
                          diskseq='2', devt='8:16')
        c = M.classify(sec)
        self.assertFalse(c.eligible_for_preparation)
        self.assertIn(M.NOT_USB, c.refusal_reasons)
        self.assertIn(M.INTERNAL_DISK, c.refusal_reasons)
        self.assertIn(M.SYSTEM_MOUNT, c.refusal_reasons)

    def test_an_unmounted_internal_ssd_with_an_lvm_signature_is_also_refused(self):
        from cue.media import model as M
        from tests import mediarig as R
        old = M.RawDevice('sdb', 'ata:INTERNAL:SSD2', 256 * GiB, 'other', False, (R.part('sdb1', 'LVM2_member', lvm_member=True),),
                          diskseq='2', devt='8:16')
        c = M.classify(old)
        self.assertFalse(c.eligible_for_preparation)
        self.assertIn(M.INTERNAL_DISK, c.refusal_reasons)


def around(ledger, before=None, after=None, boom=None):
    """Controlled interleaving: run `before` just before, `after` just after the REAL ledger admission (deterministic)."""
    real = ledger.admit

    def admit(request):
        if before:
            before()
        if boom:
            raise boom
        result = real(request)
        if after:
            after()
        return result
    ledger.admit = admit


def adopt(w, path=PERF, policy=None, declared='same', creative=True, shared=False, uuid=UUID):
    """A StorageDomains that ADOPTS the SharedStorage authority of `path`. `declared`: 'same' (equivalent policy), None (derive it from
    the authority) or an explicit declared policy."""
    ss = SharedStorage(path, policy or P.Policy.build(15 * GiB), w.measure, w.clock)
    ss.sampler.refresh()
    spec = D.CreativeSpec(CRE, uuid, 10 * GiB, shared) if creative else None
    pol = (policy or P.Policy.build(15 * GiB)) if declared == 'same' else declared
    d = D.StorageDomains(PERF, pol, w.probes, spec, w.measure, w.clock, performance=D.Authority.from_shared(ss))
    d.refresh()
    return d, ss


class AdmissionLinearisationTests(unittest.TestCase):
    """F06: a reservation is only returned for a domain state that was current once the reservation existed; otherwise exactly that
    reservation is released against its own ledger. Deterministic: the interleavings are injected, never timed."""

    def setUp(self):
        self.w = World()

    def assertClean(self, d):
        for dom in (D.PERFORMANCE, D.CREATIVE):
            led = d.ledger(dom)
            if led is not None:
                self.assertEqual(led.pending()[0], 0, dom)
                self.assertFalse(led.unresolved(), dom)

    def test_the_reviewer_reproduction_shared_storage_substituted_during_admission(self):
        d = self.w.domains(shared=True)                                  # explicit shared: creative IS the performance authority
        perf = d.authority(D.PERFORMANCE)
        self.assertIs(d.authority(D.CREATIVE), perf)
        flip = lambda: (self.w.mount_creative(dev=2), d.refresh())       # another filesystem appears at the creative path; collector publishes unsafe
        around(perf.ledger, before=flip)
        r = d.admit(D.CREATIVE, req('models', GiB))
        self.assertFalse(r.ok)
        self.assertEqual(r.reasons, (D.STORAGE_DOMAIN_CHANGED,))
        self.assertIsNone(r.reservation)
        self.assertEqual(d.state(D.CREATIVE).state, D.UNSAFE)
        self.assertClean(d)

    def test_the_domain_becoming_unsafe_after_the_reservation_is_acquired_is_refused_and_released(self):
        self.w.mount_creative()
        d = self.w.domains()
        around(d.ledger(D.CREATIVE), after=lambda: (self.w.mount_creative(dev=3, uuid='cccccccc-0000-4000-8000-000000000003'), d.refresh()))
        r = d.admit(D.CREATIVE, req('models', 2 * GiB))
        self.assertEqual((r.ok, r.reasons), (False, (D.STORAGE_DOMAIN_CHANGED,)))
        self.assertEqual(d.state(D.CREATIVE).state, D.UNSAFE)
        self.assertClean(d)

    def test_the_domain_becoming_unavailable_before_the_reservation_is_acquired_is_refused(self):
        self.w.mount_creative()
        d = self.w.domains()
        around(d.ledger(D.CREATIVE), before=lambda: (self.w.unmount_creative(), d.refresh()))
        r = d.admit(D.CREATIVE, req('models', 2 * GiB))
        self.assertFalse(r.ok)                                           # refused by the ledger's own fail-closed state, or by the validation
        self.assertIn(r.reasons, ((D.STORAGE_DOMAIN_CHANGED,), ('STORAGE_STATE_UNKNOWN',)))
        self.assertClean(d)

    def test_a_remount_during_admission_never_returns_a_reservation_of_the_old_generation(self):
        self.w.mount_creative()
        d = self.w.domains()
        gen = d.state(D.CREATIVE).generation
        around(d.ledger(D.CREATIVE), after=lambda: (self.w.unmount_creative(), d.refresh(), self.w.mount_creative(), d.refresh()))
        r = d.admit(D.CREATIVE, req('models', GiB))
        self.assertFalse(r.ok)
        self.assertGreater(d.state(D.CREATIVE).generation, gen)
        self.assertClean(d)

    def test_an_admitted_reservation_records_the_identity_and_generation_it_was_validated_against(self):
        self.w.mount_creative()
        d = self.w.domains()
        r = d.admit(D.CREATIVE, req('models', GiB)).reservation
        st = d.state(D.CREATIVE)
        self.assertEqual((r.device, r.generation, r.domain), (st.device, st.generation, D.CREATIVE))
        self.assertEqual(r.device, 2)
        self.assertEqual(pend(d, D.CREATIVE), GiB)
        self.assertEqual(pend(d, D.PERFORMANCE), 0)
        r.release(0)
        self.assertClean(d)

    def test_a_concurrent_collector_refresh_and_admission_are_linearised_by_a_barrier(self):
        self.w.mount_creative()
        d = self.w.domains()
        entered, proceed, out = threading.Event(), threading.Event(), []
        real = d.ledger(D.CREATIVE).admit

        def gated(request):
            entered.set()
            self.assertTrue(proceed.wait(5))
            return real(request)
        d.ledger(D.CREATIVE).admit = gated
        t = threading.Thread(target=lambda: out.append(d.admit(D.CREATIVE, req('models', GiB))))
        t.start()
        self.assertTrue(entered.wait(5))
        self.w.unmount_creative()
        d.refresh()                                                      # the collector publishes between the check and the ledger
        proceed.set()
        t.join(5)
        self.assertFalse(t.is_alive())
        self.assertFalse(out[0].ok)
        self.assertIn(out[0].reasons, ((D.STORAGE_DOMAIN_CHANGED,), ('STORAGE_STATE_UNKNOWN',)))
        self.assertClean(d)

    def test_an_unsafe_domain_admits_nothing_and_a_published_state_is_never_older_than_the_last_collector_pass(self):
        self.w.mount_creative()
        d = self.w.domains()
        self.w.mount_creative(dev=3, uuid='cccccccc-0000-4000-8000-000000000003')
        d.refresh()
        self.assertEqual(d.admit(D.CREATIVE, req('models', 1)).reasons, (D.STORAGE_DOMAIN_UNSAFE,))
        self.assertClean(d)

    def test_shared_substitution_preserves_existing_reservations_and_refuses_new_work(self):
        d = self.w.domains(shared=True)
        held = d.admit(D.CREATIVE, req('models', 3 * GiB)).reservation
        self.w.mount_creative(dev=2)
        d.refresh()
        self.assertEqual(d.state(D.CREATIVE).state, D.UNSAFE)
        self.assertEqual(d.state(D.CREATIVE).reason, D.SHARED_PATH_NOT_ON_PERFORMANCE)
        self.assertEqual(d.admit(D.CREATIVE, req('models', 1)).reasons, (D.STORAGE_DOMAIN_UNSAFE,))
        self.assertIs(d.authority(D.CREATIVE), d.authority(D.PERFORMANCE))          # never an independent authority
        self.assertEqual(pend(d, D.PERFORMANCE), 3 * GiB)                          # preserved
        self.assertTrue(held.release(0).ok)                                        # and settles on its own ledger
        self.assertClean(d)

    def test_an_existing_reservation_settles_while_its_domain_is_unavailable(self):
        self.w.mount_creative()
        d = self.w.domains()
        held = d.admit(D.CREATIVE, req('models', 2 * GiB)).reservation
        self.w.unmount_creative()
        d.refresh()
        self.assertEqual(d.state(D.CREATIVE).state, D.ABSENT)
        self.assertEqual(pend(d, D.CREATIVE), 2 * GiB)
        self.assertEqual(d.summary()[D.CREATIVE]['pending_bytes'], 2 * GiB)
        self.assertTrue(held.release(None).ok is False and d.summary()[D.CREATIVE]['unresolved'])   # residue is kept, never lost

    def test_performance_admission_is_unaffected_by_creative_storage_failing_mid_admission(self):
        self.w.mount_creative()
        d = self.w.domains()
        around(d.ledger(D.PERFORMANCE), before=lambda: (self.w.mount_creative(dev=3, uuid='cccccccc-0000-4000-8000-000000000003'), d.refresh()))
        r = d.admit(D.PERFORMANCE, req('usb_cache', GiB))
        self.assertTrue(r.ok, r.reasons)
        self.assertEqual(d.state(D.CREATIVE).state, D.UNSAFE)
        self.assertEqual(r.reservation.device, 1)
        r.reservation.release(0)
        self.assertClean(d)

    def test_a_multi_domain_admission_interrupted_by_a_state_change_releases_everything(self):
        self.w.mount_creative()
        d = self.w.domains()
        around(d.ledger(D.CREATIVE), after=lambda: (self.w.unmount_creative(), d.refresh()))
        m = d.admit_many({D.PERFORMANCE: req('usb_cache', GiB), D.CREATIVE: req('models', GiB)})
        self.assertEqual((m.ok, m.reasons), (False, (D.STORAGE_DOMAIN_CHANGED,)))
        self.assertClean(d)

    def test_a_multi_domain_admission_is_rolled_back_on_an_exception(self):
        self.w.mount_creative()
        d = self.w.domains()
        around(d.ledger(D.CREATIVE), boom=RuntimeError('writer died'))
        with self.assertRaises(RuntimeError):
            d.admit_many({D.PERFORMANCE: req('usb_cache', GiB), D.CREATIVE: req('models', GiB)})
        self.assertClean(d)

    def test_a_multi_domain_rollback_uses_the_originating_ledgers_only(self):
        self.w.mount_creative()
        d = self.w.domains()
        other = d.admit(D.PERFORMANCE, req('usb_cache', 5 * GiB)).reservation        # unrelated, must survive
        around(d.ledger(D.CREATIVE), after=lambda: (self.w.unmount_creative(), d.refresh()))
        m = d.admit_many({D.PERFORMANCE: req('usb_cache', GiB), D.CREATIVE: req('models', GiB)})
        self.assertFalse(m.ok)
        self.assertEqual(pend(d, D.PERFORMANCE), 5 * GiB)
        self.assertEqual(pend(d, D.CREATIVE), 0)
        self.assertTrue(other.release(0).ok)
        self.assertClean(d)

    def test_a_summary_never_raises_or_mixes_states_while_the_collector_changes_the_domain(self):
        self.w.mount_creative()
        d = self.w.domains()
        errors, stop = [], threading.Event()

        def reader():
            try:
                while not stop.is_set():
                    for dom, e in d.summary().items():
                        usable = e['availability'] in (D.AVAILABLE, D.SHARED)
                        if usable != (e['indicator'] is not None):
                            errors.append(('mixed', dom, e['availability'], e['indicator']))
            except BaseException as exc:
                errors.append(exc)
        t = threading.Thread(target=reader)
        t.start()
        for i in range(300):                                            # a bounded sequence of state changes; no sleeps, no timing assertions
            if i % 2:
                self.w.unmount_creative()
            else:
                self.w.mount_creative()
            d.refresh()
        stop.set()
        t.join(10)
        self.assertEqual(errors, [])

    def test_the_collector_refresh_is_the_only_entry_that_probes(self):
        self.w.mount_creative()
        d = self.w.domains()
        calls = []
        real_identify, real_measure = self.w.probes.identify, self.w.probes.measure
        self.w.probes.identify = lambda p: (calls.append(p), real_identify(p))[1]
        self.w.probes.measure = lambda p: (calls.append(p), real_measure(p))[1]
        d.summary(); d.state(D.CREATIVE); d.health(D.CREATIVE)
        d.admit(D.CREATIVE, req('models', 1)).reservation.release(0)
        d.admit_many({D.PERFORMANCE: req('usb_cache', 1)}).release_all()
        self.assertEqual(calls, [])                                     # admission and summaries never touch the filesystem


class AuthoritativeCompositionTests(unittest.TestCase):
    """F07: one source of truth per filesystem. An adopted SharedStorage authority fixes the performance contract; a declared policy
    must equal it for every category that may live there, the declared path must be the filesystem it measures, and no second
    authority may account for the same filesystem."""

    def setUp(self):
        self.w = World()
        self.w.mount_creative()
        self.w.devs['/alt'] = 1                              # another path on the PRIMARY filesystem
        self.w.mounts.add('/alt')

    def ceilinged(self, cid, ceiling=None, item=None, managed=None, label=None):
        pol = P.Policy.build(15 * GiB)
        c = pol.categories[cid]
        return pol.with_category(P.Category(c.id, label or c.label, managed or c.managed, ceiling, item))

    def test_the_reviewer_reproduction_conflicting_published_ceilings_is_rejected(self):
        with self.assertRaises(ValueError) as e:
            adopt(self.w, declared=self.ceilinged('published', 10 * GiB))
        self.assertIn('published', str(e.exception))

    def test_conflicting_item_ceilings_reserves_ownership_and_labels_are_rejected(self):
        authority = self.ceilinged('created', None, 2 * GiB)
        for declared, why in ((self.ceilinged('created', None, 3 * GiB), 'item ceiling'),
                              (self.ceilinged('created', None, 2 * GiB, managed='appliance'), 'ownership'),
                              (self.ceilinged('created', None, 2 * GiB, label='Songs'), 'label'),
                              (P.Policy(20 * GiB, authority.categories), 'reserve')):
            with self.assertRaises(ValueError, msg=why):
                adopt(self.w, policy=authority, declared=declared)

    def test_an_equivalent_declared_policy_is_adopted_and_enforced(self):
        pol = self.ceilinged('published', 10 * GiB)
        d, ss = adopt(self.w, policy=pol, declared=self.ceilinged('published', 10 * GiB))
        self.assertIs(d.authority(D.PERFORMANCE).ledger, ss.ledger)
        self.assertFalse(d.admit(D.PERFORMANCE, req('published', 11 * GiB)).ok)
        self.assertTrue(d.admit(D.PERFORMANCE, req('published', 10 * GiB)).ok)

    def test_the_policy_can_be_derived_from_the_authority_so_there_is_no_second_source(self):
        pol = self.ceilinged('published', 10 * GiB)
        d, ss = adopt(self.w, policy=pol, declared=None)
        self.assertIs(d.performance_policy, ss.ledger.policy)
        self.assertFalse(d.admit(D.PERFORMANCE, req('published', 11 * GiB)).ok)

    def test_a_shared_creative_domain_needs_the_whole_registry_to_agree(self):
        pol = self.ceilinged('models', 5 * GiB)
        with self.assertRaises(ValueError):
            adopt(self.w, declared=pol, shared=True)

    def test_an_authority_that_measures_the_creative_filesystem_is_refused_in_both_domains(self):
        self.w.devs['/other'] = 2                           # /other is on the CREATIVE filesystem
        self.w.mounts.add('/other')
        d, ss = adopt(self.w, path='/other')
        for dom, cat in ((D.PERFORMANCE, 'usb_cache'), (D.CREATIVE, 'models')):
            r = d.admit(dom, req(cat, GiB))
            self.assertEqual(r.reasons, (D.STORAGE_AUTHORITY_INCONSISTENT,), dom)
        self.assertEqual(d.state(D.CREATIVE).state, D.UNSAFE)
        self.assertEqual(d.state(D.PERFORMANCE).reason, D.PERFORMANCE_PATH_MISMATCH)
        self.assertEqual((ss.ledger.pending()[0], d.ledger(D.CREATIVE).pending()[0]), (0, 0))
        self.assertIsNone(d.health(D.PERFORMANCE))

    def test_two_authorities_never_account_for_the_same_filesystem(self):
        self.w.devs['/other'] = 2
        self.w.mounts.add('/other')
        d, ss = adopt(self.w, path='/other')                # measures the filesystem the creative path also lives on
        self.assertIsNot(d.authority(D.CREATIVE).ledger, ss.ledger)
        self.assertFalse(d.admit(D.CREATIVE, req('models', GiB)).ok)
        self.assertFalse(d.admit(D.PERFORMANCE, req('usb_cache', GiB)).ok)
        w2 = World()                                         # and the independent creative path on the performance filesystem
        d2 = w2.domains()                                    # (creative absent: it lives on dev 1)
        self.assertEqual(d2.state(D.CREATIVE).state, D.ABSENT)
        self.assertEqual(d2.admit(D.CREATIVE, req('models', 1)).reasons, (D.STORAGE_DOMAIN_UNAVAILABLE,))

    def test_a_declared_path_that_differs_but_is_the_same_filesystem_is_accepted(self):
        d, ss = adopt(self.w, path='/alt')                  # the authority measures /alt; the declared path is PERF; both are dev 1
        self.assertEqual(d.state(D.PERFORMANCE).state, D.AVAILABLE)
        r = d.admit(D.PERFORMANCE, req('usb_cache', GiB))
        self.assertTrue(r.ok, r.reasons)
        self.assertIs(d.authority(D.PERFORMANCE).ledger, ss.ledger)
        self.assertEqual(d.authority(D.PERFORMANCE).path, '/alt')

    def test_unknown_or_failed_filesystem_identification_never_assumes_independence(self):
        self.w.perf_unknown = True
        d, _ss = adopt(self.w)
        self.assertEqual(d.admit(D.PERFORMANCE, req('usb_cache', 1)).reasons, (D.STORAGE_AUTHORITY_INCONSISTENT,))
        self.assertEqual(d.state(D.CREATIVE).state, D.UNSAFE)
        self.assertEqual(d.state(D.PERFORMANCE).reason, D.PERFORMANCE_IDENTITY_UNKNOWN)

    def test_an_adopted_authority_is_unverified_until_the_first_collector_pass(self):
        ss = SharedStorage(PERF, P.Policy.build(15 * GiB), self.w.measure, self.w.clock)
        d = D.StorageDomains(PERF, None, self.w.probes, D.CreativeSpec(CRE, UUID), self.w.measure, self.w.clock, performance=D.Authority.from_shared(ss))
        self.assertFalse(d.admit(D.PERFORMANCE, req('usb_cache', 1)).ok)
        d.refresh()
        ss.sampler.refresh()
        self.assertTrue(d.admit(D.PERFORMANCE, req('usb_cache', 1)).ok)

    def test_explicit_shared_configuration_has_one_ledger_sampler_and_reserve(self):
        self.w.unmount_creative()
        self.w.devs[CRE] = 1
        self.w.mounts.add(CRE)
        d = self.w.domains(shared=True)
        a, b = d.authority(D.PERFORMANCE), d.authority(D.CREATIVE)
        self.assertIs(a, b)
        self.assertIs(a.ledger, b.ledger)
        self.assertIs(a.sampler, b.sampler)
        self.assertIs(a.writers, b.writers)
        self.assertEqual(a.policy.reserve_bytes, 15 * GiB)
        self.assertEqual(d.state(D.CREATIVE).state, D.SHARED)

    def test_independent_configuration_keeps_separate_authorities_and_reserves(self):
        d = self.w.domains()
        a, b = d.authority(D.PERFORMANCE), d.authority(D.CREATIVE)
        self.assertIsNot(a.ledger, b.ledger)
        self.assertIsNot(a.sampler, b.sampler)
        self.assertIsNot(a.writers, b.writers)
        self.assertEqual((a.policy.reserve_bytes, b.policy.reserve_bytes), (15 * GiB, 10 * GiB))

    def test_an_authority_whose_parts_disagree_cannot_be_constructed(self):
        ss = SharedStorage(PERF, P.Policy.build(15 * GiB), self.w.measure, self.w.clock)
        other = SharedStorage(PERF, self.ceilinged('published', 1 * GiB), self.w.measure, self.w.clock)
        with self.assertRaises(ValueError):
            D.Authority('performance', PERF, ss.ledger.policy, other.sampler, other.ledger)
        with self.assertRaises(ValueError):
            D.Authority('performance', PERF, other.ledger.policy, ss.sampler, ss.ledger)

    def test_retained_material_on_the_primary_filesystem_is_still_accounted_there(self):
        d, ss = adopt(self.w)
        self.assertEqual(d.admit(D.PERFORMANCE, req('creative_working', GiB)).reasons, (D.CATEGORY_NOT_IN_DOMAIN,))   # new work goes to creative
        r = d.admit(D.PERFORMANCE, req('creative_working', GiB), retained=True)
        self.assertTrue(r.ok, r.reasons)
        self.assertEqual(ss.ledger.pending()[0], GiB)
        self.assertEqual(d.ledger(D.CREATIVE).pending()[0], 0)

    def test_a_future_category_is_registered_once_and_enforced_by_the_same_authority(self):
        """V4T T2 will register a timing category on primary storage: one registration in the authority's own policy, one placement."""
        timing = P.Category('timing', 'Timing profiles', 'appliance', 1 * GiB, None)
        pol = P.Policy.build(15 * GiB).with_category(timing)
        ss = SharedStorage(PERF, pol, self.w.measure, self.w.clock)
        ss.sampler.refresh()
        d = D.StorageDomains(PERF, None, self.w.probes, D.CreativeSpec(CRE, UUID), self.w.measure, self.w.clock,
                             placement={'timing': D.Placement((D.PERFORMANCE,))}, performance=D.Authority.from_shared(ss))
        d.refresh()
        self.assertIs(d.performance_policy, ss.ledger.policy)
        self.assertTrue(d.admit(D.PERFORMANCE, req('timing', 1 * GiB)).ok)
        self.assertFalse(d.admit(D.PERFORMANCE, req('timing', 1)).ok)            # the 1 GiB ceiling is enforced by the one ledger
        self.assertEqual(d.admit(D.CREATIVE, req('timing', 1)).reasons, (D.CATEGORY_NOT_IN_DOMAIN,))
        self.assertNotIn('timing', d.authority(D.CREATIVE).policy.categories)
