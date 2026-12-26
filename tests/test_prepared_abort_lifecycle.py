"""PR #24 final review F06/F07: unconfirmed termination is a lifecycle constraint that sequence replacement
cannot bypass, and identifiers must match the provisional pattern over the WHOLE string."""
import unittest

from cue.domain.manifest import ManifestError, load_manifest
from cue.domain.model import Asset, Build, ContentDigest, Library, id_violations, validate_build
from cue.domain.prepared import PreparedCueEngine, SimCue
from cue.domain.model import Termination
from cue.state import CueEngine, State
from tests.test_domain_manifest import valid_doc

F, O, L = Termination.FINITE, Termination.OPERATOR_ENDED, Termination.LEGACY
OTHER = (SimCue('x0', F), SimCue('x1', O))


def failed_abort(kind=O, from_starting=False):
    """GO, [started], STOP, STOP (hard abort requested), then the abort fails: ERROR, silence unconfirmed."""
    e = PreparedCueEngine((SimCue('c0', kind), SimCue('c1', F), SimCue('c2', F)))
    assert e.command('go') == 'play'
    g = e.generation
    if not from_starting:
        e.event('started', g)
    e.command('stop')
    assert e.command('stop') == 'abort'
    assert e.event('error', g, 'abort failed')
    return e, g


def snap(e):
    return (e.cues, e.index, e.state, e.generation, e.error, e.session, e.termination_unconfirmed)


class UnconfirmedTerminationLoadTests(unittest.TestCase):
    def test_load_is_refused_while_a_hard_abort_is_pending(self):
        for kind, starting in ((O, False), (F, False), (O, True), (F, True)):
            with self.subTest(kind=kind, starting=starting):
                e = PreparedCueEngine((SimCue('c0', kind), SimCue('c1', F)))
                e.command('go'); g = e.generation
                if not starting:
                    e.event('started', g)
                e.command('stop')
                self.assertEqual(e.command('stop'), 'abort')
                before = snap(e)
                self.assertFalse(e.load(OTHER))
                self.assertEqual(snap(e), before)
                self.assertTrue(e.event('aborted', g))
                self.assertTrue(e.load(OTHER))

    def test_load_is_refused_after_a_failed_abort_and_changes_nothing(self):
        for kind, starting in ((O, False), (F, False), (O, True), (F, True)):
            with self.subTest(kind=kind, starting=starting):
                e, g = failed_abort(kind, starting)
                before = snap(e)
                self.assertEqual((e.state, e.index, e.error), (State.ERROR, 0, 'abort failed'))
                self.assertFalse(e.load(OTHER))
                self.assertEqual(snap(e), before)

    def test_unconfirmed_silence_is_visible_to_callers_and_error_is_not_safe_idleness(self):
        e, g = failed_abort()
        self.assertEqual(e.state, State.ERROR)
        self.assertTrue(e.termination_unconfirmed)
        self.assertFalse(e.safe_to_replace)
        self.assertEqual(e.session, g)            # the instance that still owes an acknowledgement
        e.event('aborted', g)
        self.assertFalse(e.termination_unconfirmed)
        self.assertTrue(e.safe_to_replace)
        self.assertIsNone(e.session)
        idle = PreparedCueEngine((SimCue('c', F),))
        self.assertTrue(idle.safe_to_replace and not idle.termination_unconfirmed)

    def test_repeated_loads_cannot_clear_the_condition(self):
        e, g = failed_abort()
        before = snap(e)
        for _ in range(5):
            self.assertFalse(e.load(OTHER))
            self.assertFalse(e.load((SimCue('y', F),)))
        self.assertEqual(snap(e), before)

    def test_go_navigation_reset_and_stop_stay_refused_after_rejected_loads(self):
        e, g = failed_abort()
        e.load(OTHER)
        before = snap(e)
        for c in ('go', 'next', 'previous', 'reset', 'stop'):
            self.assertIsNone(e.command(c), c)
        self.assertEqual(snap(e), before)

    def test_other_events_cannot_clear_the_outstanding_condition(self):
        e, g = failed_abort()
        before = snap(e)
        for ev in ('released', 'stopped', 'ended', 'started', 'error'):
            self.assertFalse(e.event(ev, g), ev)
        self.assertEqual(snap(e), before)

    def test_stale_or_unrelated_acknowledgements_cannot_unlock_the_engine(self):
        e, g = failed_abort()
        before = snap(e)
        for bad in (g - 1, g + 1, 0, 999):
            self.assertFalse(e.event('aborted', bad), bad)
        self.assertEqual(snap(e), before)
        self.assertFalse(e.load(OTHER))

    def test_a_late_valid_acknowledgement_is_accepted_after_rejected_loads(self):
        e, g = failed_abort()
        e.load(OTHER); e.load(OTHER)
        self.assertTrue(e.event('aborted', g))
        self.assertEqual((e.state, e.index, e.error), (State.ERROR, 0, 'abort failed'))   # still ERROR
        self.assertIsNone(e.command('go'))                                                  # not READY, no playback

    def test_recovery_after_confirmation_then_ordinary_load_and_a_fresh_instance(self):
        e, g = failed_abort()
        e.load(OTHER)
        e.event('aborted', g)
        e.command('stop')                                    # the ordinary error acknowledgement re-arms the same cue
        self.assertEqual((e.state, e.index, e.error), (State.READY, 0, None))
        self.assertTrue(e.load(OTHER))                       # and an idle load follows the ordinary rules
        self.assertEqual(([c.cue_id for c in e.cues], e.state, e.index), (['x0', 'x1'], State.READY, 0))
        self.assertEqual(e.command('go'), 'play')
        g2 = e.generation
        self.assertGreater(g2, g)
        e.event('started', g2)
        for name in ('aborted', 'released', 'stopped', 'ended', 'error', 'started'):
            self.assertFalse(e.event(name, g), name)         # the original instance is fenced out
        self.assertEqual((e.state, e.index, e.session), (State.PLAYING, 0, g2))

    def test_loading_from_a_confirmed_error_is_allowed_by_the_ordinary_rules(self):
        e, g = failed_abort()
        e.event('aborted', g)
        self.assertTrue(e.load(OTHER))
        self.assertEqual((e.state, e.index), (State.READY, 0))
        self.assertFalse(e.termination_unconfirmed)

    def test_a_late_ack_after_a_replacement_cannot_occur_because_replacement_was_refused(self):
        e, g = failed_abort()
        e.load(OTHER)
        self.assertEqual(e.generation, g)
        self.assertTrue(e.event('aborted', g))

    def test_ordinary_idle_loading_is_unchanged(self):
        e = PreparedCueEngine((SimCue('c', F),))
        gen = e.generation
        self.assertTrue(e.load(OTHER))
        self.assertEqual((e.state, e.index, e.generation), (State.READY, 0, gen + 1))
        self.assertFalse(e.load(()))
        e.command('go')
        self.assertFalse(e.load(OTHER))                      # active: still refused
        self.assertFalse(PreparedCueEngine(()).load(()))

    def test_an_ordinary_error_is_not_an_unconfirmed_termination(self):
        e = PreparedCueEngine((SimCue('c', F), SimCue('d', F)))
        e.command('go'); g = e.generation
        e.event('error', g, 'start failed')
        self.assertFalse(e.termination_unconfirmed)
        self.assertTrue(e.load(OTHER))                       # legacy-compatible: errors outside an abort stay loadable

    def test_legacy_kind_never_enters_the_unconfirmed_condition(self):
        e = PreparedCueEngine((SimCue('c', L),))
        e.command('go'); g = e.generation; e.event('started', g)
        e.command('stop')
        self.assertIsNone(e.command('stop'))
        self.assertFalse(e.termination_unconfirmed)
        ref = CueEngine(); ref.load(('c',)); ref.command('go'); ref.event('started', ref.generation); ref.command('stop')
        self.assertEqual((e.state, e.session), (ref.state, ref.session))


