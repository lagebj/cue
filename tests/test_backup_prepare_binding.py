"""R01 (PR 30 round 2): the destructive confirmation is carried, as a server-owned context, through the WHOLE controller
operation: observation, both confirmations, admission, provider preparation, the media manager token, the background job and
the privileged request. A device that is disconnected and reconnected keeps its hardware identity, capacity and application
media id but receives a new kernel disk sequence; at no handoff may that authorise formatting. Simulation only: the
privileged runner is a mock that records every request."""
import unittest

from cue.media import helper as H
from tests.test_backup_controller import Wired


class ConfirmedInstanceTests(unittest.TestCase):
    def setUp(self):
        self.w = Wired(spare=True)
        self.addCleanup(self.w.close)
        self.mid = self.w.media_id(prepared=False)
        self.sys = self.w.l.system
        self.before = self.sys.devices['sdc'].partitions

    def reconnect(self):
        """Same hardware identity, capacity and application media id; a different kernel instance."""
        self.sys.mutate('sdc', diskseq='7777', devt='8:77')
        self.assertEqual(self.w.l.manager.descriptor(self.mid).media_id, self.mid)

    def first_stage(self):
        p = {'media_id': self.mid}
        first = self.w.c.send('media.prepare', p)
        self.assertEqual(first.reason, 'CONFIRMATION_REQUIRED')
        second = self.w.c.send('media.prepare', p, confirmation=first.result['confirmation_token'])
        self.assertEqual(second.reason, 'DESTRUCTIVE_CONFIRMATION_REQUIRED')
        return p, second

    def third(self, p):
        r = self.w.c.send('media.prepare', p)
        self.assertEqual(r.reason, 'CONFIRMATION_REQUIRED')
        return r

    def final(self, p, second):
        third = self.third(p)
        return self.w.c.send('media.prepare', p, confirmation=third.result['confirmation_token'])

    def assert_untouched(self, r=None):
        self.assertEqual(self.w.prep.calls, [])                              # no privileged request was issued
        self.assertEqual(self.sys.devices['sdc'].partitions, self.before)    # nothing was formatted
        if r is not None:
            self.assertNotEqual(r.outcome, 'in_progress')

    def swap_before(self, owner, name):
        real = getattr(owner, name)

        def wrapped(*a, **k):
            self.reconnect()
            return real(*a, **k)
        setattr(owner, name, wrapped)

    def test_the_baseline_flow_formats_exactly_the_confirmed_instance(self):
        p, second = self.first_stage()
        r = self.final(p, second)
        self.assertEqual(r.outcome, 'in_progress')
        self.assertEqual(self.w.wait()['state'], 'succeeded')
        self.assertEqual(len(self.w.prep.calls), 1)
        self.assertEqual(self.w.prep.calls[0].diskseq, self.sys.devices['sdc'].diskseq)

    def test_a_replacement_between_the_first_and_the_final_confirmation_voids_the_confirmation(self):
        p, second = self.first_stage()
        third = self.third(p)
        self.reconnect()
        r = self.w.c.send('media.prepare', p, confirmation=third.result['confirmation_token'])
        self.assertIn(r.reason, ('CONFIRMATION_INVALID', 'CONFIRMATION_REQUIRED', 'MEDIA_CHANGED'))
        self.assert_untouched(r)

    def test_a_replacement_after_the_final_confirmation_is_consumed_but_before_staging_is_refused(self):
        p, second = self.first_stage()
        self.swap_before(self.w.l.service, 'stage_prepare')
        # the provider calls the service method looked up at call time
        r = self.final(p, second)
        self.assertEqual((r.outcome, r.reason), ('rejected', 'MEDIA_CHANGED'))
        self.assert_untouched(r)

    def test_a_replacement_after_staging_but_before_the_job_admits_the_token_is_refused(self):
        p, second = self.first_stage()
        self.swap_before(self.w.l.service, 'launch_prepare')
        r = self.final(p, second)
        tx = self.w.wait() if r.outcome == 'in_progress' else None
        self.assertTrue(r.outcome == 'rejected' or tx['state'] == 'failed')
        self.assert_untouched()

    def test_a_replacement_before_the_manager_executes_is_refused_before_any_request(self):
        p, second = self.first_stage()
        self.swap_before(self.w.l.manager, 'execute')
        r = self.final(p, second)
        self.assertEqual(r.outcome, 'in_progress')
        self.assertEqual(self.w.wait()['state'], 'failed')
        self.assert_untouched()

    def test_a_replacement_inside_the_privileged_request_is_refused_by_the_instance_check_and_mutates_nothing(self):
        p, second = self.first_stage()
        real = self.w.prep.prepare

        def late(req):
            self.reconnect()
            return real(req)
        self.w.prep.prepare = late
        r = self.final(p, second)
        self.assertEqual(r.outcome, 'in_progress')
        tx = self.w.wait()
        self.assertEqual(tx['result']['mutated'], False)
        self.assertEqual(self.sys.devices['sdc'].partitions, self.before)

    def test_a_controller_cannot_supply_or_override_the_confirmation_context(self):
        p, second = self.first_stage()
        tok = self.third(p).result['confirmation_token']
        for k in ('topology', 'diskseq', 'authorised', 'context', 'device'):
            r = self.w.c.send('media.prepare', {**p, k: '1'}, confirmation=tok)
            self.assertEqual(r.reason, 'INVALID_PAYLOAD', k)
        self.assert_untouched()

    def test_the_service_has_no_way_to_stage_a_preparation_without_a_confirmed_instance(self):
        from cue.backup.service import ServiceError
        for bad in (None, {}, {'topology': 'x'}, {'topology': 'x', 'diskseq': None}):
            with self.assertRaises(ServiceError):
                self.w.l.service.stage_prepare(self.mid, authorised=bad)
        self.assertFalse(hasattr(self.w.l.service, 'start_prepare'))
        self.assert_untouched()

    def test_a_disabled_privileged_preparer_is_never_offered_for_confirmation(self):
        self.w.l.manager.preparer = H.PrivilegedPreparer()                  # the default: not enabled by the operator
        r = self.w.c.send('media.prepare', {'media_id': self.mid})
        self.assertEqual((r.outcome, r.reason), ('rejected', 'PRIVILEGE_UNAVAILABLE'))
        self.assertFalse(self.w.c.send('inspect.media').result['preparation']['available'])
        self.assert_untouched()


if __name__ == '__main__':
    unittest.main()
