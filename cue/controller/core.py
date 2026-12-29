"""The controller protocol boundary (ADR 0023): validation, ordering and admission in front of `CueApp`.

`ControllerCore` is NOT an operational authority. Cue state, the mode and control epoch and every cue effect
belong to the one `CueApp`; configuration belongs to `ConfigService`; capabilities belong to a provider (a fake
in this milestone). The core validates untrusted requests, orders them per session, applies the single
admission function of `operations.py` under the application's arbitration lock, and delegates the effect.
The physical GO and STOP path never calls into this module: it needs no session, snapshot or response.

Request lifecycle (each step is distinct; none implies the next):
  received -> structurally validated -> RESERVED (identity and sequence recorded; grants nothing)
  -> ADMITTED (one decision under the arbitration lock: the session is still live and is the one that reserved
  the request, no later request of the session was admitted first, epoch, mode, state, revisions, permission and
  confirmation all hold now) -> executing -> completed | failed.
A reserved request that is not admitted never executes. An admitted operation keeps its own lifecycle: a
disconnect neither cancels, completes nor rolls it back. Idle-only work (configuration, provisioning, publication)
is registered with `CueApp` as a transaction while it executes, so the mode cannot change underneath it.

Lock discipline: the application lock is held only for quick in-memory admission and commit
(`CueApp.atomically`). Configuration I/O, provider preparation, quiescence, consequence text, snapshot delivery
and response handling all happen outside it, so a slow capability or disk can never delay physical GO or STOP.
"""
import hashlib
import hmac
import json
import re
import logging
import secrets
import threading
from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

from cue import logs
from cue.state import State

from . import codes
from .config_service import ConfigService, Result
from .diagnostics import safe_text
from .messages import PROTOCOL, VERSION, Rejected, Request, Response, freeze, parse_request, thaw
from .operations import (OPERATIONS, ROWS, Context, Invalid, admit, missing_revision, validate_expect,
                         validate_payload)
from .sessions import Refusal, Session, SessionTable

MAX_STAGES = 64      # bounded: one entry per live session at most

EMPTY = MappingProxyType({})
HEARTBEAT_SECONDS = 0.25   # snapshot publication interval a transport adapter should drive (as the v1 status, ADR 0015)


@dataclass(frozen=True)
class Handled:
    """What a capability provider reports for an admitted operation. `in_progress` means asynchronous work was
    queued and has NOT completed."""
    outcome: str = 'accepted'      # accepted | in_progress | rejected
    reason: str | None = None
    detail: str = ''
    result: Mapping | None = None


