"""PR #24 review remediation F01-F03 and setlist repetition: strict manifest validation and deep immutability,
pinned-build integrity across dump/load, and complete build readiness. Written to fail first."""
import copy
import dataclasses
import unittest

from cue.domain.manifest import ManifestError, dump_manifest, load_manifest
from cue.domain.model import Asset, Cue, DomainError, Extent, Layer, Library, Setlist, Termination, validate_build
from cue.domain.prepared import sequence_from_build
from cue.domain.profiles import selected_build_readiness
from tests.test_domain_manifest import valid_doc
from tests.test_domain_model import base_library, cue, digest, layer, published

BAD_VALUES = ([], ['x'], {}, {'a': 1}, 1, 1.5, True)


def at(doc, *path):
    for p in path[:-1]:
        doc = doc[p]
    return doc, path[-1]


# (location in valid_doc(), may legitimately be None)
STRING_FIELDS = [
    (('assets', 0, 'id'), False), (('assets', 0, 'label'), False),
    (('assets', 0, 'digest', 'algorithm'), False), (('assets', 0, 'digest', 'value'), False),
    (('songs', 0, 'id'), False), (('songs', 1, 'label'), True),
    (('songs', 0, 'published', 0, 'revision'), False),
    (('songs', 0, 'published', 0, 'cues', 0, 'id'), False), (('songs', 0, 'published', 0, 'cues', 0, 'label'), False),
    (('songs', 0, 'published', 0, 'cues', 0, 'termination'), False),
    (('songs', 0, 'published', 0, 'cues', 0, 'layers', 0, 'id'), False),
    (('songs', 0, 'published', 0, 'cues', 0, 'layers', 0, 'asset'), False),
    (('songs', 0, 'published', 0, 'cues', 0, 'layers', 0, 'bus'), False),
    (('songs', 0, 'published', 0, 'cues', 0, 'layers', 0, 'extent'), False),
    (('songs', 1, 'draft', 'base_revision'), True),
    (('setlists', 0, 'id'), False), (('setlists', 0, 'label'), False),
    (('setlists', 0, 'songs', 0, 'song'), False),
    (('builds', 0, 'id'), False), (('builds', 0, 'setlist'), False),
    (('builds', 0, 'entries', 0, 'song'), False), (('builds', 0, 'entries', 0, 'revision'), False),
]


