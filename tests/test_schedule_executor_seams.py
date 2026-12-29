"""V6: the two narrow executor seams of the simulated lifecycle that a physical output path needs (docs/PHYSICAL-PLAYBACK.md).

The seams only let an EXECUTOR report what it actually knows (a failure, a real abort acknowledgement); they add no state, no
policy and no second scheduler. Everything here is simulated evidence."""
import unittest

from cue.domain.model import Termination
from cue.schedule.sim import Faults, SimulatedPlayback, SimulatedSession
from cue.state import State
from tests import schedrig as R


def playback(abort_ack_delay=None, stop_all_fails=True, layers=None):
    plan, data = R.make(layers or [R.loop('l2', 0, 10, bus='A')])
    eng = R.engine(Termination.OPERATOR_ENDED)
    sp = SimulatedPlayback(eng, {'c1': plan}, data, R.PROFILES, lambda: R.ready('card4'), faults=Faults(abort_ack_delay=abort_ack_delay, stop_all_fails=stop_all_fails),
                           domain_assets=R.domain_assets(plan))
    return sp, eng


class AbortAcknowledgementSeam(unittest.TestCase):
    def test_an_abort_with_no_delay_stays_unacknowledged_until_the_executor_says_so(self):
        sp, eng = playback()
        self.assertTrue(sp.go().started)
        sp.advance(5)
        sp.session.abort()
        self.assertEqual(sp.session.sched.state, 'aborting')
        self.assertTrue(sp.session.unconfirmed)
        sp.advance(3)
        self.assertEqual(sp.session.sched.state, 'aborting')          # nothing presumed
        self.assertTrue(sp.acknowledge_abort())
        self.assertEqual(sp.session.sched.state, 'aborted')
        self.assertFalse(sp.session.unconfirmed)

    def test_acknowledging_when_no_abort_is_owed_changes_nothing(self):
        sp, eng = playback()
        self.assertFalse(sp.acknowledge_abort())                         # no session
        sp.go()
        sp.advance(2)
        before = sp.session.sched.state
        self.assertFalse(sp.acknowledge_abort())
        self.assertEqual(sp.session.sched.state, before)

    def test_an_unacknowledged_abort_still_fails_unconfirmed_at_its_bound(self):
        sp, eng = playback()
        sp.go()
        sp.advance(5)
        sp.session.abort()
        sp.advance(sp.session.plan.abort_bound_frames + 5)
        self.assertEqual(sp.session.sched.state, 'failed')
        self.assertTrue(sp.session.unconfirmed)

    def test_a_second_acknowledgement_is_rejected(self):
        sp, eng = playback()
        sp.go()
        sp.advance(5)
        sp.session.abort()
        self.assertTrue(sp.acknowledge_abort())
        self.assertFalse(sp.acknowledge_abort())


class ExecutorFailureSeam(unittest.TestCase):
    def test_a_reported_failure_ends_the_cue_with_an_error_and_keeps_silence_owed(self):
        sp, eng = playback()
        sp.go()
        sp.advance(5)
        self.assertTrue(sp.report_failure('output device lost'))
        self.assertEqual(eng.state, State.ERROR)
        self.assertTrue(eng.termination_unconfirmed)
        self.assertFalse(sp.silence_confirmed)

    def test_silence_is_confirmed_only_by_the_late_acknowledgement(self):
        sp, eng = playback()
        sp.go()
        sp.advance(5)
        sp.report_failure('underrun')
        self.assertTrue(sp.late_silence_ack())
        self.assertTrue(sp.silence_confirmed)

    def test_a_failure_with_no_running_session_is_ignored(self):
        sp, eng = playback()
        self.assertFalse(sp.report_failure('x'))
        sp.go()
        sp.advance(2)
        sp.report_failure('x')
        self.assertFalse(sp.report_failure('again'))

    def test_unconfirmed_silence_refuses_the_next_go(self):
        sp, eng = playback()
        sp.go()
        sp.advance(3)
        sp.report_failure('x')
        eng.command('reset')
        self.assertFalse(sp.go().started)

    def test_audio_changed_still_uses_the_same_failure_path(self):
        sp, eng = playback()
        sp.go()
        sp.advance(3)
        sp.status = lambda: R.UNAVAILABLE
        sp.audio_changed()
        self.assertEqual(eng.state, State.ERROR)


if __name__ == '__main__':
    unittest.main()
