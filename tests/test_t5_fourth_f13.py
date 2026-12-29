"""PR 39 fourth remediation F13 / D-T5-7: a Full archive can carry more than the approved performance it contains, and a restore never lets the
performance acquire what the archive's other material needs.

The archive has two capability scopes: what restoring EVERYTHING it carries needs, and what the immutable published performance requires. The one
authoritative decision (`archive.writer.format_of`, fed by `archive.performance.source_from_build` and applied by the backup service at planning and
execution alike) is: a format that cannot state the two scopes separately is used only when they are the same; a timing-capable store writes format 2,
which states them separately; anything else is refused before a byte is written. The tests assert INVARIANTS (the restored performance equals the original
in every immutable respect, or the operation is refused), parameterised over structural capabilities, not one fix per capability name. Real store, backup
service, archive writer, reader and restore path on a simulated medium; no hardware evidence."""
import dataclasses
import unittest
from dataclasses import replace

from cue import normalization as N
from cue.archive import schema as A
from cue.archive import writer as W
from cue.backup import service as S
from cue.domain import capabilities as CAP
from cue.domain.model import Cue, Extent, Layer, SongRevision, Termination
from cue.storage import inventory as I
from tests.backuprig import Lifecycle
from tests.test_backup_published_build import decisions
from tests.test_t5_remediation_capabilities import Base as TimingBase, RESERVED
from tests import v43rig as V


def structural(kind):
    """A function turning the cues of a revision into a revision needing a structural capability, by kind; the expectation is always DERIVED by
    `capabilities.required_for_revisions`, never named in a test."""
    def bus(c):
        return replace(c, layers=tuple(replace(l, bus='B') for l in c.layers))

    def composite(c):
        return replace(c, termination=Termination.FINITE)

    def sustained(c):
        return replace(c, termination=Termination.OPERATOR_ENDED, layers=tuple(replace(l, extent=Extent.INDEFINITE) for l in c.layers))
    return {'bus_routing': bus, 'composite': composite, 'sustained': sustained,
            'multiple': lambda c: sustained(bus(c))}[kind]


KINDS = ('bus_routing', 'composite', 'sustained', 'multiple')


def add_revision(store, gen, song, kind, rid='r9'):
    """A subsequent RETAINED revision of `song` (not pinned by any build)."""
    fn = structural(kind)

    def edit(lib, new):
        out = []
        for s in lib.songs:
            if s.song_id == song:
                s = replace(s, revisions=s.revisions + (SongRevision(rid, tuple(fn(c) for c in s.revisions[0].cues)),))
            out.append(s)
        return replace(lib, songs=tuple(out))
    store.commit_library(edit=edit, expected_generation=gen)


def immutable(pb):
    """Everything immutable and approved about a published performance (local identity remapping is accepted: song, revision and cue content)."""
    return {'required': tuple(pb.required), 'stated': tuple(pb.stated), 'reserved': dict(pb.reserved), 'pins': tuple(pb.pins),
            'gains': {k: dataclasses.astuple(g) for k, g in pb.gains.items()}, 'policy': dataclasses.astuple(pb.policy),
            'entries': tuple((e.song_id, e.revision.cues) for e in pb.build.entries)}


class TimingSource(TimingBase):
    """A timing-capable source store (format 2 can state the two scopes separately)."""

    def historical(self, kind='bus_routing', song='alpha'):
        old = self.t.publish()
        add_revision(self.st, self.t.gen, song, kind)
        return old

    def restored(self, bid, profile='full', enable=True, setlist_id='both'):
        name, _ = self.a.export(profile, setlist_id=setlist_id, build_id=bid)
        d = self.a.dest(enable=enable)
        self.a.restore(d, name)
        (b,) = d.r.store.snapshot().builds
        return name, d, d.r.store.published_build(b.build_id)


