"""The privileged helper core and its client, with a RECORDING runner: no real command is ever executed."""
import io
import json
import socket
import unittest

from cue.media import helper as H, model as M
from cue.media.prepare import PrepareRequest
from tests import mediarig as R

UUID = M.new_media_uuid()
IDENT = 'usb:0781:5567:SPARE'


SEQ, DEVT = R.seq_of('sdb', 'SPARE'), R.devt_of('sdb')


class RecordingRunner(H.Runner):
    """Records every argv (also into the world's ordered event list) and simulates its effect on the fake machine."""

    def __init__(self, world=None, fail_on=None, fail_argv=None, on_run=None):
        self.calls, self.fail_on, self.fail_argv, self.on_run, self.world = [], fail_on, fail_argv, on_run, world

    def run(self, argv, input=None, timeout=0):
        assert isinstance(argv, tuple) and all(isinstance(a, str) for a in argv)
        self.calls.append((argv, input))
        failed = (self.fail_on and argv[0] == self.fail_on) or (self.fail_argv and argv == self.fail_argv)
        if self.world is not None and not failed:
            self._effect(argv)
        if self.on_run:
            self.on_run(argv)
        if self.world is not None:
            self.world.record(('argv', argv))
        return (1 if failed else 0), 'out'

    def _effect(self, argv):
        from dataclasses import replace
        w = self.world
        i = next((i for i, d in enumerate(w.devs) if d.name == 'sdb'), None)
        if i is None:
            return
        d = w.devs[i]
        if argv[0] == 'mkfs.exfat':
            w.devs[i] = replace(d, partitions=(R.part('sdb1', 'exfat', M.BACKUP_LABEL),))
        elif argv[0] == 'mount':
            p = d.partitions[0]
            w.devs[i] = replace(d, partitions=(replace(p, mountpoints=(H.MOUNTPOINT,)),))
        elif argv[0] == 'umount':
            w.devs[i] = replace(d, partitions=tuple(replace(p, mountpoints=()) for p in d.partitions))


class FakeFs:
    def __init__(self, ok=True, world=None):
        self.ok, self.marker, self.locked, self.world, self.busy = ok, None, 0, world, False

    def ensure_mountpoint(self): pass

    def write_marker(self, data, expect_devt=None):
        self.marker = data
        self.expect_devt = expect_devt
        if self.world is not None:
            self.world.record(('marker',))
        return self.ok

    def lock(self):
        import contextlib
        fs = self

        @contextlib.contextmanager
        def cm():
            if fs.busy:
                raise BlockingIOError()
            if fs.world is not None and fs.world.lock_hook:
                fs.world.lock_hook()
            fs.locked += 1
            yield
        return cm()


def request(**kw):
    r = {'op': H.OPERATION, 'identity': IDENT, 'size_bytes': 16 * R.GiB, 'media_uuid': UUID, 'date': '2026-12-27',
         'diskseq': SEQ, 'devt': DEVT}
    r.update(kw)
    return r


class HelperBase(unittest.TestCase):
    def setUp(self):
        self.stick = R.device('sdb', 'SPARE')
        self.world = R.World(R.internal(), self.stick)
        self.runner = RecordingRunner(self.world)
        self.fs, self.audit = FakeFs(world=self.world), []

    @property
    def devs(self):
        return self.world.devs

    def run_helper(self, req=None, **kw):
        deps = dict(runner=self.runner, probe=self.world.probe, which=lambda n: '/usr/sbin/' + n, geteuid=lambda: 0,
                    fs=self.fs, audit=self.audit.append, ops=R.FakeOps(self.world), qualified=True)
        deps.update(kw)
        return H.prepare_backup_media(req or request(), **deps)

    def destructive(self, after=0):
        out = []
        for ev in self.world.events[after:]:
            if ev[0] in ('wipe', 'partition', 'marker') or (ev[0] == 'argv' and ev[1][0] in H.DESTRUCTIVE):
                out.append(ev)
        return out


