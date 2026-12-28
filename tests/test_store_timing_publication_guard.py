"""V4T T2 third remediation (F15): publication and restoration change the capability provenance every included song inherits, so the
PROJECTED build is an input to the complete Full scope of each timing-bearing song it includes. Production store interfaces, the real
evaluator and the real archive limits on a real temporary store; refusals change nothing. Individual-song Full admission only: the
build's own Performance closure with timing pins is T3."""
import dataclasses
import os
import unittest
from unittest import mock

from cue import normalization as N
from cue.archive import schema as A
from cue.archive import viability as V
from cue.domain.model import Setlist
from cue.backup import service as S
from cue.store import errors as E
from cue.store.errors import StoreError
from tests.storerig import rd
from tests.test_store_publication import meas
from tests.timingstorerig import TimingRig

POL = N.NormalizationPolicy(True, -18.0, -2.0)


def tree(root):
    out = {}
    for base, _, names in os.walk(root):
        for n in names:
            p = os.path.join(base, n)
            out[os.path.relpath(p, root)] = rd(p)
    return out


class Base(unittest.TestCase):
    SONGS = ('alpha', 'beta')

    def setUp(self):
        self.r = TimingRig(enable=True, songs=self.SONGS)
        self.addCleanup(self.r.cleanup)
        self.st.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('beta-only', 'B', ('beta',))).with_setlist(
            Setlist('both', 'AB', self.SONGS)), expected_generation=self.r.gen)

    @property
    def st(self):
        return self.r.store

    def decisions(self):
        return {a.asset_id: N.decide(a.label, meas(10 + k, -12.0 - k, -1.0 - k / 4), POL)
                for k, a in enumerate(self.st.catalog.library.assets)}

    def publish(self, setlist='both'):
        return self.st.publish_build(setlist, policy=POL, decisions=self.decisions())

    def restore_beta(self, extra, reserved=None, new_id=None):
        """Re-create a Beta-only build that carries `extra` additional required capability names (an archive of such a build)."""
        bid = self.st.publish_build('beta-only', policy=POL, decisions=self.decisions())
        pb = self.st.published_build(bid)
        return self.st.restore_build('beta-only', [(e.song_id, e.revision.revision_id) for e in pb.build.entries],
                                     {a: {k: getattr(g, k) for k in S._GAIN_FIELDS} for a, g in pb.gains.items()},
                                     dataclasses.asdict(pb.policy), required=tuple(extra), reserved=reserved, build_id=new_id)

    def built(self, bid):
        return self.st.catalog.build(bid)

    def names(self, n):
        return tuple(f'cap{i:02d}' for i in range(n))

    def alpha(self, projected=None):
        return self.st._viability_measure(self.st.catalog, ['alpha'], projected)

    def state(self):
        return (self.st.catalog.generation, self.st.selection.seq if self.st.selection else 0, tree(self.r.root))

    def refused(self, fn, song='alpha'):
        before = self.state()
        with self.assertRaises(StoreError) as c:
            fn()
        self.assertEqual(c.exception.code, E.BACKUP_NOT_VIABLE, c.exception.detail)
        self.assertEqual(c.exception.detail['song_id'], song)
        self.assertEqual(self.state(), before, 'a refused operation changes nothing')
        return c.exception.detail


class ReproductionTests(Base):
    def test_the_32_to_33_capability_reproduction_is_refused_by_ordinary_publication(self):
        self.restore_beta(self.names(A.MAX_REQUIRED_CAPABILITIES - 1))        # beta's retained build: 31 additional inherited requirements
        self.r.observe(0, song='alpha')
        before = self.alpha()
        self.assertEqual((before.required_capabilities, before.violations()), (2, ()))      # legacy playback + adaptive_timing
        detail = self.refused(self.publish)
        self.assertIn(['required_capabilities', 'NEWLY_UNRECOVERABLE'], detail['reasons'])
        self.assertEqual(detail['cause'], 'BUILD_PROVENANCE')
        self.assertEqual(detail['before_measure']['required_capabilities'], 2)
        self.assertEqual(detail['projected_measure']['required_capabilities'], A.MAX_REQUIRED_CAPABILITIES + 1)
        self.assertEqual(detail['limits']['required_capabilities'], A.MAX_REQUIRED_CAPABILITIES)

    def test_one_fewer_inherited_requirement_is_exactly_viable(self):
        self.restore_beta(self.names(A.MAX_REQUIRED_CAPABILITIES - 2))
        self.r.observe(0, song='alpha')
        self.assertIsNotNone(self.built(self.publish()))
        self.assertEqual(self.alpha().required_capabilities, A.MAX_REQUIRED_CAPABILITIES)
        self.assertEqual(self.alpha().violations(), ())

    def test_the_refusal_leaves_timing_and_builds_intact_and_the_scope_is_still_viable(self):
        self.restore_beta(self.names(A.MAX_REQUIRED_CAPABILITIES - 1))
        self.r.observe(0, song='alpha')
        builds = len(self.st.catalog.builds)
        self.refused(self.publish)
        self.assertEqual(len(self.st.catalog.builds), builds)
        self.assertFalse(self.st.catalog.timing.song('alpha').empty)
        self.assertEqual(self.alpha().violations(), ())


