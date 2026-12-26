"""Staged, validated, atomic and reversible YAML configuration management (ADR 0023, spec 12).

A SEMANTIC service in front of the existing YAML configuration: a controller never writes YAML. Staging builds
the complete resulting document and validates it with the existing `cue.config.parse`; apply writes exactly the
bytes that were validated, atomically, keeping one previous valid file for rollback. Only the explicit allow-list
below is manageable. Every manageable setting today is read once at startup, so every applied change is
`restart`: there is no hot reload, a running playback instance is never touched, and nothing here changes the
running process.

FIXTURE-BASED: this milestone exercises the service on isolated temporary files only. It is not wired to the
installed appliance configuration; installation and activation are separate, later work.
"""
import hashlib
import os
import threading
from dataclasses import dataclass
from typing import Mapping

import yaml

from cue import config as cueconfig

from .diagnostics import safe_text

MAX_CONFIG_BYTES = 65536
RESTART, IDLE = 'restart', 'idle'    # effect classes; IDLE (hot, idle-only) has no member today by design


@dataclass(frozen=True)
class Setting:
    key: str
    effect: str          # RESTART | IDLE
    kind: str            # 'int' | 'float' | 'enum'
    lo: float | None = None
    hi: float | None = None
    choices: tuple = ()
    why: str = ''


# The allow-list of controller-manageable settings. Everything else in the YAML model (audio, setlist, cache
# directory and limits, retained history, verification mode, controller mapping, status file) is protected:
# hardware identity, storage reserves and safe-boot inputs may not be changed through the protocol.
MANAGED = {s.key: s for s in (
    Setting('logging.level', RESTART, 'enum', choices=('DEBUG', 'INFO', 'WARNING', 'ERROR'),
            why='logging is configured once at startup'),
    Setting('logging.format', RESTART, 'enum', choices=('text', 'json'), why='logging is configured once at startup'),
    Setting('playback.start_timeout_seconds', RESTART, 'float', 1.0, 30.0, why='read when the player is built'),
    Setting('playback.stop_timeout_seconds', RESTART, 'float', 1.0, 30.0, why='read when the player is built'),
    Setting('usb.poll_interval_seconds', RESTART, 'float', 0.5, 60.0, why='read when the USB watcher starts'),
    Setting('usb.mount_timeout_seconds', RESTART, 'float', 5.0, 300.0, why='read when the USB watcher starts'),
    Setting('usb.import_timeout_seconds', RESTART, 'float', 60.0, 14400.0, why='read when the USB watcher starts'),
    Setting('status.interval_seconds', RESTART, 'float', 0.1, 1.0, why='read when the publisher starts'),
)}


# Areas that are never manageable through the protocol: hardware identity, storage limits and reserves,
# controller mapping and the status publication path.
PROTECTED = ('audio', 'setlist', 'cache', 'controller', 'status.file', 'status.enabled', 'status.allow_non_volatile',
             'logging (other keys)', 'playback (other keys)', 'usb.filesystems')


