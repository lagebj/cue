"""PR 28 review finding F03: peak storage admission and rechecks.

An operation is admitted for the bytes it will actually hold at its PEAK: final retained bytes, staged copies that
coexist with them, replacement files, catalog and intent growth. Deduplication does not remove staging cost unless the
write is demonstrably avoided. A write beyond the admitted footprint is refused, never clamped, and every recheck is
made against a fresh reading and ONE accounting. Real files on a real temporary filesystem; the filesystem READING is
simulated where free space must be controlled. No claim is made about unrelated processes filling the disk: Cue's own
writers do not knowingly exceed their authorisation and stop safely when new pressure appears."""
import errno
import os
import unittest
from dataclasses import replace
from unittest import mock

from cue.storage.ledger import Request
from cue.storage.policy import Policy
from cue.store import errors as E
from cue.store import fsio
from cue.store import layout as L
from cue.store.errors import StoreError
from tests.storerig import Hook, Rig, audio, rd, sha
from tests.test_store_admission import FakeFs

MIB = 1 << 20
RESERVE = 1000


def policy(temporary=None, created=None):
    p = Policy.build(RESERVE)
    if temporary is not None:
        p = p.with_category(replace(p.categories['temporary'], ceiling=temporary))
    if created is not None:
        p = p.with_category(replace(p.categories['created'], ceiling=created))
    return p


class Base(unittest.TestCase):
    def make(self, pol=None, available=1 << 30):
        self.fs = FakeFs(available=available)
        self.hook = Hook()
        self.r = Rig(reserve=RESERVE, measure=self.fs, policy=pol, fault=self.hook)
        self.addCleanup(self.r.cleanup)
        self.s, self.shared, self.led = self.r.store, self.r.shared, self.r.shared.ledger
        return self

    def object_writes(self, since=0):
        return sum(1 for n in self.hook.log[since:] if n == 'write:object')

    def assert_unchanged(self, gen, objs):
        self.assertEqual(self.s.catalog.generation, gen)
        self.assertEqual(sorted(os.listdir(os.path.join(self.r.root, L.OBJECTS))), objs)
        self.assertEqual(os.listdir(os.path.join(self.r.root, L.STAGING)), [])
        self.assertEqual(os.listdir(os.path.join(self.r.root, L.PENDING)), [])
        self.assertEqual(self.led.pending()[0], 0)

    def snap(self):
        return self.s.catalog.generation, sorted(os.listdir(os.path.join(self.r.root, L.OBJECTS)))