class Reproduction(TimingSource):
    def test_every_structural_capability_leaves_the_restored_performance_unchanged(self):
        for kind in KINDS:
            with self.subTest(kind=kind):
                self.setUp()
                old = self.historical(kind)
                orig = self.st.published_build(old)
                derived = set(CAP.required_for_library(self.st.snapshot().library)) - {'legacy_cue'}
                self.assertTrue(derived)                                                     # the archive DOES need more than the build
                name, d, got = self.restored(old)
                m = self.a.manifest(name)
                self.assertEqual(m['format'], 2)                                             # the two scopes are stated separately
                self.assertTrue(derived <= set(m['capabilities']['required']))               # the archive honestly requires its other material
                self.assertEqual(immutable(got), immutable(orig))                            # the performance did not acquire anything
                self.assertFalse(derived & set(got.required))

    def test_a_legacy_destination_never_receives_the_performance_with_other_requirements(self):
        old = self.historical()
        name, _ = self.a.export('full', setlist_id='both', build_id=old)
        d = self.a.dest(enable=False)
        plan = self.a.plan(d, name)
        self.assertFalse(plan['build']['will_be_restored'])                                      # a store that cannot keep timing never takes the build
        self.assertFalse(plan['build']['performance_recoverable'])
        self.a.restore(d, name)
        self.assertEqual(d.r.store.snapshot().builds, ())                                         # nothing was made up

    def test_full_and_performance_exports_of_the_same_historical_build_agree(self):
        old = self.historical()
        orig = self.st.published_build(old)
        pname, _, perf = self.restored(old, 'performance', enable=False)
        self.assertEqual(self.a.manifest(pname)['format'], 1)                                  # representable faithfully: format 1 as V4.3 wrote it
        _, _, full = self.restored(old, 'full')
        self.assertEqual(immutable(perf)['required'], immutable(orig)['required'])
        self.assertEqual(immutable(full), immutable(orig))

    def test_a_multi_song_build_where_only_one_song_adds_a_requirement(self):
        old = self.historical('bus_routing', song='beta')
        orig = self.st.published_build(old)
        _, _, got = self.restored(old)
        self.assertEqual(immutable(got), immutable(orig))

    def test_newer_retained_builds_with_opaque_capabilities_and_reserved_metadata(self):
        self.solo()
        old = self.t.publish()
        self.opaque('alpha-only', ('future_cap',), RESERVED)
        add_revision(self.st, self.t.gen, 'beta', 'sustained')
        orig = self.st.published_build(old)
        _, _, got = self.restored(old)
        self.assertEqual(immutable(got), immutable(orig))
        self.assertEqual(dict(got.reserved), {})

    def test_a_pinned_historical_build_with_a_newer_structural_revision(self):
        self.solo()
        old = self.t.publish(self.t.pin(self.rec))
        add_revision(self.st, self.t.gen, 'beta', 'bus_routing')
        orig = self.st.published_build(old)
        name, _, got = self.restored(old)
        self.assertEqual(immutable(got), immutable(orig))

    def test_restore_restart_and_reexport_keep_the_performance_exact(self):
        old = self.historical()
        orig = self.st.published_build(old)
        _, d, got = self.restored(old)
        d.restart()
        again = self.reexport(d, profile='full', setlist_id='both', build_id=got.build_id)
        self.assertEqual(again['format'], 2)
        (b,) = d.r.store.snapshot().builds
        self.assertEqual(immutable(d.r.store.published_build(b.build_id)), immutable(orig))
        perf = self.reexport(d, profile='performance', setlist_id='both', build_id=got.build_id)
        self.assertEqual((perf['format'], perf['capabilities']['required']), (1, ['legacy_cue']))

    def test_backup_coverage_is_complete_and_reconciles(self):
        old = self.historical()
        self.a.export('full', setlist_id='both', build_id=old)
        for song in ('alpha', 'beta'):
            cov = self.a.coverage(song)
            self.assertEqual(cov['state'], I.BACKED_UP, song)
            self.assertFalse(cov['unrecoverable'], song)

    def test_planning_and_execution_agree(self):
        old = self.historical()
        plan = self.a.life.service.plan_backup('full', self.a.life.media_id, setlist_id='both', build_id=old)
        name, _ = self.a.export('full', setlist_id='both', build_id=old)
        self.assertEqual(plan['format'], self.a.manifest(name)['format'])


class TimingSourceWithoutTimingContent(unittest.TestCase):
    """A timing-capable store whose songs hold no timing records at all: the archive still needs a representation that states both scopes."""

    def setUp(self):
        from tests.timingarchiverig import ArchRig
        self.a = ArchRig()
        self.addCleanup(self.a.cleanup)

    def test_additional_requirements_without_timing_content(self):
        old = self.a.t.publish()
        add_revision(self.a.st, self.a.t.gen, 'alpha', 'composite')
        orig = self.a.st.published_build(old)
        name, _ = self.a.export('full', setlist_id='both', build_id=old)
        self.assertEqual(self.a.manifest(name)['format'], 2)
        d = self.a.dest()
        self.a.restore(d, name)
        (b,) = d.r.store.snapshot().builds
        self.assertEqual(immutable(d.r.store.published_build(b.build_id)), immutable(orig))


