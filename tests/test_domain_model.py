"""V1 milestone: logical domain model contracts (ADR 0017, ADR 0034). Pure in-memory values; no I/O."""
import dataclasses
import unittest

from cue.domain.model import (Asset, ContentDigest, Cue, DomainError, Extent, Layer, Library, Setlist, Termination)


def digest(c: str) -> ContentDigest:
    return ContentDigest('sha256', c * 64)


def layer(lid='l1', asset='a1', bus='A', extent=Extent.FINITE):
    return Layer(lid, asset, bus, extent)


def cue(cid='c1', label='Intro', layers=None, termination=Termination.FINITE):
    return Cue(cid, label, termination, tuple(layers if layers is not None else [layer()]))


def base_library() -> Library:
    return Library().with_asset(Asset('a1', 'intro.wav', digest('1'))).with_asset(Asset('a2', 'outro.wav', digest('2')))


def published(lib: Library, song='s1', label='Song One', rev='r1', cues=None) -> Library:
    lib = lib.create_draft(song, label, tuple(cues if cues is not None else [cue()]))
    return lib.publish_draft(song, rev)


class IdentityTests(unittest.TestCase):
    def test_renaming_a_song_or_cue_label_never_changes_identity(self):
        lib = published(base_library())
        renamed = lib.rename_song('s1', 'Another Name')
        self.assertEqual(renamed.song('s1').song_id, 's1')
        self.assertEqual(renamed.song('s1').label, 'Another Name')
        self.assertEqual(renamed.song('s1').latest_published, lib.song('s1').latest_published)

    def test_reordering_a_setlist_keeps_every_song_identity(self):
        lib = published(published(base_library(), 's1'), 's2', 'Two', cues=[cue('c2', 'Two', [layer('l2', 'a2')])])
        lib = lib.with_setlist(Setlist('set', 'Show', ('s1', 's2')))
        flipped = lib.with_setlist(Setlist('set', 'Show', ('s2', 's1')))
        self.assertEqual(flipped.setlist('set').songs, ('s2', 's1'))
        self.assertEqual(flipped.song('s1'), lib.song('s1'))
        self.assertEqual(flipped.song('s2'), lib.song('s2'))

    def test_cue_order_is_explicit_and_cue_identity_independent_of_position_and_label(self):
        a, b = cue('c1', 'A'), cue('c2', 'B', [layer('l2', 'a2')])
        lib = published(base_library(), cues=[a, b])
        self.assertEqual([c.cue_id for c in lib.song('s1').latest_published.cues], ['c1', 'c2'])
        lib = lib.begin_revision('s1').edit_draft('s1', (dataclasses.replace(b, label='Renamed'), a)).publish_draft('s1', 'r2')
        self.assertEqual([c.cue_id for c in lib.song('s1').latest_published.cues], ['c2', 'c1'])

    def test_identical_filename_does_not_make_assets_identical(self):
        x = Asset('a-x', 'take.wav', digest('a'))
        y = Asset('a-y', 'take.wav', digest('b'))
        self.assertEqual(x.label, y.label)
        self.assertNotEqual(x.digest, y.digest)
        lib = Library().with_asset(x).with_asset(y)
        self.assertEqual(len(lib.assets), 2)

    def test_an_asset_id_is_immutable_content(self):
        lib = base_library()
        with self.assertRaises(DomainError) as ctx:
            lib.with_asset(Asset('a1', 'intro.wav', digest('9')))
        self.assertIn('ASSET_MISMATCH', [v.code for v in ctx.exception.violations])
        self.assertEqual(lib.asset('a1').digest, digest('1'))

    def test_registering_the_identical_asset_again_is_idempotent(self):
        lib = base_library()
        self.assertEqual(lib.with_asset(Asset('a1', 'intro.wav', digest('1'))), lib)

    def test_several_layers_and_songs_may_share_one_asset(self):
        shared = [layer('l1', 'a1'), layer('l2', 'a1', 'B')]
        lib = published(base_library(), 's1', cues=[cue('c1', 'X', shared)])
        lib = published(lib, 's2', 'Other', cues=[cue('c9', 'Y', [layer('l9', 'a1')])])
        self.assertEqual(len(lib.assets), 2)
        self.assertEqual(lib.referenced_asset_ids(), {'a1'})

    def test_a_song_may_contain_zero_one_or_many_cues(self):
        lib = base_library()
        for n, song in enumerate(('s0', 's1', 's3')):
            cues = [cue(f'{song}-c{i}', 'c', [layer(f'{song}-l{i}')]) for i in range(n if n < 2 else 3)]
            lib = published(lib, song, song.upper(), cues=cues)
        self.assertEqual([len(lib.song(s).latest_published.cues) for s in ('s0', 's1', 's3')], [0, 1, 3])