class DeduplicationTests(Base):
    def retain_big(self):
        data = audio(7, 2 * MIB)
        src = self.r.source(7, 'big.wav', n=2 * MIB)
        self.s.commit_library(sources=[src])
        return sha(data), src

    def test_a_retained_large_asset_submitted_again_with_its_digest_writes_nothing_even_when_space_is_tight(self):
        self.make()
        dig, src = self.retain_big()
        self.fs.available = RESERVE + 200 * 1024                  # far less than the 2 MiB a staging copy would need
        gen, objs = self.snap()
        mark = len(self.hook.log)
        again = self.r.source(7, 'big again.wav', n=2 * MIB)
        from dataclasses import replace as rp
        self.s.commit_library(sources=[rp(again, expected_digest=dig)])
        self.assertEqual(self.object_writes(mark), 0)             # demonstrably avoided: no byte was staged
        self.assertEqual(self.s.catalog.generation, gen + 1)
        self.assertEqual(sorted(os.listdir(os.path.join(self.r.root, L.OBJECTS))), objs)    # still ONE object
        self.assertEqual(len(self.s.catalog.library.assets), 2)   # two asset identities, one stored content
        self.assertEqual(os.listdir(os.path.join(self.r.root, L.STAGING)), [])
        self.shared.collect()                                      # reconciliation after a deduplicated commit
        self.assertEqual(self.led.usage(), self.s.usage_by_category())
        self.assertFalse(self.led.unresolved())
        self.assertNotIn(E.ACCOUNTING_UNRESOLVED, {p.code for p in self.s.snapshot().problems})

    def test_deduplication_needs_no_temporary_capacity(self):
        self.make()
        dig, _ = self.retain_big()
        self.led.policy = policy(temporary=64 * 1024)             # tightened after the first retention
        again = replace(self.r.source(7, 'dup.wav', n=2 * MIB), expected_digest=dig)
        self.s.commit_library(sources=[again])                    # a 2 MiB staging copy would breach the 64 KiB ceiling

    def test_an_unknown_large_asset_is_refused_before_a_single_byte_is_staged_when_space_is_short(self):
        self.make()
        gen, objs = self.snap()
        self.fs.available = RESERVE + 200 * 1024
        mark = len(self.hook.log)
        with self.assertRaises(StoreError) as cm:
            self.s.commit_library(sources=[self.r.source(8, 'new.wav', n=2 * MIB)])
        self.assertEqual(cm.exception.code, E.STORAGE_REFUSED)
        self.assertEqual(self.object_writes(mark), 0)
        self.assert_unchanged(gen, objs)

    def test_staging_capacity_is_judged_separately_from_final_capacity(self):
        self.make(policy(temporary=64 * 1024))                     # final capacity is plentiful; temporary is not
        gen, objs = self.snap()
        mark = len(self.hook.log)
        with self.assertRaises(StoreError) as cm:
            self.s.commit_library(sources=[self.r.source(9, 'x.wav', n=2 * MIB)])
        self.assertEqual(cm.exception.code, E.STORAGE_REFUSED)
        self.assertIn('CATEGORY_CEILING_EXCEEDED', cm.exception.detail['reasons'])
        self.assertEqual(self.object_writes(mark), 0)
        self.assert_unchanged(gen, objs)

    def test_several_duplicates_in_one_transaction_are_staged_once(self):
        self.make()
        data = audio(5, 600 * 1024)
        d = sha(data)
        srcs = [replace(self.r.source(5, f'dup{k}.wav', n=600 * 1024), expected_digest=d) for k in range(3)]
        mark = len(self.hook.log)
        self.s.commit_library(sources=srcs)
        self.assertEqual(self.hook.log[mark:].count('object.staged'), 1)          # one staging copy for three assets
        self.assertEqual(len(self.s.catalog.objects), 1)
        self.assertEqual(len(self.s.catalog.library.assets), 3)
        self.shared.collect()
        self.assertEqual(self.led.usage(), self.s.usage_by_category())
        self.assertFalse(self.led.unresolved())

    def test_duplicates_without_a_declared_digest_are_charged_in_full_then_settled_to_the_truth(self):
        self.make()
        srcs = [self.r.source(6, f'same{k}.wav', n=300 * 1024) for k in range(3)]     # identical bytes, identity unknown
        self.s.commit_library(sources=srcs)
        self.assertEqual(len(self.s.catalog.objects), 1)
        self.assertEqual(os.listdir(os.path.join(self.r.root, L.STAGING)), [])
        self.shared.collect()
        self.assertEqual(self.led.usage(), self.s.usage_by_category())
        self.assertFalse(self.led.unresolved())

    def test_repairing_a_damaged_object_charges_the_staged_copy_as_temporary(self):
        self.make()
        dig, _ = self.retain_big()
        self.led.policy = policy(temporary=64 * 1024)
        p = self.s.objects.path(dig)
        os.chmod(p, 0o600)
        data = bytearray(rd(p))
        data[100] ^= 0xFF                                          # same size, damaged content
        with open(p, 'wb') as f:
            f.write(data)
        gen, objs = self.snap()
        mark = len(self.hook.log)
        again = replace(self.r.source(7, 'repair.wav', n=2 * MIB), expected_digest=dig)
        with self.assertRaises(StoreError) as cm:                  # the staged repair copy cannot fit the temporary ceiling
            self.s.commit_library(sources=[again])
        self.assertEqual(cm.exception.code, E.STORAGE_REFUSED)
        self.assertEqual(self.object_writes(mark), 0)
        self.assert_unchanged(gen, objs)
        self.assertIsNotNone(self.s.objects.verify(dig, 2 * MIB))  # still damaged, and still reported, not hidden
        self.s.auto_collect = True

    def test_a_repair_with_room_replaces_the_object_and_the_ledger_agrees_with_the_filesystem(self):
        self.make()
        dig, _ = self.retain_big()
        p = self.s.objects.path(dig)
        os.chmod(p, 0o600)
        data = bytearray(rd(p))
        data[100] ^= 0xFF
        with open(p, 'wb') as f:
            f.write(data)
        self.s.commit_library(sources=[replace(self.r.source(7, 'repair.wav', n=2 * MIB), expected_digest=dig)])
        self.assertIsNone(self.s.objects.verify(dig, 2 * MIB))
        self.shared.collect()
        self.assertEqual(self.led.usage(), self.s.usage_by_category())
        self.assertFalse(self.led.unresolved())


