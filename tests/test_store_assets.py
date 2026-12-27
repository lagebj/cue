"""V4.2 durable asset store: immutable, content-addressed, verified, streamed, safe. Real files on a real temporary
filesystem; actual implementation code."""
import hashlib
import io
import os
import stat
import unittest

from cue.store import errors as E
from cue.store import layout as L
from cue.store.errors import StoreError
from cue.store.objects import ObjectStore
from cue.store.store import AssetSource
from tests.storerig import Rig, add_songs_and_setlist, audio, sha


def read(p):
    with open(p, 'rb') as f:
        return f.read()


def write(p, t):
    with open(p, 'w') as f:
        f.write(t)


class AssetWriteTests(unittest.TestCase):
    def setUp(self):
        self.r = Rig()
        self.addCleanup(self.r.cleanup)

    def tmp_parent(self):
        return os.path.dirname(self.r.root)

    def retain(self, *seeds, labels=None):
        srcs = [self.r.source(s, (labels or {}).get(s)) for s in seeds]
        return self.r.store.commit_library(sources=srcs)

    def test_an_asset_is_stored_under_its_verified_sha256_and_read_only(self):
        cat = self.retain(1)
        d = sha(audio(1))
        self.assertEqual(list(cat.objects), [d])
        p = os.path.join(self.r.root, 'objects', d)
        self.assertEqual(read(p), audio(1))
        self.assertEqual(stat.S_IMODE(os.lstat(p).st_mode), 0o444)          # immutable after commitment
        self.assertEqual(cat.objects[d].size, 2000)

    def test_identical_content_under_two_identities_is_stored_once_and_identities_stay_distinct(self):
        data = audio(7)
        a = AssetSource(self.r.file('x.wav', data), len(data), 'First.wav')
        b = AssetSource(self.r.file('y.wav', data), len(data), 'Second.wav')
        cat = self.r.store.commit_library(sources=[a, b])
        self.assertEqual(len(cat.objects), 1)
        self.assertEqual(len(os.listdir(os.path.join(self.r.root, 'objects'))), 1)
        ids = [x.asset_id for x in cat.library.assets]
        self.assertEqual(len(set(ids)), 2)                                    # two musical entities
        self.assertTrue(all(L.is_uuid(i) for i in ids))                       # UUIDv4 allocated

    def test_reuse_of_an_existing_object_across_transactions_adds_no_bytes(self):
        self.retain(1)
        before = self.r.store.usage_by_category()
        self.retain(1, labels={1: 'again.wav'})
        after = self.r.store.usage_by_category()
        self.assertEqual(len(self.r.store.snapshot().objects), 1)
        self.assertLessEqual(after['created'] - before['created'], 8192)      # catalog growth only

    def test_an_existing_object_is_not_trusted_for_its_name_alone(self):
        self.retain(1)
        d = sha(audio(1))
        p = os.path.join(self.r.root, 'objects', d)
        os.chmod(p, 0o644)
        with open(p, 'r+b') as f:                                              # same name, same size, other bytes
            f.write(b'\xff')
        self.assertEqual(self.r.store.objects.verify(d, 2000), E.OBJECT_CORRUPT)
        self.retain(1, labels={1: 'repair.wav'})                               # verified-good bytes arrive again
        self.assertEqual(read(p), audio(1))                       # repaired by atomic replace
        self.assertIsNone(self.r.store.objects.verify(d, 2000))

    def test_a_declared_identity_that_does_not_match_the_bytes_is_refused_and_leaves_nothing(self):
        data = audio(3)
        src = AssetSource(self.r.file('z.wav', data), len(data), 'Z.wav', None, '0' * 64)
        with self.assertRaises(StoreError) as c:
            self.r.store.commit_library(sources=[src])
        self.assertEqual(c.exception.code, E.DIGEST_MISMATCH)
        self.assertEqual(os.listdir(os.path.join(self.r.root, 'objects')), [])
        self.assertEqual(os.listdir(os.path.join(self.r.root, 'staging')), [])
        self.assertEqual(os.listdir(os.path.join(self.r.root, 'pending')), [])
        self.assertEqual(self.r.store.snapshot().generation, 0)

    def test_a_stream_longer_or_shorter_than_declared_is_refused(self):
        data = audio(4)
        for size in (len(data) - 1, len(data) + 1):
            src = AssetSource(io.BytesIO(data), size, 'S.wav')
            with self.assertRaises(StoreError):
                self.r.store.commit_library(sources=[src])
        self.assertEqual(os.listdir(os.path.join(self.r.root, 'objects')), [])

    def test_the_stream_bound_is_enforced_without_buffering_the_whole_object(self):
        big = 5 * L.CHUNK + 17

        class Counting(io.RawIOBase):
            def __init__(self):
                self.left, self.biggest = big, 0

            def readable(self):
                return True

            def read(self, n=-1):
                n = min(n if n and n > 0 else self.left, self.left)
                self.biggest = max(self.biggest, n)
                self.left -= n
                return b'\x01' * n
        src = Counting()
        with self.assertRaises(StoreError) as c:
            self.r.store.commit_library(sources=[AssetSource(src, big, 'B.wav')], max_object_bytes=big - 1)
        self.assertEqual(c.exception.code, E.OBJECT_TOO_LARGE)
        self.assertLessEqual(src.biggest, L.CHUNK)                               # one chunk at a time
        self.assertEqual(os.listdir(os.path.join(self.r.root, 'staging')), [])

    def test_a_large_asset_streams_and_verifies(self):
        data = b'\x07' * (3 * L.CHUNK + 5)
        cat = self.r.store.commit_library(sources=[AssetSource(io.BytesIO(data), len(data), 'Big.wav')])
        self.assertEqual(list(cat.objects), [hashlib.sha256(data).hexdigest()])

    def test_a_symlink_or_special_source_is_refused(self):
        real = self.r.file('real.wav', audio(5))
        link = os.path.join(self.r.src, 'link.wav')
        os.symlink(real, link)
        with self.assertRaises(StoreError) as c:
            self.r.store.commit_library(sources=[AssetSource(link, 2000, 'L.wav')])
        self.assertEqual(c.exception.code, E.SOURCE_UNSAFE)
        with self.assertRaises(StoreError) as c:
            self.r.store.commit_library(sources=[AssetSource(self.r.src, 0, 'D.wav')])
        self.assertEqual(c.exception.code, E.SOURCE_UNSAFE)

    def test_user_controlled_names_never_become_paths(self):
        evil = '../../../etc/passwd'
        src = AssetSource(self.r.file('ok.wav', audio(6)), 2000, evil)
        cat = self.r.store.commit_library(sources=[src])                         # a label is data, whatever it contains
        self.assertEqual(cat.library.assets[0].label, evil)
        self.assertFalse(os.path.exists(os.path.join(self.tmp_parent(), 'etc')))
        for n in os.listdir(os.path.join(self.r.root, 'objects')):
            self.assertTrue(L.is_sha(n))
        with self.assertRaises(StoreError):
            self.r.store.objects.path('../x')
        with self.assertRaises(StoreError):
            self.r.store.objects.path('A' * 64)                                  # uppercase hex is not an identity

    def test_an_unexpected_entry_under_an_object_name_is_never_touched(self):
        d = sha(audio(8))
        p = os.path.join(self.r.root, 'objects', d)
        os.symlink('/etc/hostname', p)
        with self.assertRaises(StoreError) as c:
            self.retain(8)
        self.assertEqual(c.exception.code, E.UNSAFE_PATH)
        self.assertTrue(os.path.islink(p))
        self.assertEqual(self.r.store.snapshot().generation, 0)

    def test_a_distinct_content_digest_is_not_a_distinct_entity_and_not_an_identity(self):
        cat = self.retain(1, 2)
        a, b = cat.library.assets
        self.assertNotEqual(a.asset_id, a.digest.value)
        self.assertNotEqual(a.digest.value, b.digest.value)

    def test_stray_entries_are_reported_and_never_deleted(self):
        self.retain(1)
        stray = os.path.join(self.r.root, 'objects', 'not-an-object.txt')
        write(stray, 'x')
        st = self.r.reopen()
        self.assertIn(E.STRAY_ENTRY, {p.code for p in st.snapshot().problems})
        self.assertTrue(os.path.exists(stray))
        st.collect()
        self.assertTrue(os.path.exists(stray))


if __name__ == '__main__':
    unittest.main()
