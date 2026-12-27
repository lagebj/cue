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


class RecordingRunner(H.Runner):
    def __init__(self, fail_on=None, on_run=None):
        self.calls, self.fail_on, self.on_run = [], fail_on, on_run

    def run(self, argv, input=None, timeout=0):
        assert isinstance(argv, tuple) and all(isinstance(a, str) for a in argv)
        self.calls.append((argv, input))
        if self.on_run:
            self.on_run(argv)
        return (1 if self.fail_on and argv[0] == self.fail_on else 0), 'out'


class FakeFs:
    def __init__(self, ok=True):
        self.ok, self.marker, self.locked = ok, None, 0

    def ensure_mountpoint(self): pass

    def write_marker(self, data):
        self.marker = data
        return self.ok

    def lock(self):
        import contextlib
        fs = self

        @contextlib.contextmanager
        def cm():
            fs.locked += 1
            yield
        return cm()


def request(**kw):
    r = {'op': H.OPERATION, 'identity': IDENT, 'size_bytes': 16 * R.GiB, 'media_uuid': UUID, 'date': '2026-12-27'}
    r.update(kw)
    return r


class HelperBase(unittest.TestCase):
    def setUp(self):
        self.stick = R.device('sdb', 'SPARE')
        self.devs = [R.internal(), self.stick]
        self.runner = RecordingRunner(on_run=self.apply)
        self.fs, self.audit = FakeFs(), []

    def apply(self, argv):                 # the simulated effect of partitioning, so the helper can re-probe
        if argv[0] == 'sfdisk':
            self.devs[1] = R.device('sdb', 'SPARE', fs=None, partitions=(R.part('sdb1', None),))

    def run_helper(self, req=None, **kw):
        deps = dict(runner=self.runner, probe=lambda: tuple(self.devs), which=lambda n: '/usr/sbin/' + n,
                    geteuid=lambda: 0, fs=self.fs, audit=self.audit.append)
        deps.update(kw)
        return H.prepare_backup_media(req or request(), **deps)


