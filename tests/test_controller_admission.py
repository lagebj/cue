"""Central semantic command admission (ADR 0016, ADR 0023, spec 10.4, A83).

The rows of the admission representation are compared with the authoritative matrix in the specification so
they cannot drift. Creative and management operations are exercised ONLY in explicitly enabled isolated
simulations with FAKE capabilities: an admitted operation proves the admission contract, never a capability.
"""
import os
import re
import unittest

from cue.controller import operations as ops
from cue.controller.core import CapabilityProvider
from cue.controller.operations import FIELDS, OPERATIONS, PERMISSIONS, ROWS, Context, admit
from cue.modes import Mode
from cue.state import State
from tests import v2_governance as g
from tests.controllerrig import (ALL_GRANTS, NAV_ONLY, SimulatedController, SimulatedCreative, enter, make_core)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ALL_MODES = (Mode.PERFORMANCE, Mode.CREATIVE, Mode.MANAGEMENT)
GATE_CODES = ('MODE_NOT_ADMITTED', 'UNAUTHORIZED', 'NOT_IDLE', 'PLAYBACK_ACTIVE', 'CAPABILITY_UNAVAILABLE',
              'OPERATION_NOT_EXPOSED', 'STALE_EPOCH')


def spec_matrix():
    spec = g.read(os.path.join(ROOT, 'docs', 'specs', 'creative-performance-appliance.md'))
    rows, on = [], False
    for line in spec.splitlines():
        if line.startswith('| Operation | Admitted mode'):
            on = True
            continue
        if on:
            if not line.startswith('|'):
                break
            cells = [c.strip() for c in line.strip().strip('|').split('|')]
            if len(cells) == 3 and not set(cells[0]) <= set('-: '):
                rows.append(cells)
    return rows


def sample(op, provider=None):
    """A syntactically valid payload and the revisions it needs."""
    values = {'target': 'creative', 'scope': 'cue', 'action': 'create', 'gain_db': 0.0, 'prominence': 0.5,
              'placement': 0.0, 'position': 1, 'enabled': True, 'foreground': False, 'name': 'Name',
              'job_ids': ['j1'], 'cue_ids': ['c1'], 'candidate_ids': ['a', 'b'],
              'changes': {'logging.level': 'DEBUG'}, 'disposition': 'archive', 'entity_ids': ['x1'],
              'acknowledge': False, 'profile': 'performance', 'conflict': 'copy'}
    payload = {k: values.get(k, 'x1') for k in op.required}
    expect = {}
    if 'domain' in op.expects:
        expect['domain'] = provider.rev if provider else 1
    if 'config' in op.expects:
        expect['config'] = 'a' * 16
    return payload, expect


