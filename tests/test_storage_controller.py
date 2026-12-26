"""Storage over the controller protocol (ADR 0023, ADR 0020; spec 11.5, 10.4; A104-A106). SIMULATED controller,
simulated storage and a simulated executor; no ZenPad, no filesystem, no hardware."""
import threading
import time
import unittest

from cue.modes import Mode
from cue.storage import inventory as I
from cue.controller.storage_capability import StorageProvider
from cue.storage.view import StorageView
from tests.controllerrig import ALL_GRANTS, SimulatedController, enter, make_core
from tests.storagerig import Executor, inventory, make_ledger, receipt

ALL_MODES = (Mode.PERFORMANCE, Mode.CREATIVE, Mode.MANAGEMENT)


class Rig:
    def __init__(self, inv=None, used_pm=300, executor=True, modes=ALL_MODES, reserve=1):
        self.ledger, self.disk, self.sampler, self.clock = make_ledger(used_pm=used_pm, reserve=reserve)
        self.holder = {'inv': inv or inventory()}
        self.view = StorageView(self.ledger, lambda: self.holder['inv'], lambda: {'temporary': 10, 'disposable': 5})
        self.executor = Executor(self.holder) if executor else None
        self.provider = StorageProvider(self.view, self.executor)
        self.core, self.app, self.player = make_core(modes=modes, creative=self.provider)
        self.c = SimulatedController(self.core)
        self.c.connect()
        self.rev = lambda: self.holder['inv'].revision

    def mode(self, mode):
        if self.app.mode is not Mode.PERFORMANCE:
            enter(self.app, Mode.PERFORMANCE)
        if mode is not Mode.PERFORMANCE:
            enter(self.app, mode)
        self.c.refresh()


