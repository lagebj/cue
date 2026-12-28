"""Behavioural tests of the creative-SSD provisioning tool (ADR 0044, F01).

SIMULATED: a fake `System` adapter models disks, mounts, swap, holders, fstab and the mount point and records every call. No test
touches a real disk, mount or fstab. They show WHAT the tool does and in WHICH ORDER; the real adapter's few non-trivial pieces are
exercised on temporary directories only. Real-appliance evidence is recorded separately (docs/ACCEPTANCE.md)."""
import importlib.util
import os
import stat
import sys
import types
import unittest

from tests.helpers import TempDirCase

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL = os.path.join(ROOT, 'deployment', 'storage', 'provision_creative_ssd.py')
spec = importlib.util.spec_from_file_location('provision_creative_ssd', TOOL)
PV = importlib.util.module_from_spec(spec)
sys.modules['provision_creative_ssd'] = PV
spec.loader.exec_module(PV)
REAL_RUN = PV._run

SERIAL = 'TESTSERIAL0001'
SYS_SERIAL = 'SYSSERIAL0002'
MODEL = 'LITEONIT LCS-256L9S-11 2.5 7mm 256GB'
SIZE = 256060514304
MP = PV.MOUNT_POINT
FSTAB = ('# /etc/fstab\n'
         'UUID=9c467dce-3be3-4086-b082-2eea0bacaf68 /               ext4    errors=remount-ro 0       1\n'
         'UUID=7EFD-2B71  /boot/efi       vfat    umask=0077      0       1\n'
         'UUID=ee87027e-611d-42b6-9856-dfd302ec9f04 none            swap    sw              0       0\n'
         '/dev/sr0        /media/cdrom0   udf,iso9660 user,noauto     0       0\n')


def disk(kname, majmin, serial, size, model, **kw):
    d = {'kname': kname, 'path': '/dev/' + kname, 'majmin': majmin, 'type': 'disk', 'size': size, 'model': model, 'rota': 0, 'rm': 0,
         'pkname': None, 'fstype': None, 'label': None, 'uuid': None, 'pttype': 'gpt', 'serial': serial, 'bus': 'ata',
         'id_path': 'pci-0000:00:1f.2-ata-1.0'}
    d.update(kw)
    return d


def part(kname, majmin, parent, fstype=None, label=None, uuid=None, size=1):
    return {'kname': kname, 'path': '/dev/' + kname, 'majmin': majmin, 'type': 'part', 'size': size, 'model': None, 'rota': None, 'rm': None,
            'pkname': parent, 'fstype': fstype, 'label': label, 'uuid': uuid, 'pttype': None}


class Fake(PV.System):
    """A small appliance: sda is the system disk, sdb the candidate (old LVM signature), a fake root, EFI and swap."""

    def __init__(self):
        self.calls = []
        self.hooks = {}
        self.euid_ = 0
        self.have = set(PV.REQUIRED_COMMANDS + PV.OPTIONAL_COMMANDS)
        self.users = {'cue'}
        self.devs = [disk('sda', '8:0', SYS_SERIAL, 128035676160, 'LITEONIT LCS-128M6S 2.5 7mm 128GB', id_path='pci-0000:00:1f.2-ata-0.0'),
                     part('sda1', '8:1', 'sda', 'vfat'), part('sda2', '8:2', 'sda', 'ext4', None, '9c467dce-3be3-4086-b082-2eea0bacaf68'),
                     part('sda3', '8:3', 'sda', 'swap'),
                     disk('sdb', '8:16', SERIAL, SIZE, MODEL, id_path='pci-0000:00:1f.2-ata-3.0', pttype='dos'),
                     part('sdb1', '8:17', 'sdb', 'LVM2_member', None, 'abcdef')]
        self.mounts = [{'majmin': '8:2', 'target': '/', 'fstype': 'ext4', 'source': '/dev/sda2'},
                       {'majmin': '8:1', 'target': '/boot/efi', 'fstype': 'vfat', 'source': '/dev/sda1'}]
        self.swaps = {'8:3'}
        self.held = {}
        self.backing = {'8:1': {'8:0'}, '8:2': {'8:0'}, '8:3': {'8:0'}, '8:17': {'8:16'}, '8:16': {'8:16'}}
        self.pathdev = {'/': '8:2', '/boot': '8:2', '/boot/efi': '8:1', '/var/lib/cue': '8:2', '/opt/cue': '8:2', '/etc/cue': '8:2'}
        self.fstab = FSTAB
        self.fstab_ok = None
        self.mp = {'path': MP, 'exists': False, 'symlink': False, 'isdir': False, 'entries': [], 'immutable': False,
                   'dev': None, 'unsafe_component': None}
        self.pids = ['690']
        self.mount_dev = None                  # what `mount` really mounts (default: the planned partition)
        self.fail_on = {}
        self.configured = None
        self.owner = None

    # -- recording ----------------------------------------------------------------------------------------------------------
    def rec(self, name, *a):
        self.calls.append((name, a))
        if name in self.hooks:
            self.hooks.pop(name)()
        if name in self.fail_on:
            raise self.fail_on.pop(name)

    def names(self):
        return [n for n, _ in self.calls]

    def mutations(self):
        return [n for n in self.names() if n in PV.System.MUTATING]

    def destructive(self):
        return [n for n in self.names() if n in PV.System.DESTRUCTIVE]

    # -- reads ----------------------------------------------------------------------------------------------------------------
    def euid(self): return self.euid_
    def commands(self): return set(self.have)
    def user_exists(self, name): return name in self.users

    def block_devices(self):
        self.rec('block_devices')
        return [dict(d) for d in self.devs]

    def mountinfo(self): return [dict(m) for m in self.mounts]
    def swap_devices(self): return set(self.swaps)
    def holders(self, mm): return list(self.held.get(mm, []))

    def whole_disks_of(self, mm):
        if mm not in self.backing:
            raise OSError('unknown device ' + mm)
        return set(self.backing[mm])

    def path_device(self, path): return self.pathdev.get(path)
    def fstab_text(self): return self.fstab

    def resolve_spec(self, spec):
        spec = spec.strip()
        for d in self.devs:
            if spec in (d['path'], 'UUID=' + str(d.get('uuid')), 'LABEL=' + str(d.get('label'))) and d.get('majmin'):
                return d['majmin']
        return None

    def verify_fstab(self, text):
        self.rec('verify_fstab', text)
        return self.fstab_ok

    def inspect_path(self, path):
        return dict(self.mp)

    def inspect_root(self, path):
        o = self.owner or {}
        return o

    def service_pid(self, unit): return self.pids[0] if len(self.pids) == 1 else self.pids.pop(0)
    def trim_timer(self): return 'enabled'
    def now(self): return '20261228000000'

    # -- mutations --------------------------------------------------------------------------------------------------------------
    def make_mount_point(self, path):
        self.rec('make_mount_point', path)
        self.mp.update(exists=True, isdir=True)

    def protect_mount_point(self, path):
        self.rec('protect_mount_point', path)
        self.mp['immutable'] = True

    def unprotect_mount_point(self, path):
        self.rec('unprotect_mount_point', path)
        self.mp['immutable'] = False

    def target(self):
        return next(d for d in self.devs if d.get('serial') == SERIAL)

    def wipefs(self, disk_path):
        self.rec('wipefs', disk_path)
        assert disk_path == self.target()['path'], 'the tool must only ever wipe the target disk'
        self.devs = [d for d in self.devs if d.get('pkname') != 'sdb']
        self.target().update(pttype=None)

    def partition(self, disk_path):
        self.rec('partition', disk_path)
        assert disk_path == self.target()['path']
        self.devs.append(part('sdb1', '8:17', 'sdb'))
        self.target().update(pttype='gpt')
        self.backing['8:17'] = {'8:16'}

    def settle(self): self.rec('settle')

    def mkfs(self, part_path, label, fs_uuid):
        self.rec('mkfs', part_path, label, fs_uuid)
        assert part_path == '/dev/sdb1'
        p = next(d for d in self.devs if d['path'] == part_path)
        p.update(fstype='ext4', label=label, uuid=fs_uuid)

    def backup_fstab(self):
        self.rec('backup_fstab')
        self.backup = self.fstab
        return '/etc/fstab.cue-20261228000000.bak'

    def write_fstab(self, text):
        self.rec('write_fstab', text)
        self.fstab = text

    def daemon_reload(self): self.rec('daemon_reload')

    def mount(self, path):
        self.rec('mount', path)
        want = self.mount_dev or next(d['majmin'] for d in self.devs if d.get('label') == PV.LABEL)
        info = next((d for d in self.devs if d['majmin'] == want), None)
        self.mounts.append({'majmin': want, 'target': MP, 'fstype': (info or {}).get('fstype') or 'ext4', 'source': '/dev/x'})
        self.mp.update(dev=want, entries=[])
        self.backing.setdefault(want, {'8:16'})

    def configure_root(self, path, expected, user, areas):
        self.rec('configure_root', path, expected, user, areas)
        if self.mp['dev'] != expected:
            raise PV.Failure('not the expected filesystem')
        self.owner = {'owner': user, 'mode': 0o750, 'areas': {a: (user, 0o750) for a in areas}}

    def service_write_test(self, user, path): self.rec('service_write_test', user, path)

    def fstrim(self, path):
        self.rec('fstrim', path)
        return f'{path}: 0 B (0 bytes) trimmed'

    # -- scenario helpers -----------------------------------------------------------------------------------------------------
    def provisioned(self, uuid='11111111-2222-4333-8444-555555555555', mounted=True, fstab=True):
        self.devs = [d for d in self.devs if d.get('pkname') != 'sdb']
        self.devs.append(part('sdb1', '8:17', 'sdb', 'ext4', PV.LABEL, uuid))
        self.mp.update(exists=True, isdir=True, immutable=True)
        if mounted:
            self.mounts.append({'majmin': '8:17', 'target': MP, 'fstype': 'ext4', 'source': '/dev/sdb1'})
            self.mp.update(dev='8:17', entries=[])
            self.owner = {'owner': 'cue', 'mode': 0o750, 'areas': {a: ('cue', 0o750) for a in PV.AREAS}}
        if fstab:
            self.fstab = FSTAB + PV.fstab_line(uuid) + '\n'
        self.uuid = uuid
        return uuid


