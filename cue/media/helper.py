"""The PRIVILEGED media-preparation helper core, its unprivileged client and a test double (ADR 0042, Proposed).

Trust boundary. Cue Core never runs as root. This module's `prepare_backup_media` runs in a separate root process that
is started only by a local, owner-restricted Unix socket (systemd socket activation, `Accept=yes`, see
docs/MEDIA-PREPARATION.md), reads ONE bounded JSON request from stdin and writes ONE JSON response to stdout. It:

* supports exactly one operation, `prepare_backup_media`; every other key, operation or value is rejected;
* accepts a stable hardware identity and capacity, NEVER a path, a command, a filesystem or a label: the device node,
  the partition layout, the filesystem and the label are fixed by this code;
* re-derives the device facts itself from /sys and /proc and re-decides eligibility with the shared pure rules; it does
  not trust anything the caller observed (the caller only names an identity it must independently find exactly once);
* builds only fixed argv lists (never a shell), and a guard rejects any argv that is not one of the fixed shapes, before
  the runner sees it;
* fails safely before any mutation when it is not root or a required utility is missing;
* writes one bounded audit line per step. Formatting is NOT secure erasure and the response says so.

Nothing in the tests runs a real command: the `Runner` is injected and mocked."""
import contextlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import hashlib
from dataclasses import dataclass

from . import facts
from . import model as M

OPERATION = 'prepare_backup_media'
MAX_REQUEST_BYTES = 2048
MAX_RESPONSE_BYTES = 4096
MOUNTPOINT = '/run/cue-media/prepare'
SOCKET_PATH = '/run/cue-media-helper.sock'
BASIC_DATA_GUID = 'EBD0A0A2-B9E5-4433-87C0-68B6B72699C7'     # Microsoft basic data: exFAT on GPT
REQUIRED_UTILITIES = ('umount', 'wipefs', 'sfdisk', 'udevadm', 'mkfs.exfat', 'mount', 'fsck.exfat', 'sync')
_IDENTITY = re.compile(r'usb:[0-9a-f]{4}:[0-9a-f]{4}:[A-Za-z0-9._:\- ]{1,100}')
_DEV = re.compile(r'/dev/[a-z][a-z0-9]{0,30}')
_SCRIPT = f'label: gpt\n,,{BASIC_DATA_GUID}\n'.encode('ascii')
STEP_TIMEOUT = 600


@dataclass(frozen=True)
class Result:
    ok: bool
    code: str | None = None
    mutated: bool = False
    detail: str = ''

    def wire(self) -> dict:
        return {'ok': self.ok, 'code': self.code, 'mutated': self.mutated, 'detail': self.detail[:160],
                'secure_erase': False}


# -- fixed argv shapes ----------------------------------------------------------------------------------------------
def _argv_umount(node): return ('umount', '--', node)
def _argv_wipefs(node): return ('wipefs', '--all', '--', node)
def _argv_sfdisk(node): return ('sfdisk', '--quiet', '--wipe', 'always', '--wipe-partitions', 'always', '--', node)
def _argv_settle(): return ('udevadm', 'settle', '--timeout=15')
def _argv_mkfs(node): return ('mkfs.exfat', '-L', M.BACKUP_LABEL, node)
def _argv_mount(node): return ('mount', '-t', 'exfat', '-o', 'nosuid,nodev,noexec', '--', node, MOUNTPOINT)
def _argv_umount_mp(): return ('umount', '--', MOUNTPOINT)
def _argv_fsck(node): return ('fsck.exfat', '-n', node)
def _argv_sync(): return ('sync',)


def argv_allowed(argv) -> bool:
    """The allow-list. An argv is accepted only if it is exactly one of the fixed shapes with a plain device node."""
    if not isinstance(argv, tuple) or not argv or not all(isinstance(a, str) and '\0' not in a for a in argv):
        return False
    for node in [a for a in argv if a.startswith('/dev/')]:
        if not _DEV.fullmatch(node):
            return False
    nodes = [a for a in argv if a.startswith('/dev/')]
    if len(nodes) > 1:
        return False
    if argv in (_argv_settle(), _argv_umount_mp(), _argv_sync()):
        return True
    if len(nodes) == 1:
        n = nodes[0]
        return argv in (_argv_umount(n), _argv_wipefs(n), _argv_sfdisk(n), _argv_mkfs(n), _argv_mount(n), _argv_fsck(n))
    return False


