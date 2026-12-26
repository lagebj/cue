"""SIMULATED controller harness for the V2 controller protocol (ADR 0023). Test infrastructure only.

Nothing here is a transport, a device, a creative engine or an Android application: `SimulatedController` is
an in-process client of `ControllerCore`, `SimulatedCreative` is a FAKE capability provider whose fakes record
what was asked and start no audio, `SimulatedFootController` is the simulated pedal, and the sinks stand in for
a consumer that is slow, stalled or gone. Messages are the logical values of `cue.controller.messages`; they
are not a wire format. Kept free of Android specifics so that future management-device tests can reuse the
logical fixtures (tests/fixtures/controller/).
"""
import tempfile
import os
import shutil
import threading
from collections import deque

from cue.app import CueApp
from cue.controller.core import CapabilityProvider, ControllerCore, Handled
from cue.controller.link import SnapshotLink
from cue.controller.messages import PROTOCOL, VERSION
from cue.controller.operations import PERMISSIONS, ROWS
from cue.modes import Mode, ModeState
from cue.setlist import Cue, Discovery
from tests.helpers import FakePlayer

ALL_GRANTS = frozenset(PERMISSIONS)
NAV_ONLY = frozenset(('inspect', 'navigate'))


def setlist(*names):
    return Discovery('/src', tuple(Cue(n, '/src/' + n, None, None) for n in names), ())


def make_app(*, modes=(Mode.PERFORMANCE,), cues=('a.wav', 'b.wav', 'c.wav')):
    """A real CueApp with a fake player. `modes` enables extra modes ONLY for this isolated simulation; the
    deployed appliance never does."""
    player = FakePlayer()
    app = CueApp(player, modes=ModeState(enabled=tuple(modes)))
    if cues:
        assert app.load_setlist(setlist(*cues))
    return app, player


def authorizer(table=None):
    table = {'sim-zenpad': ALL_GRANTS, 'sim-terminal': ALL_GRANTS, 'sim-reader': NAV_ONLY} if table is None else table
    return lambda label: table.get(label)


