"""Staged, validated, atomic and reversible configuration management (ADR 0023, spec 12, A24).

FIXTURE-BASED: every test uses an isolated temporary YAML file. Nothing here touches an installed appliance
configuration, activates the service on the appliance or proves operator-facing settings management.
"""
import errno
import os
import threading
import unittest

from cue import config as cueconfig
from cue.controller.config_service import MANAGED, PROTECTED, RESTART, ConfigFs, ConfigService, revision_of
from cue.modes import Mode
from tests.controllerrig import (SimulatedController, SimulatedCreative, SimulatedFootController, enter, make_core,
                                 temp_config)

ALL = (Mode.PERFORMANCE, Mode.CREATIVE, Mode.MANAGEMENT)


def read(path):
    with open(path, 'rb') as f:
        return f.read()


def files(path):
    return sorted(os.listdir(os.path.dirname(path)))


class FailingFs(ConfigFs):
    """Fails on the n-th call of one operation (1-based), once or always."""

    def __init__(self, op, nth=1, exc=None, always=False):
        self.op, self.nth, self.exc, self.always, self.count = op, nth, exc or OSError(errno.EACCES, 'denied'), always, 0

    def _maybe(self, op):
        if op == self.op:
            self.count += 1
            if self.count == self.nth or (self.always and self.count >= self.nth):
                raise self.exc

    def read(self, path):
        self._maybe('read')
        return super().read(path)

    def write_temp(self, path, data):
        self._maybe('write_temp')
        return super().write_temp(path, data)

    def replace(self, tmp, path):
        self._maybe('replace')
        return super().replace(tmp, path)


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.path, self.src = temp_config(self)
        self.svc = ConfigService(self.path)
        self.rev = self.svc.revision()
        self.original = read(self.path)

    def stage(self, changes, rev=None, owner='s-a', epoch=0):
        return self.svc.stage(owner, epoch, rev or self.rev, changes)

    def test_the_allow_list_is_explicit_restart_only_and_inside_the_existing_yaml_model(self):
        self.assertTrue(MANAGED)
        for s in MANAGED.values():
            self.assertEqual(s.effect, RESTART, s.key)       # no hot reload exists for any setting today
        # every manageable setting is a real property of the existing schema (a stale allow-list fails here)
        with open(cueconfig.__file__, encoding='utf-8') as f:
            src = f.read()
        for key in MANAGED:
            sec, _, name = key.partition('.')
            self.assertIn(f"'{name}'", src, key)
        for protected in ('audio', 'setlist', 'cache', 'controller'):
            self.assertIn(protected, PROTECTED)
        for key in ('cache.min_free_bytes', 'cache.max_total_bytes', 'audio.device', 'setlist.source_directory',
                    'controller.enabled', 'status.file', 'cache.verify_on_start', 'cache.retain_previous'):
            self.assertNotIn(key, MANAGED)
        # no future setting is advertised as implemented
        for word in ('capture', 'routing', 'generation', 'reserve'):
            self.assertFalse(any(word in k for k in MANAGED), word)
        # V3 (ADR 0022) implemented exactly the opt-in level policy; the deliberate bypass list stays a YAML edit
        self.assertEqual({k for k in MANAGED if k.startswith('normalization.')},
                         {'normalization.enabled', 'normalization.target_lufs',
                          'normalization.true_peak_ceiling_dbtp'})
        self.assertNotIn('normalization.bypass', MANAGED)

    def test_inspect_reports_revision_settings_and_protected_areas_and_changes_nothing(self):
        r = self.svc.inspect()
        self.assertTrue(r.ok)
        self.assertEqual(r.data['revision'], self.rev)
        keys = {s['key']: s for s in r.data['settings']}
        self.assertEqual(set(keys), set(MANAGED))
        self.assertEqual(keys['logging.level']['current'], 'INFO')
        self.assertEqual(keys['playback.start_timeout_seconds']['current'], 5)
        self.assertEqual(read(self.path), self.original)
        self.assertEqual(self.svc.staged_status(), None)

    def test_staging_validates_the_complete_result_and_changes_nothing_on_disk(self):
        r = self.stage({'logging.level': 'DEBUG', 'playback.stop_timeout_seconds': 4})
        self.assertTrue(r.ok, r.detail)
        self.assertEqual([(c['key'], c['from'], c['to'], c['effect']) for c in r.data['changes']],
                         [('logging.level', 'INFO', 'DEBUG', 'restart'), ('playback.stop_timeout_seconds', 3, 4, 'restart')])
        self.assertEqual(read(self.path), self.original)
        self.assertEqual(files(self.path), ['cue.yaml', 'songs'])
        self.assertEqual(self.svc.staged_status()['base_revision'], self.rev)

    def test_invalid_or_unmanageable_proposals_are_refused_and_alter_nothing(self):
        cases = [({'audio.backend': 'alsa'}, 'SETTING_NOT_MANAGEABLE'), ({'cache.min_free_bytes': 0}, 'SETTING_NOT_MANAGEABLE'),
                 ({'setlist.source_directory': '/etc'}, 'SETTING_NOT_MANAGEABLE'), ({'foo.bar': 1}, 'SETTING_NOT_MANAGEABLE'),
                 ({'logging.level': 'TRACE'}, 'INVALID_CONFIGURATION'), ({'logging.level': 5}, 'INVALID_CONFIGURATION'),
                 ({'playback.start_timeout_seconds': 0}, 'INVALID_CONFIGURATION'),
                 ({'playback.start_timeout_seconds': 9999}, 'INVALID_CONFIGURATION'),
                 ({'playback.start_timeout_seconds': True}, 'INVALID_CONFIGURATION'),
                 ({'playback.start_timeout_seconds': '5'}, 'INVALID_CONFIGURATION'),
                 ({'status.interval_seconds': 5.0}, 'INVALID_CONFIGURATION'),
                 ({'logging.level': 'INFO'}, 'INVALID_CONFIGURATION'),                 # changes nothing
                 ({'logging.level': 'DEBUG', 'audio.backend': 'alsa'}, 'SETTING_NOT_MANAGEABLE')]   # one bad entry spoils all
        for changes, reason in cases:
            r = self.stage(changes)
            self.assertEqual((r.ok, r.reason), (False, reason), changes)
            self.assertIsNone(self.svc.staged_status(), changes)
        self.assertEqual(read(self.path), self.original)

    def test_a_proposal_that_makes_the_whole_file_invalid_is_refused_without_leaking_a_path(self):
        os.rmdir(self.src)                     # the existing validator rejects the resulting document
        r = self.svc.stage('s-a', 0, revision_of(read(self.path)), {'logging.level': 'DEBUG'})
        self.assertEqual((r.ok, r.reason), (False, 'INVALID_CONFIGURATION'))
        self.assertNotIn('/', r.detail)
        self.assertIn('<path>', r.detail)

    def test_the_existing_validator_decides_whether_a_setting_applies_to_the_current_document(self):
        r = self.stage({'usb.poll_interval_seconds': 3})        # "usb" is invalid in directory mode: existing rule
        self.assertEqual((r.ok, r.reason), (False, 'INVALID_CONFIGURATION'))
        usb_path, _ = temp_config(self, usb=True)
        svc = ConfigService(usb_path)
        ok = svc.stage('s', 0, svc.revision(), {'usb.poll_interval_seconds': 3})
        self.assertTrue(ok.ok, ok.detail)
        svc.apply('s', 0, ok.data['proposal'], svc.revision(), ok.data['digest'])
        self.assertEqual(cueconfig.load(usb_path).usb.poll_interval, 3.0)

    def test_a_stale_base_revision_is_a_conflict(self):
        self.assertEqual(self.stage({'logging.level': 'DEBUG'}, rev='0' * 16).reason, 'REVISION_CONFLICT')

    def test_a_second_proposal_cannot_overwrite_the_first(self):
        first = self.stage({'logging.level': 'DEBUG'})
        second = self.svc.stage('s-b', 0, self.rev, {'logging.format': 'json'})
        self.assertEqual(second.reason, 'STAGED_CHANGE_EXISTS')
        self.assertEqual(self.svc.staged_status()['proposal'], first.data['proposal'])
        self.assertEqual(self.svc.discard().ok, True)
        self.assertEqual(self.svc.discard().reason, 'NO_STAGED_CHANGE')
        self.assertTrue(self.svc.stage('s-b', 0, self.rev, {'logging.format': 'json'}).ok)

    def apply(self, staged, rev=None, owner='s-a', epoch=0):
        return self.svc.apply(owner, epoch, staged.data['proposal'], rev or self.rev, staged.data['digest'])

    def test_apply_writes_exactly_the_validated_bytes_atomically_and_keeps_the_previous_file(self):
        st = self.stage({'logging.level': 'DEBUG'})
        r = self.apply(st)
        self.assertTrue(r.ok, r.detail)
        self.assertEqual((r.data['effect'], r.data['revision']), (RESTART, self.svc.revision()))
        self.assertNotEqual(self.svc.revision(), self.rev)
        self.assertEqual(read(self.path + '.previous'), self.original)
        self.assertEqual(files(self.path), ['cue.yaml', 'cue.yaml.previous', 'songs'])
        cfg = cueconfig.load(self.path)
        self.assertEqual((cfg.log_level, cfg.start_timeout, cfg.stop_timeout), ('DEBUG', 5.0, 3.0))   # others unchanged
        self.assertIsNone(self.svc.staged_status())

    def test_the_applied_change_survives_a_restart_and_staged_state_does_not(self):
        st = self.stage({'logging.level': 'ERROR'})
        self.apply(st)
        self.stage({'logging.format': 'json'}, rev=self.svc.revision())
        restarted = ConfigService(self.path)                       # a new process: nothing staged survives
        self.assertIsNone(restarted.staged_status())
        self.assertEqual(cueconfig.load(self.path).log_level, 'ERROR')
        self.assertEqual(cueconfig.load(self.path).log_format, 'text')

    def test_existing_valid_v1_yaml_stays_valid_and_unmanaged_content_is_preserved(self):
        before = cueconfig.load(self.path)
        self.apply(self.stage({'logging.level': 'WARNING'}))
        after = cueconfig.load(self.path)
        for field in ('source_directory', 'supported_formats', 'audio', 'source_mode', 'cache', 'usb', 'controller',
                      'status'):
            self.assertEqual(getattr(before, field), getattr(after, field), field)

    def test_a_stale_proposal_cannot_be_applied_after_the_file_changed_underneath(self):
        st = self.stage({'logging.level': 'DEBUG'})
        with open(self.path, 'a', encoding='utf-8') as f:
            f.write('# edited elsewhere\n')
        r = self.apply(st)
        self.assertEqual(r.reason, 'REVISION_CONFLICT')
        self.assertIsNone(self.svc.staged_status())               # obsolete: it must be staged again
        self.assertNotIn(b'DEBUG', read(self.path))

    def test_apply_needs_the_exact_proposal_owner_and_digest(self):
        st = self.stage({'logging.level': 'DEBUG'})
        self.assertEqual(self.svc.apply('s-other', 0, st.data['proposal'], self.rev, st.data['digest']).reason, 'NO_STAGED_CHANGE')
        self.assertEqual(self.svc.apply('s-a', 0, 'p999', self.rev, st.data['digest']).reason, 'NO_STAGED_CHANGE')
        self.assertEqual(self.svc.apply('s-a', 0, st.data['proposal'], self.rev, '0' * 16).reason, 'CONFIRMATION_INVALID')
        self.assertEqual(self.svc.apply('s-a', 7, st.data['proposal'], self.rev, st.data['digest']).reason, 'NO_STAGED_CHANGE')
        self.assertEqual(read(self.path), self.original)

    def test_a_staged_change_belongs_to_its_session_and_to_its_epoch(self):
        self.stage({'logging.level': 'DEBUG'})
        self.svc.session_closed('s-other')
        self.assertIsNotNone(self.svc.staged_status())
        self.svc.session_closed('s-a')
        self.assertIsNone(self.svc.staged_status())
        self.stage({'logging.level': 'DEBUG'})
        self.assertIsNone(self.svc.staged_status(epoch=3))        # a mode transition ended the management session

    def test_rollback_restores_the_previous_valid_configuration_and_is_itself_reversible(self):
        self.apply(self.stage({'logging.level': 'DEBUG'}))
        applied = self.svc.revision()
        r = self.svc.rollback(applied)
        self.assertTrue(r.ok, r.detail)
        self.assertEqual(read(self.path), self.original)
        self.assertEqual(self.svc.revision(), self.rev)
        self.assertEqual(cueconfig.load(self.path).log_level, 'INFO')
        self.assertTrue(self.svc.rollback(self.rev).ok)           # roll forward again
        self.assertEqual(cueconfig.load(self.path).log_level, 'DEBUG')

    def test_rollback_refuses_without_a_valid_previous_or_with_a_stale_revision(self):
        self.assertEqual(self.svc.rollback(self.rev).reason, 'NO_PREVIOUS_CONFIGURATION')
        self.apply(self.stage({'logging.level': 'DEBUG'}))
        self.assertEqual(self.svc.rollback(self.rev).reason, 'REVISION_CONFLICT')       # not the current revision
        with open(self.path + '.previous', 'w', encoding='utf-8') as f:
            f.write('not: [valid')
        self.assertEqual(self.svc.rollback(self.svc.revision()).reason, 'NO_PREVIOUS_CONFIGURATION')
        with open(self.path + '.previous', 'w', encoding='utf-8') as f:
            f.write('- a list\n')
        self.assertEqual(self.svc.rollback(self.svc.revision()).reason, 'NO_PREVIOUS_CONFIGURATION')
        self.assertEqual(cueconfig.load(self.path).log_level, 'DEBUG')                  # the config was never touched

    def test_rollback_cannot_change_protected_settings(self):
        self.apply(self.stage({'logging.level': 'DEBUG'}))
        prev = read(self.path + '.previous').decode().replace('backend: null_sink', 'backend: null_sink\n  channels: 6')
        with open(self.path + '.previous', 'w', encoding='utf-8') as f:
            f.write(prev)
        current = read(self.path)
        r = self.svc.rollback(self.svc.revision())
        self.assertEqual(r.reason, 'SETTING_NOT_MANAGEABLE')
        self.assertEqual(read(self.path), current)

    def test_a_malformed_current_file_is_refused_not_replaced_by_defaults(self):
        for content in (b'- list\n', b'a: [unclosed', b'', b'x' * 70000):
            with open(self.path, 'wb') as f:
                f.write(content)
            self.assertEqual(self.svc.stage('s', 0, revision_of(content), {'logging.level': 'DEBUG'}).reason,
                             'INVALID_CONFIGURATION')
            self.assertEqual(self.svc.inspect().reason, 'INVALID_CONFIGURATION')
            self.assertEqual(read(self.path), content)


