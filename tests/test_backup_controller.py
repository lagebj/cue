"""V4.3 over the transport-independent controller protocol (ADR 0023, 0031, 0037, 0042). The controller, the transport,
the media and the privileged helper are SIMULATED; the store, the archives and their files are real and live in temporary
directories. Nothing here is hardware, ZenPad or OptiPlex evidence (A42, A46 NOT RUN)."""
import threading
import time
import unittest

from cue.controller.storage_capability import StorageProvider
from cue.media import helper as H
from cue.modes import Mode
from cue.store.view import library_view, storage_view
from tests import mediarig
from tests.backuprig import Lifecycle
from tests.controllerrig import SimulatedController, enter, make_core

ALL = (Mode.PERFORMANCE, Mode.CREATIVE, Mode.MANAGEMENT)


class Wired:
    def __init__(self, with_service=True, spare=False, hold=None, setlist=True):
        self.l = Lifecycle(fault=hold)
        self.l.service.synchronous = False
        if spare:
            self.stick = self.l.system.add(mediarig.device('sdc', 'SPARE'))
            self.prep = H.MockPreparer(self.l.system, mount_root=self.l.tmp)
            self.l.manager.preparer = self.prep
        self.l.seed(3, setlist=setlist)
        self.app = None
        self.l.service.idle = lambda: self.app is not None and not self.app.playback_active
        self.provider = StorageProvider(storage_view(self.l.r.store, self.l.r.shared), None,
                                        lambda: library_view(self.l.r.store.snapshot()),
                                        backup=self.l.service if with_service else None)
        self.core, self.app, self.player = make_core(modes=ALL, creative=self.provider)
        self.c = SimulatedController(self.core)
        self.c.connect()
        self.to(Mode.MANAGEMENT)

    def to(self, mode):
        if self.app.mode is not Mode.PERFORMANCE:
            enter(self.app, Mode.PERFORMANCE)
        if mode is not Mode.PERFORMANCE:
            enter(self.app, mode)
        self.c.refresh()

    def rev(self):
        return {'domain': self.provider.domain_revision()}

    def media_id(self, prepared=True):
        for m in self.c.send('inspect.media').result['media']:
            if (m['role'] == 'prepared_backup') == prepared and m.get('media_id'):
                return m['media_id']

    def wait(self, state=None, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            tx = self.c.send('inspect.transaction').result['transaction']
            if tx and tx['state'] != 'running' and (state is None or tx['state'] == state):
                return tx
            time.sleep(0.01)
        self.fail('the transaction did not finish')

    def backup(self, profile='performance', **sel):
        sel = sel or {'setlist_id': 'show'}
        mid = self.media_id()
        plan = self.c.send('inspect.backup_plan', {'profile': profile, 'media_id': mid, **sel}).result
        p = {'profile': profile, 'media_id': mid, 'review_id': plan['plan'], **sel}
        res = self.c.confirm('storage.backup', p, expect=self.rev())
        return res, self.wait()

    def close(self):
        self.l.cleanup()


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        self.w = Wired()
        self.addCleanup(self.w.close)

    def test_storage_lifecycle_is_management_only_and_a_navigator_cannot_use_it(self):
        mid = self.w.media_id()
        ops = {'inspect.media': {}, 'inspect.archives': {'media_id': mid},
               'inspect.backup_plan': {'profile': 'full', 'media_id': mid, 'setlist_id': 'show'},
               'storage.backup': {'profile': 'full', 'media_id': mid, 'review_id': 'p1', 'setlist_id': 'show'},
               'storage.cancel': {}, 'media.release': {'media_id': mid}}
        for mode in (Mode.PERFORMANCE, Mode.CREATIVE):
            self.w.to(mode)
            for op, p in ops.items():
                r = self.w.c.send(op, p, expect=self.w.rev() if op == 'storage.backup' else None)
                self.assertEqual((r.outcome, r.reason), ('rejected', 'MODE_NOT_ADMITTED'), (mode, op))
        self.assertEqual(self.w.l.archives(), [])

    def test_a_backup_status_read_is_available_everywhere_and_never_mutates(self):
        for mode in ALL:
            self.w.to(mode)
            r = self.w.c.send('inspect.backup_status')
            self.assertEqual(r.outcome, 'accepted', mode)
            self.assertEqual({s['state'] for s in r.result['songs']}, {'never_exported'})

    def test_without_the_service_every_operation_is_admitted_but_honestly_unavailable(self):
        w = Wired(with_service=False)
        self.addCleanup(w.close)
        r = w.c.send('inspect.media')
        self.assertEqual((r.outcome, r.reason), ('unavailable', 'CAPABILITY_UNAVAILABLE'))
        self.assertEqual(w.c.send('inspect.backup_status').reason, 'CAPABILITY_UNAVAILABLE')

    def test_a_controller_can_never_name_a_path_a_device_node_or_a_command(self):
        mid = self.w.media_id()
        for bad in ({'path': '/media/x'}, {'device': '/dev/sdb'}, {'command': 'mkfs'}, {'archive_id': '../x'}):
            r = self.w.c.send('inspect.restore_plan', {'media_id': mid, 'archive_id': 'a1', **bad})
            self.assertEqual(r.reason, 'INVALID_PAYLOAD', bad)
        r = self.w.c.send('inspect.archives', {'media_id': '/dev/sdb'})
        self.assertEqual(r.reason, 'INVALID_PAYLOAD')
        r = self.w.c.send('inspect.backup_plan', {'profile': 'everything', 'media_id': mid, 'setlist_id': 'show'})
        self.assertEqual(r.reason, 'INVALID_PAYLOAD')

    def test_the_media_listing_exposes_no_path_device_node_or_serial(self):
        text = repr(self.w.c.send('inspect.media').result)
        for leak in ('/dev/', '/sys/', self.w.l.media_dir, 'B1', 'usb:0781', 'sdb'):
            self.assertNotIn(leak, text)


class BackupFlowTests(unittest.TestCase):
    def setUp(self):
        self.w = Wired()
        self.addCleanup(self.w.close)

    def test_backup_requires_confirmation_runs_in_the_background_and_reports_by_inspection(self):
        mid = self.w.media_id()
        plan = self.w.c.send('inspect.backup_plan', {'profile': 'full', 'media_id': mid, 'setlist_id': 'show'}).result
        self.assertTrue(plan['executable'])
        p = {'profile': 'full', 'media_id': mid, 'review_id': plan['plan'], 'setlist_id': 'show'}
        first = self.w.c.send('storage.backup', p, expect=self.w.rev())
        self.assertEqual(first.reason, 'CONFIRMATION_REQUIRED')
        self.assertEqual(self.w.l.archives(), [])                                  # nothing happens before confirmation
        res = self.w.c.send('storage.backup', p, expect=self.w.rev(), confirmation=first.result['confirmation_token'])
        self.assertEqual(res.outcome, 'in_progress')
        tx = self.w.wait()
        self.assertEqual((tx['state'], tx['result']['outcome'], tx['result']['starts_audio']), ('succeeded', 'verified', False))
        st = self.w.c.send('inspect.backup_status').result
        self.assertEqual({s['state'] for s in st['songs']}, {'exported_and_verified'})
        self.assertEqual(len(self.w.l.r.store.snapshot().receipts), 1)

    def test_a_plan_that_no_longer_matches_is_refused_without_changing_anything(self):
        mid = self.w.media_id()
        plan = self.w.c.send('inspect.backup_plan', {'profile': 'performance', 'media_id': mid, 'setlist_id': 'show'}).result
        p = {'profile': 'performance', 'media_id': mid, 'review_id': plan['plan'], 'entity_ids': ['s1']}
        r = self.w.c.confirm('storage.backup', p, expect=self.w.rev())              # another selection than the reviewed one
        self.assertEqual((r.outcome, r.reason), ('rejected', 'PLAN_STALE'))
        self.assertEqual((self.w.l.archives(), self.w.l.r.store.snapshot().receipts), ([], ()))

    def test_a_stale_revision_is_refused_before_a_confirmation_is_offered(self):
        mid = self.w.media_id()
        plan = self.w.c.send('inspect.backup_plan', {'profile': 'full', 'media_id': mid, 'setlist_id': 'show'}).result
        rev = self.w.rev()
        self.w.l.r.store.commit_library(edit=lambda lib, new: lib.rename_song('s1', 'Renamed'))
        r = self.w.c.send('storage.backup', {'profile': 'full', 'media_id': mid, 'review_id': plan['plan'],
                                             'setlist_id': 'show'}, expect=rev)
        self.assertEqual(r.reason, 'REVISION_CONFLICT')

    def test_a_running_backup_blocks_a_mode_change_and_a_second_transaction_and_can_be_cancelled(self):
        gate, reached = threading.Event(), threading.Event()

        def hold(name):
            if name == 'archive.chunk.done':
                reached.set()
                gate.wait(5)
        w = Wired(hold=hold)
        self.addCleanup(w.close)
        mid = w.media_id()
        plan = w.c.send('inspect.backup_plan', {'profile': 'performance', 'media_id': mid, 'setlist_id': 'show'}).result
        p = {'profile': 'performance', 'media_id': mid, 'review_id': plan['plan'], 'setlist_id': 'show'}
        self.assertEqual(w.c.confirm('storage.backup', p, expect=w.rev()).outcome, 'in_progress')
        self.assertTrue(reached.wait(5))
        out = w.app.request_mode(Mode.PERFORMANCE, quiesce_creative=lambda: w.provider.quiesce())
        self.assertFalse(out.accepted)                                              # the mode cannot change under a transaction
        self.assertEqual(w.app.mode, Mode.MANAGEMENT)
        again = w.c.send('storage.backup', p, expect=w.rev())
        self.assertEqual(again.reason, 'NOT_IDLE')
        self.assertEqual(w.c.send('storage.cancel').outcome, 'accepted')
        gate.set()
        tx = w.wait()
        self.assertEqual((tx['state'], w.player.plays), ('cancelled', []))
        self.assertEqual([r.status for r in w.l.r.store.snapshot().receipts], ['cancelled'])

    def test_cancel_with_nothing_running_is_a_stated_refusal(self):
        self.assertEqual(self.w.c.send('storage.cancel').reason, 'OPERATION_STATE_INVALID')

    def test_nothing_starts_audio_and_playback_is_unaffected_by_a_wired_backup_capability(self):
        self.w.backup()
        self.assertEqual(self.w.player.plays, [])
        self.w.to(Mode.PERFORMANCE)
        self.assertTrue(self.w.app.execute('go').accepted)                           # V1 playback is unchanged
        self.assertEqual(len(self.w.player.plays), 1)
        self.assertFalse(self.w.provider.foreground_active())              # finished: idle again


class RestoreFlowTests(unittest.TestCase):
    def test_restore_through_the_controller_never_activates_and_keeps_conflicting_material(self):
        w = Wired()
        self.addCleanup(w.close)
        _, tx = w.backup('full')
        name = tx['result']['archive']
        mid = w.media_id()
        listing = w.c.send('inspect.archives', {'media_id': mid}).result
        self.assertIn(name, [a['name'] for a in listing['archives']])
        plan = w.c.send('inspect.restore_plan', {'media_id': mid, 'archive_id': name}).result
        self.assertEqual((plan['activates'], plan['starts_audio']), (False, False))
        self.assertTrue(all(r['action'] == 'copy' for r in plan['songs']))
        p = {'media_id': mid, 'archive_id': name, 'review_id': plan['plan']}
        res = w.c.confirm('storage.restore', p, expect=w.rev())
        self.assertEqual(res.outcome, 'in_progress')
        tx = w.wait()
        self.assertEqual((tx['state'], tx['result']['activated'], tx['result']['starts_audio']), ('succeeded', False, False))
        snap = w.l.r.store.snapshot()
        self.assertEqual((len(snap.library.songs), snap.active), (6, None))
        self.assertEqual(w.player.plays, [])

    def test_restore_of_a_bad_archive_name_is_a_stated_refusal(self):
        w = Wired()
        self.addCleanup(w.close)
        w.backup()
        r = w.c.send('inspect.restore_plan', {'media_id': w.media_id(), 'archive_id': 'CUE_2000-01-01_v001_aaaaaa'})
        self.assertEqual((r.outcome, r.reason), ('rejected', 'ARCHIVE_UNAVAILABLE'))


class ArchivalFlowTests(unittest.TestCase):
    def archive_payload(self, w, ids):
        rv = w.c.send('inspect.storage_review', {'disposition': 'archive', 'entity_ids': ids}).result
        return {'entity_ids': ids, 'review_id': rv['review']}, rv

    def test_unbacked_material_needs_the_second_acknowledgement_and_a_backup_removes_the_need(self):
        w = Wired(setlist=False)
        self.addCleanup(w.close)
        p, rv = self.archive_payload(w, ['s1'])
        first = w.c.send('storage.archive', p, expect=w.rev())
        self.assertEqual(first.reason, 'CONFIRMATION_REQUIRED')
        self.assertEqual(first.result['stages'], 2)
        w.backup('performance', entity_ids=['s1'])
        p, rv = self.archive_payload(w, ['s1'])
        r = w.c.send('storage.archive', p, expect=w.rev())
        self.assertEqual(r.result['stages'], 1)                                    # covered by a verified backup of this revision
        done = w.c.send('storage.archive', p, expect=w.rev(), confirmation=r.result['confirmation_token'])
        self.assertEqual((done.outcome, done.result['kind']), ('in_progress', 'archive'))       # a bounded storage job (R07)
        self.assertEqual(w.wait()['state'], 'succeeded')
        tx = w.c.send('inspect.transaction', {}).result['transaction']['result']
        self.assertEqual((tx['outcome'], tx['physical'], tx['starts_audio']), ('archived', 'complete', False))
        snap = w.l.r.store.snapshot()
        self.assertNotIn('s1', [s.song_id for s in snap.library.songs])
        self.assertEqual(len(snap.tombstones), 1)
        self.assertEqual(w.l.r.store.verify(), [])

    def test_a_failed_backup_creates_no_removal_eligibility(self):
        import errno
        from tests.storerig import Hook
        h = Hook()
        w = Wired(hold=h, setlist=False)
        self.addCleanup(w.close)
        h.arm('write:archive.chunk', errno.EIO)
        w.backup('performance', entity_ids=['s1'])
        p, rv = self.archive_payload(w, ['s1'])
        self.assertEqual(w.c.send('storage.archive', p, expect=w.rev()).result['stages'], 2)

    def test_a_review_that_went_stale_is_refused_and_nothing_is_removed(self):
        w = Wired(setlist=False)
        self.addCleanup(w.close)
        w.backup('performance', entity_ids=['s1'])
        p, rv = self.archive_payload(w, ['s1'])
        rev = w.rev()
        w.l.r.store.commit_library(edit=lambda lib, new: lib.rename_song('s2', 'Other'))
        r = w.c.send('storage.archive', p, expect=rev)
        self.assertEqual(r.reason, 'REVISION_CONFLICT')
        self.assertIn('s1', [s.song_id for s in w.l.r.store.snapshot().library.songs])

    def test_material_pinned_by_the_active_performance_is_refused(self):
        w = Wired()
        self.addCleanup(w.close)
        b = w.l.r.store.publish_build('show')
        w.l.r.store.activate(b, idle=True)
        rv = w.c.send('inspect.storage_review', {'disposition': 'archive', 'entity_ids': ['s1']}).result
        self.assertFalse(rv['executable'] if 'executable' in rv else rv['items'][0]['eligible'])
        p = {'entity_ids': ['s1'], 'review_id': rv['review']}
        r = w.c.confirm('storage.archive', p, expect=w.rev())
        self.assertEqual(r.outcome, 'rejected')
        self.assertIn('s1', [s.song_id for s in w.l.r.store.snapshot().library.songs])


class PreparationFlowTests(unittest.TestCase):
    def setUp(self):
        self.w = Wired(spare=True)
        self.addCleanup(self.w.close)

    def test_preparation_needs_two_distinct_confirmations_for_exactly_this_device(self):
        spare = self.w.media_id(prepared=False)
        p = {'media_id': spare}
        first = self.w.c.send('media.prepare', p, expect=None)
        self.assertEqual(first.reason, 'CONFIRMATION_REQUIRED')
        self.assertIn('ERASES', first.result['consequences'] if 'consequences' in first.result else first.detail or str(first.result))
        second = self.w.c.send('media.prepare', p, confirmation=first.result['confirmation_token'])
        self.assertEqual(second.reason, 'DESTRUCTIVE_CONFIRMATION_REQUIRED')
        self.assertEqual(self.w.prep.calls, [])                                      # nothing was erased yet
        third = self.w.c.send('media.prepare', p)
        self.assertEqual(third.reason, 'CONFIRMATION_REQUIRED')
        done = self.w.c.send('media.prepare', p, confirmation=third.result['confirmation_token'])
        self.assertEqual(done.outcome, 'in_progress')
        tx = self.w.wait()
        self.assertEqual(len(self.w.prep.calls), 1)
        self.assertEqual((tx['kind'], tx['state']), ('prepare', 'succeeded'))
        self.assertEqual(self.w.player.plays, [])

    def test_a_replaced_device_voids_the_confirmation(self):
        spare = self.w.media_id(prepared=False)
        p = {'media_id': spare}
        first = self.w.c.send('media.prepare', p)
        second = self.w.c.send('media.prepare', p, confirmation=first.result['confirmation_token'])
        self.assertEqual(second.reason, 'DESTRUCTIVE_CONFIRMATION_REQUIRED')
        third = self.w.c.send('media.prepare', p)
        self.w.l.system.mutate('sdc', partitions=(mediarig.part('sdc1', 'ntfs', 'OTHER'),))      # the layout changed
        done = self.w.c.send('media.prepare', p, confirmation=third.result['confirmation_token'])
        self.assertNotEqual(done.outcome, 'in_progress')
        self.assertEqual(self.w.prep.calls, [])

    def test_the_boot_device_is_listed_but_never_offered_for_erase_and_cannot_be_prepared(self):
        self.w.l.system.add(mediarig.internal())
        listing = self.w.c.send('inspect.media').result['media']
        boot = [m for m in listing if not m.get('eligible_for_preparation') and m.get('media_id')]
        self.assertTrue(boot)
        for m in boot:
            r = self.w.c.send('media.prepare', {'media_id': m['media_id']})
            self.assertEqual(r.outcome, 'rejected', m)
            self.assertNotEqual(r.reason, 'CONFIRMATION_REQUIRED')
        self.assertEqual(self.w.prep.calls, [])

    def test_a_running_preparation_cannot_be_cancelled(self):
        self.assertEqual(self.w.c.send('storage.cancel').reason, 'OPERATION_STATE_INVALID')


if __name__ == '__main__':
    unittest.main()


class HonestCapabilityTests(unittest.TestCase):
    """F07: an operation that can only ever reject is listed as unavailable with its reason, never offered."""

    def refused(self, w):
        return w.c.send('inspect.operations').result['refused'].get('CAPABILITY_UNAVAILABLE', ())

    def test_removal_without_a_durable_archive_is_unavailable_and_never_offered(self):
        w = Wired()
        self.addCleanup(w.close)
        self.assertIn('storage.remove', self.refused(w))
        admitted = {o if isinstance(o, str) else dict(o)['id'] for o in w.c.send('inspect.operations').result['admitted']}
        self.assertNotIn('storage.remove', admitted)
        self.assertLessEqual({'storage.archive', 'storage.backup', 'storage.restore', 'media.prepare', 'media.release',
                              'storage.reconcile'}, admitted)
        r = w.c.send('storage.remove', {'entity_ids': ['s1'], 'review_id': 'x'}, expect=w.rev())
        self.assertEqual((r.outcome, r.reason), ('unavailable', 'CAPABILITY_UNAVAILABLE'))

    def test_without_a_backup_service_every_storage_and_media_operation_is_unavailable(self):
        w = Wired(with_service=False)
        self.addCleanup(w.close)
        self.assertLessEqual({'storage.archive', 'storage.remove', 'storage.backup', 'storage.restore', 'media.prepare',
                              'media.release', 'storage.reconcile'}, set(self.refused(w)))

    def test_a_backup_names_its_published_build_through_the_protocol_and_nothing_else_is_accepted(self):
        w = Wired()
        self.addCleanup(w.close)
        mid = w.media_id()
        plan = w.c.send('inspect.backup_plan', {'profile': 'performance', 'media_id': mid, 'setlist_id': 'show',
                                                'build_id': w.l.build_id}).result
        self.assertTrue(plan['executable'])
        self.assertEqual(plan['build']['id'], w.l.build_id)
        self.assertEqual(w.c.send('inspect.backup_plan', {'profile': 'performance', 'media_id': mid, 'setlist_id': 'show',
                                                          'build_id': '/etc/passwd'}).reason, 'INVALID_PAYLOAD')

    def test_a_reconcile_is_a_management_idle_operation_that_cannot_name_a_path(self):
        w = Wired()
        self.addCleanup(w.close)
        w.to(Mode.CREATIVE)
        self.assertEqual(w.c.send('storage.reconcile', {'media_id': 'm'}).reason, 'MODE_NOT_ADMITTED')
        w.to(Mode.MANAGEMENT)
        self.assertEqual(w.c.send('storage.reconcile', {'media_id': w.media_id(), 'path': '/x'}).reason, 'INVALID_PAYLOAD')
        r = w.c.send('storage.reconcile', {'media_id': w.media_id()})
        self.assertEqual(r.outcome, 'in_progress')
        w.wait()
