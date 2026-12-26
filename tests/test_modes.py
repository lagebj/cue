"""V1 milestone: the operating-mode mechanism of ADR 0016 (identity, central admission, control epoch,
idle-only transitions, quiescence). PERFORMANCE is the only enabled mode of the deployed appliance;
CREATIVE and MANAGEMENT are exercised here only on simulated, explicitly enabled instances."""
import unittest

from cue.app import COMMANDS, CueApp
from cue.modes import Mode, ModeState, PERFORMANCE_COMMANDS
from cue.setlist import Cue, Discovery
from cue.state import State


def all_modes() -> ModeState:
    return ModeState(enabled=tuple(Mode))


class BootTests(unittest.TestCase):
    def test_every_start_is_performance_epoch_zero(self):
        for ms in (ModeState(), all_modes()):
            self.assertIs(ms.mode, Mode.PERFORMANCE)
            self.assertEqual(ms.epoch, 0)

    def test_there_is_no_way_to_construct_a_non_performance_start(self):
        with self.assertRaises(TypeError):
            ModeState(mode=Mode.CREATIVE)   # no restore of a previous mode: boot and recovery are PERFORMANCE
        with self.assertRaises(ValueError):
            ModeState(enabled=(Mode.CREATIVE,))   # PERFORMANCE must always be enabled

    def test_only_performance_is_enabled_by_default(self):
        ms = ModeState()
        self.assertEqual(ms.enabled, (Mode.PERFORMANCE,))
        for target in (Mode.CREATIVE, Mode.MANAGEMENT):
            r = ms.request(target, audio_active=False)
            self.assertFalse(r.accepted)
            self.assertEqual(r.reason, 'MODE_NOT_ENABLED')
        self.assertEqual((ms.mode, ms.epoch), (Mode.PERFORMANCE, 0))


class TransitionTests(unittest.TestCase):
    def test_idle_transition_changes_mode_and_increments_the_epoch(self):
        ms = all_modes()
        self.assertTrue(ms.request(Mode.CREATIVE, audio_active=False).accepted)
        self.assertEqual((ms.mode, ms.epoch), (Mode.CREATIVE, 1))
        self.assertTrue(ms.request(Mode.MANAGEMENT, audio_active=False).accepted)
        self.assertEqual((ms.mode, ms.epoch), (Mode.MANAGEMENT, 2))

    def test_a_transition_is_refused_while_any_audio_is_active_and_changes_nothing(self):
        ms = all_modes()
        r = ms.request(Mode.CREATIVE, audio_active=True)
        self.assertEqual((r.accepted, r.reason), (False, 'AUDIO_ACTIVE'))
        self.assertEqual((ms.mode, ms.epoch), (Mode.PERFORMANCE, 0))

    def test_unknown_audio_state_is_refused_not_assumed_idle(self):
        ms = all_modes()
        self.assertEqual(ms.request(Mode.CREATIVE, audio_active=None).reason, 'AUDIO_ACTIVE')
        self.assertEqual(ms.epoch, 0)

    def test_requesting_the_current_mode_changes_nothing(self):
        ms = ModeState()
        r = ms.request(Mode.PERFORMANCE, audio_active=False)
        self.assertEqual((r.accepted, r.reason), (False, 'ALREADY_IN_MODE'))
        self.assertEqual(ms.epoch, 0)

    def test_entering_performance_requires_creative_work_to_be_cancelled_and_joined(self):
        ms = all_modes()
        ms.request(Mode.CREATIVE, audio_active=False)
        calls = []

        def stuck():
            calls.append('stuck')
            return False
        r = ms.request(Mode.PERFORMANCE, audio_active=False, quiesce_creative=stuck)
        self.assertEqual((r.accepted, r.reason), (False, 'CANNOT_QUIESCE'))
        self.assertEqual((ms.mode, ms.epoch, calls), (Mode.CREATIVE, 1, ['stuck']))

        def joined():
            calls.append('joined')
            return True
        self.assertTrue(ms.request(Mode.PERFORMANCE, audio_active=False, quiesce_creative=joined).accepted)
        self.assertEqual((ms.mode, ms.epoch), (Mode.PERFORMANCE, 2))

    def test_a_failing_quiescence_hook_refuses_the_transition(self):
        ms = all_modes()
        ms.request(Mode.MANAGEMENT, audio_active=False)

        def boom():
            raise RuntimeError('worker did not join')
        r = ms.request(Mode.PERFORMANCE, audio_active=False, quiesce_creative=boom)
        self.assertEqual((r.accepted, r.reason), (False, 'CANNOT_QUIESCE'))
        self.assertEqual(ms.mode, Mode.MANAGEMENT)

    def test_entering_performance_without_a_quiescence_report_is_refused(self):
        ms = all_modes()
        ms.request(Mode.CREATIVE, audio_active=False)
        r = ms.request(Mode.PERFORMANCE, audio_active=False)    # nothing attests that creative work ended
        self.assertEqual(r.reason, 'CANNOT_QUIESCE')

    def test_a_refused_transition_never_arms_uncertainly_and_audio_check_precedes_quiescence(self):
        ms = all_modes()
        ms.request(Mode.CREATIVE, audio_active=False)
        called = []
        r = ms.request(Mode.PERFORMANCE, audio_active=True, quiesce_creative=lambda: called.append(1) or True)
        self.assertEqual(r.reason, 'AUDIO_ACTIVE')
        self.assertEqual(called, [])


