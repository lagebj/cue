"""USB audio selection and lifecycle (ADR 0013). The ALSA tree is a SIMULATED /proc/asound; no hardware evidence."""
import errno
import os
import stat
import sys
import threading
import time
import unittest
from unittest import mock

from cue.app import CueApp
from cue.audio import AudioMonitor, AudioResolver, discover_usb_interfaces
from cue.config import AudioConfig, ConfigError, parse
from cue.playback import MpvPlayer
from cue.setlist import Cue, Discovery
from cue.state import State
from tests.helpers import TempDirCase

HERE = os.path.dirname(os.path.abspath(__file__))


def _w(path, text, mode='w'):
    with open(path, mode) as f:
        f.write(text)


class FakeAsound:
    """Builds /proc/asound and /sys/class/sound look-alikes in a temp dir."""
    def __init__(self, root):
        self.proc, self.sys = os.path.join(root, 'proc'), os.path.join(root, 'sys')
        os.makedirs(self.proc)
        os.makedirs(self.sys)

    def card(self, n, cid, usbid=None, playback=(0,), capture=(), pci=False):
        d = os.path.join(self.proc, f'card{n}')
        os.makedirs(d)
        _w(os.path.join(d, 'id'), cid + '\n')
        if usbid:
            _w(os.path.join(d, 'usbid'), usbid + '\n')
        for p in playback:
            os.makedirs(os.path.join(d, f'pcm{p}p'))
        for c in capture:
            os.makedirs(os.path.join(d, f'pcm{c}c'))
        dev = os.path.join(self.sys, 'devices', 'pci0000:00' if pci else 'usb1/1-1', f'c{n}')
        os.makedirs(dev, exist_ok=True)
        link = os.path.join(self.sys, f'card{n}')
        os.makedirs(link, exist_ok=True)
        os.symlink(dev, os.path.join(link, 'device'))

    def remove(self, n):
        import shutil
        shutil.rmtree(os.path.join(self.proc, f'card{n}'))

    def resolver(self, **kw):
        return AudioResolver(AudioConfig('alsa', None, 48000, 2, 'auto_usb'), self.proc, self.sys)


class Discovery_(TempDirCase):
    def setUp(self):
        super().setUp()
        self.fa = FakeAsound(self.tmp)

    def test_single_usb_interface_selected_with_explicit_target(self):
        self.fa.card(0, 'PCH', pci=True)
        self.fa.card(1, 'HDMI', pci=True)
        self.fa.card(2, 'iD4', usbid='2708:0001')
        st = self.fa.resolver().resolve()
        self.assertEqual((st.state, st.interface), ('ready', 'iD4'))
        self.assertEqual(st.device, 'alsa/plughw:CARD=iD4,DEV=0')

    def test_none_is_unavailable_never_onboard_fallback(self):
        self.fa.card(0, 'PCH', pci=True)
        self.fa.card(1, 'HDMI', pci=True)
        st = self.fa.resolver().resolve()
        self.assertEqual(st.state, 'unavailable')
        self.assertIsNone(st.device)

    def test_multiple_interfaces_ambiguous(self):
        self.fa.card(1, 'A', usbid='1111:0001')
        self.fa.card(2, 'B', usbid='2222:0002')
        st = self.fa.resolver().resolve()
        self.assertEqual((st.state, st.device, st.interfaces), ('ambiguous', None, ('A', 'B')))

    def test_capture_only_and_midi_only_excluded(self):
        self.fa.card(1, 'Mic', usbid='1111:0001', playback=(), capture=(0,))
        self.fa.card(2, 'Midi', usbid='2222:0002', playback=())
        self.assertEqual(discover_usb_interfaces(self.fa.proc, self.fa.sys), [])

    def test_several_playback_endpoints_are_one_interface(self):
        self.fa.card(1, 'Multi', usbid='1111:0001', playback=(3, 0, 1))
        found = discover_usb_interfaces(self.fa.proc, self.fa.sys)
        self.assertEqual([(i.card_id, i.device) for i in found], [('Multi', 0)])
        self.assertEqual(self.fa.resolver().resolve().state, 'ready')

    def test_sysfs_usb_path_used_when_no_usbid_file(self):
        self.fa.card(1, 'Odd')                    # usb/ path in sysfs, no usbid
        self.assertEqual(len(discover_usb_interfaces(self.fa.proc, self.fa.sys)), 1)

    def test_card_index_change_resolves_by_stable_id(self):
        self.fa.card(2, 'iD4', usbid='2708:0001')
        first = self.fa.resolver().resolve()
        self.fa.remove(2)
        self.fa.card(5, 'iD4', usbid='2708:0001')   # re-enumerated on a different card number
        self.assertEqual(self.fa.resolver().resolve().device, first.device)

    def test_replacement_interface_needs_no_configuration(self):
        self.fa.card(2, 'iD4', usbid='2708:0001')
        r = self.fa.resolver()
        self.assertEqual(r.resolve().interface, 'iD4')
        self.fa.remove(2)
        self.assertEqual(r.resolve().state, 'unavailable')
        self.fa.card(3, 'Scarlett', usbid='1235:8210')
        self.assertEqual((r.resolve().state, r.resolve().interface), ('ready', 'Scarlett'))

    def test_explicit_and_null_selection_unchanged(self):
        st = AudioResolver(AudioConfig('alsa', 'hw:CARD=X,DEV=0')).resolve()
        self.assertEqual((st.state, st.device), ('ready', 'alsa/hw:CARD=X,DEV=0'))
        self.assertEqual(AudioResolver(AudioConfig('null_sink')).resolve().state, 'null')
        self.assertIsNone(AudioResolver(AudioConfig('null_sink')).gate())


