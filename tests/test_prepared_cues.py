"""V1 milestone: ADR 0018 termination and advancement semantics for prepared cues, as a deterministic
SIMULATED state-transition contract. Release execution is simulated by events; no audio, scheduler or
player is involved, and the deployed CueEngine is not changed (legacy equivalence is proved below)."""
import itertools
import unittest

from cue.domain.model import Asset, ContentDigest, Cue, Extent, Layer, Library, Setlist, Termination
from cue.domain.prepared import PreparedCueEngine, SimCue, sequence_from_build
from cue.modes import Mode, ModeState
from cue.state import CueEngine, State

L, F, O = Termination.LEGACY, Termination.FINITE, Termination.OPERATOR_ENDED


def engine(*terms):
    return PreparedCueEngine(tuple(SimCue(f'c{i}', t) for i, t in enumerate(terms)))


def go(e):
    """GO and report the instance the player would be told about."""
    assert e.command('go') == 'play'
    return e.generation


class NaturalCompletionTests(unittest.TestCase):
    def test_a_finite_prepared_cue_completes_and_arms_the_next_without_playing(self):
        e = engine(F, F)
        g = go(e)
        self.assertTrue(e.event('started', g))
        self.assertEqual(e.state, State.PLAYING)
        self.assertTrue(e.event('ended', g))
        self.assertEqual((e.state, e.index), (State.READY, 1))
        self.assertIsNone(e.session)    # nothing is playing

    def test_the_final_cue_completes_the_set_and_never_wraps(self):
        e = engine(F, F)
        for _ in range(2):
            g = go(e)
            e.event('started', g)
            e.event('ended', g)
        self.assertEqual((e.state, e.index), (State.COMPLETE, 1))
        self.assertIsNone(e.command('go'))
        self.assertIsNone(e.command('next'))
        self.assertEqual(e.state, State.COMPLETE)
        e.command('previous')
        self.assertEqual((e.state, e.index), (State.READY, 1))     # PREVIOUS from COMPLETE arms the final cue

    def test_a_natural_end_is_only_valid_while_playing(self):
        e = engine(F, F)
        g = go(e)
        self.assertFalse(e.event('ended', g))    # still STARTING
        self.assertEqual((e.state, e.index), (State.STARTING, 0))


