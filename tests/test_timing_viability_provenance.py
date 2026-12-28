"""V4T T3 (PR 37 F08): the prospective format 2 archive manifest carries the capability provenance of a published build
(`capabilities.stated`), so the ONE viability evaluator must measure it. Pure arithmetic and representation; no archive is written or
read (T5), and the staged-delivery refusals stay in force."""
import unittest
from unittest import mock

from cue.archive import performance as PF
from cue.archive import schema as A
from cue.archive import viability as V
from cue.archive import writer as W
from cue.domain.model import Setlist
from cue.store import errors as E
from cue.store import schema as S
from cue.store.errors import StoreError
from tests.pinrig import PinRig
import dataclasses


class Base(unittest.TestCase):
    def setUp(self):
        self.r = PinRig()
        self.addCleanup(self.r.cleanup)
        self.rec = self.r.approved('alpha', 0)
        self.st.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('beta-only', 'B', ('beta',))), expected_generation=self.r.gen)

    @property
    def st(self):
        return self.r.store

    def sizes(self):
        return {d: o.size for d, o in self.st.catalog.objects.items()}

    def restore_opaque(self, names):
        pb = self.st.published_build(self.r.publish(setlist='beta-only'))
        return self.st.restore_build('beta-only', [(e.song_id, e.revision.revision_id) for e in pb.build.entries],
                                     {a: {k: getattr(g, k) for k in S._GAIN_KEYS} for a, g in pb.gains.items()},
                                     dataclasses.asdict(pb.policy), required=tuple(names), reserved=None)

    def measure(self, pb, **kw):
        return V.measure_performance(self.st.catalog.library, pb, self.sizes(), self.st.catalog.timing, **kw)

    def independent_manifest(self, pb):
        """The prospective manifest rebuilt by the test from the SAME real pieces, with the provenance field written out in full."""
        held = {p.song_id: __import__('cue.store.timing_records', fromlist=['x']).TimingSong(
            revisions=(self.st.catalog.timing.song(p.song_id).revision(p.revision_id),)) for p in pb.pins}
        src = PF.source_from_build(self.st.catalog.library, pb, 'performance', sizes=self.sizes(), timing=held)
        closure = src.closure()
        doc = W.manifest_document(src, {d: {'size': src.sizes[d], 'chunks': []} for d in closure}, V._ID, '2000-01-01T00:00:00Z', 'unreliable')
        doc['writer']['version'] = V._wide(32)
        doc['capabilities']['required'] = sorted(set(src.required) | {'adaptive_timing'})
        doc['capabilities']['stated'] = list(pb.stated)
        doc['format'] = 2
        doc['timing'] = V.TB.block(held, [(p.song_id, p.revision_id, p.revision_digest) for p in pb.pins])
        return V._json_len(doc) + sum(V.chunk_list_bytes(n, V.CHUNK_SIZE) for n in self.sizes_of(closure, src))

    @staticmethod
    def sizes_of(closure, src):
        return [src.sizes[d] for d in closure]


class RepresentationTests(Base):
    def test_an_empty_stated_list_is_part_of_the_format_2_representation(self):
        pb = self.st.published_build(self.r.publish(self.r.pin(self.rec)))
        self.assertEqual(pb.stated, ())
        self.assertEqual(self.measure(pb).manifest, self.independent_manifest(pb))
        m1 = V.measure_source(PF.source_from_build(self.st.catalog.library, pb, 'performance', sizes=self.sizes()))
        self.assertNotIn('stated', str(m1))                                         # without a timing block it is the format 1 manifest
        self.assertEqual(len(',"stated":[]'), 12)                                   # the review's reproduced difference, now measured

    def test_the_measurement_never_under_estimates_the_serialised_representation(self):
        for names in ((), ('adaptive_timing',), ('adaptive_timing', 'future_cap')):
            if names:
                self.restore_opaque(names)
            pb = self.st.published_build(self.r.publish(self.r.pin(self.rec)))
            self.assertGreaterEqual(self.measure(pb).manifest, self.independent_manifest(pb), names)
            self.assertEqual(self.measure(pb).manifest, self.independent_manifest(pb), names)       # and it is exact when the set is known

    def test_distinct_stated_sets_with_identical_effective_requirements_measure_differently(self):
        derived_only = self.st.published_build(self.r.publish(self.r.pin(self.rec)))
        self.restore_opaque(('adaptive_timing',))
        stated = self.st.published_build(self.r.publish(self.r.pin(self.rec)))
        self.assertEqual(derived_only.required, stated.required)
        self.assertEqual((derived_only.stated, stated.stated), ((), ('adaptive_timing',)))
        self.assertGreater(self.measure(stated).manifest, self.measure(derived_only).manifest)
        self.assertEqual(self.measure(stated).manifest, self.independent_manifest(stated))       # each exact for its own persisted set
        self.assertEqual(self.measure(derived_only).manifest, self.independent_manifest(derived_only))

    def test_an_unknown_stated_set_is_bounded_by_the_required_set_never_below_the_exact_one(self):
        self.restore_opaque(('adaptive_timing', 'future_cap'))
        pb = self.st.published_build(self.r.publish(self.r.pin(self.rec)))
        src = PF.source_from_build(self.st.catalog.library, pb, 'performance', sizes=self.sizes(),
                                   timing={p.song_id: __import__('cue.store.timing_records', fromlist=['x']).TimingSong(
                                       revisions=(self.st.catalog.timing.song(p.song_id).revision(p.revision_id),)) for p in pb.pins})
        unknown = dataclasses.replace(src, stated=None)
        held = {p.song_id: __import__('cue.store.timing_records', fromlist=['x']).TimingSong(
            revisions=(self.st.catalog.timing.song(p.song_id).revision(p.revision_id),)) for p in pb.pins}
        pins = [(p.song_id, p.revision_id, p.revision_digest) for p in pb.pins]
        self.assertGreaterEqual(V.measure_source(unknown, held, pins).manifest, V.measure_source(src, held, pins).manifest)
        self.assertLess(V.measure_source(dataclasses.replace(src, stated=()), held, pins).manifest, V.measure_source(src, held, pins).manifest)

    def test_chunk_arithmetic_and_every_other_dimension_are_unchanged(self):
        pb = self.st.published_build(self.r.publish(self.r.pin(self.rec)))
        a = self.measure(pb)
        self.restore_opaque(('adaptive_timing',))
        b = self.measure(self.st.published_build(self.r.publish(self.r.pin(self.rec))))
        for dim in V.DIMENSIONS:
            if dim not in ('manifest', 'evidence', 'intent', 'required_capabilities'):
                self.assertEqual(a.get(dim), b.get(dim), dim)
        self.assertEqual(a.required_capabilities, b.required_capabilities)

    def test_a_format_1_manifest_has_no_provenance_field_and_is_unchanged(self):
        plain = self.st.published_build(self.r.publish())
        src = PF.source_from_build(self.st.catalog.library, plain, 'performance', sizes=self.sizes())
        doc = W.manifest_document(src, {d: {'size': src.sizes[d], 'chunks': []} for d in src.closure()}, V._ID, '2000-01-01T00:00:00Z', 'unreliable')
        self.assertEqual(sorted(doc['capabilities']), ['required', 'reserved'])
        self.assertEqual(doc['format'], 1)