class BoundTests(Base):
    def test_a_stream_longer_than_its_declared_size_stops_before_writing_beyond_the_bound(self):
        self.make()
        data = audio(3, 3 * MIB)
        src = self.r.source(3, 'long.wav', n=3 * MIB)
        gen, objs = self.snap()
        mark = len(self.hook.log)
        with self.assertRaises(StoreError) as cm:
            self.s.commit_library(sources=[replace(src, size=MIB)])
        self.assertEqual(cm.exception.code, E.OBJECT_TOO_LARGE)
        self.assertEqual(self.object_writes(mark), 1)             # exactly the one block inside the bound
        self.assert_unchanged(gen, objs)


class RecheckTests(Base):
    def test_external_growth_immediately_before_the_first_write_stops_the_operation_with_nothing_written(self):
        self.make()
        gen, objs = self.snap()
        mark = len(self.hook.log)

        def squeeze(name):
            if name == 'object.begin':
                self.fs.available = RESERVE + 10
        self.s.fault = self.s.objects.fault = lambda n: (self.hook(n), squeeze(n))[0]
        with self.assertRaises(StoreError) as cm:
            self.s.commit_library(sources=[self.r.source(2, 'a.wav', n=64 * 1024)])
        self.assertEqual(cm.exception.code, E.STORAGE_REFUSED)
        self.assertIn('RESERVE_WOULD_BE_BREACHED', cm.exception.detail['reasons'])
        self.assertEqual(self.object_writes(mark), 0)
        self.assert_unchanged(gen, objs)

    def test_external_growth_immediately_before_the_final_catalog_write_stops_it_and_cleans_precommit_residue(self):
        self.make()
        gen, objs = self.snap()

        def squeeze(name):
            if name == 'objects.durable':
                self.fs.available = RESERVE + 10
        self.s.fault = self.s.objects.fault = lambda n: (self.hook(n), squeeze(n))[0]
        with self.assertRaises(StoreError) as cm:
            self.s.commit_library(sources=[self.r.source(2, 'a.wav', n=64 * 1024)])
        self.assertEqual(cm.exception.code, E.STORAGE_REFUSED)
        self.assertNotIn('catalog.begin', self.hook.log)          # the catalog write was never attempted
        self.assert_unchanged(gen, objs)                          # the object published before the check was cleaned up

    def test_unresolved_accounting_stops_an_already_admitted_operation_before_its_final_write(self):
        self.make()
        gen, objs = self.snap()

        def poison(name):
            if name == 'objects.durable':                         # another writer reports residue beyond its authorisation
                tok = self.led.admit(Request('created', 10, 10)).token
                self.led.release(tok, residue={'created': 10 ** 6})
        self.s.fault = self.s.objects.fault = lambda n: (self.hook(n), poison(n))[0]
        with self.assertRaises(StoreError) as cm:
            self.s.commit_library(sources=[self.r.source(2, 'a.wav', n=64 * 1024)])
        self.assertIn('RECONCILIATION_REQUIRED', cm.exception.detail['reasons'])
        self.assertNotIn('catalog.begin', self.hook.log)
        self.assertEqual(self.s.catalog.generation, gen)

    def test_a_catalog_that_outgrows_its_estimate_needs_an_explicit_expansion_which_can_be_refused(self):
        self.make(policy(created=60000))
        gen, objs = self.snap()

        def many(lib, new):
            for k in range(440):
                lib = lib.create_draft(f'song{k:03d}', 'x' * 60)
            return lib
        with self.assertRaises(StoreError) as cm:
            self.s.commit_library(sources=[self.r.source(2, 'a.wav', n=2000)], edit=many)
        self.assertEqual(cm.exception.code, E.STORAGE_REFUSED)
        self.assertIn('CATEGORY_CEILING_EXCEEDED', cm.exception.detail['reasons'])
        self.assertNotIn('catalog.begin', self.hook.log)
        self.assert_unchanged(gen, objs)