class MatrixRepresentationTests(unittest.TestCase):
    """The machine-readable rows equal the authoritative matrix of spec 10.4."""

    @classmethod
    def setUpClass(cls):
        cls.spec = spec_matrix()

    def spec_row(self, row):
        hits = [c for c in self.spec if c[0].lower().startswith(row.spec.lower())]
        self.assertEqual(len(hits), 1, row.key)
        return hits[0]

    def test_every_matrix_row_is_represented_and_every_represented_row_is_in_the_matrix(self):
        outside = ('Publish and activate a build', 'Playback of approved cues')
        for cells in self.spec:
            if cells[0].startswith(outside):
                continue
            represented = any(cells[0].lower().startswith(r.spec.lower()) for r in ROWS.values() if r.spec)
            # a row of a decided-but-unbuilt capability may be pending only under the lifecycle-aware rule of
            # v2_governance.matrix_exemption (exact marker, existing ADR in the matching status, a defined implementing
            # milestone or sub-wave, and never once the row is in the code); arbitrary wording exempts nothing
            exempt, problem = g.matrix_exemption(ROOT, cells[0], represented)
            self.assertIsNone(problem, problem)
            if exempt:
                continue
            self.assertTrue(any(cells[0].lower().startswith(r.spec.lower()) for r in ROWS.values() if r.spec),
                            f'matrix row not represented: {cells[0][:50]}')
        for r in ROWS.values():
            if r.spec:
                self.spec_row(r)

    def test_modes_idle_playback_and_refusal_codes_equal_the_matrix(self):
        for r in ROWS.values():
            if not r.spec:
                continue
            _, admitted, reasons = self.spec_row(r)
            head = re.split(r'[;(,]', admitted)[0]
            modes = {w.lower() for w in re.findall(r'CREATIVE|MANAGEMENT|PERFORMANCE', head)} or {m.value for m in ALL_MODES}
            self.assertEqual(set(r.modes), modes, r.key)
            self.assertEqual(r.idle, 'idle' in admitted.lower() or 'NOT_IDLE' in r.refusals, r.key)
            self.assertEqual(r.no_playback, 'refused while performance playback' in admitted.lower(), r.key)
            self.assertEqual(set(r.refusals), set(re.findall(r'`([A-Z_]+)`', reasons)), r.key)
            self.assertEqual(r.needs_revision, bool({'REVISION_CONFLICT', 'REVISION_STALE'} & set(r.refusals)), r.key)

    def test_read_only_inspection_is_admitted_wherever_inspection_is_and_authorises_no_mutation(self):
        self.assertEqual(ROWS['inspect'].modes, frozenset(m.value for m in ALL_MODES))
        self.assertTrue(any('authorises no mutation' in c[2] for c in self.spec))
        for op in OPERATIONS.values():
            if op.row == 'inspect':
                self.assertEqual(op.permission, 'inspect')

    def test_operation_table_is_well_formed(self):
        for op in OPERATIONS.values():
            self.assertIn(op.row, ROWS, op.id)
            self.assertIn(op.permission, PERMISSIONS, op.id)
            self.assertTrue(set(op.required) | set(op.optional) <= FIELDS, op.id)
            self.assertTrue(set(op.required).isdisjoint(op.optional), op.id)
            self.assertRegex(op.id, r'^[a-z]+(\.[a-z_]+)$')
            row = ROWS[op.row]
            if row.needs_revision and row.spec is not None and op.row not in ('draft_name',):
                self.assertIn('domain', op.expects, op.id)       # the matrix lists a revision refusal for it
            if 'domain' in op.expects and not row.needs_revision:
                # spec 10.3: publish, delete and other consequential operations confirm with a fresh revision
                self.assertTrue(op.confirm or op.row in ('setlist', 'approve'), op.id)
            if op.confirm and row.spec and op.id != 'song.publish':    # publication confirms by spec 10.3, not the matrix
                self.assertIn('CONFIRMATION_REQUIRED', row.refusals, op.id)
        for r in ROWS.values():
            if 'CONFIRMATION_REQUIRED' in r.refusals and r.spec:
                self.assertTrue(any(o.confirm and o.row == r.key for o in OPERATIONS.values()), r.key)

    def test_every_operation_named_by_the_matrix_exists(self):
        need = ['layer.select_instrument', 'layer.select_profile', 'layer.add', 'layer.remove', 'layer.disable',
                'layer.enable', 'layer.duplicate', 'layer.replace_instrument', 'layer.set_gain', 'layer.set_placement',
                'layer.lock', 'layer.unlock', 'context.set_profile', 'layer.generate', 'layer.regenerate',
                'layer.alternative', 'audition.start', 'audition.stop', 'audition.restart', 'audition.repeat',
                'audition.previous', 'audition.next', 'audition.solo', 'audition.mute', 'candidate.compare',
                'candidate.restore', 'draft.create', 'draft.rename', 'draft.associate_capture', 'draft.create_cue',
                'draft.approve', 'song.publish', 'setlist.manage', 'session.create', 'session.arm', 'session.suspend',
                'session.resume', 'session.close', 'slot.define', 'slot.arm', 'capture.rename', 'capture.discard',
                'capture.start', 'capture.stop', 'generation.queue', 'job.cancel', 'job.cancel_pending',
                'audition.select_route', 'audition.preview_stereo', 'instrument.provision', 'synthesis.provision',
                'instrument.remove', 'instrument.replace', 'synthesis.remove', 'synthesis.replace', 'asset.delete',
                'inspect.catalogue', 'inspect.registry', 'inspect.layers', 'inspect.context', 'inspect.sessions',
                'inspect.library', 'inspect.storage']
        for i in need:
            self.assertIn(i, OPERATIONS, i)


