"""Storage domains (ADR 0044): independent filesystems, optional creative storage, filesystem-aware admission, failure isolation.

SIMULATED: fake probes and fake filesystem readings. Nothing here is evidence about a real SSD, mount or appliance; the
hardware scenarios are recorded as NOT RUN until performed (docs/ACCEPTANCE.md)."""
import os
import subprocess
import unittest

from cue import config, storage_host as H
from cue.config import ConfigError
from cue.storage import domains as D
from cue.storage import policy as P
from cue.storage.ledger import Request
from cue.storage.policy import GiB
from tests.helpers import TempDirCase
from tests.storagerig import Clock, Disk

PERF, CRE = '/var/lib/cue/store', '/srv/cue/creative'
UUID = '3f1c2d4e-5a6b-4c7d-8e9f-0a1b2c3d4e5f'
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class World:
    """Paths, filesystem identities and readings. Two paths with the same `dev` are ONE filesystem."""

    def __init__(self):
        self.clock = Clock()
        self.devs = {PERF: 1, CRE: 1}                  # CRE starts on the primary filesystem: the mount is absent
        self.mounts = {PERF}
        self.uuids = {2: UUID}
        self.disks = {1: Disk(self.clock, 100 * GiB), 2: Disk(self.clock, 200 * GiB)}
        self.disks[1].set_used(300)
        self.disks[2].set_used(100)
        self.probes = self._probes()

    def mount_creative(self, dev=2, uuid=UUID):
        self.devs[CRE] = dev
        self.mounts.add(CRE)
        self.uuids[dev] = uuid

    def unmount_creative(self):
        self.devs[CRE] = 1
        self.mounts.discard(CRE)

    def _probes(self):
        w = self

        class Pr(D.Probes):
            def stat_dev(self, path):
                if path not in w.devs:
                    raise FileNotFoundError(path)
                return w.devs[path]

            def is_mount(self, path):
                return path in w.mounts

            def fs_uuid(self, dev):
                return w.uuids.get(dev)
        return Pr()

    def measure(self, path):
        return self.disks[self.devs[path]].measure(path)

    def domains(self, creative=True, shared=False, uuid=UUID, reserve=10 * GiB, perf_reserve=15 * GiB):
        spec = D.CreativeSpec(CRE, uuid, reserve, shared) if creative else None
        d = D.StorageDomains(PERF, P.Policy.build(perf_reserve), self.probes, spec, self.measure, self.clock)
        d.refresh()
        return d


def req(cat, final, peak=None):
    return Request(cat, final, final if peak is None else peak)


