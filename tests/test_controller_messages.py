"""Logical message validation, bounds, reason codes and diagnostic hygiene (ADR 0023, A26, A29).

Everything is a SIMULATION of the logical protocol; no wire encoding or transport is exercised.
"""
import json
import math
import re
import unittest

from cue.controller import codes
from cue.controller.diagnostics import safe_text
from cue.controller.messages import (thaw, MAX_DEPTH, MAX_LIST, MAX_MAP, MAX_NODES, MAX_SIZE, MAX_STRING, PROTOCOL,
                                     Rejected, Request, measure, parse_request)
from cue.controller.operations import OPERATIONS
from tests.controllerrig import SimulatedController, SimulatedCreative, make_core


def good(**kw):
    m = {'protocol': PROTOCOL, 'version': 1, 'session': 's-1', 'request': 'r1', 'seq': 1, 'epoch': 0,
         'operation': 'cue.next', 'payload': {}}
    m.update(kw)
    return m


class EnvelopeTests(unittest.TestCase):
    def test_a_valid_envelope_becomes_an_immutable_request(self):
        r = parse_request(good(payload={'changes': {'logging.level': 'INFO'}}, expect={'state': 3}))
        self.assertIsInstance(r, Request)
        self.assertEqual((r.session, r.request, r.seq, r.epoch, r.operation), ('s-1', 'r1', 1, 0, 'cue.next'))
        with self.assertRaises(TypeError):
            r.payload['changes']['logging.level'] = 'DEBUG'
        with self.assertRaises(TypeError):
            r.expect['state'] = 4

    def test_the_request_is_a_defensive_copy_of_the_message(self):
        m = good(payload={'changes': {'logging.level': 'INFO'}})
        r = parse_request(m)
        m['payload']['changes']['logging.level'] = 'DEBUG'
        self.assertEqual(r.payload['changes']['logging.level'], 'INFO')

    def test_unsupported_version_is_distinct_from_malformed(self):
        for v in (0, 2, 99, -1):
            r = parse_request(good(version=v))
            self.assertEqual(r.reason, 'UNSUPPORTED_PROTOCOL_VERSION', v)
        # even a future envelope with fields this version does not know is "unsupported", not "malformed"
        r = parse_request(good(version=2, future_field=1))
        self.assertEqual(r.reason, 'UNSUPPORTED_PROTOCOL_VERSION')
        for v in ('1', 1.0, True, None, [1]):
            self.assertEqual(parse_request(good(version=v)).reason, 'MALFORMED_MESSAGE', v)

    def test_every_malformed_shape_is_a_rejection_with_a_stable_code_never_an_exception(self):
        samples = [None, 0, 1.5, 'x', b'x', [], [1], (), {}, {'protocol': PROTOCOL}, good(protocol='other'),
                   good(extra=1), good(seq=0), good(seq=-1), good(seq=True), good(seq='1'), good(seq=1.0),
                   good(epoch=-1), good(epoch=None), good(epoch=True), good(session='has space'),
                   good(session='../x'), good(request=''), good(request='a/b'), good(operation=''),
                   good(operation=5), good(payload=[]), good(payload='x'), good(expect=[]),
                   good(expect={'bogus': 1}), good(expect={'state': -1}), good(expect={'state': True}),
                   good(expect={'config': 'XYZ'}), good(confirmation='abc'), good(confirmation={}),
                   good(confirmation={'token': 5}), good(confirmation={'token': 'abc', 'x': 1}),
                   {1: 2}, {'protocol': object()}, good(session=object()), good(payload={1: 2}),
                   good(payload={'a': {1, 2}}), good(payload={'a': (1, 2)}), good(payload={'a': b'x'})]
        for s in samples:
            r = parse_request(s)
            self.assertIsInstance(r, Rejected, repr(s)[:60])
            self.assertIn(r.reason, codes.REASONS, repr(s)[:60])
            self.assertIn(r.reason, ('MALFORMED_MESSAGE', 'MESSAGE_LIMIT_EXCEEDED'), repr(s)[:60])

    def test_correlation_is_echoed_only_when_it_is_a_valid_identifier(self):
        r = parse_request(good(session='s-9', request='r-9', seq=7, extra=1))
        self.assertEqual((r.session, r.request, r.seq), ('s-9', 'r-9', 7))
        r = parse_request(good(session='<script>', request='\x00' * 5, seq='x', extra=1))
        self.assertEqual((r.session, r.request, r.seq), (None, None, None))