def args(**kw):
    ns = dict(serial=SERIAL, model='LCS-256L9S', size_bytes=SIZE, apply=False, repair=False)
    ns.update(kw)
    return types.SimpleNamespace(**ns)


def run(fake, **kw):
    out = []
    code = PV.Provisioner(fake, args(**kw), out.append).run()
    return code, '\n'.join(out)


class RefusalBeforeAnyChange(unittest.TestCase):
    """Every unsafe or unknown fact refuses with exit code 2 and NO destructive (indeed no mutating) call."""

    def refuses(self, fake, code, apply=True, **kw):
        rc, out = run(fake, apply=apply, **kw)
        self.assertEqual(rc, 2, out)
        self.assertIn(f'[{code}]', out)
        self.assertEqual(fake.destructive(), [], out)
        return out

    def test_check_only_mode_performs_no_mutation_at_all(self):
        f = Fake()
        rc, out = run(f)
        self.assertEqual(rc, 0, out)
        self.assertIn('check only: nothing was changed', out)
        self.assertIn('ALL OF IT WILL BE DESTROYED', out)
        self.assertEqual(f.mutations(), [])

    def test_a_conflicting_mount_at_the_mount_point_refuses(self):
        f = Fake()
        f.mounts.append({'majmin': '8:99', 'target': MP, 'fstype': 'ext4', 'source': '/dev/other'})
        self.refuses(f, 'MOUNT_POINT_OCCUPIED')
        self.assertEqual(f.mutations(), [])

    def test_a_non_empty_underlying_mount_point_refuses(self):
        f = Fake()
        f.mp.update(exists=True, isdir=True, entries=['stray.wav'])
        self.refuses(f, 'MOUNT_POINT_NOT_EMPTY')
        self.assertEqual(f.mutations(), [])

    def test_a_symbolic_link_component_or_mount_point_refuses(self):
        f = Fake()
        f.mp.update(exists=True, isdir=True, unsafe_component='/srv/cue')
        self.refuses(f, 'MOUNT_POINT_SYMLINK')
        g = Fake()
        g.mp.update(exists=True, isdir=False, symlink=True)
        self.refuses(g, 'MOUNT_POINT_NOT_DIRECTORY')

    def test_an_unreadable_mount_point_or_unreadable_fact_refuses(self):
        f = Fake()
        f.mp.update(exists=True, isdir=True, entries=None)
        self.refuses(f, 'MOUNT_POINT_UNREADABLE')
        g = Fake()
        g.swap_devices = lambda: (_ for _ in ()).throw(PermissionError('/proc/swaps'))
        self.refuses(g, 'FACT_UNKNOWN')

    def test_conflicting_fstab_entries_refuse(self):
        for extra in (f'UUID=aaaa {MP} ext4 defaults 0 0\n', f'/dev/sdb1 /mnt/old ext4 defaults 0 0\n', 'UUID=abcdef /data ext4 defaults 0 0\n'):
            f = Fake()
            f.fstab += extra
            self.refuses(f, 'FSTAB_CONFLICT')
            self.assertEqual(f.mutations(), [], extra)

    def test_an_invalid_current_fstab_refuses(self):
        f = Fake()
        f.fstab_ok = "line 3: unknown option"
        self.refuses(f, 'FSTAB_INVALID')

    def test_a_mounted_target_refuses(self):
        for mm in ('8:17', '8:16'):
            f = Fake()
            f.mounts.append({'majmin': mm, 'target': '/mnt/x', 'fstype': 'ext4', 'source': '/dev/sdb1'})
            self.refuses(f, 'TARGET_MOUNTED')

    def test_swap_use_refuses(self):
        f = Fake()
        f.swaps.add('8:17')
        self.refuses(f, 'TARGET_SWAP')
        g = Fake()
        g.swaps.add(None)
        self.refuses(g, 'SWAP_UNKNOWN')

    def test_holders_refuse(self):
        f = Fake()
        f.held['8:17'] = ['dm-0']
        self.refuses(f, 'TARGET_HELD')
        g = Fake()
        g.held['8:16'] = ['md0']
        self.refuses(g, 'TARGET_HELD')

    def test_a_system_backing_device_refuses(self):
        for path in PV.SYSTEM_PATHS:
            f = Fake()
            f.backing[f.pathdev[path]] = {'8:16'}
            self.refuses(f, 'TARGET_IS_SYSTEM')
        g = Fake()
        g.backing['8:2'] = {'8:0', '8:16'}              # a volume spanning both disks
        self.refuses(g, 'TARGET_IS_SYSTEM')

    def test_system_facts_that_cannot_be_established_refuse(self):
        f = Fake()
        del f.backing['8:2']                            # the root's physical disks cannot be resolved
        self.refuses(f, 'SYSTEM_UNKNOWN')
        g = Fake()
        del g.pathdev['/']
        self.refuses(g, 'SYSTEM_UNKNOWN')

    def test_ambiguous_or_unavailable_identity_refuses(self):
        f = Fake()
        f.devs.append(disk('sdc', '8:32', SERIAL, SIZE, MODEL))
        self.refuses(f, 'TARGET_NOT_UNIQUE')
        g = Fake()
        g.target().update(serial=None)
        self.refuses(g, 'TARGET_NOT_FOUND')
        h = Fake()
        h.target().update(majmin=None)
        self.refuses(h, 'IDENTITY_UNKNOWN')
        for key, val, code in (('model', 'SOMETHING ELSE', 'MODEL_MISMATCH'), ('size', SIZE + 1, 'SIZE_MISMATCH'),
                               ('rota', 1, 'NOT_SOLID_STATE'), ('rota', None, 'NOT_SOLID_STATE'), ('rm', 1, 'REMOVABLE'),
                               ('bus', 'usb', 'TOPOLOGY'), ('id_path', 'pci-0000:00:14.0-usb-0:1:1.0-scsi-0:0:0:0', 'TOPOLOGY'),
                               ('bus', None, 'TOPOLOGY')):
            k = Fake()
            k.target().update({key: val})
            self.refuses(k, code)

    def test_the_primary_disk_can_never_be_selected(self):
        f = Fake()
        rc, out = run(f, apply=True, serial=SYS_SERIAL, model='LCS-128M6S', size_bytes=128035676160)
        self.assertEqual(rc, 2, out)
        self.assertEqual(f.destructive(), [])

    def test_missing_commands_or_service_account_refuse(self):
        f = Fake()
        f.have.discard('mkfs.ext4')
        self.refuses(f, 'COMMAND_MISSING')
        g = Fake()
        g.users = set()
        self.refuses(g, 'SERVICE_ACCOUNT_MISSING')

    def test_apply_needs_root_and_a_complete_identity(self):
        f = Fake()
        f.euid_ = 1000
        self.refuses(f, 'NOT_ROOT')
        self.assertEqual(f.mutations(), [])
        for kw in ({'serial': None}, {'model': None}, {'size_bytes': None}, {'apply': True, 'repair': True}):
            g = Fake()
            rc, out = run(g, **{'apply': True, **kw})
            self.assertEqual(rc, 2, kw)
            self.assertEqual(g.mutations(), [], kw)

    def test_a_label_on_another_device_refuses(self):
        f = Fake()
        f.devs.append(part('sdc1', '8:33', 'sdc', 'ext4', PV.LABEL, 'zzzz'))
        self.refuses(f, 'LABEL_ELSEWHERE')

    def test_the_planned_fstab_is_validated_before_the_disk_is_touched(self):
        f = Fake()
        f.fstab_ok = None
        calls = []
        real = f.verify_fstab

        def verify(text):
            calls.append(text)
            return None if len(calls) == 1 else 'planned line invalid'
        f.verify_fstab = verify
        self.refuses(f, 'FSTAB_PLAN_INVALID')
        self.assertEqual(f.mutations(), [])             # not even the mount point was prepared

    def test_the_target_identity_changing_after_discovery_refuses_before_wiping(self):
        for change in (lambda f: f.target().update(size=SIZE + 4096),
                       lambda f: f.target().update(majmin='8:48'),
                       lambda f: f.mounts.append({'majmin': '8:17', 'target': '/mnt/late', 'fstype': 'ext4', 'source': '/dev/sdb1'}),
                       lambda f: f.devs.append(part('sdb2', '8:18', 'sdb', 'ext4'))):
            f = Fake()
            f.hooks['protect_mount_point'] = lambda f=f, c=change: c(f)          # happens after discovery, before the destructive step
            rc, out = run(f, apply=True)
            self.assertEqual(rc, 2, out)
            self.assertEqual(f.destructive(), [], out)
            self.assertIn('only the empty mount point', out)                    # and the report says exactly what was touched


