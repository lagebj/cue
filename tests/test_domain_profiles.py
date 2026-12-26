"""V1 milestone: import and activation profile contracts and logical reconciliation outcomes (ADR 0017, ADR 0016).

Prepared-show behaviour is a logical contract exercised on fixtures; no profile selector exists in the deployed
appliance and no prepared show is persisted or activated."""
import unittest

from cue.domain.model import Asset, ContentDigest, Cue, Extent, Layer, Library, Setlist, Termination
from cue.domain.profiles import (ActivationProfile, Disposition, ImportedFile, Outcome, apply_staged,
                                 import_disposition, reconcile, selected_build_readiness)


def d(c):
    return ContentDigest('sha256', c * 64)


def f(label, c):
    return ImportedFile(label, d(c))


class ProfileTests(unittest.TestCase):
    def test_usb_only_activates_silently_when_idle_and_defers_while_playing(self):
        self.assertEqual(import_disposition(ActivationProfile.USB_ONLY, playback_active=False), Disposition.ACTIVATE)
        self.assertEqual(import_disposition(ActivationProfile.USB_ONLY, playback_active=True), Disposition.DEFER_UNTIL_IDLE)
        for active in (False, True):
            self.assertFalse(import_disposition(ActivationProfile.USB_ONLY, playback_active=active).starts_audio)

    def test_prepared_show_only_stages_and_never_replaces_the_selected_show(self):
        for active in (False, True):
            disp = import_disposition(ActivationProfile.PREPARED_SHOW, playback_active=active)
            self.assertEqual(disp, Disposition.STAGE_ONLY)
            self.assertFalse(disp.replaces_selected_show)
            self.assertFalse(disp.starts_audio)

    def test_prepared_show_requires_explicit_idle_apply(self):
        self.assertTrue(apply_staged(ActivationProfile.PREPARED_SHOW, playback_active=False).accepted)
        refused = apply_staged(ActivationProfile.PREPARED_SHOW, playback_active=True)
        self.assertFalse(refused.accepted)
        self.assertEqual(refused.reason, 'NOT_IDLE')

    def test_usb_only_has_no_explicit_apply_step(self):
        r = apply_staged(ActivationProfile.USB_ONLY, playback_active=False)
        self.assertFalse(r.accepted)
        self.assertEqual(r.reason, 'PROFILE_HAS_NO_APPLY')

    def test_the_default_profile_is_usb_only(self):
        self.assertIs(ActivationProfile.default(), ActivationProfile.USB_ONLY)


class ReadinessTests(unittest.TestCase):
    def setUp(self):
        lay = Layer('l1', 'a1', 'A', Extent.FINITE)
        self.lib = (Library().with_asset(Asset('a1', 'x.wav', d('1')))
                    .create_draft('s1', 'One', (Cue('c1', 'X', Termination.FINITE, (lay,)),)).publish_draft('s1', 'r1')
                    .with_setlist(Setlist('set', 'Show', ('s1',))))
        self.build = self.lib.resolve('set', 'b1')

    def test_a_present_matching_selection_is_ready(self):
        self.assertTrue(selected_build_readiness(self.build, {'a1': d('1')}).ready)

    def test_no_selected_build_is_not_ready_and_never_falls_back(self):
        r = selected_build_readiness(None, {'a1': d('1')})
        self.assertFalse(r.ready)
        self.assertEqual(r.reason, 'NO_SELECTED_BUILD')

    def test_a_missing_asset_is_not_ready(self):
        r = selected_build_readiness(self.build, {})
        self.assertEqual((r.ready, r.reason, r.detail), (False, 'ASSET_MISSING', ('a1',)))

    def test_a_corrupt_asset_is_not_ready(self):
        r = selected_build_readiness(self.build, {'a1': d('9')})
        self.assertEqual((r.ready, r.reason, r.detail), (False, 'ASSET_CORRUPT', ('a1',)))

    def test_a_different_valid_show_is_never_substituted(self):
        other = self.lib.with_setlist(Setlist('set2', 'Other', ('s1',))).resolve('set2', 'b2')
        r = selected_build_readiness(self.build, {})
        self.assertFalse(r.ready)
        self.assertNotIn('b2', repr(r))
        self.assertTrue(selected_build_readiness(other, {'a1': d('1')}).ready)

    def test_an_empty_build_is_not_ready(self):
        empty = self.lib.with_setlist(Setlist('e', 'E', ())).resolve('e', 'b3')
        self.assertEqual(selected_build_readiness(empty, {}).reason, 'EMPTY_BUILD')