class BoundsTests(unittest.TestCase):
    def test_nan_infinity_and_oversized_numbers_are_refused(self):
        for bad in (float('nan'), float('inf'), -float('inf'), 2 ** 60, -(2 ** 60), 1e300):
            self.assertIsNotNone(measure(good(payload={'gain_db': bad})), bad)
            self.assertEqual(parse_request(good(payload={'gain_db': bad})).reason, 'MALFORMED_MESSAGE')

    def test_collection_string_depth_and_node_bounds(self):
        self.assertEqual(parse_request(good(payload={'job_ids': ['j'] * (MAX_LIST + 1)})).reason,
                         'MESSAGE_LIMIT_EXCEEDED')
        self.assertEqual(parse_request(good(payload={f'k{i}': 1 for i in range(MAX_MAP + 1)})).reason,
                         'MESSAGE_LIMIT_EXCEEDED')
        self.assertEqual(parse_request(good(payload={'name': 'x' * (MAX_STRING + 1)})).reason, 'MESSAGE_LIMIT_EXCEEDED')
        self.assertEqual(parse_request(good(payload={'k' * 65: 1})).reason, 'MESSAGE_LIMIT_EXCEEDED')
        deep = {'a': 1}
        for _ in range(MAX_DEPTH + 2):
            deep = {'a': deep}
        self.assertEqual(parse_request(good(payload=deep)).reason, 'MESSAGE_LIMIT_EXCEEDED')
        wide = {'a': [list(range(10)) for _ in range(15)]}
        self.assertEqual(measure(good(payload=wide)), 'MESSAGE_LIMIT_EXCEEDED')   # node budget
        self.assertGreater(15 * 10, MAX_NODES)
        self.assertEqual(parse_request(good(payload={'a': ['x' * 200] * 12})).reason, 'MESSAGE_LIMIT_EXCEEDED')
        self.assertGreater(12 * 200, MAX_SIZE)

    def test_cyclic_and_hostile_structures_terminate_with_a_rejection(self):
        a = {}
        a['self'] = a
        self.assertIsInstance(parse_request(good(payload=a)), Rejected)
        lst = []
        lst.append(lst)
        self.assertIsInstance(parse_request(good(payload={'x': lst})), Rejected)

        class Evil(dict):
            def items(self):
                raise RuntimeError('boom')
        self.assertIsInstance(parse_request(Evil()), Rejected)   # exact-type check: never iterated
        self.assertIsInstance(parse_request(good(payload=Evil())), Rejected)

    def test_a_huge_integer_does_not_cost_anything(self):
        self.assertEqual(parse_request(good(seq=10 ** 100000)).reason, 'MALFORMED_MESSAGE')

    def test_the_rejection_of_oversized_input_is_cheap_and_bounded_in_output(self):
        core, *_ = make_core()
        big = good(payload={'name': 'x' * 100000})
        r = core.submit(big)
        self.assertEqual(r.reason, 'MESSAGE_LIMIT_EXCEEDED')
        self.assertLess(len(json.dumps(r.to_message())), 1500)

    def test_every_response_is_a_plain_json_compatible_value(self):
        core, *_ = make_core()
        c = SimulatedController(core)
        c.connect()
        for op, pl in (('cue.next', {}), ('cue.go', {}), ('nope.x', {}), ('inspect.operations', {}),
                       ('draft.create', {'name': 'x'})):
            m = c.send(op, pl).to_message()
            json.loads(json.dumps(m, allow_nan=False))
        self.assertEqual(c.snapshot['protocol'], PROTOCOL)
        json.loads(json.dumps(thaw(c.snapshot), allow_nan=False))