class AdmissionFunctionTests(unittest.TestCase):
    def ctx(self, mode, *, playing=False, idle=True, available=True, grants=ALL_GRANTS):
        return Context(mode.value, playing, idle and not playing, lambda row: available, frozenset(grants))

    def test_every_operation_in_every_mode_follows_its_row(self):
        for op in OPERATIONS.values():
            for mode in ALL_MODES:
                got = admit(op, self.ctx(mode))
                if not op.exposed:
                    want = 'OPERATION_NOT_EXPOSED'
                elif mode.value not in op.spec.modes:
                    want = 'MODE_NOT_ADMITTED'
                else:
                    want = None
                self.assertEqual(got, want, (op.id, mode))

    def test_idle_rows_need_a_safely_idle_appliance(self):
        for op in OPERATIONS.values():
            if op.exposed and op.spec.idle:
                mode = Mode(sorted(op.spec.modes)[0])
                self.assertEqual(admit(op, self.ctx(mode, idle=False)), 'NOT_IDLE', op.id)

    def test_active_playback_refuses_audition_and_route_rows_first_and_navigation(self):
        for op in OPERATIONS.values():
            if op.exposed and op.spec.no_playback:
                for mode in ALL_MODES:
                    self.assertEqual(admit(op, self.ctx(mode, playing=True)), 'PLAYBACK_ACTIVE', (op.id, mode))

    def test_a_missing_permission_is_refused_before_anything_else(self):
        op = OPERATIONS['layer.lock']
        self.assertEqual(admit(op, self.ctx(Mode.CREATIVE, grants=NAV_ONLY)), 'UNAUTHORIZED')
        self.assertEqual(admit(op, self.ctx(Mode.PERFORMANCE, grants=())), 'UNAUTHORIZED')

    def test_unavailable_is_reported_only_for_operations_otherwise_admitted(self):
        for op in OPERATIONS.values():
            for mode in ALL_MODES:
                base = admit(op, self.ctx(mode))
                got = admit(op, self.ctx(mode, available=False))
                if base is None and op.spec.capability:
                    self.assertEqual(got, 'CAPABILITY_UNAVAILABLE', (op.id, mode))
                else:
                    self.assertEqual(got, base, (op.id, mode))