class ExistingProvisioning(unittest.TestCase):
    def test_an_existing_creative_filesystem_is_never_reformatted(self):
        f = Fake()
        f.provisioned()
        rc, out = run(f, apply=True)
        self.assertEqual(rc, 2, out)
        self.assertIn('[ALREADY_PROVISIONED]', out)
        self.assertIn('never reformatted', out)
        self.assertEqual(f.mutations(), [])

    def test_a_correct_provisioning_is_reported_as_such_and_nothing_changes(self):
        f = Fake()
        f.provisioned()
        rc, out = run(f)
        self.assertEqual(rc, 0, out)
        self.assertIn('none (correctly configured)', out)
        self.assertEqual(f.mutations(), [])
        self.assertNotIn('DESTROYED', out)

    def test_findings_are_reported_and_the_check_exits_non_zero(self):
        f = Fake()
        f.provisioned(mounted=False, fstab=False)
        f.mp['immutable'] = False
        rc, out = run(f)
        self.assertEqual(rc, 3, out)
        for code in ('NOT_MOUNTED', 'FSTAB_MISSING', 'MOUNT_POINT_UNPROTECTED'):
            self.assertIn(code, out)
        self.assertEqual(f.mutations(), [])

    def test_repair_fixes_configuration_without_any_destructive_step(self):
        f = Fake()
        uuid = f.provisioned(mounted=False, fstab=False)
        f.mp['immutable'] = False
        rc, out = run(f, repair=True)
        self.assertEqual(rc, 0, out)
        self.assertEqual(f.destructive(), [])
        self.assertEqual(f.fstab.count(MP), 1)
        self.assertIn(f'UUID={uuid} {MP}', f.fstab)
        self.assertTrue(f.mp['immutable'])
        self.assertIn('configure_root', f.names())

    def test_repair_replaces_duplicate_and_conflicting_entries_and_keeps_unrelated_lines(self):
        f = Fake()
        uuid = f.provisioned(fstab=False)
        f.fstab = FSTAB + f'UUID=deadbeef-0000-4000-8000-000000000000 {MP} ext4 defaults 0 0\n' + '/dev/sdb1 /mnt/old ext4 defaults 0 0\n'
        rc, out = run(f, repair=True)
        self.assertEqual(rc, 0, out)
        lines = [l for l in f.fstab.splitlines() if l and not l.startswith('#')]
        self.assertEqual([l for l in lines if MP in l], [PV.fstab_line(uuid)])
        self.assertFalse(any('/mnt/old' in l for l in lines))
        for keep in FSTAB.splitlines():
            self.assertIn(keep, f.fstab.splitlines())                         # unrelated entries byte for byte
        self.assertEqual(f.names().index('backup_fstab') < f.names().index('write_fstab'), True)

    def test_repair_refuses_when_something_else_is_mounted_at_the_mount_point(self):
        f = Fake()
        f.provisioned(mounted=False)
        f.mounts.append({'majmin': '8:99', 'target': MP, 'fstype': 'ext4', 'source': '/dev/other'})
        rc, out = run(f, repair=True)
        self.assertEqual(rc, 2, out)
        self.assertIn('[MOUNT_UNEXPECTED]', out)
        self.assertEqual(f.mutations(), [])

    def test_repair_without_an_existing_filesystem_refuses(self):
        f = Fake()
        rc, out = run(f, repair=True)
        self.assertEqual((rc, f.mutations()), (2, []))
        self.assertIn('NOTHING_TO_REPAIR', out)

    def test_a_labelled_but_unidentifiable_partition_is_not_touched(self):
        f = Fake()
        f.devs = [d for d in f.devs if d.get('pkname') != 'sdb'] + [part('sdb1', '8:17', 'sdb', 'xfs', PV.LABEL, None)]
        rc, out = run(f, apply=True)
        self.assertEqual((rc, f.mutations()), (2, []))
        self.assertIn('EXISTING_UNUSABLE', out)