class PayloadTests(unittest.TestCase):
    def setUp(self):
        self.core, self.app, _ = make_core()
        self.c = SimulatedController(self.core)
        self.c.connect()

    def reason(self, op, payload=None, **kw):
        return self.c.send(op, payload, **kw).reason

    def test_unknown_operations_are_refused_explicitly(self):
        for op in ('rm.all', 'shell.exec', 'file.read', 'adb.shell', 'midi.send', 'engine.set_param', 'x.y',
                   '../../etc/passwd', 'cue.GO', 'config.write_yaml', 'a' * 48):
            self.assertEqual(self.reason(op), 'UNKNOWN_OPERATION', op)

    def test_go_and_stop_exist_but_are_not_offered_to_controllers(self):
        self.assertEqual(self.reason('cue.go'), 'OPERATION_NOT_EXPOSED')
        self.assertEqual(self.reason('cue.stop'), 'OPERATION_NOT_EXPOSED')
        self.assertEqual(self.app.snapshot().state.value, 'ready')

    def test_arbitrary_command_path_and_filesystem_fields_are_not_part_of_any_payload(self):
        forbidden = {'command': 'rm -rf /', 'path': '/etc/passwd', 'executable': '/bin/sh', 'shell': 'sh',
                     'file': '/x', 'midi': [144, 60, 100], 'argv': ['a'], 'engine_param': 1, 'url': 'http://x'}
        for field, value in forbidden.items():
            for op in ('cue.next', 'layer.lock', 'config.stage', 'draft.create', 'audition.select_route'):
                self.assertEqual(self.reason(op, {field: value}), 'INVALID_PAYLOAD', (op, field))
        for op in OPERATIONS.values():
            names = set(op.required) | set(op.optional)
            self.assertFalse(names & set(forbidden), op.id)

    def test_typed_payload_rules(self):
        self.core.provider.rows = set()   # keep validation separate from capability
        bad = [('layer.set_gain', {'layer_id': 'l1', 'gain_db': 99}), ('layer.set_gain', {'layer_id': 'l1', 'gain_db': 'x'}),
               ('layer.set_gain', {'layer_id': 'l1', 'gain_db': True}), ('layer.set_placement', {'layer_id': 'l1', 'placement': 2}),
               ('layer.lock', {'layer_id': '../x'}), ('layer.lock', {'layer_id': 'a b'}), ('layer.lock', {}),
               ('layer.lock', {'layer_id': 5}), ('draft.create', {'name': ' padded '}), ('draft.create', {'name': ''}),
               ('draft.create', {'name': 'bell\x07'}), ('job.cancel_pending', {'job_ids': []}),
               ('job.cancel_pending', {'job_ids': ['a', 'a']}), ('job.cancel_pending', {'job_ids': 'a'}),
               ('generation.queue', {'scope': 'everything'}), ('generation.queue', {'scope': 'cue', 'foreground': 'yes'}),
               ('slot.reorder', {'session_id': 's', 'slot_id': 'x', 'position': -1}),
               ('mode.request', {'target': 'Creative'}), ('mode.request', {'target': 7}),
               ('config.stage', {'changes': {}}), ('config.stage', {'changes': {'a.b': {}}}),
               ('config.stage', {'changes': {'../x': 1}}), ('config.stage', {'changes': {'logging.level': float('nan')}})]
        for op, payload in bad:
            if any(isinstance(v, float) and not math.isfinite(v) for v in payload.get('changes', {}).values()):
                continue   # not even an envelope: measure() refuses it first (see BoundsTests)
            expect = {'domain': 1} if op.startswith('layer.') else {'config': 'a' * 16} if op.startswith('config.') else None
            self.assertEqual(self.reason(op, payload, expect=expect), 'INVALID_PAYLOAD', (op, payload))
        # a list nested under "changes" is deeper than the logical bound and never reaches payload validation
        self.assertEqual(self.reason('config.stage', {'changes': {'a.b': [1]}}, expect={'config': 'a' * 16}),
                         'MESSAGE_LIMIT_EXCEEDED')

    def test_invalid_payload_details_never_echo_controller_content(self):
        r = self.c.send('draft.create', {'name': 'SECRET-TOKEN-123\x00'})
        self.assertEqual(r.reason, 'INVALID_PAYLOAD')
        self.assertNotIn('SECRET', json.dumps(r.to_message()))
        r = self.c.send('cue.next', {'SECRET_FIELD': 1})
        self.assertNotIn('SECRET', json.dumps(r.to_message()))

    def test_expected_revisions_must_fit_the_operation(self):
        self.assertEqual(self.reason('cue.next', expect={'domain': 1}), 'INVALID_PAYLOAD')
        self.assertEqual(self.reason('cue.next', expect={'config': 'a' * 16}), 'INVALID_PAYLOAD')


