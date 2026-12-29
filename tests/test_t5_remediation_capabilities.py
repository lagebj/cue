"""PR 39 remediation F01 and F02 on the production path (real stores, real archive files on a simulated medium; no hardware evidence).

F01  A complete Full song backup must be a faithful, independent recovery of the song. Capability provenance can only be retained with a
     published build (the accepted catalog representation has nowhere else to keep it), so a song-only archive of a song that carries
     provenance is VERIFIED but is not RECOVERABLE: it establishes neither complete coverage nor reclamation authority, and the receipt itself
     is left untouched. An archive that carries the published build restores the provenance exactly.
F02  A Full archive has two capability scopes: what restoring the WHOLE archive needs (aggregate) and what the immutable published performance
     inside it requires. A restore never turns the aggregate into the performance's requirement."""
import dataclasses
import unittest

from cue.domain import capabilities as CAP
from cue.storage import inventory as I
from cue.domain.model import Setlist
from cue.store import schema as S
from cue.domain import timing as T
from tests.pinrig import POL, PinRig
from tests.timingarchiverig import ArchRig

RESERVED = {'future_cap': {'ref': 'fixture'}}


class Base(unittest.TestCase):
    def setUp(self):
        self.a = ArchRig()
        self.addCleanup(self.a.cleanup)
        self.t, self.st = self.a.t, self.a.st
        self.t.observe(1)
        self.rec = self.t.approved('alpha', 0)

    def sem(self, pb):
        return (tuple(pb.required), tuple(pb.pins), tuple(pb.stated), dict(pb.reserved))

    def only_build(self, life):
        (b,) = life.r.store.snapshot().builds
        return life.r.store.published_build(b.build_id)

    def opaque(self, setlist, required, reserved=None):
        """A published build whose capability requirement is STATED (the production restore path), as a build restored from another release."""
        pb = self.st.published_build(self.t.publish(setlist=setlist))
        return self.st.restore_build(setlist, [(e.song_id, e.revision.revision_id) for e in pb.build.entries],
                                     {a: {k: getattr(g, k) for k in S._GAIN_KEYS} for a, g in pb.gains.items()},
                                     dataclasses.asdict(pb.policy), required=tuple(required), reserved=reserved)

    def solo(self):
        self.st.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('beta-only', 'B', ('beta',))).with_setlist(
            Setlist('alpha-only', 'A', ('alpha',))), expected_generation=self.t.gen)

    def pinned_with_cap(self):
        """A genuinely timing-pinned performance of Alpha and Beta that also states/inherits `future_cap` and carries reserved metadata."""
        self.solo()
        self.opaque('beta-only', ('future_cap',), RESERVED)
        return self.t.publish(self.t.pin(self.rec))

    def reexport(self, d, **sel):
        before = set(d.archives())
        _, tx = d.backup(**sel)
        self.assertTrue(tx['result']['ok'], tx)
        (name,) = set(d.archives()) - before
        return self.a.jload(f'{d.media_dir}/{name}/manifest.json')