class CorrectProvisioning(unittest.TestCase):
    def apply(self, f=None):
        f = f or Fake()
        rc, out = run(f, apply=True)
        return f, rc, out

    def test_operations_follow_the_intended_order(self):
        f, rc, out = self.apply()
        self.assertEqual(rc, 0, out)
        order = [n for n in f.names() if n not in ('block_devices', 'verify_fstab')]
        self.assertEqual(order, ['make_mount_point', 'protect_mount_point', 'wipefs', 'settle', 'partition', 'settle', 'mkfs', 'settle',
                                 'backup_fstab', 'write_fstab', 'daemon_reload', 'mount', 'configure_root', 'service_write_test', 'fstrim'])

    def test_every_read_and_check_precedes_the_first_mutation_and_the_target_is_revalidated(self):
        f, rc, out = self.apply()
        names = f.names()
        first = names.index('make_mount_point')
        self.assertGreaterEqual(names[:first].count('block_devices'), 1)
        self.assertGreaterEqual(names[:first].count('verify_fstab'), 2)                # current and planned fstab, before anything changes
        wipe = names.index('wipefs')
        self.assertGreaterEqual(names[first:wipe].count('block_devices'), 1)           # validated again immediately before the wipe
        self.assertLess(names.index('protect_mount_point'), wipe)                      # the unmounted directory is protected first

    def test_the_new_filesystem_has_the_planned_identity_and_the_fstab_one_correct_entry(self):
        f, rc, out = self.apply()
        mk = [a for n, a in f.calls if n == 'mkfs'][0]
        self.assertEqual((mk[0], mk[1]), ('/dev/sdb1', PV.LABEL))
        uuid = mk[2]
        entries = [l for l in f.fstab.splitlines() if MP in l]
        self.assertEqual(entries, [f'UUID={uuid} {MP} ext4 noatime,nodev,nosuid,nofail,x-systemd.device-timeout=10s,x-systemd.mount-timeout=10s 0 0'])
        for keep in FSTAB.splitlines():
            self.assertIn(keep, f.fstab.splitlines())
        self.assertEqual(f.backup, FSTAB)                                              # the backup holds the original text
        self.assertEqual(f.fstab.count('\n'), FSTAB.count('\n') + 1)
        self.assertNotIn('/dev/sdb', f.fstab)                                          # never a device name

    def test_only_the_target_disk_is_wiped_and_the_primary_is_untouched(self):
        f, rc, out = self.apply()
        self.assertEqual([a for n, a in f.calls if n in ('wipefs', 'partition')], [('/dev/sdb',), ('/dev/sdb',)])
        self.assertEqual([d['kname'] for d in f.devs if d.get('pkname') == 'sda'], ['sda1', 'sda2', 'sda3'])

    def test_it_reports_without_printing_the_serial_and_leaves_the_service_alone(self):
        f, rc, out = self.apply()
        self.assertNotIn(SERIAL, out)
        self.assertIn('MainPID unchanged', out)
        self.assertEqual([n for n in f.names() if 'service' in n and n != 'service_write_test'], [])

    def test_a_service_restart_during_provisioning_is_reported_as_a_failure(self):
        f = Fake()
        f.pids = ['690', '691']
        rc, out = run(f, apply=True)
        self.assertEqual(rc, 2, out)
        self.assertIn('SERVICE_CHANGED', out)

    def test_an_unexpected_mounted_filesystem_receives_no_ownership_or_directory_change(self):
        for wrong in ('8:50', '8:2'):                      # an unrelated device, and the primary filesystem itself
            f = Fake()
            f.mount_dev = wrong
            f.devs.append(part('sdz1', wrong if wrong != '8:2' else '8:77', 'sdz', 'ext4', 'OTHER', 'zzzz')) if wrong == '8:50' else None
            rc, out = run(f, apply=True)
            self.assertEqual(rc, 2, out)
            self.assertIn('[MOUNT_UNEXPECTED]', out)
            self.assertNotIn('configure_root', f.names())
            self.assertNotIn('service_write_test', f.names())

    def test_a_stacked_mount_is_refused(self):
        f = Fake()
        real = f.mount

        def twice(path):
            real(path)
            f.mounts.append({'majmin': '8:50', 'target': MP, 'fstype': 'ext4', 'source': '/dev/other'})
        f.mount = twice
        rc, out = run(f, apply=True)
        self.assertEqual(rc, 2, out)
        self.assertNotIn('configure_root', f.names())

    def test_a_failure_after_formatting_is_described_and_repair_completes_it_without_erasing(self):
        f = Fake()
        f.fail_on['mount'] = PV.Failure('mount failed')
        rc, out = run(f, apply=True)
        self.assertEqual(rc, 1, out)
        self.assertIn('valid ext4 filesystem labelled CUE-CREATIVE', out)
        self.assertIn('the mount configuration is incomplete', out)
        self.assertIn('Re-run with --repair', out)
        self.assertEqual(f.destructive(), ['wipefs', 'partition', 'mkfs'])
        before = len(f.calls)
        rc2, out2 = run(f, repair=True)
        self.assertEqual(rc2, 0, out2)
        self.assertEqual([n for n, _ in f.calls[before:] if n in PV.System.DESTRUCTIVE], [])
        self.assertEqual(f.fstab.count(MP), 1)
        rc3, out3 = run(f, apply=True)                                                 # and a second --apply refuses
        self.assertEqual(rc3, 2)
        self.assertIn('ALREADY_PROVISIONED', out3)

    def test_a_failure_while_writing_fstab_leaves_the_original_fstab(self):
        f = Fake()
        f.fail_on['write_fstab'] = PV.Failure('disk full')
        rc, out = run(f, apply=True)
        self.assertEqual(rc, 1, out)
        self.assertEqual(f.fstab, FSTAB)
        self.assertIn('valid ext4 filesystem', out)
        self.assertIn('Re-run with --repair', out)

    def test_wiping_failure_leaves_fstab_and_primary_alone(self):
        f = Fake()
        f.fail_on['wipefs'] = PV.Failure('busy')
        rc, out = run(f, apply=True)
        self.assertEqual(rc, 1, out)
        self.assertEqual((f.fstab, f.destructive()), (FSTAB, ['wipefs']))


