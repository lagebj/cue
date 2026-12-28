"""V4T T3: published timing pins. Production store interfaces on a real temporary store: explicit exact per-song choice, strict build format 2,
the complete verification chain, derived capability honesty and unchanged activation, rollback and readiness. Software and
temporary-filesystem evidence only; nothing here is appliance, hardware or concert evidence."""
import dataclasses
import json
import os
import shutil
import unittest
from dataclasses import replace

from cue.domain import timing as T
from cue.domain.model import Setlist
from cue.store import errors as E
from cue.store import fsio
from cue.store import schema as S
from cue.store import view
from cue.store.errors import StoreError
from tests import v43rig as V
from tests.pinrig import PinRig, timing_supported, tree
from tests.storerig import rd, sha


class Base(unittest.TestCase):
    def setUp(self):
        self.r = PinRig()
        self.addCleanup(self.r.cleanup)

    @property
    def st(self):
        return self.r.store

    def refused(self, fn, code=E.TIMING_PIN_INVALID, reason=None):
        before = self.r.state()
        with self.assertRaises(StoreError) as c:
            fn()
        self.assertEqual(c.exception.code, code, c.exception.detail)
        if reason is not None:
            self.assertEqual(c.exception.detail.get('reason'), reason)
        self.assertEqual(self.r.state(), before, 'a refused publication changes nothing, byte for byte')
        return c.exception


class ExplicitChoiceTests(Base):
    def test_a_pin_is_exactly_the_requested_revision_and_nothing_else(self):
        rec = self.r.approved('alpha', 0)
        newer = self.r.approved('alpha', 1)                       # a NEWER approved revision exists and is never chosen for the caller
        bid = self.r.publish(self.r.pin(rec))
        pb = self.st.published_build(bid)
        self.assertEqual([(p.song_id, p.revision_id, p.revision_digest, p.profile_digest) for p in pb.pins],
                         [('alpha', rec.revision_id, rec.revision_digest, rec.profile_digest)])
        self.assertNotEqual(rec.revision_id, newer.revision_id)

    def test_without_a_request_no_pin_exists_whatever_timing_is_retained(self):
        self.r.approved('alpha', 0)
        self.r.observe(5, song='alpha')
        bid = self.r.publish()
        self.assertEqual(self.st.published_build(bid).pins, ())
        self.assertEqual(json.loads(self.r.build_bytes(bid))['format'], 1)

    def test_an_explicit_none_for_a_song_is_no_pin_and_is_still_a_format_1_build(self):
        self.r.approved('alpha', 0)
        bid = self.r.publish(timing=[('alpha', None), ('beta', None)])
        self.assertEqual((self.st.published_build(bid).pins, json.loads(self.r.build_bytes(bid))['format']), ((), 1))

    def test_each_song_chooses_independently(self):
        a, b = self.r.approved('alpha', 0), self.r.approved('beta', 1)
        bid = self.r.publish(self.r.pin(a), self.r.pin(b, 'beta'))
        self.assertEqual([p.song_id for p in self.st.published_build(bid).pins], ['alpha', 'beta'])
        only = self.r.publish(self.r.pin(a), ('beta', None))
        self.assertEqual([p.song_id for p in self.st.published_build(only).pins], ['alpha'])

    def test_the_pin_chooses_the_exact_historical_revision_not_the_latest(self):
        first = self.r.approved('alpha', 0)
        self.r.approved('alpha', 1)
        bid = self.r.publish(self.r.pin(first))
        self.assertEqual(self.st.published_build(bid).pins[0].revision_id, first.revision_id)