class RequestTests(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(H.parse_request(json.dumps(request()).encode())['identity'], IDENT)

    def test_rejects_everything_else(self):
        bad = [b'', b'x', b'[]', b'{}', b'x' * 5000, json.dumps(request(op='format_anything')).encode(),
               json.dumps(request(identity='/dev/sdb')).encode(), json.dumps(request(identity='sdb')).encode(),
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
        for a in (H._argv_umount('/dev/sdb1'), H._argv_wipefs('/dev/sdb'), H._argv_sfdisk('/dev/sdb'),
                  H._argv_settle(), H._argv_mkfs('/dev/sdb1'), H._argv_mount('/dev/sdb1'), H._argv_umount_mp(),
                  H._argv_fsck('/dev/sdb1'), H._argv_sync()):
            self.assertTrue(H.argv_allowed(a), a)

    def test_everything_else_is_not(self):
        for a in (('sh', '-c', 'id'), ('mkfs.exfat', '-L', 'EVIL', '/dev/sdb1'), ('wipefs', '--all', '/dev/../etc/passwd'),
                  ('wipefs', '--all', '--', '/dev/sdb', '/dev/sda'), ('mkfs.ext4', '/dev/sdb1'),
                  ('mount', '--bind', '/', '/mnt'), ('rm', '-rf', '/'), ('umount', '--', '/'), (),
                  ['wipefs'], 'wipefs --all /dev/sdb', ('wipefs', '--all', '--', '/dev/sdb;reboot'),
                  ('wipefs', '--all', '--', '/dev/sdb\0'), ('mount', '-t', 'exfat', '--', '/dev/sdb1', '/mnt/other')):
            self.assertFalse(H.argv_allowed(a), a)

    def test_the_guard_stops_a_bad_argv_before_the_runner(self):
        rec = RecordingRunner()
        g = H.GuardedRunner(rec)
        for a in (('sh', '-c', 'id'), 'wipefs', ['wipefs', '--all', '--', '/dev/sdb']):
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
        names = [a[0][0] for a in self.runner.calls]
        self.assertEqual(names, ['wipefs', 'sfdisk', 'udevadm', 'mkfs.exfat', 'mount', 'umount', 'fsck.exfat', 'sync'])
        argv = {a[0][0]: a[0] for a in self.runner.calls}
        self.assertEqual(argv['mkfs.exfat'], ('mkfs.exfat', '-L', 'CUE_BACKUP', '/dev/sdb1'))
        self.assertEqual(argv['wipefs'][-1], '/dev/sdb')
        self.assertIn(b'gpt', dict((a[0][0], a[1]) for a in self.runner.calls)['sfdisk'])
        for a, _ in self.runner.calls:
            self.assertTrue(H.argv_allowed(a), a)
        self.assertEqual(M.parse_marker(self.fs.marker)[0], 'valid')
        self.assertEqual(self.fs.locked, 1)

    def test_nothing_is_derived_from_the_request_but_identity_size_uuid_and_date(self):
        self.run_helper(request(date=None))
        flat = ' '.join(' '.join(a) for a, _ in self.runner.calls)
        self.assertNotIn(UUID, flat)
        self.assertNotIn('SPARE', flat)

    def test_mounted_removable_filesystems_are_unmounted_first(self):
        self.devs[1] = R.device('sdb', 'SPARE', mounts=('/media/u',))
        self.run_helper()
        self.assertEqual(self.runner.calls[0][0], ('umount', '--', '/dev/sdb1'))

    def test_not_root_refuses_before_any_mutation(self):
        res = self.run_helper(geteuid=lambda: 1000)
        self.assertEqual((res.ok, res.code, res.mutated), (False, M.PRIVILEGE_UNAVAILABLE, False))
        self.assertEqual(self.runner.calls, [])

    def test_missing_utility_refuses_before_any_mutation(self):
        res = self.run_helper(which=lambda n: None if n == 'mkfs.exfat' else '/x')
        self.assertEqual((res.code, res.mutated), (M.UTILITY_MISSING, False))
        self.assertIn('mkfs.exfat', res.detail)
        self.assertEqual(self.runner.calls, [])

    def test_the_helper_independently_refuses_protected_devices(self):
        cases = {M.BOOT_DEVICE: dict(boot=True), M.STORE_DEVICE: dict(store=True), M.SYSTEM_MOUNT: dict(mounts=('/home',)),
                 M.DEPENDENT_DEVICE: dict(holders=('dm-0',))}
        for code, kw in cases.items():
            self.devs[1] = R.device('sdb', 'SPARE', **kw)
            res = self.run_helper()
            self.assertEqual((res.code, res.mutated), (code, False), code)
        self.assertEqual(self.runner.calls, [])

    def test_unknown_changed_or_duplicate_device_is_refused(self):
        self.assertEqual(self.run_helper(request(identity='usb:0781:5567:NOPE')).code, M.MEDIA_UNKNOWN)
        self.assertEqual(self.run_helper(request(size_bytes=1 << 20)).code, M.IDENTITY_AMBIGUOUS)
        self.devs.append(R.device('sdc', 'SPARE'))
        self.assertEqual(self.run_helper().code, M.IDENTITY_AMBIGUOUS)
        self.assertEqual(self.runner.calls, [])

    def test_a_failing_step_is_a_failure_that_claims_nothing_preserved(self):
        for tool, code in (('wipefs', M.FORMAT_FAILED), ('sfdisk', M.FORMAT_FAILED), ('mkfs.exfat', M.FORMAT_FAILED),
                           ('mount', M.FORMAT_FAILED), ('fsck.exfat', M.VERIFY_FAILED)):
            self.setUp()
            self.runner.fail_on = tool
            res = self.run_helper()
            self.assertEqual((res.ok, res.code, res.mutated), (False, code, True), tool)

    def test_unverifiable_marker_fails(self):
        self.fs.ok = False
        res = self.run_helper()
        self.assertEqual((res.ok, res.mutated), (False, True))
        self.assertEqual(self.runner.calls[-1][0], ('umount', '--', H.MOUNTPOINT))     # still unmounted

    def test_device_vanishing_during_preparation(self):
        def gone(argv):
            if argv[0] == 'wipefs':
                self.devs.pop(1)
        self.runner.on_run = gone
        res = self.run_helper()
        self.assertEqual((res.code, res.mutated), (M.FORMAT_FAILED, True))

    def test_unmountable_filesystem_is_a_refusal_before_destruction(self):
        self.devs[1] = R.device('sdb', 'SPARE', mounts=('/media/u',))
        self.runner.fail_on = 'umount'
        res = self.run_helper()
        self.assertEqual((res.ok, res.mutated), (False, False))
        self.assertEqual([a[0][0] for a in self.runner.calls], ['umount'])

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
        H.main(io.BytesIO(data), out, runner=self.runner, probe=lambda: tuple(self.devs), which=lambda n: '/x',
               geteuid=lambda: 0, fs=self.fs, audit=self.audit.append)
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
    REQ = PrepareRequest('m-1', IDENT, 16 * R.GiB, UUID, '2026-12-27')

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
        self.assertEqual(set(sent), {'op', 'identity', 'size_bytes', 'media_uuid', 'date'})
        self.assertNotIn('/dev', s.sent.decode())
        H.parse_request(s.sent)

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