def at_nth(fake, name, n, action):
    """Run `action` at the start of the n-th call of `name` (deterministic: no timing involved)."""
    count = [0]

    def hook():
        count[0] += 1
        if count[0] < n:
            fake.hooks[name] = hook
        else:
            action()
    fake.hooks[name] = hook


def replace_physical_disk(fake, move_original_to=None):
    """The authorised disk is replaced by a different physical disk at the SAME device number and path (serial differs);
    optionally the original serial reappears elsewhere."""
    fake.target().update(serial='OTHERSERIAL9999')
    if move_original_to:
        fake.devs.append(disk('sdc', move_original_to, SERIAL, SIZE, MODEL, id_path='pci-0000:00:1f.2-ata-4.0'))


class PhysicalIdentityAtEveryDestructiveStage(unittest.TestCase):
    """F05: a device number or path is not proof. Settle calls: 1 after signature removal, 2 after partitioning, 3 after mkfs."""

    def stops(self, f, destructive, done_has, done_lacks=(), code='TARGET_CHANGED'):
        rc, out = run(f, apply=True)
        self.assertEqual(rc, 2, out)
        self.assertIn(f'[{code}]', out)
        self.assertEqual(f.destructive(), destructive, out)          # NO further destructive call after the change
        for d in done_has:
            self.assertIn(d, out)
        for d in done_lacks:
            self.assertNotIn(d, out)
        self.assertNotIn('done:', out)
        self.assertNotIn('Re-run with --repair', out)
        self.assertNotIn('storage.yaml', out)
        return out

    def test_a_change_after_discovery_stops_before_the_first_destructive_command(self):
        f = Fake()
        f.hooks['protect_mount_point'] = lambda: replace_physical_disk(f)
        self.stops(f, [], ['completed stages: mount point prepared'])

    def test_a_change_after_signature_removal_stops_before_partitioning(self):
        f = Fake()
        at_nth(f, 'settle', 1, lambda: replace_physical_disk(f))
        self.stops(f, ['wipefs'], ['signatures removed'], ['partition table and partition created'])

    def test_a_change_after_partitioning_stops_before_mkfs(self):
        f = Fake()
        at_nth(f, 'settle', 2, lambda: replace_physical_disk(f))
        self.stops(f, ['wipefs', 'partition'], ['partition table and partition created'], ['filesystem created'])

    def test_the_reviewer_reproduction_serial_changed_between_partitioning_and_mkfs(self):
        f = Fake()
        at_nth(f, 'settle', 2, lambda: replace_physical_disk(f))
        rc, out = run(f, apply=True)
        self.assertNotEqual(rc, 0)
        self.assertNotIn('mkfs', f.names())

    def test_device_number_reuse_by_a_different_disk_is_refused_at_every_stage(self):
        for n, destructive in ((1, ['wipefs']), (2, ['wipefs', 'partition'])):
            f = Fake()
            at_nth(f, 'settle', n, lambda f=f: replace_physical_disk(f, move_original_to='8:32'))
            self.stops(f, destructive, [])

    def test_the_serial_disappearing_entirely_is_refused(self):
        f = Fake()
        at_nth(f, 'settle', 2, lambda: f.devs.remove(f.target()))
        self.stops(f, ['wipefs', 'partition'], [])

    def test_a_changed_capacity_model_or_topology_is_refused(self):
        for key, value in (('size', SIZE + 512), ('model', 'OTHER 2.5 SSD'), ('id_path', 'pci-0000:00:1f.2-ata-9.0')):
            f = Fake()
            at_nth(f, 'settle', 2, lambda f=f, key=key, value=value: f.target().update({key: value}))
            rc, out = run(f, apply=True)
            self.assertEqual(rc, 2, (key, out))
            self.assertEqual(f.destructive(), ['wipefs', 'partition'], key)

    def test_a_new_partition_that_belongs_to_another_disk_is_refused(self):
        f = Fake()
        at_nth(f, 'settle', 2, lambda: f.backing.__setitem__('8:17', {'8:32'}))
        self.stops(f, ['wipefs', 'partition'], [])

    def test_a_partition_that_changes_disks_after_mkfs_is_never_reported_as_valid(self):
        f = Fake()
        at_nth(f, 'settle', 3, lambda: f.backing.__setitem__('8:17', {'8:32'}))
        rc, out = run(f, apply=True)
        self.assertEqual(rc, 2, out)
        self.assertEqual(f.destructive(), ['wipefs', 'partition', 'mkfs'])
        self.assertNotIn('filesystem created and verified', out)
        self.assertNotIn('Re-run with --repair', out)
        self.assertIn('NO valid ext4 filesystem is established', out)
        self.assertNotIn('backup_fstab', f.names())

    def test_a_partition_appearing_unexpectedly_is_refused(self):
        f = Fake()
        at_nth(f, 'settle', 1, lambda: f.devs.append(part('sdb2', '8:18', 'sdb')))
        self.stops(f, ['wipefs'], [])

    def test_a_filesystem_appearing_on_the_target_is_refused(self):
        f = Fake()
        at_nth(f, 'settle', 2, lambda: next(d for d in f.devs if d['majmin'] == '8:17').update(fstype='ext4', label=PV.LABEL.lower()))
        self.stops(f, ['wipefs', 'partition'], [], code='EXISTING_CREATIVE')

    def test_the_target_becoming_mounted_between_stages_is_refused(self):
        f = Fake()
        at_nth(f, 'settle', 2, lambda: f.mounts.append({'majmin': '8:17', 'target': '/mnt/x', 'fstype': 'ext4', 'source': '/dev/sdb1'}))
        rc, out = run(f, apply=True)
        self.assertEqual(rc, 2, out)
        self.assertEqual(f.destructive(), ['wipefs', 'partition'])

    def test_expected_changes_made_by_provisioning_itself_are_accepted(self):
        """The partition table, the partition number and the filesystem signature all change legitimately."""
        class Moving(Fake):
            def partition(self, disk_path):
                self.rec('partition', disk_path)
                self.devs.append(part('sdb1', '8:19', 'sdb'))              # a DIFFERENT device number than the old partition
                self.target().update(pttype='gpt')
                self.backing['8:19'] = {'8:16'}

            def mkfs(self, part_path, label, fs_uuid):
                self.rec('mkfs', part_path, label, fs_uuid)
                next(d for d in self.devs if d['path'] == part_path).update(fstype='ext4', label=label, uuid=fs_uuid)
        f = Moving()
        before = f.target()['pttype']
        rc, out = run(f, apply=True)
        self.assertEqual(rc, 0, out)
        self.assertEqual(f.destructive(), ['wipefs', 'partition', 'mkfs'])
        self.assertNotEqual(before, f.target()['pttype'])
        self.assertIn('completed stages: mount point prepared, signatures removed, partition table and partition created, '
                      'filesystem created and verified, configuration complete', out)

    def test_every_destructive_call_targets_only_the_authorised_disk(self):
        f = Fake()
        rc, out = run(f, apply=True)
        self.assertEqual(rc, 0, out)
        self.assertEqual([a[0] for n, a in f.calls if n in ('wipefs', 'partition')], ['/dev/sdb', '/dev/sdb'])
        self.assertEqual([a[0] for n, a in f.calls if n == 'mkfs'], ['/dev/sdb1'])