class StopSemanticsTests(unittest.TestCase):
    def test_early_stop_of_a_finite_prepared_cue_rearms_it(self):
        e = engine(F, F)
        g = go(e)
        e.event('started', g)
        self.assertEqual(e.command('stop'), 'stop')
        self.assertEqual(e.state, State.STOPPING)
        self.assertTrue(e.event('stopped', g))
        self.assertEqual((e.state, e.index), (State.READY, 0))

    def test_stop_of_an_operator_ended_cue_requests_the_release_and_advances_only_after_it(self):
        e = engine(O, F)
        g = go(e)
        e.event('started', g)
        self.assertEqual(e.command('stop'), 'release')
        self.assertEqual((e.state, e.index), (State.STOPPING, 0))     # the cursor has not moved
        self.assertFalse(e.event('ended', g))                          # not a release acknowledgement
        self.assertFalse(e.event('stopped', g))                        # nor a re-arm
        self.assertEqual((e.state, e.index), (State.STOPPING, 0))
        self.assertTrue(e.event('released', g))
        self.assertEqual((e.state, e.index), (State.READY, 1))         # next cue armed, not playing
        self.assertIsNone(e.session)

    def test_releasing_the_final_operator_ended_cue_completes_the_set(self):
        e = engine(O)
        g = go(e)
        e.event('started', g)
        e.command('stop')
        e.event('released', g)
        self.assertEqual((e.state, e.index), (State.COMPLETE, 0))

    def hard_abort(self, *terms):
        e = engine(*terms)
        g = go(e)
        e.event('started', g)
        e.command('stop')
        self.assertEqual(e.command('stop'), 'abort')
        return e, g

    def test_a_second_stop_during_stopping_requests_a_hard_abort_without_claiming_termination(self):
        for terms in ((O, F), (F, F)):
            with self.subTest(terms):
                e, g = self.hard_abort(*terms)
                self.assertEqual((e.state, e.index), (State.STOPPING, 0))    # termination is not yet confirmed
                self.assertEqual(e.session, g)                                # the instance is still the one to confirm
                self.assertIsNone(e.command('stop'))                          # a third STOP changes nothing

    def test_go_and_navigation_are_refused_until_the_abort_is_acknowledged(self):
        e, g = self.hard_abort(O, F, F)
        before = (e.state, e.index, e.generation)
        for c in ('go', 'next', 'previous', 'reset', 'stop'):
            self.assertIsNone(e.command(c), c)
        self.assertEqual((e.state, e.index, e.generation), before)

    def test_the_acknowledgement_rearms_the_interrupted_cue_and_only_then_may_go_start(self):
        for terms in ((O, F), (F, F)):
            e, g = self.hard_abort(*terms)
            self.assertTrue(e.event('aborted', g))
            self.assertEqual((e.state, e.index, e.session), (State.READY, 0, None))
            self.assertEqual(e.command('go'), 'play')
            self.assertGreater(e.generation, g)

    def test_delayed_release_stop_or_completion_cannot_advance_after_an_abort_request(self):
        for terms in ((O, F), (F, F)):
            e, g = self.hard_abort(*terms)
            for late in ('released', 'stopped', 'ended', 'started'):
                self.assertFalse(e.event(late, g), late)
            self.assertEqual((e.state, e.index), (State.STOPPING, 0))
            e.event('aborted', g)
            self.assertEqual((e.state, e.index), (State.READY, 0))     # re-armed, never advanced

    def test_a_repeated_acknowledgement_is_harmless_including_after_a_new_go(self):
        e, g = self.hard_abort(O, F)
        self.assertTrue(e.event('aborted', g))
        self.assertFalse(e.event('aborted', g))
        g2 = go(e)
        e.event('started', g2)
        self.assertFalse(e.event('aborted', g))
        self.assertFalse(e.event('released', g))
        self.assertEqual((e.state, e.index, e.session), (State.PLAYING, 0, g2))

    def test_a_failed_abort_is_an_explicit_error_never_ready_and_never_an_advance(self):
        e, g = self.hard_abort(O, F)
        self.assertTrue(e.event('error', g, 'abort failed'))
        self.assertEqual((e.state, e.index, e.error), (State.ERROR, 0, 'abort failed'))
        for c in ('go', 'stop', 'next', 'previous', 'reset'):       # silence is unconfirmed: nothing may re-arm
            self.assertIsNone(e.command(c), c)
        self.assertEqual((e.state, e.index), (State.ERROR, 0))
        self.assertFalse(e.event('released', g))
        self.assertTrue(e.event('aborted', g))                        # late confirmation: the operator may now acknowledge
        self.assertEqual(e.state, State.ERROR)
        e.command('stop')
        self.assertEqual((e.state, e.index, e.error), (State.READY, 0, None))

    def test_obsolete_events_cannot_affect_the_instance_started_after_confirmation(self):
        e, g1 = self.hard_abort(O, F)
        e.event('aborted', g1)
        g2 = go(e)
        e.event('started', g2)
        for name in ('ended', 'stopped', 'error', 'released', 'aborted'):
            self.assertFalse(e.event(name, g1), name)
        self.assertEqual((e.state, e.index), (State.PLAYING, 0))

    def test_ordinary_release_and_natural_completion_are_unchanged(self):
        e = engine(O, F)
        g = go(e); e.event('started', g)
        self.assertEqual(e.command('stop'), 'release')
        self.assertFalse(e.event('aborted', g))
        self.assertTrue(e.event('released', g))
        self.assertEqual((e.state, e.index), (State.READY, 1))

    def test_an_abort_requested_during_starting_is_acknowledged_the_same_way(self):
        e = engine(F, F)
        g = go(e)
        e.command('stop')
        self.assertEqual(e.command('stop'), 'abort')
        self.assertIsNone(e.command('go'))
        e.event('aborted', g)
        self.assertEqual((e.state, e.index), (State.READY, 0))

    def test_stop_is_a_no_op_when_nothing_plays(self):
        e = engine(O, F)
        self.assertIsNone(e.command('stop'))
        self.assertEqual((e.state, e.index), (State.READY, 0))

    def test_an_indefinite_cue_never_ends_naturally(self):
        e = engine(O, F)
        g = go(e)
        e.event('started', g)
        self.assertFalse(e.event('ended', g))
        self.assertEqual((e.state, e.index), (State.PLAYING, 0))

    def test_legacy_cues_keep_the_legacy_stopping_behaviour(self):
        e = engine(L, L)
        g = go(e)
        e.event('started', g)
        self.assertEqual(e.command('stop'), 'stop')
        self.assertIsNone(e.command('stop'))                 # ignored: no hard abort for raw USB cues
        self.assertEqual(e.state, State.STOPPING)
        self.assertFalse(e.event('released', g))
        self.assertTrue(e.event('stopped', g))
        self.assertEqual((e.state, e.index), (State.READY, 0))

    def test_each_cue_follows_its_own_policy_in_a_mixed_sequence(self):
        e = engine(L, O, F)
        g = go(e); e.event('started', g); e.event('ended', g)
        g = go(e); e.event('started', g)
        self.assertEqual(e.command('stop'), 'release')
        e.event('released', g)
        self.assertEqual(e.index, 2)
        g = go(e); e.event('started', g)
        self.assertEqual(e.command('stop'), 'stop')
        self.assertEqual(e.command('stop'), 'abort')
        self.assertTrue(e.event('aborted', g))
        self.assertEqual((e.state, e.index), (State.READY, 2))