class ModeBoundaryTests(unittest.TestCase):
    """F04: mode values are normalised to Mode before any rule runs; the quiescence rule cannot be bypassed."""

    def in_creative(self):
        ms = all_modes()
        self.assertTrue(ms.request(Mode.CREATIVE, audio_active=False).accepted)
        return ms

    def test_returning_to_performance_without_quiescence_is_refused_for_enum_and_string(self):
        for target in (Mode.PERFORMANCE, 'performance'):
            ms = self.in_creative()
            r = ms.request(target, audio_active=False)
            self.assertEqual((r.accepted, r.reason), (False, 'CANNOT_QUIESCE'), target)
            self.assertEqual((ms.mode, ms.epoch), (Mode.CREATIVE, 1))

    def test_a_string_target_behaves_exactly_like_the_enum(self):
        ms = self.in_creative()
        self.assertTrue(ms.request('performance', audio_active=False, quiesce_creative=lambda: True).accepted)
        self.assertIs(ms.mode, Mode.PERFORMANCE)
        self.assertIsInstance(ms.mode, Mode)
        self.assertEqual(ms.epoch, 2)
        self.assertTrue(ms.request('creative', audio_active=False).accepted)

    def test_malformed_and_unsupported_targets_are_refused_without_effect(self):
        for bad in ('PERFORMANCE', 'Performance', ' performance', 'ambient', '', None, 0, 1.5, True, [], ['performance'],
                    {}, object(), b'performance'):
            ms = self.in_creative()
            r = ms.request(bad, audio_active=False, quiesce_creative=lambda: True)
            self.assertEqual((r.accepted, r.reason), (False, 'MODE_INVALID'), bad)
            self.assertEqual((ms.mode, ms.epoch), (Mode.CREATIVE, 1), bad)

    def test_a_disabled_mode_given_as_a_string_is_not_enabled(self):
        ms = ModeState()
        self.assertEqual(ms.request('creative', audio_active=False).reason, 'MODE_NOT_ENABLED')
        self.assertEqual(ms.request('management', audio_active=False).reason, 'MODE_NOT_ENABLED')
        self.assertEqual((ms.mode, ms.epoch), (Mode.PERFORMANCE, 0))

    def test_the_enabled_set_is_validated_and_normalised(self):
        self.assertEqual(ModeState(enabled=('performance', 'creative')).enabled, (Mode.PERFORMANCE, Mode.CREATIVE))
        for bad in (('creative',), ('performance', 'ambient'), ('performance', None), 'performance', (['performance'],)):
            with self.assertRaises(ValueError):
                ModeState(enabled=bad)

    def test_an_invalid_target_cannot_bypass_idle_or_quiescence_checks(self):
        ms = self.in_creative()
        for target in ('performance', Mode.PERFORMANCE):
            self.assertEqual(ms.request(target, audio_active=True, quiesce_creative=lambda: True).reason, 'AUDIO_ACTIVE')
            self.assertEqual(ms.request(target, audio_active=None, quiesce_creative=lambda: True).reason, 'AUDIO_ACTIVE')
            self.assertEqual(ms.request(target, audio_active=False, quiesce_creative=lambda: False).reason, 'CANNOT_QUIESCE')
            self.assertEqual(ms.request(target, audio_active=False, quiesce_creative=lambda: 1 / 0).reason, 'CANNOT_QUIESCE')
        self.assertEqual((ms.mode, ms.epoch), (Mode.CREATIVE, 1))

    def test_admission_tolerates_malformed_commands_and_epochs(self):
        ms = ModeState()
        for bad in (None, 1, [], {}, ['go'], b'go'):
            self.assertFalse(ms.admit(bad, edge_epoch=0).accepted)
        for bad in (None, '0', 0.0, True, [0]):
            self.assertEqual(ms.admit('go', edge_epoch=bad).reason, 'STALE_EPOCH')
        self.assertTrue(ms.admit('go', edge_epoch=0).accepted)

    def test_a_successful_transition_invalidates_every_obsolete_epoch(self):
        ms = all_modes()
        old = [ms.epoch]
        for target in ('creative', 'management'):
            self.assertTrue(ms.request(target, audio_active=False).accepted)
            old.append(ms.epoch)
        self.assertTrue(ms.request('performance', audio_active=False, quiesce_creative=lambda: True).accepted)
        for e in old:
            self.assertEqual(ms.admit('go', edge_epoch=e).reason, 'STALE_EPOCH')
        self.assertTrue(ms.admit('go', edge_epoch=ms.epoch).accepted)


