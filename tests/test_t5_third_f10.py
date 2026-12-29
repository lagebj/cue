"""PR 39 third remediation F10 / D-T5-8: a digest identifies musical structure but is not reconstructable musical structure.

The original reproduction runs through the real store, coverage inventory, archive writer and reader and restore path: an association established
against an unpublished draft that is then replaced. A record that retains its bounded portable description is genuinely recoverable and the song is
completely backed up; a record that holds only a digest is historical evidence, never complete coverage and never reclamation authority."""
import unittest
from dataclasses import replace

from cue.domain import timing as T
from cue.domain.model import Cue, Extent, Layer, Termination
from cue.storage import inventory as I
from cue.store import timing_records as TR
from tests.test_t5_remediation_associations import Base as _Base
from tests.timingarchiverig import make_digest_only_context


class Base(_Base):
    def setUp(self):
        super().setUp()
        self.t.add_candidate(6, song='alpha')                                     # a NEW candidate: established now, with its context

    def ts(self, st=None):
        return (st or self.st).catalog.timing.song('alpha')

    def modified(self):
        c1, c2 = self.cues()
        return [c1, replace(c2, layers=tuple(replace(l, bus='B') for l in c2.layers))]

    def cov(self, life=None):
        return self.a.coverage('alpha', life)


class Reproduction(Base):
    def setUp(self):
        _Base.setUp(self)                                                         # the association of each test is established below, against its own draft

    """1. modify a cue in a working draft; 2. establish an association against it; 3. replace the draft; 4. export Full; 5. restore elsewhere."""

    def reproduce(self):
        self.draft(self.modified())
        self.t.add_candidate(8, song='alpha')                                    # established against the MODIFIED draft
        self.draft(self.cues())                                                   # the draft is replaced: that structure is no longer retained anywhere
        return self.ts()

    def test_the_retained_description_makes_the_meaning_genuinely_recoverable(self):
        ts = self.reproduce()
        d2 = ts.context['p2']
        self.assertIsNotNone(d2[2])                                               # the portable description itself was retained
        self.assertEqual(self.state()['structure_not_retained'], [])
        self.assertEqual(self.state()['state'], 'stale')                          # historical, inactive, never adopted
        self.assertFalse(self.state()['active'])
        name = self.full('alpha', 'beta')
        dest = self.a.dest()
        self.a.restore(dest, name)
        got = dest.r.store.catalog.timing.song('alpha')
        self.assertEqual(dict(got.context), dict(ts.context))                     # the original meaning, byte for byte, after restore
        self.assertEqual(self.cov()['state'], 'backed_up')
        self.assertFalse(self.cov()['unrecoverable'])

    def test_a_digest_only_association_is_not_reconstructable_and_never_complete_coverage(self):
        self.reproduce()
        self.full('alpha', 'beta')                                                # a Full backup made while the meaning was retained: a receipt exists
        self.assertEqual(self.cov()['state'], 'backed_up')
        make_digest_only_context(self.st)                                         # the second-remediation form: identifies, cannot reconstruct
        st = self.state()
        self.assertEqual((st['state'], st['structure_not_retained']), ('unreconstructable', ['p2']))
        cov = self.cov()
        self.assertNotEqual(cov['state'], 'backed_up')
        self.assertFalse(cov['covers_editing'])                                   # the review's reproduction can no longer report backed_up / covers_editing
        from cue.backup.service import ServiceError
        with self.assertRaises(ServiceError) as e:
            self.a.life.backup('full', entity_ids=['alpha', 'beta'])
        self.assertEqual(e.exception.detail['reason'] if hasattr(e.exception, 'detail') else None, 'TIMING_ASSOCIATION_UNRECONSTRUCTABLE')

    def test_reclamation_eligibility_is_withheld_for_the_unrecoverable_form_and_granted_for_the_retained_one(self):
        self.reproduce()
        name = self.full('alpha', 'beta')
        self.assertTrue(self.cov()['covers_editing'])
        make_digest_only_context(self.st)
        self.assertFalse(self.cov()['covers_editing'])



