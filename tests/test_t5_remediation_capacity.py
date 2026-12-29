"""PR 39 remediation F04: destination capacity is ALLOCATION-AWARE. One estimator (`archive.capacity`) serves backup planning, grouped planning, the
confirmation (the plan identity binds the assumption), the writer preflight and the execution-time revalidation. Simulated allocation units only:
real FAT32 and exFAT allocation remains NOT RUN (A42, A46)."""
import os
import unittest
from unittest import mock

from cue.archive import capacity as C
from cue.archive import writer as W
from cue.backup import service as S
from tests.timingarchiverig import ArchRig

UNITS = (4 << 10, 32 << 10, 64 << 10, 128 << 10, 1 << 20)         # the last is a "larger reported allocation unit"
BIG = 1 << 40


def simulate(root, name, unit) -> int:
    """What a filesystem with this allocation unit would allocate for the REAL archive tree: every file rounded up on its own, every directory
    at least one unit (the medium's own directory entry for the archive excluded)."""
    total = 0
    for base, dirs, files in os.walk(os.path.join(root, name)):
        total += unit * max(1, -(-(len(dirs) + len(files)) * 256 // unit))
        for f in files:
            n = os.path.getsize(os.path.join(base, f))
            total += -(-n // unit) * unit if n else 0
    return total


class EstimatorTests(unittest.TestCase):
    def test_each_small_timing_document_is_accounted_for_individually(self):
        sizes = {f'{i:064x}': 200 for i in range(3000)}
        for unit in UNITS:
            with self.subTest(unit=unit):
                e = C.estimate(sizes, 1 << 20, 600_000, C.Allocation(unit, 'reported'))
                self.assertGreaterEqual(e['allocated_bytes'], 3000 * unit)
                self.assertGreaterEqual(e['required_bytes'], e['allocated_bytes'] + e['directory_bytes'])
                self.assertEqual(e['chunks'], 3000)

    def test_large_audio_is_accounted_chunk_by_chunk(self):
        chunk = 1 << 20
        e = C.estimate({'a' * 64: 3 * chunk + 1}, chunk, 4096, C.Allocation(128 << 10, 'reported'))
        self.assertEqual(e['chunks'], 4)
        self.assertEqual(e['allocated_bytes'], 3 * chunk + (128 << 10) + (128 << 10) + (128 << 10))   # 3 full + 1 byte + manifest + marker

    def test_independently_allocated_files_never_share_an_allocation_unit(self):
        one = C.estimate({'a' * 64: 1}, 1 << 20, 100, C.Allocation(64 << 10, 'reported'))
        two = C.estimate({'a' * 64: 1, 'b' * 64: 1}, 1 << 20, 100, C.Allocation(64 << 10, 'reported'))
        self.assertEqual(two['allocated_bytes'] - one['allocated_bytes'], 64 << 10)

    def test_shared_content_is_one_file_because_a_digest_is_written_once(self):
        a = C.estimate({'a' * 64: 10}, 1 << 20, 100, C.Allocation(4096, 'reported'))
        self.assertEqual(a['chunks'], 1)

    def test_unavailable_allocation_information_is_the_documented_conservative_assumption_not_4096(self):
        self.assertEqual(C.resolve(None), C.Allocation(128 << 10, 'assumed'))
        for nonsense in (0, -1, 3.5, 'x', 1 << 40):
            self.assertEqual(C.resolve(nonsense).basis, 'assumed')
        self.assertEqual(C.resolve(32 << 10), C.Allocation(32 << 10, 'reported'))


class Base(unittest.TestCase):
    def setUp(self):
        self.a = ArchRig()
        self.addCleanup(self.a.cleanup)
        self.t = self.a.t
        self.t.observe(1)
        self.rec = self.t.approved('alpha', 0)
        self.t.add_candidate(5, song='alpha')
        self.life = self.a.life

    def set_unit(self, unit, free=BIG):
        self.life.system.mutate('sdb', allocation_unit=unit, free_bytes=free)

    def plan(self, profile='full', **sel):
        return self.life.service.plan_backup(profile, self.life.media_id, **(sel or {'entity_ids': ['alpha', 'beta']}))


class RealArchiveTests(Base):
    def test_the_required_capacity_is_never_below_the_allocation_of_the_real_archive(self):
        for unit in UNITS:
            with self.subTest(unit=unit):
                self.set_unit(unit)
                plan = self.plan()
                self.assertEqual(plan['capacity']['allocation'], {'unit_bytes': unit, 'basis': 'reported'})
                name, _ = self.a.export('full', entity_ids=['alpha', 'beta'])
                self.assertGreaterEqual(plan['required_bytes'], simulate(self.a.media, name, unit))

    def test_the_review_reproduction_the_old_estimate_was_an_order_of_magnitude_too_small(self):
        self.set_unit(128 << 10)
        plan = self.plan()
        name, _ = self.a.export('full', entity_ids=['alpha', 'beta'])
        files = sum(len(f) for _, _, f in os.walk(os.path.join(self.a.media, name)))
        logical = sum(os.path.getsize(os.path.join(b, f)) for b, _, fs in os.walk(os.path.join(self.a.media, name)) for f in fs)
        self.assertGreater(files, 10)
        self.assertGreaterEqual(plan['required_bytes'], files * (128 << 10))                     # each file at least one unit
        self.assertGreater(plan['required_bytes'], 10 * (logical + files * 4224 + 65536))         # the pre-remediation arithmetic could not see this

    def test_unavailable_allocation_information_plans_with_the_assumption_and_says_so(self):
        self.life.system.mutate('sdb', allocation_unit=None, free_bytes=BIG)
        with mock.patch('cue.backup.service.os.statvfs', side_effect=OSError):
            plan = self.plan()
        self.assertEqual(plan['capacity']['allocation'], {'unit_bytes': 128 << 10, 'basis': 'assumed'})
        self.assertGreaterEqual(plan['required_bytes'], plan['capacity']['files'] * (128 << 10))

    def test_manifest_and_marker_allocation_are_part_of_the_requirement(self):
        self.set_unit(64 << 10)
        plan = self.plan()
        cap = plan['capacity']
        self.assertGreaterEqual(cap['allocated_bytes'], cap['files'] * (64 << 10))                 # manifest and marker are files too (counted in `files`)
        self.assertGreater(cap['directory_bytes'], 0)

    def test_insufficient_capacity_refuses_before_any_archive_is_created(self):
        self.set_unit(128 << 10)
        need = self.plan()['required_bytes']
        self.set_unit(128 << 10, free=need - 1)
        plan = self.plan()
        self.assertFalse(plan['executable'])
        self.assertIn(S.TARGET_INSUFFICIENT, plan['refusals'])
        before = self.life.archives()
        with self.assertRaises(S.ServiceError):
            self.life.service.start_backup(plan['plan'], 'full', self.life.media_id, entity_ids=['alpha', 'beta'])
        self.assertEqual(self.life.archives(), before)

    def test_planning_and_the_writer_preflight_share_one_estimate(self):
        self.set_unit(128 << 10)
        plan = self.plan()
        self.set_unit(128 << 10, free=plan['required_bytes'] - 1)
        snap = self.a.st.snapshot()
        src = self.life.service.build_source(snap, 'full', 'songs', ['alpha', 'beta'], None)
        target = self.life.manager.resolve_target(self.life.media_id, 'preflight', write=True)
        try:
            with self.assertRaises(S.ArchiveError) as cm:
                W.export(src, target, 'CUE_2026-12-27_v001_aaaaaa', export_id='00000000-0000-4000-8000-000000000001', chunk_size=1000)
        finally:
            target.release()
        self.assertEqual(cm.exception.code, 'TARGET_INSUFFICIENT')
        self.assertEqual(cm.exception.detail['required_bytes'], plan['required_bytes'])           # the very same number, not a second estimate
        self.assertEqual(self.life.archives(), [])

    def test_the_confirmed_operation_is_bound_to_the_allocation_assumption(self):
        self.set_unit(32 << 10)
        plan = self.plan()
        self.set_unit(128 << 10)                                                                  # the medium's facts changed after confirmation
        with self.assertRaises(S.ServiceError) as cm:
            self.life.service.start_backup(plan['plan'], 'full', self.life.media_id, entity_ids=['alpha', 'beta'])
        self.assertEqual(cm.exception.code, S.PLAN_STALE)
        self.assertEqual(self.life.archives(), [])

    def test_grouped_planning_uses_the_same_estimator_as_a_single_plan(self):
        self.set_unit(64 << 10)
        groups = self.life.service.plan_backup_groups(self.life.media_id, 'both')
        self.assertEqual(groups['allocation'], {'unit_bytes': 64 << 10, 'basis': 'reported'})
        for g in groups['groups']:
            self.assertEqual(g['required_bytes'], self.plan(entity_ids=g['songs'])['required_bytes'])

    def test_a_timing_independent_format_1_archive_is_byte_identical_whatever_the_capacity_estimate(self):
        self.set_unit(4096)
        n1, _ = self.a.export('performance', entity_ids=['beta'])
        self.set_unit(1 << 20)
        n2, _ = self.a.export('performance', entity_ids=['beta'])
        d1, d2 = self.a.manifest(n1), self.a.manifest(n2)
        self.assertEqual(d1['format'], 1)
        for d in (d1, d2):
            d['export'] = None
        self.assertEqual(d1['assets'], d2['assets'])