class AdmissionTests(unittest.TestCase):
    def test_performance_admits_exactly_the_five_semantic_commands(self):
        ms = ModeState()
        self.assertEqual(set(PERFORMANCE_COMMANDS), {'go', 'stop', 'next', 'previous', 'reset'})
        self.assertEqual(set(PERFORMANCE_COMMANDS), set(COMMANDS))
        for c in COMMANDS:
            self.assertTrue(ms.admit(c, edge_epoch=0).accepted, c)
        self.assertEqual(ms.admit('format', edge_epoch=0).reason, 'COMMAND_NOT_ADMITTED')

    def test_performance_commands_are_not_admitted_outside_performance(self):
        ms = all_modes()
        for mode in (Mode.CREATIVE, Mode.MANAGEMENT):
            ms.request(mode, audio_active=False)
            for c in COMMANDS:
                r = ms.admit(c, edge_epoch=ms.epoch)
                self.assertEqual((r.accepted, r.reason), (False, 'MODE_NOT_ADMITTED'), (mode, c))
            ms.request(Mode.PERFORMANCE, audio_active=False, quiesce_creative=lambda: True)

    def test_a_command_from_before_a_transition_is_stale_after_it_and_after_the_return(self):
        ms = all_modes()
        held_press_epoch = ms.epoch            # a pedal pressed in epoch 0 and still held
        ms.request(Mode.CREATIVE, audio_active=False)
        ms.request(Mode.PERFORMANCE, audio_active=False, quiesce_creative=lambda: True)
        self.assertIs(ms.mode, Mode.PERFORMANCE)
        r = ms.admit('go', edge_epoch=held_press_epoch)
        self.assertEqual((r.accepted, r.reason), (False, 'STALE_EPOCH'))
        self.assertTrue(ms.admit('go', edge_epoch=ms.epoch).accepted)     # a fresh physical edge works

    def test_a_command_from_the_future_is_also_refused(self):
        ms = ModeState()
        self.assertEqual(ms.admit('go', edge_epoch=5).reason, 'STALE_EPOCH')

    def test_admission_never_mutates_state(self):
        ms = ModeState()
        for _ in range(3):
            ms.admit('go', edge_epoch=0)
            ms.admit('go', edge_epoch=9)
        self.assertEqual((ms.mode, ms.epoch), (Mode.PERFORMANCE, 0))