class DraftVersusPublishedTests(unittest.TestCase):
    def test_a_provisional_draft_needs_no_name_cue_setlist_or_audio(self):
        lib = Library().create_draft('riff')
        song = lib.song('riff')
        self.assertIsNone(song.label)
        self.assertEqual(song.revisions, ())
        self.assertEqual(song.draft.cues, ())
        self.assertFalse(song.is_published)
        self.assertEqual(lib.setlists, ())
        self.assertEqual(lib.assets, ())

    def test_creating_and_naming_a_draft_never_publishes_or_enters_a_setlist(self):
        lib = published(base_library()).with_setlist(Setlist('set', 'Show', ('s1',)))
        lib2 = lib.create_draft('riff').rename_song('riff', 'Riff in D')
        self.assertEqual(lib2.song('riff').label, 'Riff in D')
        self.assertEqual(lib2.song('riff').revisions, ())
        self.assertEqual(lib2.setlist('set'), lib.setlist('set'))
        self.assertEqual(lib2.published_song_ids(), ('s1',))

    def test_a_draft_cannot_be_placed_in_a_setlist_before_publication(self):
        lib = Library().create_draft('riff', 'Riff')
        with self.assertRaises(DomainError) as ctx:
            lib.with_setlist(Setlist('set', 'Show', ('riff',)))
        self.assertIn('UNPUBLISHED_SONG_IN_SETLIST', [v.code for v in ctx.exception.violations])

    def test_publication_requires_a_name(self):
        lib = Library().create_draft('riff')
        with self.assertRaises(DomainError) as ctx:
            lib.publish_draft('riff', 'r1')
        self.assertIn('MISSING_LABEL', [v.code for v in ctx.exception.violations])
        self.assertFalse(lib.song('riff').is_published)

    def test_editing_a_draft_never_alters_a_published_revision(self):
        lib = published(base_library())
        before = lib.song('s1').latest_published
        edited = lib.begin_revision('s1').edit_draft('s1', (cue('c1', 'Changed'), cue('c2', 'New', [layer('l2', 'a2')])))
        self.assertEqual(edited.song('s1').latest_published, before)
        self.assertEqual(len(edited.song('s1').draft.cues), 2)
        self.assertEqual(edited.song('s1').draft.base_revision_id, 'r1')

    def test_setlist_follows_latest_published_and_ignores_a_newer_draft(self):
        lib = published(base_library()).with_setlist(Setlist('set', 'Show', ('s1',)))
        lib = lib.begin_revision('s1').edit_draft('s1', (cue('c1', 'Draft only'),))
        build = lib.resolve('set', 'b1')
        self.assertEqual(build.entries[0].revision.revision_id, 'r1')
        self.assertEqual(build.entries[0].revision.cues[0].label, 'Intro')
        lib = lib.publish_draft('s1', 'r2')
        self.assertEqual(lib.resolve('set', 'b2').entries[0].revision.revision_id, 'r2')

    def test_revision_ids_are_unique_per_song(self):
        lib = published(base_library()).begin_revision('s1')
        with self.assertRaises(DomainError) as ctx:
            lib.publish_draft('s1', 'r1')
        self.assertIn('DUPLICATE_ID', [v.code for v in ctx.exception.violations])

    def test_a_failed_operation_leaves_the_library_unchanged(self):
        lib = published(base_library())
        snapshot = lib
        for op in (lambda: lib.rename_song('missing', 'x'),
                   lambda: lib.create_draft('s1'),
                   lambda: lib.edit_draft('s1', ()),
                   lambda: lib.publish_draft('s1', 'r9')):
            with self.assertRaises(DomainError):
                op()
        self.assertEqual(lib, snapshot)

    def test_a_song_cannot_carry_a_dangling_asset_reference(self):
        with self.assertRaises(DomainError) as ctx:
            published(base_library(), cues=[cue('c1', 'X', [layer('l1', 'nope')])])
        self.assertIn('DANGLING_ASSET', [v.code for v in ctx.exception.violations])


