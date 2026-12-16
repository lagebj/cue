"""controller.device.interface narrows a composite keyboard to one of its event nodes (SIMULATED sysfs data)."""
import unittest
from types import SimpleNamespace

from cue.config import ConfigError, parse
from cue.hid import Controller, DeviceInfo

BASE = {'setlist': {'source_directory': '/tmp', 'supported_formats': ['wav']}, 'audio': {'backend': 'null_sink'}}


def cfg(**dev):
    c = parse({**BASE, 'controller': {'enabled': True, 'device': {'vendor_id': '1a2c', 'product_id': '6d5a', **dev},
                                      'mappings': {'KEY_F1': 'GO'}}})
    return c.controller


def info(phys):
    return DeviceInfo('/dev/input/eventX', 'SEMICO USB Keyboard', 0x1a2c, 0x6d5a, phys, '')


class Interface(unittest.TestCase):
    def match(self, c, d):
        return Controller._matches(SimpleNamespace(cfg=c), d)

    def test_without_interface_both_nodes_match(self):
        c = cfg()
        self.assertTrue(self.match(c, info('usb-0000:00:1a.0-1.6/input0')) and self.match(c, info('usb-0000:00:1a.0-1.6/input1')))

    def test_interface_selects_one_node_on_any_port(self):
        c = cfg(interface=0)
        self.assertTrue(self.match(c, info('usb-0000:00:1a.0-1.6/input0')))
        self.assertTrue(self.match(c, info('usb-0000:00:1d.0-1.2/input0')))
        self.assertFalse(self.match(c, info('usb-0000:00:1a.0-1.6/input1')))
        self.assertFalse(self.match(c, info('')))

    def test_invalid_interface_rejected(self):
        for bad in (-1, 'x', True, 1.5):
            with self.assertRaises(ConfigError):
                cfg(interface=bad)


if __name__ == '__main__':
    unittest.main()