class LegacySource(unittest.TestCase):
    """A store with no timing storage cannot state the two scopes separately: an unfaithful export is refused before anything is written."""

    def setUp(self):
        self.src = Lifecycle()
        self.addCleanup(self.src.cleanup)
        self.src.seed(2, setlist=True)
        self.store = self.src.r.store
        self.pol = N.NormalizationPolicy(True, -18.0, -2.0)
        self.bid = self.store.publish_build('show', policy=self.pol, decisions=decisions(self.store, self.pol))

    def extra(self, kind):
        add_revision(self.store, self.store.catalog.generation, 's1', kind)

    def test_the_review_reproduction_is_refused_for_every_structural_capability(self):
        for kind in KINDS:
            with self.subTest(kind=kind):
                self.tearDown() if False else None
                self.setUp()
                self.extra(kind)
                before = set(self.src.archives())
                with self.assertRaises(S.ServiceError) as e:
                    self.src.service.plan_backup('full', self.src.media_id, setlist_id='show', build_id=self.bid)
                self.assertEqual(e.exception.code, S.PERFORMANCE_SEMANTICS_UNREPRESENTABLE)
                self.assertIn('Performance profile', e.exception.message)                      # actionable wording
                self.assertEqual(set(self.src.archives()), before)                              # nothing was written

    def test_the_performance_export_of_the_same_build_remains_format_1_and_faithful(self):
        self.extra('bus_routing')
        _, tx = self.src.backup('performance', setlist_id='show', build_id=self.bid)
        self.assertTrue(tx['result']['ok'], tx)
        name = tx['result']['archive']
        m = A_manifest(self.src, name)
        self.assertEqual((m['format'], m['capabilities']['required']), (1, ['legacy_cue']))
        out = V.frozen({'op': 'probe_archive', 'dir': self.src.media_dir, 'name': name})
        self.assertEqual((out['ok'], out['format']), (True, 1))                                # the frozen V4.3 reader accepts it

    def test_a_representable_full_export_stays_format_1_and_byte_compatible(self):
        _, tx = self.src.backup('full', setlist_id='show', build_id=self.bid)                # nothing else retained: the scopes are the same
        self.assertTrue(tx['result']['ok'], tx)
        name = tx['result']['archive']
        self.assertEqual(A_manifest(self.src, name)['format'], 1)
        out = V.frozen({'op': 'probe_archive', 'dir': self.src.media_dir, 'name': name})
        self.assertEqual((out['ok'], out['format']), (True, 1))
        other = Lifecycle(media_dir=self.src.media_dir)
        self.addCleanup(other.cleanup)
        plan = other.service.plan_restore(other.media_id, name)
        other.service.start_restore(plan['plan'], other.media_id, name)
        (b,) = other.r.store.snapshot().builds
        got, orig = other.r.store.published_build(b.build_id), self.store.published_build(self.bid)
        self.assertEqual((tuple(got.required), dict(got.reserved)), (tuple(orig.required), dict(orig.reserved)))

    def test_the_decision_is_made_from_content_alone(self):
        """The same function serves every caller: a source whose scopes differ and which has no format 2 representation never gets a format."""
        self.extra('bus_routing')
        snap = self.store.snapshot()
        pb = self.store.published_build(self.bid)
        from cue.archive import performance as PF
        src = PF.source_from_build(snap.library, pb, 'full', objects=snap.objects, opener=self.src.service._store_opener)
        self.assertTrue(W.build_semantics_differ(src))
        with self.assertRaises(W.Unrepresentable):
            W.format_of(src)
        self.assertEqual(W.format_of(replace(src, timing=__import__('cue.domain.reconstruction', fromlist=['x']).ExportTiming({}, (), (), ()))), A.FORMAT_TIMING)
        perf = PF.source_from_build(snap.library, pb, 'performance', objects=snap.objects, opener=self.src.service._store_opener)
        self.assertFalse(W.build_semantics_differ(perf))
        self.assertEqual(W.format_of(perf), A.FORMAT)


def A_manifest(life, name):
    import json
    with open(f'{life.media_dir}/{name}/manifest.json') as f:
        return json.load(f)


if __name__ == '__main__':
    unittest.main()
