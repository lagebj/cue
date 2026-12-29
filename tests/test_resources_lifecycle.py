"""Creative sound-resource lifecycle, artifact-bound evidence (F11, D-CR-9) and fail-closed authoritative storage admission (F12, D-CR-10).

Real temporary directories, the real storage-domain authority (ledger, sampler, identity-bound state) and simulated filesystem readings. Synthetic fixtures
only: no third-party payload exists in the repository, nothing is fetched, played or rendered, and nothing here is evidence about a real SSD."""
import os
import threading
import unittest

from cue.resources import manager as M
from cue.storage import domains as D
from cue.storage import policy as P
from cue.storage.policy import GiB
from tests.resourcerig import Rig
from tests.test_resources_manager import MGMT, catalogue, package

ENGINE = ('fx-engine', '1.0')
ENGINE2 = ('fx-engine', '2.0')
A1, C1 = 'a1' * 32, 'c1' * 32
A2, C2 = 'a2' * 32, 'c2' * 32
C3 = 'c3' * 32


class Base(unittest.TestCase):
    adapters = (ENGINE, ENGINE2)

    def setUp(self):
        self.rig = Rig()
        self.addCleanup(self.rig.cleanup)
        self.cat = catalogue(package('fx.one'), package('fx.two', ('c',), route='operator_assisted_checkout'))
        self.mgr = M.Manager(self.cat, self.rig.domains, supported_adapters=self.adapters)

    def install(self, pid='fx.one', version='1', archive=A1, content=C1, nbytes=GiB):
        return self.mgr.record_installed(pid, version=version, installed_bytes=nbytes, archive_sha256=archive, content_sha256=content, ctx=MGMT)

    def qualify(self, pid='fx.one', adapter=ENGINE):
        self.mgr.record_licence(pid, 'permitted', 'reviewed the exact edition', MGMT, attribution='credit')
        for s in self.cat.sources_of(pid):
            self.mgr.record_technical(s['source_id'], 'pass', adapter, MGMT)
            self.mgr.record_audition(s['source_id'], 'approved', MGMT)

    def available(self, sid='fx.one.a'):
        d = self.mgr.detail(sid, MGMT)
        return d['effective_available'], d['unavailable_reasons']


class CeilingTests(unittest.TestCase):
    def test_the_ceiling_is_exactly_fifty_gibibytes_and_distinct_from_the_reserve(self):
        self.assertEqual(P.SOUND_RESOURCE_CEILING_BYTES, 53_687_091_200)
        self.assertEqual(P.Policy.build(10 * GiB).categories['instruments'].ceiling, 53_687_091_200)
        self.assertEqual(P.Policy.build(10 * GiB).reserve_bytes, 10 * GiB)


class EffectiveAvailabilityTests(Base):
    def test_nothing_is_available_until_every_gate_holds_and_each_reason_is_specific(self):
        ok, why = self.available()
        self.assertFalse(ok)
        self.assertEqual(why[:2], [M.NOT_INSTALLED, M.LICENCE_NOT_PERMITTED])
        self.install()
        self.assertNotIn(M.NOT_INSTALLED, self.available()[1])                       # installed is not available
        self.assertFalse(self.available()[0])

    def test_all_gates_make_it_available_and_there_is_no_force_flag(self):
        self.install()
        self.qualify()
        self.assertEqual(self.available(), (True, []))
        with self.assertRaises(TypeError):
            M.effective(self.cat, self.mgr._state(), 'fx.one.a', force=True)
        self.assertFalse(hasattr(M.SourceState(), 'effective_available'))

    def test_no_available_resource_while_no_engine_is_selected(self):
        m = M.Manager(self.cat, self.rig.domains)                                     # the real situation: no renderer is qualified
        self.install()
        self.assertIn(M.NO_SUPPORTED_ENGINE, m.detail('fx.one.a', MGMT)['unavailable_reasons'])
        self.assertEqual(m.overview(MGMT)['available_sources'], 0)
        with self.assertRaises(M.ResourceError):
            m.record_technical('fx.one.a', 'pass', ENGINE, MGMT)                     # no qualification can be recorded for an unsupported renderer