class SingleSsdTests(unittest.TestCase):
    def test_a_single_ssd_installation_has_no_creative_domain_and_is_unchanged(self):
        d = World().domains(creative=False)
        s = d.summary()
        self.assertEqual(s[D.CREATIVE]['availability'], D.NOT_CONFIGURED)
        self.assertIsNone(s[D.CREATIVE]['indicator'])
        self.assertEqual(s[D.PERFORMANCE]['level'], P.NORMAL)
        self.assertTrue(d.admit(D.PERFORMANCE, req('usb_cache', GiB)).ok)
        r = d.admit(D.CREATIVE, req('models', GiB))
        self.assertEqual(r.reasons, (D.STORAGE_DOMAIN_UNAVAILABLE,))

    def test_the_performance_reserve_and_policy_are_the_existing_ones(self):
        d = World().domains()
        self.assertEqual(d.performance_policy.reserve_bytes, 15 * GiB)
        self.assertEqual(d.performance_policy.categories['usb_cache'].id, 'usb_cache')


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
        for dom, cat in ((D.PERFORMANCE, 'models'), (D.PERFORMANCE, 'creative_working'), (D.CREATIVE, 'published'),
                         (D.CREATIVE, 'created'), (D.CREATIVE, 'usb_cache')):
            self.assertEqual(self.d.admit(dom, req(cat, 1)).reasons, (D.CATEGORY_NOT_IN_DOMAIN,), (dom, cat))
        self.assertEqual(self.d.admit('elsewhere', req('models', 1)).reasons, (D.STORAGE_DOMAIN_UNKNOWN,))
        self.assertTrue(self.d.admit(D.PERFORMANCE, req('temporary', 1)).ok and self.d.admit(D.CREATIVE, req('temporary', 1)).ok)

    def test_reservations_are_independent_per_filesystem(self):
        a = self.d.admit(D.CREATIVE, req('instruments', 150 * GiB))
        self.assertTrue(a.ok)
        self.assertFalse(self.d.admit(D.CREATIVE, req('instruments', 30 * GiB)).ok)          # creative pending is counted ...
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
        w.disks[2].free = w.disks[2].available = 9 * GiB          # 95.5 % used would be critical anyway; use a big disk
        w.disks[2].total = 1000 * GiB
        w.disks[2].free = w.disks[2].available = 9 * GiB
        d = w.domains()
        h = d.health(D.CREATIVE)
        self.assertEqual((h.level, h.cause, h.admission), (P.CRITICAL, 'reserve', 'restricted'))

    def test_admit_many_reserves_every_filesystem_or_none(self):
        ok = self.d.admit_many({D.PERFORMANCE: req('published', 5 * GiB), D.CREATIVE: req('creative_working', 5 * GiB)})
        self.assertTrue(ok.ok)
        self.assertEqual(set(ok.tokens), {D.PERFORMANCE, D.CREATIVE})
        before = (self.d.health(D.PERFORMANCE).pending, self.d.health(D.CREATIVE).pending)
        bad = self.d.admit_many({D.PERFORMANCE: req('published', 5 * GiB), D.CREATIVE: req('creative_working', 500 * GiB)})
        self.assertFalse(bad.ok)
        self.assertEqual((self.d.health(D.PERFORMANCE).pending, self.d.health(D.CREATIVE).pending), before)   # nothing left held
        bad2 = self.d.admit_many({D.PERFORMANCE: req('published', 500 * GiB), D.CREATIVE: req('creative_working', GiB)})
        self.assertFalse(bad2.ok)
        self.assertEqual(self.d.health(D.CREATIVE).pending, before[1])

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
        self.assertIsNone(d.creative_sampler.current())       # the primary disk's numbers are never read as creative
        self.assertEqual(d.admit(D.CREATIVE, req('models', 1)).reasons, (D.STORAGE_DOMAIN_UNAVAILABLE,))
        self.assertTrue(d.admit(D.PERFORMANCE, req('published', GiB)).ok)       # performance is entirely unaffected

    def test_missing_directory_is_absent(self):
        w = World()
        del w.devs[CRE]
        s = w.domains().summary()[D.CREATIVE]
        self.assertEqual((s['availability'], s['reason']), (D.ABSENT, D.PATH_MISSING))

    def test_unavailable_during_operation_removes_the_reading_and_refuses_creative_work_only(self):
        w = World()
        w.mount_creative()
        d = w.domains()
        tok = d.admit(D.CREATIVE, req('models', GiB))
        self.assertTrue(tok.ok)
        w.unmount_creative()
        d.refresh()
        self.assertEqual(d.summary()[D.CREATIVE]['availability'], D.ABSENT)
        self.assertEqual(d.admit(D.CREATIVE, req('models', 1)).reasons, (D.STORAGE_DOMAIN_UNAVAILABLE,))
        self.assertIsNone(d.creative_sampler.current())
        self.assertEqual(d.summary()[D.PERFORMANCE]['availability'], D.AVAILABLE)
        w.mount_creative()                                    # the disk returns
        d.refresh()
        self.assertEqual(d.summary()[D.CREATIVE]['availability'], D.AVAILABLE)

    def test_a_substituted_filesystem_is_refused(self):
        w = World()
        w.mount_creative(uuid='aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee')
        d = w.domains()
        s = d.summary()[D.CREATIVE]
        self.assertEqual((s['availability'], s['reason']), (D.UNSAFE, D.IDENTITY_MISMATCH))
        self.assertEqual(d.admit(D.CREATIVE, req('models', 1)).reasons, (D.STORAGE_DOMAIN_UNSAFE,))
        self.assertIsNone(d.health(D.CREATIVE))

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

    def test_case_of_the_uuid_does_not_matter(self):
        w = World()
        w.mount_creative(uuid=UUID.upper())
        w.uuids[2] = UUID.upper().lower()
        self.assertEqual(w.domains(uuid=UUID.upper()).summary()[D.CREATIVE]['availability'], D.AVAILABLE)

    def test_stale_or_failed_measurements_are_unknown_never_healthy(self):
        w = World()
        w.mount_creative()
        d = w.domains()
        w.disks[2].fail = True
        d.refresh()
        h = d.health(D.CREATIVE)
        self.assertEqual((h.level, h.admission), (P.UNKNOWN, 'unknown'))
        self.assertEqual(d.admit(D.CREATIVE, req('models', 1)).reasons, (P.STORAGE_STATE_UNKNOWN,))
        self.assertTrue(d.admit(D.PERFORMANCE, req('published', 1)).ok)
        w.disks[2].fail = False
        d.refresh()
        w.clock.advance(5)                                    # older than the 2 s freshness rule
        self.assertEqual(d.health(D.CREATIVE).level, P.UNKNOWN)


class SameFilesystemTests(unittest.TestCase):
    def test_two_paths_on_one_filesystem_share_one_ledger_and_one_reserve(self):
        w = World()
        d = w.domains(shared=True, uuid=None)                  # deliberately the same filesystem (single disk)
        s = d.summary()[D.CREATIVE]
        self.assertEqual((s['availability'], s['shares_filesystem_with']), (D.SHARED, D.PERFORMANCE))
        self.assertIs(d.ledger(D.CREATIVE), d.ledger(D.PERFORMANCE))
        self.assertEqual(s['indicator']['capacity_bytes'], 100 * GiB)          # the one capacity, not 200 GiB
        self.assertTrue(d.admit(D.CREATIVE, req('models', 40 * GiB)).ok)
        self.assertEqual(d.health(D.PERFORMANCE).pending, 40 * GiB)            # one pool of reservations
        self.assertFalse(d.admit(D.PERFORMANCE, req('published', 30 * GiB)).ok)   # 70 - 15 reserve - 40 pending = 15 GiB
        self.assertTrue(d.admit(D.PERFORMANCE, req('published', 10 * GiB)).ok)

    def test_not_shared_unless_configured(self):
        w = World()
        self.assertEqual(w.domains(shared=False).summary()[D.CREATIVE]['availability'], D.ABSENT)