class EnforcementTests(unittest.TestCase):
    """The appliance enforces the matrix; what the snapshot advertises is the same decision."""

    def rig(self, mode=Mode.PERFORMANCE, creative=True, **kw):
        cr = SimulatedCreative() if creative else None
        core, app, player = make_core(modes=ALL_MODES, creative=cr, **kw)
        if mode is not Mode.PERFORMANCE:
            enter(app, mode)
        c = SimulatedController(core)
        c.connect()
        return core, app, player, c, cr

    def test_advertised_availability_equals_enforcement_in_every_mode(self):
        for mode in ALL_MODES:
            core, app, player, c, cr = self.rig(mode)
            adv = c.refresh() and c.snapshot['operations']
            for op in OPERATIONS.values():
                payload, expect = sample(op, cr)
                if op.id == 'inspect.config':
                    continue
                r = c.send(op.id, payload, expect=expect)
                refused = {i: code for code, ids in adv['refused'].items() for i in ids}
                if op.id in refused:
                    self.assertEqual(r.reason, refused[op.id], (mode, op.id))
                else:
                    self.assertIn(op.id, adv['admitted'])
                    self.assertNotIn(r.reason, GATE_CODES, (mode, op.id, r.reason))
                c.refresh()
                adv = c.snapshot['operations']
            self.assertEqual(player.plays, [], 'no admission, in any mode, ever starts audio')

    def test_creative_operations_are_refused_in_performance_and_management_and_admitted_in_creative(self):
        for mode, expect_ok in ((Mode.PERFORMANCE, False), (Mode.MANAGEMENT, False), (Mode.CREATIVE, True)):
            core, app, player, c, cr = self.rig(mode)
            for op, pl, ex in (('layer.lock', {'layer_id': 'l1'}, True),
                               ('layer.generate', {'layer_id': 'l2'}, None),
                               ('context.set_profile', {'draft_id': 'd', 'profile_id': 'p'}, True),
                               ('layer.select_instrument', {'layer_id': 'l', 'instrument_id': 'i'}, None),
                               ('audition.select_route', {'route_id': 'route-multi'}, None)):
                r = c.send(op, pl, expect={'domain': cr.rev} if ex else None)
                if expect_ok:
                    self.assertEqual((r.outcome, r.reason), ('accepted', None), (mode, op))
                else:
                    self.assertEqual((r.outcome, r.reason), ('rejected', 'MODE_NOT_ADMITTED'), (mode, op))
            self.assertEqual(len(cr.calls) > 0, expect_ok)

    def test_a_refused_operation_changes_nothing(self):
        core, app, player, c, cr = self.rig(Mode.PERFORMANCE)
        before = (app.snapshot(), app.control_epoch, cr.rev, cr.locked.copy())
        for _ in range(3):
            self.assertEqual(c.send('layer.lock', {'layer_id': 'l1'}, expect={'domain': cr.rev}).reason,
                             'MODE_NOT_ADMITTED')
        self.assertEqual((app.snapshot(), app.control_epoch, cr.rev, cr.locked, cr.calls), (*before[:3], before[3], []))

    def test_provisioning_removal_and_replacement_need_management_while_idle(self):
        for op, pl in (('instrument.provision', {'asset_id': 'a1'}), ('synthesis.provision', {'asset_id': 'a1'}),
                       ('instrument.remove', {'asset_id': 'a1'}), ('synthesis.replace', {'asset_id': 'a1', 'replacement_id': 'a2'}),
                       ('asset.delete', {'asset_id': 'a1'})):
            for mode in (Mode.PERFORMANCE, Mode.CREATIVE):
                core, app, player, c, cr = self.rig(mode)
                self.assertEqual(c.send(op, pl).reason, 'MODE_NOT_ADMITTED', (op, mode))
            core, app, player, c, cr = self.rig(Mode.MANAGEMENT)
            r = c.send(op, pl, expect={'domain': cr.rev} if 'domain' in OPERATIONS[op].expects else None)
            self.assertIn(r.reason, (None, 'CONFIRMATION_REQUIRED'), op)
            self.assertEqual(cr.calls if r.reason else cr.calls[:0], [] if r.reason else cr.calls[:0])

    def test_instrument_removal_shows_consequences_and_is_not_executed_until_confirmed(self):
        core, app, player, c, cr = self.rig(Mode.MANAGEMENT)
        exp = {'domain': cr.rev}
        first = c.send('instrument.remove', {'asset_id': 'a1'}, expect=exp)
        self.assertEqual(first.reason, 'CONFIRMATION_REQUIRED')
        self.assertIn('confirm', first.result['consequences'])
        self.assertEqual(cr.calls, [])
        done = c.send('instrument.remove', {'asset_id': 'a1'}, expect=exp,
                      confirmation=first.result['confirmation_token'])
        self.assertEqual((done.outcome, done.reason), ('accepted', None))
        self.assertEqual([x[0] for x in cr.calls], ['instrument.remove'])

    def test_a_confirmation_matches_exactly_the_request_session_epoch_and_revision(self):
        core, app, player, c, cr = self.rig(Mode.MANAGEMENT)
        exp = lambda: {'domain': cr.rev}
        tok = c.send('asset.delete', {'asset_id': 'a1'}, expect=exp()).result['confirmation_token']
        # a different target cannot reuse it (and a wrong attempt does not spend it)
        self.assertEqual(c.send('asset.delete', {'asset_id': 'a2'}, expect=exp(), confirmation=tok).reason, 'CONFIRMATION_INVALID')
        # a different operation cannot reuse it
        self.assertEqual(c.send('instrument.remove', {'asset_id': 'a1'}, expect=exp(), confirmation=tok).reason, 'CONFIRMATION_INVALID')
        # another session cannot reuse it
        other = SimulatedController(core, label='sim-terminal')
        other.connect()
        other.refresh()
        self.assertEqual(other.send('asset.delete', {'asset_id': 'a1'}, expect=exp(), confirmation=tok).reason, 'CONFIRMATION_INVALID')
        # an intervening revision change makes it obsolete
        cr.rev += 1
        self.assertEqual(c.send('asset.delete', {'asset_id': 'a1'}, expect=exp(), confirmation=tok).reason, 'CONFIRMATION_INVALID')
        # a forged or truncated token is invalid (and never malformed-crashes)
        self.assertEqual(c.send('asset.delete', {'asset_id': 'a1'}, expect=exp(), confirmation='0' * 32).reason, 'CONFIRMATION_INVALID')
        self.assertEqual(cr.calls, [])
        fresh = c.send('asset.delete', {'asset_id': 'a1'}, expect=exp()).result['confirmation_token']
        self.assertEqual(c.send('asset.delete', {'asset_id': 'a1'}, expect=exp(), confirmation=fresh).outcome, 'accepted')
        self.assertEqual(len(cr.calls), 1)

    def test_a_confirmation_does_not_survive_a_mode_transition_and_return(self):
        core, app, player, c, cr = self.rig(Mode.MANAGEMENT)
        tok = c.send('asset.delete', {'asset_id': 'a1'}, expect={'domain': cr.rev}).result['confirmation_token']
        enter(app, Mode.PERFORMANCE)
        enter(app, Mode.MANAGEMENT)
        c.refresh()
        self.assertEqual(c.send('asset.delete', {'asset_id': 'a1'}, expect={'domain': cr.rev},
                                confirmation=tok).reason, 'CONFIRMATION_INVALID')

    def test_domain_revisions_are_required_and_checked_for_mutating_domain_operations(self):
        core, app, player, c, cr = self.rig(Mode.CREATIVE)
        self.assertEqual(c.send('layer.lock', {'layer_id': 'l1'}).reason, 'REVISION_REQUIRED')
        self.assertEqual(c.send('layer.lock', {'layer_id': 'l1'}, expect={'domain': cr.rev + 5}).reason, 'REVISION_CONFLICT')
        self.assertEqual(cr.calls, [])
        ok = c.send('layer.lock', {'layer_id': 'l1'}, expect={'domain': cr.rev})
        self.assertEqual(ok.outcome, 'accepted')
        # the same expectation is now stale: a second conflicting edit cannot overwrite silently
        self.assertEqual(c.send('layer.unlock', {'layer_id': 'l1'}, expect={'domain': 1}).reason, 'REVISION_CONFLICT')
        self.assertEqual(c.send('layer.set_gain', {'layer_id': 'l1', 'gain_db': 1}, expect={'domain': cr.rev}).reason,
                         'LAYER_LOCKED')

    def test_capability_specific_refusals_are_relayed_with_their_matrix_names(self):
        core, app, player, c, cr = self.rig(Mode.CREATIVE)
        self.assertEqual(c.send('capture.start').reason, 'NOT_ARMED')
        self.assertEqual(c.send('draft.create', {'name': 'Song'}).outcome, 'accepted')
        self.assertEqual(c.send('draft.create', {'name': 'Song'}).reason, 'NAME_CONFLICT')
        self.assertEqual(c.send('job.cancel', {'job_id': 'nope'}).reason, 'JOB_NOT_FOUND')

    def test_a_provider_returning_an_unregistered_reason_is_never_relayed(self):
        core, app, player, c, cr = self.rig(Mode.CREATIVE)
        cr.handle = lambda op, p: __import__('cue.controller.core', fromlist=['x']).Handled('rejected', 'SOMETHING_NEW')
        self.assertEqual(c.send('layer.generate', {'layer_id': 'l'}).reason, 'INTERNAL_ERROR')


