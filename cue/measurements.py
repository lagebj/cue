"""Bounded persistent store of loudness measurements, one small file per distinct asset content (ADR 0022).

Lives under the cache root (`measurements/<sha256>.json`) so it shares the cache's ownership marker, process lock,
storage accounting (`CacheStore.usage()`) and eviction: an entry is kept only while some retained generation, or
a candidate still waiting for activation, references that content digest. The audio itself is never copied or
rewritten. Only VALID and UNMEASURABLE results are stored (properties of the content); an interrupted, failed or
timed-out attempt is never committed. An entry made by a different analysis method or tool version is stale and
is measured again; a damaged entry is treated as absent. Policy values are NOT stored here: changing a target
re-derives gains from these results without decoding anything.
"""
import json
import logging
import os
import re
import secrets
import time

from . import logs
from .loudness import PERSISTABLE, Kind, Measurement

FORMAT = 1
NAME_RE = re.compile(r'^[0-9a-f]{64}\.json$')
TMP_RE = re.compile(r'^[0-9a-f]{64}\.json\.tmp-[0-9a-f]{8}$')
MAX_ENTRY_BYTES = 4096


def signature(path: str):
    """What identifies a file's bytes as they are right now: device, inode, size, modification time, change time
    (which a writer cannot set back) and mode; None if unreadable. Equal signatures before and after an operation
    mean the file was not rewritten in between."""
    try:
        st = os.lstat(path)
    except OSError:
        return None
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_mode)


# File timestamps come from the kernel's coarse clock (a tick of up to about 10 ms): two writes inside one tick can
# leave identical modification and change times (and, rewritten in place, the same inode and size). A signature taken
# less than RACY after the last change therefore cannot prove that a LATER write did not happen. Taking it only once
# the file is older than RACY removes that blind spot: any write after that moment lands in a later tick.
#
# Cue runs offline on hardware with a doubtful battery-backed clock, so the wall clock is never trusted for HOW LONG
# to wait: one settling pass waits at most RACY, the whole call at most SETTLE_ATTEMPTS * RACY, whatever the clock or
# the file timestamps say. A timestamp in the future (or a clock that went backwards) says nothing about age: that
# baseline is reported UNTRUSTED and the caller must back it with a content hash instead of the signature alone.
RACY_NS = 50_000_000
SETTLE_ATTEMPTS = 3


def settled_signature(path: str, pause=None, now_ns=None, attempts: int = SETTLE_ATTEMPTS):
    """(signature, trusted). `trusted` is True only when the file's last change was at least RACY before the
    baseline was taken AND the signature did not move while settling. Otherwise it is False (a timestamp ahead of the
    clock, or a file still changing after `attempts` passes) and a signature alone proves nothing. Never waits more
    than RACY per pass; `pause(seconds)` and `now_ns()` are injectable. (None, False): unreadable."""
    pause = pause or time.sleep
    now_ns = now_ns or time.time_ns
    sig = signature(path)
    for _ in range(max(1, attempts)):
        if sig is None:
            return None, False
        age = now_ns() - sig[4]
        if age < 0:
            return sig, False                       # change time in the future: the clock cannot tell us the age
        if age >= RACY_NS:
            return sig, True
        pause(min(RACY_NS - age, RACY_NS) / 1e9)    # strictly at most RACY, by construction
        again = signature(path)
        if again == sig and now_ns() - sig[4] >= 0:
            # settled: the clock moved on without the file changing. (If the clock stepped back meanwhile the
            # relationship is no longer trustworthy and we say so.)
            return sig, now_ns() - sig[4] >= RACY_NS
        sig = again                                  # changed again while settling: look once more, boundedly
    return sig, False