class SharedSongTests(unittest.TestCase):
    def test_a_song_is_shared_by_several_setlists_without_duplicate_entities(self):
        lib = published(published(base_library(), 's1'), 's2', 'Two', cues=[cue('c2', 'Two', [layer('l2', 'a2')])])
        lib = lib.with_setlist(Setlist('one', 'One', ('s1', 's2'))).with_setlist(Setlist('two', 'Two', ('s2',)))
        self.assertEqual(len(lib.songs), 2)
        b1, b2 = lib.resolve('one', 'b1'), lib.resolve('two', 'b2')
        self.assertIs(b1.entries[1].revision, b2.entries[0].revision)

    def test_a_setlist_cannot_reference_an_unknown_song(self):
        with self.assertRaises(DomainError) as ctx:
            base_library().with_setlist(Setlist('set', 'Show', ('ghost',)))
        self.assertIn('DANGLING_SONG', [v.code for v in ctx.exception.violations])

    def test_a_song_may_appear_more_than_once_in_a_setlist(self):
        lib = published(base_library()).with_setlist(Setlist('set', 'Show', ('s1', 's1')))
        self.assertEqual(lib.setlist('set').songs, ('s1', 's1'))    # ADR 0017: an ordered collection of references
        self.assertEqual(len(lib.songs), 1)


class BuildTests(unittest.TestCase):
    def setUp(self):
        self.lib = published(base_library()).with_setlist(Setlist('set', 'Show', ('s1',)))

    def test_a_published_revision_after_resolution_does_not_alter_the_resolved_build(self):
        build = self.lib.resolve('set', 'b1')
        newer = self.lib.begin_revision('s1').edit_draft('s1', (cue('c1', 'v2', [layer('l1', 'a2')]),)).publish_draft('s1', 'r2')
        self.assertEqual(newer.resolve('set', 'b2').entries[0].revision.revision_id, 'r2')
        self.assertEqual(build.entries[0].revision.revision_id, 'r1')
        self.assertEqual(build.entries[0].revision.cues[0].layers[0].asset_id, 'a1')

    def test_resolving_a_new_build_does_not_mutate_a_previous_one(self):
        first = self.lib.resolve('set', 'b1')
        copy = dataclasses.replace(first)
        self.lib.with_setlist(Setlist('set', 'Show', ())).resolve('set', 'b2')
        self.assertEqual(first, copy)

    def test_repeated_resolution_of_the_same_inputs_is_consistent(self):
        a, b = self.lib.resolve('set', 'b1'), self.lib.resolve('set', 'b1')
        self.assertEqual(a, b)
        c = self.lib.resolve('set', 'b2')
        self.assertEqual((a.setlist_id, a.entries, a.assets), (c.setlist_id, c.entries, c.assets))
        self.assertNotEqual(a.build_id, c.build_id)

    def test_a_build_pins_the_asset_digests_it_needs(self):
        build = self.lib.resolve('set', 'b1')
        self.assertEqual([(a.asset_id, a.digest) for a in build.assets], [('a1', digest('1'))])
        self.assertEqual(build.required_asset_ids(), ('a1',))

    def test_a_build_cannot_be_resolved_from_a_draft_only_song_or_unknown_setlist(self):
        with self.assertRaises(DomainError):
            self.lib.resolve('missing', 'b1')
        with self.assertRaises(DomainError):
            self.lib.resolve('set', '')

    def test_builds_are_immutable_values(self):
        build = self.lib.resolve('set', 'b1')
        with self.assertRaises(dataclasses.FrozenInstanceError):
            build.build_id = 'other'
        with self.assertRaises(dataclasses.FrozenInstanceError):
            build.entries[0].revision.cues[0].label = 'x'


