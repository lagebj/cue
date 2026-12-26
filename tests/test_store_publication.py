"""V4.2 B and C. Publication, selection, rollback and pinned normalisation gains on the real store."""
import os
import unittest
from dataclasses import replace

from cue import normalization as N
from cue.domain.model import Cue, Extent, Layer, Setlist, SongRevision, Termination
from cue.loudness import Kind, Measurement
from cue.store import errors as E
from cue.store import layout as L
from cue.store.errors import StoreError
from tests.storerig import Rig, add_songs_and_setlist, audio, one_cue_song, rd, sha, _with_song


def meas(seed, lufs, tp, tool='ffmpeg 7.1.6', n=2000):
    return Measurement(Kind.VALID, sha(audio(seed, n)), lufs, tp, 1.0, tool=tool)


class Base(unittest.TestCase):
    def setUp(self):
        self.r = Rig()
        self.addCleanup(self.r.cleanup)
        self.s = self.r.store
        self.s.commit_library(sources=[self.r.source(1), self.r.source(2)],
                              edit=add_songs_and_setlist([('alpha', 'Alpha', 0), ('beta', 'Beta', 1), ('alpha', 'Alpha', 0)]))

    def read_build(self, bid):
        return rd(os.path.join(self.r.root, 'builds', bid + '.json'))


class PublicationTests(Base):
    def test_publication_does_not_activate_and_changes_no_selection(self):
        sel = self.s.selection
        bid = self.s.publish_build('show')
        self.assertEqual(self.s.selection, sel)
        self.assertIsNone(self.s.snapshot().active)
        self.assertIn(bid, [b.build_id for b in self.s.snapshot().builds])
        self.assertEqual(self.s.snapshot().pending, ())

    def test_a_published_build_is_immutable_and_a_second_publication_does_not_touch_it(self):
        b1 = self.s.publish_build('show')
        before = self.read_build(b1)
        self.s.commit_library(edit=lambda lib, new: lib.rename_song('alpha', 'Renamed'))
        b2 = self.s.publish_build('show')
        self.assertEqual(self.read_build(b1), before)                           # the earlier manifest is unchanged
        self.assertNotEqual(self.read_build(b2), before)
        self.assertEqual(oct(os.lstat(os.path.join(self.r.root, 'builds', b1 + '.json')).st_mode & 0o777), '0o444')
        with self.assertRaises(StoreError) as c:
            self.s.publish_build('show', build_id=b1)                           # an identity is never reused
        self.assertEqual(c.exception.code, E.BUILD_EXISTS)
        self.assertEqual(self.read_build(b1), before)

    def test_the_published_build_keeps_the_names_it_was_published_with(self):
        b1 = self.s.publish_build('show')
        self.s.commit_library(edit=lambda lib, new: lib.rename_song('alpha', 'Renamed'))
        pb = self.s.published_build(b1)
        self.assertEqual([e.song_id for e in pb.build.entries], ['alpha', 'beta', 'alpha'])
        self.assertIn(b'"label":"Alpha"', self.read_build(b1))
        self.assertNotIn(b'Renamed', self.read_build(b1))

    def test_an_inactive_published_build_stays_available_and_protected_after_other_publications(self):
        b1 = self.s.publish_build('show')
        self.s.commit_library(sources=[self.r.source(3)],
                              edit=lambda lib, new: lib.with_setlist(Setlist('two', 'Two', ('alpha',))))
        b2 = self.s.publish_build('two')
        snap = self.s.snapshot()
        self.assertEqual({b.build_id for b in snap.builds}, {b1, b2})
        for rec in snap.builds:
            for d in rec.digests:
                self.assertIn(f'build:{rec.build_id}', snap.roots[d])
        self.assertEqual(self.s.verify(), [])
        self.s.activate(b1, idle=True)                                           # still selectable later

    def test_publication_refuses_an_unknown_setlist_an_unpublished_song_and_a_damaged_closure(self):
        with self.assertRaises(StoreError) as c:
            self.s.publish_build('ghost')
        self.assertEqual(c.exception.code, E.INVALID_LIBRARY)
        self.s.commit_library(edit=lambda lib, new: _with_song(lib, replace(one_cue_song('draftonly', 'D', lib.assets[0].asset_id), revisions=())))
        d = sha(audio(1))
        p = os.path.join(self.r.root, 'objects', d)
        os.chmod(p, 0o644)
        with open(p, 'r+b') as f:
            f.write(b'\x00\x00')
        gen = self.s.snapshot().generation
        with self.assertRaises(StoreError) as c:
            self.s.publish_build('show')
        self.assertEqual(c.exception.code, E.INTEGRITY_FAILED)
        self.assertEqual(self.s.snapshot().generation, gen)
        self.assertEqual(os.listdir(os.path.join(self.r.root, 'builds')), [])

    def test_publication_starts_no_audio_and_removes_nothing(self):
        before = set(os.listdir(os.path.join(self.r.root, 'objects')))
        self.s.publish_build('show')
        self.assertEqual(set(os.listdir(os.path.join(self.r.root, 'objects'))), before)