class StrictManifestTests(unittest.TestCase):
    def test_every_string_field_rejects_wrong_types_with_a_structured_error(self):
        for path, _ in STRING_FIELDS:
            for bad in BAD_VALUES:
                with self.subTest(path=path, bad=bad):
                    d = valid_doc()
                    parent, key = at(d, *path)
                    parent[key] = copy.deepcopy(bad)
                    with self.assertRaises(ManifestError):     # never TypeError/AttributeError/KeyError
                        load_manifest(d)

    def test_required_string_fields_reject_none_and_optional_ones_accept_it(self):
        for path, nullable in STRING_FIELDS:
            with self.subTest(path=path):
                d = valid_doc()
                parent, key = at(d, *path)
                parent[key] = None
                if nullable:
                    load_manifest(d)
                else:
                    with self.assertRaises(ManifestError):
                        load_manifest(d)

    def test_the_reported_failures_of_the_review(self):
        for mutate, code in (
                (lambda d: d['assets'][0]['digest'].update(algorithm=['sha256']), 'BAD_DIGEST'),
                (lambda d: d['songs'][0]['published'][0]['cues'][0]['layers'][0].update(asset=['a1']), 'INVALID_ID'),
                (lambda d: d['setlists'][0]['songs'][0].update(song=['s1']), 'INVALID_ID'),
                (lambda d: d['builds'][0].pop('setlist'), 'MISSING_ID'),
                (lambda d: d['songs'][0]['published'][0]['cues'][0].update(label=['x']), 'INVALID_LABEL')):
            d = valid_doc()
            mutate(d)
            with self.assertRaises(ManifestError) as ctx:
                load_manifest(d)
            self.assertIn(code, [v.code for v in ctx.exception.violations])

    def test_collection_and_mapping_shapes(self):
        for mutate in (lambda d: d.update(assets={}), lambda d: d.update(songs='x'), lambda d: d.update(setlists=5),
                       lambda d: d['songs'].append('not a mapping'), lambda d: d['assets'].append(None),
                       lambda d: d['songs'][0].update(published={}), lambda d: d['songs'][0]['published'][0].update(cues='x'),
                       lambda d: d['setlists'][0].update(songs='abc'), lambda d: d['builds'][0].update(entries={}),
                       lambda d: d['songs'][0]['published'][0]['cues'][0].update(layers='x'),
                       lambda d: d['assets'][0].update(digest=[]), lambda d: d['songs'][1].update(draft=[])):
            d = valid_doc()
            mutate(d)
            with self.assertRaises(ManifestError):
                load_manifest(d)

    def test_positions_must_be_true_integers(self):
        for bad in ('1', 1.0, True, None, [1]):
            d = valid_doc()
            d['setlists'][0]['songs'][0]['position'] = bad
            with self.assertRaises(ManifestError) as ctx:
                load_manifest(d)
            self.assertIn('BAD_ORDER', [v.code for v in ctx.exception.violations])

    def test_independent_malformed_fields_are_all_reported(self):
        d = valid_doc()
        d['assets'][0]['digest']['algorithm'] = ['x']
        d['songs'][0]['published'][0]['cues'][0]['layers'][0]['asset'] = {'a': 1}
        d['setlists'][0]['songs'][0]['song'] = []
        d['builds'][0].pop('setlist')
        d['songs'][0]['published'][0]['cues'][0]['label'] = ['y']
        with self.assertRaises(ManifestError) as ctx:
            load_manifest(d)
        self.assertGreaterEqual({v.code for v in ctx.exception.violations}, {'BAD_DIGEST', 'INVALID_ID', 'MISSING_ID', 'INVALID_LABEL'})

    def test_a_valid_unnamed_provisional_draft_and_a_valid_historical_build_still_load(self):
        d = valid_doc()
        d['setlists'] = []                       # the build's setlist no longer exists
        loaded = load_manifest(d)
        self.assertIsNone(loaded.library.song('s2').label)
        self.assertEqual(loaded.builds[0].setlist_id, 'set')

    def test_a_malformed_build_setlist_identity_is_rejected_even_for_history(self):
        for bad in (None, '', 'has space', ['set']):
            d = valid_doc()
            d['builds'][0]['setlist'] = bad
            with self.assertRaises(ManifestError):
                load_manifest(d)

    def test_a_failed_load_leaves_a_previously_loaded_state_intact(self):
        good = load_manifest(valid_doc())
        snapshot = copy.deepcopy(good)
        d = valid_doc()
        d['songs'][0]['published'][0]['cues'][0]['label'] = ['x']
        with self.assertRaises(ManifestError):
            load_manifest(d)
        self.assertEqual(good, snapshot)


def walk_mutate(node):
    """Destructively scribble over every container and the document, as a careless caller might."""
    if isinstance(node, dict):
        for v in list(node.values()):
            walk_mutate(v)
        node.clear()
        node['zzz'] = 'mutated'
    elif isinstance(node, list):
        for v in list(node):
            walk_mutate(v)
        node[:] = ['mutated']


class DeepImmutabilityTests(unittest.TestCase):
    def test_mutating_the_input_after_loading_changes_nothing_loaded(self):
        d = valid_doc()
        loaded = load_manifest(d)
        reference = load_manifest(valid_doc())
        walk_mutate(d)
        self.assertEqual(loaded, reference)
        self.assertEqual(dump_manifest(loaded.library, loaded.builds), dump_manifest(reference.library, reference.builds))

    def test_loading_does_not_mutate_the_input(self):
        d = valid_doc()
        before = copy.deepcopy(d)
        load_manifest(d)
        self.assertEqual(d, before)

    def test_direct_construction_normalises_sequences_to_tuples_and_rejects_mutable_scalars(self):
        c = Cue('c1', 'X', Termination.FINITE, [layer()])
        self.assertIsInstance(c.layers, tuple)
        lib = base_library()
        for bad_cue in (Cue('c1', ['x'], Termination.FINITE, (layer(),)),
                        Cue('c1', 'X', Termination.FINITE, (Layer('l1', ['a1'], 'A', Extent.FINITE),)),
                        Cue(['c1'], 'X', Termination.FINITE, (layer(),))):
            with self.assertRaises(DomainError):
                lib.create_draft('s1', 'One', (bad_cue,)).publish_draft('s1', 'r1')

    def test_a_list_given_to_setlist_is_frozen_into_a_tuple(self):
        songs = ['s1']
        lib = published(base_library()).with_setlist(Setlist('set', 'Show', songs))
        songs.append('ghost')
        self.assertEqual(lib.setlist('set').songs, ('s1',))
        self.assertEqual(lib.resolve('set', 'b').entries[0].song_id, 's1')

    def test_an_asset_given_a_mutable_digest_value_is_rejected(self):
        from cue.domain.model import ContentDigest
        with self.assertRaises(DomainError):
            Library().with_asset(Asset('a', 'x.wav', ContentDigest(['sha256'], ['1'] * 64)))


