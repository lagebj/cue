"""The controller protocol boundary (ADR 0023): validation, ordering and admission in front of `CueApp`.

`ControllerCore` is NOT an operational authority. Cue state, the mode and control epoch and every cue effect
belong to the one `CueApp`; configuration belongs to `ConfigService`; capabilities belong to a provider (a fake
in this milestone). The core validates untrusted requests, orders them per session, applies the single
admission function of `operations.py` under the application's arbitration lock, and delegates the effect.
The physical GO and STOP path never calls into this module: it needs no session, snapshot or response.

Lock discipline: the application lock is held only for quick in-memory admission and the delegated effect
(`CueApp.atomically`); configuration I/O, snapshot delivery and response handling happen outside it.
"""
import hashlib
import hmac
import json
import logging
import secrets
import threading
from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

from cue import logs
from cue.state import State

from . import codes
from .config_service import ConfigService
from .diagnostics import safe_text
from .messages import PROTOCOL, VERSION, Rejected, Request, Response, freeze, parse_request, thaw
from .operations import OPERATIONS, ROWS, Context, Invalid, admit, validate_expect, validate_payload
from .sessions import Refusal, Session, SessionTable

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


class CapabilityProvider:
    """The capability port. This base class is the deployed truth for this milestone: nothing is provided, so
    every capability-backed operation that is admitted by mode and state reports `unavailable`."""

    def available(self, row: str) -> bool:
        return False

    def domain_revision(self) -> int | None:
        return None

    def handle(self, operation: str, payload: Mapping) -> Handled:
        return Handled('rejected', 'CAPABILITY_UNAVAILABLE')

    def consequences(self, operation: str, payload: Mapping) -> str:
        return 'The change is applied as soon as it is confirmed.'

    def activity(self) -> Mapping | None:
        return None

    def quiesce(self) -> bool:
        return True   # nothing creative exists, so there is nothing to cancel and join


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
        self._rev = 1                 # state revision; only written under the application lock
        self._sinks: dict[str, object] = {}
        self._sink_lock = threading.Lock()
        self.sink_errors = 0
        app.subscribe(self._on_change)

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
        """The session is invalid from this point. Its staged configuration is dropped, never applied; an
        operation it already had admitted keeps its own lifecycle (no completion or cancellation is invented)."""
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

    # -- authoritative views ---------------------------------------------------------------------------
    def _safely_idle(self) -> bool:
        snap = self.app.snapshot()
        if self.app.playback_active or snap.state == State.ERROR:
            return False   # a visible ERROR is not confirmed silence
        return not (self._unconfirmed and self._unconfirmed())

    def _available(self, row: str) -> bool:
        r = ROWS[row]
        if r.key == 'config':
            return self.config is not None
        return self.provider.available(row) if r.capability else True

    def _context(self, grants) -> Context:
        return Context(self.app.mode.value, self.app.playback_active, self._safely_idle(), self._available,
                       frozenset(grants))

    def _operations_view(self, grants) -> dict:
        ctx = self.app.atomically(lambda: self._context(grants))
        admitted, refused = [], {}
        for op in OPERATIONS.values():
            code = admit(op, ctx)
            if code is None and op.id == 'inspect.config' and self.config is None:
                code = 'CAPABILITY_UNAVAILABLE'
            (admitted.append(op.id) if code is None else refused.setdefault(code, []).append(op.id))
        return {'admitted': admitted, 'refused': refused}

    def _config_view(self, epoch) -> dict:
        if self.config is None:
            return {'supported': False, 'revision': None, 'staged': None}
        return {'supported': True, 'revision': self.config.revision(), 'staged': self.config.staged_status(epoch)}

    def _summary(self) -> dict:
        s = self.app.snapshot()
        return {'state': s.state.value, 'position': s.position, 'total': s.total}

    def snapshot(self, session: str) -> dict | None:
        """The authoritative snapshot for one session, or None if the session is invalid. Every call advances
        the per-session snapshot sequence, so a periodic call is also the heartbeat."""
        sess = self._sessions.get(session)
        seq = self._sessions.next_snapshot_seq(session)
        if sess is None or seq is None:
            return None
        epoch = self.app.control_epoch
        cfg = self._config_view(epoch)    # file I/O stays outside the application lock

        def build():
            snap = self.app.snapshot()
            return snap, self.app.mode, self.app.control_epoch, self._rev, self._context(sess.grants), \
                self.provider.activity()
        snap, mode, epoch, rev, ctx, activity = self.app.atomically(build)
        ops = self._operations_view(sess.grants)
        return {
            'protocol': PROTOCOL, 'version': VERSION, 'type': 'snapshot', 'instance': self.instance,
            'session': session, 'seq': seq, 'mode': mode.value, 'epoch': epoch, 'state_revision': rev,
            'config_revision': cfg['revision'],
            'appliance': {'state': snap.state.value, 'position': snap.position, 'total': snap.total,
                          'filename': snap.filename, 'next_filename': snap.next_filename,
                          'error': safe_text(snap.error, 120) if snap.error else None},
            'safely_idle': ctx.safely_idle,
            'activity': dict(activity) if activity is not None else {'supported': False},
            'capabilities': {k: self._available(k) for k, r in ROWS.items() if r.capability},
            'operations': ops,
            'config': cfg,
        }

    def pump(self) -> int:
        """Offer a fresh snapshot to every attached sink; the heartbeat. Sinks must not block: a sink that
        keeps only the latest snapshot (conflation) can never build a backlog. Failures are counted and
        swallowed so a broken consumer cannot affect anything else."""
        with self._sink_lock:
            sinks = list(self._sinks.items())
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
        sess: Session = got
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
        mode = epoch = rev = None
        state = EMPTY
        if with_state:
            def view():
                return self.app.mode, self.app.control_epoch, self._rev, self._summary()
            m, epoch, rev, st = self.app.atomically(view)
            mode, state = m.value, freeze(st)
        return Response(outcome, reason, safe_text(detail), session, request, seq, op, mode, epoch, rev,
                        config_revision, state, freeze(result) if result else EMPTY, duplicate_of)

    def _token(self, session: str, epoch: int, op_id: str, payload: Mapping, bound) -> str:
        blob = json.dumps([session, epoch, op_id, thaw(payload), bound], sort_keys=True, separators=(',', ':'))
        return hmac.new(self._secret, blob.encode('utf-8'), hashlib.sha256).hexdigest()[:32]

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
        return self.app.atomically(lambda: self._locked_operation(req, op, sess))

    # -- admission and effect under the application lock ----------------------------------------------
    def _gate(self, req: Request, op, sess: Session):
        """Epoch, then the single admission decision. Returns (reason or None, answer-kind)."""
        if req.epoch != self.app.control_epoch:
            return 'STALE_EPOCH'
        code = admit(op, self._context(sess.grants))
        if code is None and op.id == 'inspect.config' and self.config is None:
            code = 'CAPABILITY_UNAVAILABLE'
        return code

    def _refuse(self, code, req):
        if code == 'CAPABILITY_UNAVAILABLE':
            return self._answer(code, 'Admitted, but this capability does not exist on this appliance yet; '
                                      'nothing was executed.', req=req, outcome='unavailable')
        return self._answer(code, codes.meaning(code), req=req)

    def _locked_operation(self, req: Request, op, sess: Session) -> Response:
        code = self._gate(req, op, sess)
        if code:
            return self._refuse(code, req)
        if op.id in ('cue.next', 'cue.previous', 'cue.reset'):
            want = req.expect.get('state')
            if want is not None and want != self._rev:
                return self._answer('REVISION_CONFLICT', 'The cue state changed since it was read.', req=req)
            out = self.app.execute(op.id.split('.')[1], epoch=req.epoch)
            if out.accepted:
                return self._answer(None, out.message, req=req, outcome='accepted')
            reason = out.message if out.message in codes.REASONS else 'OPERATION_STATE_INVALID'
            return self._answer(reason, codes.meaning(reason), req=req)
        if op.id == 'mode.request':
            target = req.payload['target']
            bound = [self.app.control_epoch, target]
            token = self._token(sess.id, req.epoch, op.id, req.payload, bound)
            if req.confirmation is None:
                return self._answer('CONFIRMATION_REQUIRED', 'Confirm the mode change to proceed.', req=req,
                                    result={'confirmation_token': token})
            if not hmac.compare_digest(req.confirmation, token):
                return self._answer('CONFIRMATION_INVALID', codes.meaning('CONFIRMATION_INVALID'), req=req)
            out = self.app.request_mode(target, quiesce_creative=self.provider.quiesce)
            if out.accepted:
                self._rev += 1
                return self._answer(None, 'The mode changed; read fresh state.', req=req, outcome='accepted')
            reason = out.message if out.message in codes.REASONS else 'INTERNAL_ERROR'
            return self._answer(reason, codes.meaning(reason), req=req)
        if op.id == 'inspect.status':
            return self._answer(None, 'Authoritative state.', req=req, outcome='accepted')
        if op.id == 'inspect.operations':
            return self._answer(None, 'Operation availability.', req=req, outcome='accepted',
                                result=self._operations_view(sess.grants))
        return self._provider_operation(req, op, sess)

    def _provider_operation(self, req: Request, op, sess: Session) -> Response:
        domain = self.provider.domain_revision()
        want = req.expect.get('domain')
        if want is not None and want != domain:
            return self._answer('REVISION_CONFLICT', 'The data changed since it was read.', req=req)
        if op.confirm:
            token = self._token(sess.id, req.epoch, op.id, req.payload, domain)
            if req.confirmation is None:
                return self._answer('CONFIRMATION_REQUIRED', 'Confirm after reviewing the consequences.', req=req,
                                    result={'confirmation_token': token,
                                            'consequences': safe_text(self.provider.consequences(op.id, req.payload))})
            if not hmac.compare_digest(req.confirmation, token):
                return self._answer('CONFIRMATION_INVALID', codes.meaning('CONFIRMATION_INVALID'), req=req)
        h = self.provider.handle(op.id, req.payload)
        if h.outcome not in ('accepted', 'in_progress', 'rejected') or (h.reason and h.reason not in codes.REASONS):
            return self._answer('INTERNAL_ERROR', codes.meaning('INTERNAL_ERROR'), req=req)
        if h.outcome == 'rejected':
            reason = h.reason or 'OPERATION_STATE_INVALID'
            return self._answer(reason, h.detail or codes.meaning(reason), req=req)
        return self._answer(None, h.detail or ('Admitted; work continues and has not completed.'
                                               if h.outcome == 'in_progress' else 'Done.'),
                            req=req, outcome=h.outcome, result=h.result)

    # -- configuration operations (file I/O happens outside the application lock) ----------------------
    def _config_operation(self, req: Request, op, sess: Session) -> Response:
        code = self.app.atomically(lambda: self._gate(req, op, sess))
        if code:
            return self._refuse(code, req)
        cfg = self.config
        want = req.expect.get('config')
        if op.id == 'inspect.config':
            r = cfg.inspect()
            return self._config_answer(req, r)
        if op.id == 'config.discard':
            return self._config_answer(req, cfg.discard())
        if op.id == 'config.stage':
            return self._config_answer(req, cfg.stage(sess.id, req.epoch, want, req.payload['changes']))
        current = cfg.revision()
        if op.id == 'config.apply':
            bound = cfg.staged_digest(req.payload['proposal_id'], req.epoch, sess.id)
            if bound is None:
                return self._answer('NO_STAGED_CHANGE', codes.meaning('NO_STAGED_CHANGE'), req=req,
                                    config_revision=current)
            base, digest = bound
        else:
            base, digest = cfg.previous_revision(), None
        if want != current:
            return self._answer('REVISION_CONFLICT', 'The configuration changed since it was read.', req=req,
                                config_revision=current)
        token = self._token(sess.id, req.epoch, op.id, req.payload, [current, base, digest])
        if req.confirmation is None:
            return self._answer('CONFIRMATION_REQUIRED', 'Confirm to apply exactly the validated change.', req=req,
                                config_revision=current, result={'confirmation_token': token})
        if not hmac.compare_digest(req.confirmation, token):
            return self._answer('CONFIRMATION_INVALID', codes.meaning('CONFIRMATION_INVALID'), req=req,
                                config_revision=current)
        if op.id == 'config.apply':
            return self._config_answer(req, cfg.apply(sess.id, req.epoch, req.payload['proposal_id'], want, digest))
        return self._config_answer(req, cfg.rollback(want))

    def _config_answer(self, req, r) -> Response:
        rev = self.config.revision()
        if r.ok:
            return self._answer(None, r.detail or 'Done.', req=req, outcome='accepted', result=r.data,
                                config_revision=rev)
        return self._answer(r.reason, r.detail or codes.meaning(r.reason), req=req, config_revision=rev)