class InvalidRequestTests(Base):
    def setUp(self):
        super().setUp()
        self.rec = self.r.approved('alpha', 0)
        self.beta = self.r.approved('beta', 1)

    def test_a_revision_of_another_song_is_refused(self):
        self.refused(lambda: self.r.publish(T.PublishedTimingPin('alpha', self.beta.revision_id, self.beta.revision_digest)),
                     reason='SONG_ASSOCIATION_MISMATCH')

    def test_an_unknown_revision_is_refused(self):
        self.refused(lambda: self.r.publish(T.PublishedTimingPin('alpha', '11111111-1111-4111-8111-111111111111', self.rec.revision_digest)),
                     reason='REVISION_UNKNOWN')

    def test_a_wrong_revision_digest_is_refused_and_is_never_replaced(self):
        self.refused(lambda: self.r.publish(T.PublishedTimingPin('alpha', self.rec.revision_id, self.rec.profile_digest)),
                     reason=T.DIGEST_MISMATCH)
        self.refused(lambda: self.r.publish(T.PublishedTimingPin('alpha', self.rec.revision_id, '0' * 64)), reason=T.DIGEST_MISMATCH)

    def test_a_duplicate_or_contradictory_pin_is_refused(self):
        p = self.r.pin(self.rec)
        self.refused(lambda: self.r.publish(p, p), reason='DUPLICATE_PIN')
        self.refused(lambda: self.r.publish(p, ('alpha', None)), reason='DUPLICATE_PIN')
        self.refused(lambda: self.r.publish(('alpha', None), p), reason='DUPLICATE_PIN')

    def test_a_song_that_is_not_in_the_build_is_refused(self):
        self.st.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('beta-only', 'B', ('beta',))), expected_generation=self.r.gen)
        self.refused(lambda: self.st.publish_build('beta-only', policy=None, timing=[self.r.pin(self.rec)]), reason='SONG_NOT_IN_BUILD')

    def test_a_malformed_request_is_refused(self):
        for bad in ('alpha', {'alpha': self.rec.revision_id}, [object()], [('alpha',)], [('alpha', self.rec.revision_id)], 7):
            self.refused(lambda bad=bad: self.st.publish_build('both', timing=bad), reason='MALFORMED_REQUEST')

    def test_a_retired_revision_is_not_newly_pinned_and_return_is_the_way_back(self):
        self.st.retire('alpha', self.rec.revision_id, mode='rehearsal', authorised=True, idle=True, expected_generation=self.r.gen)
        self.refused(lambda: self.r.publish(self.r.pin(self.rec)), reason='REVISION_RETIRED')
        self.st.return_to_revision('alpha', self.rec.revision_id, song_revision_id='r1', mode='rehearsal', authorised=True, idle=True,
                                   expected_generation=self.r.gen)
        again = self.st.catalog.timing.song('alpha').revisions[-1]
        bid = self.r.publish(self.r.pin(again))
        self.assertEqual(self.st.published_build(bid).pins[0].revision_id, again.revision_id)

    def test_a_stale_publication_request_is_refused_by_the_existing_freshness_contract(self):
        gen = self.r.gen
        self.r.observe(9, song='alpha')
        self.refused(lambda: self.r.publish(self.r.pin(self.rec), expected_generation=gen), code=E.REVISION_CONFLICT)

    def test_a_missing_revision_document_is_refused_never_replaced_or_skipped(self):
        os.chmod(os.path.join(self.r.root, 'objects', self.rec.revision_digest), 0o644)
        os.unlink(os.path.join(self.r.root, 'objects', self.rec.revision_digest))
        self.refused(lambda: self.r.publish(self.r.pin(self.rec)), reason=T.DOCUMENT_MISSING)

    def test_a_missing_profile_document_is_refused(self):
        os.unlink(os.path.join(self.r.root, 'objects', self.rec.profile_digest))
        self.refused(lambda: self.r.publish(self.r.pin(self.rec)), reason=T.DOCUMENT_MISSING)

    def test_a_damaged_revision_or_profile_document_is_refused(self):
        for d in (self.rec.revision_digest, self.rec.profile_digest):
            p = os.path.join(self.r.root, 'objects', d)
            raw = rd(p)
            os.chmod(p, 0o644)
            with open(p, 'wb') as f:
                f.write(raw[:-2] + b'  ')
            self.refused(lambda: self.r.publish(self.r.pin(self.rec)), reason=T.DIGEST_MISMATCH)
            with open(p, 'wb') as f:
                f.write(raw)

    def test_a_structure_that_is_not_the_one_in_the_build_is_refused(self):
        """The approval was made against r1; the build holds the song's LATER revision r2 with a different structure."""
        song = self.st.catalog.library.song('alpha')
        r1 = song.revisions[0]
        from cue.domain.model import SongRevision
        r2 = SongRevision('r2', r1.cues[:1])                      # one cue fewer: another portable structure
        self.st.commit_library(edit=lambda lib, new: replace(lib, songs=tuple(replace(s, revisions=s.revisions + (r2,)) if s.song_id == 'alpha' else s
                                                                          for s in lib.songs)), expected_generation=self.r.gen)
        exc = self.refused(lambda: self.r.publish(self.r.pin(self.rec)))
        self.assertEqual(exc.detail['reason'], T.STRUCTURE_MISMATCH)

    def test_a_pin_in_a_format_1_store_is_refused_and_never_transitions_it(self):
        r = PinRig(enable=False)
        self.addCleanup(r.cleanup)
        before = r.state()
        with self.assertRaises(StoreError) as c:
            r.store.publish_build('both', timing=[T.PublishedTimingPin('alpha', '11111111-1111-4111-8111-111111111111', 'a' * 64)])
        self.assertEqual(c.exception.code, E.TIMING_NOT_ENABLED)
        self.assertEqual(r.state(), before)
        self.assertIsNone(r.store.catalog.timing)
        self.assertEqual(json.loads(rd(os.path.join(r.root, 'catalog.json')))['format'], 1)

    def test_publication_with_only_none_choices_in_a_format_1_store_stays_format_1(self):
        r = PinRig(enable=False)
        self.addCleanup(r.cleanup)
        bid = r.store.publish_build('both', timing=[('alpha', None)])
        self.assertEqual((r.store.catalog.timing, json.loads(r.build_bytes(bid))['format']), (None, 1))


