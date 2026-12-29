"""Owner decisions OD-V5T-1 to OD-V5T-7 (approved 2026-12-29, PR 42 review): the parts that are IMPLEMENTED and verified in V5T, exercised at the
integrated GO boundary (a refusal happens before any audio). OD-V5T-7 (optional-layer execution failure isolation) is an accepted requirement
whose implementation is deferred to the executor wave: it has no test here and is not claimed. SIMULATED only."""
import dataclasses
import unittest

from cue.domain.model import Termination
from cue.schedule import plan as P
from cue.state import State
from tests.test_timing_layers import go, states_of
from tests.v5trig import *


def refused(items, code, **plan_kw):
    pb, eng, plan = harness(items, environment=env(), **plan_kw)
    r = pb.go()
    assert not r.started and code in (r.reason or ''), (r.started, r.reason)
    assert pb.session is None and eng.state == State.READY and pb.log == []          # before any state change or sound
    return r


class OD1OptionalLayersNeedCompleteAuthoredFallbackTests(unittest.TestCase):
    def test_an_optional_layer_without_complete_coverage_is_refused_before_audio(self):
        refused([adaptive('p1', P_, importance=Importance.OPTIONAL, kind=FallbackKind.NONE)], 'OPTIONAL_FALLBACK_INCOMPLETE')
        refused([adaptive('p1', P_, importance=Importance.OPTIONAL, kind=FallbackKind.OMIT, covers={Situation.STALE})], 'OPTIONAL_FALLBACK_INCOMPLETE')

    def test_a_complete_authored_omission_is_admitted_and_is_not_arbitrary_muting(self):
        pb, eng, plan = harness([adaptive('p1', P_, importance=Importance.OPTIONAL, kind=FallbackKind.OMIT)], environment=env())
        self.assertTrue(pb.go().started)
        self.assertEqual(pb.last_timing_admission.openings[0][1], 'omit')                    # a decision of the contract, on the record


class OD4FixedDurationAdaptiveLoopsAreRefusedTests(unittest.TestCase):
    def test_a_loop_of_a_fixed_number_of_frames_is_refused_at_admission(self):
        refused([adaptive('p1', P_, repeat=P.ForFrames(20000))], 'ADAPTIVE_FOR_FRAMES')
        refused([adaptive('b1', B_, repeat=P.ForFrames(20000))], 'ADAPTIVE_FOR_FRAMES')

    def test_a_loop_whose_region_is_not_its_authored_musical_length_is_refused(self):
        (lid, bus, aid, spec), lt = adaptive('p1', P_)
        bad = dataclasses.replace(spec, playback=P.Loop(P.Region(0, spec.playback.region.end + 7), spec.playback.repeat))
        refused([((lid, bus, aid, bad), lt)], 'TICKS_REGION_MISMATCH')


class OD3AndOD2ReentryAndMissedEventsTests(unittest.TestCase):
    def test_unsupported_return_strategies_are_refused_not_ignored(self):
        refused([adaptive('b1', B_, allow_return=True)], 'BEAT_RETURN_UNSUPPORTED')
        refused([adaptive('p1', P_, importance=Importance.OPTIONAL, kind=FallbackKind.OMIT, allow_return=True)], 'RETURN_UNSUPPORTED')


class OD5OneSharedAnchorPositionPerCueTests(unittest.TestCase):
    def test_layers_that_author_different_anchor_positions_are_refused(self):
        a = adaptive('b1', B_, entries=EntryGrid(0, 1920, 100), anchor=ProvisionalAnchor(0, 8000, 100), opening=Opening(prior_allowed=True), bus='A')
        b = adaptive('b2', B_, entries=EntryGrid(0, 1920, 100), anchor=ProvisionalAnchor(960, 8000, 100), opening=Opening(prior_allowed=True), bus='B')
        refused([a, b], 'ANCHOR_POSITIONS_DIFFER')


if __name__ == '__main__':
    unittest.main()