class FailureTests(unittest.TestCase):
    def test_a_failed_start_is_an_error_not_a_completion_and_does_not_advance(self):
        e = engine(F, F)
        g = go(e)
        self.assertTrue(e.event('error', g, 'cannot start'))
        self.assertEqual((e.state, e.index, e.error), (State.ERROR, 0, 'cannot start'))
        self.assertFalse(e.event('started', g))
        self.assertFalse(e.event('ended', g))
        self.assertIsNone(e.command('go'))                    # no implicit retry
        self.assertEqual(e.state, State.ERROR)

    def test_a_runtime_failure_while_playing_never_advances(self):
        for terms in ((F, F), (O, F)):
            e = engine(*terms)
            g = go(e); e.event('started', g)
            e.event('error', g, 'device lost')
            self.assertEqual((e.state, e.index), (State.ERROR, 0))

    def test_a_failed_release_fails_safe_to_silence_without_advancing(self):
        e = engine(O, F)
        g = go(e); e.event('started', g)
        e.command('stop')
        self.assertTrue(e.event('error', g, 'release failed'))
        self.assertEqual((e.state, e.index, e.error), (State.ERROR, 0, 'release failed'))
        self.assertIsNone(e.session)
        self.assertFalse(e.event('released', g))              # a late release does not rescue the failure

    def test_stop_acknowledges_an_error_and_rearms_the_same_cue(self):
        e = engine(O, F)
        g = go(e); e.event('started', g); e.event('error', g, 'x')
        e.command('stop')
        self.assertEqual((e.state, e.index, e.error), (State.READY, 0, None))

    def test_navigation_clears_an_error_and_never_plays(self):
        e = engine(F, F)
        g = go(e); e.event('error', g)
        self.assertIsNone(e.command('next'))
        self.assertEqual((e.state, e.index, e.error), (State.READY, 1, None))