class ConfigFs:
    """The filesystem port. Tests substitute failing variants; production-like behaviour is the default."""

    def read(self, path: str) -> bytes:
        with open(path, 'rb') as f:
            data = f.read(MAX_CONFIG_BYTES + 1)
        if len(data) > MAX_CONFIG_BYTES:
            raise OSError('configuration too large')
        return data

    def exists(self, path: str) -> bool:
        return os.path.isfile(path)

    def write_temp(self, path: str, data: bytes) -> str:
        tmp = f'{path}.tmp-{os.getpid()}-{threading.get_ident()}'
        try:
            with open(tmp, 'wb') as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            if os.path.exists(path):
                os.chmod(tmp, os.stat(path).st_mode & 0o7777)
        except BaseException:
            self.remove(tmp)
            raise
        return tmp

    def replace(self, tmp: str, path: str) -> None:
        os.replace(tmp, path)
        fd = os.open(os.path.dirname(os.path.abspath(path)), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def remove(self, tmp: str) -> None:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def revision_of(data: bytes) -> str:
    """Configuration revision: a digest of the exact file bytes (provisional choice, like the domain digests),
    so it survives a restart and detects any change, including one made outside the protocol."""
    return hashlib.sha256(data).hexdigest()[:16]


@dataclass(frozen=True)
class Result:
    ok: bool
    reason: str | None = None
    detail: str = ''
    data: Mapping | None = None


def _ok(detail='', **data):
    return Result(True, None, detail, data)


def _no(reason, detail=''):
    return Result(False, reason, detail)


@dataclass(frozen=True)
class Staged:
    proposal_id: str
    owner: str
    epoch: int
    base_revision: str
    new_bytes: bytes
    changes: tuple            # ((key, from, to), ...) sorted by key
    digest: str


def _flatten(d, prefix=''):
    out = {}
    for k, v in d.items():
        key = f'{prefix}{k}'
        if isinstance(v, dict):
            out.update(_flatten(v, key + '.'))
        else:
            out[key] = repr(v)
    return out


class ConfigService:
    """One instance per configuration file. All state is behind one lock that is NOT the appliance arbitration
    lock; file I/O happens under it, so a slow disk never delays physical GO or STOP."""

    def __init__(self, path: str, fs: ConfigFs | None = None):
        self.path = path
        self.previous_path = path + '.previous'
        self.fs = fs or ConfigFs()
        self._lock = threading.Lock()
        self._staged: Staged | None = None
        self._counter = 0

    # -- reading ---------------------------------------------------------------------------------------
    def _read(self):
        data = self.fs.read(self.path)
        doc = yaml.safe_load(data)
        if not isinstance(doc, dict):
            raise ValueError('configuration must be a mapping')
        return data, doc

    def _validate(self, doc):
        cueconfig.parse(doc, base_dir=os.path.dirname(os.path.abspath(self.path)))

    def revision(self) -> str | None:
        with self._lock:
            return self._revision()

    def _revision(self):
        try:
            return revision_of(self.fs.read(self.path))
        except Exception:
            return None

    def previous_revision(self) -> str | None:
        with self._lock:
            try:
                return revision_of(self.fs.read(self.previous_path)) if self.fs.exists(self.previous_path) else None
            except Exception:
                return None

    def inspect(self) -> Result:
        """The current revision, the manageable settings with their current values, bounds and effect class,
        and the protected areas. Read-only; grants no right to mutate."""
        with self._lock:
            try:
                data, doc = self._read()
            except Exception:
                return _no('INVALID_CONFIGURATION', 'The current configuration cannot be read.')
            settings = []
            for s in MANAGED.values():
                sec, _, name = s.key.partition('.')
                settings.append({'key': s.key, 'effect': s.effect, 'kind': s.kind,
                                 'current': (doc.get(sec) or {}).get(name),
                                 'min': s.lo, 'max': s.hi, 'choices': list(s.choices)})
            return _ok('', revision=revision_of(data), settings=settings, protected=list(PROTECTED))

    def staged_status(self, epoch: int | None = None) -> dict | None:
        with self._lock:
            st = self._live_staged(epoch)
            if st is None:
                return None
            return {'proposal': st.proposal_id, 'base_revision': st.base_revision,
                    'changes': [{'key': k, 'from': a, 'to': b, 'effect': MANAGED[k].effect} for k, a, b in st.changes]}

    def _live_staged(self, epoch):
        if self._staged is not None and epoch is not None and self._staged.epoch != epoch:
            self._staged = None   # a mode transition ends the management session that staged it
        return self._staged

    # -- staging ---------------------------------------------------------------------------------------
    def stage(self, owner: str, epoch: int, expected_revision: str, changes: Mapping) -> Result:
        with self._lock:
            if self._live_staged(epoch) is not None:
                return _no('STAGED_CHANGE_EXISTS', 'Discard the staged change before staging another.')
            try:
                data, doc = self._read()
            except Exception:
                return _no('INVALID_CONFIGURATION', 'The current configuration cannot be read.')
            if revision_of(data) != expected_revision:
                return _no('REVISION_CONFLICT', 'The configuration changed since it was read.')
            for key in changes:
                if key not in MANAGED:
                    return _no('SETTING_NOT_MANAGEABLE', f'"{key}" is not a manageable setting.')
            problems, edits = [], []
            for key in sorted(changes):
                s, v = MANAGED[key], changes[key]
                if s.kind == 'enum':
                    ok = type(v) is str and v in s.choices
                elif s.kind == 'int':
                    ok = type(v) is int and s.lo <= v <= s.hi
                else:
                    ok = type(v) in (int, float) and s.lo <= v <= s.hi
                if not ok:
                    problems.append(f'"{key}" is outside its managed bounds or of the wrong type')
                    continue
                sec, _, name = key.partition('.')
                old = (doc.get(sec) or {}).get(name)
                if old != v or type(old) is not type(v):
                    edits.append((key, old, v))
            if problems:
                return _no('INVALID_CONFIGURATION', safe_text('; '.join(problems)))
            if not edits:
                return _no('INVALID_CONFIGURATION', 'The proposal changes nothing.')
            new = yaml.safe_load(data)
            for key, _, v in edits:
                sec, _, name = key.partition('.')
                if not isinstance(new.get(sec), dict):
                    new[sec] = {}
                new[sec][name] = v
            try:
                self._validate(new)
            except cueconfig.ConfigError as e:
                return _no('INVALID_CONFIGURATION', safe_text('; '.join(e.problems[:4])))
            except Exception:
                return _no('INVALID_CONFIGURATION', 'The resulting configuration could not be validated.')
            new_bytes = yaml.safe_dump(new, sort_keys=False, default_flow_style=False).encode('utf-8')
            if len(new_bytes) > MAX_CONFIG_BYTES:
                return _no('INVALID_CONFIGURATION', 'The resulting configuration is too large.')
            self._counter += 1
            digest = hashlib.sha256(new_bytes).hexdigest()[:16]
            self._staged = Staged(f'p{self._counter}', owner, epoch, revision_of(data), new_bytes,
                                  tuple(edits), digest)
            st = self._staged
            return _ok('Validated; confirm to apply.', proposal=st.proposal_id, base_revision=st.base_revision,
                       digest=st.digest,
                       changes=[{'key': k, 'from': a, 'to': b, 'effect': MANAGED[k].effect} for k, a, b in st.changes])

    def staged_digest(self, proposal_id: str, epoch: int, owner: str) -> tuple[str, str] | None:
        """(base revision, digest) of the live proposal this session staged; what a confirmation is bound to.
        Another session's proposal is indistinguishable from none."""
        with self._lock:
            st = self._live_staged(epoch)
            if st is None or st.proposal_id != proposal_id or st.owner != owner:
                return None
            return st.base_revision, st.digest

    def owner_of_staged(self) -> str | None:
        with self._lock:
            return self._staged.owner if self._staged else None

    def discard(self) -> Result:
        with self._lock:
            if self._staged is None:
                return _no('NO_STAGED_CHANGE', 'There is nothing staged.')
            self._staged = None
            return _ok('The staged change was discarded.')

    def session_closed(self, session: str) -> None:
        """A staged change belongs to the session that staged it: it is dropped with it, never applied later."""
        with self._lock:
            if self._staged is not None and self._staged.owner == session:
                self._staged = None

    # -- applying and rolling back ---------------------------------------------------------------------
    def apply(self, owner: str, epoch: int, proposal_id: str, expected_revision: str, digest: str) -> Result:
        with self._lock:
            st = self._live_staged(epoch)
            if st is None or st.proposal_id != proposal_id or st.owner != owner:
                return _no('NO_STAGED_CHANGE', 'There is no matching staged change for this session.')
            if st.digest != digest:
                return _no('CONFIRMATION_INVALID', 'The confirmation is for a different proposal.')
            try:
                current = self.fs.read(self.path)
            except Exception:
                return _no('CONFIG_APPLY_FAILED', 'The current configuration cannot be read.')
            if revision_of(current) != expected_revision or st.base_revision != expected_revision:
                self._staged = None   # obsolete: it was validated against a revision that is no longer current
                return _no('REVISION_CONFLICT', 'The configuration changed since the change was staged.')
            res = self._swap(current, st.new_bytes)
            if res.ok:
                self._staged = None
            return res

    def rollback(self, expected_revision: str) -> Result:
        with self._lock:
            try:
                current = self.fs.read(self.path)
            except Exception:
                return _no('CONFIG_APPLY_FAILED', 'The current configuration cannot be read.')
            if revision_of(current) != expected_revision:
                return _no('REVISION_CONFLICT', 'The configuration changed since it was read.')
            if not self.fs.exists(self.previous_path):
                return _no('NO_PREVIOUS_CONFIGURATION', 'There is no previous configuration.')
            try:
                prev_bytes = self.fs.read(self.previous_path)
                prev = yaml.safe_load(prev_bytes)
                cur = yaml.safe_load(current)
                if not isinstance(prev, dict) or not isinstance(cur, dict):
                    raise ValueError
                self._validate(prev)
            except cueconfig.ConfigError:
                return _no('NO_PREVIOUS_CONFIGURATION', 'The previous configuration is no longer valid.')
            except Exception:
                return _no('NO_PREVIOUS_CONFIGURATION', 'The previous configuration cannot be read.')
            if prev_bytes == current:
                return _no('NO_PREVIOUS_CONFIGURATION', 'The previous configuration is identical to the current one.')
            a, b = _flatten(cur), _flatten(prev)
            for key in sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k)):
                if key not in MANAGED:
                    return _no('SETTING_NOT_MANAGEABLE', 'The previous configuration differs in a protected setting.')
            self._staged = None
            return self._swap(current, prev_bytes)

    def _swap(self, current: bytes, new: bytes) -> Result:
        """Make `new` the configuration and `current` the previous one. Both files are fully written and synced
        as temporaries first; the live file is replaced last, so a failure at any step leaves it untouched. If the
        final replacement fails the previous file is restored to what it was."""
        fs, tmps = self.fs, []
        try:
            older = fs.read(self.previous_path) if fs.exists(self.previous_path) else None
        except Exception:
            older = None
        try:
            new_tmp = fs.write_temp(self.path, new)
            tmps.append(new_tmp)
            prev_tmp = fs.write_temp(self.previous_path, current)
            tmps.append(prev_tmp)
            fs.replace(prev_tmp, self.previous_path)
            tmps.remove(prev_tmp)
            try:
                fs.replace(new_tmp, self.path)
                tmps.remove(new_tmp)
            except Exception:
                self._restore_previous(older)
                raise
        except Exception:
            for t in tmps:
                fs.remove(t)
            return _no('CONFIG_APPLY_FAILED', 'The change could not be written; the previous configuration is intact.')
        return _ok('Applied; effective after the next restart.', revision=revision_of(new), effect=RESTART)

    def _restore_previous(self, older: bytes | None) -> None:
        try:
            if older is None:
                self.fs.remove(self.previous_path)
            else:
                t = self.fs.write_temp(self.previous_path, older)
                self.fs.replace(t, self.previous_path)
        except Exception:
            pass