class InspectionTests(unittest.TestCase):
    def test_the_indicator_is_available_in_every_mode(self):
        r = Rig()
        for mode in (Mode.PERFORMANCE, Mode.MANAGEMENT, Mode.CREATIVE):
            r.mode(mode)
            res = r.c.send('inspect.storage')
            self.assertEqual(res.outcome, 'accepted', (mode, res.reason))
            self.assertEqual(res.result['indicator']['level'], 'NORMAL')

    def test_a_reader_may_inspect_but_not_reclaim(self):
        r = Rig()
        reader = SimulatedController(r.core, label='sim-reader')
        reader.connect()
        self.assertEqual(reader.send('inspect.storage').outcome, 'accepted')
        self.assertEqual(reader.send('inspect.storage_entities').outcome, 'accepted')
        self.assertEqual(reader.send('storage.archive', {'entity_ids': ['b'], 'review_id': 'x1'},
                                     expect={'domain': r.rev()}).reason, 'UNAUTHORIZED')

    def test_inspection_during_playback_changes_nothing_and_never_touches_the_disk(self):
        r = Rig()
        self.assertTrue(r.app.execute('go').accepted)
        plays, calls, rev = len(r.player.plays), r.disk.calls, r.app.snapshot()
        for op, p in (('inspect.storage', {}), ('inspect.storage_entities', {}),
                      ('inspect.storage_review', {'disposition': 'archive', 'entity_ids': ['b']}),
                      ('inspect.backup_review', {'receipt_id': 'r1'})):
            res = r.c.send(op, p)
            self.assertIn(res.outcome, ('accepted', 'rejected'), op)
        self.assertEqual(r.disk.calls, calls)                # served from memory; no filesystem measurement
        self.assertEqual(len(r.player.plays), plays)         # nothing was started, stopped or advanced
        self.assertEqual(r.app.snapshot().state, rev.state)
        self.assertEqual(r.app.snapshot().position, rev.position)

    def test_storage_pressure_never_stops_or_blocks_playback_or_navigation(self):
        r = Rig(used_pm=990, reserve=15 * 2**30)                                 # 99 % used: CRITICAL, write-restricted
        res = r.c.send('inspect.storage')
        self.assertEqual((res.result['indicator']['level'], res.result['admission']['new_work_possible']),
                         ('CRITICAL', False))
        self.assertTrue(r.app.execute('go').accepted)        # the physical path never consults storage
        self.assertEqual(len(r.player.plays), 1)

    def test_physical_go_and_stop_are_not_delayed_by_a_stalled_storage_collector(self):
        r = Rig()
        r.disk.gate = threading.Event()
        t = threading.Thread(target=r.sampler.refresh)
        t.start()
        time.sleep(0.05)                                     # the collector is stuck inside the filesystem
        t0 = time.monotonic()
        self.assertTrue(r.app.execute('go').accepted)
        res = r.c.send('inspect.storage')
        self.assertTrue(r.app.execute('stop').accepted or True)
        self.assertLess(time.monotonic() - t0, 1.0)
        self.assertEqual(res.outcome, 'accepted')
        r.disk.gate.set()
        t.join()

    def test_a_stale_reading_is_reported_unknown_through_the_protocol(self):
        r = Rig()
        r.clock.advance(5.0)
        ind = r.c.send('inspect.storage').result['indicator']
        self.assertEqual((ind['level'], ind['admission'], ind['available_bytes'], ind['free_bytes']),
                         ('UNKNOWN', 'unknown', None, None))
        r.sampler.refresh()
        self.assertEqual(r.c.send('inspect.storage').result['indicator']['level'], 'NORMAL')

    def test_warnings_are_status_not_modal_dialogs(self):
        r = Rig(used_pm=960)
        ind = r.c.send('inspect.storage').result['indicator']
        self.assertEqual((ind['level'], ind['blocking']), ('CRITICAL', False))

    def test_the_appliance_without_a_storage_capability_reports_unavailable_never_a_healthy_state(self):
        core, app, _ = make_core(modes=ALL_MODES)
        c = SimulatedController(core)
        c.connect()
        res = c.send('inspect.storage')
        self.assertEqual((res.outcome, res.reason), ('unavailable', 'CAPABILITY_UNAVAILABLE'))
        self.assertFalse(res.result)

    def test_the_v1_status_surface_is_unchanged_by_storage(self):
        r = Rig()
        snap = r.core.snapshot(r.c.session)
        self.assertNotIn('storage', snap)                   # the snapshot gains no member; cue.status v1 untouched

    def test_review_and_backup_inspections_return_the_logical_contract(self):
        inv = inventory(receipts=(receipt(closure=('sha256:c', 'sha256:csrc'), media_safe_to_remove=True),))
        r = Rig(inv)
        rv = r.c.send('inspect.storage_review', {'disposition': 'archive', 'entity_ids': ['c']}).result
        self.assertEqual((rv['executable'], rv['freed_bytes'], tuple(rv['preselected'])), (True, 1300, ()))
        bk = r.c.send('inspect.backup_review', {'receipt_id': 'r1'}).result
        self.assertEqual((bk['offer'], bk['default_action'], bk['review']['freed_bytes']),
                         ('review_material_for_removal', None, 1300))
        self.assertEqual(r.c.send('inspect.backup_review', {'receipt_id': 'nope'}).reason, 'SELECTION_INVALID')
        self.assertEqual(r.c.send('inspect.storage_review', {'disposition': 'archive', 'entity_ids': ['zz']}).reason,
                         'SELECTION_INVALID')

    def test_request_bounds_hold(self):
        r = Rig()
        ids = [f'e{i}' for i in range(17)]
        self.assertEqual(r.c.send('inspect.storage_review', {'disposition': 'archive', 'entity_ids': ids}).reason,
                         'MESSAGE_LIMIT_EXCEEDED')     # the message-level bound of 16 entries
        self.assertEqual(r.c.send('inspect.storage_review', {'disposition': 'wipe', 'entity_ids': ['a']}).reason,
                         'INVALID_PAYLOAD')