class PartitionIdentityImmediatelyBeforeMkfs(unittest.TestCase):
    """F08: mkfs runs only against a partition positively re-established as the intended partition of the authorised disk."""

    def after_discovery(self, mutate):
        """Run the REAL partition discovery, then change the world: the earliest point at which the old code would still go on."""
        f = Fake()
        real = PV.Provisioner.find_new_partition

        def find(self_, ident):
            found = real(self_, ident)
            mutate(f)
            return found
        original = PV.Provisioner.find_new_partition
        PV.Provisioner.find_new_partition = find
        self.addCleanup(setattr, PV.Provisioner, 'find_new_partition', original)
        rc, out = run(f, apply=True)
        return f, rc, out

    def refused(self, mutate, code='TARGET_CHANGED'):
        f, rc, out = self.after_discovery(mutate)
        self.assertEqual(rc, 2, out)
        self.assertIn(f'[{code}]', out)
        self.assertEqual(f.destructive(), ['wipefs', 'partition'], out)          # mkfs never called
        self.assertNotIn('mkfs', f.names())
        self.assertIn('partition table and partition created', out)
        self.assertNotIn('filesystem created and verified', out)
        self.assertNotIn('Re-run with --repair', out)
        self.assertNotIn('done:', out)
        return out

    def test_the_reviewer_reproduction_the_partition_association_changes_right_after_discovery(self):
        out = self.refused(lambda f: f.backing.__setitem__('8:17', {'8:32'}))
        self.assertIn('is not backed by the authorised disk', out)

    def test_the_expected_partition_disappears_after_discovery(self):
        self.refused(lambda f: setattr(f, 'devs', [d for d in f.devs if d['majmin'] != '8:17']))

    def test_the_expected_partition_is_replaced_by_one_with_another_device_number(self):
        def swap(f):
            for d in f.devs:
                if d['majmin'] == '8:17':
                    d.update(majmin='8:18')
            f.backing['8:18'] = {'8:16'}
        self.refused(swap)

    def test_the_device_path_now_belongs_to_a_different_partition(self):
        self.refused(lambda f: next(d for d in f.devs if d['majmin'] == '8:17').update(path='/dev/sdz9'))

    def test_the_partition_moves_to_another_disk_in_the_listing(self):
        self.refused(lambda f: next(d for d in f.devs if d['majmin'] == '8:17').update(pkname='sda'))

    def test_the_partition_backing_cannot_be_established(self):
        self.refused(lambda f: f.backing.pop('8:17'))

    def test_the_partition_device_identity_is_unknown(self):
        self.refused(lambda f: next(d for d in f.devs if d['majmin'] == '8:17').update(majmin=None))

    def test_an_additional_partition_appears(self):
        self.refused(lambda f: f.devs.append(part('sdb2', '8:18', 'sdb')))

    def test_the_partition_becomes_mounted_swap_or_held(self):
        self.refused(lambda f: f.mounts.append({'majmin': '8:17', 'target': '/mnt/x', 'fstype': 'ext4', 'source': '/dev/sdb1'}), 'TARGET_MOUNTED')
        self.refused(lambda f: f.swaps.add('8:17'), 'TARGET_SWAP')
        self.refused(lambda f: f.held.__setitem__('8:17', ['dm-0']), 'TARGET_HELD')

    def test_a_protected_filesystem_appears_on_the_partition(self):
        self.refused(lambda f: next(d for d in f.devs if d['majmin'] == '8:17').update(fstype='ext4', label=PV.LABEL), 'EXISTING_CREATIVE')

    def test_legitimate_provisioning_calls_mkfs_exactly_once_on_the_validated_partition(self):
        f, rc, out = self.after_discovery(lambda f: None)
        self.assertEqual(rc, 0, out)
        self.assertEqual(f.destructive(), ['wipefs', 'partition', 'mkfs'])
        self.assertEqual([a[0] for n, a in f.calls if n == 'mkfs'], ['/dev/sdb1'])
        self.assertIn('filesystem created and verified', out)