class SimulatedCreative(CapabilityProvider):
    """Fake capability provider. Everything is in memory; `audio_starts` counts audio the fakes WOULD have
    started and is only ever raised by `audition.start`, never by selection, preparation or generation."""

    def __init__(self, available=None, qualified_routes=('route-multi', 'route-stereo-1')):
        self.rows = {k for k, r in ROWS.items() if r.capability} if available is None else set(available)
        self.rev = 1
        self.calls = []
        self.foreground = None
        self.background, self.pending, self.cancelling = [], [], set()
        self.locked = set()
        self.names = set()
        self.armed = None
        self.qualified = set(qualified_routes)
        self.route = None
        self.audio_starts = 0
        self.fail_quiesce = False
        self.armed_slots, self.sessions_armed = set(), set()
        self.active_session = None
        self.owned = []            # (provider call, was the appliance arbitration lock held by the caller?)
        self.leak_after_quiesce = False
        self.quiesce_calls = 0
        self.gates = {}            # (operation, first payload value) -> (entered Event, release Event)
        self.sessions = {}         # session id -> {'kind': organisation, 'rendering': policy}; the two are independent
        self.quiesce_hold, self.quiesce_entered = None, threading.Event()
        self.advance = True        # False: operations do not advance the domain revision (confirmation replay tests)
        self.app = None            # set by a test that wants the mode recorded at execution time
        self.modes = []
        self.hold = None          # optional threading.Event the next prepare() waits for (race tests)
        self.entered = threading.Event()
        self._n = 0

    def available(self, row):
        return row in self.rows

    def domain_revision(self):
        return self.rev

    def _probe(self, name):
        if self.app is not None:
            self.owned.append((name, self.app._lock._is_owned()))

    def consequences(self, operation, payload):
        self._probe('consequences')
        return f'{operation} changes installed material; nothing is deleted until you confirm.'

    def activity(self):
        return {'supported': True, 'foreground': dict(self.foreground) if self.foreground else None,
                'background': list(self.background), 'pending': list(self.pending),
                'cancelling': sorted(self.cancelling)}

    def quiesce(self):
        self._probe('quiesce')
        self.quiesce_calls += 1
        self.quiesce_entered.set()
        if self.quiesce_hold is not None:
            self.quiesce_hold.wait(5)
        if self.fail_quiesce:
            return False
        self.background, self.pending, self.cancelling = [], [], set()   # jobs only: a foreground operation is never cancelled by a mode change
        if self.leak_after_quiesce:      # creative work that started right after the cancel-and-join finished
            self.foreground = {'kind': 'capture', 'id': 'late'}
        return True

    def _id(self, prefix):
        self._n += 1
        return f'{prefix}-{self._n}'

    def gate(self, operation, value):
        """Make the next prepare() of (operation, value) block until released; returns (entered, release)."""
        g = self.gates[(operation, value)] = (threading.Event(), threading.Event())
        return g

    def foreground_active(self):
        return self.foreground is not None

    def prepare(self, operation, payload):
        """The SLOW step: runs outside every appliance lock and has no visible effect on the fake."""
        self._probe('prepare')
        first = next(iter(payload.values()), None)
        g = self.gates.get((operation, first)) if isinstance(first, (str, int, type(None))) else None
        if g is not None:
            g[0].set()
            g[1].wait(5)
        self.entered.set()
        if self.hold is not None:
            self.hold.wait(5)
        return None

    def is_quiescent(self):
        return self.foreground is None and not self.background and not self.cancelling

    def handle(self, operation, payload, prepared=None):
        """The QUICK commit, run under the appliance arbitration lock."""
        self._probe('handle')
        p = dict(payload)
        self.calls.append((operation, p))
        self.modes.append(self.app.mode if self.app else None)
        row = __import__('cue.controller.operations', fromlist=['x']).OPERATIONS[operation].row
        if row == 'inspect':
            return Handled('accepted', None, 'Nothing stored in this simulation.', {'items': []})
        layer = p.get('layer_id')
        if layer in self.locked and operation not in ('layer.unlock',) and row in ('layer_edit', 'generate_layer',
                                                                                  'instrument_select'):
            return Handled('rejected', 'LAYER_LOCKED')
        if operation == 'layer.lock':
            self.locked.add(layer)
        elif operation == 'layer.unlock':
            self.locked.discard(layer)
        elif operation in ('draft.create', 'draft.rename'):
            if p['name'] in self.names:
                return Handled('rejected', 'NAME_CONFLICT')
            self.names.add(p['name'])
        elif operation == 'session.create':
            sid = p.get('session_id') or self._id('sess')
            self.sessions[sid] = {'kind': p.get('kind'), 'rendering': p.get('rendering')}
            return Handled('accepted', None, 'Created.', {'session_id': sid})
        elif operation == 'session.arm':
            self.sessions.setdefault(p['session_id'], {'kind': None, 'rendering': None})
            self.sessions_armed.add(p['session_id'])
            self.active_session = p['session_id']
            self.armed = p['session_id']
        elif operation == 'slot.arm':
            if p['session_id'] not in self.sessions_armed:
                return Handled('rejected', 'SESSION_STATE_INVALID')
            self.armed_slots.add(p['slot_id'])
            self.armed = p['slot_id']
        elif operation == 'capture.start':
            if self.foreground:
                return Handled('rejected', 'SESSION_STATE_INVALID')
            if 'slot_id' in p:
                if p['slot_id'] not in self.armed_slots:
                    return Handled('rejected', 'NOT_ARMED')
            elif self.armed is None:
                return Handled('rejected', 'NOT_ARMED')
            self.foreground = {'kind': 'capture', 'id': self._id('cap')}
        elif operation == 'capture.stop':
            if not self.foreground or self.foreground['kind'] != 'capture':
                return Handled('rejected', 'SESSION_STATE_INVALID')
            self.foreground = None
        elif operation == 'generation.queue':
            capturing = bool(self.foreground and self.foreground['kind'] == 'capture')
            deferred = self.sessions.get(self.active_session, {}).get('rendering') == 'deferred'
            if capturing and deferred:
                return Handled('rejected', 'OPERATION_STATE_INVALID')    # never while a capture is active in a batch session
            if len(self.pending) >= 4:
                return Handled('rejected', 'QUEUE_FULL')
            job = self._id('job')
            if p.get('foreground') and not self.foreground:
                self.foreground = {'kind': 'offline_generation', 'id': job}
            elif capturing:          # immediate policy: it may be queued but never starts beside an active capture
                self.pending.append(job)
            elif not self.background:
                self.background.append(job)
            else:
                self.pending.append(job)
            self.rev += 1
            return Handled('in_progress', None, 'Queued; generation has not completed.', {'job': job})
        elif operation == 'job.cancel':
            job = p['job_id']
            if job in self.pending:
                self.pending.remove(job)
            elif job in self.background:
                self.cancelling.add(job)
                self.rev += 1
                return Handled('in_progress', None, 'Cancellation requested; it has not completed.')
            elif self.foreground and self.foreground['id'] == job:
                return Handled('rejected', 'JOB_NOT_CANCELLABLE')
            else:
                return Handled('rejected', 'JOB_NOT_FOUND')
        elif operation == 'job.cancel_pending':
            if not all(j in self.pending for j in p['job_ids']):
                return Handled('rejected', 'JOB_NOT_FOUND')
            self.pending = [j for j in self.pending if j not in p['job_ids']]
        elif operation == 'audition.select_route':
            if p['route_id'] not in self.qualified:
                return Handled('rejected', 'AUDITION_ROUTE_UNSAFE')
            self.route = p['route_id']
        elif operation == 'audition.preview_stereo':
            if self.route is None or self.route not in self.qualified:
                return Handled('rejected', 'AUDITION_ROUTE_UNSAFE')
            return Handled('accepted', None, 'Preview prepared; no audio was started.', {'prepared': True})
        elif operation == 'audition.start':
            if self.route is None:
                return Handled('rejected', 'AUDITION_ROUTE_UNSAFE')
            if self.foreground:
                return Handled('rejected', 'SESSION_STATE_INVALID')
            self.foreground = {'kind': 'audition', 'id': self._id('aud')}
            self.audio_starts += 1
        elif operation == 'audition.stop':
            if self.foreground and self.foreground['kind'] == 'audition':
                self.foreground = None
        elif operation == 'instrument.remove' and p['asset_id'] == 'in-use':
            return Handled('rejected', 'ASSET_REFERENCED')
        if row not in ('audition', 'route', 'capture', 'cancel') and self.advance:
            self.rev += 1
        return Handled('accepted')

    def physical(self, command):
        """The simulated CREATIVE foot contract (spec 8.10.10): STOP acts on the foreground operation only."""
        if command == 'stop':
            if self.foreground is None:
                return 'no_effect'
            kind, self.foreground = self.foreground['kind'], None
            return f'stopped:{kind}'
        if command == 'go' and self.foreground is None and self.armed is not None:
            self.foreground = {'kind': 'capture', 'id': self._id('cap')}
            return 'started:capture'
        return 'no_effect'