class SelectionTests(Base):
    def test_activation_is_explicit_idle_only_and_silent(self):
        bid = self.s.publish_build('show')
        for idle in (False, None, lambda: False, lambda: 1):
            with self.assertRaises(StoreError) as c:
                self.s.activate(bid, idle=idle)
            self.assertEqual(c.exception.code, E.NOT_IDLE)
        self.assertIsNone(self.s.selection.active)
        r = self.s.activate(bid, idle=lambda: True)
        self.assertEqual((r['active'], r['previous'], r['audio_started']), (bid, None, False))
        self.assertTrue(r['playback_supported'])

    def test_an_activation_that_stops_being_idle_before_the_commit_point_is_refused(self):
        bid = self.s.publish_build('show')
        calls = []

        def idle():
            calls.append(1)
            return len(calls) < 2                  # idle at the start, busy by the time the selection would commit
        with self.assertRaises(StoreError) as c:
            self.s.activate(bid, idle=idle)
        self.assertEqual(c.exception.code, E.NOT_IDLE)
        self.assertIsNone(self.s.selection.active)
        self.assertEqual(os.listdir(os.path.join(self.r.root, 'pending')), [])

    def test_activation_commits_active_and_previous_atomically_and_survives_restart(self):
        b1 = self.s.publish_build('show')
        self.s.commit_library(edit=lambda lib, new: lib.rename_song('beta', 'Beta 2'))
        b2 = self.s.publish_build('show')
        self.s.activate(b1, idle=True)
        r = self.s.activate(b2, idle=True)
        self.assertEqual((r['active'], r['previous']), (b2, b1))
        st = self.r.reopen()
        self.assertEqual((st.snapshot().active, st.snapshot().previous), (b2, b1))
        self.assertEqual(st.state, 'ready')

    def test_rollback_selects_the_previous_performance_and_preserves_the_library(self):
        b1 = self.s.publish_build('show')
        self.s.commit_library(edit=lambda lib, new: lib.rename_song('beta', 'Beta 2'))
        b2 = self.s.publish_build('show')
        self.s.activate(b1, idle=True)
        self.s.activate(b2, idle=True)
        library, builds = self.s.snapshot().library, self.s.snapshot().builds
        with self.assertRaises(StoreError) as c:
            self.s.rollback(idle=False)
        self.assertEqual(c.exception.code, E.NOT_IDLE)
        r = self.s.rollback(idle=True)
        self.assertEqual((r['active'], r['previous'], r['audio_started']), (b1, b2, False))
        self.assertEqual((self.s.snapshot().library, self.s.snapshot().builds), (library, builds))
        st = self.r.reopen()
        self.assertEqual((st.snapshot().active, st.snapshot().previous), (b1, b2))

    def test_rollback_without_a_previous_is_refused_visibly(self):
        b1 = self.s.publish_build('show')
        with self.assertRaises(StoreError) as c:
            self.s.rollback(idle=True)
        self.assertEqual(c.exception.code, E.NO_PREVIOUS)
        self.s.activate(b1, idle=True)
        with self.assertRaises(StoreError) as c:
            self.s.rollback(idle=True)
        self.assertEqual(c.exception.code, E.NO_PREVIOUS)
        self.assertEqual(self.s.selection.active, b1)

    def test_rollback_is_refused_when_the_previous_closure_is_damaged_and_changes_nothing(self):
        b1 = self.s.publish_build('show')
        self.s.commit_library(sources=[self.r.source(3)], edit=lambda lib, new: _with_setlist_of(lib, new))
        b2 = self.s.publish_build('three')
        self.s.activate(b1, idle=True)
        self.s.activate(b2, idle=True)
        d = sha(audio(1))
        p = os.path.join(self.r.root, 'objects', d)
        os.chmod(p, 0o644)
        with open(p, 'r+b') as f:
            f.write(b'\xee')
        with self.assertRaises(StoreError) as c:
            self.s.rollback(idle=True)
        self.assertEqual((c.exception.code, c.exception.detail['reason']), (E.ACTIVATION_REFUSED, 'ASSET_CORRUPT'))
        self.assertEqual((self.s.selection.active, self.s.selection.previous), (b2, b1))
        self.assertEqual(self.s.snapshot().state, 'ready')

    def test_activation_is_refused_for_a_missing_asset_and_for_an_unknown_build(self):
        b1 = self.s.publish_build('show')
        os.unlink(os.path.join(self.r.root, 'objects', sha(audio(2))))
        with self.assertRaises(StoreError) as c:
            self.s.activate(b1, idle=True)
        self.assertEqual((c.exception.code, c.exception.detail['reason']), (E.ACTIVATION_REFUSED, 'ASSET_MISSING'))
        with self.assertRaises(StoreError) as c:
            self.s.activate(L.new_id(), idle=True)
        self.assertEqual(c.exception.code, E.BUILD_UNKNOWN)
        with self.assertRaises(StoreError) as c:
            self.s.activate('../../x', idle=True)
        self.assertEqual(c.exception.code, E.INVALID_IDENTITY)
        self.assertIsNone(self.s.selection.active)

    def test_activation_is_refused_for_a_damaged_or_replaced_manifest(self):
        b1 = self.s.publish_build('show')
        p = os.path.join(self.r.root, 'builds', b1 + '.json')
        os.chmod(p, 0o644)
        with open(p, 'rb') as f:
            data = f.read()
        with open(p, 'wb') as f:
            f.write(data.replace(b'Alpha', b'Alphx'))
        with self.assertRaises(StoreError) as c:
            self.s.activate(b1, idle=True)
        self.assertEqual((c.exception.code, c.exception.detail['reason']), (E.ACTIVATION_REFUSED, E.BUILD_CORRUPT))

    def test_a_newer_publication_never_changes_the_active_show_until_an_explicit_idle_activation(self):
        b1 = self.s.publish_build('show')
        self.s.activate(b1, idle=True)
        plan_before = self.s.playback_plan()
        self.s.commit_library(edit=lambda lib, new: lib.rename_song('alpha', 'Alpha (new revision)'))
        b2 = self.s.publish_build('show')
        for _ in range(2):
            self.r.reopen()
        self.assertEqual(self.r.store.selection.active, b1)
        self.r.store.prepare()
        self.assertEqual(self.r.store.playback_plan(), plan_before)
        with self.assertRaises(StoreError):
            self.r.store.activate(b2, idle=False)
        self.assertEqual(self.r.store.selection.active, b1)
        self.r.store.activate(b2, idle=True)
        self.assertEqual((self.r.store.selection.active, self.r.store.selection.previous), (b2, b1))

    def test_activating_the_same_build_twice_is_a_visible_no_op(self):
        b1 = self.s.publish_build('show')
        self.s.activate(b1, idle=True)
        seq = self.s.selection.seq
        with self.assertRaises(StoreError) as c:
            self.s.activate(b1, idle=True)
        self.assertEqual(c.exception.code, E.ALREADY_ACTIVE)
        self.assertEqual(self.s.selection.seq, seq)

    def test_a_recovered_selection_never_starts_playback(self):
        b1 = self.s.publish_build('show')
        self.s.activate(b1, idle=True)
        st = self.r.reopen()
        self.assertEqual(st.snapshot().active, b1)
        import cue.store.store as mod
        text = rd(mod.__file__).decode()
        for forbidden in ('playback import', 'cue.audio', 'cue.app', 'mpv', 'subprocess'):
            self.assertNotIn(forbidden, text)

    def test_unsupported_playback_capability_is_reported_and_refused_never_approximated(self):
        def comp(lib, new):
            cue = Cue('mix-c1', 'Mix', Termination.OPERATOR_ENDED,
                      (Layer('mix-l1', new[0].asset_id, 'A', Extent.FINITE), Layer('mix-l2', new[1].asset_id, 'B', Extent.INDEFINITE)))
            song = replace(one_cue_song('mix', 'Mix', new[0].asset_id), revisions=(SongRevision('r1', (cue,)),))
            return _with_song(lib, song).with_setlist(Setlist('composite', 'Composite', ('mix',)))
        self.s.commit_library(sources=[self.r.source(11), self.r.source(12)], edit=comp)
        bid = self.s.publish_build('composite')
        r = self.s.activate(bid, idle=True)                                       # the selection is durably valid ...
        self.assertFalse(r['playback_supported'])                                  # ... and the distinction is explicit
        self.assertEqual(r['playback_reasons'], ['COMPOSITE_SCHEDULING_UNAVAILABLE'])
        with self.assertRaises(StoreError) as c:
            self.s.playback_plan()
        self.assertEqual(c.exception.code, E.PLAYBACK_UNSUPPORTED)
        self.assertEqual(self.s.snapshot().playback[bid], (False, ('COMPOSITE_SCHEDULING_UNAVAILABLE',)))

    def test_the_playback_plan_of_legacy_cues_is_the_pinned_build_in_order(self):
        b1 = self.s.publish_build('show')
        self.s.activate(b1, idle=True)
        plan = self.s.playback_plan()
        self.assertEqual([p.song_id for p in plan], ['alpha', 'beta', 'alpha'])
        self.assertEqual([p.gain_db for p in plan], [0.0, 0.0, 0.0])
        self.assertEqual(plan[0].path, plan[2].path)
        self.assertEqual(rd(plan[0].path), audio(1))


