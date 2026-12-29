"""PR 39 fourth remediation F14 (a provisioning reservation is bound to the plan Cue issued) and F15 (the catalogue is browsable without creative storage).

Real temporary directories, the real storage-domain authority and its ledger, simulated filesystem readings. No acquisition, extraction or installation
executor exists (CR1); synthetic catalogue; nothing here is evidence about a real SSD."""
import copy
import os
import threading
import unittest

from cue.resources import manager as M
from cue.storage import domains as D
from cue.storage import policy as P
from cue.storage.policy import GiB
from tests.resourcerig import Rig
from tests.test_resources_lifecycle import A1, C1, ENGINE, Base
from tests.test_resources_manager import MGMT


def tree(root):
    out = {}
    for base, dirs, files in os.walk(root):
        for n in files:
            p = os.path.join(base, n)
            with open(p, 'rb') as f:
                out[os.path.relpath(p, root)] = f.read()
        for d in dirs:
            out[os.path.relpath(os.path.join(base, d), root) + '/'] = None
    return out


class F14(Base):
    def plan(self, **kw):
        measured = {'fx.one': {'archive': GiB, 'expanded': 2 * GiB, **kw}}
        return self.mgr.plan_provisioning(['fx.one'], MGMT, measured=measured)

    def pending(self):
        return self.rig.ledger().pending()[0]

    def refused(self, plan, code):
        with self.assertRaises(M.ResourceError) as e:
            self.mgr.reserve_provisioning(plan, MGMT)
        self.assertEqual(e.exception.code, code)
        self.assertEqual(self.pending(), 0)                                           # nothing was reserved, not even partially

    def test_the_review_reproduction_a_zero_byte_plan_cannot_be_reserved(self):
        p = self.plan()
        self.assertEqual((p['final_bytes'], p['peak_bytes'], p['fits']), (2 * GiB, 3 * GiB, True))
        forged = {**p, 'final_bytes': 0, 'peak_bytes': 0}
        self.refused(forged, M.PLAN_MODIFIED)

    def test_an_unchanged_plan_reserves_exactly_what_it_stated_and_no_more(self):
        p = self.plan()
        hold = self.mgr.reserve_provisioning(p, MGMT)
        self.assertEqual((hold.request.final_bytes, hold.request.peak_bytes), (2 * GiB, 3 * GiB))
        self.assertEqual(self.rig.ledger().pending()[1]['instruments'], 3 * GiB)
        hold.release()
        self.assertEqual(self.pending(), 0)

    def test_every_modified_field_is_refused(self):
        for field, value in (('final_bytes', 1), ('peak_bytes', 1), ('fits', False), ('selected', ['fx.two']), ('conflicts', ['x']),
                             ('ceiling_bytes', 1), ('creative_reserve_bytes', 0), ('shared_bytes_ignored', {'fx.one': 1}), ('detail', {'a': 1}),
                             ('operator_assisted', ['fx.one']), ('binding', {'device': 0, 'generation': 0}), ('measurements', 'exact')):
            with self.subTest(field=field):
                p = self.plan()
                self.refused({**p, field: value}, M.PLAN_MODIFIED)
        p = self.plan()
        for sub in ('archive', 'expanded', 'shared'):
            with self.subTest(measured=sub):
                forged = copy.deepcopy(p)
                forged['packages']['fx.one'][sub] = 1
                self.refused(forged, M.PLAN_MODIFIED)
        extra = copy.deepcopy(p)
        extra['packages']['fx.two'] = {'archive': 1, 'expanded': 1, 'shared': 0}
        self.refused(extra, M.PLAN_MODIFIED)
        self.assertEqual(self.mgr.reserve_provisioning(p, MGMT).request.final_bytes, 2 * GiB)       # the genuine plan still works after every forgery

    def test_a_modified_or_recomputed_plan_identifier_is_not_a_plan(self):
        import hashlib
        import json
        p = self.plan()
        body = {k: v for k, v in p.items() if k != 'plan_id'}
        recomputed = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
        self.refused({**p, 'plan_id': recomputed}, M.PLAN_STALE)                       # a hash over caller-held data proves nothing
        forged = {**p, 'final_bytes': 0, 'peak_bytes': 0}
        forged['plan_id'] = hashlib.sha256(json.dumps({k: v for k, v in forged.items() if k != 'plan_id'}, sort_keys=True).encode()).hexdigest()
        self.refused(forged, M.PLAN_STALE)
        self.refused({k: v for k, v in p.items() if k != 'plan_id'}, M.PLAN_STALE)
        self.refused('', M.PLAN_STALE)
        self.refused(None, M.PLAN_STALE)

    def test_a_plan_is_single_use_and_a_forged_copy_of_a_used_plan_is_refused(self):
        p = self.plan()
        self.mgr.reserve_provisioning(p, MGMT).release()
        with self.assertRaises(M.ResourceError) as e:
            self.mgr.reserve_provisioning(p, MGMT)
        self.assertEqual(e.exception.code, M.PLAN_STALE)

    def test_a_plan_issued_by_another_manager_or_after_a_restart_is_not_accepted(self):
        p = self.plan()
        other = M.Manager(self.cat, self.rig.domains, supported_adapters=self.adapters)
        with self.assertRaises(M.ResourceError) as e:
            other.reserve_provisioning(p, MGMT)
        self.assertEqual(e.exception.code, M.PLAN_STALE)

    def test_unsubstantiated_shared_byte_deductions_are_ignored_and_reported(self):
        p = self.plan(shared=2 * GiB - 1)
        self.assertEqual((p['final_bytes'], p['shared_bytes_ignored']), (2 * GiB, {'fx.one': 2 * GiB - 1}))      # nothing understated
        self.assertEqual(self.mgr.reserve_provisioning(p, MGMT).request.final_bytes, 2 * GiB)
        verified = self.mgr.plan_provisioning(['fx.one'], MGMT, measured={'fx.one': {'archive': GiB, 'expanded': 2 * GiB, 'shared': GiB}},
                                              sharing_verifier=lambda pid, n: pid == 'fx.one' and n == GiB)
        self.assertEqual((verified['final_bytes'], verified['shared_bytes_ignored']), (GiB, {}))
        lying = self.mgr.plan_provisioning(['fx.one'], MGMT, measured={'fx.one': {'archive': GiB, 'expanded': 2 * GiB, 'shared': GiB}},
                                           sharing_verifier=lambda pid, n: 'yes')          # only an explicit True establishes sharing
        self.assertEqual(lying['final_bytes'], 2 * GiB)

    def test_artifact_digests_are_recorded_only_when_supplied_and_well_formed(self):
        p = self.plan(archive_sha256=A1, content_sha256=C1)
        self.assertEqual((p['packages']['fx.one']['archive_sha256'], p['packages']['fx.one']['content_sha256']), (A1, C1))
        self.assertNotIn('archive_sha256', self.plan()['packages']['fx.one'])            # never invented
        bad = self.plan(archive_sha256='not-a-digest')
        self.assertEqual((bad['fits'], bad['size_invalid']), (False, ['fx.one']))
        forged = copy.deepcopy(p)
        forged['packages']['fx.one']['content_sha256'] = 'c2' * 32
        self.refused(forged, M.PLAN_MODIFIED)

    def test_a_changed_storage_domain_or_generation_stales_the_plan(self):
        p = self.plan()
        self.rig.unmount()
        self.rig.devs[self.rig.cre] = 2
        self.rig.mounts.add(self.rig.cre)
        self.rig.refresh()
        self.refused(p, M.PLAN_STALE)
        q = self.plan()
        self.rig.substitute()
        with self.assertRaises(M.ResourceError):
            self.mgr.reserve_provisioning(q, MGMT)
        self.assertEqual(self.pending(), 0)

    def test_changed_storage_obligations_after_planning_are_judged_at_reservation(self):
        p = self.plan()
        self.rig.set_used(P.SOUND_RESOURCE_CEILING_BYTES - GiB)                          # the creative store filled up after the plan was made
        self.refused(p, M.STORAGE_ADMISSION_REFUSED)
        other = self.plan()                                                              # a plan that no longer fits is not even issued
        self.assertFalse(other['fits'])
        with self.assertRaises(M.ResourceError) as e:
            self.mgr.reserve_provisioning(other, MGMT)
        self.assertEqual(e.exception.code, M.PLAN_STALE)

    def test_a_changed_policy_stales_the_plan(self):
        import dataclasses
        p = self.plan()
        auth = self.rig.domains.authority(D.CREATIVE)
        auth.policy = dataclasses.replace(auth.policy, reserve_bytes=auth.policy.reserve_bytes + GiB)
        self.assertNotEqual(self.mgr.reserve(), p['creative_reserve_bytes'])
        self.refused(p, M.PLAN_STALE)

    def test_concurrent_reservations_reach_but_never_pass_the_category_ceiling(self):
        self.rig.set_used(P.SOUND_RESOURCE_CEILING_BYTES - 7 * GiB)
        plans = [self.plan() for _ in range(5)]                                          # each is 3 GiB at peak and each fits alone
        self.assertTrue(all(x['fits'] for x in plans))
        results, holds = [], []

        def go(x):
            try:
                holds.append(self.mgr.reserve_provisioning(x, MGMT))
                results.append('ok')
            except M.ResourceError as e:
                results.append(e.code)
        ts = [threading.Thread(target=go, args=(x,)) for x in plans]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(results.count('ok'), 2)                                         # 2 x 3 GiB fit in 7 GiB; a third does not
        self.assertEqual(results.count(M.STORAGE_ADMISSION_REFUSED), 3)
        self.assertEqual(self.rig.ledger().pending()[1]['instruments'], 6 * GiB)
        for h in holds:
            h.release()
        self.assertEqual(self.pending(), 0)

    def test_a_failed_executor_releases_and_a_new_plan_can_be_made(self):
        h = self.mgr.reserve_provisioning(self.plan(), MGMT)
        h.release()
        self.assertEqual(self.pending(), 0)
        self.assertTrue(self.mgr.reserve_provisioning(self.plan(), MGMT))

    def test_mode_and_idle_restrictions_apply_to_reservation_and_planning_is_read_only(self):
        p = self.plan()
        before = tree(self.rig.cre)
        for ctx, code in ((M.Context('PERFORMANCE', idle=True), M.NOT_MANAGEMENT), (M.Context('MANAGEMENT', idle=False), M.NOT_IDLE)):
            with self.assertRaises(M.ResourceError) as e:
                self.mgr.reserve_provisioning(p, ctx)
            self.assertEqual(e.exception.code, code)
        self.assertEqual((self.pending(), tree(self.rig.cre)), (0, before))

    def test_missing_creative_storage_refuses_planning_and_reservation_and_writes_nothing(self):
        p = self.plan()
        self.rig.unmount()
        sysbefore = tree(self.rig.tmp)
        self.refused(p, M.STORAGE_UNAVAILABLE)
        q = self.plan()
        self.assertEqual((q['fits'], M.CREATIVE_STORAGE_UNAVAILABLE in q['conflicts']), (False, True))
        self.assertEqual(tree(self.rig.tmp), sysbefore)

    def test_no_automatic_eviction_and_no_ceiling_increase(self):
        self.rig.set_used(P.SOUND_RESOURCE_CEILING_BYTES)
        before = (self.mgr.ceiling(), tree(self.rig.cre))
        p = self.plan()
        self.assertEqual((p['fits'], p['evicts_anything'], p['ceiling_changed']), (False, False, False))
        self.assertEqual((self.mgr.ceiling(), tree(self.rig.cre)), before)
        self.assertEqual(self.mgr.ceiling(), P.SOUND_RESOURCE_CEILING_BYTES)