def library_with_build():
    lib = published(base_library()).with_setlist(Setlist('set', 'Show', ('s1',)))
    return lib, lib.resolve('set', 'b1')


class PinnedBuildTests(unittest.TestCase):
    def roundtrip(self, lib, *builds):
        return load_manifest(dump_manifest(lib, builds))

    def test_a_valid_build_round_trips_exactly(self):
        lib, b = library_with_build()
        loaded = self.roundtrip(lib, b)
        self.assertEqual(loaded.builds, (b,))
        self.assertEqual(loaded.library, lib)

    def test_later_revisions_and_setlist_changes_do_not_affect_a_pinned_build(self):
        lib, b = library_with_build()
        newer = (lib.begin_revision('s1').edit_draft('s1', (cue('c1', 'v2', [layer('l1', 'a2')]),)).publish_draft('s1', 'r2')
                 .with_setlist(Setlist('set', 'Show', ())))
        loaded = self.roundtrip(newer, b)
        self.assertEqual(loaded.builds[0], b)
        self.assertEqual(loaded.builds[0].entries[0].revision.revision_id, 'r1')
        self.assertEqual(loaded.library.song('s1').latest_published.revision_id, 'r2')

    def test_multiple_historical_builds_share_valid_assets(self):
        lib, b1 = library_with_build()
        lib2 = lib.begin_revision('s1').edit_draft('s1', (cue('c1', 'v2', [layer('l1', 'a2')]),)).publish_draft('s1', 'r2')
        b2 = lib2.resolve('set', 'b2')
        loaded = self.roundtrip(lib2, b1, b2)
        self.assertEqual(loaded.builds, (b1, b2))
        self.assertEqual([a.asset_id for a in loaded.builds[0].assets], ['a1'])
        self.assertEqual([a.asset_id for a in loaded.builds[1].assets], ['a2'])

    def assertRefused(self, lib, build):
        copy_of = dataclasses.replace(build)
        with self.assertRaises(ManifestError) as ctx:
            dump_manifest(lib, (build,))
        self.assertEqual(build, copy_of)
        return [v.code for v in ctx.exception.violations]

    def test_a_conflicting_asset_digest_under_the_same_identity_is_refused(self):
        lib, b = library_with_build()
        other = Library().with_asset(Asset('a1', 'intro.wav', digest('2'))).with_asset(Asset('a2', 'outro.wav', digest('2')))
        other = published(other).with_setlist(Setlist('set', 'Show', ('s1',)))
        self.assertIn('BUILD_CONFLICT', self.assertRefused(other, b))

    def test_conflicting_revision_contents_under_the_same_identity_are_refused(self):
        lib, b = library_with_build()
        other = published(base_library(), cues=[cue('c1', 'A different intro')])
        self.assertIn('BUILD_CONFLICT', self.assertRefused(other, b))

    def test_a_missing_pinned_asset_or_revision_is_refused(self):
        lib, b = library_with_build()
        self.assertIn('BUILD_CONFLICT', self.assertRefused(Library(), b))
        no_rev = base_library().create_draft('s1', 'Song One')
        self.assertIn('BUILD_CONFLICT', self.assertRefused(no_rev, b))
        no_asset = Library().with_asset(Asset('a2', 'outro.wav', digest('2')))
        self.assertIn('BUILD_CONFLICT', self.assertRefused(no_asset, b))

    def test_an_inconsistent_dependency_closure_is_refused(self):
        lib, b = library_with_build()
        self.assertIn('DANGLING_ASSET', self.assertRefused(lib, dataclasses.replace(b, assets=())))
        extra = dataclasses.replace(b, assets=b.assets + (lib.asset('a2'),))
        self.assertIn('INCONSISTENT_CLOSURE', self.assertRefused(lib, extra))

    def test_a_tampered_pinned_revision_is_refused(self):
        lib, b = library_with_build()
        tampered_rev = dataclasses.replace(b.entries[0].revision, cues=(cue('c1', 'Tampered'),))
        tampered = dataclasses.replace(b, entries=(dataclasses.replace(b.entries[0], revision=tampered_rev),))
        self.assertIn('BUILD_CONFLICT', self.assertRefused(lib, tampered))

    def test_a_refused_dump_never_returns_a_manifest(self):
        lib, b = library_with_build()
        other = Library().with_asset(Asset('a1', 'intro.wav', digest('2'))).with_asset(Asset('a2', 'outro.wav', digest('2')))
        other = published(other).with_setlist(Setlist('set', 'Show', ('s1',)))
        with self.assertRaises(ManifestError):
            dump_manifest(other, (b,))
        self.assertEqual(b.assets[0].digest, digest('1'))