class MeasurementStore:
    def __init__(self, directory: str, fault=None, admit=None):
        self.directory = directory
        self.fault = fault or (lambda name: None)
        self.admit = admit            # () -> None | reason: the cache's storage admission for one record write

    def path(self, digest: str) -> str:
        if not re.fullmatch(r'[0-9a-f]{64}', digest or ''):
            raise ValueError('a measurement is keyed by a SHA-256 content digest')
        return os.path.join(self.directory, digest + '.json')

    def load(self, digest: str, method: str, tool: str | None) -> Measurement | None:
        """The stored result for exactly this content, method and tool; None when absent, stale or damaged."""
        try:
            with open(self.path(digest), 'rb') as f:
                raw = f.read(MAX_ENTRY_BYTES + 1)
            if len(raw) > MAX_ENTRY_BYTES:
                raise ValueError('entry too large')
            d = json.loads(raw)
            if (d.get('format') != FORMAT or d.get('digest') != digest or d.get('method') != method
                    or d.get('tool') != tool or tool is None):
                return None                                         # stale: implementation changed
            kind = Kind(d['kind'])
            if kind not in PERSISTABLE:
                raise ValueError('not a persistable outcome')
            return Measurement(kind, digest, d.get('lufs'), d.get('true_peak_dbtp'), d.get('duration'), method, tool,
                               d.get('reason'))
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            logs.event(logging.WARNING, 'measurement_entry_unusable', digest=digest[:12], reason=type(e).__name__)
            return None

    def peek(self, digest: str) -> Measurement | None:
        """Read-only look at a stored result whatever tool made it (diagnostics only: `load` is what decides
        whether a result may be used)."""
        try:
            with open(self.path(digest), 'rb') as f:
                d = json.loads(f.read(MAX_ENTRY_BYTES))
            return Measurement(Kind(d['kind']), digest, d.get('lufs'), d.get('true_peak_dbtp'), d.get('duration'),
                               str(d.get('method')), d.get('tool'), d.get('reason'))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None

    def save(self, m: Measurement) -> bool:
        """Commit one result atomically. Anything that is not a property of the content is refused."""
        if m.kind not in PERSISTABLE or not m.tool:
            return False
        body = json.dumps({'format': FORMAT, 'digest': m.digest, 'kind': m.kind.value, 'lufs': m.lufs,
                           'true_peak_dbtp': m.true_peak_dbtp, 'duration': m.duration, 'method': m.method,
                           'tool': m.tool, 'reason': m.reason}, separators=(',', ':'), allow_nan=False).encode()
        why = self.admit() if self.admit else None
        if why:      # optional metadata never breaches the cache limits or the free-space reserve
            logs.event(logging.WARNING, 'measurement_not_stored', digest=m.digest[:12], reason=why)
            return False
        os.makedirs(self.directory, mode=0o700, exist_ok=True)
        final = self.path(m.digest)
        tmp = f'{final}.tmp-{secrets.token_hex(4)}'
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'wb') as f:
                f.write(body)
                f.flush()
                os.fsync(f.fileno())
            self.fault('before_replace')
            os.replace(tmp, final)
        except OSError as e:
            logs.event(logging.WARNING, 'measurement_not_stored', digest=m.digest[:12], reason=e.strerror or str(e))
            self._unlink(tmp)
            return False
        except BaseException:
            self._unlink(tmp)
            raise
        return True

    @staticmethod
    def _unlink(path: str) -> None:
        try:
            os.unlink(path)
        except OSError:
            pass

    def entries(self) -> list[str]:
        try:
            return sorted(os.listdir(self.directory))
        except FileNotFoundError:
            return []

    def prune(self, keep: set[str]) -> list[str]:
        """Remove every entry (and stray temporary file) whose content is not in `keep`. Returns what was removed.
        Never touches a name that is not one of its own."""
        removed = []
        for n in self.entries():
            if NAME_RE.match(n) and n[:-5] in keep:
                continue
            if NAME_RE.match(n) or TMP_RE.match(n):
                try:
                    os.unlink(os.path.join(self.directory, n))
                    removed.append(n)
                except OSError as e:
                    logs.event(logging.WARNING, 'measurement_prune_failed', name=n[:19], reason=e.strerror or str(e))
        return removed