class SimulatedFootController:
    """The simulated pedal. It talks to the application only: no session, snapshot, response or controller
    core is involved, which is exactly the independence the contract demands."""

    def __init__(self, app, creative=None):
        self.app, self.creative = app, creative

    def press(self, command, epoch=None):
        app = self.app

        def run():
            ep = app.control_epoch if epoch is None else epoch
            if ep != app.control_epoch:
                return 'STALE_EPOCH'
            if app.mode is Mode.PERFORMANCE:
                return app.execute(command, epoch=ep)
            if app.mode is Mode.CREATIVE and self.creative is not None:
                return self.creative.physical(command)
            return 'MODE_NOT_ADMITTED'
        return app.atomically(run)


class ConflatingSink:
    """A consumer that keeps only the latest snapshot: the bounded behaviour a slow link must have."""

    def __init__(self):
        self.latest, self.offered = None, 0

    def offer(self, message):
        self.latest, self.offered = message, self.offered + 1


class BoundedQueueSink:
    """A consumer with a bounded queue that drops the OLDEST entry when it is full (counted)."""

    def __init__(self, maxlen=4):
        self.queue, self.dropped = deque(maxlen=maxlen), 0

    def offer(self, message):
        if len(self.queue) == self.queue.maxlen:
            self.dropped += 1
        self.queue.append(message)


class BrokenSink:
    def offer(self, message):
        raise RuntimeError('consumer is gone')


