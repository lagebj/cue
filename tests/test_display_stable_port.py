"""D3: the kernel may number the two USB controllers differently from boot to boot, so the display's port can be
named by the PCI function and port chain instead of the bus number ('pci-0000:00:1a.0-usb-0:1.1', systemd's ID_PATH).
The bus-numbered form keeps working; a device without a stable path never matches a stable configuration."""
import contextlib
import fnmatch
import io
import os
import tempfile
import unittest
from unittest import mock

from cue.display import __main__ as m
from cue.display import adapter as ad
from cue.display import config as dcfg
from cue.display.aoa import GOOGLE_VID, _read_stable_path, stable_path_from_sysfs
from tests.displayrig import Clock, FakeBus, status

VID, PID = 0x1234, 0x5678
STABLE = 'pci-0000:00:1a.0-usb-0:1.1'


def cfg(port):
    return dcfg.DisplayConfig(vendor_id=VID, product_id=PID, serial=None, usb_port=port, status_file='/unused', interval=0.1)


class StablePathFromSysfs(unittest.TestCase):
    def test_the_same_physical_port_has_one_name_whatever_the_bus_number(self):
        for bus in ('1', '2'):
            self.assertEqual(stable_path_from_sysfs(f'/sys/devices/pci0000:00/0000:00:1a.0/usb{bus}/{bus}-1/{bus}-1.1'), STABLE)

    def test_a_port_on_the_root_hub_of_a_controller(self):
        self.assertEqual(stable_path_from_sysfs('/sys/devices/pci0000:00/0000:00:14.0/usb3/3-2'), 'pci-0000:00:14.0-usb-0:2')

    def test_unsupported_layouts_have_no_stable_name(self):
        for path in ('/sys/devices/pci0000:00/0000:00:1c.0/0000:03:00.0/usb4/4-1',      # behind a PCI bridge
                     '/sys/devices/platform/soc/xx.usb/usb1/1-1',                      # not PCI
                     '/sys/devices/pci0000:00/0000:00:1a.0/usb2',                      # a root hub has no port
                     '/sys/devices/pci0000:00/0000:00:1a.0/usb2/2-1/2-1.1:1.0',        # an interface, not a device
                     '', 'garbage'):
            self.assertIsNone(stable_path_from_sysfs(path), path)


class StablePathFromTheSymlink(unittest.TestCase):
    """/sys/bus/usb/devices/<bus-port> is a symlink into /sys/devices/pci...: the adapter follows it."""
    def test_a_symlinked_device_resolves_and_an_unknown_one_does_not(self):
        with tempfile.TemporaryDirectory() as d:
            real = os.path.join(d, 'devices', 'pci0000:00', '0000:00:1a.0', 'usb2', '2-1', '2-1.1')
            os.makedirs(real)
            bus = os.path.join(d, 'bus', 'usb', 'devices')
            os.makedirs(bus)
            os.symlink(real, os.path.join(bus, '2-1.1'))
            self.assertEqual(_read_stable_path('2-1.1', sysfs=bus), STABLE)
            self.assertIsNone(_read_stable_path('1-1.1', sysfs=bus))      # not present
            self.assertIsNone(_read_stable_path(None, sysfs=bus))          # a root hub has no port path


class StablePortConfiguration(unittest.TestCase):
    def parse(self, port):
        return dcfg.parse({'display': {'vendor_id': '1234', 'product_id': '5678', 'usb_port': port}})

    def test_both_forms_are_accepted(self):
        self.assertEqual(self.parse('1-4.2').usb_port, '1-4.2')
        self.assertEqual(self.parse(STABLE).usb_port, STABLE)
        self.assertEqual(self.parse('pci-0000:00:14.0-usb-0:2').usb_port, 'pci-0000:00:14.0-usb-0:2')

    def test_malformed_or_hostile_values_are_refused(self):
        for bad in ('pci-0000:00:1a.0-usb-0:', 'pci-zzzz:00:1a.0-usb-0:1', 'pci-0000:00:1a.0-usb-1:1.1',
                    'pci-0000:00:1a.0-usb-0:1.1.1.1.1.1.1.1', 'pci-0000:00:1a.0', STABLE + '"',
                    'pci-0000:00:1a.0-usb-0:1.1", MODE="0666', 'pci-0000:00:1c.0-pci-0000:03:00.0-usb-0:1', 'usb1'):
            with self.assertRaises(dcfg.ConfigError, msg=bad):
                self.parse(bad)

    def test_the_error_names_both_forms(self):
        with self.assertRaises(dcfg.ConfigError) as cm:
            self.parse('usb1')
        self.assertIn('pci-', str(cm.exception))

    def test_matching_uses_the_form_that_was_configured(self):
        class Dev:
            def __init__(self, port, stable):
                self.port_path, self.stable_path = port, stable
        stable_cfg, legacy = cfg(STABLE), cfg('1-1.1')
        self.assertTrue(stable_cfg.matches_port(Dev('2-1.1', STABLE)))               # the bus number does not matter
        self.assertFalse(stable_cfg.matches_port(Dev('1-1.1', 'pci-0000:00:1d.0-usb-0:1.1')))   # same name, other controller
        self.assertFalse(stable_cfg.matches_port(Dev('1-1.1', None)))                # no stable name: fails closed
        self.assertTrue(legacy.matches_port(Dev('1-1.1', None)))
        self.assertFalse(legacy.matches_port(Dev('2-1.1', STABLE)))                  # the old form still follows the bus number