class ExistingFilesystemsAreNeverErased(unittest.TestCase):
    """F05: the no-reformat guarantee holds whatever the layout."""

    def preserved(self, f, code=None):
        for kw in (dict(apply=True), dict(repair=True), dict()):
            before = len(f.calls)
            rc, out = run(f, **kw)
            self.assertEqual([n for n, _ in f.calls[before:] if n in PV.System.DESTRUCTIVE], [], (kw, out))
            if kw.get('apply'):
                self.assertEqual(rc, 2, out)
                if code:
                    self.assertIn(f'[{code}]', out)
        self.assertEqual(f.destructive(), [])

    def test_a_filesystem_directly_on_the_whole_disk_is_preserved(self):
        f = Fake()
        f.devs = [d for d in f.devs if d.get('pkname') != 'sdb']
        f.target().update(fstype='ext4', label=PV.LABEL, uuid='11111111-2222-4333-8444-555555555555', pttype=None)
        self.preserved(f, 'EXISTING_LAYOUT_UNSUPPORTED')
        self.assertEqual(f.mutations(), [])

    def test_the_label_is_recognised_whatever_its_case(self):
        f = Fake()
        f.devs = [d for d in f.devs if d.get('pkname') != 'sdb']
        f.target().update(fstype='ext4', label=PV.LABEL.lower())
        self.preserved(f, 'EXISTING_LAYOUT_UNSUPPORTED')

    def test_an_existing_partition_based_filesystem_is_preserved(self):
        f = Fake()
        f.provisioned(mounted=False, fstab=False)
        self.preserved(f, 'ALREADY_PROVISIONED')

    def test_a_labelled_partition_that_is_not_ext4_is_preserved(self):
        f = Fake()
        f.devs = [d for d in f.devs if d.get('pkname') != 'sdb'] + [part('sdb1', '8:17', 'sdb', 'xfs', PV.LABEL, 'abcd')]
        self.preserved(f, 'EXISTING_UNUSABLE')
        self.assertEqual(f.mutations(), [])

    def test_two_labelled_partitions_are_preserved(self):
        f = Fake()
        f.devs = [d for d in f.devs if d.get('pkname') != 'sdb'] + [part('sdb1', '8:17', 'sdb', 'ext4', PV.LABEL, 'a1'),
                                                                     part('sdb2', '8:18', 'sdb', 'ext4', PV.LABEL, 'a2')]
        self.preserved(f, 'LABEL_AMBIGUOUS')

    def test_a_labelled_filesystem_in_a_nested_layout_is_preserved(self):
        f = Fake()
        f.devs.append({'kname': 'dm-0', 'path': '/dev/dm-0', 'majmin': '254:0', 'type': 'crypt', 'size': 1, 'model': None, 'rota': None,
                       'rm': None, 'pkname': 'sdb1', 'fstype': 'ext4', 'label': PV.LABEL, 'uuid': 'zz', 'pttype': None})
        rc, out = run(f, apply=True)
        self.assertEqual(rc, 2, out)
        self.assertRegex(out, r'\[(LABEL_ELSEWHERE|EXISTING_LAYOUT_UNSUPPORTED)\]')
        self.assertEqual(f.mutations(), [])

    def test_a_filesystem_appearing_on_the_whole_disk_after_discovery_stops_everything(self):
        f = Fake()
        f.hooks['protect_mount_point'] = lambda: f.target().update(label=PV.LABEL, fstype='ext4')
        rc, out = run(f, apply=True)
        self.assertEqual(rc, 2, out)
        self.assertEqual(f.destructive(), [])


class FailureStageReporting(unittest.TestCase):
    """F05: the report says what actually completed, never claims a valid filesystem early, and offers --repair only when it can work."""

    def test_a_failure_before_any_change_says_so(self):
        f = Fake()
        f.fail_on['make_mount_point'] = PV.Failure('read-only filesystem')
        rc, out = run(f, apply=True)
        self.assertEqual(rc, 1, out)
        self.assertIn('completed stages: none', out)
        self.assertIn('no changes were made', out)

    def test_a_failure_during_signature_removal_is_not_reported_as_formatted(self):
        f = Fake()
        f.fail_on['wipefs'] = PV.Failure('busy')
        rc, out = run(f, apply=True)
        self.assertEqual(rc, 1, out)
        self.assertIn('signature removal was started', out)
        self.assertNotIn('valid ext4', out.replace('NO valid ext4', ''))
        self.assertNotIn('Re-run with --repair', out)

    def test_a_failure_before_mkfs_is_not_reported_as_formatted(self):
        for step, text in (('partition', 'partitioning was started and may be incomplete'),):
            f = Fake()
            f.fail_on[step] = PV.Failure('parted failed')
            rc, out = run(f, apply=True)
            self.assertEqual(rc, 1, out)
            self.assertIn(text, out)
            self.assertIn('signatures removed', out)
            self.assertNotIn('Re-run with --repair', out)
            self.assertNotIn('filesystem created and verified', out)
            self.assertEqual(run(f, repair=True)[0], 2)                      # and --repair really has nothing to repair
            self.assertEqual(f.destructive(), ['wipefs', 'partition'])

    def test_a_failure_during_mkfs_offers_no_invalid_repair_path(self):
        f = Fake()
        f.fail_on['mkfs'] = PV.Failure('mkfs failed')
        rc, out = run(f, apply=True)
        self.assertEqual(rc, 1, out)
        self.assertIn('NO valid ext4 filesystem is established', out)
        self.assertNotIn('Re-run with --repair', out)
        self.assertNotIn('filesystem created and verified', out)
        rc2, out2 = run(f, repair=True)
        self.assertEqual(rc2, 2, out2)
        self.assertIn('NOTHING_TO_REPAIR', out2)
        self.assertEqual(f.destructive(), ['wipefs', 'partition', 'mkfs'])

    def test_an_unverifiable_filesystem_after_mkfs_is_not_reported_as_valid(self):
        class Wrong(Fake):
            def mkfs(self, part_path, label, fs_uuid):
                super().mkfs(part_path, label, 'ffffffff-0000-4000-8000-000000000000')
        f = Wrong()
        rc, out = run(f, apply=True)
        self.assertEqual(rc, 2, out)
        self.assertIn('[FILESYSTEM_UNVERIFIED]', out)
        self.assertNotIn('Re-run with --repair', out)
        self.assertNotIn('backup_fstab', f.names())

    def test_a_configuration_failure_after_a_verified_filesystem_stays_repairable(self):
        for step in ('backup_fstab', 'write_fstab', 'daemon_reload', 'mount', 'configure_root'):
            f = Fake()
            f.fail_on[step] = PV.Failure(step + ' failed')
            rc, out = run(f, apply=True)
            self.assertEqual(rc, 1, (step, out))
            self.assertIn('filesystem created and verified', out)
            self.assertIn('Re-run with --repair', out)
            before = len(f.calls)
            rc2, out2 = run(f, repair=True)
            self.assertEqual(rc2, 0, (step, out2))
            self.assertEqual([n for n, _ in f.calls[before:] if n in PV.System.DESTRUCTIVE], [])

    def test_a_final_verification_failure_is_reported_as_such(self):
        f = Fake()
        f.fail_on['service_write_test'] = PV.Failure('not writable')
        rc, out = run(f, apply=True)
        self.assertEqual(rc, 1, out)
        self.assertIn('only the final verification did not complete', out)
        self.assertIn('configuration complete', out)
        self.assertIn('Re-run with --repair', out)

    def test_repair_checks_the_physical_identity_first(self):
        f = Fake()
        f.provisioned(mounted=False, fstab=False)
        at_nth(f, 'verify_fstab', 2, lambda: replace_physical_disk(f))      # after discovery and the repair's own first check
        rc, out = run(f, repair=True)
        self.assertEqual(rc, 2, out)
        self.assertIn('[TARGET_CHANGED]', out)
        self.assertEqual(f.destructive(), [])
        self.assertNotIn('backup_fstab', f.names())
        self.assertNotIn('write_fstab', f.names())
        self.assertNotIn('configure_root', f.names())