class ArgvRejected(Exception):
    """An argv that is not one of the fixed shapes was about to be run; it never reaches the runner."""


class Runner:
    def run(self, argv: tuple, input: bytes | None = None, timeout: int = STEP_TIMEOUT) -> tuple:
        raise NotImplementedError


class SubprocessRunner(Runner):
    """The real runner. Only ever invoked in the root helper process on hardware; never by a test. No shell."""

    def run(self, argv, input=None, timeout=STEP_TIMEOUT):
        p = subprocess.run(list(argv), input=input, capture_output=True, timeout=timeout, shell=False, check=False,
                           env={'PATH': '/usr/sbin:/usr/bin:/sbin:/bin', 'LC_ALL': 'C'})
        return p.returncode, (p.stdout + p.stderr)[:512].decode('utf-8', 'replace')


class GuardedRunner(Runner):
    """Wraps any runner so an argv outside the allow-list can never reach it."""

    def __init__(self, inner: Runner):
        self.inner = inner

    def run(self, argv, input=None, timeout=STEP_TIMEOUT):
        if not argv_allowed(argv):
            raise ArgvRejected('argv is not an allowed fixed command')
        return self.inner.run(argv, input, timeout)


class RealFs:
    """The few filesystem actions of the helper besides commands: the private mountpoint, the marker, the lock."""

    def ensure_mountpoint(self):
        os.makedirs(MOUNTPOINT, mode=0o700, exist_ok=True)

    def write_marker(self, data: bytes) -> bool:
        path = os.path.join(MOUNTPOINT, M.MARKER_NAME)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o644)
        try:
            os.write(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
        dfd = os.open(MOUNTPOINT, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
        with open(path, 'rb') as f:
            return f.read(M.MAX_MARKER_BYTES + 1) == data

    @contextlib.contextmanager
    def lock(self):
        import fcntl
        os.makedirs(os.path.dirname(MOUNTPOINT), mode=0o700, exist_ok=True)
        fd = os.open(os.path.dirname(MOUNTPOINT) + '/lock', os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield
        finally:
            os.close(fd)


def parse_request(data: bytes) -> dict:
    """Strict, bounded. Raises ValueError with a fixed message (never echoing input)."""
    if not isinstance(data, (bytes, bytearray)) or len(data) > MAX_REQUEST_BYTES:
        raise ValueError('request too large')
    try:
        doc = json.loads(bytes(data).decode('ascii'))
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise ValueError('request is not JSON') from None
    keys = {'op', 'identity', 'size_bytes', 'media_uuid', 'date'}
    if not isinstance(doc, dict) or set(doc) != keys or doc['op'] != OPERATION:
        raise ValueError('request has unsupported fields or operation')
    if not isinstance(doc['identity'], str) or not _IDENTITY.fullmatch(doc['identity']):
        raise ValueError('identity is not a stable USB hardware identity')
    if type(doc['size_bytes']) is not int or not 1 <= doc['size_bytes'] < 1 << 50:
        raise ValueError('size is invalid')
    try:
        M.encode_marker(doc['media_uuid'], doc['date'])
    except (ValueError, TypeError):
        raise ValueError('marker content is invalid') from None
    return doc


def _audit_line(event: str, identity: str | None, **kw) -> str:
    who = hashlib.sha256((identity or '').encode()).hexdigest()[:8]
    return json.dumps({'event': event, 'media': who, **{k: str(v)[:40] for k, v in kw.items()}}, sort_keys=True)[:200]


def prepare_backup_media(request: dict, *, runner: Runner, probe=None, which=shutil.which, geteuid=os.geteuid,
                         fs=None, audit=None) -> Result:
    """Prepare ONE device named by hardware identity. All safety decisions are re-made here."""
    fs = fs or RealFs()
    audit = audit or (lambda line: print(line, file=sys.stderr))
    probe = probe or (lambda: facts.read_devices())
    guarded = GuardedRunner(runner)
    ident = request['identity']
    audit(_audit_line('request', ident, op=request['op']))
    if geteuid() != 0:
        return _refuse(audit, ident, M.PRIVILEGE_UNAVAILABLE, 'the helper is not running with privilege')
    missing = [u for u in REQUIRED_UTILITIES if which(u) is None]
    if missing:
        return _refuse(audit, ident, M.UTILITY_MISSING, 'a required utility is missing: ' + missing[0])
    found = [d for d in probe() if d.identity == ident]
    if len(found) != 1 or found[0].size_bytes != request['size_bytes']:
        return _refuse(audit, ident, M.MEDIA_UNKNOWN if not found else M.IDENTITY_AMBIGUOUS,
                       'the device was not found exactly once with the stated capacity')
    # an independent decision: the same pure rules, re-run on facts the helper itself read
    desc = M.classify(found[0])
    bad = [r for r in desc.refusal_reasons if r in M.PROTECTIONS]
    if bad or not _DEV.fullmatch('/dev/' + found[0].name):
        return _refuse(audit, ident, bad[0] if bad else M.TOPOLOGY_UNREADABLE, 'the device is protected')
    disk = '/dev/' + found[0].name
    steps = 0

    def step(label, argv, data=None):
        nonlocal steps
        steps += 1
        rc, out = guarded.run(argv, data)
        audit(_audit_line('step', ident, step=label, rc=rc))
        return rc == 0

    def present():
        return sum(1 for d in probe() if d.identity == ident) == 1

    try:
        with fs.lock():
            for p in found[0].partitions:
                if p.mountpoints and not step('unmount', _argv_umount('/dev/' + p.name)):
                    return _refuse(audit, ident, M.FORMAT_FAILED, 'a mounted filesystem could not be unmounted')
            if not step('wipe', _argv_wipefs(disk)) or not present():
                return _failed(audit, ident, 'wipe failed or the device vanished')
            if not step('partition', _argv_sfdisk(disk), _SCRIPT) or not step('settle', _argv_settle()):
                return _failed(audit, ident, 'partitioning failed')
            again = [d for d in probe() if d.identity == ident]
            if len(again) != 1 or len(again[0].partitions) != 1:
                return _failed(audit, ident, 'the new layout could not be established', gone=not again)
            part = '/dev/' + again[0].partitions[0].name
            if not _DEV.fullmatch(part):
                return _failed(audit, ident, 'unexpected partition name')
            if not step('mkfs', _argv_mkfs(part)):
                return _failed(audit, ident, 'filesystem creation failed')
            fs.ensure_mountpoint()
            if not step('mount', _argv_mount(part)):
                return _failed(audit, ident, 'the new filesystem could not be mounted')
            try:
                ok = fs.write_marker(M.encode_marker(request['media_uuid'], request['date']))
            finally:
                step('unmount_new', _argv_umount_mp())
            if not ok:
                return _failed(audit, ident, 'the marker could not be verified')
            if not step('fsck', _argv_fsck(part)):
                return _failed(audit, ident, 'filesystem verification failed', code=M.VERIFY_FAILED)
            step('sync', _argv_sync())
    except ArgvRejected:
        return _failed(audit, ident, 'an internal command was rejected by the allow-list', code=M.REQUEST_INVALID)
    except BlockingIOError:
        return _refuse(audit, ident, M.BUSY, 'another preparation is running')
    except (OSError, subprocess.TimeoutExpired) as e:
        return _failed(audit, ident, 'an operation failed: ' + type(e).__name__)
    audit(_audit_line('done', ident, steps=steps))
    return Result(True, None, True, 'prepared; this was formatting, not secure erasure')


def _refuse(audit, ident, code, detail) -> Result:
    audit(_audit_line('refused', ident, code=code))
    return Result(False, code, False, detail)


def _failed(audit, ident, detail, code=M.FORMAT_FAILED, gone=False) -> Result:
    audit(_audit_line('failed', ident, code=code))
    return Result(False, M.DEVICE_GONE if gone else code, True, detail)


def main(stdin=None, stdout=None, **deps) -> int:
    """Entry point of the helper process: one request on stdin, one response on stdout. Exit 0 whenever a response was
    produced (the response says whether the operation succeeded)."""
    stdin = stdin or sys.stdin.buffer
    stdout = stdout or sys.stdout.buffer
    try:
        req = parse_request(stdin.read(MAX_REQUEST_BYTES + 1))
    except ValueError as e:
        stdout.write(json.dumps(Result(False, M.REQUEST_INVALID, False, str(e)).wire()).encode('ascii'))
        return 0
    deps.setdefault('runner', SubprocessRunner())
    res = prepare_backup_media(req, **deps)
    stdout.write(json.dumps(res.wire()).encode('ascii'))
    return 0


# -- unprivileged client ----------------------------------------------------------------------------------------------
class PrivilegedPreparer:
    """Cue Core's side: sends ONE request to the helper's local Unix socket and reads ONE bounded response. It cannot
    execute anything itself and has no shell, command or path parameter. A helper that is not reachable is a refusal
    BEFORE any mutation (PRIVILEGE_UNAVAILABLE); a connection that breaks AFTER the request was sent is an unknown
    outcome and raises (the manager then reports INTERRUPTED, never success)."""

    def __init__(self, socket_path: str = SOCKET_PATH, timeout: float = 900.0, connect=None):
        self.socket_path, self.timeout = socket_path, timeout
        self._connect = connect or self._unix

    def _unix(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.settimeout(self.timeout)
            s.connect(self.socket_path)
        except BaseException:
            s.close()
            raise
        return s

    def prepare(self, req):
        from .prepare import PrepareOutcome
        body = json.dumps({'op': OPERATION, 'identity': req.identity, 'size_bytes': req.size_bytes,
                           'media_uuid': req.media_uuid, 'date': req.date}, sort_keys=True).encode('ascii')
        try:
            s = self._connect()
        except (OSError, ConnectionError):
            return PrepareOutcome(False, M.PRIVILEGE_UNAVAILABLE, False, 'the preparation helper is not reachable')
        try:
            s.sendall(body)
            s.shutdown(socket.SHUT_WR)
            data = b''
            while len(data) <= MAX_RESPONSE_BYTES:
                chunk = s.recv(1024)
                if not chunk:
                    break
                data += chunk
        finally:
            s.close()
        try:
            doc = json.loads(data.decode('ascii'))
            ok, code, mutated = doc['ok'], doc['code'], doc['mutated']
            if type(ok) is not bool or type(mutated) is not bool or not (code is None or isinstance(code, str)):
                raise ValueError
        except (ValueError, KeyError, TypeError, UnicodeDecodeError):
            raise RuntimeError('the helper response was not understood; the outcome is unknown') from None
        return PrepareOutcome(ok, code, mutated, str(doc.get('detail', ''))[:160])


# -- test double -----------------------------------------------------------------------------------------------------
class ProcessKilled(BaseException):
    """Simulates the process dying mid-operation (not an Exception: nothing may catch it and carry on)."""


class MockPreparer:
    """Applies a preparation to a `FakeMediaSystem` instead of a disk. `mode`: 'success', 'refuse', 'fail_after',
    'verify_fail', 'removed', 'crash', 'raise'. Records every request; nothing here can touch a device."""

    def __init__(self, system, mode='success', code=None, mount_root=None):
        self.system, self.mode, self.code, self.mount_root = system, mode, code, mount_root
        self.calls = []

    def prepare(self, req):
        from .prepare import PrepareOutcome
        self.calls.append(req)
        raw = next((d for d in self.system.scan() if d.identity == req.identity), None)
        if raw is None:
            return PrepareOutcome(False, M.DEVICE_GONE, False)
        if self.mode == 'refuse':
            return PrepareOutcome(False, self.code or M.PRIVILEGE_UNAVAILABLE, False)
        wipe = dict(partitions=(), marker_bytes=None, root_names=(), has_archives=False, mount_root=None)
        if self.mode == 'crash':
            self.system.mutate(raw.name, **wipe)
            raise ProcessKilled()
        if self.mode == 'raise':
            self.system.mutate(raw.name, **wipe)
            raise RuntimeError('helper connection lost')
        if self.mode == 'fail_after':
            self.system.mutate(raw.name, **wipe)
            return PrepareOutcome(False, self.code or M.FORMAT_FAILED, True)
        if self.mode == 'removed':
            self.system.remove(raw.name)
            return PrepareOutcome(False, M.DEVICE_GONE, True)
        marker = M.encode_marker(req.media_uuid, req.date)
        if self.mode == 'verify_fail':
            marker = b'{broken'
        part = M.RawPartition(raw.name + '1', raw.size_bytes, 'exfat', M.BACKUP_LABEL,
                              ('/media/cue-backup',) if self.mount_root else ())
        self.system.mutate(raw.name, partitions=(part,), marker_bytes=marker, root_names=(M.MARKER_NAME,),
                           has_archives=False, mount_root=self.mount_root)
        return PrepareOutcome(True, None, True)


if __name__ == "__main__":
    sys.exit(main())