class OrderingTests(unittest.TestCase):
    def test_go_followed_immediately_by_stop(self):
        for t in (F, O):
            e = engine(t, F)
            g = go(e)
            self.assertEqual(e.command('stop'), 'stop')       # nothing to release before it started
            self.assertEqual(e.state, State.STOPPING)
            self.assertFalse(e.event('started', g))           # the late start report is ignored
            self.assertTrue(e.event('stopped', g))
            self.assertEqual((e.state, e.index), (State.READY, 0))

    def test_stop_racing_natural_completion_either_order(self):
        e = engine(F, F)
        g = go(e); e.event('started', g)
        e.command('stop')
        self.assertFalse(e.event('ended', g))                  # STOP won: the completion is not applied
        e.event('stopped', g)
        self.assertEqual((e.state, e.index), (State.READY, 0))
        e = engine(F, F)
        g = go(e); e.event('started', g)
        e.event('ended', g)                                    # completion won
        self.assertIsNone(e.command('stop'))                   # STOP is now a no-op on the armed next cue
        self.assertEqual((e.state, e.index), (State.READY, 1))

    def test_repeated_go_starts_one_cue(self):
        e = engine(F, F)
        g = go(e)
        for _ in range(5):
            self.assertIsNone(e.command('go'))
        self.assertEqual(e.generation, g)
        e.event('started', g)
        self.assertIsNone(e.command('go'))
        e.command('stop')
        self.assertIsNone(e.command('go'))                     # ignored while STOPPING; nothing queued
        e.event('stopped', g)
        self.assertEqual(e.state, State.READY)                 # the ignored GOs were not replayed
        self.assertEqual(e.generation, g)

    def test_navigation_racing_playback_start_is_ignored(self):
        e = engine(F, F, F)
        g = go(e)
        for c in ('next', 'previous', 'reset'):
            self.assertIsNone(e.command(c))
        self.assertEqual((e.state, e.index), (State.STARTING, 0))
        e.event('started', g)
        for c in ('next', 'previous', 'reset'):
            self.assertIsNone(e.command(c))
        self.assertEqual((e.state, e.index), (State.PLAYING, 0))

    def test_idle_navigation_moves_one_step_and_never_plays_or_wraps(self):
        e = engine(F, F)
        self.assertIsNone(e.command('previous')); self.assertEqual(e.index, 0)
        self.assertIsNone(e.command('next')); self.assertEqual(e.index, 1)
        self.assertIsNone(e.command('next')); self.assertEqual(e.index, 1)
        self.assertIsNone(e.command('reset')); self.assertEqual(e.index, 0)
        self.assertEqual(e.state, State.READY)

    def test_duplicate_and_delayed_completions_apply_once(self):
        e = engine(F, F, F)
        g = go(e); e.event('started', g)
        self.assertTrue(e.event('ended', g))
        self.assertFalse(e.event('ended', g))
        self.assertFalse(e.event('ended', g))
        self.assertEqual(e.index, 1)
        e = engine(O, F, F)
        g = go(e); e.event('started', g); e.command('stop')
        self.assertTrue(e.event('released', g))
        self.assertFalse(e.event('released', g))
        self.assertEqual(e.index, 1)

    def test_a_completion_from_an_older_instance_never_affects_a_newer_cue(self):
        e = engine(F, F)
        g1 = go(e); e.event('started', g1); e.command('stop'); e.event('stopped', g1)
        g2 = go(e)
        self.assertGreater(g2, g1)
        e.event('started', g2)
        for name in ('ended', 'stopped', 'error', 'released'):
            self.assertFalse(e.event(name, g1), name)
        self.assertEqual((e.state, e.index), (State.PLAYING, 0))
        self.assertTrue(e.event('ended', g2))
        self.assertEqual(e.index, 1)

    def test_a_load_invalidates_every_outstanding_instance(self):
        e = engine(F)
        g = go(e); e.event('started', g); e.command('stop')
        e.event('stopped', g)
        self.assertTrue(e.load((SimCue('x', F),)))
        self.assertFalse(e.event('stopped', g))
        self.assertFalse(e.event('ended', g))
        self.assertEqual((e.state, e.index), (State.READY, 0))

    def test_load_is_refused_while_active_and_for_an_empty_sequence(self):
        e = engine(F)
        go(e)
        self.assertFalse(e.load((SimCue('x', F),)))
        self.assertFalse(PreparedCueEngine(()).load(()))
        self.assertEqual(PreparedCueEngine(()).state, State.EMPTY)

    def test_stale_epoch_commands_never_reach_the_engine(self):
        modes = ModeState(enabled=tuple(Mode))
        e = engine(F, F)

        def press(cmd, edge_epoch):
            adm = modes.admit(cmd, edge_epoch=edge_epoch)
            return e.command(cmd) if adm.accepted else adm.reason
        held, generation = modes.epoch, e.generation
        modes.request(Mode.CREATIVE, audio_active=False)
        modes.request(Mode.PERFORMANCE, audio_active=False, quiesce_creative=lambda: True)
        self.assertEqual(press('go', held), 'STALE_EPOCH')
        self.assertEqual((e.state, e.generation), (State.READY, generation))
        self.assertEqual(press('go', modes.epoch), 'play')

    def test_no_audio_intent_is_ever_returned_for_idle_commands(self):
        e = engine(F, O, L)
        for c in ('next', 'previous', 'reset', 'stop', 'next'):
            self.assertIsNone(e.command(c))