class ArtifactBoundEvidenceTests(Base):
    """F11 / D-CR-9."""

    def test_the_review_reproduction_a_replaced_version_does_not_inherit_qualification(self):
        self.install(version='1')
        self.qualify()
        self.assertTrue(self.available()[0])
        self.install(version='2', archive=A2, content=C2)                              # version 2: a different artifact
        ok, why = self.available()
        self.assertFalse(ok)
        self.assertIn(M.LICENCE_NOT_PERMITTED, why)
        self.assertIn(M.NOT_QUALIFIED, why)
        st = self.mgr._state()
        self.assertIsNone(st.package('fx.one').licence)                                # cleared, not merely ignored
        self.assertEqual((st.source('fx.one.a').technical, st.source('fx.one.a').audition), (None, None))

    def test_the_same_version_label_with_changed_content_is_a_different_artifact(self):
        self.install(version='1')
        self.qualify()
        self.install(version='1', archive=A1, content=C3)
        self.assertFalse(self.available()[0])
        self.assertIsNone(self.mgr._state().package('fx.one').licence)

    def test_a_changed_archive_digest_with_identical_content_is_also_a_different_artifact(self):
        self.install()
        self.qualify()
        self.install(archive=A2)
        self.assertFalse(self.available()[0])

    def test_an_exact_repair_keeps_the_still_valid_evidence_and_preferences(self):
        self.install()
        self.qualify()
        self.mgr.set_source_enabled('fx.one.b', False, MGMT)
        before = self.mgr._state()
        self.install(nbytes=GiB + 5)                                                  # the identical artifact (both digests), reinstalled
        after = self.mgr._state()
        self.assertEqual(after.package('fx.one').licence, before.package('fx.one').licence)
        self.assertEqual(after.source('fx.one.a'), before.source('fx.one.a'))
        self.assertTrue(self.available('fx.one.a')[0])
        self.assertEqual(self.available('fx.one.b')[1], [M.DISABLED_BY_OPERATOR])

    def test_a_renderer_change_invalidates_renderer_dependent_qualification(self):
        self.install()
        self.qualify(adapter=ENGINE)
        m = M.Manager(self.cat, self.rig.domains, supported_adapters=(ENGINE2,))        # the appliance now has only renderer version 2
        d = m.detail('fx.one.a', MGMT)
        self.assertFalse(d['effective_available'])
        self.assertIn(M.QUALIFICATION_FOR_OTHER_ARTIFACT_OR_RENDERER, d['unavailable_reasons'])
        self.assertEqual(d['state']['qualification'], 'pending')
        m.record_technical('fx.one.a', 'pass', ENGINE2, MGMT)                          # qualified again for the new renderer: the audition restarts
        self.assertEqual(m.detail('fx.one.a', MGMT)['state']['qualification'], 'audition_pending')

    def test_uninstall_then_a_different_artifact_does_not_restore_history(self):
        self.install()
        self.qualify()
        rev = self.mgr._state().revision
        self.mgr.uninstall('fx.one', MGMT, confirmed=True, expected_revision=rev, remover=lambda p: None)
        self.install(version='2', archive=A2, content=C2)
        self.assertFalse(self.available()[0])
        self.assertIsNone(self.mgr._state().package('fx.one').licence)

    def test_uninstall_then_the_identical_artifact_still_needs_fresh_evidence(self):
        self.install()
        self.qualify()
        self.mgr.uninstall('fx.one', MGMT, confirmed=True, expected_revision=self.mgr._state().revision, remover=lambda p: None)
        self.install()
        self.assertFalse(self.available()[0])                                          # uninstall cleared the evidence; equivalence is never assumed

    def test_licence_and_qualification_cannot_be_recorded_for_what_is_not_installed(self):
        for call in (lambda: self.mgr.record_licence('fx.one', 'permitted', 'text', MGMT),
                     lambda: self.mgr.record_technical('fx.one.a', 'pass', ENGINE, MGMT),
                     lambda: self.mgr.record_audition('fx.one.a', 'approved', MGMT)):
            with self.assertRaises(M.ResourceError) as e:
                call()
            self.assertEqual(e.exception.code, M.EVIDENCE_INVALID)
        self.install()
        with self.assertRaises(M.ResourceError):
            self.mgr.record_audition('fx.one.a', 'approved', MGMT)                     # an audition follows an applicable technical pass
        with self.assertRaises(M.ResourceError):
            self.mgr.record_licence('fx.one', 'permitted', '   ', MGMT)                # no evidence text: nothing is fabricated

    def test_catalogue_level_claims_never_make_an_artifact_verified(self):
        self.install()
        d = self.mgr.detail('fx.one.a', MGMT)
        self.assertEqual(d['licence_review']['claimed'], 'CC0-1.0')
        self.assertFalse(d['licence_review']['verified_for_exact_artifact'])
        self.qualify()
        self.assertTrue(self.mgr.detail('fx.one.a', MGMT)['licence_review']['verified_for_exact_artifact'])

    def test_a_restricted_licence_verdict_is_never_available(self):
        self.install()
        self.mgr.record_licence('fx.one', 'restricted', 'single user only', MGMT)
        for s in self.cat.sources_of('fx.one'):
            self.mgr.record_technical(s['source_id'], 'pass', ENGINE, MGMT)
            self.mgr.record_audition(s['source_id'], 'approved', MGMT)
        self.assertIn(M.LICENCE_NOT_PERMITTED, self.available()[1])


