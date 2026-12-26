"""Staged, validated, atomic and reversible YAML configuration management (ADR 0023, spec 12).

A SEMANTIC service in front of the existing YAML configuration: a controller never writes YAML. Staging builds
the complete resulting document and validates it with the existing `cue.config.parse`; apply writes exactly the
bytes that were validated, atomically, keeping one previous valid file for rollback. Only the explicit allow-list
below is manageable. Every manageable setting today is read once at startup, so every applied change is
`restart`: there is no hot reload, a running playback instance is never touched, and nothing here changes the
running process.

FIXTURE-BASED: this milestone exercises the service on isolated temporary files only. It is not wired to the
installed appliance configuration; installation and activation are separate, later work.

Locks and I/O. `_state` guards only the in-memory proposal and recovery flag and is never held during file I/O.
`_io` serialises the file transactions (apply, rollback, reconcile) and is never taken while holding `_state`.
Neither is the appliance arbitration lock: the controller core registers an admitted transaction with
`CueApp` BEFORE calling here and releases it afterwards, and never calls this module under that lock.

Transaction model (and its limits). A change writes two fully synced temporary files, replaces the rollback
copy and then the live file, and verifies by reading both back. A failure is followed by an explicit
restore-and-verify of the original state; only a verified outcome is reported as such. When the outcome cannot
be established the service reports CONFIG_RECOVERY_REQUIRED and refuses every further mutation until
`reconcile()` (or a new service instance after a restart). Assumptions: the file is written by this service
only; an external writer racing the transaction is NOT coordinated (a change between the read and the replace
is possible). Directory-sync behaviour and power-loss durability are not proved by these fixture tests.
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
    kind: str            # 'int' | 'float' | 'enum' | 'bool'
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
    # ADR 0022: the level policy is read once at start; gains are re-planned for the active setlist while idle and
    # applied to a staged setlist only at its idle activation. The bypass list stays protected (deliberate YAML edit).
    Setting('normalization.enabled', RESTART, 'bool', why='read at start; opt-in, unity by default'),
    Setting('normalization.target_lufs', RESTART, 'float', -50.0, 0.0, why='read at start; attenuation only'),
    Setting('normalization.true_peak_ceiling_dbtp', RESTART, 'float', -20.0, 0.0,
            why='read at start; attenuation only'),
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
    """One instance per configuration file."""

    def __init__(self, path: str, fs: ConfigFs | None = None):
        self.path = path
        self.previous_path = path + '.previous'
        self.fs = fs or ConfigFs()
        self._state = threading.Lock()
        self._io = threading.Lock()
        self._staged: Staged | None = None
        self._applying: str | None = None      # proposal id of the transaction currently committing a proposal
        self._recovery: str | None = None      # set when an outcome could not be established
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
        try:
            return revision_of(self.fs.read(self.path))
        except Exception:
            return None

    def previous_revision(self) -> str | None:
        try:
            return revision_of(self.fs.read(self.previous_path)) if self.fs.exists(self.previous_path) else None
        except Exception:
            return None

    @property
    def recovery_required(self) -> bool:
        with self._state:
            return self._recovery is not None

    def _blocked(self) -> Result | None:
        with self._state:
            if self._recovery is not None:
                return _no('CONFIG_RECOVERY_REQUIRED', self._recovery)
        return None

    def inspect(self) -> Result:
        """The current revision, the manageable settings with their current values, bounds and effect class,
        and the protected areas. Read-only; grants no right to mutate."""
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
        return _ok('', revision=revision_of(data), settings=settings, protected=list(PROTECTED),
                   recovery_required=self.recovery_required)

    # -- proposals: in-memory, owned by one session and one control epoch ------------------------------
    def staged_status(self, epoch: int | None = None, owner: str | None = None) -> dict | None:
        """READ-ONLY view of the proposal the given session staged in the given epoch. It never changes the
        lifecycle: a delayed read carrying an obsolete epoch sees nothing and clears nothing."""
        with self._state:
            st = self._staged
            if st is None or (epoch is not None and st.epoch != epoch) or (owner is not None and st.owner != owner):
                return None
            return {'proposal': st.proposal_id, 'base_revision': st.base_revision,
                    'changes': [{'key': k, 'from': a, 'to': b, 'effect': MANAGED[k].effect} for k, a, b in st.changes]}

    def staged_digest(self, proposal_id: str, epoch: int, owner: str) -> tuple[str, str] | None:
        """(base revision, digest) of the live proposal this session staged; what a confirmation is bound to.
        Another session's proposal is indistinguishable from none."""
        with self._state:
            st = self._staged
            if st is None or st.proposal_id != proposal_id or st.owner != owner or st.epoch != epoch:
                return None
            return st.base_revision, st.digest

    def discard(self, owner: str | None = None, epoch: int | None = None) -> Result:
        """Discard a proposal. With an owner, only that session's proposal in that epoch (anything else is
        indistinguishable from nothing staged); without one, the maintainer's explicit discard."""
        with self._state:
            st = self._staged
            if st is None or (owner is not None and (st.owner != owner or (epoch is not None and st.epoch != epoch))):
                return _no('NO_STAGED_CHANGE', 'There is nothing staged.')
            if self._applying == st.proposal_id:
                return _no('OPERATION_STATE_INVALID', 'The change is being applied.')
            self._staged = None
            return _ok('The staged change was discarded.')

    def session_closed(self, session: str) -> None:
        """A proposal belongs to the session that staged it: it is dropped with it, never applied later. A
        transaction that already admitted it keeps its own lifecycle and consumes it itself."""
        with self._state:
            if self._staged is not None and self._staged.owner == session and self._applying != self._staged.proposal_id:
                self._staged = None

    def epoch_changed(self, epoch: int) -> None:
        """A mode transition ends the management session that staged a proposal."""
        with self._state:
            if self._staged is not None and self._staged.epoch != epoch and self._applying != self._staged.proposal_id:
                self._staged = None

    # -- staging ---------------------------------------------------------------------------------------
    def stage(self, owner: str, epoch: int, expected_revision: str, changes: Mapping) -> Result:
        blocked = self._blocked()
        if blocked:
            return blocked
        with self._state:
            if self._staged is not None and self._staged.epoch != epoch and self._applying != self._staged.proposal_id:
                self._staged = None       # obsolete: staged in an earlier control epoch
            if self._staged is not None:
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
            elif s.kind == 'bool':
                ok = type(v) is bool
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
        digest = hashlib.sha256(new_bytes).hexdigest()[:16]
        with self._state:
            if self._staged is not None:
                return _no('STAGED_CHANGE_EXISTS', 'Discard the staged change before staging another.')
            self._counter += 1
            st = self._staged = Staged(f'p{self._counter}', owner, epoch, revision_of(data), new_bytes,
                                       tuple(edits), digest)
        return _ok('Validated; confirm to apply.', proposal=st.proposal_id, base_revision=st.base_revision,
                   digest=st.digest,
                   changes=[{'key': k, 'from': a, 'to': b, 'effect': MANAGED[k].effect} for k, a, b in st.changes])

    # -- applying and rolling back ---------------------------------------------------------------------
    def _check_target(self, current: bytes, target: bytes) -> Result | None:
        """The exact bytes about to be committed must parse and validate, and may differ from the current file
        only in manageable settings. Evaluated on the committed bytes themselves, never on an earlier copy."""
        try:
            cur, tgt = yaml.safe_load(current), yaml.safe_load(target)
            if not isinstance(cur, dict) or not isinstance(tgt, dict):
                raise ValueError
            self._validate(tgt)
        except cueconfig.ConfigError:
            return _no('INVALID_CONFIGURATION', 'The configuration to commit is no longer valid.')
        except Exception:
            return _no('INVALID_CONFIGURATION', 'The configuration to commit cannot be read.')
        a, b = _flatten(cur), _flatten(tgt)
        if any(k not in MANAGED for k in set(a) | set(b) if a.get(k) != b.get(k)):
            return _no('SETTING_NOT_MANAGEABLE', 'The change touches a protected setting.')
        return None

    def begin_apply(self, owner: str, epoch: int, proposal_id: str, digest: str) -> 'Staged | Result':
        """PIN the exact validated proposal for an admitted transaction. Quick and in-memory: called at the definitive
        admission step. From here until `execute_apply` or `abort_apply` the proposal belongs to the transaction: a
        disconnect, a discard, a newer epoch or another session cannot take it away, and the returned `Staged`
        carries the very bytes that were validated at staging (never a copy of an unvalidated proposal)."""
        blocked = self._blocked()
        if blocked:
            return blocked
        with self._state:
            st = self._staged
            if st is None or st.proposal_id != proposal_id or st.owner != owner or st.epoch != epoch:
                return _no('NO_STAGED_CHANGE', 'There is no matching staged change for this session.')
            if st.digest != digest:
                return _no('CONFIRMATION_INVALID', 'The confirmation is for a different proposal.')
            if self._applying is not None:
                return _no('OPERATION_STATE_INVALID', 'Another change is being applied.')
            self._applying = st.proposal_id
            return st

    def abort_apply(self, st: Staged) -> None:
        """Release a pin that was never executed (idempotent)."""
        with self._state:
            if self._applying == st.proposal_id:
                self._applying = None

    def execute_apply(self, st: Staged, expected_revision: str) -> Result:
        """Run the pinned transaction. The pin is released and the consumed or obsolete proposal dropped on every path."""
        res = _no('CONFIG_APPLY_FAILED', 'The change was not applied.')
        try:
            with self._io:
                blocked = self._blocked()
                res = blocked or self._apply_locked(st, expected_revision)
        finally:
            with self._state:
                if self._applying == st.proposal_id:
                    self._applying = None
                if self._staged is st and (res.ok or res.reason in ('REVISION_CONFLICT', 'INVALID_CONFIGURATION',
                                                                    'SETTING_NOT_MANAGEABLE')):
                    self._staged = None   # applied, or obsolete: validated against a state that is no longer current
        return res

    def apply(self, owner: str, epoch: int, proposal_id: str, expected_revision: str, digest: str) -> Result:
        st = self.begin_apply(owner, epoch, proposal_id, digest)
        return st if isinstance(st, Result) else self.execute_apply(st, expected_revision)

    def _apply_locked(self, st: Staged, expected_revision: str) -> Result:
        try:
            current = self.fs.read(self.path)
        except Exception:
            return _no('CONFIG_APPLY_FAILED', 'The current configuration cannot be read; nothing was changed.')
        if revision_of(current) != expected_revision or st.base_revision != expected_revision:
            return _no('REVISION_CONFLICT', 'The configuration changed since the change was staged.')
        if hashlib.sha256(st.new_bytes).hexdigest()[:16] != st.digest:
            return _no('CONFIRMATION_INVALID', 'The confirmation is for a different proposal.')
        bad = self._check_target(current, st.new_bytes)
        if bad:
            return bad
        return self._swap(current, st.new_bytes)

    def rollback(self, expected_revision: str, expected_previous: str | None = None) -> Result:
        """Restore the previous configuration. `expected_previous` pins the exact rollback target that was shown
        and confirmed: the bytes read here must have that revision or nothing is written."""
        blocked = self._blocked()
        if blocked:
            return blocked
        with self._io:
            try:
                current = self.fs.read(self.path)
            except Exception:
                return _no('CONFIG_APPLY_FAILED', 'The current configuration cannot be read; nothing was changed.')
            if revision_of(current) != expected_revision:
                return _no('REVISION_CONFLICT', 'The configuration changed since it was read.')
            if not self.fs.exists(self.previous_path):
                return _no('NO_PREVIOUS_CONFIGURATION', 'There is no previous configuration.')
            try:
                prev_bytes = self.fs.read(self.previous_path)
            except Exception:
                return _no('NO_PREVIOUS_CONFIGURATION', 'The previous configuration cannot be read.')
            if expected_previous is not None and revision_of(prev_bytes) != expected_previous:
                return _no('REVISION_CONFLICT', 'The previous configuration changed since it was confirmed.')
            if prev_bytes == current:
                return _no('NO_PREVIOUS_CONFIGURATION', 'The previous configuration is identical to the current one.')
            bad = self._check_target(current, prev_bytes)
            if bad:
                return _no('NO_PREVIOUS_CONFIGURATION', bad.detail) if bad.reason == 'INVALID_CONFIGURATION' else bad
            with self._state:
                self._staged = None
            return self._swap(current, prev_bytes)

    # -- the transaction -------------------------------------------------------------------------------
    def _snapshot_files(self):
        """(live bytes or None, previous bytes or None, readable) read back from the filesystem."""
        try:
            live = self.fs.read(self.path)
            prev = self.fs.read(self.previous_path) if self.fs.exists(self.previous_path) else None
            return live, prev, True
        except Exception:
            return None, None, False

    def _swap(self, current: bytes, new: bytes) -> Result:
        """Make `new` the configuration and `current` the rollback copy. Both are written and synced as
        temporaries first; the rollback copy is replaced, then the live file. Whatever happens, the files are
        read back: success is claimed only when they are exactly as intended, and a failure is followed by a
        restore-and-verify of the original state."""
        fs, tmps = self.fs, []
        try:
            older = fs.read(self.previous_path) if fs.exists(self.previous_path) else None
        except Exception:
            return _no('CONFIG_APPLY_FAILED', 'The rollback copy cannot be read; nothing was changed.')
        try:
            tmps.append(fs.write_temp(self.path, new))
            tmps.append(fs.write_temp(self.previous_path, current))
            new_tmp, prev_tmp = tmps
            fs.replace(prev_tmp, self.previous_path)
            tmps.remove(prev_tmp)
            fs.replace(new_tmp, self.path)
            tmps.remove(new_tmp)
            live, prev, readable = self._snapshot_files()
            if readable and live == new and prev == current:
                return _ok('Applied; effective after the next restart.', revision=revision_of(new), effect=RESTART)
        except Exception:
            pass
        for t in tmps:
            fs.remove(t)
        return self._recover(current, older)

    def _recover(self, current: bytes, older: bytes | None) -> Result:
        """After a failed transaction: restore the original live file and rollback copy, then verify by reading."""
        fs, restored = self.fs, False
        live, prev, readable = self._snapshot_files()
        if not readable or live != current:
            restored = True
            self._write_replace(self.path, current)
        if not readable or prev != older:
            restored = True
            if older is None:
                try:
                    fs.remove(self.previous_path)
                except Exception:
                    pass
            else:
                self._write_replace(self.previous_path, older)
        live, prev, readable = self._snapshot_files()
        if not readable or live != current:
            detail = 'The outcome could not be established: the live configuration could not be verified.'
            with self._state:
                self._recovery = detail
            return _no('CONFIG_RECOVERY_REQUIRED', detail)
        if prev != older:
            return _no('CONFIG_APPLY_FAILED', 'The change was not applied; the live configuration is verified '
                                              'unchanged but the rollback copy could not be restored.')
        return _no('CONFIG_APPLY_FAILED', 'The change was not applied; the previous configuration was restored and '
                                          'verified.' if restored else 'The change was not applied; nothing was '
                                          'changed (verified).')

    def _write_replace(self, path: str, data: bytes) -> None:
        """Best-effort write of `data` to `path` through a temporary file; nothing is left behind on failure. The
        caller verifies the result by reading, so a failure here is never trusted or hidden."""
        tmp = None
        try:
            tmp = self.fs.write_temp(path, data)
            self.fs.replace(tmp, path)
        except Exception:
            if tmp is not None:
                self.fs.remove(tmp)

    def reconcile(self) -> Result:
        """The maintainer's explicit reconciliation after CONFIG_RECOVERY_REQUIRED: succeeds only when the live
        file reads and validates; it then states the revision it found. It does not choose or rewrite anything."""
        with self._io:
            try:
                data, doc = self._read()
                self._validate(doc)
            except Exception:
                return _no('CONFIG_RECOVERY_REQUIRED', 'The live configuration is not valid; repair it manually.')
            with self._state:
                self._recovery = None
            return _ok('Reconciled; the live configuration is valid.', revision=revision_of(data))
