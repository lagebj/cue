"""V1 milestone: the minimal versioned logical manifest and its validation.

The manifest is an in-memory schema and fixture representation; no storage format is chosen (ADR 0017
leaves serialisation, identifier scheme and digest algorithm undecided)."""
import copy
import unittest

from cue.domain.manifest import SCHEMA_VERSION, ManifestError, dump_manifest, load_manifest
from cue.domain.model import Extent, Termination


def valid_doc() -> dict:
    return {
        'schema_version': SCHEMA_VERSION,
        'assets': [
            {'id': 'a1', 'label': 'intro.wav', 'digest': {'algorithm': 'sha256', 'value': '1' * 64}},
            {'id': 'a2', 'label': 'pad.wav', 'digest': {'algorithm': 'sha256', 'value': '2' * 64}},
        ],
        'songs': [
            {'id': 's1', 'label': 'One', 'published': [
                {'revision': 'r1', 'cues': [
                    {'id': 'c1', 'label': 'Intro', 'position': 1, 'termination': 'finite',
                     'layers': [{'id': 'l1', 'asset': 'a1', 'bus': 'A', 'extent': 'finite'}]},
                    {'id': 'c2', 'label': 'Drone', 'position': 2, 'termination': 'operator_ended',
                     'layers': [{'id': 'l2', 'asset': 'a2', 'bus': 'B', 'extent': 'indefinite'}]},
                ]}], 'draft': None},
            {'id': 's2', 'label': None, 'published': [], 'draft': {'base_revision': None, 'cues': []}},
        ],
        'setlists': [{'id': 'set', 'label': 'Show', 'songs': [{'song': 's1', 'position': 1}]}],
        'builds': [{'id': 'b1', 'setlist': 'set', 'entries': [{'song': 's1', 'revision': 'r1', 'position': 1}]}],
    }


def codes(doc) -> list[str]:
    try:
        load_manifest(doc)
    except ManifestError as e:
        return [v.code for v in e.violations]
    return []


def mutated(fn) -> dict:
    d = valid_doc()
    fn(d)
    return d


class LoadTests(unittest.TestCase):
    def test_a_valid_manifest_loads_into_the_domain_model(self):
        loaded = load_manifest(valid_doc())
        lib = loaded.library
        self.assertEqual([a.asset_id for a in lib.assets], ['a1', 'a2'])
        cues = lib.song('s1').latest_published.cues
        self.assertEqual([c.cue_id for c in cues], ['c1', 'c2'])
        self.assertEqual(cues[1].termination, Termination.OPERATOR_ENDED)
        self.assertEqual(cues[1].layers[0].extent, Extent.INDEFINITE)
        self.assertFalse(lib.song('s2').is_published)
        self.assertIsNone(lib.song('s2').label)
        self.assertEqual(loaded.builds[0].entries[0].revision.revision_id, 'r1')

    def test_ordering_follows_explicit_positions_not_list_order(self):
        d = valid_doc()
        d['songs'][0]['published'][0]['cues'].reverse()
        cues = load_manifest(d).library.song('s1').latest_published.cues
        self.assertEqual([c.cue_id for c in cues], ['c1', 'c2'])

    def test_dump_and_load_round_trip_preserves_identities_order_and_builds(self):
        loaded = load_manifest(valid_doc())
        again = load_manifest(dump_manifest(loaded.library, loaded.builds))
        self.assertEqual(again, loaded)

    def test_dumping_is_deterministic(self):
        loaded = load_manifest(valid_doc())
        self.assertEqual(dump_manifest(loaded.library, loaded.builds), dump_manifest(loaded.library, loaded.builds))

    def test_the_manifest_carries_no_paths_device_ids_or_transport(self):
        m = load_manifest(valid_doc())
        text = repr(dump_manifest(m.library, m.builds))
        for forbidden in ('/', 'card', 'hw:', 'usb', 'hid', 'mpv', 'alsa'):
            self.assertNotIn(forbidden, text.lower().replace('sha256', ''), forbidden)

    def test_loading_never_mutates_its_input(self):
        d = valid_doc()
        before = copy.deepcopy(d)
        load_manifest(d)
        self.assertEqual(d, before)