class F01Recoverability(Base):
    """F01 (first review) as refined by D-T5-5: coverage never exceeds recoverability. Song-level provenance is retained independently of a build,
    so a Full song archive of a timing store IS recoverable and is carried per song; what cannot be recovered (a Performance archive, an archive
    from a legacy store, a destination that cannot represent it) establishes no complete coverage and no reclamation authority."""
    def test_the_review_reproduction_a_song_only_archive_is_recoverable_and_says_exactly_what_it_carries(self):
        bid = self.pinned_with_cap()
        self.assertIn('future_cap', self.st.published_build(bid).required)
        name, res = self.a.export('full', entity_ids=['alpha'])
        m = self.a.manifest(name)
        self.assertEqual(m['format'], 2)                                               # timing-dependent case
        self.assertEqual(m['capabilities']['songs']['alpha'], {'required': ['future_cap'], 'reserved': RESERVED})
        self.assertEqual(self.a.coverage('alpha')['state'], I.BACKED_UP)               # recoverable AND covered
        pre = self.a.life.service.plan_backup('full', self.a.life.media_id, entity_ids=['alpha'])
        self.assertTrue(pre['recoverability']['complete_backup'])
        d = self.a.dest()
        plan = self.a.plan(d, name)
        self.assertTrue(plan['executable'])                                            # restorable alone: no build is needed to carry it
        self.a.restore(d, name)
        self.assertEqual(d.r.store.song_provenance(['alpha']), {'alpha': (('future_cap',), RESERVED)})
        self.assertEqual(d.r.store.snapshot().builds, ())

    def test_the_receipt_itself_is_genuine_historical_evidence_and_is_not_rewritten(self):
        self.pinned_with_cap()
        before = self.st.snapshot().receipts
        self.a.export('full', entity_ids=['alpha'])
        (r,) = [x for x in self.st.snapshot().receipts if x not in before]
        self.assertEqual(r.status, 'verified')

    def test_a_timing_independent_song_with_reserved_metadata_is_covered_only_by_what_carries_it(self):
        self.solo()
        self.opaque('both', ('future_cap',), RESERVED)
        name, _ = self.a.export('performance', entity_ids=['beta'])
        self.assertEqual(self.a.manifest(name)['format'], 1)                           # a Performance archive carries no song-level provenance
        self.assertNotEqual(self.a.coverage('beta')['state'], I.BACKED_UP)
        name, _ = self.a.export('full', entity_ids=['beta'])
        self.assertEqual(self.a.manifest(name)['format'], 2)
        self.assertEqual(self.a.manifest(name)['capabilities']['songs']['beta']['required'], ['future_cap'])
        self.assertEqual(self.a.coverage('beta')['state'], I.BACKED_UP)

    def test_control_a_song_without_provenance_is_still_fully_backed_up(self):
        self.t.publish(self.t.pin(self.rec))
        self.a.export('full', entity_ids=['alpha', 'beta'])
        self.assertEqual(self.a.coverage('alpha')['state'], I.BACKED_UP)

    def test_the_archive_that_carries_the_build_restores_the_provenance_exactly(self):
        bid = self.pinned_with_cap()
        want = self.sem(self.st.published_build(bid))
        name, _ = self.a.export('full', setlist_id='both', build_id=bid)
        self.assertEqual(self.a.coverage('alpha')['state'], I.BACKED_UP)
        d = self.a.dest()
        self.assertTrue(self.a.plan(d, name)['executable'])
        self.a.restore(d, name)
        got = self.only_build(d)
        self.assertEqual(self.sem(got), want)                                          # nothing cleared, nothing invented
        self.assertEqual(len(d.r.store.snapshot().builds), 1)                          # exactly the archived build: none was made up
        d.restart()
        again = self.reexport(d, profile='full', setlist_id='both', build_id=got.build_id)
        self.assertEqual(again['capabilities']['reserved'], RESERVED)
        self.assertIn('future_cap', again['capabilities']['required'])
        self.assertEqual(self.sem(self.only_build(d)), want)

    def test_a_legacy_destination_refuses_the_song_and_changes_nothing(self):
        from tests.backuprig import Lifecycle
        self.pinned_with_cap()
        name, _ = self.a.export('full', entity_ids=['alpha'])
        dest = Lifecycle(media_dir=self.a.media)
        self.addCleanup(dest.cleanup)
        plan = dest.service.plan_restore(dest.media_id, name)
        self.assertFalse(plan['executable'])
        self.assertEqual(dest.r.store.snapshot().builds, ())
        self.assertEqual(dest.r.store.snapshot().library.songs, ())
        self.assertIsNone(dest.r.store.catalog.timing)