class ConfigSchema(unittest.TestCase):
    base = {'setlist': {'source_directory': '/tmp', 'supported_formats': ['wav']}}

    def audio(self, **a):
        return parse({**self.base, 'audio': a})

    def test_auto_usb(self):
        self.assertEqual(self.audio(backend='alsa', selection='auto_usb').audio.selection, 'auto_usb')

    def test_default_is_explicit_and_backward_compatible(self):
        c = self.audio(backend='alsa', device='hw:CARD=X,DEV=0')
        self.assertEqual((c.audio.selection, c.audio.device), ('explicit', 'hw:CARD=X,DEV=0'))

    def test_invalid_combinations_rejected(self):
        for a in (dict(backend='alsa', selection='auto_usb', device='hw:0'), dict(backend='alsa'),
                  dict(backend='null_sink', selection='auto_usb'), dict(backend='alsa', selection='bogus')):
            with self.assertRaises(ConfigError, msg=a):
                self.audio(**a)


def cues(tmp, n=2):
    cs = []
    for i in range(n):
        p = os.path.join(tmp, f'0{i+1}_c.wav')
        _w(p, b'x', 'wb')
        cs.append(Cue(os.path.basename(p), p, i + 1, None))
    return Discovery(tmp, tuple(cs))


class Lifecycle(TempDirCase):
    """Real MpvPlayer + real adapters against a SIMULATED mpv and ALSA tree."""
    def setUp(self):
        super().setUp()
        self.fa = FakeAsound(self.tmp)
        self.argv = os.path.join(self.tmp, 'argv.txt')
        os.environ['CUE_FAKE_ARGV'] = self.argv
        self.addCleanup(os.environ.pop, 'CUE_FAKE_ARGV', None)
        fake = os.path.join(self.tmp, 'mpv')
        with open(fake, 'w') as f:
            f.write(f'#!/bin/sh\nexec {sys.executable} {HERE}/fake_mpv.py "$@"\n')
        os.chmod(fake, 0o755)
        self.resolver = self.fa.resolver()
        self.app = CueApp()
        self.player = MpvPlayer(self.resolver.cfg, self.app.on_playback_event, 3, 2, mpv=fake, resolver=self.resolver)
        self.app.attach_player(self.player)
        self.app.audio_gate = self.resolver.gate
        self.mon = AudioMonitor(self.app, self.resolver, self.player, 0.05)
        self.addCleanup(self.app.shutdown)
        self.addCleanup(self.mon.stop)
        self.app.load_setlist(cues(self.tmp))

    def argv_text(self):
        with open(self.argv) as f:
            return f.read()

    def wait(self, state, t=5):
        end = time.monotonic() + t
        while time.monotonic() < end:
            if self.app.snapshot().state == state:
                return
            time.sleep(0.02)
        self.fail(f'wanted {state}, got {self.app.snapshot()}')

    def test_go_rejected_without_interface_and_nothing_advances(self):
        snap = self.app.snapshot()
        out = self.app.execute('go')
        self.assertFalse(out.accepted)
        after = self.app.snapshot()
        self.assertEqual((after.state, after.position), (State.READY, snap.position))
        self.assertFalse(os.path.exists(self.argv))      # mpv never started

    def test_ambiguous_blocks_go(self):
        self.fa.card(1, 'A', usbid='1:1')
        self.fa.card(2, 'B', usbid='2:2')
        self.assertFalse(self.app.execute('go').accepted)
        self.assertEqual(self.app.snapshot().state, State.READY)

    def test_interface_connected_after_start_plays_on_explicit_target(self):
        self.mon.start()
        self.assertEqual(self.app.snapshot().audio.state, 'unavailable')
        self.fa.card(7, 'iD4', usbid='2708:0001')
        time.sleep(0.3)
        self.assertEqual(self.app.snapshot().audio.state, 'ready')
        self.assertEqual(self.app.snapshot().state, State.READY)   # connecting never plays
        self.assertTrue(self.app.execute('go').accepted)
        self.wait(State.PLAYING)
        self.assertIn('--audio-device=alsa/plughw:CARD=iD4,DEV=0', self.argv_text())

    def test_interface_lost_during_playback_then_recovery(self):
        self.fa.card(7, 'iD4', usbid='2708:0001')
        self.mon.start()
        self.app.execute('go')
        self.wait(State.PLAYING)
        self.fa.remove(7)
        self.wait(State.ERROR)
        s = self.app.snapshot()
        self.assertEqual(s.position, 1)                            # current cue retained, not advanced
        self.assertIn('lost', s.error)
        self.assertEqual(s.audio.state, 'unavailable')
        self.assertFalse(self.app.execute('go').accepted)          # GO ignored in ERROR: no implicit retry
        self.fa.card(9, 'Other', usbid='3:3')                      # a different interface reconnected
        time.sleep(0.3)
        self.assertEqual(self.app.snapshot().state, State.ERROR)   # reconnection never resumes or plays
        self.app.execute('stop')                                   # established acknowledgement
        self.assertEqual((self.app.snapshot().state, self.app.snapshot().position), (State.READY, 1))
        self.assertTrue(self.app.execute('go').accepted)
        self.wait(State.PLAYING)
        self.assertEqual(len(self.argv_text().splitlines()), 2)

    def test_second_interface_during_playback_does_not_interrupt_the_cue(self):
        self.fa.card(7, 'iD4', usbid='2708:0001')
        self.mon.start()
        self.app.execute('go')
        self.wait(State.PLAYING)
        self.fa.card(9, 'Headset', usbid='3:3')              # status becomes ambiguous; our interface is still there
        time.sleep(0.4)
        s = self.app.snapshot()
        self.assertEqual((s.state, s.position, s.audio.state), (State.PLAYING, 1, 'ambiguous'))
        self.fa.remove(9)
        time.sleep(0.3)
        self.assertEqual(self.app.snapshot().state, State.PLAYING)
        self.fa.remove(7)                                    # losing our own interface still aborts
        self.wait(State.ERROR)
        self.assertIn('lost', self.app.snapshot().error)

    def test_session_interface_replaced_by_another_aborts(self):
        self.fa.card(7, 'iD4', usbid='2708:0001')
        self.mon.start()
        self.app.execute('go')
        self.wait(State.PLAYING)
        self.fa.remove(7)
        self.fa.card(9, 'Other', usbid='3:3')                # a different interface is now the sole one
        self.wait(State.ERROR)
        self.assertEqual(self.app.snapshot().position, 1)

    def _inject(self, err):
        """Make reading the ALSA tree itself fail (not the cards): a transient kernel/proc fault."""
        real = os.listdir
        def listdir(path='.'):
            if path == self.fa.proc and self.fault:
                raise OSError(err, os.strerror(err))
            return real(path)
        self.fault = True
        p = mock.patch('cue.audio.os.listdir', listdir)
        p.start()
        self.addCleanup(p.stop)

    def test_transient_inspection_failure_does_not_abort_playback(self):
        self.fa.card(7, 'iD4', usbid='2708:0001')
        self.mon.start()
        self.app.execute('go')
        self.wait(State.PLAYING)
        self._inject(errno.EIO)
        time.sleep(0.4)                                            # several polls see an unreadable tree
        s = self.app.snapshot()
        self.assertEqual((s.state, s.position), (State.PLAYING, 1))
        self.assertEqual(s.audio.state, 'unavailable')             # truthfully unverifiable, never "ready"
        self.assertIn('cannot inspect', s.audio.detail)
        self.fault = False
        time.sleep(0.3)
        s = self.app.snapshot()
        self.assertEqual((s.state, s.audio.state), (State.PLAYING, 'ready'))
        self.fa.remove(7)                                          # a real loss afterwards is still detected
        self.wait(State.ERROR)
        self.assertIn('lost', self.app.snapshot().error)

    def test_unreadable_tree_blocks_go_without_state_change(self):
        self.fa.card(7, 'iD4', usbid='2708:0001')
        self.mon.start()
        self._inject(errno.EMFILE)
        self.assertFalse(self.app.execute('go').accepted)
        self.assertEqual((self.app.snapshot().state, self.app.snapshot().position), (State.READY, 1))
        self.assertFalse(os.path.exists(self.argv))
        self.fault = False
        time.sleep(0.3)
        self.assertEqual(self.app.snapshot().state, State.READY)   # recovery never starts playback
        self.assertTrue(self.app.execute('go').accepted)

    def test_missing_tree_is_real_absence_not_a_transient_fault(self):
        self.fa.card(7, 'iD4', usbid='2708:0001')
        self.mon.start()
        self.app.execute('go')
        self.wait(State.PLAYING)
        import shutil
        shutil.rmtree(self.fa.proc)                                # sound subsystem gone: ENOENT
        self.wait(State.ERROR)
        self.assertIn('lost', self.app.snapshot().error)

    def test_unreadable_card_entry_is_indeterminate_not_absent(self):
        self.fa.card(7, 'iD4', usbid='2708:0001')
        real_open = open
        def fake_open(path, *a, **k):
            if str(path).endswith(os.path.join('card7', 'id')):
                raise OSError(errno.EIO, 'io')
            return real_open(path, *a, **k)
        with mock.patch('builtins.open', fake_open):
            st = self.resolver.resolve()
        self.assertEqual((st.state, st.indeterminate), ('unavailable', True))

    # -- review finding 1: the sysfs fallback must distinguish absence from an unreadable entry ---------------
    def until(self, pred, t=5):
        end = time.monotonic() + t
        while time.monotonic() < end:
            if pred():
                return
            time.sleep(0.01)
        self.fail(f'condition not reached; snapshot {self.app.snapshot()}')

    def fault_sysfs(self, card, err):
        """Make resolving /sys/class/sound/cardN/device fail underneath realpath (lstat/readlink), not the result."""
        self.sysfault = True
        marker = os.path.join(self.fa.sys, f'card{card}')
        real_lstat, real_readlink = os.lstat, os.readlink
        def hit(path):
            return self.sysfault and str(path).startswith(marker)
        def lstat(path, *a, **k):
            if hit(path):
                raise OSError(err, os.strerror(err))
            return real_lstat(path, *a, **k)
        def readlink(path, *a, **k):
            if hit(path):
                raise OSError(err, os.strerror(err))
            return real_readlink(path, *a, **k)
        for name, fn in (('lstat', lstat), ('readlink', readlink)):
            p = mock.patch(f'cue.audio.os.{name}', fn)
            p.start()
            self.addCleanup(p.stop)

    def test_sysfs_fallback_errors_are_indeterminate_never_absent(self):
        for err in (errno.EIO, errno.EACCES, errno.EMFILE, errno.ENOMEM):
            with self.subTest(err=errno.errorcode[err]):
                fa = FakeAsound(os.path.join(self.tmp, f'sub{err}'))
                fa.card(7, 'NoUsbId')                       # no usbid entry: the sysfs fallback decides
                real = os.lstat
                def lstat(path, *a, _m=os.path.join(fa.sys, 'card7'), _e=err, **k):
                    if str(path).startswith(_m):
                        raise OSError(_e, os.strerror(_e))
                    return real(path, *a, **k)
                with mock.patch('cue.audio.os.lstat', lstat):
                    st = fa.resolver().resolve()
                self.assertEqual((st.state, st.indeterminate), ('unavailable', True))
                self.assertIn('cannot inspect', st.detail)
                self.assertEqual(fa.resolver().resolve().state, 'ready')   # readable again

    def test_sysfs_entry_really_gone_is_absence(self):
        import shutil
        self.fa.card(7, 'NoUsbId')
        shutil.rmtree(os.path.join(self.fa.sys, 'card7'))          # ENOENT: not an interface we can call USB
        st = self.resolver.resolve()
        self.assertEqual((st.state, st.indeterminate), ('unavailable', False))

    def test_playback_on_a_fallback_discovered_interface_survives_sysfs_eio(self):
        self.fa.card(7, 'NoUsbId')
        self.mon.start()
        self.assertTrue(self.app.execute('go').accepted)
        self.wait(State.PLAYING)
        self.fault_sysfs(7, errno.EIO)
        self.until(lambda: self.app.snapshot().audio.indeterminate)
        s = self.app.snapshot()
        self.assertEqual((s.state, s.position), (State.PLAYING, 1))
        self.sysfault = False
        self.until(lambda: self.app.snapshot().audio.state == 'ready')
        self.assertEqual(self.app.snapshot().state, State.PLAYING)
        self.fa.remove(7)                                          # real removal after recovery still ends it
        self.wait(State.ERROR)
        self.assertIn('lost', self.app.snapshot().error)

    def test_one_unreadable_interface_never_selects_the_other(self):
        self.fa.card(1, 'A', usbid='1:1')
        self.fa.card(2, 'B')                                       # fallback-discovered
        self.mon.start()
        self.assertEqual(self.app.snapshot().audio.state, 'ambiguous')
        self.fault_sysfs(2, errno.EIO)
        self.until(lambda: self.app.snapshot().audio.indeterminate)
        self.assertNotEqual(self.app.snapshot().audio.state, 'ready')
        self.assertFalse(self.app.execute('go').accepted)           # GO refused during incomplete discovery
        self.assertEqual((self.app.snapshot().state, self.app.snapshot().position), (State.READY, 1))
        self.assertFalse(os.path.exists(self.argv))
        self.sysfault = False
        self.until(lambda: self.app.snapshot().audio.state == 'ambiguous')   # recovery: ambiguous, never ready
        self.assertFalse(os.path.exists(self.argv))
        self.fa.remove(2)
        self.until(lambda: self.app.snapshot().audio.state == 'ready')
        self.assertEqual(self.app.snapshot().state, State.READY)    # and still nothing played

    def test_unreadable_second_interface_does_not_abort_playback_on_the_first(self):
        self.fa.card(1, 'A', usbid='1:1')
        self.mon.start()
        self.app.execute('go')
        self.wait(State.PLAYING)
        self.fa.card(2, 'B')
        self.fault_sysfs(2, errno.EIO)
        self.until(lambda: self.app.snapshot().audio.indeterminate)
        self.assertEqual(self.app.snapshot().state, State.PLAYING)

    def test_non_usb_capture_only_and_midi_only_cards_are_still_ignored(self):
        self.fa.card(0, 'PCH', pci=True)                           # onboard
        self.fa.card(1, 'Mic', usbid='1:1', playback=(), capture=(0,))
        self.fa.card(2, 'Midi', usbid='2:2', playback=())
        st = self.resolver.resolve()
        self.assertEqual((st.state, st.indeterminate, st.interfaces), ('unavailable', False, ()))

    def test_explicit_and_null_selection_never_inspect_the_alsa_tree(self):
        def boom(*a, **k):
            raise OSError(errno.EIO, 'io')
        with mock.patch('cue.audio.os.listdir', boom), mock.patch('cue.audio.os.lstat', boom):
            for cfg, state in ((AudioConfig('alsa', 'hw:CARD=X', 48000, 2, 'explicit'), 'ready'),
                               (AudioConfig('null', None, 48000, 2, 'explicit'), 'null')):
                st = AudioResolver(cfg, self.fa.proc, self.fa.sys).resolve()
                self.assertEqual((st.state, st.indeterminate), (state, False))

    def test_interface_lost_while_idle_is_only_reported(self):
        self.fa.card(7, 'iD4', usbid='2708:0001')
        self.mon.start()
        self.fa.remove(7)
        time.sleep(0.3)
        s = self.app.snapshot()
        self.assertEqual((s.state, s.position, s.audio.state), (State.READY, 1, 'unavailable'))


if __name__ == '__main__':
    unittest.main()