class BoundaryTests(Base):
    def refused_at(self, limit):
        before = self.r.state()
        with mock.patch.dict(V.LIMITS, {'manifest': limit}), self.assertRaises(StoreError) as c:
            self.r.publish(self.r.pin(self.rec))
        self.assertEqual((c.exception.code, c.exception.detail['scope']), (E.BACKUP_NOT_VIABLE, 'performance'))
        self.assertEqual(c.exception.detail['reasons'], [['manifest', 'NEWLY_UNRECOVERABLE']])
        self.assertEqual(self.r.state(), before)
        return c.exception.detail['measure']['manifest']

    def test_the_manifest_boundary_includes_the_provenance_field_and_one_byte_beyond_is_refused(self):
        m = self.refused_at(1)
        with mock.patch.dict(V.LIMITS, {'manifest': m}):
            bid = self.r.publish(self.r.pin(self.rec))
        self.assertEqual(self.measure(self.st.published_build(bid)).manifest, m)
        self.refused_at(m - 1)
        self.refused_at(m - 12)         # the size the evaluator reported BEFORE the provenance field was accounted: no longer admitted

    def test_a_nonempty_stated_set_moves_the_boundary_by_exactly_its_serialised_length(self):
        base = self.refused_at(1)
        self.restore_opaque(('adaptive_timing', 'future_cap'))
        with_stated = self.refused_at(1)
        self.assertGreater(with_stated, base)
        with mock.patch.dict(V.LIMITS, {'manifest': with_stated}):
            pb = self.st.published_build(self.r.publish(self.r.pin(self.rec)))
        self.assertEqual(self.measure(pb).manifest, self.independent_manifest(pb))


class FullScopeTests(Base):
    def test_a_full_song_export_accounts_for_the_inherited_provenance_in_its_stated_list(self):
        self.r.observe(0, song='alpha')
        none = V.measure(self.st.catalog.library, ['alpha'], self.sizes(), self.st.catalog.timing)
        names = ('future_cap', 'other_cap')
        some = V.measure(self.st.catalog.library, ['alpha'], self.sizes(), self.st.catalog.timing, required=names)
        listed = len('"future_cap","other_cap"')
        self.assertGreaterEqual(some.manifest - none.manifest, 2 * listed - 1)      # once in `required`, once in `stated`
        self.assertEqual(some.required_capabilities - none.required_capabilities, 2)

    def test_the_projected_state_admission_sees_the_additional_provenance_footprint(self):
        self.r.observe(0, song='alpha')
        before = self.st._viability_measure(self.st.catalog, ['alpha'])
        self.restore_opaque(('future_cap',))
        pb = self.st.published_build(self.r.publish(self.r.pin(self.rec)))
        after = self.st._viability_measure(self.st.catalog, ['alpha'])
        self.assertGreater(after.manifest, before.manifest)
        self.assertIn('future_cap', pb.stated)


class StagedDeliveryTests(Base):
    def test_a_timing_dependent_export_is_still_refused_by_the_writer_path(self):
        from tests.backuprig import Lifecycle
        from cue.backup.service import ServiceError
        life = Lifecycle(store_rig=self.r)
        self.addCleanup(life.cleanup)
        bid = self.r.publish(self.r.pin(self.rec))
        with self.assertRaises(ServiceError) as c:
            life.service.plan_backup('performance', life.media_id, setlist_id='both', build_id=bid)
        self.assertEqual(c.exception.detail['reason'], E.TIMING_BACKUP_UNSUPPORTED)


if __name__ == '__main__':
    unittest.main()