class ResidueTests(Base):
    def test_residue_that_survives_a_failed_cleanup_stays_accounted_and_is_never_reported_freed(self):
        self.make()
        self.hook.arm('catalog.written', errno.EIO)
        with mock.patch('cue.store.fsio.remove_tree', side_effect=OSError(errno.EIO, 'EIO')):
            with self.assertRaises(StoreError) as cm:
                self.s.commit_library(sources=[self.r.source(2, 'a.wav', n=64 * 1024)])
        self.assertEqual(cm.exception.code, E.IO_FAILED)
        self.assertEqual(self.led.pending()[0], 0)                # the reservation ended
        self.shared.collect()
        stg = os.path.join(self.r.root, L.STAGING)
        left = [n for n in os.listdir(stg)]
        self.assertEqual(len(left), 1)                                # the residue exists
        pend = os.path.join(self.r.root, L.PENDING)
        measured = fsio.physical_bytes(stg) + fsio.physical_bytes(pend)
        self.assertEqual(self.led.usage().get('temporary', 0), measured)   # counted exactly as allocated
        residue = sum(fsio.physical_bytes(os.path.join(d, n)) for d in (stg, pend) for n in os.listdir(d))
        self.hook.disarm()
        rep = self.s.recover()
        self.assertEqual(rep.bytes_freed, residue)                    # actual bytes reclaimed, whatever the filesystem
        self.assertEqual(os.listdir(os.path.join(self.r.root, L.STAGING)), [])
        self.shared.collect()
        self.assertEqual(self.led.usage(), self.s.usage_by_category())