class F15(Base):
    def setUp(self):
        super().setUp()
        self.install()
        self.qualify()
        self.assertTrue(self.available()[0])
        self.state_path = self.mgr.store.path()
        with open(self.state_path, 'rb') as f:
            self.persisted = f.read()

    def snapshot(self):
        return tree(self.rig.tmp)

    def unavailable(self, how):
        if how == 'unmounted':
            self.rig.unmount()
        elif how == 'substituted':
            self.rig.substitute()
        elif how == 'shared':
            shared = Rig(shared=True)
            self.addCleanup(shared.cleanup)
            shared.devs[shared.cre] = 1
            shared.mounts.add(shared.cre)
            shared.refresh()
            self.rig = shared
            self.mgr = M.Manager(self.cat, shared.domains, supported_adapters=self.adapters)
        elif how == 'never_mounted':
            r = Rig(mounted=False)
            self.addCleanup(r.cleanup)
            self.rig = r
            self.mgr = M.Manager(self.cat, r.domains, supported_adapters=self.adapters)

    HOWS = ('unmounted', 'substituted', 'shared', 'never_mounted')

    def test_the_review_reproduction_the_catalogue_lists_without_creative_storage(self):
        for how in self.HOWS:
            with self.subTest(how=how):
                self.setUp() if how != 'unmounted' else None
                self.unavailable(how)
                rows = self.mgr.list_sources(MGMT, available_only=False)                  # previously AttributeError
                self.assertEqual(len(rows), len(self.cat.sources))
                self.assertFalse(any(r['available'] for r in rows))
                self.assertTrue(all(r['reasons'] == [M.CREATIVE_STORAGE_UNAVAILABLE] and r['state_known'] is False for r in rows))
                self.assertEqual(self.mgr.list_sources(MGMT), [])                           # available_only=True: nothing is effectively available

    def test_musical_descriptions_search_and_filters_work_without_storage(self):
        self.rig.unmount()
        rows = self.mgr.list_sources(MGMT, available_only=False)
        self.assertEqual([r['label'] for r in rows][:2], ['Soft a drone', 'Soft b drone'])
        self.assertTrue(all(r['summary'] and r['family'] for r in rows))
        self.assertEqual([r['source_id'] for r in self.mgr.list_sources(MGMT, text='soft a', available_only=False)], ['fx.one.a'])
        by_family = self.mgr.list_sources(MGMT, family='organic_drone', available_only=False)
        self.assertTrue(by_family and all(r['family'] == 'organic_drone' for r in by_family))
        self.assertEqual(self.mgr.list_sources(MGMT, text='no-such-sound', available_only=False), [])

    def test_overview_listing_and_detail_agree_that_the_state_is_unknown_not_empty(self):
        self.rig.unmount()
        o = self.mgr.overview(MGMT)
        d = self.mgr.detail('fx.one.a', MGMT)
        (row,) = self.mgr.list_sources(MGMT, text='soft a', available_only=False)
        self.assertEqual((o['state_known'], d['state_known'], row['state_known']), (False, False, False))
        self.assertEqual((o['creative_storage'], o['installed_packages'], o['available_sources'], o['unavailable_sources']), ('unavailable', None, 0, len(self.cat.sources)))
        self.assertEqual(o['unavailable_reasons'], {M.CREATIVE_STORAGE_UNAVAILABLE: len(self.cat.sources)})
        self.assertEqual((d['effective_available'], d['unavailable_reasons']), (False, [M.CREATIVE_STORAGE_UNAVAILABLE]))
        self.assertEqual(row['reasons'], d['unavailable_reasons'])
        self.assertEqual(d['state']['acquisition'], 'unknown')                              # NOT 'not_installed'
        self.assertEqual((d['state']['qualification'], d['state']['licence'], d['state']['installed_version']), ('unknown', 'unknown', None))
        self.assertNotEqual(d['storage']['state'], D.AVAILABLE)                              # the real reason from the storage authority is exposed
        self.assertTrue(d['storage']['reason'] or d['storage']['state'])
        self.assertNotIn(M.NOT_INSTALLED, d['unavailable_reasons'])

    def test_previously_installed_and_qualified_resources_come_back_after_a_remount_from_the_actual_state(self):
        self.rig.unmount()
        self.assertEqual(self.mgr.list_sources(MGMT), [])
        self.rig.devs[self.rig.cre] = 2
        self.rig.mounts.add(self.rig.cre)
        self.rig.refresh()
        self.assertEqual([r['source_id'] for r in self.mgr.list_sources(MGMT)], ['fx.one.a', 'fx.one.b'])
        d = self.mgr.detail('fx.one.a', MGMT)
        self.assertEqual((d['state_known'], d['state']['acquisition'], d['state']['qualification'], d['effective_available']), (True, 'installed', 'qualified', True))
        with open(self.state_path, 'rb') as f:
            self.assertEqual(f.read(), self.persisted)                                       # the persisted state was never reset or rewritten

    def test_browsing_creates_modifies_and_removes_nothing(self):
        for how in self.HOWS:
            with self.subTest(how=how):
                self.unavailable(how)
                before = self.snapshot()
                self.mgr.overview(MGMT)
                self.mgr.list_sources(MGMT, available_only=False)
                self.mgr.list_sources(MGMT, text='drone')
                self.mgr.detail('fx.one.a', MGMT)
                self.assertEqual(self.snapshot(), before)
                self.setUp()

    def test_a_missing_creative_mount_never_creates_a_directory_on_the_system_filesystem(self):
        r = Rig(mounted=False)
        self.addCleanup(r.cleanup)
        m = M.Manager(self.cat, r.domains, supported_adapters=self.adapters)
        before = tree(r.tmp)
        m.list_sources(MGMT, available_only=False)
        m.overview(MGMT)
        self.assertEqual(tree(r.tmp), before)
        self.assertEqual(r.creative_entries(), [])

    def test_mode_and_mutation_restrictions_remain_intact_without_storage(self):
        self.rig.unmount()
        with self.assertRaises(M.ResourceError) as e:
            self.mgr.set_source_enabled('fx.one.a', False, M.Context('PERFORMANCE', idle=True))
        self.assertEqual(e.exception.code, M.NOT_MANAGEMENT)
        with self.assertRaises(M.ResourceError) as e:
            self.mgr.set_source_enabled('fx.one.a', False, MGMT)
        self.assertEqual(e.exception.code, M.STORAGE_UNAVAILABLE)

    def test_an_unreadable_persisted_state_is_reported_unknown_with_the_real_reason(self):
        with open(self.state_path, 'w') as f:
            f.write('{broken')
        rows = self.mgr.list_sources(MGMT, available_only=False)
        self.assertTrue(all(r['reasons'] == [M.RESOURCE_STATE_UNREADABLE] and not r['state_known'] for r in rows))
        d = self.mgr.detail('fx.one.a', MGMT)
        self.assertEqual((d['state']['acquisition'], d['unavailable_reasons']), ('unknown', [M.RESOURCE_STATE_UNREADABLE]))
        with open(self.state_path) as f:
            self.assertEqual(f.read(), '{broken')                                            # never reset or recreated

    def test_an_unknown_source_is_still_a_clear_error(self):
        self.rig.unmount()
        with self.assertRaises(M.ResourceError) as e:
            self.mgr.detail('no.such.source', MGMT)
        self.assertEqual(e.exception.code, M.UNKNOWN_ID)


if __name__ == '__main__':
    unittest.main()