class AdmissionInvariantTests(Base):
    def test_a_publication_that_adds_capabilities_but_keeps_the_song_viable_is_accepted(self):
        self.restore_beta(self.names(3))
        self.r.observe(0, song='alpha')
        bid = self.publish()
        self.assertIsNotNone(self.st.catalog.build(bid))
        self.assertEqual(self.alpha().violations(), ())

    def test_inherited_reserved_metadata_that_makes_the_manifest_newly_oversized_is_refused(self):
        self.restore_beta((), reserved={'x': {'k': 'v'}})
        self.r.observe(0, song='alpha')
        m = self.alpha()
        with mock.patch.dict(V.LIMITS, {'manifest': m.manifest + 1, 'reserved_bytes': 10 ** 6}):
            self.assertEqual(self.alpha().violations(), ())
            detail = self.refused(self.publish)
        self.assertIn(['manifest', 'NEWLY_UNRECOVERABLE'], detail['reasons'])

    def test_a_publication_that_worsens_an_existing_violation_is_refused(self):
        self.restore_beta(self.names(2))
        self.r.observe(0, song='alpha')
        with mock.patch.dict(V.LIMITS, {'required_capabilities': 1}):                # alpha already violates (legacy + adaptive)
            self.assertIn('required_capabilities', self.alpha().violations())
            detail = self.refused(self.publish)
        self.assertIn(['required_capabilities', 'WORSENED'], detail['reasons'])

    def test_a_publication_that_leaves_an_existing_violation_unchanged_is_accepted(self):
        self.r.observe(0, song='alpha')
        with mock.patch.dict(V.LIMITS, {'required_capabilities': 1}):
            self.assertIn('required_capabilities', self.alpha().violations())
            self.assertIsNotNone(self.built(self.publish()))

    def test_an_improving_publication_is_accepted(self):
        self.r.observe(0, song='alpha')
        with mock.patch.dict(V.LIMITS, {'required_capabilities': 1}):
            self.assertIsNotNone(self.built(self.publish('both')))

    def test_every_affected_timing_song_is_evaluated_by_the_same_evaluator(self):
        self.restore_beta(self.names(3))
        self.r.observe(0, song='alpha')
        self.r.observe(0, song='beta')
        seen = []
        real = type(self.st)._viability_measure

        def spy(store, cat, ids, projected=None):
            seen.append((tuple(ids), projected is not None))
            return real(store, cat, ids, projected)
        with mock.patch.object(type(self.st), '_viability_measure', spy):
            self.publish()
        self.assertEqual({i for i, p in seen if p}, {('alpha',), ('beta',)})

    def test_a_publication_involving_only_unrelated_songs_is_not_blocked_by_an_oversized_timing_song(self):
        self.r.observe(0, song='alpha')
        with mock.patch.dict(V.LIMITS, {'manifest': 1}):                       # alpha's scope is oversized under this limit
            self.assertIsNotNone(self.built(self.publish('beta-only')))

    def test_a_timing_independent_publication_keeps_its_behaviour(self):
        self.restore_beta(self.names(A.MAX_REQUIRED_CAPABILITIES - 2))          # no timing record anywhere
        self.assertIsNotNone(self.built(self.publish()))

    def test_unknown_projected_provenance_refuses(self):
        self.r.observe(0, song='alpha')
        with mock.patch.object(type(self.st), '_inherited_capabilities',
                               side_effect=StoreError(E.CAPABILITY_PROVENANCE, 'unknown', {})):
            before = self.state()
            with self.assertRaises(StoreError):
                self.publish()
            self.assertEqual(self.state(), before)


class RestorationTests(Base):
    def gains(self):
        pinned, pol = self.st._pin_gains(self.st.catalog.library.resolve('both', 'b' * 8 + '-0000-4000-8000-000000000000'), POL, self.decisions())
        return {a: {k: getattr(g, k) for k in S._GAIN_FIELDS} for a, g in pinned.items()}, dataclasses.asdict(pol)

    def restore(self, extra):
        gains, pol = self.gains()
        entries = [(s, self.st.catalog.library.song(s).revisions[-1].revision_id) for s in self.SONGS]
        return self.st.restore_build('both', entries, gains, pol, required=tuple(extra), reserved=None)

    def test_a_restored_build_carrying_excess_capabilities_is_refused_for_an_included_timing_song(self):
        self.r.observe(0, song='alpha')
        self.refused(lambda: self.restore(self.names(A.MAX_REQUIRED_CAPABILITIES - 1)))

    def test_a_restore_that_stays_viable_is_accepted(self):
        self.r.observe(0, song='alpha')
        self.assertIsNotNone(self.built(self.restore(self.names(3))))

    def test_the_atomic_library_and_build_restoration_is_refused_without_committing_either_part(self):
        self.r.observe(0, song='alpha')
        gains, pol = self.gains()
        entries = [(s, self.st.catalog.library.song(s).revisions[-1].revision_id) for s in self.SONGS]
        spec = {'setlist_id': 'both', 'build_id': None, 'entries': entries, 'gains': gains, 'policy': pol,
                'required': list(self.names(A.MAX_REQUIRED_CAPABILITIES - 1)), 'reserved': {}}
        self.refused(lambda: self.st.commit_library(sources=[self.r.source(77)], restored_build=spec, expected_generation=self.r.gen))
        self.assertEqual(self.st.catalog.builds, ())


if __name__ == '__main__':
    unittest.main()