class CueInvariantTests(unittest.TestCase):
    def codes(self, c):
        try:
            published(base_library(), cues=[c])
        except DomainError as e:
            return [v.code for v in e.violations]
        return []

    def test_valid_termination_policies(self):
        self.assertEqual(self.codes(cue(termination=Termination.FINITE)), [])
        self.assertEqual(self.codes(cue(termination=Termination.LEGACY)), [])
        self.assertEqual(self.codes(cue(termination=Termination.OPERATOR_ENDED,
                                        layers=[layer('l1', 'a1', 'A', Extent.INDEFINITE), layer('l2', 'a2')])), [])

    def test_operator_ended_needs_an_indefinite_layer_and_finite_forbids_one(self):
        self.assertIn('BAD_TERMINATION', self.codes(cue(termination=Termination.OPERATOR_ENDED)))
        self.assertIn('BAD_TERMINATION', self.codes(cue(termination=Termination.FINITE,
                                                        layers=[layer(extent=Extent.INDEFINITE)])))

    def test_a_legacy_cue_is_exactly_one_finite_layer(self):
        self.assertIn('BAD_TERMINATION', self.codes(cue(termination=Termination.LEGACY,
                                                        layers=[layer('l1'), layer('l2', 'a2')])))
        self.assertIn('BAD_TERMINATION', self.codes(cue(termination=Termination.LEGACY, layers=[])))

    def test_missing_and_malformed_identities_are_rejected(self):
        self.assertIn('MISSING_ID', self.codes(cue(cid='')))
        self.assertIn('INVALID_ID', self.codes(cue(cid='has space')))
        self.assertIn('MISSING_ID', self.codes(cue(layers=[layer(lid='')])))

    def test_duplicate_layer_or_cue_identities_are_rejected(self):
        self.assertIn('DUPLICATE_ID', self.codes(cue(layers=[layer('l1'), layer('l1', 'a2')])))
        lib = published(base_library(), 's1')
        with self.assertRaises(DomainError) as ctx:
            published(lib, 's2', 'Other')   # the default cue 'c1' already belongs to s1
        self.assertIn('DUPLICATE_ID', [v.code for v in ctx.exception.violations])

    def test_an_unknown_termination_value_is_rejected_not_defaulted(self):
        bad = Cue('c1', 'X', 'sometimes', (layer(),))
        self.assertIn('BAD_TERMINATION', self.codes(bad))


class CreativeCompatibilityTests(unittest.TestCase):
    """Only identity and revision references are foundational; no creative entity exists in V1."""

    def test_an_arrangement_revision_keeps_cue_and_layer_identities_across_revisions(self):
        lib = published(base_library())
        r2 = lib.begin_revision('s1').edit_draft('s1', (cue('c1', 'Intro v2', [layer('l1', 'a2')]),)).publish_draft('s1', 'r2')
        revs = r2.song('s1').revisions
        self.assertEqual([r.revision_id for r in revs], ['r1', 'r2'])
        self.assertEqual(revs[0].cues[0].cue_id, revs[1].cues[0].cue_id)
        self.assertEqual(revs[0].cues[0].layers[0].layer_id, revs[1].cues[0].layers[0].layer_id)
        self.assertNotEqual(revs[0].cues[0].layers[0].asset_id, revs[1].cues[0].layers[0].asset_id)

    def test_retained_alternative_versions_stay_retrievable(self):
        lib = published(base_library())
        r2 = lib.begin_revision('s1').publish_draft('s1', 'r2')
        self.assertEqual(r2.song('s1').revision('r1').revision_id, 'r1')

    def test_no_creative_session_capture_or_take_entities_exist_yet(self):
        import cue.domain.model as m
        for name in ('Session', 'CreativeSession', 'Capture', 'Take', 'Recipe', 'CueSlot', 'Candidate'):
            self.assertFalse(hasattr(m, name), name)


if __name__ == '__main__':
    unittest.main()
