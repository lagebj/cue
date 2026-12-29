"""V5: simulated authored cue preview on the PERFORMANCE scheduling contract (tests 36-37; OD-02, spec 8.11.9).
IC1 (integration with V7 creative arrangements) is NOT done here and these tests do not mark it complete."""
import os
import tempfile
import unittest

from cue.domain.model import Asset, Cue, Extent, Layer, Library, Setlist, Termination
from cue.schedule import plan as P
from cue.schedule.devices import Purpose, admit
from cue.schedule.scheduler import CueScheduler
from cue.schedule.sim import AuthoredPreview, SimulatedPlayback
from tests.schedrig import domain_assets, DIGEST, STEREO, TWO_BUS, engine, ready, trace


def draft_library():
    """A published show plus an unpublished creative draft holding the arrangement under review."""
    pub = Cue('pub-cue', 'published', Termination.FINITE, (Layer('pub-l', 'asset-1', 'A', Extent.FINITE),))
    draft = Cue('draft-cue', 'draft', Termination.OPERATOR_ENDED,
                (Layer('d1', 'asset-1', 'A', Extent.FINITE), Layer('d2', 'asset-2', 'B', Extent.INDEFINITE)))
    lib = Library().with_asset(Asset('asset-1', 'one.wav', DIGEST)).with_asset(Asset('asset-2', 'two.wav', DIGEST))
    lib = lib.create_draft('show', 'Show', (pub,)).publish_draft('show', 'r1').with_setlist(Setlist('set', 'Set', ('show',)))
    return lib.create_draft('wip', 'Work in progress', (draft,)), draft


def preview_plan(draft):
    from cue.schedule.plan import LayerSpec, PreparedAsset
    from tests.schedrig import ramp
    data = {'asset-1': ramp(20, 0.01), 'asset-2': ramp(20, 0.01)}
    assets = tuple(PreparedAsset(a, DIGEST, 20, 48000, 2, d.peak) for a, d in data.items())
    specs = (LayerSpec('d1', 0, P.OneShot(P.Region(0, 20)), P.StopAt.IMMEDIATE, 2),
             LayerSpec('d2', 4, P.Loop(P.Region(0, 10), P.UntilStop()), P.StopAt.NEXT_BOUNDARY, 3))
    return P.checked_plan(draft, 48000, specs, assets, 400), data


class PreviewIsolationTests(unittest.TestCase):
    def setUp(self):
        self.lib, self.draft = draft_library()
        self.plan, self.data = preview_plan(self.draft)

    def test_36_selecting_and_previewing_never_changes_the_performance_selection(self):
        eng = engine(Termination.FINITE, Termination.FINITE)
        eng.command('next')
        before = (eng.state, eng.index, eng.generation, eng.cues, eng.error, eng.termination_unconfirmed)
        preview = AuthoredPreview(self.plan, self.data, TWO_BUS, ready('card4'))
        self.assertIsNone(preview.session)                       # selecting plays nothing
        self.assertTrue(preview.play().ok)
        preview.session.advance(7)
        preview.session.stop()
        preview.session.advance(500)
        self.assertTrue(preview.session.sched.terminal)
        self.assertEqual((eng.state, eng.index, eng.generation, eng.cues, eng.error, eng.termination_unconfirmed), before)

    def test_37_preview_alters_no_published_material_setlist_build_or_library(self):
        lib_before = self.lib
        build_before = self.lib.resolve('set', 'b1')
        preview = AuthoredPreview(self.plan, self.data, TWO_BUS, ready('card4'))
        preview.play()
        preview.session.advance(100)
        self.assertEqual(self.lib, lib_before)
        self.assertEqual(self.lib.resolve('set', 'b1'), build_before)
        self.assertEqual(self.lib.song('wip').revisions, ())     # still an unpublished draft
        self.assertEqual(self.lib.setlist('set').songs, ('show',))
        self.assertEqual(self.data['asset-1'].left[3], 0.04)     # the asset is read, never written

    def test_preview_writes_nothing_to_disk(self):
        with tempfile.TemporaryDirectory() as d:
            cwd = os.getcwd()
            os.chdir(d)
            try:
                preview = AuthoredPreview(self.plan, self.data, TWO_BUS, ready('card4'))
                preview.play()
                preview.session.advance(50)
                self.assertEqual(os.listdir(d), [])
            finally:
                os.chdir(cwd)

    def test_preview_uses_the_production_scheduler_not_a_second_one(self):
        preview = AuthoredPreview(self.plan, self.data, TWO_BUS, ready('card4'))
        preview.play()
        self.assertIs(type(preview.session.sched), CueScheduler)

    def test_preview_and_performance_produce_identical_scheduling_for_the_same_arrangement(self):
        from cue.domain.prepared import PreparedCueEngine, SimCue
        eng = PreparedCueEngine([SimCue('draft-cue', Termination.OPERATOR_ENDED)])
        pb = SimulatedPlayback(eng, {'draft-cue': self.plan}, self.data, {'card4': TWO_BUS}, lambda: ready('card4'), domain_assets=domain_assets(self.plan))
        pb.go()
        pb.advance(13)
        pb.stop()
        pb.advance(1000)
        preview = AuthoredPreview(self.plan, self.data, TWO_BUS, ready('card4'))
        preview.play()
        s = preview.session
        events = preview.log + list(s.advance(13)) + list(s.stop()) + list(s.advance(1000))
        self.assertEqual(trace(events), trace(pb.log))
        self.assertIn((4, 'layer_start', 'd2', None), trace(events))
        self.assertEqual(trace(events)[-1][1], 'cue_settled')

    def test_preview_never_relaxes_the_routing_rejection(self):
        preview = AuthoredPreview(self.plan, self.data, STEREO, ready('card1'))
        adm = preview.play()
        self.assertFalse(adm.ok)
        self.assertEqual(adm.codes, ('BUS_UNAVAILABLE',))
        self.assertIsNone(preview.session)

    def test_a_preview_admission_is_simulation_only_and_never_a_performance_admission(self):
        adm = admit(self.plan, ready('card4'), {'card4': TWO_BUS}, Purpose.SIMULATION)
        self.assertTrue(adm.ok)
        self.assertEqual(adm.purpose, Purpose.SIMULATION)
        self.assertFalse(admit(self.plan, ready('card4'), {'card4': TWO_BUS}, Purpose.PERFORMANCE).ok)

    def test_the_preview_object_holds_no_engine_store_or_setlist(self):
        preview = AuthoredPreview(self.plan, self.data, TWO_BUS, ready('card4'))
        for name, value in vars(preview).items():
            self.assertNotIsInstance(value, (Library, Setlist), name)
            self.assertNotEqual(type(value).__name__, 'PreparedCueEngine', name)


if __name__ == '__main__':
    unittest.main()
