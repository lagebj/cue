"""Ingest coordinator: source events -> import -> activation (ADR 0008).

Owns no cue rules and no storage rules. It watches a provider (real USB or simulated), serialises
one import at a time, and offers the result to CueApp.activate_setlist, the only activation point.
Import state is reported through ImportStatus; it never touches the cue state machine.
"""
import logging
import queue
import threading
from dataclasses import replace

from . import logs
from .app import CueApp
from .cache import CacheStore
from .importer import Candidate, Control, ImportResult, Importer
from .state import ACTIVE
from .status import ImportStatus, StorageStatus
from .usb import SourceError


_IDLE = object()   # queue marker: playback may have become idle; apply a deferred setlist


class Ingest:
    def __init__(self, app: CueApp, store: CacheStore, importer: Importer, provider, poll_interval: float = 2.0,
                 import_timeout: float = 3600.0, recovery_notes=()):
        self.app, self.store, self.importer, self.provider = app, store, importer, provider
        self.poll, self.import_timeout = poll_interval, import_timeout
        self.notes = list(recovery_notes)          # recovery / cleanup messages shown to the operator
        self.known: dict = {}
        self.handled: set = set()
        self.pending: Candidate | None = None
        self._no_auto: str | None = None           # candidate whose automatic activation failed while idle
        self.status = ImportStatus()
        self._ignored_seen: set = set()
        self._q: queue.Queue = queue.Queue()
        self._cancel: tuple | None = None          # (identity, Event) of the running import
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        importer.on_status = self._set_status
        app.subscribe(self._on_app_change)

    # -- status -----------------------------------------------------------------------
    def _set_status(self, s: ImportStatus) -> None:
        if s.pending_id is None and self.pending is not None:
            s = replace(s, pending_id=self.pending.id)
        self.status = s
        self.app.set_import_status(s)

    def refresh_storage(self) -> None:
        st = self.store.status()
        self.app.set_storage(StorageStatus(st['active'], st['previous'], st['usage'], st['max_total'], st['free'],
                                           tuple(self.notes[-6:])))

    def _on_app_change(self, snap) -> None:
        """App listener (runs under the app lock: only queue a marker). A deferred setlist is applied
        automatically as soon as playback is idle (ADR 0008)."""
        cand = self.pending
        if (cand is not None and cand.id != self._no_auto and snap.state not in ACTIVE
                and not self._stop.is_set()):
            self._q.put(_IDLE)

    def _activate_when_idle(self) -> None:
        cand = self.pending
        if cand is not None and not self.app.playback_active:
            self._activate(cand)
            self._cleanup()

    # -- lifecycle ------------------------------------------------------------------------
    def start(self) -> None:
        for fn in (self._scan_loop, self._worker_loop):
            t = threading.Thread(target=fn, name=f'cue-{fn.__name__}', daemon=True)
            t.start()
            self._threads.append(t)

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            if self._cancel:
                self._cancel[1].set()
        self._q.put(None)
        for t in self._threads:
            t.join(timeout=10)

    def _scan_loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.scan_once()
            except Exception:
                logging.getLogger('cue').exception('source scan failed')
            self._stop.wait(self.poll)

    def _worker_loop(self) -> None:
        while True:
            src = self._q.get()
            try:
                if src is None or self._stop.is_set():
                    return
                if src is _IDLE:
                    self._activate_when_idle()
                else:
                    self._import(src)
            except Exception:
                logging.getLogger('cue').exception('import crashed')
                self._set_status(ImportStatus('failed', 'internal error; see log'))
            finally:
                self._q.task_done()

    def process(self) -> None:
        """Run queued imports on the calling thread until the queue is empty (tests, no worker thread)."""
        while True:
            try:
                src = self._q.get_nowait()
            except queue.Empty:
                return
            try:
                if src is _IDLE:
                    self._activate_when_idle()
                elif src is not None:
                    self._import(src)
            finally:
                self._q.task_done()

    def drain(self) -> None:
        """Wait until queued imports finish (tests and orderly shutdown)."""
        self._q.join()

    # -- discovery events ------------------------------------------------------------------
    def rescan(self) -> None:
        """Forget what was handled so present sources are evaluated again (content identity still
        suppresses an unchanged setlist). Used by RELOAD."""
        self.handled.clear()
        self.scan_once()

    def scan_once(self) -> None:
        scan = self.provider.scan()
        for msg in scan.ignored:
            if msg not in self._ignored_seen:
                self._ignored_seen.add(msg)
                logs.event(logging.WARNING, 'source_ineligible', detail=msg)
        self._ignored_seen &= set(scan.ignored)
        present = {s.identity: s for s in scan.sources}
        for ident in sorted(set(self.known) - set(present)):
            logs.event(logging.INFO, 'source_removed', source=ident)
            self.handled.discard(ident)
        for ident in sorted(set(present) - set(self.known)):
            logs.event(logging.INFO, 'source_detected', source=present[ident].describe())
        self.known = present
        with self._lock:
            cur = self._cancel
        running = cur[0] if cur else None
        if cur and running not in present:
            cur[1].set()   # removal during import: cancel; staging is removed by the import
        if len(present) > 1:
            msg = (f'{len(present)} removable filesystems present; remove all but one. '
                   'Nothing imported and the active setlist is unchanged.')
            if self.status.detail != msg:
                logs.event(logging.WARNING, 'source_ambiguous', count=len(present))
                self._set_status(ImportStatus('ambiguous', msg))
            return
        for ident, src in present.items():
            if ident not in self.handled and running is None:
                self.handled.add(ident)
                self._set_status(ImportStatus('detected', src.describe()))
                self._q.put(src)

    # -- import -----------------------------------------------------------------------------
    def _import(self, src) -> None:
        self._no_auto = None
        if self.pending:
            logs.event(logging.INFO, 'pending_superseded', pending=self.pending.id)
            self.importer.discard(self.pending)
            self.pending = None
        cancel = threading.Event()
        ident = src.identity
        with self._lock:
            self._cancel = (ident, cancel)
        control = Control(cancel, self.import_timeout, alive=lambda: ident in self.known,
                          idle=lambda: not self.app.playback_active)
        protected = {i for i in (self.app.setlist_id,) if i}
        try:
            with self.provider.open(src) as root:
                res = self.importer.run(root, control, protected)
        except SourceError as e:
            res = ImportResult('failed', f'source not accessible: {e}')
            logs.event(logging.ERROR, 'source_access_failed', reason=str(e))
        finally:
            with self._lock:
                self._cancel = None
        self._finish(res)

    def _finish(self, res) -> None:
        if res.outcome == 'ready':
            cand = res.candidate
            if self.app.playback_active:
                self._defer(cand, 'playback is active')
            else:
                self._activate(cand)   # idle now, even if the import waited for playback to end
        elif res.outcome == 'unchanged':
            self._set_status(ImportStatus('unchanged', res.reason))
        elif res.outcome == 'empty':
            self._set_status(ImportStatus('empty', res.reason))
        else:
            self._set_status(ImportStatus(res.outcome, res.reason))
        self._cleanup()

    def _activate(self, cand: Candidate) -> bool:
        ok = self.app.activate_setlist(lambda: self.importer.activate(cand), cand.id)
        if ok:
            self.pending = None
            logs.event(logging.INFO, 'import_activated', fingerprint=cand.id, reused=cand.reuse_previous)
            self._set_status(ImportStatus('activated', f'{len(cand.discovery.cues)} cues'))
        elif self.app.playback_active:
            self._defer(cand, 'refused by app (playback active)')
        else:   # idle but refused (commit error, empty): keep the active setlist, do not retry in a loop
            self.pending, self._no_auto = cand, cand.id
            logs.event(logging.ERROR, 'activation_failed', fingerprint=cand.id)
            self._set_status(ImportStatus('failed', 'activation failed; active setlist unchanged (see log)',
                                          pending_id=cand.id))
        return ok

    def _defer(self, cand: Candidate, reason: str) -> None:
        self.pending = cand
        logs.event(logging.INFO, 'activation_deferred', fingerprint=cand.id, reason=reason)
        self._set_status(ImportStatus('pending', 'validated; will activate automatically when playback is idle',
                                      pending_id=cand.id))
        if not self.app.playback_active:   # playback ended meanwhile: do not wait for another change
            self._q.put(_IDLE)

    def activate_pending(self) -> str:
        """Manual fallback (terminal ACTIVATE): same idle-only rule as the automatic path."""
        cand = self.pending
        if cand is None:
            return 'No pending setlist.'
        if self.app.playback_active:
            return 'ACTIVATE refused: playback is active; pending setlist kept.'
        ok = self._activate(cand)
        self._cleanup()
        return 'Pending setlist activated.' if ok else 'Activation failed; see log. Active setlist unchanged.'

    def _cleanup(self) -> None:
        protected = {i for i in (self.app.setlist_id, self.pending.id if self.pending else None) if i}
        rep = self.store.cleanup(protected)
        self.notes = [n for n in self.notes if not n.startswith('cleanup')] + [w for w in rep.warnings if 'cleanup' in w]
        self.refresh_storage()