class ReadinessClosureTests(unittest.TestCase):
    def setUp(self):
        self.lib, self.build = library_with_build()
        self.present = {'a1': digest('1')}

    def test_a_complete_build_is_ready(self):
        self.assertTrue(selected_build_readiness(self.build, self.present).ready)

    def test_a_cue_asset_missing_from_the_builds_asset_collection_is_not_ready(self):
        r = selected_build_readiness(dataclasses.replace(self.build, assets=()), self.present)
        self.assertEqual((r.ready, r.reason), (False, 'INCOMPLETE_CLOSURE'))

    def test_an_unreferenced_extra_asset_makes_the_closure_inconsistent(self):
        extra = dataclasses.replace(self.build, assets=self.build.assets + (self.lib.asset('a2'),))
        self.assertEqual(selected_build_readiness(extra, {**self.present, 'a2': digest('2')}).reason, 'INCOMPLETE_CLOSURE')

    def test_song_entries_without_any_cue_are_not_playable(self):
        lib = base_library().create_draft('quiet', 'Quiet').publish_draft('quiet', 'r1').with_setlist(Setlist('q', 'Q', ('quiet',)))
        b = lib.resolve('q', 'bq')
        self.assertEqual(len(b.entries), 1)
        r = selected_build_readiness(b, {})
        self.assertEqual((r.ready, r.reason), (False, 'NO_PLAYABLE_CUES'))

    def test_empty_songs_beside_playable_cues_remain_supported(self):
        lib = published(base_library()).create_draft('quiet', 'Quiet').publish_draft('quiet', 'r1')
        lib = lib.with_setlist(Setlist('mix', 'Mix', ('quiet', 's1', 'quiet')))
        self.assertTrue(selected_build_readiness(lib.resolve('mix', 'bm'), self.present).ready)

    def test_a_silent_cue_without_layers_counts_as_a_playable_cue(self):
        lib = base_library().create_draft('s', 'S', (Cue('c', 'Silence', Termination.FINITE, ()),)).publish_draft('s', 'r1')
        lib = lib.with_setlist(Setlist('x', 'X', ('s',)))
        self.assertTrue(selected_build_readiness(lib.resolve('x', 'bx'), {}).ready)

    def test_invalid_relationships_are_structurally_invalid(self):
        bad_rev = dataclasses.replace(self.build.entries[0].revision, cues=(
            Cue('c1', 'X', Termination.OPERATOR_ENDED, (Layer('l1', 'a1', 'A', Extent.FINITE),)),))
        b = dataclasses.replace(self.build, entries=(dataclasses.replace(self.build.entries[0], revision=bad_rev),))
        r = selected_build_readiness(b, self.present)
        self.assertEqual((r.ready, r.reason), (False, 'BUILD_INVALID'))
        self.assertIn('BAD_TERMINATION', r.detail)
        self.assertIn('BAD_TERMINATION', [v.code for v in validate_build(b)])

    def test_unavailable_and_corrupt_assets_are_distinguished(self):
        self.assertEqual(selected_build_readiness(self.build, {}).reason, 'ASSET_MISSING')
        self.assertEqual(selected_build_readiness(self.build, {'a1': digest('9')}).reason, 'ASSET_CORRUPT')

    def test_the_check_uses_the_layers_not_the_declared_collection(self):
        # the collection claims a digest that the files satisfy, but the cue needs a different asset
        b = dataclasses.replace(self.build, assets=(self.lib.asset('a2'),))
        self.assertEqual(selected_build_readiness(b, {'a2': digest('2')}).reason, 'INCOMPLETE_CLOSURE')

    def test_no_fallback_to_another_valid_build(self):
        other = self.lib.with_setlist(Setlist('set2', 'Other', ('s1',))).resolve('set2', 'b2')
        r = selected_build_readiness(dataclasses.replace(self.build, assets=()), self.present)
        self.assertFalse(r.ready)
        self.assertNotIn('b2', repr(r))
        self.assertTrue(selected_build_readiness(other, self.present).ready)

    def test_a_non_build_is_not_ready(self):
        self.assertEqual(selected_build_readiness('b1', {}).reason, 'BUILD_INVALID')