class PersistenceTests(Base):
    def test_enablement_survives_replacement_restart_and_reload(self):
        self.install()
        self.qualify()
        self.mgr.set_source_enabled('fx.one.a', False, MGMT)
        self.mgr.set_package_enabled('fx.one', False, MGMT)
        self.install(version='2', archive=A2, content=C2)
        again = M.Manager(self.cat, self.rig.domains, supported_adapters=self.adapters)   # a restart: nothing but the persisted document
        st = again._state()
        self.assertEqual((st.source('fx.one.a').enabled, st.package('fx.one').enabled), (False, False))
        self.mgr.set_package_enabled('fx.one', True, MGMT)
        self.assertEqual(self.mgr._state().source('fx.one.a').enabled, False)           # the group switch never overwrote the child

    def test_disabling_is_reversible_and_changes_nothing_else(self):
        self.install()
        self.qualify()
        before = self.mgr._state()
        self.mgr.set_source_enabled('fx.one.a', False, MGMT)
        self.assertEqual(self.available(), (False, [M.DISABLED_BY_OPERATOR]))
        after = self.mgr._state()
        self.assertEqual((after.package('fx.one'), after.source('fx.one.a').technical), (before.package('fx.one'), before.source('fx.one.a').technical))
        self.mgr.set_source_enabled('fx.one.a', True, MGMT)
        self.assertTrue(self.available()[0])

    def test_a_malformed_incomplete_or_inconsistent_document_fails_closed_and_is_never_reset(self):
        self.install()
        self.qualify()
        path = self.mgr.store.path()
        import json
        good = json.load(open(path))
        cases = []
        d = json.loads(json.dumps(good)); d['packages']['fx.one']['installed'].pop('content_sha256'); cases.append(d)
        d = json.loads(json.dumps(good)); d['packages']['fx.one']['licence']['archive_sha256'] = 'zz'; cases.append(d)
        d = json.loads(json.dumps(good)); d['sources']['fx.one.a']['technical']['result'] = 'maybe'; cases.append(d)
        d = json.loads(json.dumps(good)); d['sources']['fx.one.a']['technical'] = None; cases.append(d)        # an audition without a technical pass
        d = json.loads(json.dumps(good)); d['packages']['ghost.pkg'] = d['packages']['fx.one']; cases.append(d)
        d = json.loads(json.dumps(good)); d['schema'] = 1; cases.append(d)
        d = json.loads(json.dumps(good)); d['packages']['fx.one']['integrity'] = 'verified'; d['packages']['fx.one']['installed'] = None; cases.append(d)
        for bad in cases:
            with open(path, 'w') as f:
                json.dump(bad, f)
            with self.assertRaises(M.ResourceError) as e:
                self.mgr._state()
            self.assertEqual(e.exception.code, M.STATE_UNREADABLE)
        with open(path, 'w') as f:
            f.write('{broken')
        o = self.mgr.overview(MGMT)                                                    # browsing reports UNKNOWN, never an empty installation
        self.assertEqual((o['state_known'], o['available_sources'], o['unavailable_reasons']), (False, 0, {M.RESOURCE_STATE_UNREADABLE: 3}))
        with self.assertRaises(M.ResourceError) as e:
            self.mgr.set_source_enabled('fx.one.a', False, MGMT)                       # but nothing is ever changed over a document that cannot be read
        self.assertEqual(e.exception.code, M.STATE_UNREADABLE)
        self.assertEqual(open(path).read(), '{broken')

    def test_evidence_bound_to_a_digest_the_artifact_does_not_have_is_inapplicable_even_if_persisted(self):
        self.install()
        self.qualify()
        import json
        path = self.mgr.store.path()
        doc = json.load(open(path))
        doc['packages']['fx.one']['licence']['content_sha256'] = C3                     # tampered: bound to some other content
        json.dump(doc, open(path, 'w'))
        ok, why = self.available()
        self.assertFalse(ok)
        self.assertIn(M.LICENCE_EVIDENCE_FOR_OTHER_ARTIFACT, why)

    def test_changes_need_management_mode_an_idle_appliance_and_a_current_revision(self):
        for ctx, code in ((M.Context('PERFORMANCE', idle=True), M.NOT_MANAGEMENT), (M.Context('CREATIVE', idle=True), M.NOT_MANAGEMENT),
                          (M.Context('MANAGEMENT', idle=False), M.NOT_IDLE), (M.Context('MANAGEMENT', idle=True, playing=True), M.NOT_IDLE)):
            with self.assertRaises(M.ResourceError) as e:
                self.mgr.set_source_enabled('fx.one.a', False, ctx)
            self.assertEqual(e.exception.code, code)
        self.assertEqual(self.mgr._state().revision, 0)
        self.mgr.set_source_enabled('fx.one.a', False, MGMT, expected_revision=0)
        with self.assertRaises(M.ResourceError) as e:
            self.mgr.set_source_enabled('fx.one.b', False, MGMT, expected_revision=0)
        self.assertEqual(e.exception.code, M.STALE_REVISION)

    def test_concurrent_changes_are_serialised_and_none_is_lost(self):
        errs = []

        def toggle(sid):
            try:
                for _ in range(5):
                    self.mgr.set_source_enabled(sid, False, MGMT)
            except Exception as e:
                errs.append(e)
        ts = [threading.Thread(target=toggle, args=(s,)) for s in ('fx.one.a', 'fx.one.b')]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(errs, [])
        st = self.mgr._state()
        self.assertEqual((st.source('fx.one.a').enabled, st.source('fx.one.b').enabled, st.revision), (False, False, 10))