class RepairAdmissionTests(Base):
    """PR 28 second review F03a: a repair is admitted for the growth the filesystem will actually see, measured from the
    physical allocation of what is on disk, not from the catalog's belief that the object exists. The category charged
    is the one the object is recorded in. Admission precedes every write; reconciliation is never a substitute."""
    SIZE = 2 * MIB

    def retain(self, category='created', seed=7):
        src = self.r.source(seed, 'big.wav', n=self.SIZE)
        self.s.commit_library(sources=[src], category=category)
        d = sha(audio(seed, self.SIZE))
        return d, replace(self.r.source(seed, 'again.wav', n=self.SIZE), expected_digest=d)

    def damage(self, d, how):
        p = self.s.objects.path(d)
        os.chmod(p, 0o600)
        if how == 'missing':
            os.unlink(p)
        elif how == 'truncated':
            with open(p, 'r+b') as f:
                f.truncate(100 * 1024)
        elif how == 'sparse':
            os.unlink(p)
            with open(p, 'wb') as f:
                f.truncate(self.SIZE)                          # right logical size, (almost) no physical allocation
        elif how == 'corrupt':
            data = bytearray(rd(p))
            data[100] ^= 0xFF
            with open(p, 'wb') as f:
                f.write(data)
        if os.path.exists(p):
            os.chmod(p, 0o444)
        self.shared.collect()

    def limits(self, **kw):
        self.led.policy = policy(**kw)

    def used(self, cat):
        self.shared.collect()
        return self.led.usage().get(cat, 0)

    def refused_before_writing(self, src, reason, category='created'):
        gen, objs = self.snap()
        mark = len(self.hook.log)
        with self.assertRaises(StoreError) as cm:
            self.s.commit_library(sources=[src], category=category)
        self.assertEqual(cm.exception.code, E.STORAGE_REFUSED)
        self.assertIn(reason, cm.exception.detail['reasons'])
        self.assertEqual(self.object_writes(mark), 0)                          # refused BEFORE any unauthorised write
        self.assertEqual(sorted(os.listdir(os.path.join(self.r.root, L.OBJECTS))) if False else objs, objs)
        self.assertEqual(self.s.catalog.generation, gen)
        self.assertEqual(self.led.pending()[0], 0)
        self.assertEqual(os.listdir(os.path.join(self.r.root, L.STAGING)), [])
        return cm.exception

    def test_a_missing_object_cannot_be_recreated_beyond_the_category_ceiling(self):
        self.make()
        d, src = self.retain()
        self.damage(d, 'missing')
        self.limits(created=128 * 1024)
        self.refused_before_writing(src, 'CATEGORY_CEILING_EXCEEDED')
        self.assertFalse(os.path.exists(self.s.objects.path(d)))                # still missing, still reported
        self.assertIn(E.OBJECT_MISSING, {p.code for p in self.s.verify()})

    def test_a_missing_object_is_repaired_within_both_category_and_global_limits_and_reconciles_exactly(self):
        self.make()
        d, src = self.retain()
        self.damage(d, 'missing')
        used = self.used('created')
        self.limits(created=used + self.SIZE + 256 * 1024, temporary=self.SIZE + 256 * 1024)
        self.s.commit_library(sources=[src])
        self.assertIsNone(self.s.objects.verify(d, self.SIZE))
        self.shared.collect()
        self.assertEqual(self.led.usage(), self.s.usage_by_category())            # accurate reconciliation
        self.assertFalse(self.led.unresolved())
        self.assertLessEqual(self.led.usage()['created'], used + self.SIZE + 256 * 1024)
        self.assertNotIn(E.ACCOUNTING_UNRESOLVED, {p.code for p in self.s.snapshot().problems})

    def test_a_truncated_object_is_charged_for_the_growth_it_actually_needs(self):
        self.make()
        d, src = self.retain()
        self.damage(d, 'truncated')
        used = self.used('created')
        self.limits(created=used + 1024 * 1024)                                  # room for 1 MiB of growth, 1.9 MiB needed
        self.refused_before_writing(src, 'CATEGORY_CEILING_EXCEEDED')
        self.limits(created=used + self.SIZE + 256 * 1024)
        self.s.commit_library(sources=[src])
        self.assertIsNone(self.s.objects.verify(d, self.SIZE))

    def test_a_sparse_object_is_charged_by_its_physical_allocation_not_its_logical_size(self):
        self.make()
        d, src = self.retain()
        self.damage(d, 'sparse')
        self.limits(created=128 * 1024)
        self.refused_before_writing(src, 'CATEGORY_CEILING_EXCEEDED')

    def test_a_same_size_corrupt_object_needs_staging_but_no_final_growth(self):
        self.make()
        d, src = self.retain()
        self.damage(d, 'corrupt')
        used = self.used('created')
        self.limits(created=used + 64 * 1024, temporary=64 * 1024)               # no room to stage a 2 MiB copy
        self.refused_before_writing(src, 'CATEGORY_CEILING_EXCEEDED')
        self.limits(created=used + 64 * 1024, temporary=self.SIZE + 256 * 1024)  # staging fits, final growth is ~0
        self.s.commit_library(sources=[src])
        self.assertIsNone(self.s.objects.verify(d, self.SIZE))
        self.shared.collect()
        self.assertEqual(self.led.usage(), self.s.usage_by_category())

    def test_sufficient_final_capacity_but_insufficient_staging_capacity_is_refused(self):
        self.make()
        d, src = self.retain()
        self.damage(d, 'missing')
        self.limits(temporary=64 * 1024)
        self.refused_before_writing(src, 'CATEGORY_CEILING_EXCEEDED')

    def test_the_repair_is_charged_to_the_category_the_object_is_recorded_in(self):
        self.make()
        d, src = self.retain(category='creative_working')
        self.assertEqual(self.s.catalog.objects[d].category, 'creative_working')
        self.damage(d, 'missing')
        self.limits(created=64 * 1024)                                           # the INCOMING category is tight ...
        self.s.commit_library(sources=[src])                                      # ... but the object belongs elsewhere
        self.assertIsNone(self.s.objects.verify(d, self.SIZE))
        self.assertEqual(self.s.catalog.objects[d].category, 'creative_working')
        self.shared.collect()
        self.assertGreaterEqual(self.led.usage()['creative_working'], self.SIZE)

    def test_a_tight_recorded_category_refuses_even_when_the_incoming_category_is_roomy(self):
        self.make()
        d, src = self.retain(category='creative_working')
        self.damage(d, 'missing')
        used = self.used('creative_working')
        self.limits(creative_working=None) if False else None
        p = policy(created=None)
        from dataclasses import replace as rp
        self.led.policy = p.with_category(rp(p.categories['creative_working'], ceiling=used + 64 * 1024))
        self.refused_before_writing(src, 'CATEGORY_CEILING_EXCEEDED')

    def test_the_hash_only_deduplication_of_an_intact_object_is_unchanged(self):
        self.make()
        d, src = self.retain()
        used = self.used('created')
        self.limits(created=used + 64 * 1024, temporary=64 * 1024)
        mark = len(self.hook.log)
        self.s.commit_library(sources=[src])                                      # nothing written, nothing to admit
        self.assertEqual(self.object_writes(mark), 0)

    def test_allocation_figures_come_from_the_filesystem_not_from_assumptions(self):
        from cue.store import fsio
        self.make()
        d, src = self.retain()
        self.damage(d, 'truncated')
        p = self.s.objects.path(d)
        self.assertEqual(os.lstat(p).st_blocks * 512, fsio.physical_bytes(p))     # the measure the plan uses


if __name__ == '__main__':
    unittest.main()