class SetlistRepetitionTests(unittest.TestCase):
    """ADR 0017: a setlist is an ordered collection of references to songs; nothing forbids a repeat."""

    def lib(self):
        return (published(base_library()).create_draft('s2', 'Two', (cue('c2', 'Two', [layer('l2', 'a2')]),))
                .publish_draft('s2', 'r1').with_setlist(Setlist('set', 'Show', ('s1', 's2', 's1'))))

    def test_a_song_may_be_referenced_twice_in_order_sharing_song_and_assets(self):
        lib = self.lib()
        self.assertEqual(lib.setlist('set').songs, ('s1', 's2', 's1'))
        b = lib.resolve('set', 'b1')
        self.assertEqual([e.song_id for e in b.entries], ['s1', 's2', 's1'])
        self.assertIs(b.entries[0].revision, b.entries[2].revision)
        self.assertEqual([a.asset_id for a in b.assets], ['a1', 'a2'])
        self.assertEqual(len(lib.songs), 2)

    def test_repeats_survive_the_manifest_and_keep_distinct_positions(self):
        lib = self.lib()
        b = lib.resolve('set', 'b1')
        doc = dump_manifest(lib, (b,))
        self.assertEqual([e['position'] for e in doc['setlists'][0]['songs']], [1, 2, 3])
        self.assertEqual([e['position'] for e in doc['builds'][0]['entries']], [1, 2, 3])
        loaded = load_manifest(doc)
        self.assertEqual(loaded.library.setlist('set').songs, ('s1', 's2', 's1'))
        self.assertEqual(loaded.builds[0], b)

    def test_the_simulated_sequence_has_one_instance_per_occurrence(self):
        seq = sequence_from_build(self.lib().resolve('set', 'b1'))
        self.assertEqual([c.cue_id for c in seq], ['c1', 'c2', 'c1'])

    def test_a_repeat_pins_one_revision_and_a_later_revision_does_not_split_it(self):
        lib = self.lib()
        b = lib.resolve('set', 'b1')
        lib2 = lib.begin_revision('s1').edit_draft('s1', (cue('c1', 'v2'),)).publish_draft('s1', 'r2')
        self.assertEqual([e.revision.revision_id for e in lib2.resolve('set', 'b2').entries], ['r2', 'r1', 'r2'])
        self.assertEqual([e.revision.revision_id for e in b.entries], ['r1', 'r1', 'r1'])

    def test_a_build_whose_repeats_pin_different_revisions_is_inconsistent(self):
        lib = self.lib()
        b = lib.resolve('set', 'b1')
        other = dataclasses.replace(b.entries[0].revision, revision_id='r9')
        bad = dataclasses.replace(b, entries=(b.entries[0], b.entries[1], dataclasses.replace(b.entries[2], revision=other)))
        self.assertIn('INCONSISTENT_REVISION', [v.code for v in validate_build(bad)])


if __name__ == '__main__':
    unittest.main()