class FailClosedStorageTests(Base):
    """F12 / D-CR-10."""

    def measured(self, **kw):
        return {'fx.one': {'archive': 1 * GiB, 'expanded': 4 * GiB}, **kw}

    def test_the_review_reproduction_unavailable_creative_storage_never_fits(self):
        self.rig.unmount()
        p = self.mgr.plan_provisioning(['fx.one'], MGMT, measured=self.measured())
        self.assertFalse(p['fits'])
        self.assertFalse(p['fit_asserted'])
        self.assertIn(M.CREATIVE_STORAGE_UNAVAILABLE, p['conflicts'])

    def test_a_missing_creative_mount_never_writes_to_the_system_directory(self):
        self.rig.unmount()                                                              # the path still exists, as a plain directory on the system filesystem
        before = self.rig.creative_entries()
        for call in (lambda: self.mgr.set_source_enabled('fx.one.a', False, MGMT),
                     lambda: self.mgr.set_package_enabled('fx.one', False, MGMT),
                     lambda: self.install(),
                     lambda: self.mgr.record_licence('fx.one', 'permitted', 'text', MGMT)):
            with self.assertRaises(M.ResourceError) as e:
                call()
            self.assertEqual(e.exception.code, M.STORAGE_UNAVAILABLE)
        self.assertEqual((self.rig.creative_entries(), before), ([], []))               # not even a directory was created
        self.assertEqual(os.listdir(self.rig.perf), [])
        self.assertEqual(self.mgr.overview(MGMT)['creative_storage'], 'unavailable')
        self.assertEqual(self.mgr.detail('fx.one.a', MGMT)['unavailable_reasons'][0], M.CREATIVE_STORAGE_UNAVAILABLE)

    def test_a_substituted_filesystem_at_the_creative_path_is_refused_before_a_write(self):
        self.install()
        self.rig.substitute()                                                           # another disk appears before the collector notices
        with self.assertRaises(M.ResourceError) as e:
            self.mgr.set_source_enabled('fx.one.a', False, MGMT)
        self.assertEqual(e.exception.code, M.STORAGE_UNAVAILABLE)

    def test_a_deliberately_shared_creative_path_is_refused_so_resources_never_reach_the_system_ssd(self):
        shared = Rig(shared=True)
        self.addCleanup(shared.cleanup)
        shared.devs[shared.cre] = 1
        shared.mounts.add(shared.cre)
        shared.refresh()
        m = M.Manager(self.cat, shared.domains, supported_adapters=self.adapters)
        with self.assertRaises(M.ResourceError):
            m.set_source_enabled('fx.one.a', False, MGMT)
        self.assertEqual(shared.creative_entries(), [])

    def test_unknown_or_invalid_sizes_and_unknown_free_space_never_fit(self):
        self.assertEqual(self.mgr.plan_provisioning(['fx.one'], MGMT, measured={})['conflicts'], ['SIZE_UNKNOWN'])
        for bad in ({'archive': -1, 'expanded': 1}, {'archive': 1, 'expanded': True}, {'archive': 0, 'expanded': 5}, {'archive': 2, 'expanded': 1, 'shared': 3},
                    {'archive': 1.5, 'expanded': 2}):
            p = self.mgr.plan_provisioning(['fx.one'], MGMT, measured={'fx.one': bad})
            self.assertEqual((p['fits'], p['conflicts']), (False, ['SIZE_INVALID']), bad)
        self.rig.disks[2].fail = True
        self.rig.refresh()                                                              # the reading failed: free space is unknown
        p = self.mgr.plan_provisioning(['fx.one'], MGMT, measured=self.measured())
        self.assertFalse(p['fits'])

    def test_installed_bytes_plus_pending_plus_staging_beyond_the_ceiling_is_refused_despite_free_space(self):
        self.rig.set_used(48 * GiB)                                                     # installed (the ledger's own scan)
        hold = self.mgr.reserve_provisioning(self.mgr.plan_provisioning(['fx.one'], MGMT, measured={'fx.one': {'archive': GiB, 'expanded': GiB}}), MGMT)
        p = self.mgr.plan_provisioning(['fx.one'], MGMT, measured={'fx.one': {'archive': GiB, 'expanded': 2 * GiB}})
        self.assertFalse(p['fits'])
        self.assertIn(P.CATEGORY_CEILING_EXCEEDED, p['conflicts'])                       # 48 installed + 2 pending (1 + 1 staged) + 3 more > 50
        self.assertGreater(self.rig.disks[2].free, 100 * GiB)                            # the filesystem itself had plenty of room
        hold.release()
        self.assertTrue(self.mgr.plan_provisioning(['fx.one'], MGMT, measured={'fx.one': {'archive': GiB, 'expanded': GiB}})['fits'])

    def test_the_exact_ceiling_fits_and_one_byte_over_does_not(self):
        ceiling = P.SOUND_RESOURCE_CEILING_BYTES
        self.rig.set_used(ceiling - 3 * GiB)
        exact = {'fx.one': {'archive': 1, 'expanded': 3 * GiB - 1}}                       # final + staged archive = exactly the headroom
        self.assertTrue(self.mgr.plan_provisioning(['fx.one'], MGMT, measured=exact)['fits'])
        over = {'fx.one': {'archive': 2, 'expanded': 3 * GiB - 1}}
        p = self.mgr.plan_provisioning(['fx.one'], MGMT, measured=over)
        self.assertEqual((p['fits'], p['conflicts']), (False, [P.CATEGORY_CEILING_EXCEEDED]))

    def test_the_category_ceiling_can_hold_while_the_filesystem_reserve_is_violated(self):
        rig = Rig(creative_total=30 * GiB)
        self.addCleanup(rig.cleanup)
        m = M.Manager(self.cat, rig.domains, supported_adapters=self.adapters)
        rig.disks[2].set_used(500)                                                       # half used: 15 GiB free, 10 GiB reserve
        rig.refresh()
        p = m.plan_provisioning(['fx.one'], MGMT, measured={'fx.one': {'archive': GiB, 'expanded': 6 * GiB}})
        self.assertEqual((p['fits'], p['conflicts']), (False, [P.RESERVE_WOULD_BE_BREACHED]))
        self.assertTrue(m.plan_provisioning(['fx.one'], MGMT, measured={'fx.one': {'archive': GiB, 'expanded': 3 * GiB}})['fits'])

    def test_installed_and_replacement_versions_coexist_in_the_accounting(self):
        self.rig.set_used(45 * GiB)                                                      # version 1 (and everything else) is installed
        replacement = {'fx.one': {'archive': 2 * GiB, 'expanded': 4 * GiB}}              # version 2 is staged beside it: 45 + 4 + 2 > 50
        p = self.mgr.plan_provisioning(['fx.one'], MGMT, measured=replacement)
        self.assertEqual((p['fits'], p['conflicts']), (False, [P.CATEGORY_CEILING_EXCEEDED]))
        shared = {'fx.one': {'archive': 2 * GiB, 'expanded': 4 * GiB, 'shared': 3 * GiB}}   # but 3 GiB are claimed to be physically shared with what is installed
        self.assertFalse(self.mgr.plan_provisioning(['fx.one'], MGMT, measured=shared)['fits'])    # an unverified claim is never trusted
        self.assertTrue(self.mgr.plan_provisioning(['fx.one'], MGMT, measured=shared, sharing_verifier=lambda p, n: True)['fits'])   # counted once: 45 + 1 + 2 <= 50

    def test_concurrent_admission_never_over_commits_and_a_failure_releases_its_reservation(self):
        self.rig.set_used(42 * GiB)
        plans = [self.mgr.plan_provisioning(['fx.one'], MGMT, measured={'fx.one': {'archive': GiB, 'expanded': 3 * GiB}}) for _ in range(4)]   # 4 GiB peak each
        self.assertTrue(all(p['fits'] for p in plans))
        results, holds = [], []

        def go(plan):
            try:
                holds.append(self.mgr.reserve_provisioning(plan, MGMT))
                results.append('ok')
            except M.ResourceError as e:
                results.append(e.code)
        ts = [threading.Thread(target=go, args=(p,)) for p in plans]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(sorted(results), [M.STORAGE_ADMISSION_REFUSED, M.STORAGE_ADMISSION_REFUSED, 'ok', 'ok'])   # 42 + 4 + 4 = 50 fits; a third is 54 > 50
        self.assertEqual(self.rig.ledger().pending()[1]['instruments'], 8 * GiB)
        for h in holds:
            h.release()                                                                  # the executor failed: nothing was written
        self.assertEqual(self.rig.ledger().pending()[0], 0)

    def test_the_domain_changing_between_planning_and_execution_stales_the_plan(self):
        plan = self.mgr.plan_provisioning(['fx.one'], MGMT, measured=self.measured())
        self.assertTrue(plan['fits'])
        self.rig.unmount()
        self.rig.devs[self.rig.cre] = 2
        self.rig.mounts.add(self.rig.cre)
        self.rig.refresh()                                                               # remounted: a new mount generation
        with self.assertRaises(M.ResourceError) as e:
            self.mgr.reserve_provisioning(plan, MGMT)
        self.assertEqual(e.exception.code, M.PLAN_STALE)
        self.rig.substitute()
        with self.assertRaises(M.ResourceError):
            self.mgr.reserve_provisioning(self.mgr.plan_provisioning(['fx.one'], MGMT, measured=self.measured()), MGMT)

    def test_a_plan_is_read_only_and_a_plan_that_does_not_fit_cannot_be_reserved(self):
        self.rig.set_used(P.SOUND_RESOURCE_CEILING_BYTES)
        pend = self.rig.ledger().pending()[0]
        p = self.mgr.plan_provisioning(['fx.one'], MGMT, measured=self.measured())
        self.assertEqual((p['fits'], p['writes_anything'], p['evicts_anything'], p['ceiling_changed']), (False, False, False, False))
        self.assertEqual((self.rig.ledger().pending()[0], pend), (0, 0))                 # planning reserved nothing
        self.assertEqual(self.rig.creative_entries(), [])                                # and wrote nothing
        with self.assertRaises(M.ResourceError) as e:
            self.mgr.reserve_provisioning(p, MGMT)
        self.assertEqual(e.exception.code, M.PLAN_STALE)
        forged = {**p, 'fits': True}
        with self.assertRaises(M.ResourceError) as e:
            self.mgr.reserve_provisioning(forged, MGMT)                                   # a plan that never fitted was never registered
        self.assertEqual(e.exception.code, M.PLAN_STALE)

    def test_execution_requires_management_and_idle_and_lowering_the_ceiling_evicts_nothing(self):
        plan = self.mgr.plan_provisioning(['fx.one'], MGMT, measured=self.measured())
        with self.assertRaises(M.ResourceError) as e:
            self.mgr.reserve_provisioning(plan, M.Context('PERFORMANCE', idle=True))
        self.assertEqual(e.exception.code, M.NOT_MANAGEMENT)
        with self.assertRaises(M.ResourceError) as e:
            self.mgr.reserve_provisioning(plan, M.Context('MANAGEMENT', idle=False))
        self.assertEqual(e.exception.code, M.NOT_IDLE)
        self.install()
        self.rig.set_used(5 * GiB)
        r = self.mgr.reduce_ceiling(GiB)
        self.assertEqual((r['needs_operator_resolution'], r['over_by_bytes'], r['evicts_anything']), (True, 4 * GiB, False))
        self.assertTrue(self.mgr.store.path() and os.path.exists(self.mgr.store.path()))

    def test_the_overview_comes_from_the_authoritative_accounting(self):
        self.rig.set_used(7 * GiB)
        self.install(nbytes=2 * GiB)
        o = self.mgr.overview(MGMT)
        self.assertEqual((o['footprint_bytes'], o['ceiling_bytes'], o['creative_reserve_bytes'], o['recorded_installed_bytes']), (7 * GiB, 53_687_091_200, 10 * GiB, 2 * GiB))
        self.assertGreater(o['creative_free_bytes'], 0)