class SimulatedController:
    """In-process client: builds logical requests with the session, sequence and epoch it last learned."""

    def __init__(self, core: ControllerCore, label='sim-zenpad', clock=None, sink=None):
        self.core, self.label, self.sink = core, label, sink if sink is not None else ConflatingSink()
        self.link = SnapshotLink(clock=clock) if clock else SnapshotLink()
        self.session = None
        self.seq = 0
        self.epoch = 0
        self.n = 0
        self.snapshot = None
        self.sent = []

    def connect(self):
        """The session, epoch and context are learned only from a welcome the receiver ACCEPTED."""
        w = self.core.connect(self.label, sink=self.sink)
        if w.get('type') != 'welcome':
            return w
        v = self.link.establish(w)
        if v.link == 'live' and v.snapshot['session'] == w['session']:
            self.session, self.seq, self.n = w['session'], 0, 0
            self.snapshot, self.epoch = v.snapshot, v.snapshot['epoch']
        return w

    def take(self, snap):
        """Adopt a snapshot only if the link accepted it as the current stream's newest."""
        v = self.link.update(snap)
        if v.snapshot is not None and v.snapshot['session'] == snap.get('session') \
                and v.snapshot['seq'] == snap.get('seq') and v.link == 'live':
            self.snapshot, self.epoch = v.snapshot, v.snapshot['epoch']
        return v

    def refresh(self):
        return self.take(self.core.snapshot(self.session))

    def message(self, operation, payload=None, *, expect=None, confirmation=None, **override):
        self.seq += 1
        self.n += 1
        m = {'protocol': PROTOCOL, 'version': VERSION, 'session': self.session, 'request': f'r{self.n}',
             'seq': self.seq, 'epoch': self.epoch, 'operation': operation, 'payload': payload or {}}
        if expect:
            m['expect'] = expect
        if confirmation:
            m['confirmation'] = {'token': confirmation}
        m.update(override)
        return m

    def send(self, operation, payload=None, **kw):
        m = self.message(operation, payload, **kw)
        self.sent.append(m)
        r = self.core.submit(m)
        if r.epoch is not None and r.session == self.session and r.reason not in ('SESSION_INVALID',):
            self.epoch = r.epoch      # the appliance's own answer for THIS session carries its authoritative epoch
        return r

    def confirm(self, operation, payload=None, **kw):
        """The two-step confirmation: ask, then resend with the token the appliance issued."""
        first = self.send(operation, payload, **kw)
        assert first.reason == 'CONFIRMATION_REQUIRED', (first.reason, first.detail)
        return self.send(operation, payload, confirmation=first.result['confirmation_token'], **kw)

    def disconnect(self):
        ok = self.core.disconnect(self.session)
        self.link.lost()
        return ok


def make_core(*, modes=(Mode.PERFORMANCE,), creative=None, config=None, cues=('a.wav', 'b.wav', 'c.wav'),
              grants=None, **kw):
    app, player = make_app(modes=modes, cues=cues)
    provider = creative if creative is not None else CapabilityProvider()
    core = ControllerCore(app, authorizer=authorizer(grants), provider=provider, config=config,
                          secret=b'test-secret', **kw)
    return core, app, player


def enter(app, mode):
    """Explicit operator mode change in a simulation (idle only)."""
    out = app.request_mode(mode, quiesce_creative=lambda: True)
    assert out.accepted, out.message
    return out


CONFIG_YAML = """\
setlist:
  source_mode: directory
  source_directory: {src}
audio:
  backend: null_sink
playback:
  start_timeout_seconds: 5
  stop_timeout_seconds: 3
logging:
  level: INFO
  format: text
"""

USB_YAML = """\
setlist:
  source_mode: simulated_usb
  source_directory: {src}
cache:
  directory: {root}/var/cache/setlists
audio:
  backend: null_sink
usb:
  poll_interval_seconds: 2
"""


def temp_config(testcase, usb=False):
    """An isolated configuration fixture directory with a valid V1 YAML file. Returns (path, src_dir).
    `usb=True` selects a simulated-USB document, the only mode in which the existing validator accepts "usb"."""
    root = tempfile.mkdtemp(prefix='cue-ctl-')
    testcase.addCleanup(shutil.rmtree, root, ignore_errors=True)
    src = os.path.join(root, 'songs')
    os.mkdir(src)
    path = os.path.join(root, 'cue.yaml')
    with open(path, 'w', encoding='utf-8') as f:
        f.write((USB_YAML if usb else CONFIG_YAML).format(src=src, root=root))
    return path, src