class Representation(Base):
    def test_where_the_original_structure_is_still_retained_a_digest_alone_suffices(self):
        c1, c2 = self.cues()
        self.draft([c2, c1])                                                     # reordered: the ORIGINAL structure is still the published revision
        make_digest_only_context(self.st)
        st = self.state()
        self.assertEqual((st['state'], st['structure_not_retained']), ('stale', []))

    def test_the_description_is_the_bounded_portable_meaning_independent_of_local_identity(self):
        ts = self.ts()
        _, _, desc = ts.context['p1']
        self.assertEqual(set(desc), {'termination', 'layers'})
        self.assertNotIn('alpha', T.canonical_json(desc).decode())                 # no cue, layer, asset or song identifier
        TR.check_description(desc, ts.context['p1'][1])
        self.assertLessEqual(len(T.canonical_json(desc)), TR.MAX_CONTEXT_DESCRIPTION_BYTES)

    def test_malformed_or_inconsistent_context_is_refused(self):
        _, meaning, desc = self.ts().context['p1']
        bad = [dict(desc, extra=1), dict(desc, termination='nope'), {'termination': 'finite', 'layers': [{'content': 'x', 'bus': 'A', 'extent': 'finite'}]},
               dict(desc, layers=desc['layers'] + [dict(desc['layers'][0], bus='A' * 100)])]
        for b in bad:
            with self.assertRaises(ValueError):
                TR.check_description(b, meaning)
        with self.assertRaises(ValueError):
            TR.check_description(desc, 'ab' * 32)                                  # a description that is not the meaning it claims
        with self.assertRaises(ValueError):
            TR.parse_context({'ordinal': 1, 'meaning': meaning, 'description': desc, 'x': 1})

    def test_an_archive_whose_description_does_not_match_its_meaning_is_refused(self):
        name = self.full('alpha', 'beta')
        self.a.forge(name, lambda doc: doc['timing']['working']['alpha']['context']['p1']['description'].update(termination='operator_ended'))
        d = self.a.dest()
        from cue.backup.service import ServiceError
        try:
            plan = self.a.plan(d, name)
        except ServiceError as e:
            self.assertTrue(e.code)                                               # refused as an invalid archive before any plan
            return
        rows = {r['song']: r for r in plan['songs']}
        self.assertNotEqual(rows['alpha']['action'], 'restore')                   # the song is refused, never partly restored
        self.assertTrue(rows['alpha'].get('reason'))

    def test_the_context_is_part_of_the_reconstruction_identity_and_is_stored_once_per_passage(self):
        name = self.full('alpha', 'beta')
        m = self.a.manifest(name)
        ctx = m['timing']['working']['alpha']['context']
        self.assertTrue(all('description' in c for c in ctx.values()))
        again = self.a.manifest(self.full('alpha', 'beta'))
        self.assertEqual(again['timing']['working']['alpha']['context'], ctx)

    def test_an_oversized_cue_meaning_is_kept_digest_only_and_never_truncated(self):
        c1, c2 = self.cues()
        big = replace(c2, layers=tuple(Layer(f'big-{i}', c2.layers[0].asset_id, 'B' * 40, Extent.FINITE) for i in range(24)), termination=Termination.FINITE)
        self.draft([c1, big])
        ctx = TR.context_of(self.lib.song('alpha'), self.st.catalog.library, {'p2': big.cue_id})
        self.assertEqual(len(ctx['p2']), 3)
        self.assertIsNone(ctx['p2'][2])

    def test_a_legacy_association_without_context_is_not_given_one_and_keeps_its_conservative_state(self):
        from tests.timingarchiverig import make_legacy_associations
        make_legacy_associations(self.st)
        self.assertEqual(dict(self.ts().context), {})
        c1, c2 = self.cues()
        self.draft([c2, c1])
        self.assertEqual(self.state()['state'], 'unreconstructable')

    def test_a_performance_archive_carries_no_working_context(self):
        bid = self.t.publish(self.t.pin(self.rec))
        name, _ = self.a.export('performance', setlist_id='both', build_id=bid)
        self.assertEqual(self.a.manifest(name)['timing']['working'], {})

    def test_conflict_copy_restore_keeps_the_original_meaning_under_remapped_identities(self):
        name = self.full('alpha', 'beta')
        d = self.a.dest()
        self.a.restore(d, name)
        self.a.restore(d, name)
        copies = [s for s in d.r.store.catalog.library.songs if s.song_id.startswith('alpha.')]
        self.assertEqual(len(copies), 1)
        got = d.r.store.catalog.timing.song(copies[0].song_id)
        self.assertEqual(dict(got.context), dict(self.ts().context))

    def test_the_retained_description_is_measured_by_the_one_viability_evaluator_and_never_underestimated(self):
        import os
        from cue.archive import viability as V
        name = self.full('alpha', 'beta')
        from cue.store import fsio
        doc = self.a.manifest(name)
        doc.pop('receipt', None)                                                   # the evidence record is measured separately (`Measure.evidence`)
        actual = len(fsio.dumps(doc))
        cat = self.st.catalog
        sizes = {d: o.size for d, o in cat.objects.items()}
        m = self.st._viability_measure(cat, ['alpha', 'beta'])                     # the store's own admission measurement, as used before every commit
        self.assertGreaterEqual(m.manifest, actual)                                # the measured manifest covers the real one
        stripped = {sid: replace(ts, context={k: c[:2] + (None,) for k, c in ts.context.items()}) for sid, ts in cat.timing.songs.items()}
        cat2 = replace(cat, timing=TR.TimingCatalog(stripped, cat.timing.provenance)) if hasattr(cat, '__dataclass_fields__') else None
        m2 = self.st._viability_measure(cat2, ['alpha', 'beta'])
        self.assertGreater(m.manifest, m2.manifest)                                # the descriptions are accounted for

    def test_the_catalog_admission_measures_the_projected_catalog_with_the_descriptions(self):
        from cue.store import timing_records as TRR
        full = len(__import__('json').dumps(TRR.encode(self.st.catalog.timing)))
        cat = self.st.catalog
        stripped = TR.TimingCatalog({sid: replace(ts, context={k: c[:2] + (None,) for k, c in ts.context.items()}) for sid, ts in cat.timing.songs.items()},
                                    cat.timing.provenance)
        self.assertGreater(full, len(__import__('json').dumps(TRR.encode(stripped))))

    def test_restart_and_reexport_keep_the_description(self):
        name = self.full('alpha', 'beta')
        d = self.a.dest()
        self.a.restore(d, name)
        d.restart()
        before = set(d.archives())
        _, tx = d.backup('full', entity_ids=['alpha', 'beta'])
        self.assertTrue(tx['result']['ok'], tx)
        (n2,) = set(d.archives()) - before
        self.assertEqual(self.a.jload(f'{d.media_dir}/{n2}/manifest.json')['timing']['working']['alpha']['context'],
                         self.a.manifest(name)['timing']['working']['alpha']['context'])


if __name__ == '__main__':
    unittest.main()