def _clean_view(v):
    """Strings that can originate outside the appliance (filenames, reasons) pass the diagnostic filter."""
    if isinstance(v, dict):
        return {k: _clean_view(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_clean_view(x) for x in v]
    return safe_text(v, 120) if isinstance(v, str) else v


class CapabilityProvider:
    """The capability port. This base class is the deployed truth for this milestone: nothing is provided, so
    every capability-backed operation that is admitted by mode and state reports `unavailable`.

    Execution boundary (a later real capability must keep it). The core calls a provider in three ways:
      * QUICK, in-memory, bounded and non-blocking, under the appliance arbitration lock:
        `available`, `domain_revision`, `activity`, `foreground_active`, `is_quiescent`, and `handle` (the COMMIT
        of an operation);
      * SLOW, outside every appliance lock, free to block: `prepare` (the work an operation needs, with no
        visible effect on provider state), `consequences` and `quiesce` (cancel and join creative work);
      * never concurrently with the commit of the same result: the core revalidates epoch, mode and domain
        revision before it commits a prepared result, and a stale result is dropped, never applied."""

    def available(self, row: str) -> bool:
        return False

    def domain_revision(self) -> int | None:
        return None

    def prepare(self, operation: str, payload: Mapping):
        return None

    def prepare_confirmed(self, operation: str, payload: Mapping, context):
        """SLOW, outside every lock. `context` is the SERVER-OWNED confirmation context (what `confirmation_context` returned
        for this exact request, already bound into the confirmation the operator gave and consumed): the instance that was
        authorised. A provider must validate it against fresh observation and never replace it by a new selection. It is never
        part of the payload, so a controller cannot supply or override it. Default: `prepare`."""
        return self.prepare(operation, payload)

    def handle(self, operation: str, payload: Mapping, prepared=None) -> Handled:
        return Handled('rejected', 'CAPABILITY_UNAVAILABLE')

    def consequences(self, operation: str, payload: Mapping) -> str:
        return 'The change is applied as soon as it is confirmed.'

    def confirmation_stages(self, operation: str, payload: Mapping) -> int:
        """QUICK and in-memory (under the lock): how many distinct confirmations this exact request needs. The core,
        not the caller, owns the sequence: a second stage is reached only after the first was confirmed and consumed
        for the same session, epoch, operation, payload and domain revision."""
        return 1

    def observe(self, operation: str, payload: Mapping):
        """SLOW and outside every lock. The provider bounds its own blocking (the core starts no thread): one that does not answer
        in time reports it through `preflight`, it never stalls the appliance: what `preflight` and `confirmation_context` need to know about the outside world (a
        scan of removable media, for example). Never changes anything. The result is passed to both, which stay quick."""
        return None

    def confirmation_context(self, operation: str, payload: Mapping, observed=None):
        """QUICK and in-memory: extra facts the confirmation of this exact request must be bound to besides session, epoch,
        operation, payload and domain revision (for example the identity and layout of a device to be erased). None: none.
        If it changes between the stages the confirmation is void."""
        return None

    def preflight(self, operation: str, payload: Mapping, observed=None):
        """QUICK: a reason (a stable code) when this exact request can already be seen to be refused for a reason that has
        nothing to do with confirmation. It is consulted BEFORE any confirmation is offered, so a destructive operation on
        something that may never be touched (for example the boot device) is never even offered for confirmation."""
        return None

    def second_stage_reason(self, operation: str) -> str:
        """The stable reason that announces the second, distinct confirmation stage of this operation."""
        return 'BACKUP_ACKNOWLEDGEMENT_REQUIRED'

    def activity(self) -> Mapping | None:
        return None

    def quiesce(self) -> bool:
        return True   # nothing creative exists, so there is nothing to cancel and join

    def foreground_active(self) -> bool:
        return False  # quick: is a capture, audition or foreground generation active? (jobs are NOT foreground)

    def is_quiescent(self) -> bool:
        return True   # quick re-check, under the lock, that nothing creative started since `quiesce`


def _id_text(v) -> str:
    return safe_text(str(v), 64)


def _activity_view(a) -> dict:
    """Normalise what a provider reports about its work into the bounded logical shape of the snapshot: at most
    one foreground operation (kind and identity), and bounded lists of background, pending and cancelling job
    identities. Provider-supplied content is never relayed unbounded or unvetted."""
    if a is None or not a.get('supported', True):
        return {'supported': False}
    fg = a.get('foreground')
    return {'supported': True,
            'foreground': {'kind': _id_text(fg.get('kind', '')), 'id': _id_text(fg.get('id', ''))} if fg else None,
            'background': [_id_text(j) for j in list(a.get('background') or ())[:16]],
            'pending': [_id_text(j) for j in list(a.get('pending') or ())[:16]],
            'cancelling': [_id_text(j) for j in sorted(a.get('cancelling') or ())[:16]]}


class ControllerCore:
    def __init__(self, app, *, authorizer, provider: CapabilityProvider | None = None,
                 config: ConfigService | None = None, rng=None, secret: bytes | None = None,
                 instance: str | None = None, termination_unconfirmed=None):
        self.app = app
        self.provider = provider or CapabilityProvider()
        self.config = config
        self.instance = instance or 'i-' + secrets.token_hex(6)
        self._authorizer = authorizer
        self._secret = secret or secrets.token_bytes(16)
        self._unconfirmed = termination_unconfirmed
        self._sessions = SessionTable(rng)
        # last-admitted-wins fencing of conflicting operations (see `_commit_provider`); keyed by the static
        # resource classes of operations.RESOURCES, so both maps are bounded by construction
        self._resource_seq: dict[str, int] = {}
        self._stage: dict[str, tuple] = {}     # session id -> the request whose FIRST confirmation was consumed
        self._resource_done: dict[str, int] = {}
        self._rev = 1                 # state revision; only written under the application lock
        self._sinks: dict[str, object] = {}
        self._sink_lock = threading.Lock()
        self.sink_errors = 0
        app.subscribe(self._on_change)
        app.set_foreground_probe(self._foreground_active)

    # -- authoritative revision ------------------------------------------------------------------------
    def _on_change(self, snapshot) -> None:
        self._rev += 1   # runs under the application lock; quick and in-memory

    @property
    def state_revision(self) -> int:
        return self._rev

    @property
    def sessions(self) -> SessionTable:
        return self._sessions

    # -- connection lifecycle (no operation is ever executed by connecting) ---------------------------
    def connect(self, label, sink=None) -> dict:
        from .messages import valid_id
        grants = None
        try:
            grants = self._authorizer(label) if valid_id(label) else None
        except Exception:
            grants = None
        if grants is None:
            return self._refusal('UNAUTHORIZED')
        s = self._sessions.open(label, grants)
        if s is None:
            return self._refusal('SESSION_LIMIT_EXCEEDED')
        if sink is not None:
            with self._sink_lock:
                self._sinks[s.id] = sink
        logs.event(logging.INFO, 'controller_connected', controller=label, session=s.id)
        return {'protocol': PROTOCOL, 'version': VERSION, 'type': 'welcome', 'session': s.id,
                'instance': self.instance, 'snapshot': self.snapshot(s.id)}

    def disconnect(self, session: str) -> bool:
        """The session is invalid from this point: a request of it that was only reserved is refused at its
        admission point, its staged configuration is dropped and never applied. An operation it already had
        admitted keeps its own lifecycle (no completion, cancellation or rollback is invented)."""
        with self._sink_lock:
            self._sinks.pop(session, None)
        closed = self._sessions.close(session)
        if closed:
            if self.config is not None:
                self.config.session_closed(session)
            logs.event(logging.INFO, 'controller_disconnected', session=session)
        return closed

    @staticmethod
    def _refusal(reason) -> dict:
        return {'protocol': PROTOCOL, 'version': VERSION, 'type': 'refused', 'reason': reason,
                'detail': codes.meaning(reason)}

    # -- authoritative views (call under the arbitration lock unless noted) ---------------------------
    def resource_state_size(self) -> int:
        return len(self._resource_seq) + len(self._resource_done)

    def _foreground_active(self) -> bool:
        try:
            return bool(self.provider.foreground_active())
        except Exception:
            return True     # unknown counts as active, exactly as for the audio state (ADR 0016)

    def _safely_idle(self) -> bool:
        snap = self.app.snapshot()
        if self.app.playback_active or snap.state == State.ERROR or self.app.transactions_active \
                or self._foreground_active():
            return False   # a visible ERROR is not confirmed silence; a foreground operation or transaction is not idle
        return not (self._unconfirmed and self._unconfirmed())

    def _available(self, row: str) -> bool:
        r = ROWS[row]
        if r.key == 'config':
            return self.config is not None
        return self.provider.available(row) if r.capability else True

    def _context(self, grants) -> Context:
        return Context(self.app.mode.value, self.app.playback_active, self._safely_idle(), self._available,
                       frozenset(grants))

    @staticmethod
    def _operations(ctx: Context, has_config: bool) -> dict:
        admitted, refused = [], {}
        for op in OPERATIONS.values():
            code = admit(op, ctx)
            if code is None and op.id == 'inspect.config' and not has_config:
                code = 'CAPABILITY_UNAVAILABLE'
            (admitted.append(op.id) if code is None else refused.setdefault(code, []).append(op.id))
        return {'admitted': admitted, 'refused': refused}

    def _summary(self) -> dict:
        s = self.app.snapshot()
        return {'state': s.state.value, 'position': s.position, 'total': s.total}

    def snapshot(self, session: str) -> dict | None:
        """The authoritative snapshot for one session, or None if the session is invalid. Every call advances
        the per-session snapshot sequence, so a periodic call is also the heartbeat. Mode, epoch, cue state,
        revisions, operation availability, activity and the staged proposal are read in ONE atomic section, so
        they describe one instant; only the file-derived configuration revision is read just before, outside it."""
        sess = self._sessions.get(session)
        seq = self._sessions.next_snapshot_seq(session)
        if sess is None or seq is None:
            return None
        cfg_rev = self.config.revision() if self.config is not None else None   # file I/O stays outside the lock

        def build():
            snap = self.app.snapshot()
            ctx = self._context(sess.grants)
            domain = self.provider.domain_revision()
            epoch = self.app.control_epoch
            staged = self.config.staged_status(epoch, session) if self.config is not None else None
            return {'snap': snap, 'mode': self.app.mode.value, 'epoch': epoch, 'rev': self._rev, 'ctx': ctx,
                    'ops': self._operations(ctx, self.config is not None), 'activity': self.provider.activity(),
                    'domain': domain, 'staged': staged,
                    'caps': {k: self._available(k) for k, r in ROWS.items() if r.capability}}
        v = self.app.atomically(build)
        snap = v['snap']
        cfg = ({'supported': True, 'revision': cfg_rev, 'staged': v['staged'],
                'recovery_required': self.config.recovery_required} if self.config is not None
               else {'supported': False, 'revision': None, 'staged': None, 'recovery_required': False})
        return {
            'protocol': PROTOCOL, 'version': VERSION, 'type': 'snapshot', 'instance': self.instance,
            'session': session, 'seq': seq, 'mode': v['mode'], 'epoch': v['epoch'], 'state_revision': v['rev'],
            'config_revision': cfg_rev,
            'domain': {'supported': v['domain'] is not None, 'revision': v['domain']},
            'appliance': {'state': snap.state.value, 'position': snap.position, 'total': snap.total,
                          'filename': snap.filename, 'next_filename': snap.next_filename,
                          'error': safe_text(snap.error, 120) if snap.error else None},
            'safely_idle': v['ctx'].safely_idle,
            'activity': _activity_view(v['activity']),
            'capabilities': v['caps'],
            'operations': v['ops'],
            'config': cfg,
        }

    def pump(self, session: str | None = None) -> int:
        """Offer a fresh snapshot to attached sinks; the heartbeat. With `session`, only that session's sink, so
        a transport can drive every consumer from its own thread. Without it the sinks are served ONE AFTER
        ANOTHER on the calling thread: a sink that blocks stalls this call (never the appliance, which no
        sink call ever holds a lock for) and the sinks behind it. A sink that keeps only the latest snapshot
        (conflation) can never build a backlog. Failures are counted and swallowed."""
        with self._sink_lock:
            sinks = [(session, self._sinks[session])] if session in self._sinks else \
                ([] if session is not None else list(self._sinks.items()))
        n = 0
        for sid, sink in sinks:
            msg = self.snapshot(sid)
            if msg is None:
                continue
            try:
                sink.offer(msg)
                n += 1
            except Exception:
                self.sink_errors += 1
        return n

    # -- requests --------------------------------------------------------------------------------------
    def submit(self, message) -> Response:
        """Validate, order, admit and execute one request. Never raises; a request that is not admitted changes
        nothing."""
        try:
            return self._submit(message)
        except Exception as ex:   # a defect here must still never leak an exception or an effect to the caller
            logs.event(logging.ERROR, 'controller_internal_error', error=type(ex).__name__)
            return Response('rejected', 'INTERNAL_ERROR', codes.meaning('INTERNAL_ERROR'))

    def _submit(self, message) -> Response:
        req = parse_request(message)
        if isinstance(req, Rejected):
            live = self._sessions.get(req.session) if req.session else None
            return self._answer(req.reason, req.detail, session=req.session, request=req.request, seq=req.seq,
                                with_state=live is not None)
        got = self._sessions.reserve(req.session, req.request, req.seq)
        if isinstance(got, Refusal):
            logs.event(logging.INFO, 'controller_request_refused', reason=got.reason)
            # protocol-level refusals of replays and floods answer without touching the application lock
            return self._answer(got.reason, codes.meaning(got.reason), req=req, duplicate_of=got.duplicate_of,
                                with_state=False)
        sess: Session = got      # RESERVED: identity and position recorded; nothing is authorised yet
        resp = Response('rejected', 'INTERNAL_ERROR', codes.meaning('INTERNAL_ERROR'))
        try:
            resp = self._execute(req, sess)
        except Exception as ex:
            logs.event(logging.ERROR, 'controller_internal_error', error=type(ex).__name__)
            resp = self._answer('INTERNAL_ERROR', codes.meaning('INTERNAL_ERROR'), req=req)
        finally:
            self._sessions.complete(sess.id, req.request, resp.outcome, resp.reason)
        if resp.outcome != 'accepted':
            logs.event(logging.INFO, 'controller_request_not_accepted', operation=req.operation
                       if req.operation in OPERATIONS else 'unknown', outcome=resp.outcome, reason=resp.reason)
        return resp

    def _answer(self, reason, detail, *, req: Request | None = None, session=None, request=None, seq=None,
                outcome='rejected', result=None, with_state=True, duplicate_of=None, config_revision=None) -> Response:
        if req is not None:
            session, request, seq = req.session, req.request, req.seq
        op = req.operation if req is not None and req.operation in OPERATIONS else None
        mode = epoch = rev = domain = None
        state = EMPTY
        if with_state:
            def view():
                return self.app.mode, self.app.control_epoch, self._rev, self._summary(), \
                    self.provider.domain_revision()
            m, epoch, rev, st, domain = self.app.atomically(view)
            mode, state = m.value, freeze(st)
        return Response(outcome, reason, safe_text(detail), session, request, seq, op, mode, epoch, rev,
                        config_revision, domain, state, freeze(result) if result else EMPTY, duplicate_of)

    # -- confirmation: single use, one outstanding per session ---------------------------------------
    def _mac(self, session: str, epoch: int, op_id: str, payload: Mapping, bound, nonce: int) -> str:
        blob = json.dumps([session, epoch, op_id, thaw(payload), bound, nonce], sort_keys=True,
                          separators=(',', ':'))
        return hmac.new(self._secret, blob.encode('utf-8'), hashlib.sha256).hexdigest()[:32]

    def _confirm(self, req: Request, op, sess: Session, bound, result=None) -> Response | None:
        """None when the request carries the valid, unspent confirmation for exactly this session, epoch,
        operation, payload and `bound` (the authoritative revisions or proposal the decision rests on); the
        confirmation is spent here, even if a later check refuses the request. Otherwise the answer to give. Call
        under the arbitration lock."""
        if req.confirmation is None:
            nonce = self._sessions.issue_confirmation(sess)
            token = f'{nonce:08x}' + self._mac(sess.id, req.epoch, op.id, req.payload, bound, nonce)
            return self._answer('CONFIRMATION_REQUIRED', 'Confirm after reviewing the consequences.', req=req,
                                result={**(result or {}), 'confirmation_token': token})
        nonce = int(req.confirmation[:8], 16) if re.fullmatch(r'[0-9a-f]{8}[0-9a-f]*', req.confirmation) else -1
        good = self._mac(sess.id, req.epoch, op.id, req.payload, bound, nonce)
        if nonce < 0 or not hmac.compare_digest(req.confirmation[8:], good) \
                or not self._sessions.consume_confirmation(sess, nonce):
            return self._answer('CONFIRMATION_INVALID', codes.meaning('CONFIRMATION_INVALID'), req=req)
        return None

    # -- the one admission point ---------------------------------------------------------------------
    def _execute(self, req: Request, sess: Session) -> Response:
        op = OPERATIONS.get(req.operation)
        if op is None:
            return self._answer('UNKNOWN_OPERATION', codes.meaning('UNKNOWN_OPERATION'), req=req)
        if not op.exposed:
            return self._answer('OPERATION_NOT_EXPOSED', op.note or codes.meaning('OPERATION_NOT_EXPOSED'), req=req)
        if op.permission not in sess.grants:
            return self._answer('UNAUTHORIZED', codes.meaning('UNAUTHORIZED'), req=req)
        try:
            validate_payload(op, req.payload)
        except Invalid as e:
            return self._answer('INVALID_PAYLOAD', str(e), req=req)
        code = validate_expect(op, req.expect)
        if code:
            return self._answer(code, codes.meaning(code), req=req)
        if op.row == 'config' or op.id == 'inspect.config':
            return self._config_operation(req, op, sess)
        if op.id == 'mode.request':
            return self._mode_operation(req, op, sess)
        if op.row in ('nav', 'inspect_core'):
            return self.app.atomically(lambda: self._local_operation(req, op, sess))
        return self._provider_operation(req, op, sess)

    def _admit(self, req: Request, op, sess: Session) -> Response | None:
        """ADMISSION, under the arbitration lock: ownership and ordering of the request, control epoch, then the
        single admission function (mode, playback, idleness, capability). None: admitted."""
        refused = self._sessions.admit(sess, req.seq)
        if refused:
            return self._answer(refused.reason, codes.meaning(refused.reason), req=req)
        if req.epoch != self.app.control_epoch:
            return self._answer('STALE_EPOCH', codes.meaning('STALE_EPOCH'), req=req)
        code = admit(op, self._context(sess.grants))
        if code is None and op.id == 'inspect.config' and self.config is None:
            code = 'CAPABILITY_UNAVAILABLE'
        return self._refuse(code, req) if code else None

    def _refuse(self, code, req):
        if code == 'CAPABILITY_UNAVAILABLE':
            return self._answer(code, 'Admitted, but this capability does not exist on this appliance yet; '
                                      'nothing was executed.', req=req, outcome='unavailable')
        return self._answer(code, codes.meaning(code), req=req)

    # -- operations that complete entirely under the lock (quick, in-memory) -------------------------
    def _local_operation(self, req: Request, op, sess: Session) -> Response:
        refused = self._admit(req, op, sess)
        if refused:
            return refused
        if op.id in ('cue.next', 'cue.previous', 'cue.reset'):
            want = req.expect.get('state')
            if want is not None and want != self._rev:
                return self._answer('REVISION_CONFLICT', 'The cue state changed since it was read.', req=req)
            out = self.app.execute(op.id.split('.')[1], epoch=req.epoch)
            if out.accepted:
                return self._answer(None, out.message, req=req, outcome='accepted')
            reason = out.message if out.message in codes.REASONS else 'OPERATION_STATE_INVALID'
            return self._answer(reason, codes.meaning(reason), req=req)
        if op.id == 'inspect.status':
            return self._answer(None, 'Authoritative state.', req=req, outcome='accepted')
        if op.id == 'inspect.normalization':     # ADR 0022: read-only; in-memory view, bounded and sanitised
            return self._answer(None, 'Level policy and the gains pinned to the active setlist.', req=req,
                                outcome='accepted', result=_clean_view(self.app.normalization_view(64)))
        return self._answer(None, 'Operation availability.', req=req, outcome='accepted',
                            result=self._operations(self._context(sess.grants), self.config is not None))

    # -- mode requests: admission, then quiescence OUTSIDE the lock, then a revalidated transition -------
    def _mode_operation(self, req: Request, op, sess: Session) -> Response:
        target = req.payload['target']

        def admit_phase():
            refused = self._admit(req, op, sess)
            if refused:
                return refused, False
            if self._foreground_active():     # a mode change is never an implicit STOP; refuse before any side effect
                return self._answer('AUDIO_ACTIVE', codes.meaning('AUDIO_ACTIVE'), req=req), False
            confirm = self._confirm(req, op, sess, [self.app.control_epoch, target])
            if confirm is not None:
                return confirm, False
            return None, target == 'performance' and self.app.mode.value == 'creative'
        refused, must_quiesce = self.app.atomically(admit_phase)
        if refused is not None:
            return refused
        quiesced = True
        if must_quiesce:     # slow: cancel and join creative work, outside the lock; revalidated below
            try:
                quiesced = bool(self.provider.quiesce())
            except Exception:
                quiesced = False

        def transition():
            if req.epoch != self.app.control_epoch:
                return self._answer('STALE_EPOCH', codes.meaning('STALE_EPOCH'), req=req)
            out = self.app.request_mode(target, quiesce_creative=lambda: quiesced and self.provider.is_quiescent())
            if out.accepted:
                self._rev += 1
                if self.config is not None:
                    self.config.epoch_changed(self.app.control_epoch)
                return self._answer(None, 'The mode changed; read fresh state.', req=req, outcome='accepted')
            reason = out.message if out.message in codes.REASONS else 'INTERNAL_ERROR'
            return self._answer(reason, codes.meaning(reason), req=req)
        return self.app.atomically(transition)

    # -- capability operations: admit, prepare outside the lock, commit a revalidated result -----------
    def _provider_operation(self, req: Request, op, sess: Session) -> Response:
        def admit_phase():
            refused = self._admit(req, op, sess)
            if refused:
                return refused, None, None
            missing = missing_revision(op, req.expect)
            if missing:
                return self._answer(missing, codes.meaning(missing), req=req), None, None
            domain = self.provider.domain_revision()
            want = req.expect.get('domain')
            if want is not None and want != domain:
                return self._answer('REVISION_CONFLICT', 'The data changed since it was read.', req=req), None, None
            authorised = None
            if op.confirm:
                pre = self.provider.preflight(op.id, thaw(req.payload), observed)
                if pre is not None:
                    return self._answer(pre, codes.meaning(pre), req=req), None, None
                stages = self.provider.confirmation_stages(op.id, thaw(req.payload))
                extra = self.provider.confirmation_context(op.id, thaw(req.payload), observed)
                authorised = extra
                key = (req.epoch, op.id, domain, json.dumps(thaw(req.payload), sort_keys=True),
                       json.dumps(extra, sort_keys=True, default=str))
                held = self._stage.get(sess.id)
                if held is not None and held != key:
                    del self._stage[sess.id]          # another selection or revision: the first stage is void
                    held = None
                stage = 1 if (stages > 1 and held == key) else 0
                bound = domain if stages <= 1 else [domain, stage]
                if extra is not None:
                    bound = [bound, extra]
                confirm = self._confirm(req, op, sess, bound,
                                        result={'_consequences': True, 'stage': stage + 1, 'stages': stages})
                if confirm is not None:
                    return confirm, 'consequences', None
                if stages > 1 and stage == 0:         # the first confirmation is spent; nothing is executed
                    self._stage.pop(sess.id, None)
                    self._stage[sess.id] = key
                    while len(self._stage) > MAX_STAGES:
                        del self._stage[next(iter(self._stage))]
                    reason = self.provider.second_stage_reason(op.id)
                    return self._answer(reason, codes.meaning(reason), req=req), None, None
                self._stage.pop(sess.id, None)        # single use: the second stage is spent as it is consumed
            ticket = None
            if op.spec.idle:
                ticket = self.app.begin_transaction()
                if ticket is None:
                    return self._answer('NOT_IDLE', codes.meaning('NOT_IDLE'), req=req), None, None
            claim = None
            if op.resource:      # the order of admission decides which of two conflicting operations wins
                n = self._resource_seq[op.resource] = self._resource_seq.get(op.resource, 0) + 1
                claim = (op.resource, n)
            return None, None, (ticket, self.app.mode, claim, authorised)
        observed = None
        if op.confirm:       # F06: blocking observation of the outside world happens BEFORE and OUTSIDE the arbitration lock
            try:
                observed = self.provider.observe(op.id, thaw(req.payload))
            except Exception:
                observed = None
        refused, extra, admitted = self.app.atomically(admit_phase)
        if refused is not None:
            if extra == 'consequences' and refused.reason == 'CONFIRMATION_REQUIRED':
                return self._with_consequences(refused, op, req)
            return refused
        ticket, mode, claim, authorised = admitted
        try:
            prepared = self.provider.prepare_confirmed(op.id, thaw(req.payload), authorised)   # slow; outside every lock
            return self.app.atomically(lambda: self._commit_provider(req, op, mode, claim, prepared))
        finally:
            if ticket is not None:
                self.app.end_transaction(ticket)

    def _with_consequences(self, resp: Response, op, req: Request) -> Response:
        try:
            text = safe_text(self.provider.consequences(op.id, thaw(req.payload)))
        except Exception:
            text = 'The consequences could not be determined.'
        result = {k: v for k, v in resp.result.items() if k != '_consequences'}
        result['consequences'] = text
        return Response(resp.outcome, resp.reason, resp.detail, resp.session, resp.request, resp.seq, resp.operation,
                        resp.mode, resp.epoch, resp.state_revision, resp.config_revision, resp.domain_revision,
                        resp.state, freeze(result), resp.duplicate_of)

    def _commit_provider(self, req: Request, op, mode, claim, prepared) -> Response:
        """The result of slow preparation is committed only if the conditions it was admitted under still hold;
        a stale result is dropped, never applied to a newer mode, epoch or revision. Three independent fences:
        the control epoch and mode; the domain revision the REQUEST named (an operation that named none is not
        invalidated by unrelated changes); and, for state that does not advance the domain revision, the order of
        admission on that resource: a result whose operation was admitted before one that already committed on the
        same resource is superseded and reports it explicitly."""
        if req.epoch != self.app.control_epoch or self.app.mode is not mode:
            return self._answer('STALE_EPOCH', codes.meaning('STALE_EPOCH'), req=req)
        want = req.expect.get('domain')
        if want is not None and self.provider.domain_revision() != want:
            return self._answer('REVISION_CONFLICT', 'The data changed while the operation was prepared.', req=req)
        if claim is not None and claim[1] < self._resource_done.get(claim[0], 0):
            return self._answer('OPERATION_SUPERSEDED', codes.meaning('OPERATION_SUPERSEDED'), req=req)
        h = self.provider.handle(op.id, thaw(req.payload), prepared)
        if h.outcome not in ('accepted', 'in_progress', 'rejected') or (h.reason and h.reason not in codes.REASONS):
            return self._answer('INTERNAL_ERROR', codes.meaning('INTERNAL_ERROR'), req=req)
        if h.outcome == 'rejected':
            reason = h.reason or 'OPERATION_STATE_INVALID'
            # a provider may attach the bounded structured facts of its own refusal (e.g. why a backup cannot be represented); never required
            return self._answer(reason, h.detail or codes.meaning(reason), req=req, result=h.result)
        if claim is not None:
            self._resource_done[claim[0]] = max(self._resource_done.get(claim[0], 0), claim[1])
        return self._answer(None, h.detail or ('Admitted; work continues and has not completed.'
                                               if h.outcome == 'in_progress' else 'Done.'),
                            req=req, outcome=h.outcome, result=h.result)

    # -- configuration operations: admitted transactions, file I/O outside the lock -------------------
    def _config_operation(self, req: Request, op, sess: Session) -> Response:
        cfg = self.config
        pre = {}
        if cfg is not None:            # reads for the confirmation and the pins; file I/O, outside the lock
            if op.id in ('config.apply', 'config.rollback'):
                pre['current'] = cfg.revision()
            if op.id == 'config.apply':
                pre['staged'] = cfg.staged_digest(req.payload['proposal_id'], req.epoch, sess.id)
            if op.id == 'config.rollback':
                pre['previous'] = cfg.previous_revision()

        def admit_phase():
            refused = self._admit(req, op, sess)
            if refused:
                return refused, None, None
            if op.id == 'inspect.config':
                return None, None, None
            if op.id == 'config.discard':
                return None, None, cfg.discard(sess.id, req.epoch)     # in-memory only; the answer reads the file later
            missing = missing_revision(op, req.expect)
            if missing:
                return self._answer(missing, codes.meaning(missing), req=req), None, None
            want = req.expect.get('config')
            if op.id in ('config.apply', 'config.rollback'):
                if op.id == 'config.apply' and pre['staged'] is None:
                    return self._answer('NO_STAGED_CHANGE', codes.meaning('NO_STAGED_CHANGE'), req=req,
                                        config_revision=pre['current']), None, None
                if op.id == 'config.rollback' and pre['previous'] is None:
                    return self._answer('NO_PREVIOUS_CONFIGURATION', codes.meaning('NO_PREVIOUS_CONFIGURATION'),
                                        req=req, config_revision=pre['current']), None, None
                if want != pre['current']:
                    return self._answer('REVISION_CONFLICT', 'The configuration changed since it was read.', req=req,
                                        config_revision=pre['current']), None, None
                base, digest = pre['staged'] if op.id == 'config.apply' else (pre['previous'], None)
                confirm = self._confirm(req, op, sess, [pre['current'], base, digest])
                if confirm is not None:
                    return confirm, None, None
            ticket = self.app.begin_transaction()
            if ticket is None:
                return self._answer('NOT_IDLE', codes.meaning('NOT_IDLE'), req=req), None, None
            if op.id == 'config.apply':
                # ownership of the exact validated proposal passes to the transaction at this definitive step
                try:
                    st = cfg.begin_apply(sess.id, req.epoch, req.payload['proposal_id'], pre['staged'][1])
                except BaseException:
                    self.app.end_transaction(ticket)       # an exception here may strand neither reservation nor pin
                    raise
                if isinstance(st, Result):
                    self.app.end_transaction(ticket)
                    # a refusal is only DECIDED here; its answer needs the file revision, so it is built after the
                    # lock is released (in-memory work only under the arbitration lock)
                    return None, None, st
                pre['pinned'] = st
            return None, ticket, None
        refused, ticket, discarded = self.app.atomically(admit_phase)
        if refused is not None:
            return refused
        if discarded is not None:
            return self._config_answer(req, discarded)
        try:
            if op.id == 'inspect.config':
                return self._config_answer(req, cfg.inspect())
            want = req.expect.get('config')
            if op.id == 'config.stage':
                res = cfg.stage(sess.id, req.epoch, want, req.payload['changes'])
                if res.ok and self._sessions.get(sess.id) is not sess:
                    cfg.session_closed(sess.id)      # the session ended while it was staging: keep nothing for it
                return self._config_answer(req, res)
            base, digest = pre['staged'] if op.id == 'config.apply' else (pre['previous'], None)
            if op.id == 'config.apply':
                return self._config_answer(req, cfg.execute_apply(pre['pinned'], want))
            return self._config_answer(req, cfg.rollback(want, base))
        finally:
            try:
                if pre.get('pinned') is not None:
                    cfg.abort_apply(pre['pinned'])      # idempotent: released on every path
                if self._sessions.get(sess.id) is not sess:
                    # the owner left while its admitted transaction ran: a proposal that survived a terminal failure
                    # would be inaccessible under a closed session, so it is dropped (never moved, never retried)
                    cfg.session_closed(sess.id)
            finally:
                if ticket is not None:
                    self.app.end_transaction(ticket)

    def _config_answer(self, req, r) -> Response:
        rev = self.config.revision()
        if r.ok:
            return self._answer(None, r.detail or 'Done.', req=req, outcome='accepted', result=r.data,
                                config_revision=rev)
        return self._answer(r.reason, r.detail or codes.meaning(r.reason), req=req, config_revision=rev)