class BuildSequenceTests(unittest.TestCase):
    def test_the_sequence_follows_setlist_song_order_then_explicit_cue_order(self):
        def cue(cid, term=F, ext=Extent.FINITE):
            return Cue(cid, cid.upper(), term, (Layer(f'l-{cid}', 'a1', 'A', ext),))
        lib = (Library().with_asset(Asset('a1', 'x.wav', ContentDigest('sha256', '1' * 64)))
               .create_draft('s1', 'One', (cue('c1'), cue('c2', O, Extent.INDEFINITE))).publish_draft('s1', 'r1')
               .create_draft('s2', 'Two', (cue('c3'),)).publish_draft('s2', 'r1')
               .create_draft('s3', 'Empty').publish_draft('s3', 'r1')
               .with_setlist(Setlist('set', 'Show', ('s2', 's3', 's1'))))
        seq = sequence_from_build(lib.resolve('set', 'b1'))
        self.assertEqual([(c.cue_id, c.termination) for c in seq], [('c3', F), ('c1', F), ('c2', O)])


class LegacyEquivalenceTests(unittest.TestCase):
    """Exhaustive differential test against the deployed CueEngine.

    Every command and event sequence up to the depth below is applied to both engines. A legacy-kind
    simulation must be indistinguishable from CueEngine; a finite prepared cue may differ only through
    the second STOP during STOPPING (ADR 0018)."""
    COMMANDS = ('go', 'stop', 'next', 'previous', 'reset')
    EVENTS = ('started', 'ended', 'stopped', 'error')
    DEPTH = 5

    def alphabet(self):
        a = [('c', c) for c in self.COMMANDS]
        a += [('e', n, 'cur') for n in self.EVENTS] + [('e', n, 'old') for n in self.EVENTS]
        return a

    def run_sequences(self, kind, n_cues, allow_abort_difference):
        diffs = self.executed = 0
        for seq in itertools.chain.from_iterable(
                itertools.product(self.alphabet(), repeat=d) for d in range(1, self.DEPTH + 1)):
            self.executed += 1
            ref = CueEngine()
            ref.load(tuple(f'c{i}' for i in range(n_cues)))
            sim = PreparedCueEngine(tuple(SimCue(f'c{i}', kind) for i in range(n_cues)))
            for step in seq:
                if step[0] == 'c':
                    if step[1] == 'stop' and allow_abort_difference and sim.state == State.STOPPING:
                        diffs += 1
                        break   # the one sanctioned difference; the sequences are no longer comparable
                    same = ref.command(step[1]) == sim.command(step[1])
                else:
                    g = ref.generation if step[2] == 'cur' else ref.generation - 1
                    same = ref.event(step[1], g) == sim.event(step[1], g)
                if not same or (ref.state, ref.index, ref.error, ref.generation) != (
                        sim.state, sim.index, sim.error, sim.generation):
                    self.fail(f'diverged at {step} of {seq}: {ref} vs {sim.state} {sim.index}')
        return diffs

    def test_legacy_kind_is_identical_to_the_deployed_engine_for_every_sequence(self):
        self.run_sequences(L, 3, allow_abort_difference=False)

    def test_a_finite_prepared_cue_differs_only_by_the_hard_abort_on_a_second_stop(self):
        self.assertGreater(self.run_sequences(F, 3, allow_abort_difference=True), 0)


if __name__ == '__main__':
    unittest.main()