class RealAdapterPieces(TempDirCase):
    """The few non-trivial parts of the real adapter, on temporary directories only."""

    def test_configure_root_refuses_an_unexpected_device_and_changes_nothing(self):
        s = PV.RealSystem()
        root = os.path.join(self.tmp, 'mnt')
        os.mkdir(root, 0o755)
        before = (os.stat(root).st_mode, sorted(os.listdir(root)))
        with self.assertRaises(PV.Failure):
            s.configure_root(root, '999:999', 'nobody', PV.AREAS)
        self.assertEqual((os.stat(root).st_mode, sorted(os.listdir(root))), before)

    def test_configure_root_refuses_a_symbolic_link(self):
        s = PV.RealSystem()
        real = os.path.join(self.tmp, 'real')
        os.mkdir(real)
        link = os.path.join(self.tmp, 'link')
        os.symlink(real, link)
        mm = PV._majmin(os.stat(real).st_dev)
        with self.assertRaises(OSError):
            s.configure_root(link, mm, 'nobody', PV.AREAS)
        self.assertEqual(os.listdir(real), [])

    def test_inspect_path_reports_symlink_components_entries_and_missing_paths(self):
        s = PV.RealSystem()
        PV._run = lambda argv, check=True, input=None: types.SimpleNamespace(stdout='--------------e------- ' + argv[-1], returncode=0)
        self.addCleanup(setattr, PV, '_run', REAL_RUN)
        real = os.path.join(self.tmp, 'real')
        os.mkdir(real)
        with open(os.path.join(real, 'stray'), 'w'):
            pass
        link = os.path.join(self.tmp, 'link')
        os.symlink(real, link)
        self.assertEqual(s.inspect_path(real)['entries'], ['stray'])
        self.assertEqual(s.inspect_path(link + '/stray')['unsafe_component'], link)
        self.assertTrue(s.inspect_path(link)['symlink'])
        self.assertFalse(s.inspect_path(os.path.join(self.tmp, 'nope'))['exists'])

    def test_resolve_spec_never_resolves_non_dev_paths_and_unknown_specs(self):
        s = PV.RealSystem()
        self.assertIsNone(s.resolve_spec('none'))
        self.assertIsNone(s.resolve_spec('UUID=00000000-0000-4000-8000-000000000000'))
        self.assertIsNone(s.resolve_spec('/proc/self'))


class FstabText(unittest.TestCase):
    def test_new_text_keeps_unrelated_lines_and_has_exactly_one_entry(self):
        text = FSTAB + f'UUID=aaaa {MP} ext4 defaults 0 0\nUUID=bbbb {MP}/ ext4 defaults 0 0\n# a comment mentioning {MP}\n'
        out = PV.new_fstab_text(text, 'u-1', lambda s: None, {'8:17'})
        self.assertEqual(len([l for l in out.splitlines() if l.split('#')[0].strip() and MP in l]), 1)
        self.assertIn(f'# a comment mentioning {MP}', out)
        for keep in FSTAB.splitlines():
            self.assertIn(keep, out.splitlines())
        self.assertTrue(out.endswith('\n'))


class DiagnosticTests(TempDirCase):
    def test_the_diagnostic_reports_the_domains_read_only_and_refuses_invalid_settings(self):
        sp = importlib.util.spec_from_file_location('check_creative_storage', os.path.join(ROOT, 'deployment', 'storage', 'check_creative_storage.py'))
        C = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(C)
        cfg = os.path.join(self.tmp, 'storage.yaml')
        out = []
        self.assertEqual(C.main(['--config', cfg, '--performance-path', self.tmp], out=out.append), 0)      # no file: single SSD
        import json
        self.assertEqual(json.loads(out[-1])['domains']['creative']['availability'], 'not_configured')
        with open(cfg, 'w') as f:
            f.write(f'creative:\n  directory: {self.tmp}/nowhere\n  filesystem_uuid: 3f1c2d4e-5a6b-4c7d-8e9f-0a1b2c3d4e5f\n')
        self.assertEqual(C.main(['--config', cfg, '--performance-path', self.tmp], out=out.append), 0)
        r = json.loads(out[-1])
        self.assertEqual((r['creative_state']['state'], r['domains']['creative']['level']), ('absent', 'UNAVAILABLE'))
        with open(cfg, 'w') as f:
            f.write('creative:\n  directory: relative\n')
        self.assertEqual(C.main(['--config', cfg, '--performance-path', self.tmp], out=out.append), 2)
        self.assertEqual(sorted(os.listdir(self.tmp)), ['storage.yaml'])                                  # it wrote nothing


class ToolSurface(unittest.TestCase):
    def text(self):
        with open(TOOL) as f:
            return f.read()

    def test_there_is_no_reformat_option_anywhere(self):
        import re
        t = self.text()
        self.assertNotIn('--reformat', t)
        self.assertEqual([m for m in re.findall(r"add_argument\('(--[a-z-]+)'", t)], ['--serial', '--model', '--size-bytes', '--apply', '--repair'])
        with self.assertRaises(SystemExit):
            PV.parse_args(['--reformat'])
        for doc in ('docs/APPLIANCE-STORAGE.md', 'docs/adr/0044-dual-ssd-storage-domains.md', 'docs/STORAGE.md'):
            with open(os.path.join(ROOT, doc), encoding='utf-8') as f:            # each must exist: no silent skip
                self.assertNotIn('--reformat', f.read(), doc)

    def test_the_tool_has_no_embedded_serial_device_name_or_service_control(self):
        t = self.text()
        self.assertNotRegex(t, r'TW0|/dev/sd[a-z]')
        for bad in ('systemctl restart', 'systemctl stop', 'systemctl start', 'systemctl enable', "'apt", 'reboot', 'shell=True', 'os.system'):
            self.assertNotIn(bad, t)

    def test_the_old_shell_script_is_gone(self):
        self.assertFalse(os.path.exists(os.path.join(ROOT, 'deployment', 'storage', 'provision-creative-ssd.sh')))

    def test_the_fstab_options_keep_nofail_and_bounded_timeouts_and_no_service_dependency(self):
        self.assertTrue({'nofail', 'x-systemd.device-timeout=10s', 'x-systemd.mount-timeout=10s'} <= set(PV.OPTIONS))
        self.assertTrue(PV.fstab_line('u').endswith(' 0 0'))                           # pass 0: never fsck-gated at boot

    def test_main_runs_against_the_given_adapter_and_returns_its_code(self):
        out = []
        f = Fake()
        rc = PV.main(['--serial', SERIAL, '--model', 'LCS-256L9S', '--size-bytes', str(SIZE)], f, out.append)
        self.assertEqual((rc, f.mutations()), (0, []))


if __name__ == '__main__':
    unittest.main()