class StablePortAdapter(unittest.TestCase):
    def rig(self, port):
        clock = Clock()
        bus = FakeBus(clock)
        adapter = ad.DisplayAdapter(cfg(port), bus, clock=clock, sleep=clock.sleep, reader=lambda p: status('state_ready', seq=1, mono=clock()))
        return clock, bus, adapter

    def run_ticks(self, clock, adapter, n=40):
        for _ in range(n):
            adapter.tick()
            clock.t += 0.1

    def test_a_swapped_bus_number_still_finds_the_display(self):
        clock, bus, adapter = self.rig(STABLE)
        bus.reenumerate_after = 0.2
        bus.add(VID, PID, '2-1.1', serial='S', stable=STABLE)           # the kernel called the controller bus 2 this boot
        self.run_ticks(clock, adapter)
        self.assertTrue(bus.endpoints, 'the display was negotiated and opened')

    def test_the_legacy_form_misses_it_which_is_defect_d3(self):
        clock, bus, adapter = self.rig('1-1.1')
        bus.add(VID, PID, '2-1.1', serial='S', stable=STABLE)
        self.run_ticks(clock, adapter)
        self.assertEqual(bus.control_log, [])
        self.assertEqual(bus.endpoints, [])

    def test_another_controller_with_the_same_bus_name_is_never_used(self):
        clock, bus, adapter = self.rig(STABLE)
        bus.add(VID, PID, '1-1.1', serial='S', stable='pci-0000:00:1d.0-usb-0:1.1')
        self.run_ticks(clock, adapter)
        self.assertEqual(bus.control_log, [])
        self.assertEqual(bus.endpoints, [])

    def test_a_device_with_no_stable_name_is_never_used_by_a_stable_configuration(self):
        clock, bus, adapter = self.rig(STABLE)
        bus.add(VID, PID, '1-1.1', serial='S', stable=None)
        self.run_ticks(clock, adapter)
        self.assertEqual(bus.control_log, [])

    def test_the_accessory_is_only_opened_at_the_same_physical_port(self):
        clock, bus, adapter = self.rig(STABLE)
        bus.reenumerate_after = 0.2
        bus.add(VID, PID, '2-1.1', serial='S', stable=STABLE)
        # an accessory-mode device on another controller must be ignored even though it has the same bus-port name
        other = bus.add(GOOGLE_VID, 0x2d01, '1-1.1', serial='S', stable='pci-0000:00:1d.0-usb-0:1.1')
        other.open_accessory = lambda: self.fail('an accessory on another controller was opened')
        self.run_ticks(clock, adapter)
        self.assertEqual(len(bus.endpoints), 1)


class StablePortUdevRule(unittest.TestCase):
    def lines(self, port):
        return [l for l in m.udev_rule(cfg(port)).splitlines() if l and not l.startswith('#')]

    def test_the_stable_form_pins_the_controller_and_the_port_chain_not_the_bus_number(self):
        lines = self.lines(STABLE)
        self.assertEqual(len(lines), 3)
        for l in lines:
            self.assertIn('KERNEL=="[0-9]*-1.1"', l)
            self.assertIn('DEVPATH=="*/0000:00:1a.0/usb*"', l)
            self.assertIn('GROUP="cue-display", MODE="0660"', l)
            self.assertNotIn('KERNEL=="1-1.1"', l)
            self.assertNotIn('ID_PATH', l)          # it may not be set yet when this rule runs

    def test_the_legacy_form_is_unchanged(self):
        for l in self.lines('1-4.2'):
            self.assertIn('KERNEL=="1-4.2"', l)
            self.assertNotIn('DEVPATH', l)

    def test_the_patterns_select_exactly_one_physical_port(self):
        line = self.lines(STABLE)[0]
        kern = line.split('KERNEL=="')[1].split('"')[0]
        devp = line.split('DEVPATH=="')[1].split('"')[0]
        for bus in ('1', '2'):
            self.assertTrue(fnmatch.fnmatchcase(f'{bus}-1.1', kern))
            self.assertTrue(fnmatch.fnmatchcase(f'/devices/pci0000:00/0000:00:1a.0/usb{bus}/{bus}-1/{bus}-1.1', devp))
        for name in ('2-1.1.1', '2-1.2', '2-1', '2-11.1', '2-1.10'):
            self.assertFalse(fnmatch.fnmatchcase(name, kern), name)
        self.assertFalse(fnmatch.fnmatchcase('/devices/pci0000:00/0000:00:1d.0/usb1/1-1/1-1.1', devp))   # the other controller


class StablePortList(unittest.TestCase):
    def run_list(self, port, dev_stable):
        clock = Clock()
        bus = FakeBus(clock)
        bus.add(VID, PID, '2-1.1', serial='ABC', stable=dev_stable)
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'display.yaml')
            with open(p, 'w') as f:
                f.write(f'display:\n  vendor_id: "1234"\n  product_id: "5678"\n  usb_port: "{port}"\n')
            out = io.StringIO()
            with mock.patch.object(m, 'PyUsbSystem', return_value=bus), contextlib.redirect_stdout(out):
                rc = m.main(['--config', p, '--list'])
        return rc, out.getvalue(), bus

    def test_list_shows_both_names_so_the_operator_can_copy_the_stable_one(self):
        rc, out, bus = self.run_list(STABLE, STABLE)
        self.assertEqual(rc, 0)
        self.assertIn('SELECTED', out)
        self.assertIn(STABLE, out)
        self.assertIn('2-1.1', out)
        self.assertEqual(bus.control_log, [])

    def test_list_says_when_the_display_is_present_but_not_at_the_stable_port(self):
        rc, out, bus = self.run_list(STABLE, 'pci-0000:00:1d.0-usb-0:1.1')
        self.assertEqual(rc, 0)
        self.assertNotIn('SELECTED', out)
        self.assertIn('not at the configured port', out)


if __name__ == '__main__':
    unittest.main()