def _with_setlist_of(lib, new):
    from tests.storerig import _with_song as ws
    lib = ws(lib, one_cue_song('gamma', 'Gamma', new[0].asset_id))
    return lib.with_setlist(Setlist('three', 'Three', ('alpha', 'gamma')))


class PinnedGainTests(Base):
    def decisions(self, policy, lufs=(-12.0, -30.0), tp=(-1.0, -10.0)):
        out = {}
        for aid, seed, l, t in zip([a.asset_id for a in self.s.catalog.library.assets], (1, 2), lufs, tp):
            asset = next(a for a in self.s.catalog.library.assets if a.asset_id == aid)
            out[aid] = N.decide(asset.label, meas(seed, l, t), policy)
        return out

    def test_disabled_normalisation_pins_unity_and_records_it(self):
        bid = self.s.publish_build('show')
        pb = self.s.published_build(bid)
        self.assertFalse(pb.policy.enabled)
        self.assertEqual({g.gain_db for g in pb.gains.values()}, {0.0})
        self.assertEqual({g.state for g in pb.gains.values()}, {'disabled'})

    def test_the_exact_gain_and_its_provenance_are_pinned_and_survive_restart(self):
        pol = N.NormalizationPolicy(True, -18.0, -2.0)
        dec = self.decisions(pol)
        bid = self.s.publish_build('show', policy=pol, decisions=dec)
        st = self.r.reopen()
        pb = st.published_build(bid)
        a1 = st.snapshot().library.assets[0]
        g = pb.gains[a1.asset_id]
        d = dec[a1.asset_id]
        self.assertEqual((g.state, g.gain_db, g.policy_revision), ('applied', d.gain_db, pol.revision))
        self.assertLess(g.gain_db, 0)
        self.assertEqual((g.lufs, g.true_peak_dbtp, g.true_peak_bound_dbtp), (-12.0, -1.0, d.true_peak_bound_dbtp))
        self.assertEqual((g.tool, g.method, g.target_lufs, g.ceiling_dbtp), ('ffmpeg 7.1.6', d.method, -18.0, -2.0))
        self.assertEqual(g.digest, a1.digest.value)
        quiet = pb.gains[st.snapshot().library.assets[1].asset_id]
        self.assertEqual((quiet.state, quiet.gain_db), ('unity', 0.0))            # never amplified
        self.assertEqual(pb.policy.target_lufs, -18.0)

    def test_a_later_policy_cannot_change_an_existing_build_and_a_new_publication_may_differ(self):
        pol1 = N.NormalizationPolicy(True, -18.0, -2.0)
        b1 = self.s.publish_build('show', policy=pol1, decisions=self.decisions(pol1))
        manifest = self.read_build(b1)
        gains1 = dict(self.s.published_build(b1).gains)
        pol2 = N.NormalizationPolicy(True, -23.0, -3.0)
        b2 = self.s.publish_build('show', policy=pol2, decisions=self.decisions(pol2))
        self.assertEqual(self.read_build(b1), manifest)
        st = self.r.reopen()
        self.assertEqual(dict(st.published_build(b1).gains), gains1)
        g1, g2 = (st.published_build(b).gains[st.snapshot().library.assets[0].asset_id].gain_db for b in (b1, b2))
        self.assertLess(g2, g1)                                                    # a deliberately different approved gain
        b3 = st.publish_build('show')                                              # normalisation off again: unity
        self.assertEqual({g.gain_db for g in st.published_build(b3).gains.values()}, {0.0})
        self.assertEqual(self.read_build(b1), manifest)

    def test_the_playback_plan_reads_the_pinned_gain_without_analysis_or_configuration(self):
        pol = N.NormalizationPolicy(True, -18.0, -2.0)
        dec = self.decisions(pol)
        bid = self.s.publish_build('show', policy=pol, decisions=dec)
        self.s.activate(bid, idle=True)
        st = self.r.reopen()
        st.prepare()                       # a restart proves nothing: preparation re-verifies the closure
        plan = st.playback_plan()
        a1 = st.snapshot().library.assets[0]
        self.assertEqual(plan[0].gain_db, dec[a1.asset_id].gain_db)

    def test_original_audio_bytes_are_never_modified_and_no_normalised_copy_is_made(self):
        before = {n: rd(os.path.join(self.r.root, 'objects', n)) for n in os.listdir(os.path.join(self.r.root, 'objects'))}
        pol = N.NormalizationPolicy(True, -18.0, -2.0)
        self.s.publish_build('show', policy=pol, decisions=self.decisions(pol))
        after = {n: rd(os.path.join(self.r.root, 'objects', n)) for n in os.listdir(os.path.join(self.r.root, 'objects'))}
        self.assertEqual(before, after)

    def test_an_unplayable_or_foreign_or_inconsistent_decision_refuses_publication(self):
        pol = N.NormalizationPolicy(True, -18.0, -2.0)
        good = self.decisions(pol)
        aid = next(iter(good))
        cases = {
            'missing': {k: v for k, v in good.items() if k != aid},
            'unmeasured': {**good, aid: N.decide('x', None, pol)},
            'other content': {**good, aid: N.decide('x', meas(99, -12.0, -1.0), pol)},
            'other policy': {**good, aid: N.decide('x', meas(1, -12.0, -1.0), N.NormalizationPolicy(True, -20.0, -2.0))},
            'inconsistent gain': {**good, aid: replace(good[aid], gain_db=-1.0)},
        }
        for name, dec in cases.items():
            with self.subTest(name):
                with self.assertRaises(StoreError) as c:
                    self.s.publish_build('show', policy=pol, decisions=dec)
                self.assertEqual(c.exception.code, E.GAIN_NOT_PLAYABLE)
        self.assertEqual(self.s.snapshot().builds, ())
        self.assertEqual(os.listdir(os.path.join(self.r.root, 'builds')), [])

    def test_a_bypassed_asset_is_pinned_at_unity_without_claiming_a_verified_ceiling(self):
        pol = N.NormalizationPolicy(True, -18.0, -2.0, bypass=('track 1.wav',))
        dec = self.decisions(pol)
        bid = self.s.publish_build('show', policy=pol, decisions=dec)
        g = self.s.published_build(bid).gains[self.s.snapshot().library.assets[0].asset_id]
        self.assertEqual((g.state, g.gain_db, g.lufs), ('bypassed', 0.0, None))

    def test_a_tampered_pinned_gain_is_not_loaded(self):
        pol = N.NormalizationPolicy(True, -18.0, -2.0)
        bid = self.s.publish_build('show', policy=pol, decisions=self.decisions(pol))
        p = os.path.join(self.r.root, 'builds', bid + '.json')
        os.chmod(p, 0o644)
        with open(p, 'rb') as f:
            data = f.read()
        with open(p, 'wb') as f:
            f.write(data.replace(b'"gain_db":-', b'"gain_db":+'))
        with self.assertRaises(StoreError):
            self.s.published_build(bid)


if __name__ == '__main__':
    unittest.main()