class UnavailableCapabilityTests(unittest.TestCase):
    def test_admitted_but_unavailable_is_an_explicit_outcome_and_executes_nothing(self):
        core, app, player = make_core(modes=ALL_MODES)   # the deployed truth: no provider capability exists
        enter(app, Mode.CREATIVE)
        c = SimulatedController(core)
        c.connect()
        r = c.send('layer.generate', {'layer_id': 'l1'})
        self.assertEqual((r.outcome, r.reason), ('unavailable', 'CAPABILITY_UNAVAILABLE'))
        self.assertIn('nothing was executed', r.detail)
        r = c.send('capture.start')
        self.assertEqual((r.outcome, r.reason), ('unavailable', 'CAPABILITY_UNAVAILABLE'))
        r = c.send('inspect.catalogue')
        self.assertEqual(r.outcome, 'unavailable')
        self.assertEqual(player.plays, [])

    def test_refused_by_mode_is_never_described_as_merely_unavailable(self):
        core, app, player = make_core()
        c = SimulatedController(core)
        c.connect()
        self.assertEqual(c.send('layer.generate', {'layer_id': 'l1'}).reason, 'MODE_NOT_ADMITTED')

    def test_the_snapshot_states_absent_capabilities_and_activity_explicitly(self):
        core, app, player = make_core()
        c = SimulatedController(core)
        c.connect()
        snap = c.snapshot
        self.assertEqual(snap['activity'], {'supported': False})
        self.assertTrue(snap['capabilities'] and not any(snap['capabilities'].values()))
        self.assertEqual(snap['config'], {'supported': False, 'revision': None, 'staged': None, 'recovery_required': False})

    def test_an_unimplemented_capability_is_never_promoted_by_a_fake(self):
        cr = SimulatedCreative(available=('audition',))
        core, app, player = make_core(modes=ALL_MODES, creative=cr)
        enter(app, Mode.CREATIVE)
        c = SimulatedController(core)
        c.connect()
        self.assertEqual(c.send('layer.generate', {'layer_id': 'l'}).outcome, 'unavailable')
        self.assertEqual(c.send('audition.select_route', {'route_id': 'route-multi'}).outcome, 'unavailable')