class RejectionTests(unittest.TestCase):
    def test_unsupported_or_missing_schema_version(self):
        self.assertEqual(codes(mutated(lambda d: d.update(schema_version=SCHEMA_VERSION + 1))), ['UNSUPPORTED_SCHEMA'])
        self.assertEqual(codes(mutated(lambda d: d.pop('schema_version'))), ['UNSUPPORTED_SCHEMA'])
        self.assertEqual(codes(mutated(lambda d: d.update(schema_version='1'))), ['UNSUPPORTED_SCHEMA'])
        self.assertEqual(codes(mutated(lambda d: d.update(schema_version=True))), ['UNSUPPORTED_SCHEMA'])

    def test_a_non_mapping_document(self):
        self.assertEqual(codes([]), ['MALFORMED'])
        self.assertEqual(codes(None), ['MALFORMED'])

    def test_missing_required_identities(self):
        self.assertIn('MISSING_ID', codes(mutated(lambda d: d['assets'][0].pop('id'))))
        self.assertIn('MISSING_ID', codes(mutated(lambda d: d['songs'][0].pop('id'))))
        self.assertIn('MISSING_ID', codes(mutated(lambda d: d['songs'][0]['published'][0]['cues'][0].pop('id'))))
        self.assertIn('MISSING_ID', codes(mutated(lambda d: d['songs'][0]['published'][0].pop('revision'))))
        self.assertIn('MISSING_ID', codes(mutated(lambda d: d['builds'][0].pop('id'))))

    def test_duplicate_identities(self):
        self.assertIn('DUPLICATE_ID', codes(mutated(lambda d: d['assets'].append(copy.deepcopy(d['assets'][0])))))
        self.assertIn('DUPLICATE_ID', codes(mutated(lambda d: d['songs'].append(copy.deepcopy(d['songs'][0])))))
        self.assertIn('DUPLICATE_ID', codes(mutated(lambda d: d['setlists'].append(copy.deepcopy(d['setlists'][0])))))
        self.assertIn('DUPLICATE_ID', codes(mutated(lambda d: d['builds'].append(copy.deepcopy(d['builds'][0])))))
        self.assertIn('DUPLICATE_ID', codes(mutated(
            lambda d: d['songs'][0]['published'][0]['cues'][1].update(id='c1'))))

    def test_dangling_and_invalid_references(self):
        self.assertIn('DANGLING_ASSET', codes(mutated(
            lambda d: d['songs'][0]['published'][0]['cues'][0]['layers'][0].update(asset='ghost'))))
        self.assertIn('DANGLING_SONG', codes(mutated(lambda d: d['setlists'][0]['songs'][0].update(song='ghost'))))
        self.assertIn('DANGLING_REVISION', codes(mutated(lambda d: d['builds'][0]['entries'][0].update(revision='r9'))))
        self.assertIn('DANGLING_SONG', codes(mutated(lambda d: d['builds'][0]['entries'][0].update(song='ghost'))))

    def test_inconsistent_revision_relationships(self):
        self.assertIn('INCONSISTENT_REVISION', codes(mutated(
            lambda d: d['songs'][1]['draft'].update(base_revision='r1'))))   # s2 has no r1
        self.assertIn('DUPLICATE_ID', codes(mutated(
            lambda d: d['songs'][0]['published'].append(copy.deepcopy(d['songs'][0]['published'][0])))))

    def test_a_build_stays_valid_when_its_setlist_later_changes_or_disappears(self):
        self.assertEqual(codes(mutated(lambda d: d['setlists'][0].update(songs=[]))), [])
        self.assertEqual(codes(mutated(lambda d: d.update(setlists=[]))), [])

    def test_a_build_pins_the_asset_digests_of_its_revisions(self):
        loaded = load_manifest(valid_doc())
        self.assertEqual([a.asset_id for a in loaded.builds[0].assets], ['a1', 'a2'])

    def test_invalid_or_ambiguous_ordering(self):
        self.assertIn('BAD_ORDER', codes(mutated(
            lambda d: d['songs'][0]['published'][0]['cues'][1].update(position=1))))     # duplicate
        self.assertIn('BAD_ORDER', codes(mutated(
            lambda d: d['songs'][0]['published'][0]['cues'][1].update(position=4))))     # gap
        self.assertIn('BAD_ORDER', codes(mutated(
            lambda d: d['songs'][0]['published'][0]['cues'][1].pop('position'))))
        self.assertIn('BAD_ORDER', codes(mutated(
            lambda d: d['songs'][0]['published'][0]['cues'][1].update(position='2'))))
        self.assertIn('BAD_ORDER', codes(mutated(lambda d: d['setlists'][0]['songs'][0].update(position=0))))
        self.assertIn('BAD_ORDER', codes(mutated(lambda d: d['builds'][0]['entries'][0].update(position=2))))

    def test_invalid_cue_termination_policy(self):
        self.assertIn('BAD_TERMINATION', codes(mutated(
            lambda d: d['songs'][0]['published'][0]['cues'][0].update(termination='sometimes'))))
        self.assertIn('BAD_TERMINATION', codes(mutated(
            lambda d: d['songs'][0]['published'][0]['cues'][0].pop('termination'))))
        self.assertIn('BAD_TERMINATION', codes(mutated(    # operator-ended without an indefinite layer
            lambda d: d['songs'][0]['published'][0]['cues'][1]['layers'][0].update(extent='finite'))))
        self.assertIn('BAD_TERMINATION', codes(mutated(
            lambda d: d['songs'][0]['published'][0]['cues'][0]['layers'][0].update(extent='forever'))))

    def test_bad_digests(self):
        self.assertIn('BAD_DIGEST', codes(mutated(lambda d: d['assets'][0]['digest'].update(algorithm='md5'))))
        self.assertIn('BAD_DIGEST', codes(mutated(lambda d: d['assets'][0]['digest'].update(value='xyz'))))
        self.assertIn('BAD_DIGEST', codes(mutated(lambda d: d['assets'][0].pop('digest'))))

    def test_every_violation_is_reported_not_only_the_first(self):
        d = valid_doc()
        d['assets'][0].pop('id')
        d['setlists'][0]['songs'][0]['song'] = 'ghost'
        self.assertGreaterEqual(len(set(codes(d))), 2)

    def test_a_draft_in_a_setlist_is_refused(self):
        self.assertIn('UNPUBLISHED_SONG_IN_SETLIST', codes(mutated(
            lambda d: d['setlists'][0]['songs'].append({'song': 's2', 'position': 2}))))

    def test_an_invalid_manifest_leaves_a_previously_loaded_state_intact(self):
        good = load_manifest(valid_doc())
        held, snapshot = good, copy.deepcopy(good)
        with self.assertRaises(ManifestError):
            load_manifest(mutated(lambda d: d['songs'][0]['published'][0]['cues'][0]['layers'][0].update(asset='ghost')))
        self.assertIs(held, good)
        self.assertEqual(good, snapshot)

    def test_unknown_keys_are_not_silently_accepted(self):
        self.assertIn('MALFORMED', codes(mutated(lambda d: d.update(surprise=1))))
        self.assertIn('MALFORMED', codes(mutated(lambda d: d['assets'][0].update(path='/media/usb/x.wav'))))


if __name__ == '__main__':
    unittest.main()
