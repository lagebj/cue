"""`python3 -m cue --diagnose`: one read-only summary of the chain (SIMULATED ALSA/evdev/cache; not hardware evidence)."""
import io
import json
import os
import unittest

from cue.config import parse
from cue.diagnose import report
from cue.hid import DeviceInfo
from tests.hidrig import FakeSource
from tests.helpers import TempDirCase
from tests.test_audio import FakeAsound

ID = 'a' * 64


def config(tmp, **extra):
    d = {'setlist': {'source_mode': 'usb', 'supported_formats': ['wav']},
         'cache': {'directory': os.path.join(tmp, 'cache')},
         'audio': {'backend': 'alsa', 'selection': 'auto_usb'},
         'controller': {'enabled': True, 'device': {'vendor_id': '1234', 'product_id': '5678'},
                        'mappings': {'KEY_F1': 'GO'}}}
    d.update(extra)
    return parse(d)


class Diagnose(TempDirCase):
    def setUp(self):
        super().setUp()
        self.fa = FakeAsound(self.tmp)
        self.src = FakeSource()
        self.cfg = config(self.tmp)

    def run_report(self):
        out = io.StringIO()
        report(self.cfg, 'v-test', out, proc=self.fa.proc, sys_sound=self.fa.sys, source=self.src)
        return out.getvalue()

    def test_nothing_attached(self):
        text = self.run_report()
        self.assertIn('v-test', text)
        self.assertIn('audio: unavailable', text)
        self.assertIn('controller: no matching device', text)
        self.assertIn('cache: no state', text)

    def test_everything_present(self):
        self.fa.card(2, 'iD4', usbid='2708:0009')
        self.src.plug()
        os.makedirs(self.cfg.cache.directory)
        with open(os.path.join(self.cfg.cache.directory, 'state.json'), 'w') as f:
            json.dump({'format': 1, 'seq': 3, 'active': ID, 'previous': None}, f)
        text = self.run_report()
        self.assertIn('audio: ready', text)
        self.assertIn('plughw:CARD=iD4,DEV=0', text)
        self.assertIn('discovery only', text)       # ready does not prove the device opens or sounds
        self.assertIn('controller: 1 matching device', text)
        self.assertIn('active ' + ID[:12], text)

    def test_ambiguous_audio_and_controller(self):
        self.fa.card(2, 'A', usbid='1:1')
        self.fa.card(3, 'B', usbid='2:2')
        self.src.plug('/dev/input/event5')
        self.src.plug('/dev/input/event6')
        text = self.run_report()
        self.assertIn('audio: ambiguous', text)
        self.assertIn('controller: 2 matching devices', text)

    def test_never_writes_to_the_cache_directory(self):
        self.run_report()
        self.assertFalse(os.path.exists(self.cfg.cache.directory))

    def test_unreadable_cache_is_reported_not_raised(self):
        os.makedirs(self.cfg.cache.directory)
        with open(os.path.join(self.cfg.cache.directory, 'state.json'), 'w') as f:
            f.write('{broken')
        self.assertIn('cache: unreadable', self.run_report())


if __name__ == '__main__':
    unittest.main()