class IdentifierStrictnessTests(unittest.TestCase):
    def codes(self, v):
        return [x.code for x in id_violations(v, 'p', 'x')]

    def test_valid_identifiers_remain_accepted(self):
        for ok in ('a', 'A1', 'valid-id', 'legacy-song:' + 'a' * 64 + ':1', 'x.y_z', '9', 'a' * 128):
            self.assertEqual(self.codes(ok), [], ok)

    def test_any_newline_return_or_whitespace_is_rejected(self):
        for bad in ('valid-id\n', '\nvalid-id', 'val\nid', 'valid-id\r', 'valid-id\r\n', 'valid-id ', ' valid-id', 'val id',
                    'valid-id\t', 'valid-id\x00', 'valid-id '):
            self.assertEqual(self.codes(bad), ['INVALID_ID'], repr(bad))

    def test_empty_and_missing_keep_their_behaviour_and_length_bounds_hold(self):
        self.assertEqual(self.codes(''), ['MISSING_ID'])
        self.assertEqual(self.codes(None), ['MISSING_ID'])
        self.assertEqual(self.codes('a' * 129), ['INVALID_ID'])
        self.assertEqual(self.codes('a' * 128 + '\n'), ['INVALID_ID'])
        self.assertEqual(self.codes('-a'), ['INVALID_ID'])

    def test_digest_values_must_also_match_in_full(self):
        self.assertFalse(ContentDigest('sha256', '1' * 63 + '\n').is_valid())
        self.assertTrue(ContentDigest('sha256', '1' * 64).is_valid())

    def test_manifest_loading_applies_the_same_boundary_everywhere(self):
        paths = [('assets', 0, 'id'), ('songs', 0, 'id'), ('songs', 0, 'published', 0, 'revision'),
                 ('songs', 0, 'published', 0, 'cues', 0, 'id'), ('songs', 0, 'published', 0, 'cues', 0, 'layers', 0, 'id'),
                 ('songs', 0, 'published', 0, 'cues', 0, 'layers', 0, 'asset'),
                 ('setlists', 0, 'id'), ('setlists', 0, 'songs', 0, 'song'), ('builds', 0, 'id'), ('builds', 0, 'setlist'),
                 ('builds', 0, 'entries', 0, 'song'), ('builds', 0, 'entries', 0, 'revision')]
        for path in paths:
            for suffix in ('\n', '\r', ' '):
                d = valid_doc()
                node = d
                for p in path[:-1]:
                    node = node[p]
                node[path[-1]] = str(node[path[-1]]) + suffix
                with self.subTest(path=path, suffix=repr(suffix)):
                    with self.assertRaises(ManifestError):
                        load_manifest(d)

    def test_build_validation_rejects_a_newline_identity(self):
        b = load_manifest(valid_doc()).builds[0]
        import dataclasses
        for field in ('build_id', 'setlist_id'):
            bad = dataclasses.replace(b, **{field: getattr(b, field) + '\n'})
            self.assertIn('INVALID_ID', [v.code for v in validate_build(bad)])


if __name__ == '__main__':
    unittest.main()