class ProvisioningAndUninstallTests(Base):
    def test_operator_assisted_packages_are_never_presented_as_unattended(self):
        p = self.mgr.plan_provisioning(['fx.one', 'fx.two'], MGMT, measured={'fx.one': {'archive': 1, 'expanded': 2}, 'fx.two': {'archive': 1, 'expanded': 2}})
        self.assertEqual(p['operator_assisted'], ['fx.two'])

    def test_uninstall_previews_impact_needs_confirmation_and_keeps_preferences(self):
        self.install()
        self.qualify()
        self.mgr.set_source_enabled('fx.one.a', False, MGMT)
        pv = self.mgr.uninstall_preview('fx.one', MGMT, dependents=('draft-2', 'draft-1'))
        self.assertEqual((pv['reclaims_bytes'], pv['editable_dependents'], pv['approved_audio_affected'], pv['published_builds_affected']), (GiB, ['draft-1', 'draft-2'], False, False))
        removed = []
        with self.assertRaises(M.ResourceError) as e:
            self.mgr.uninstall('fx.one', MGMT, confirmed=False, expected_revision=pv['revision'], remover=removed.append)
        self.assertEqual((e.exception.code, removed), (M.CONFIRMATION_REQUIRED, []))
        self.mgr.uninstall('fx.one', MGMT, confirmed=True, expected_revision=pv['revision'], remover=removed.append)
        self.assertEqual(removed, ['fx.one'])
        st = self.mgr._state()
        self.assertEqual((st.package('fx.one').installed, st.source('fx.one.a').enabled), (None, False))

    def test_a_failed_removal_leaves_the_state_unchanged(self):
        self.install()
        rev = self.mgr._state().revision

        def boom(_):
            raise OSError('disk')
        with self.assertRaises(OSError):
            self.mgr.uninstall('fx.one', MGMT, confirmed=True, expected_revision=rev, remover=boom)
        self.assertEqual(self.mgr._state().revision, rev)

    def test_lists_meaning_first_hide_unavailable_by_default_and_search_original_names(self):
        self.install()
        self.qualify()
        self.assertEqual([r['label'] for r in self.mgr.list_sources(MGMT)], ['Soft a drone', 'Soft b drone'])
        self.assertEqual(len(self.mgr.list_sources(MGMT, available_only=False)), 3)
        un = [r for r in self.mgr.list_sources(MGMT, available_only=False) if not r['available']]
        self.assertEqual((un[0]['source_id'], un[0]['reasons'][0]), ('fx.two.c', M.NOT_INSTALLED))
        self.assertEqual([r['source_id'] for r in self.mgr.list_sources(MGMT, text='C', available_only=False, family='organic_drone')][:1], ['fx.one.a'])