class F02PublishedPerformanceCapabilities(Base):
    def roundtrip(self, bid, profile='full'):
        name, _ = self.a.export(profile, setlist_id='both', build_id=bid)
        d = self.a.dest()
        self.a.restore(d, name)
        return name, d

    def test_the_review_reproduction_an_unpinned_build_stays_timing_independent(self):
        self.t.add_candidate(9, song='alpha')                                          # retained working timing knowledge
        bid = self.t.publish()                                                         # a build WITHOUT pins
        orig = self.st.published_build(bid)
        self.assertEqual((tuple(orig.required), orig.pins, tuple(orig.stated)), (('legacy_cue',), (), ()))
        name, d = self.roundtrip(bid)
        doc = self.a.manifest(name)
        self.assertIn('adaptive_timing', doc['capabilities']['required'])              # the ARCHIVE legitimately needs it to restore timing knowledge
        self.assertEqual((doc['build']['required'], doc['build']['stated']), (['legacy_cue'], []))   # the PERFORMANCE does not
        got = self.only_build(d)
        self.assertEqual((tuple(got.required), got.pins, tuple(got.stated)), (('legacy_cue',), (), ()))
        self.assertTrue(d.r.store.snapshot().playback[got.build_id][0])                 # activation and rollback restrictions are those of the original
        # a later publication over the same songs inherits nothing from the archive's derived requirement, and may pin explicitly
        self.assertEqual(tuple(self.publish_on(d).required), ('legacy_cue',))
        d.restart()
        self.assertEqual(self.sem(self.only_build_by(d, got.build_id)), self.sem(got))

    def publish_on(self, d, *pins):
        st = d.r.store
        sid = st.catalog.library.setlists[0].setlist_id
        return st.published_build(st.publish_build(sid, policy=POL, decisions=PinRig.decisions(d.r), timing=list(pins) if pins else None))

    def only_build_by(self, d, bid):
        return d.r.store.published_build(bid)

    def test_a_genuinely_pinned_build_keeps_its_timing_requirement(self):
        bid = self.t.publish(self.t.pin(self.rec))
        orig = self.st.published_build(bid)
        for profile in ('full', 'performance'):
            with self.subTest(profile=profile):
                _, d = self.roundtrip(bid, profile)
                got = self.only_build(d)
                self.assertEqual((tuple(got.required), len(got.pins), tuple(got.stated)), (tuple(orig.required), 1, ()))
                self.assertIn(CAP.ADAPTIVE_TIMING, got.required)
                self.assertFalse(d.r.store.snapshot().playback[got.build_id][0])        # adaptive timing is not a playback capability: never selectable

    def test_an_independently_stated_timing_requirement_is_not_stripped_without_a_pin(self):
        self.solo()
        bid = self.opaque('both', ('adaptive_timing',))
        orig = self.st.published_build(bid)
        self.assertEqual((orig.pins, 'adaptive_timing' in orig.required), ((), True))
        self.t.add_candidate(9, song='alpha')
        _, d = self.roundtrip(bid)
        got = self.only_build(d)
        self.assertEqual((got.pins, tuple(got.required)), ((), tuple(orig.required)))

    def test_inherited_unknown_capability_and_reserved_metadata_are_equivalent_after_restore_and_restart(self):
        self.solo()
        self.t.add_candidate(9, song='alpha')
        bid = self.opaque('both', ('future_cap',), RESERVED)
        orig = self.sem(self.st.published_build(bid))
        _, d = self.roundtrip(bid)
        self.assertEqual(self.sem(self.only_build(d)), orig)
        d.restart()
        self.assertEqual(self.sem(self.only_build(d)), orig)
        again = self.reexport(d, profile='full', setlist_id='both', build_id=self.only_build(d).build_id)
        self.assertEqual((again['build']['required'], again['capabilities']['reserved']), (list(orig[0]), RESERVED))

    def test_historical_and_editable_material_with_other_requirements_do_not_change_the_performance(self):
        bid = self.t.publish(self.t.pin(self.rec))
        self.t.add_candidate(11, song='beta')
        _, d = self.roundtrip(bid)
        got = self.only_build(d)
        self.assertEqual((tuple(got.required), tuple(got.stated)), (tuple(self.st.published_build(bid).required), ()))

    def test_a_subsequent_pinned_publication_after_restore_requires_timing_and_an_unpinned_one_does_not(self):
        bid = self.t.publish()
        _, d = self.roundtrip(bid)
        rec = d.r.store.catalog.timing.song('alpha').revisions[-1]
        pinned = self.publish_on(d, T.PublishedTimingPin('alpha', rec.revision_id, rec.revision_digest))
        self.assertIn(CAP.ADAPTIVE_TIMING, pinned.required)
        self.assertNotIn(CAP.ADAPTIVE_TIMING, self.publish_on(d).required)