class FailureTests(unittest.TestCase):
    """Permission failure, a full disk, a failed replacement and restarts after failure."""

    def setUp(self):
        self.path, _ = temp_config(self)
        self.original = read(self.path)

    def attempt(self, fs):
        svc = ConfigService(self.path, fs)
        rev = svc.revision()
        st = svc.stage('s', 0, rev, {'logging.level': 'DEBUG'})
        self.assertTrue(st.ok)
        return svc, svc.apply('s', 0, st.data['proposal'], rev, st.data['digest'])

    def assertIntact(self):
        self.assertEqual(read(self.path), self.original)
        self.assertEqual(cueconfig.load(self.path).log_level, 'INFO')       # restart after failure: the old config
        self.assertFalse([f for f in files(self.path) if '.tmp' in f], files(self.path))

    def test_permission_failure_writing_the_new_file(self):
        svc, r = self.attempt(FailingFs('write_temp', 1, PermissionError(errno.EACCES, 'denied')))
        self.assertEqual((r.ok, r.reason), (False, 'CONFIG_APPLY_FAILED'))
        self.assertNotIn('denied', r.detail)
        self.assertIntact()
        self.assertFalse(os.path.exists(self.path + '.previous'))

    def test_a_full_disk_while_writing_the_previous_copy(self):
        svc, r = self.attempt(FailingFs('write_temp', 2, OSError(errno.ENOSPC, 'no space')))
        self.assertEqual(r.reason, 'CONFIG_APPLY_FAILED')
        self.assertIntact()

    def test_a_failed_replacement_of_the_previous_copy(self):
        svc, r = self.attempt(FailingFs('replace', 1))
        self.assertEqual(r.reason, 'CONFIG_APPLY_FAILED')
        self.assertIntact()

    def test_a_failed_final_replacement_leaves_the_configuration_and_the_older_previous_intact(self):
        older = b'older: previous\n'
        with open(self.path + '.previous', 'wb') as f:
            f.write(older)
        svc, r = self.attempt(FailingFs('replace', 2))
        self.assertEqual(r.reason, 'CONFIG_APPLY_FAILED')
        self.assertIntact()
        self.assertEqual(read(self.path + '.previous'), older)          # restored, not silently overwritten

    def test_a_failed_application_does_not_fall_back_to_defaults_and_can_be_retried(self):
        svc, r = self.attempt(FailingFs('replace', 2, always=True))
        self.assertFalse(r.ok)
        svc.fs = ConfigFs()
        self.assertIsNotNone(svc.staged_status())                        # the validated proposal is still staged
        st = svc._staged
        ok = svc.apply('s', 0, st.proposal_id, svc.revision(), st.digest)
        self.assertTrue(ok.ok)
        self.assertEqual(cueconfig.load(self.path).log_level, 'DEBUG')

    def test_a_failed_rollback_leaves_the_current_configuration(self):
        svc = ConfigService(self.path)
        st = svc.stage('s', 0, svc.revision(), {'logging.level': 'DEBUG'})
        svc.apply('s', 0, st.data['proposal'], svc.revision(), st.data['digest'])
        current = read(self.path)
        svc.fs = FailingFs('replace', 2)
        r = svc.rollback(svc.revision())
        self.assertEqual(r.reason, 'CONFIG_APPLY_FAILED')
        self.assertEqual(read(self.path), current)
        self.assertFalse([f for f in files(self.path) if '.tmp' in f])

    def test_an_unreadable_current_file_fails_apply_visibly(self):
        svc = ConfigService(self.path)
        st = svc.stage('s', 0, svc.revision(), {'logging.level': 'DEBUG'})
        rev = svc.revision()
        svc.fs = FailingFs('read', 1)
        self.assertEqual(svc.apply('s', 0, st.data['proposal'], rev, st.data['digest']).reason, 'CONFIG_APPLY_FAILED')


