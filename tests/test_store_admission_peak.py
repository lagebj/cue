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
        self.assertGreater(self.led.usage().get('temporary', 0), 0)   # the residue is still counted
        self.hook.disarm()
        rep = self.s.recover()
        self.assertGreater(rep.bytes_freed, 0)
        self.assertEqual(os.listdir(os.path.join(self.r.root, L.STAGING)), [])
        self.shared.collect()
        self.assertEqual(self.led.usage(), self.s.usage_by_category())


if __name__ == '__main__':
    unittest.main()