class ReasonRegistryTests(unittest.TestCase):
    def test_codes_are_unique_stable_upper_snake_names_with_a_fixed_safe_meaning(self):
        for code, r in codes.REASONS.items():
            self.assertRegex(code, r'^[A-Z][A-Z0-9_]+$')
            self.assertEqual(r.code, code)
            self.assertTrue(r.meaning.endswith('.'))
            self.assertLess(len(r.meaning), 120)
            self.assertEqual(safe_text(r.meaning), r.meaning)
            self.assertIn(r.source, ('modes', 'matrix', 'protocol'))

    def test_the_required_categories_are_covered(self):
        need = ('UNSUPPORTED_PROTOCOL_VERSION', 'MALFORMED_MESSAGE', 'MESSAGE_LIMIT_EXCEEDED', 'UNKNOWN_OPERATION',
                'INVALID_PAYLOAD', 'UNAUTHORIZED', 'SESSION_INVALID', 'DUPLICATE_REQUEST', 'OUT_OF_ORDER_REQUEST',
                'STALE_EPOCH', 'MODE_NOT_ADMITTED', 'CAPABILITY_UNAVAILABLE', 'OPERATION_STATE_INVALID',
                'PLAYBACK_ACTIVE', 'NOT_IDLE', 'REVISION_CONFLICT', 'CONFIRMATION_REQUIRED', 'INVALID_CONFIGURATION',
                'CONFIG_APPLY_FAILED', 'STORAGE_ADMISSION_REFUSED', 'AUDITION_ROUTE_UNSAFE')
        for c in need:
            self.assertIn(c, codes.REASONS)

    def test_the_mode_mechanism_reasons_are_reused_not_renamed(self):
        import cue.modes as modes
        with open(modes.__file__, encoding='utf-8') as f:
            src = f.read()
        used = set(re.findall(r"Decision\(False, '([A-Z_]+)'", src)) | {'MODE_NOT_ADMITTED', 'COMMAND_NOT_ADMITTED'}
        self.assertTrue(used <= set(codes.REASONS), used - set(codes.REASONS))
        for c in used:
            self.assertEqual(codes.REASONS[c].source, 'modes')

    def test_every_code_the_operations_and_the_fakes_use_is_registered(self):
        from cue.controller.operations import ROWS
        for row in ROWS.values():
            for c in row.refusals:
                self.assertIn(c, codes.REASONS, (row.key, c))
        with open('tests/controllerrig.py', encoding='utf-8') as f:
            src = f.read()
        for c in re.findall(r"Handled\('rejected', '([A-Z_]+)'", src):
            self.assertIn(c, codes.REASONS)

    def test_an_unknown_code_has_a_safe_generic_meaning(self):
        self.assertEqual(codes.meaning('NOT_A_CODE'), codes.REASONS['INTERNAL_ERROR'].meaning)


class DiagnosticHygieneTests(unittest.TestCase):
    def test_paths_serials_and_credentials_are_removed(self):
        raw = ("cannot read /home/cue/.config/cue.yaml and C:\\Users\\x\\a.txt serial=ABC123 password: hunter2 "
               "token=abcdef /var/lib/cue/setlists/abc key=zz\x00\x07 end")
        out = safe_text(raw)
        for leak in ('/home', 'cue.yaml', 'C:\\', 'ABC123', 'hunter2', 'abcdef', '/var/lib', 'zz', '\x00', '\x07'):
            self.assertNotIn(leak, out)
        self.assertIn('<path>', out)
        self.assertIn('<redacted>', out)

    def test_text_is_bounded_single_line_and_total(self):
        self.assertEqual(len(safe_text('x' * 5000)), 160)
        self.assertEqual(safe_text('a\n\nb\tc'), 'a b c')
        self.assertEqual(safe_text(None), '')
        self.assertEqual(safe_text(b'bytes'), '')

    def test_oversized_and_malformed_requests_leak_nothing_in_any_answer(self):
        core, *_ = make_core()
        probes = [{'protocol': PROTOCOL, 'version': 1, 'session': 'S' * 500, 'request': '/etc/passwd'},
                  good(payload={'name': '/etc/shadow ' * 100}), good(operation='/bin/sh -c "id"'),
                  good(session='/root/.ssh/id_rsa'), 'serial=XYZ-99 password=hunter2', good(extra='/tmp/x')]
        for p in probes:
            text = json.dumps(core.submit(p).to_message())
            for leak in ('/etc', '/bin', '/root', '/tmp', 'hunter2', 'XYZ-99', 'shadow'):
                self.assertNotIn(leak, text)

    def test_a_rejected_configuration_never_publishes_a_path(self):
        # exercised end to end in test_controller_config (INVALID_CONFIGURATION); here only the sanitiser contract
        self.assertNotIn('/', safe_text('"setlist.source_directory" is not a directory: /srv/show/songs'))


if __name__ == '__main__':
    unittest.main()