class DefaultDenyScopeTests(unittest.TestCase):
    def test_operations_authorised_elsewhere_are_not_in_the_matrix_and_keep_their_own_admission(self):
        for oid in ('cue.next', 'cue.previous', 'cue.reset', 'mode.request', 'inspect.status', 'inspect.operations',
                    'inspect.config', 'config.stage', 'config.apply', 'config.discard', 'config.rollback'):
            self.assertIsNone(OPERATIONS[oid].spec.spec, oid)
        core, app, player = make_core()
        c = SimulatedController(core)
        c.connect()
        self.assertEqual(c.send('cue.next').outcome, 'accepted')      # navigation: admitted by its own contract
        self.assertEqual(c.send('inspect.status').outcome, 'accepted')

    def test_future_operations_are_never_implicitly_authorised(self):
        core, app, player = make_core(modes=ALL_MODES)
        enter(app, Mode.MANAGEMENT)
        c = SimulatedController(core)
        c.connect()
        for op in ('export.start', 'restore.start', 'archive.create', 'usb.import', 'diagnostics.run',
                   'setlist.export', 'build.activate', 'audio.set_device', 'system.reboot', 'storage.mount'):
            self.assertEqual(c.send(op).reason, 'UNKNOWN_OPERATION', op)

    def test_performance_playback_commands_are_not_admitted_in_the_other_modes(self):
        core, app, player = make_core(modes=ALL_MODES)
        enter(app, Mode.CREATIVE)
        c = SimulatedController(core)
        c.connect()
        for op in ('cue.next', 'cue.previous', 'cue.reset'):
            self.assertEqual(c.send(op).reason, 'MODE_NOT_ADMITTED')
        self.assertFalse(app.execute('go').accepted)   # and the pedal path agrees: no GO outside PERFORMANCE
        self.assertEqual(player.plays, [])


class ReadOnlyInspectionTests(unittest.TestCase):
    def test_inspection_grants_no_right_to_mutate(self):
        cr = SimulatedCreative()
        core, app, player = make_core(modes=ALL_MODES, creative=cr)
        enter(app, Mode.CREATIVE)
        reader = SimulatedController(core, label='sim-reader')     # inspect + navigate only
        reader.connect()
        self.assertEqual(reader.send('inspect.layers').outcome, 'accepted')
        self.assertEqual(reader.send('inspect.storage').outcome, 'accepted')
        self.assertEqual(reader.send('layer.lock', {'layer_id': 'l1'}, expect={'domain': cr.rev}).reason, 'UNAUTHORIZED')
        self.assertEqual(reader.send('capture.start').reason, 'UNAUTHORIZED')
        self.assertEqual(reader.send('mode.request', {'target': 'performance'}).reason, 'UNAUTHORIZED')
        self.assertEqual(cr.calls, [('inspect.layers', {}), ('inspect.storage', {})])

    def test_inspection_in_performance_uses_no_creative_worker_and_changes_nothing(self):
        cr = SimulatedCreative()
        core, app, player = make_core(creative=cr)
        c = SimulatedController(core)
        c.connect()
        before = (app.snapshot(), cr.rev, cr.activity())
        self.assertEqual(c.send('inspect.library').outcome, 'accepted')
        self.assertEqual((app.snapshot(), cr.rev, cr.activity()), before)


