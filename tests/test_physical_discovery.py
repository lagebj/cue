"""I02 (software part): read-only discovery, identity strength, unknown stays unknown, no substitution. SIMULATED trees; no real device."""
import os
import tempfile
import unittest

from cue.schedule.devices import admit, Purpose
from experiments.physical_playback import discovery as D
from tests import physrig as F
from tests import schedrig as R


class Rig(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.proc, self.sys = F.tree(self.tmp.name)

    def card(self, *a, **k):
        return F.card(self.tmp.name, *a, **k)

    def snap(self):
        return D.read_snapshot(self.proc, self.sys)


class Enumeration(Rig):
    def test_reported_channels_rates_formats_and_port_are_read_without_opening_anything(self):
        self.card(0, 'Four', '1234:abcd', serial='SN1')
        c = self.snap().cards[0]
        self.assertEqual((c.card_id, c.usb_id, c.serial, c.usb_path), ('Four', '1234:abcd', 'SN1', 'usb-0000:00:14.0-1'))
        self.assertEqual((c.reported_channels, c.reported_rates), ((4,), (44100, 48000, 96000)))
        self.assertEqual(c.altsets[0].format, 'S32_LE')
        self.assertEqual(c.altsets[0].level, 'reported')          # never 'opened' or 'verified' from reading text

    def test_capture_section_is_not_mistaken_for_playback(self):
        self.card(0, 'Four', '1234:abcd')
        self.assertEqual(self.snap().cards[0].reported_channels, (4,))      # the capture altset has 2 channels

    def test_a_missing_stream_description_leaves_capabilities_unknown_not_defaulted(self):
        self.card(0, 'Opaque', '1234:abcd', stream=False)
        c = self.snap().cards[0]
        self.assertEqual((c.altsets, c.reported_channels, c.reported_rates), ((), (), ()))
        self.assertTrue(any('UNKNOWN' in w for w in c.warnings))

    def test_a_missing_serial_is_unknown_and_weakens_identity(self):
        self.card(0, 'NoSerial', '1234:abcd')
        c = self.snap().cards[0]
        self.assertIsNone(c.serial)
        self.assertEqual((c.identity_strength, c.identity_key), ('port', '1234:abcd@usb-0000:00:14.0-1'))

    def test_a_serial_gives_the_strongest_identity_independent_of_the_port(self):
        self.card(0, 'Ser', '1234:abcd', serial='SN9')
        c = self.snap().cards[0]
        self.assertEqual((c.identity_strength, c.identity_key), ('serial', '1234:abcd/SN9'))

    def test_cards_without_playback_or_not_usb_are_not_candidates(self):
        self.card(0, 'CaptureOnly', '1234:abcd', playback=False)
        self.card(1, 'Onboard', None)
        self.assertEqual(self.snap().cards, ())

    def test_a_substream_reported_open_is_visible_as_contention(self):
        self.card(0, 'Busy', '1234:abcd', in_use=True)
        self.assertTrue(self.snap().cards[0].pcms[0].in_use)
        sel = D.select(self.snap(), 'Busy')
        self.assertIn('OPEN', ' '.join(sel.notes))

    def test_no_sound_subsystem_is_an_empty_snapshot_but_an_unreadable_tree_is_indeterminate(self):
        self.assertEqual(D.read_snapshot(os.path.join(self.tmp.name, 'none'), self.sys).cards, ())
        self.assertFalse(D.read_snapshot(os.path.join(self.tmp.name, 'none'), self.sys).indeterminate)
        f = os.path.join(self.tmp.name, 'afile')
        with open(f, 'w') as h:
            h.write('x')
        s = D.read_snapshot(os.path.join(f, 'sub'), self.sys)      # ENOTDIR is absence by the existing rule
        self.assertEqual((s.cards, s.indeterminate), ((), False))
        os.chmod(self.proc, 0)
        try:
            if os.access(self.proc, os.R_OK):
                self.skipTest('running as a user that bypasses permissions')
            s = self.snap()
            self.assertTrue(s.indeterminate)
            self.assertEqual(s.cards, ())
        finally:
            os.chmod(self.proc, 0o755)

    def test_the_reader_only_reads(self):
        self.card(0, 'Four', '1234:abcd', serial='S')
        before = sorted((d, f, os.path.getmtime(os.path.join(d, f))) for d, _, fs in os.walk(self.tmp.name) for f in fs)
        self.snap()
        after = sorted((d, f, os.path.getmtime(os.path.join(d, f))) for d, _, fs in os.walk(self.tmp.name) for f in fs)
        self.assertEqual(before, after)


class SelectionIsExplicit(Rig):
    def test_there_is_no_default_device(self):
        self.card(0, 'Only', '1234:abcd')
        sel = D.select(self.snap(), '')
        self.assertIsNone(sel.record)
        self.assertIn('explicitly', sel.refusal)

    def test_an_absent_device_is_never_substituted_by_another(self):
        self.card(0, 'Other', '1234:abcd')
        sel = D.select(self.snap(), 'Wanted')
        self.assertIsNone(sel.record)
        self.assertIn('no other device is substituted', sel.refusal)

    def test_identical_models_require_a_port_or_serial_to_select(self):
        self.card(0, 'Twin', '1234:abcd', path='usb-0000:00:14.0-1')
        self.card(1, 'Twin_1', '1234:abcd', path='usb-0000:00:14.0-2')
        s = self.snap()
        self.assertEqual(s.same_model_groups(), (('Twin', 'Twin_1'),))
        self.assertIsNone(D.select(s, 'Twin').record)
        ok = D.select(s, 'Twin', expect_usb_path='usb-0000:00:14.0-1')
        self.assertEqual(ok.record.card_id, 'Twin')
        wrong = D.select(s, 'Twin', expect_usb_path='usb-0000:00:14.0-2')
        self.assertIsNone(wrong.record)

    def test_indeterminate_reading_selects_nothing(self):
        s = D.Snapshot((), True, 'cannot read')
        self.assertIsNone(D.select(s, 'x').record)


class ReusesTheExistingDiscoveryVocabulary(Rig):
    def test_the_status_uses_the_existing_four_outcomes(self):
        self.card(0, 'Four', '1234:abcd')
        s = self.snap()
        self.assertEqual(D.to_audio_status(s, 'Four').state, 'ready')
        self.assertEqual(D.to_audio_status(s, 'Gone').state, 'unavailable')
        self.assertEqual(D.to_audio_status(D.Snapshot((), True, 'x'), 'Four').indeterminate, True)
        self.assertEqual(D.to_audio_status(s, None).state, 'unavailable' if len(s.cards) < 2 else 'ambiguous')

    def test_identical_models_without_expectation_are_ambiguous_for_admission(self):
        self.card(0, 'Twin', '1234:abcd', path='usb-0000:00:14.0-1')
        self.card(1, 'Twin_1', '1234:abcd', path='usb-0000:00:14.0-2')
        st = D.to_audio_status(self.snap(), 'Twin')
        self.assertEqual(st.state, 'ambiguous')
        plan, _ = R.make([R.one_shot()])
        adm = admit(plan, st, R.PROFILES, Purpose.SIMULATION)
        self.assertFalse(adm.ok)
        self.assertIn('AMBIGUOUS_DEVICE', adm.codes)

    def test_an_unknown_device_has_no_profile_so_routing_is_never_assumed(self):
        self.card(0, 'Four', '1234:abcd')
        plan, _ = R.make([R.one_shot()])
        adm = admit(plan, D.to_audio_status(self.snap(), 'Four'), {}, Purpose.SIMULATION)
        self.assertEqual(adm.codes, ('PROFILE_UNKNOWN',))


class Reconnection(Rig):
    def test_removal_reappearance_renumbering_and_port_moves_are_reported(self):
        self.card(0, 'Four', '1234:abcd', serial='S')
        a = self.snap()
        os.remove(os.path.join(self.proc, 'card0', 'id'))
        os.remove(os.path.join(self.proc, 'card0', 'usbid'))
        gone = self.snap()
        self.assertEqual([k for k, *_ in D.compare(a, gone)], ['removed'])
        self.tmp2 = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp2.cleanup)
        F.tree(self.tmp2.name)
        F.card(self.tmp2.name, 3, 'Four', '1234:abcd', serial='S', path='usb-0000:00:14.0-3')
        b = D.read_snapshot(os.path.join(self.tmp2.name, 'proc'), os.path.join(self.tmp2.name, 'sys'))
        kinds = [k for k, *_ in D.compare(a, b)]
        self.assertEqual(sorted(kinds), ['moved', 'renumbered'])      # the card index is volatile; identity (serial) is unchanged

    def test_a_different_device_under_the_same_alsa_id_is_an_identity_change(self):
        self.card(0, 'Four', '1234:abcd', serial='S1')
        a = self.snap()
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        F.tree(t.name)
        F.card(t.name, 0, 'Four', '1234:abcd', serial='S2')
        b = D.read_snapshot(os.path.join(t.name, 'proc'), os.path.join(t.name, 'sys'))
        self.assertIn('identity_changed', [k for k, *_ in D.compare(a, b)])

    def test_an_indeterminate_snapshot_draws_no_conclusion(self):
        a = D.Snapshot((), False)
        self.assertEqual([k for k, *_ in D.compare(a, D.Snapshot((), True, 'x'))], ['indeterminate'])


class StreamParser(unittest.TestCase):
    def test_multiple_altsets_and_unknown_lines(self):
        text = "x : USB Audio\n\nPlayback:\n  Status: Stop\n  Interface 1\n    Altset 1\n    Format: S16_LE\n    Channels: 2\n    Rates: 44100, 48000\n" \
               "    Frobnicate: yes\n    Altset 2\n    Format: S24_3LE\n    Channels: 8\n    Rates: 96000\n"
        a = D.parse_stream(text)
        self.assertEqual([(x.format, x.channels, x.rates) for x in a], [('S16_LE', 2, (44100, 48000)), ('S24_3LE', 8, (96000,))])

    def test_garbage_yields_no_capability(self):
        self.assertEqual(D.parse_stream('Playback:\n  Altset 1\n    Channels: many\n')[0].channels, None)
        self.assertEqual(D.parse_stream(''), ())


if __name__ == '__main__':
    unittest.main()