class RequestTests(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(H.parse_request(json.dumps(request()).encode())['identity'], IDENT)

    def test_rejects_everything_else(self):
        bad = [b'', b'x', b'[]', b'{}', b'x' * 5000, json.dumps(request(op='format_anything')).encode(),
               json.dumps(request(identity='/dev/sdb')).encode(), json.dumps(request(diskseq='-1')).encode(),
               json.dumps(request(diskseq=5)).encode(), json.dumps(request(devt='8:x')).encode(),
               json.dumps({k: v for k, v in request().items() if k != 'diskseq'}).encode(), json.dumps(request(identity='sdb')).encode(),
               json.dumps(request(identity='usb:0781:5567:a; rm -rf /')).encode(),
               json.dumps(request(size_bytes=-1)).encode(), json.dumps(request(size_bytes='9')).encode(),
               json.dumps(request(media_uuid='x')).encode(), json.dumps(request(date='tomorrow')).encode(),
               json.dumps({**request(), 'cmd': 'sh'}).encode(), json.dumps({**request(), 'device': '/dev/sda'}).encode(),
               json.dumps({k: v for k, v in request().items() if k != 'date'}).encode()]
        for b in bad:
            with self.assertRaises(ValueError, msg=b[:40]):
                H.parse_request(b)

    def test_error_text_never_echoes_input(self):
        try:
            H.parse_request(json.dumps(request(identity='/dev/sda; evil')).encode())
        except ValueError as e:
            self.assertNotIn('evil', str(e))


class AllowListTests(unittest.TestCase):
    def test_the_fixed_shapes_are_allowed(self):
        d, p = H.disk_node('77'), H.part_node('77', 1)
        for a in (H._argv_umount(p), H._argv_settle(), H._argv_mkfs(p), H._argv_mount(p),
                  H._argv_umount_mp(), H._argv_fsck(p), H._argv_sync()):
            self.assertTrue(H.argv_allowed(a), a)

    def test_everything_else_is_not(self):
        d, p = H.disk_node('77'), H.part_node('77', 1)
        # a reusable /dev/sdX name is never accepted: only the instance-bound by-diskseq nodes are
        for a in (H._argv_umount('/dev/sdb1'), ('sfdisk', '--quiet', '--', d), ('sfdisk', '--', p), H._argv_mkfs('/dev/sdb1'), H._argv_fsck('/dev/sdb1'),
                  H._argv_mkfs(d), ('wipefs', '--all', '--', d),
                  H._argv_mkfs('/dev/disk/by-diskseq/../../sda1'), H._argv_mkfs('/dev/disk/by-diskseq/9-part0'),
                  H._argv_mkfs('/dev/disk/by-diskseq/9-part1x'),
                  ('sh', '-c', 'id'), ('mkfs.exfat', '-L', 'EVIL', p), ('wipefs', '--all', '/dev/../etc/passwd'),
                  ('wipefs', '--all', '--', '/dev/sdb', '/dev/sda'), ('mkfs.ext4', '/dev/sdb1'),
                  ('mount', '--bind', '/', '/mnt'), ('rm', '-rf', '/'), ('umount', '--', '/'), (),
                  ['wipefs'], 'wipefs --all /dev/sdb', ('wipefs', '--all', '--', '/dev/sdb;reboot'),
                  ('wipefs', '--all', '--', '/dev/sdb\0'), ('mount', '-t', 'exfat', '--', '/dev/sdb1', '/mnt/other')):
            self.assertFalse(H.argv_allowed(a), a)

    def test_the_guard_stops_a_bad_argv_before_the_runner(self):
        rec = RecordingRunner()
        g = H.GuardedRunner(rec)
        for a in (('sh', '-c', 'id'), 'wipefs', ['sfdisk', '--', H.disk_node('7')], ('wipefs', '--all', '--', '/dev/sdb')):
            with self.assertRaises(H.ArgvRejected):
                g.run(a)
        self.assertEqual(rec.calls, [])

    def test_the_real_runner_never_uses_a_shell(self):
        import inspect
        src = inspect.getsource(H)
        self.assertNotIn('shell=True', src)
        self.assertNotIn('os.system', src)
        self.assertNotIn('os.popen', src)
        self.assertIn('shell=False', inspect.getsource(H.SubprocessRunner))


class PrepareTests(HelperBase):
    def test_exact_command_sequence_on_a_good_device(self):
        res = self.run_helper()
        self.assertEqual(res, H.Result(True, None, True, 'prepared; this was formatting, not secure erasure'))
        self.assertEqual([e[0] if e[0] != 'argv' else e[1][0] for e in self.world.events],
                         ['wipe', 'partition', 'udevadm', 'mkfs.exfat', 'mount', 'marker', 'umount', 'fsck.exfat', 'sync'])
        argv = {a[0][0]: a[0] for a in self.runner.calls}
        part = H.part_node(SEQ, 1)
        self.assertEqual(argv['mkfs.exfat'], ('mkfs.exfat', '-L', 'CUE_BACKUP', part))
        self.assertNotIn('sfdisk', argv)                      # the partition table is written through the retained handle
        table = next(e[1] for e in self.world.events if e[0] == 'partition')
        self.assertEqual((len(table), table[510:], table[450]), (512, b'\x55\xaa', 7))
        self.assertEqual(self.fs.expect_devt, '8:1')           # the marker is proven to land on THIS disk's partition
        for a, _ in self.runner.calls:
            self.assertTrue(H.argv_allowed(a), a)
            self.assertNotIn('/dev/sd', ' '.join(a))                 # no tool ever sees a reusable node name
        self.assertEqual(M.parse_marker(self.fs.marker)[0], 'valid')
        self.assertEqual(self.fs.locked, 1)

    def test_nothing_is_derived_from_the_request_but_identity_instance_size_uuid_and_date(self):
        self.run_helper(request(date=None))
        flat = ' '.join(' '.join(a) for a, _ in self.runner.calls)
        self.assertNotIn(UUID, flat)
        self.assertNotIn('SPARE', flat)

    def test_mounted_removable_filesystems_are_unmounted_first(self):
        self.world.devs[1] = R.device('sdb', 'SPARE', mounts=('/media/u',))
        self.run_helper()
        self.assertEqual(self.runner.calls[0][0], ('umount', '--', H.part_node(SEQ, 1)))

    def test_not_root_refuses_before_any_mutation(self):
        res = self.run_helper(geteuid=lambda: 1000)
        self.assertEqual((res.ok, res.code, res.mutated), (False, M.PRIVILEGE_UNAVAILABLE, False))
        self.assertEqual(self.world.events, [])

    def test_missing_utility_refuses_before_any_mutation(self):
        res = self.run_helper(which=lambda n: None if n == 'mkfs.exfat' else '/x')
        self.assertEqual((res.code, res.mutated), (M.UTILITY_MISSING, False))
        self.assertIn('mkfs.exfat', res.detail)
        self.assertEqual(self.world.events, [])

    def test_missing_configuration_refuses_when_the_helper_would_read_the_real_system(self):
        res = H.prepare_backup_media(request(), runner=self.runner, which=lambda n: '/x', geteuid=lambda: 0, fs=self.fs,
                                     audit=self.audit.append, ops=R.FakeOps(self.world), qualified=True)
        self.assertEqual((res.code, res.mutated), (M.HELPER_CONFIG, False))
        self.assertEqual(self.world.events, [])

    def test_the_helper_independently_refuses_protected_devices(self):
        cases = {M.BOOT_DEVICE: dict(boot=True), M.STORE_DEVICE: dict(store=True), M.SYSTEM_MOUNT: dict(mounts=('/home',)),
                 M.DEPENDENT_DEVICE: dict(holders=('dm-0',)), M.TOPOLOGY_UNREADABLE: dict(unreadable=True),
                 M.IMPORT_SOURCE: dict(import_active=True),
                 M.SWAP_ACTIVE: dict(partitions=(R.part('sdb1', 'swap', swap=True),)),
                 M.LVM_MEMBER: dict(partitions=(R.part('sdb1', 'LVM2_member', lvm_member=True),)),
                 M.RAID_MEMBER: dict(partitions=(R.part('sdb1', 'linux_raid_member', raid_member=True),))}
        for code, kw in cases.items():
            self.world.devs[1] = R.device('sdb', 'SPARE', **{'diskseq': SEQ, **kw})
            res = self.run_helper()
            self.assertEqual((res.code, res.mutated), (code, False), code)
        self.assertEqual(self.world.events, [])

    def test_a_device_that_lost_its_kernel_instance_number_is_not_the_confirmed_one(self):
        self.world.devs[1] = R.device('sdb', 'SPARE', diskseq=None)
        res = self.run_helper()
        self.assertEqual((res.code, res.mutated), (M.DEVICE_REPLACED, False))
        self.assertEqual(self.world.events, [])

    def test_unknown_changed_or_duplicate_device_is_refused(self):
        self.assertEqual(self.run_helper(request(identity='usb:0781:5567:NOPE')).code, M.MEDIA_UNKNOWN)
        self.assertEqual(self.run_helper(request(size_bytes=1 << 20)).code, M.DEVICE_REPLACED)
        self.world.devs.append(R.device('sdc', 'SPARE'))
        self.assertEqual(self.run_helper().code, M.IDENTITY_AMBIGUOUS)
        self.assertEqual(self.world.events, [])

    def test_a_failing_step_is_a_failure_that_claims_nothing_preserved(self):
        for tool, code in (('mkfs.exfat', M.FORMAT_FAILED), ('mount', M.FORMAT_FAILED),
                           ('fsck.exfat', M.VERIFY_FAILED), ('sync', M.FORMAT_FAILED), ('udevadm', M.FORMAT_FAILED)):
            self.setUp()
            self.runner.fail_on = tool
            res = self.run_helper()
            self.assertEqual((res.ok, res.code, res.mutated), (False, code, True), tool)

    def test_a_failed_unmount_of_the_new_filesystem_is_a_failure(self):
        self.runner.fail_argv = H._argv_umount_mp()
        res = self.run_helper()
        self.assertEqual((res.ok, res.code, res.mutated), (False, M.FORMAT_FAILED, True))
        self.assertNotIn(('argv', H._argv_fsck(H.part_node(SEQ, 1))), self.world.events)      # nothing more after it

    def test_failed_synchronisation_is_never_a_success(self):
        self.runner.fail_on = 'sync'
        res = self.run_helper()
        self.assertFalse(res.ok)
        self.assertTrue(res.mutated)

    def test_unverifiable_marker_fails(self):
        self.fs.ok = False
        res = self.run_helper()
        self.assertEqual((res.ok, res.mutated), (False, True))
        self.assertEqual(self.runner.calls[-1][0], ('umount', '--', H.MOUNTPOINT))     # still unmounted

    def test_device_vanishing_during_preparation(self):
        self.world.hook = lambda n: self.world.remove_stick() if n == 1 else None
        res = self.run_helper()
        self.assertEqual((res.code, res.mutated), (M.DEVICE_GONE, True))

    def test_unmountable_filesystem_is_a_refusal_before_destruction(self):
        self.world.devs[1] = R.device('sdb', 'SPARE', mounts=('/media/u',))
        self.runner.fail_on = 'umount'
        res = self.run_helper()
        self.assertEqual((res.ok, res.mutated), (False, False))
        self.assertEqual([a[0][0] for a in self.runner.calls], ['umount'])
        self.assertEqual(self.destructive(), [])

    def test_a_filesystem_that_stays_mounted_after_unmount_is_refused_before_destruction(self):
        self.world.devs[1] = R.device('sdb', 'SPARE', mounts=('/media/u',))
        self.runner.fail_on = None
        orig = self.runner._effect
        self.runner._effect = lambda argv: None            # the unmount "succeeded" but the kernel still shows the mount
        res = self.run_helper()
        self.runner._effect = orig
        self.assertEqual((res.ok, res.mutated), (False, False))
        self.assertEqual(self.destructive(), [])

    def test_a_device_in_use_by_someone_else_is_refused_before_destruction(self):
        self.world.busy = True
        res = self.run_helper()
        self.assertEqual((res.code, res.mutated), (M.BUSY, False))
        self.assertEqual(self.destructive(), [])

    def test_a_second_concurrent_preparation_is_refused(self):
        self.fs.busy = True
        res = self.run_helper()
        self.assertEqual((res.code, res.mutated), (M.BUSY, False))
        self.assertEqual(self.world.events, [])

    def test_audit_lines_are_bounded_structured_and_hide_the_identity(self):
        self.run_helper()
        self.assertGreaterEqual(len(self.audit), 8)
        for line in self.audit:
            self.assertLessEqual(len(line), 200)
            json.loads(line)
            self.assertNotIn('SPARE', line)

    def test_response_states_it_is_not_secure_erasure(self):
        self.assertFalse(self.run_helper().wire()['secure_erase'])
        self.assertFalse(self.run_helper(geteuid=lambda: 5).wire()['secure_erase'])


class MainTests(HelperBase):
    def call(self, data):
        out = io.BytesIO()
        H.main(io.BytesIO(data), out, runner=self.runner, probe=self.world.probe, which=lambda n: '/x',
               geteuid=lambda: 0, fs=self.fs, audit=self.audit.append, ops=R.FakeOps(self.world), qualified=True)
        return json.loads(out.getvalue())

    def test_cli_round_trip(self):
        self.assertTrue(self.call(json.dumps(request()).encode())['ok'])

    def test_cli_rejects_garbage_without_running_anything(self):
        r = self.call(b'{"op":"sh"}')
        self.assertEqual((r['ok'], r['code'], r['mutated']), (False, M.REQUEST_INVALID, False))
        self.assertEqual(self.runner.calls, [])

    def test_oversized_input_is_not_read_unbounded(self):
        r = self.call(b' ' * 1_000_000)
        self.assertEqual(r['code'], M.REQUEST_INVALID)


class ClientTests(unittest.TestCase):
    REQ = PrepareRequest('m-1', IDENT, 16 * R.GiB, UUID, '2026-12-27', SEQ, DEVT)

    class Sock:
        def __init__(self, reply, boom=False):
            self.sent, self.reply, self.boom = b'', reply, boom

        def sendall(self, b): self.sent += b
        def shutdown(self, how): pass
        def close(self): pass

        def recv(self, n):
            if self.boom:
                raise socket.timeout()
            out, self.reply = self.reply[:n], self.reply[n:]
            return out

    def test_unreachable_helper_is_a_refusal_before_mutation(self):
        def refuse():
            raise FileNotFoundError()
        out = H.PrivilegedPreparer(connect=refuse).prepare(self.REQ)
        self.assertEqual((out.ok, out.code, out.mutated), (False, M.PRIVILEGE_UNAVAILABLE, False))

    def test_request_carries_exactly_the_allowed_fields_and_no_path(self):
        s = self.Sock(json.dumps({'ok': True, 'code': None, 'mutated': True}).encode())
        out = H.PrivilegedPreparer(connect=lambda: s).prepare(self.REQ)
        self.assertTrue(out.ok)
        sent = json.loads(s.sent)
        self.assertEqual(set(sent), {'op', 'identity', 'size_bytes', 'media_uuid', 'date', 'diskseq', 'devt'})
        self.assertNotIn('/dev', s.sent.decode())
        H.parse_request(s.sent)

    def test_a_request_without_a_device_instance_is_refused_before_sending(self):
        s = self.Sock(b'')
        out = H.PrivilegedPreparer(connect=lambda: s).prepare(PrepareRequest('m-1', IDENT, 1, UUID, None))
        self.assertEqual((out.ok, out.code, out.mutated), (False, M.INSTANCE_UNKNOWN, False))
        self.assertEqual(s.sent, b'')

    def test_garbage_or_broken_reply_is_an_unknown_outcome_never_success(self):
        for reply in (b'', b'not json', b'{"ok":"yes","code":null,"mutated":true}'):
            with self.assertRaises(RuntimeError):
                H.PrivilegedPreparer(connect=lambda r=reply: self.Sock(r)).prepare(self.REQ)
        with self.assertRaises(socket.timeout):
            H.PrivilegedPreparer(connect=lambda: self.Sock(b'', boom=True)).prepare(self.REQ)

    def test_default_socket_that_does_not_exist_refuses(self):
        out = H.PrivilegedPreparer(socket_path='/nonexistent/cue.sock').prepare(self.REQ)
        self.assertEqual(out.code, M.PRIVILEGE_UNAVAILABLE)


class EndToEndTests(HelperBase):
    """Manager -> client-shaped preparer -> helper core -> fake runner -> manager verification."""

    def test_a_helper_that_reports_success_but_leaves_no_marker_is_still_not_ready(self):
        from cue.media.prepare import MediaManager
        sysm = R.system(R.internal(), self.stick)

        class P:
            def prepare(self_, req):
                from cue.media.prepare import PrepareOutcome
                return PrepareOutcome(True, None, True)            # claims success, changed nothing
        m = MediaManager(sysm, P())
        mid = M.make_media_id(self.stick.identity, self.stick.size_bytes)
        t = m.confirm(m.begin(mid, 's', 1)['token'], 's', 1)['token']
        res = m.execute(t, 's', 1)
        self.assertEqual((res['state'], res['code']), (M.FAILED, M.VERIFY_FAILED))


if __name__ == '__main__':
    unittest.main()