class ReconcileTests(unittest.TestCase):
    def outcomes(self, previous, incoming):
        r = reconcile(previous, incoming)
        rows = [(i.outcome.value, i.previous.label if i.previous else None, i.incoming.label if i.incoming else None)
                for i in r.items]
        return sorted(rows, key=lambda t: tuple(x or '' for x in t)), r

    def test_an_identical_stick_reattaches_automatically(self):
        prev = [f('01_a.wav', '1'), f('02_b.wav', '2')]
        got, r = self.outcomes(prev, list(reversed(prev)))
        self.assertEqual({o[0] for o in got}, {'unchanged'})
        self.assertFalse(r.needs_explicit_resolution)

    def test_a_rename_is_matched_by_digest_but_needs_resolution(self):
        got, r = self.outcomes([f('01_a.wav', '1')], [f('05_renamed.wav', '1')])
        self.assertEqual(got, [('renamed', '01_a.wav', '05_renamed.wav')])
        self.assertTrue(r.needs_explicit_resolution)

    def test_the_same_filename_with_different_bytes_is_never_associated(self):
        got, r = self.outcomes([f('01_a.wav', '1')], [f('01_a.wav', '2')])
        self.assertEqual(sorted(g[0] for g in got), ['replaced'])
        item = r.items[0]
        self.assertIsNone(item.matched_by_digest)
        self.assertTrue(item.label_only_candidate)     # offered as a proposal; never a match
        self.assertTrue(r.needs_explicit_resolution)

    def test_added_and_removed_files(self):
        got, r = self.outcomes([f('01_a.wav', '1'), f('02_b.wav', '2')], [f('01_a.wav', '1'), f('03_c.wav', '3')])
        self.assertEqual(got, [('added', None, '03_c.wav'), ('removed', '02_b.wav', None), ('unchanged', '01_a.wav', '01_a.wav')])
        self.assertTrue(r.needs_explicit_resolution)

    def test_duplicate_digests_that_cannot_be_paired_are_ambiguous(self):
        got, r = self.outcomes([f('01_a.wav', '1'), f('02_b.wav', '1')], [f('07_x.wav', '1'), f('08_y.wav', '1')])
        self.assertEqual({g[0] for g in got}, {'ambiguous'})
        self.assertTrue(r.needs_explicit_resolution)

    def test_identical_duplicate_files_stay_unchanged(self):
        prev = [f('01_a.wav', '1'), f('02_b.wav', '1')]
        got, r = self.outcomes(prev, prev)
        self.assertEqual({g[0] for g in got}, {'unchanged'})

    def test_every_input_file_appears_exactly_once_in_the_result(self):
        prev = [f('01_a.wav', '1'), f('02_b.wav', '2'), f('03_c.wav', '3')]
        inc = [f('01_a.wav', '1'), f('02_b.wav', '9'), f('09_z.wav', '3')]
        r = reconcile(prev, inc)
        self.assertEqual(sorted(i.previous.label for i in r.items if i.previous), ['01_a.wav', '02_b.wav', '03_c.wav'])
        self.assertEqual(sorted(i.incoming.label for i in r.items if i.incoming), ['01_a.wav', '02_b.wav', '09_z.wav'])

    def test_an_empty_previous_set_is_all_added_and_does_not_need_resolution_of_existing_content(self):
        got, r = self.outcomes([], [f('01_a.wav', '1')])
        self.assertEqual(got, [('added', None, '01_a.wav')])

    def test_outcome_values_are_the_documented_vocabulary(self):
        self.assertEqual({o.value for o in Outcome}, {'unchanged', 'renamed', 'replaced', 'added', 'removed', 'ambiguous'})


if __name__ == '__main__':
    unittest.main()