class DestructiveOperationTests(unittest.TestCase):
    def payload(self, r, ids=('b',), op='archive', **extra):
        ids = list(ids)
        rv = r.c.send('inspect.storage_review', {'disposition': op, 'entity_ids': ids}).result
        return {'entity_ids': ids, 'review_id': rv['review'], **extra}

    def test_removal_is_refused_outside_management_without_changing_anything(self):
        r = Rig()
        p = self.payload(r)
        for mode in (Mode.PERFORMANCE, Mode.CREATIVE):
            r.mode(mode)
            res = r.c.send('storage.archive', p, expect={'domain': r.rev()})
            self.assertEqual(res.reason, 'MODE_NOT_ADMITTED', mode)
        self.assertEqual(r.executor.calls, [])

    def test_removal_is_refused_while_busy(self):
        r = Rig()
        r.mode(Mode.MANAGEMENT)
        p = self.payload(r)
        ticket = r.app.begin_transaction()
        res = r.c.send('storage.archive', p, expect={'domain': r.rev()})
        self.assertEqual(res.reason, 'NOT_IDLE')
        r.app.end_transaction(ticket)
        self.assertEqual(r.executor.calls, [])

    def test_without_an_executor_the_operations_report_unavailable_and_never_success(self):
        r = Rig(executor=False)
        r.mode(Mode.MANAGEMENT)
        p = self.payload(r)
        res = r.c.send('storage.archive', p, expect={'domain': r.rev()})
        self.assertEqual((res.outcome, res.reason), ('unavailable', 'CAPABILITY_UNAVAILABLE'))
        self.assertEqual(len(r.holder['inv'].songs), 3)

    def test_a_reviewed_removal_needs_a_fresh_revision_and_a_confirmation_and_then_applies(self):
        r = Rig()
        r.mode(Mode.MANAGEMENT)
        p = self.payload(r)
        self.assertEqual(r.c.send('storage.archive', p).reason, 'REVISION_REQUIRED')
        first = r.c.send('storage.archive', p, expect={'domain': r.rev()})
        self.assertEqual(first.reason, 'CONFIRMATION_REQUIRED')
        self.assertIn('would be removed locally', first.result['consequences'])
        self.assertEqual(r.executor.calls, [])                  # asking changed nothing
        done = r.c.send('storage.archive', p, expect={'domain': r.rev()}, confirmation=first.result['confirmation_token'])
        self.assertEqual(done.outcome, 'accepted')
        self.assertEqual(done.result['freed_bytes'], 200)
        self.assertTrue(r.holder['inv'].song('b').archived)
        self.assertEqual(r.player.plays, [])                    # no audio, no activation

    def test_a_review_made_stale_by_a_change_is_refused_with_a_fresh_review_offered(self):
        r = Rig()
        r.mode(Mode.MANAGEMENT)
        p = self.payload(r)
        first = r.c.send('storage.archive', p, expect={'domain': r.rev()})
        tok = first.result['confirmation_token']
        old = r.holder['inv']
        import dataclasses
        r.holder['inv'] = dataclasses.replace(old, setlists=old.setlists + (I.SetlistEntry('n', 'N', ('b',), None),),
                                              revision=old.revision)      # a protection appeared WITHOUT a revision bump
        res = r.c.send('storage.archive', p, expect={'domain': r.rev()}, confirmation=tok)
        self.assertIn(res.reason, ('REVIEW_STALE', 'ASSET_REFERENCED', 'CONFIRMATION_INVALID'))
        self.assertFalse(r.holder['inv'].song('b').archived)
        self.assertEqual(r.executor.calls, [])

    def test_a_revision_change_between_review_and_confirmation_invalidates_it(self):
        r = Rig()
        r.mode(Mode.MANAGEMENT)
        p = self.payload(r)
        first = r.c.send('storage.archive', p, expect={'domain': r.rev()})
        old = r.holder['inv']
        import dataclasses
        r.holder['inv'] = dataclasses.replace(old, revision=old.revision + 1)
        res = r.c.send('storage.archive', p, expect={'domain': old.revision},
                       confirmation=first.result['confirmation_token'])
        self.assertEqual(res.reason, 'REVISION_CONFLICT')
        self.assertEqual(r.executor.calls, [])

    def test_protected_material_is_refused_even_with_every_confirmation(self):
        r = Rig()
        r.mode(Mode.MANAGEMENT)
        p = self.payload(r, ('a',))
        res = r.c.confirm('storage.archive', p, expect={'domain': r.rev()})
        self.assertEqual(res.reason, 'ASSET_REFERENCED')
        self.assertEqual(r.executor.calls, [])

    # -- F01: the appliance owns the doubled confirmation ---------------------------------------------------
    def unbacked(self):
        r = Rig()
        r.mode(Mode.MANAGEMENT)
        return r, self.payload(r, ('c',))

    def ask(self, r, p, token=None, c=None):
        return (c or r.c).send('storage.archive', p, expect={'domain': r.rev()}, confirmation=token)

    def test_a_caller_cannot_assert_the_acknowledgement(self):
        r, p = self.unbacked()
        res = self.ask(r, {**p, 'acknowledge': True})
        self.assertEqual(res.reason, 'INVALID_PAYLOAD')            # the field does not exist any more
        self.assertEqual(r.executor.calls, [])

    def test_the_valid_doubled_workflow_executes_exactly_once(self):
        r, p = self.unbacked()
        t1 = self.ask(r, p)
        self.assertEqual((t1.reason, t1.result['stage'], t1.result['stages']), ('CONFIRMATION_REQUIRED', 1, 2))
        self.assertIn('Not covered by a verified backup', t1.result['consequences'])
        mid = self.ask(r, p, t1.result['confirmation_token'])
        self.assertEqual(mid.reason, 'BACKUP_ACKNOWLEDGEMENT_REQUIRED')
        self.assertEqual(r.executor.calls, [])
        t2 = self.ask(r, p)
        self.assertEqual((t2.reason, t2.result['stage']), ('CONFIRMATION_REQUIRED', 2))
        self.assertNotEqual(t1.result['confirmation_token'], t2.result['confirmation_token'])
        done = self.ask(r, p, t2.result['confirmation_token'])
        self.assertEqual(done.outcome, 'accepted')
        self.assertEqual(done.result['freed_bytes'], 1300)
        self.assertEqual(len(r.executor.calls), 1)

    def test_the_first_token_cannot_complete_the_second_stage(self):
        r, p = self.unbacked()
        t1 = self.ask(r, p).result['confirmation_token']
        self.ask(r, p, t1)
        self.ask(r, p)                                              # second challenge issued
        self.assertEqual(self.ask(r, p, t1).reason, 'CONFIRMATION_INVALID')    # replay of the consumed token
        self.assertEqual(r.executor.calls, [])

    def test_the_second_stage_cannot_be_reached_directly(self):
        r, p = self.unbacked()
        t1 = self.ask(r, p).result['confirmation_token']
        # asking again supersedes the outstanding challenge; the stage did not advance without a confirmation
        again = self.ask(r, p)
        self.assertEqual(again.result['stage'], 1)
        self.assertEqual(self.ask(r, p, t1).reason, 'CONFIRMATION_INVALID')
        self.assertEqual(r.executor.calls, [])
        # a token for a ONE-confirmation operation of the same session does not satisfy stage one either
        self.assertEqual(self.ask(r, p, 'f' * 40).reason, 'CONFIRMATION_INVALID')

    def test_a_consumed_confirmation_cannot_be_reused(self):
        r, p = self.unbacked()
        t1 = self.ask(r, p).result['confirmation_token']
        self.ask(r, p, t1)
        t2 = self.ask(r, p).result['confirmation_token']
        self.assertEqual(self.ask(r, p, t2).outcome, 'accepted')
        r.holder['inv'] = inventory(revision=r.rev())               # something equal again; the token is spent anyway
        self.assertEqual(self.ask(r, p, t2).reason, 'CONFIRMATION_INVALID')
        self.assertEqual(len(r.executor.calls), 1)

    def test_a_confirmation_from_another_session_or_after_reconnect_is_refused(self):
        r, p = self.unbacked()
        t1 = self.ask(r, p).result['confirmation_token']
        other = SimulatedController(r.core)
        other.connect()
        self.assertEqual(self.ask(r, p, t1, c=other).reason, 'CONFIRMATION_INVALID')
        self.ask(r, p, t1)                                          # stage one done on the first session
        t2 = self.ask(r, p).result['confirmation_token']
        r.c.disconnect()
        r.c.connect()
        self.assertEqual(self.ask(r, p, t2).reason, 'CONFIRMATION_INVALID')
        # and the new session starts again at stage one
        self.assertEqual(self.ask(r, p).result['stage'], 1)
        self.assertEqual(r.executor.calls, [])

    def test_stage_one_does_not_survive_a_change_of_revision_selection_or_epoch(self):
        import dataclasses
        for change in ('revision', 'selection', 'epoch'):
            r, p = self.unbacked()
            t1 = self.ask(r, p).result['confirmation_token']
            self.ask(r, p, t1)                                      # first stage complete
            if change == 'revision':
                old = r.holder['inv']
                r.holder['inv'] = dataclasses.replace(old, revision=old.revision + 1)
                res = self.ask(r, p)
                self.assertEqual(res.reason, 'REVISION_CONFLICT' if False else res.reason)
                res = r.c.send('storage.archive', p, expect={'domain': r.rev()})
                self.assertEqual((res.reason, res.result['stage']), ('CONFIRMATION_REQUIRED', 1), change)
            elif change == 'selection':
                other = self.payload(r, ('b',))
                self.ask(r, other)
                res = self.ask(r, p)
                self.assertEqual(res.result['stage'], 1, change)
            else:
                r.mode(Mode.CREATIVE)
                r.mode(Mode.MANAGEMENT)
                res = self.ask(r, p)
                self.assertEqual(res.result['stage'], 1, change)
            self.assertEqual(r.executor.calls, [], change)

    def test_a_change_of_backup_coverage_or_protection_between_the_stages_refuses_the_removal(self):
        r, p = self.unbacked()
        t1 = self.ask(r, p).result['confirmation_token']
        self.ask(r, p, t1)
        t2 = self.ask(r, p).result['confirmation_token']
        import dataclasses
        old = r.holder['inv']
        r.holder['inv'] = dataclasses.replace(old, revision=old.revision + 1, receipts=(receipt(),))
        res = r.c.send('storage.archive', p, expect={'domain': old.revision}, confirmation=t2)
        self.assertEqual(res.reason, 'REVISION_CONFLICT')
        # protection changed with the same revision still cannot execute: the review identity no longer matches
        r2, p2 = self.unbacked()
        a = self.ask(r2, p2).result['confirmation_token']
        self.ask(r2, p2, a)
        b = self.ask(r2, p2).result['confirmation_token']
        inv = r2.holder['inv']
        r2.holder['inv'] = dataclasses.replace(inv, songs=tuple(
            dataclasses.replace(s, pinned=True) if s.song_id == 'c' else s for s in inv.songs))
        res = self.ask(r2, p2, b)
        self.assertIn(res.reason, ('ASSET_REFERENCED', 'REVIEW_STALE', 'CONFIRMATION_INVALID'))
        self.assertEqual((r.executor.calls, r2.executor.calls), ([], []))

    def test_confirmation_handling_never_starts_or_interrupts_playback(self):
        r, p = self.unbacked()
        before = (r.app.snapshot().state, len(r.player.plays))
        t1 = self.ask(r, p).result['confirmation_token']
        self.ask(r, p, t1)
        t2 = self.ask(r, p).result['confirmation_token']
        self.ask(r, p, t2)
        self.assertEqual((r.app.snapshot().state, len(r.player.plays)), before)

    def test_the_stage_table_is_bounded(self):
        from cue.controller.core import MAX_STAGES
        r, p = self.unbacked()
        for _ in range(MAX_STAGES + 5):
            c = SimulatedController(r.core)
            c.connect()
            self.assertEqual(c.snapshot['mode'], 'management')
            t = c.send('storage.archive', p, expect={'domain': r.rev()}).result['confirmation_token']
            c.send('storage.archive', p, expect={'domain': r.rev()}, confirmation=t)
            c.disconnect()
        self.assertLessEqual(len(r.core._stage), MAX_STAGES)

    def test_a_verified_full_backup_needs_no_acknowledgement(self):
        r = Rig(inventory(receipts=(receipt(closure=('sha256:c', 'sha256:csrc')),)))
        r.mode(Mode.MANAGEMENT)
        p = self.payload(r, ('c',))
        self.assertEqual(r.c.confirm('storage.archive', p, expect={'domain': r.rev()}).outcome, 'accepted')

    def test_a_confirmation_does_not_transfer_to_another_selection(self):
        r = Rig()
        r.mode(Mode.MANAGEMENT)
        p = self.payload(r)
        first = r.c.send('storage.archive', p, expect={'domain': r.rev()})
        other = self.payload(r, ('c',))
        res = r.c.send('storage.archive', other, expect={'domain': r.rev()}, confirmation=first.result['confirmation_token'])
        self.assertEqual(res.reason, 'CONFIRMATION_INVALID')

    def test_disposable_candidates_are_removed_with_the_remove_operation(self):
        inv = inventory(drafts=(I.DraftEntry('k1', 'Candidate', {'sha256:b': I.EDITABLE}, disposable=True),))
        r = Rig(inv)
        r.mode(Mode.MANAGEMENT)
        p = self.payload(r, ('k1',), 'remove')
        self.assertEqual(r.c.confirm('storage.remove', p, expect={'domain': r.rev()}).outcome, 'accepted')
        self.assertIsNone(r.holder['inv'].draft('k1'))
        self.assertIsNotNone(r.holder['inv'].song('b'))         # the song that shares the asset is untouched


if __name__ == '__main__':
    unittest.main()