class DefaultsTests(unittest.TestCase):
    def test_default_creative_reserve_is_ten_gib_and_other_ceilings_are_unchanged(self):
        self.assertEqual(D.DEFAULT_CREATIVE_RESERVE, 10 * GiB)
        pol = D.creative_policy(D.DEFAULT_CREATIVE_RESERVE)
        self.assertEqual(set(pol.categories), set(D.DOMAIN_CATEGORIES[D.CREATIVE]))
        for c in P.DEFAULT_CATEGORIES:
            if c.id in pol.categories:
                self.assertEqual(pol.categories[c.id], c)           # ceilings exactly as accepted: nothing relaxed
        self.assertEqual(P.LOW_PERCENT, 85)
        self.assertEqual(P.CRITICAL_PERCENT, 95)

    def test_every_default_category_has_exactly_one_home_except_temporary(self):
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
                                   'instruments': 'operator', 'synthesis': 'operator', 'models': 'operator', 'temporary': 'appliance'})
        for c in D.creative_policy(10 * GiB).categories.values():
            self.assertEqual(c.managed, managed[c.id])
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

    def test_host_probes_answer_real_questions_read_only(self):
        h = H.HostProbes()
        self.assertEqual(h.stat_dev(self.tmp), os.stat(self.tmp).st_dev)
        self.assertFalse(h.is_mount(self.tmp))
        self.assertTrue(h.is_mount('/'))
        with self.assertRaises(OSError):
            h.stat_dev(os.path.join(self.tmp, 'nope'))
        self.assertIn(type(h.fs_uuid(os.stat('/').st_dev)), (str, type(None)))


class IsolationTests(unittest.TestCase):
    def test_nothing_on_the_playback_path_imports_the_storage_domains(self):
        users = []
        for base, _, files in os.walk(os.path.join(ROOT, 'cue')):
            for f in files:
                path = os.path.join(base, f)
                if f.endswith('.py') and os.path.relpath(path, ROOT) not in ('cue/storage/domains.py', 'cue/storage_host.py'):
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


class ProvisioningScriptTests(unittest.TestCase):
    SCRIPT = os.path.join(ROOT, 'deployment', 'storage', 'provision-creative-ssd.sh')

    def text(self):
        with open(self.SCRIPT) as f:
            return f.read()

    def test_it_is_valid_shell_and_checks_only_by_default(self):
        subprocess.run(['bash', '-n', self.SCRIPT], check=True)
        t = self.text()
        self.assertIn('APPLY=0', t)
        self.assertIn('check only: nothing was changed', t)

    def test_it_refuses_without_a_positive_identity_and_before_any_change(self):
        for args in ([], ['--serial', 'X'], ['--serial', 'X', '--model', 'M']):
            r = subprocess.run(['bash', self.SCRIPT, *args], capture_output=True, text=True)
            self.assertEqual(r.returncode, 2, args)
            self.assertIn('REFUSED', r.stderr)
        r = subprocess.run(['bash', self.SCRIPT, '--apply', '--serial', 'X', '--model', 'M', '--size-bytes', '1'], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)

    def test_the_safety_guards_precede_every_destructive_command(self):
        t = self.text()
        first_destructive = min(t.index(c) for c in ('wipefs --all', 'parted --script', 'mkfs.ext4', 'chattr +i', '>> /etc/fstab'))
        for guard in ('exactly one disk with that serial', 'is mounted', 'is swap', 'held by device-mapper', 'is backed by the target disk',
                      'already exists on the target', 'removable device', 'not a solid-state disk', 'differs from'):
            self.assertLess(t.index(guard), first_destructive, guard)

    def test_the_mount_configuration_is_safe_when_the_disk_is_absent(self):
        t = self.text()
        for token in ('nofail', 'x-systemd.device-timeout=10s', 'x-systemd.mount-timeout=10s', 'chattr +i', 'UUID=%s', '0 0\\n'):
            self.assertIn(token, t)
        self.assertNotIn('/dev/sd', t.replace('/dev/sdX', ''))              # no hardcoded block-device name
        self.assertNotRegex(t, r'TW0|serial=[A-Z0-9]{8}')                   # no serial number in the repository

    def test_it_never_touches_the_primary_disk_or_cue_service_state(self):
        t = self.text()
        for bad in ('systemctl restart', 'systemctl stop', 'systemctl start', 'systemctl enable', 'apt', 'reboot', 'dd '):
            self.assertNotIn(bad, t)


if __name__ == '__main__':
    unittest.main()