class BuildFormatTests(Base):
    def setUp(self):
        super().setUp()
        self.rec = self.r.approved('alpha', 0)
        self.bid = self.r.publish(self.r.pin(self.rec))
        self.doc = json.loads(self.r.build_bytes(self.bid))

    def decode(self, doc):
        return S.decode_build(json.loads(json.dumps(doc)), self.st.store_id, self.bid)

    def test_a_pinned_build_is_format_2_with_the_canonical_block_and_the_derived_capability(self):
        self.assertEqual(self.doc['format'], 2)
        self.assertEqual(self.doc['timing'], {'pins': [{'song_id': 'alpha', 'revision_id': self.rec.revision_id,
                                                        'revision_digest': self.rec.revision_digest,
                                                        'profile_digest': self.rec.profile_digest}]})
        self.assertEqual(self.doc['capabilities']['required'], ['adaptive_timing', 'legacy_cue'])

    def test_the_catalog_names_both_documents_among_the_builds_retention_digests(self):
        rec = self.st.catalog.build(self.bid)
        self.assertTrue({self.rec.revision_digest, self.rec.profile_digest} <= set(rec.digests))
        self.assertEqual(list(rec.digests), sorted(set(rec.digests)))

    def test_the_build_round_trips(self):
        pb = self.decode(self.doc)
        again = json.loads(S.encode_build(pb, self.st.store_id, pb.snapshot))
        self.assertEqual(again, self.doc)

    def test_unknown_malformed_or_contradictory_timing_blocks_fail_closed(self):
        def with_timing(t):
            d = json.loads(json.dumps(self.doc))
            d['timing'] = t
            return d
        p = self.doc['timing']['pins'][0]
        cases = {
            'unknown block key': with_timing({'pins': [p], 'extra': 1}),
            'no pins': with_timing({'pins': []}),
            'pins not a list': with_timing({'pins': p}),
            'unknown pin key': with_timing({'pins': [dict(p, extra=1)]}),
            'missing pin key': with_timing({'pins': [{k: v for k, v in p.items() if k != 'profile_digest'}]}),
            'bad revision id': with_timing({'pins': [dict(p, revision_id='not-a-uuid')]}),
            'bad digest': with_timing({'pins': [dict(p, revision_digest='xyz')]}),
            'profile equals revision': with_timing({'pins': [dict(p, profile_digest=p['revision_digest'])]}),
            'a song the build does not hold': with_timing({'pins': [dict(p, song_id='gamma')]}),
            'duplicate song': with_timing({'pins': [p, p]}),
        }
        for what, doc in cases.items():
            with self.assertRaises(StoreError, msg=what) as c:
                self.decode(doc)
            self.assertEqual(c.exception.code, E.STORE_CORRUPT, what)

    def test_a_format_2_build_without_a_block_or_a_format_1_build_with_one_is_corrupt(self):
        no_block = {k: v for k, v in self.doc.items() if k != 'timing'}
        with self.assertRaises(StoreError):
            self.decode(no_block)
        one = dict(self.doc, format=1)
        with self.assertRaises(StoreError):
            self.decode(one)

    def test_an_unsupported_build_format_is_refused_as_unsupported(self):
        with self.assertRaises(StoreError) as c:
            self.decode(dict(self.doc, format=3))
        self.assertEqual(c.exception.code, E.UNSUPPORTED_FORMAT)

    def test_a_build_that_states_less_capability_than_its_pin_derives_is_corrupt(self):
        d = json.loads(json.dumps(self.doc))
        d['capabilities']['required'] = ['legacy_cue']
        with self.assertRaises(StoreError) as c:
            self.decode(d)
        self.assertEqual(c.exception.code, E.STORE_CORRUPT)

    def test_a_timing_independent_build_of_a_format_2_store_is_the_format_1_document(self):
        plain = self.r.publish()
        d = json.loads(self.r.build_bytes(plain))
        self.assertEqual((d['format'], 'timing' in d, d['capabilities']['required']), (1, False, ['legacy_cue']))

    def test_the_format_2_document_of_an_unchanged_build_never_changes_when_timing_changes_later(self):
        raw = self.r.build_bytes(self.bid)
        self.r.approved('alpha', 3)
        self.r.observe(7, song='alpha')
        self.assertEqual(self.r.build_bytes(self.bid), raw)

    def test_a_pinned_build_in_a_store_that_never_enabled_timing_is_not_loadable(self):
        """A hand-made contradiction: the catalog is format 1 yet the build is format 2."""
        r = PinRig(enable=False)
        self.addCleanup(r.cleanup)
        bid = r.store.publish_build('both')
        pb = r.store.published_build(bid)
        fake = replace(pb, pins=(S.PinnedRevision('alpha', '11111111-1111-4111-8111-111111111111', 'a' * 64, 'b' * 64),),
                       required=('adaptive_timing', 'legacy_cue'))
        data = S.encode_build(fake, r.store.store_id, pb.snapshot)
        path = os.path.join(r.root, 'builds', bid + '.json')
        os.chmod(path, 0o644)
        with open(path, 'wb') as f:
            f.write(data)
        got, prob = r.store._load_build(bid)
        self.assertIsNone(got)
        self.assertEqual(prob.code, E.BUILD_CORRUPT)