def cues(n):
    return tuple(Cue(f'{i}.wav', f'/x/{i}.wav', i) for i in range(n))


class CueAppIntegrationTests(unittest.TestCase):
    """The deployed authority: only PERFORMANCE exists, behaviour is unchanged."""

    class P:
        def __init__(self):
            self.log = []

        def play(self, s, p):
            self.log.append(('play', s))

        def stop(self, s):
            self.log.append(('stop', s))

        def close(self):
            pass

    def app(self):
        p = self.P()
        a = CueApp(p)
        a.load_setlist(Discovery('/x', cues(3)))
        return a, p

    def test_the_app_is_in_performance_epoch_zero_and_silent_after_loading(self):
        a, p = self.app()
        self.assertIs(a.mode, Mode.PERFORMANCE)
        self.assertEqual(a.control_epoch, 0)
        self.assertEqual(p.log, [])
        self.assertEqual(a.snapshot().state, State.READY)

    def test_the_app_cannot_enter_an_unfinished_mode(self):
        a, p = self.app()
        for mode in (Mode.CREATIVE, Mode.MANAGEMENT):
            o = a.request_mode(mode)
            self.assertFalse(o.accepted)
            self.assertIn('MODE_NOT_ENABLED', o.message)
        self.assertEqual((a.mode, a.control_epoch, p.log), (Mode.PERFORMANCE, 0, []))
        self.assertEqual(a.snapshot().state, State.READY)

    def test_the_mode_request_never_starts_audio(self):
        a, p = self.app()
        a.request_mode(Mode.PERFORMANCE)
        a.request_mode(Mode.CREATIVE)
        self.assertEqual(p.log, [])

    def test_the_app_refuses_a_mode_change_while_playing_with_the_audio_reason(self):
        a, p = self.app()
        a.execute('go')
        o = a.request_mode(Mode.CREATIVE)
        self.assertFalse(o.accepted)
        self.assertEqual(a.snapshot().state, State.STARTING)

    def test_malformed_mode_requests_are_refused_without_exception_or_effect(self):
        a, p = self.app()
        epoch = a.control_epoch
        for bad in ('performance ', 'ambient', None, 7, [], {}, object(), 'creative', 'management', Mode.CREATIVE):
            o = a.request_mode(bad)
            self.assertFalse(o.accepted, bad)
        self.assertEqual((a.mode, a.control_epoch, p.log, a.snapshot().state), (Mode.PERFORMANCE, epoch, [], State.READY))

    def test_a_string_request_for_the_current_mode_is_a_harmless_no_op(self):
        a, p = self.app()
        o = a.request_mode('performance')
        self.assertEqual((o.accepted, a.control_epoch, p.log), (False, 0, []))

    def test_deployed_app_keeps_performance_the_only_enabled_mode(self):
        a, _ = self.app()
        self.assertEqual(a._modes.enabled, (Mode.PERFORMANCE,))

    def test_a_current_epoch_command_behaves_exactly_like_one_without_an_epoch(self):
        a, _ = self.app()
        b, _ = self.app()
        for cmd in ('next', 'previous', 'reset', 'go', 'go', 'stop'):
            self.assertEqual(a.execute(cmd), b.execute(cmd, epoch=b.control_epoch))
        self.assertEqual(a.snapshot(), b.snapshot())

    def test_a_stale_epoch_command_is_rejected_before_it_reaches_the_engine(self):
        a, p = self.app()
        o = a.execute('go', epoch=a.control_epoch + 1)
        self.assertFalse(o.accepted)
        self.assertEqual((a.snapshot().state, p.log), (State.READY, []))


if __name__ == '__main__':
    unittest.main()