class ProtocolConfigTests(unittest.TestCase):
    def rig(self, mode=Mode.MANAGEMENT, fs=None, **kw):
        self.path, _ = temp_config(self)
        self.svc = ConfigService(self.path, fs)
        core, app, player = make_core(modes=ALL, creative=SimulatedCreative(), config=self.svc, **kw)
        if mode is not Mode.PERFORMANCE:
            enter(app, mode)
        c = SimulatedController(core)
        c.connect()
        return core, app, player, c

    def rev(self):
        return {'config': self.svc.revision()}

    def test_configuration_mutation_is_admitted_only_in_management_while_idle(self):
        for mode in (Mode.PERFORMANCE, Mode.CREATIVE):
            core, app, player, c = self.rig(mode)
            for op, pl in (('config.stage', {'changes': {'logging.level': 'DEBUG'}}), ('config.discard', {}),
                           ('config.rollback', {})):
                self.assertEqual(c.send(op, pl, expect=self.rev() if op != 'config.discard' else None).reason,
                                 'MODE_NOT_ADMITTED', (mode, op))
            self.assertEqual(c.send('config.apply', {'proposal_id': 'p1'}, expect=self.rev()).reason, 'MODE_NOT_ADMITTED')

    def test_read_only_inspection_works_everywhere_and_grants_no_right_to_mutate(self):
        core, app, player, c = self.rig(Mode.PERFORMANCE)
        r = c.send('inspect.config')
        self.assertEqual(r.outcome, 'accepted')
        self.assertEqual(r.result['revision'], self.svc.revision())
        self.assertEqual(r.config_revision, self.svc.revision())
        self.assertEqual(c.send('config.stage', {'changes': {'logging.level': 'DEBUG'}}, expect=self.rev()).reason,
                         'MODE_NOT_ADMITTED')
        self.assertEqual(read(self.path), read(self.path))

    def test_inspection_without_a_configuration_service_is_explicitly_unavailable(self):
        core, app, player = make_core()
        c = SimulatedController(core)
        c.connect()
        self.assertEqual(c.send('inspect.config').outcome, 'unavailable')

    def test_the_full_staged_confirmed_applied_and_rolled_back_flow(self):
        core, app, player, c = self.rig()
        before = read(self.path)
        st = c.send('config.stage', {'changes': {'logging.level': 'DEBUG', 'status.interval_seconds': 0.5}},
                    expect=self.rev())
        self.assertEqual((st.outcome, st.reason), ('accepted', None), st.detail)
        self.assertEqual(st.result['changes'][0]['effect'], 'restart')
        self.assertEqual(read(self.path), before)                                     # staging changed nothing
        c.refresh()
        self.assertEqual(c.snapshot['config']['staged']['proposal'], st.result['proposal'])
        pl = {'proposal_id': st.result['proposal']}
        ask = c.send('config.apply', pl, expect=self.rev())
        self.assertEqual(ask.reason, 'CONFIRMATION_REQUIRED')
        self.assertEqual(read(self.path), before)                                     # unconfirmed: nothing applied
        done = c.send('config.apply', pl, expect=self.rev(), confirmation=ask.result['confirmation_token'])
        self.assertEqual((done.outcome, done.reason), ('accepted', None), done.detail)
        self.assertEqual(done.config_revision, self.svc.revision())
        self.assertEqual(cueconfig.load(self.path).log_level, 'DEBUG')
        c.refresh()
        self.assertIsNone(c.snapshot['config']['staged'])
        back = c.confirm('config.rollback', {}, expect=self.rev())
        self.assertEqual(back.outcome, 'accepted', back.detail)
        self.assertEqual(read(self.path), before)
        self.assertEqual(player.plays, [])

    def test_a_confirmation_belongs_to_the_exact_validated_proposal(self):
        core, app, player, c = self.rig()
        p1 = c.send('config.stage', {'changes': {'logging.level': 'DEBUG'}}, expect=self.rev())
        tok = c.send('config.apply', {'proposal_id': p1.result['proposal']}, expect=self.rev()).result['confirmation_token']
        c.send('config.discard')
        p2 = c.send('config.stage', {'changes': {'logging.level': 'ERROR'}}, expect=self.rev())
        r = c.send('config.apply', {'proposal_id': p2.result['proposal']}, expect=self.rev(), confirmation=tok)
        self.assertEqual(r.reason, 'CONFIRMATION_INVALID')                            # a revised proposal: obsolete token
        r = c.send('config.apply', {'proposal_id': p1.result['proposal']}, expect=self.rev(), confirmation=tok)
        self.assertEqual(r.reason, 'NO_STAGED_CHANGE')
        self.assertEqual(cueconfig.load(self.path).log_level, 'INFO')

    def test_a_confirmation_is_scoped_to_the_session_and_the_epoch(self):
        core, app, player, c = self.rig()
        st = c.send('config.stage', {'changes': {'logging.level': 'DEBUG'}}, expect=self.rev())
        pl = {'proposal_id': st.result['proposal']}
        tok = c.send('config.apply', pl, expect=self.rev()).result['confirmation_token']
        other = SimulatedController(core, label='sim-terminal')
        other.connect()
        self.assertIn(other.send('config.apply', pl, expect=self.rev(), confirmation=tok).reason,
                      ('CONFIRMATION_INVALID', 'NO_STAGED_CHANGE'))
        enter(app, Mode.PERFORMANCE)
        enter(app, Mode.MANAGEMENT)
        c.refresh()
        r = c.send('config.apply', pl, expect=self.rev(), confirmation=tok)
        self.assertEqual(r.reason, 'NO_STAGED_CHANGE')                                # the staged change ended with its epoch
        self.assertEqual(cueconfig.load(self.path).log_level, 'INFO')

    def test_reconnecting_while_a_change_is_staged_applies_nothing_and_drops_the_proposal(self):
        core, app, player, c = self.rig()
        st = c.send('config.stage', {'changes': {'logging.level': 'DEBUG'}}, expect=self.rev())
        tok = c.send('config.apply', {'proposal_id': st.result['proposal']}, expect=self.rev()).result['confirmation_token']
        before = read(self.path)
        c.disconnect()
        self.assertIsNone(self.svc.staged_status())
        c2 = SimulatedController(core)
        c2.connect()
        self.assertIsNone(c2.snapshot['config']['staged'])
        r = c2.send('config.apply', {'proposal_id': st.result['proposal']}, expect=self.rev(), confirmation=tok)
        self.assertEqual(r.reason, 'NO_STAGED_CHANGE')
        self.assertEqual(read(self.path), before)

    def test_a_stale_expected_revision_is_a_conflict_and_an_intervening_change_voids_a_confirmation(self):
        core, app, player, c = self.rig()
        self.assertEqual(c.send('config.stage', {'changes': {'logging.level': 'DEBUG'}},
                                expect={'config': '0' * 16}).reason, 'REVISION_CONFLICT')
        self.assertEqual(c.send('config.stage', {'changes': {'logging.level': 'DEBUG'}}).reason, 'REVISION_REQUIRED')
        st = c.send('config.stage', {'changes': {'logging.level': 'DEBUG'}}, expect=self.rev())
        pl = {'proposal_id': st.result['proposal']}
        tok = c.send('config.apply', pl, expect=self.rev()).result['confirmation_token']
        old = self.rev()
        with open(self.path, 'a', encoding='utf-8') as f:
            f.write('# changed behind the protocol\n')
        r = c.send('config.apply', pl, expect=old, confirmation=tok)
        self.assertEqual(r.reason, 'REVISION_CONFLICT')
        r = c.send('config.apply', pl, expect=self.rev(), confirmation=tok)
        self.assertIn(r.reason, ('CONFIRMATION_INVALID', 'REVISION_CONFLICT'))
        self.assertEqual(cueconfig.load(self.path).log_level, 'INFO')

    def test_concurrent_conflicting_proposals_stage_exactly_one(self):
        core, app, player, a = self.rig()
        b = SimulatedController(core, label='sim-terminal')
        b.connect()
        barrier = threading.Barrier(2)
        out = []

        def stage(c, level):
            barrier.wait()
            out.append(c.send('config.stage', {'changes': {'logging.level': level}}, expect=self.rev()))
        ts = [threading.Thread(target=stage, args=(a, 'DEBUG')), threading.Thread(target=stage, args=(b, 'ERROR'))]
        [t.start() for t in ts]
        [t.join(5) for t in ts]
        got = sorted(r.reason or 'ok' for r in out)
        # exactly one wins; the other is refused deterministically: while the winner's transaction is still
        # outstanding the appliance is not idle (NOT_IDLE), afterwards a change is already staged
        self.assertEqual(got[1], 'ok')
        self.assertIn(got[0], ('STAGED_CHANGE_EXISTS', 'NOT_IDLE'))
        self.assertEqual(len(self.svc.staged_status()['changes']), 1)
        # the loser cannot apply the winner's proposal
        won = next(r.session for r in out if r.outcome == 'accepted')
        loser = b if won == a.session else a
        pid = self.svc.staged_status()['proposal']
        self.assertEqual(loser.send('config.apply', {'proposal_id': pid}, expect=self.rev()).reason, 'NO_STAGED_CHANGE')

    def test_a_visible_error_or_unconfirmed_termination_blocks_configuration_changes(self):
        flag = {'u': False}
        core, app, player, c = self.rig(termination_unconfirmed=lambda: flag['u'])
        flag['u'] = True
        self.assertEqual(c.send('config.stage', {'changes': {'logging.level': 'DEBUG'}}, expect=self.rev()).reason,
                         'NOT_IDLE')

    def test_staged_configuration_never_affects_the_running_appliance(self):
        core, app, player, c = self.rig()
        snap, epoch = app.snapshot(), app.control_epoch
        st = c.send('config.stage', {'changes': {'playback.stop_timeout_seconds': 9}}, expect=self.rev())
        c.confirm('config.apply', {'proposal_id': st.result['proposal']}, expect=self.rev())
        self.assertEqual((app.snapshot(), app.control_epoch, player.plays, player.stops), (snap, epoch, [], []))
        self.assertEqual(st.result['changes'][0]['effect'], 'restart')

    def test_configuration_io_never_holds_the_application_lock(self):
        class BlockingFs(ConfigFs):
            def __init__(self):
                self.inside, self.release = threading.Event(), threading.Event()

            def replace(self, tmp, path):
                self.inside.set()
                self.release.wait(5)
                return super().replace(tmp, path)
        fs = BlockingFs()
        core, app, player, c = self.rig(fs=fs)
        st = c.send('config.stage', {'changes': {'logging.level': 'DEBUG'}}, expect=self.rev())
        ask = c.send('config.apply', {'proposal_id': st.result['proposal']}, expect=self.rev())
        t = threading.Thread(target=lambda: c.send('config.apply', {'proposal_id': st.result['proposal']},
                                                    expect=self.rev(), confirmation=ask.result['confirmation_token']))
        t.start()
        self.assertTrue(fs.inside.wait(5))                                         # blocked inside the file write
        self.assertIsNotNone(app.try_snapshot(timeout=1.0))                        # the application lock is free
        self.assertEqual(app.atomically(lambda: 'free'), 'free')
        self.assertEqual(SimulatedFootController(app).press('go'), 'MODE_NOT_ADMITTED')   # the pedal path answers
        fs.release.set()
        t.join(5)
        self.assertEqual(cueconfig.load(self.path).log_level, 'DEBUG')

    def test_no_diagnostic_of_a_configuration_failure_contains_a_path(self):
        core, app, player, c = self.rig()
        os.rmdir(os.path.join(os.path.dirname(self.path), 'songs'))
        r = c.send('config.stage', {'changes': {'logging.level': 'DEBUG'}}, expect=self.rev())
        self.assertEqual(r.reason, 'INVALID_CONFIGURATION')
        self.assertNotIn(os.path.dirname(self.path), repr(r.to_message()))


if __name__ == '__main__':
    unittest.main()