class CapabilityHonestyTests(Base):
    def setUp(self):
        super().setUp()
        self.rec = self.r.approved('alpha', 0)
        self.bid = self.r.publish(self.r.pin(self.rec))

    def test_a_valid_pinned_build_is_structurally_valid_and_inspectable_but_names_the_missing_capability(self):
        self.assertEqual(self.st.verify(), [])
        row = view.library_view(self.st.snapshot())['builds'][0]
        self.assertEqual((row['playback_supported'], row['missing_capabilities'], row['timing_pins'], row['integrity']),
                         (False, ['adaptive_timing'], 1, 'intact_or_unverified'))
        self.assertEqual(row['playback_unavailable_because'], ['CAPABILITY_UNSUPPORTED'])
        self.assertFalse(row['playback_ready'])

    def test_adaptive_timing_is_not_a_playback_capability_of_this_release(self):
        from cue.domain import capabilities as CAP
        self.assertNotIn('adaptive_timing', CAP.PLAYBACK_CAPABILITIES)
        self.assertEqual(CAP.unsupported(('adaptive_timing', 'legacy_cue')), ('adaptive_timing',))

    def test_publication_neither_activates_nor_starts_anything(self):
        self.assertEqual((self.st.selection.active, self.st.selection.previous), (None, None))
        self.assertEqual(self.st.snapshot().pending, ())

    def selection_bytes(self):
        return (self.st.selection.active, self.st.selection.previous, self.st.selection.seq,
                open(os.path.join(self.r.root, 'selection.json'), 'rb').read())

    def test_D_T3_1_activating_a_build_that_genuinely_needs_an_unsupported_capability_is_refused_and_a_working_selection_is_preserved(self):
        plain = self.r.publish()
        self.st.activate(plain, idle=True)
        before, state = self.selection_bytes(), self.r.state()
        with self.assertRaises(StoreError) as c:
            self.st.activate(self.bid, idle=True)
        self.assertEqual((c.exception.code, c.exception.detail['reason'], c.exception.detail['missing_capabilities']),
                         (E.ACTIVATION_REFUSED, 'CAPABILITY_UNSUPPORTED', ['adaptive_timing']))
        self.assertEqual(self.selection_bytes(), before)
        self.assertEqual(self.r.state(), state, 'the refusal reaches no commit boundary: no staging, intent or generation')
        self.assertEqual(self.st.readiness(plain)[0], 'prepared')                      # the working performance stays ready
        self.st.playback_plan()                                                         # and still plays

    def test_D_T3_1_rollback_to_an_unsupported_timing_build_is_refused_with_the_selection_unchanged(self):
        with timing_supported():
            self.st.activate(self.bid, idle=True)                                        # a historical selection from a release that supported it
        plain = self.r.publish()
        self.st.activate(plain, idle=True)
        before, state = self.selection_bytes(), self.r.state()
        with self.assertRaises(StoreError) as c:
            self.st.rollback(idle=True)
        self.assertEqual((c.exception.code, c.exception.detail['reason']), (E.ACTIVATION_REFUSED, 'CAPABILITY_UNSUPPORTED'))
        self.assertEqual(self.selection_bytes(), before)
        self.assertEqual(self.r.state(), state)

    def test_structural_preparation_stays_available_and_is_not_operational_support(self):
        res = self.st.prepare(self.bid)
        self.assertEqual((res['prepared'], res['playback_supported'], res['missing_capabilities']), (True, False, ['adaptive_timing']))
        self.assertEqual(self.st.readiness(self.bid)[0], 'prepared')
        self.assertEqual((self.st.selection.active, self.st.selection.seq), (None, 0))   # inspecting or preparing never makes it active
        self.assertEqual(self.st.verify(), [])
        row = [b for b in view.library_view(self.st.snapshot())['builds'] if b['build_id'] == self.bid][0]
        self.assertEqual((row['missing_capabilities'], row['playback_supported'], row['playback_ready']), (['adaptive_timing'], False, False))
        with self.assertRaises(StoreError) as c:
            self.st.playback_plan(self.bid)
        self.assertEqual(c.exception.code, E.PLAYBACK_UNSUPPORTED)                      # never free-running playback instead

    def test_the_legacy_opaque_unsupported_capability_keeps_its_report_only_activation(self):
        self.st.commit_library(edit=lambda lib, new: lib.with_setlist(Setlist('beta-only', 'B', ('beta',))), expected_generation=self.r.gen)
        pb = self.st.published_build(self.r.publish(setlist='beta-only'))
        opaque = self.st.restore_build('beta-only', [(e.song_id, e.revision.revision_id) for e in pb.build.entries],
                              {a: {k: getattr(g, k) for k in S._GAIN_KEYS} for a, g in pb.gains.items()}, dataclasses.asdict(pb.policy),
                              required=('adaptive_timing',), reserved=None)
        res = self.st.activate(opaque, idle=True)
        self.assertEqual((res['playback_supported'], res['missing_capabilities'], res['audio_started']), (False, ['adaptive_timing'], False))

    def test_supported_timing_independent_selection_and_rollback_work_normally(self):
        a, b = self.r.publish(), self.r.publish()
        self.st.activate(a, idle=True)
        self.st.activate(b, idle=True)
        res = self.st.rollback(idle=True)
        self.assertEqual((res['active'], res['previous'], res['playback_supported']), (a, b, True))

    def test_a_restart_with_a_historically_selected_unsupported_build_prepares_and_plays_nothing(self):
        with timing_supported():
            self.st.activate(self.bid, idle=True)
        st = self.r.reopen()
        self.assertEqual(st.selection.active, self.bid)
        self.assertEqual(st.readiness(self.bid)[0], 'unverified')
        with self.assertRaises(StoreError) as c:
            st.playback_plan()
        self.assertIn(c.exception.code, (E.PLAYBACK_UNSUPPORTED, E.PLAYBACK_NOT_READY))

    def test_a_pin_that_no_longer_verifies_refuses_activation_and_preserves_the_selection(self):
        plain = self.r.publish()
        self.st.activate(plain, idle=True)
        sel = (self.st.selection.active, self.st.selection.previous, self.st.selection.seq)
        os.unlink(os.path.join(self.r.root, 'objects', self.rec.profile_digest))
        with self.assertRaises(StoreError) as c:
            self.st.activate(self.bid, idle=True)
        self.assertEqual(c.exception.code, E.ACTIVATION_REFUSED)
        self.assertEqual((self.st.selection.active, self.st.selection.previous, self.st.selection.seq), sel)
        self.assertEqual(self.st.readiness(self.bid)[0], 'damaged')

    def test_rollback_to_a_build_whose_pin_no_longer_verifies_is_refused_and_preserves_the_selection(self):
        with timing_supported():
            self.st.activate(self.bid, idle=True)
        plain = self.r.publish()
        self.st.activate(plain, idle=True)
        sel = (self.st.selection.active, self.st.selection.previous, self.st.selection.seq)
        p = os.path.join(self.r.root, 'objects', self.rec.revision_digest)
        os.chmod(p, 0o644)
        with open(p, 'ab') as f:
            f.write(b' ')
        with self.assertRaises(StoreError) as c:
            self.st.rollback(idle=True)
        self.assertEqual(c.exception.code, E.ACTIVATION_REFUSED)
        self.assertEqual((self.st.selection.active, self.st.selection.previous, self.st.selection.seq), sel)

    def test_prepare_refuses_a_broken_pin_and_marks_only_that_build_damaged(self):
        plain = self.r.publish()
        os.unlink(os.path.join(self.r.root, 'objects', self.rec.profile_digest))
        with self.assertRaises(StoreError):
            self.st.prepare(self.bid)
        self.assertEqual(self.st.readiness(self.bid)[0], 'damaged')
        self.assertNotEqual(self.st.readiness(plain)[0], 'damaged')

    def test_verify_and_a_restart_report_a_broken_pin_and_collection_is_blocked(self):
        os.unlink(os.path.join(self.r.root, 'objects', self.rec.profile_digest))
        problems = self.st.verify()
        self.assertTrue(any(p.code == E.OBJECT_MISSING or p.code == E.TIMING_DOCUMENT_INVALID for p in problems))
        st = self.r.reopen()
        self.assertEqual(st.readiness(self.bid)[0], 'damaged')
        self.assertIsNotNone(st._objects_not_understood())

    def test_a_later_timing_independent_publication_does_not_inherit_the_derived_requirement(self):
        plain = self.r.publish()
        self.assertEqual(self.st.published_build(plain).required, ('legacy_cue',))
        self.assertTrue(view.library_view(self.st.snapshot())['builds'][1]['playback_supported'])

    def test_a_stated_opaque_adaptive_timing_requirement_without_pins_keeps_its_old_meaning(self):
        """An existing reserved-capability style fixture: a restored build STATING adaptive_timing is not a pin and is never interpreted as one."""
        bid = self.r.publish()
        pb = self.st.published_build(bid)
        stated = self.st.restore_build('both', [(e.song_id, e.revision.revision_id) for e in pb.build.entries],
                                       {a: {k: getattr(g, k) for k in S._GAIN_KEYS} for a, g in pb.gains.items()},
                                       {'enabled': pb.policy.enabled, 'revision': pb.policy.revision, 'target_lufs': pb.policy.target_lufs,
                                        'true_peak_ceiling_dbtp': pb.policy.true_peak_ceiling_dbtp},
                                       required=('adaptive_timing',), reserved={'timing_note': {'x': 1}})
        got = self.st.published_build(stated)
        self.assertEqual((got.pins, 'adaptive_timing' in got.required, json.loads(self.r.build_bytes(stated))['format']), ((), True, 1))
        self.assertEqual(self.st.snapshot().playback[stated], (False, ('CAPABILITY_UNSUPPORTED',)))
        later = self.r.publish()                                       # a stated requirement IS inherited, as before
        self.assertIn('adaptive_timing', self.st.published_build(later).required)
        self.assertEqual(self.st.published_build(later).pins, ())


class CompatibilityTests(Base):
    def test_the_frozen_v43_reader_still_refuses_a_store_with_a_pinned_build_and_changes_no_byte(self):
        rec = self.r.approved('alpha', 0)
        self.r.publish(self.r.pin(rec))
        self.st.close()
        out = {}
        for op in ('probe_store', 'mutate_store'):
            dst = os.path.join(self.r.tmp, 'frozen-' + op)
            shutil.copytree(self.r.root, dst)
            before = V.tree_hashes(dst)
            out[op] = V.frozen({'op': op, 'root': dst})
            self.assertEqual(V.tree_hashes(dst), before, op)
        self.assertEqual((out['probe_store']['state'], out['probe_store']['problems']), ('unavailable', ['CATALOG_UNSUPPORTED']))
        self.assertEqual((out['mutate_store']['mutated'], out['mutate_store']['code']), (False, 'STORE_UNAVAILABLE'))
        self.r.reopen()


if __name__ == '__main__':
    unittest.main()