class EquivalentValidationTests(unittest.TestCase):
    """The terminal, the keyboard adapter and the simulated management device reach the same validation."""

    def test_the_same_semantic_request_gets_the_same_answer_through_every_simulated_adapter(self):
        cases = [('layer.lock', {'layer_id': 'l1'}, {'domain': 1}), ('layer.lock', {'layer_id': 'bad id'}, {'domain': 1}),
                 ('layer.lock', {'layer_id': 'l1'}, {'domain': 99}), ('layer.generate', {'layer_id': 'l1'}, None),
                 ('nope.nothing', {}, None), ('cue.go', {}, None), ('capture.start', {}, None)]
        for mode in ALL_MODES:
            answers = []
            for label in ('sim-zenpad', 'sim-terminal', 'sim-terminal'):
                core, app, player = make_core(modes=ALL_MODES, creative=SimulatedCreative())
                if mode is not Mode.PERFORMANCE:
                    enter(app, mode)
                c = SimulatedController(core, label=label)
                c.connect()
                answers.append([(r.outcome, r.reason, r.detail) for r in
                                (c.send(op, pl, expect=ex) for op, pl, ex in cases)])
            self.assertEqual(answers[0], answers[1], mode)
            self.assertEqual(answers[1], answers[2], mode)

    def test_a_control_hidden_on_the_device_is_never_the_enforcement(self):
        core, app, player = make_core(creative=SimulatedCreative())
        c = SimulatedController(core)
        c.connect()
        self.assertIn('layer.lock', c.snapshot['operations']['refused']['MODE_NOT_ADMITTED'])
        # a controller that ignores that advice and sends it anyway is refused by the appliance
        self.assertEqual(c.send('layer.lock', {'layer_id': 'l'}, expect={'domain': 1}).reason, 'MODE_NOT_ADMITTED')


class ModeOperationTests(unittest.TestCase):
    def rig(self, **kw):
        core, app, player = make_core(modes=ALL_MODES, creative=SimulatedCreative(), **kw)
        c = SimulatedController(core)
        c.connect()
        return core, app, player, c

    def test_the_deployed_configuration_refuses_every_mode_change_after_confirmation(self):
        core, app, player = make_core()   # PERFORMANCE only, exactly as deployed
        c = SimulatedController(core)
        c.connect()
        for target in ('creative', 'management'):
            r = c.confirm('mode.request', {'target': target})
            self.assertEqual(r.reason, 'MODE_NOT_ENABLED', target)
        self.assertEqual((app.mode, app.control_epoch, player.plays), (Mode.PERFORMANCE, 0, []))

    def test_a_mode_change_is_explicit_confirmed_idle_only_epoch_changing_and_silent(self):
        core, app, player, c = self.rig()
        first = c.send('mode.request', {'target': 'management'})
        self.assertEqual(first.reason, 'CONFIRMATION_REQUIRED')
        self.assertEqual(app.mode, Mode.PERFORMANCE)
        done = c.confirm('mode.request', {'target': 'management'})
        self.assertEqual(done.outcome, 'accepted')
        self.assertEqual((app.mode, app.control_epoch, done.mode, done.epoch), (Mode.MANAGEMENT, 1, 'management', 1))
        self.assertEqual(player.plays, [])
        self.assertEqual(app.snapshot().state, State.READY)

    def test_a_request_from_before_the_transition_is_stale_afterwards(self):
        core, app, player, c = self.rig()
        old_epoch = c.epoch
        c.confirm('mode.request', {'target': 'creative'})
        stale = c.message('layer.generate', {'layer_id': 'l'}, epoch=old_epoch)
        self.assertEqual(core.submit(stale).reason, 'STALE_EPOCH')
        stale = c.message('cue.next', epoch=old_epoch)
        self.assertEqual(core.submit(stale).reason, 'STALE_EPOCH')
        self.assertEqual(core.submit(c.message('cue.next', epoch=c.epoch + 1)).reason, 'STALE_EPOCH')   # and the future

    def test_a_mode_change_while_playing_is_refused_and_does_not_disturb_playback(self):
        core, app, player, c = self.rig()
        app.execute('go')
        app.on_playback_event('started', app.snapshot().session)
        r = c.confirm('mode.request', {'target': 'creative'}) if False else c.send('mode.request', {'target': 'creative'})
        self.assertEqual(r.reason, 'NOT_IDLE')
        self.assertEqual((app.snapshot().state, len(player.plays), app.mode), (State.PLAYING, 1, Mode.PERFORMANCE))

    def test_a_visible_error_is_not_confirmed_safe_idleness(self):
        core, app, player, c = self.rig()
        app.execute('go')
        app.on_playback_event('error', app.snapshot().session, 'device lost')
        self.assertEqual(app.snapshot().state, State.ERROR)
        self.assertFalse(app.playback_active)    # the engine counts ERROR as inactive ...
        r = c.send('mode.request', {'target': 'management'})
        self.assertEqual(r.reason, 'NOT_IDLE')   # ... but the protocol does not take that as proof of silence
        self.assertTrue(c.refresh() is not None and c.snapshot['safely_idle'] is False)
        app.execute('stop')                       # the operator acknowledges the error
        c.refresh()
        self.assertTrue(c.snapshot['safely_idle'])

    def test_unconfirmed_audio_termination_blocks_mode_changes_and_idle_only_operations(self):
        flag = {'unconfirmed': True}
        core, app, player, c = self.rig(termination_unconfirmed=lambda: flag['unconfirmed'])
        self.assertEqual(c.send('mode.request', {'target': 'management'}).reason, 'NOT_IDLE')
        c.refresh()
        self.assertFalse(c.snapshot['safely_idle'])
        flag['unconfirmed'] = False
        c.refresh()
        self.assertEqual(c.confirm('mode.request', {'target': 'management'}).outcome, 'accepted')
        # and in MANAGEMENT an idle-only operation is refused again while termination is unconfirmed
        flag['unconfirmed'] = True
        self.assertEqual(c.send('instrument.provision', {'asset_id': 'a1'}).reason, 'NOT_IDLE')

    def test_returning_to_performance_requires_creative_work_to_be_quiesced(self):
        core, app, player, c = self.rig()
        cr = core.provider
        c.confirm('mode.request', {'target': 'creative'})
        c.send('generation.queue', {'scope': 'cue'}, expect={'domain': cr.rev})
        self.assertTrue(cr.background)
        cr.fail_quiesce = True
        self.assertEqual(c.confirm('mode.request', {'target': 'performance'}).reason, 'CANNOT_QUIESCE')
        self.assertEqual(app.mode, Mode.CREATIVE)
        cr.fail_quiesce = False
        self.assertEqual(c.confirm('mode.request', {'target': 'performance'}).outcome, 'accepted')
        self.assertEqual((cr.background, cr.pending, cr.foreground), ([], [], None))
        self.assertEqual(player.plays, [])