class DomainAuthorityTests(unittest.TestCase):
    """The storage-domain additions this remediation relies on: a read-only probe that decides exactly as `admit` does, and a verified creative root."""

    def setUp(self):
        self.rig = Rig()
        self.addCleanup(self.rig.cleanup)
        self.d = self.rig.domains

    def test_probe_decides_exactly_as_admit_and_reserves_nothing(self):
        from cue.storage.ledger import Request
        self.rig.set_used(49 * GiB)
        for final, peak in ((GiB, GiB), (GiB, 2 * GiB), (2 * GiB, 2 * GiB)):
            r = Request('instruments', final, peak)
            p = self.d.probe(D.CREATIVE, [r])
            self.assertEqual(self.rig.ledger().pending()[0], 0)
            a = self.d.admit(D.CREATIVE, r)
            self.assertEqual((p.ok, p.reasons), (a.ok, a.reasons))
            if a.ok:
                a.reservation.release()

    def test_probe_refuses_a_category_the_domain_does_not_hold_and_an_unavailable_domain(self):
        from cue.storage.ledger import Request
        self.assertEqual(self.d.probe(D.CREATIVE, [Request('usb_cache', 1, 1)]).reasons, (D.CATEGORY_NOT_IN_DOMAIN,))
        self.rig.unmount()
        self.assertEqual(self.d.probe(D.CREATIVE, [Request('instruments', 1, 1)]).reasons, (D.STORAGE_DOMAIN_UNAVAILABLE,))

    def test_creative_root_is_given_only_for_a_verified_independent_filesystem(self):
        self.assertEqual(self.d.creative_root(), (self.rig.cre, None))
        self.rig.substitute()
        self.assertEqual(self.d.creative_root()[0], None)
        self.rig.unmount()
        self.assertEqual(self.d.creative_root()[0], None)


if __name__ == '__main__':
    unittest.main()