class NavigationTests(unittest.TestCase):
    def test_navigation_through_the_protocol_never_starts_playback_and_is_ignored_while_playing(self):
        core, app, player = make_core()
        c = SimulatedController(core)
        c.connect()
        for op in ('cue.next', 'cue.next', 'cue.previous', 'cue.reset'):
            self.assertEqual(c.send(op).outcome, 'accepted', op)
        self.assertEqual((app.snapshot().position, player.plays), (1, []))
        app.execute('go')
        r = c.send('cue.next')
        self.assertEqual(r.reason, 'PLAYBACK_ACTIVE')
        self.assertEqual(app.snapshot().position, 1)

    def test_a_protocol_navigation_in_a_state_that_ignores_it_is_refused_visibly(self):
        core, app, player = make_core(cues=())   # EMPTY
        c = SimulatedController(core)
        c.connect()
        r = c.send('cue.next')
        self.assertEqual((r.outcome, r.reason), ('rejected', 'OPERATION_STATE_INVALID'))

    def test_the_expected_state_revision_guards_a_controller_view_that_went_stale(self):
        core, app, player = make_core(cues=('a.wav', 'b.wav', 'c.wav', 'd.wav', 'e.wav'))
        c = SimulatedController(core)
        c.connect()
        seen = c.snapshot['state_revision']
        app.execute('next')                                   # a physical navigation changes the state
        self.assertGreater(core.state_revision, seen)
        r = c.send('cue.next', expect={'state': seen})
        self.assertEqual(r.reason, 'REVISION_CONFLICT')
        self.assertEqual(app.snapshot().position, 2)          # the stale navigation did not move the cue again
        self.assertEqual(c.send('cue.next', expect={'state': core.state_revision}).outcome, 'accepted')
        self.assertEqual(c.send('cue.next').outcome, 'accepted')   # the revision is optional for navigation

    def test_state_revision_changes_with_state_and_not_with_heartbeats_or_requests_that_change_nothing(self):
        core, app, player = make_core()
        c = SimulatedController(core)
        c.connect()
        rev = core.state_revision
        core.snapshot(c.session)
        c.send('inspect.status')
        c.send('cue.go')
        self.assertEqual(core.state_revision, rev)
        app.execute('next')
        self.assertGreater(core.state_revision, rev)


if __name__ == '__main__':
    unittest.main()
