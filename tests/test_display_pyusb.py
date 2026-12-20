"""The real PyUSB wrapper (cue.display.aoa) against a mocked `usb` package: claim, write, release and disposal ordering,
ownership of the claimed interface, failure cleanup and idempotent close. PyUSB itself need not be installed."""
import errno
import sys
import types
import unittest
from unittest import mock

from cue.display import aoa, adapter as ad
from cue.display.aoa import UsbFailure
from tests.displayrig import Clock, status
from tests.test_display_adapter import cfg


class USBError(Exception):
    def __init__(self, msg='', errno=None):
        super().__init__(msg)
        self.errno = errno


class USBTimeoutError(USBError):
    pass


class NoBackendError(USBError):
    pass


class Calls(list):
    def names(self):
        return [c[0] for c in self]


def fake_usb(calls: Calls, devices):
    usb, core, util = types.ModuleType('usb'), types.ModuleType('usb.core'), types.ModuleType('usb.util')
    core.USBError, core.USBTimeoutError, core.NoBackendError = USBError, USBTimeoutError, NoBackendError
    core.find = lambda find_all=False, idVendor=None, idProduct=None: [d for d in devices if d.idVendor == idVendor and d.idProduct == idProduct]
    util.ENDPOINT_OUT, util.ENDPOINT_TYPE_BULK = 0x00, 0x02
    util.endpoint_direction = lambda addr: addr & 0x80
    util.endpoint_type = lambda attrs: attrs & 0x03
    util.find_descriptor = lambda intf, custom_match=None: next((e for e in intf.endpoints if custom_match(e)), None)
    util.claim_interface = lambda dev, n: calls.append(('claim', n))
    util.release_interface = lambda dev, n: (calls.append(('release_interface', n)), dev.fail_release and (_ for _ in ()).throw(USBError('gone', errno.ENODEV)))
    util.dispose_resources = lambda dev: calls.append(('dispose',))
    usb.core, usb.util = core, util
    return {'usb': usb, 'usb.core': core, 'usb.util': util}


class Ep:
    def __init__(self, addr, attrs, calls):
        self.bEndpointAddress, self.bmAttributes, self.calls = addr, attrs, calls
        self.fail = None

    def write(self, data, timeout=None):
        self.calls.append(('write', len(data), timeout))
        if self.fail:
            raise self.fail
        return len(data)


class Intf:
    def __init__(self, number, cls, sub, endpoints):
        self.bInterfaceNumber, self.bInterfaceClass, self.bInterfaceSubClass, self.endpoints = number, cls, sub, endpoints

    def __iter__(self):
        return iter(self.endpoints)


class Dev:
    def __init__(self, calls, vid, pid, bus=1, ports=(2,), interfaces=None, serial='S1'):
        self.calls, self.idVendor, self.idProduct, self.bus, self.port_numbers = calls, vid, pid, bus, ports
        self.interfaces = interfaces or []
        self.serial_number = serial
        self.kernel_driver = False
        self.fail_release = False
        self.out = None

    def get_active_configuration(self):
        return self.interfaces

    def is_kernel_driver_active(self, n):
        return self.kernel_driver

    def ctrl_transfer(self, rt, req, value, index, data, timeout=None):
        self.calls.append(('ctrl', rt, req, index))
        return bytes([2, 0]) if rt & 0x80 else len(data or b'')

    def reset(self):
        raise AssertionError('the adapter must never reset a device')

    def detach_kernel_driver(self, n):
        raise AssertionError('the adapter must never detach a kernel driver')


def accessory(calls, with_adb=False, vid=0x18d1, pid=0x2d01):
    out = Ep(0x01, 0x02, calls)
    acc = Intf(0, 0xFF, 0xFF, [Ep(0x81, 0x02, calls), out])
    ifs = ([Intf(1, 0xFF, 0x42, [Ep(0x82, 0x02, calls), Ep(0x02, 0x02, calls)])] if with_adb else []) + [acc]
    d = Dev(calls, vid, pid, interfaces=ifs)
    d.out = out
    return d


class Wrapper(unittest.TestCase):
    def setUp(self):
        self.calls = Calls()

    def system(self, *devs):
        patcher = mock.patch.dict(sys.modules, fake_usb(self.calls, list(devs)))
        patcher.start()
        self.addCleanup(patcher.stop)
        return aoa.PyUsbSystem()

    def test_the_endpoint_owns_the_claim_until_closed_in_the_documented_order(self):
        dev = accessory(self.calls)
        usb = self.system(dev)
        ref = usb.find(0x18d1, (0x2d00, 0x2d01))[0]
        ep = ref.open_accessory()
        ref.release()                                   # discovery reference after a successful open: must change nothing
        self.assertEqual(self.calls.names(), ['claim'])
        self.assertEqual(ep.write(b'x' * 10, 500), 10)
        ep.write(b'y', 500)
        ep.close()
        self.assertEqual(self.calls.names(), ['claim', 'write', 'write', 'release_interface', 'dispose'])
        self.assertNotIn('dispose', self.calls.names()[:-1], 'the handle is never disposed while the endpoint is in use')

    def test_close_is_idempotent_and_writes_after_close_fail_cleanly(self):
        usb = self.system(accessory(self.calls))
        ep = usb.find(0x18d1, (0x2d01,))[0].open_accessory()
        ep.close()
        ep.close()
        self.assertEqual(self.calls.names(), ['claim', 'release_interface', 'dispose'])
        with self.assertRaises(UsbFailure) as cm:
            ep.write(b'x', 100)
        self.assertEqual(cm.exception.kind, 'gone')
        self.assertEqual(self.calls.names().count('write'), 0)

    def test_close_after_the_device_was_unplugged_still_disposes_and_does_not_raise(self):
        dev = accessory(self.calls)
        dev.fail_release = True
        usb = self.system(dev)
        ep = usb.find(0x18d1, (0x2d01,))[0].open_accessory()
        ep.close()
        self.assertEqual(self.calls.names(), ['claim', 'release_interface', 'dispose'])

    def test_only_the_accessory_interface_is_claimed_never_adb(self):
        usb = self.system(accessory(self.calls, with_adb=True))
        usb.find(0x18d1, (0x2d01,))[0].open_accessory()
        self.assertEqual(self.calls, [('claim', 0)])

    def test_a_kernel_driver_on_the_interface_is_not_detached_and_nothing_is_claimed(self):
        dev = accessory(self.calls)
        dev.kernel_driver = True
        usb = self.system(dev)
        ref = usb.find(0x18d1, (0x2d01,))[0]
        with self.assertRaises(UsbFailure) as cm:
            ref.open_accessory()
        self.assertEqual(cm.exception.kind, 'busy')
        self.assertEqual(self.calls.names(), [])
        ref.release()                                   # the failed open leaves the discovery handle to the caller
        self.assertEqual(self.calls.names(), ['dispose'])

    def test_a_failed_claim_releases_the_handle_once_and_never_the_interface(self):
        dev = accessory(self.calls)
        usb = self.system(dev)
        sys.modules['usb.util'].claim_interface = lambda d, n: (_ for _ in ()).throw(USBError('busy', errno.EBUSY))
        ref = usb.find(0x18d1, (0x2d01,))[0]
        with self.assertRaises(UsbFailure) as cm:
            ref.open_accessory()
        self.assertEqual(cm.exception.kind, 'busy')
        ref.release()
        self.assertEqual(self.calls.names(), ['dispose'])

    def test_no_accessory_interface_or_two_are_refused(self):
        usb = self.system(Dev(self.calls, 0x18d1, 0x2d01, interfaces=[Intf(1, 0xFF, 0x42, [Ep(0x02, 0x02, self.calls)])]))
        with self.assertRaises(UsbFailure) as cm:
            usb.find(0x18d1, (0x2d01,))[0].open_accessory()
        self.assertEqual(cm.exception.kind, 'protocol')
        self.assertNotIn('claim', self.calls.names())

    def test_negotiation_uses_control_transfers_only_and_the_discovery_handle_is_disposed(self):
        dev = Dev(self.calls, 0x1234, 0x5678)
        usb = self.system(dev)
        ref = usb.find(0x1234, (0x5678,))[0]
        self.assertEqual(aoa.negotiate(ref), 2)
        ref.release()
        self.assertEqual(self.calls.names(), ['ctrl'] * 6 + ['dispose'])
        self.assertEqual([c[2] for c in self.calls if c[0] == 'ctrl'], [51, 52, 52, 52, 52, 53])

    def test_errors_are_classified(self):
        for exc, kind in ((USBError('x', errno.EACCES), 'permission'), (USBError('x', errno.ENODEV), 'gone'),
                          (USBTimeoutError('t'), 'timeout'), (USBError('x', errno.EBUSY), 'busy'), (USBError('x', 5000), 'io')):
            ep = None
            dev = accessory(self.calls)
            usb = self.system(dev)
            ep = usb.find(0x18d1, (0x2d01,))[0].open_accessory()
            dev.out.fail = exc
            with self.assertRaises(UsbFailure) as cm:
                ep.write(b'x', 10)
            self.assertEqual(cm.exception.kind, kind)

    def test_a_missing_backend_is_fatal_and_named(self):
        usb = self.system()
        sys.modules['usb.core'].find = lambda **kw: (_ for _ in ()).throw(NoBackendError('no libusb'))
        with self.assertRaises(UsbFailure) as cm:
            usb.find(1, (2,))
        self.assertEqual(cm.exception.kind, 'nobackend')


class AdapterOverTheWrapper(unittest.TestCase):
    """The adapter on the real wrapper: the lifecycle across connect, writes, failure and shutdown."""
    def test_connect_write_failure_reconnect_and_close_order(self):
        calls = Calls()
        clock = Clock()
        display = accessory(calls, pid=0x2d00)           # already in accessory mode at port 1-2
        patcher = mock.patch.dict(sys.modules, fake_usb(calls, [display]))
        patcher.start()
        self.addCleanup(patcher.stop)
        a = ad.DisplayAdapter(cfg(), aoa.PyUsbSystem(), clock=clock, sleep=clock.sleep, reader=lambda p: status(mono=clock()))
        a.tick()
        clock.t += 0.1
        a.tick()
        self.assertEqual(calls.names()[0], 'claim')
        self.assertEqual(calls.names().count('claim'), 1)
        self.assertNotIn('dispose', calls.names(), 'no disposal while the link is open and being used')
        self.assertGreaterEqual(calls.names().count('write'), 1)
        display.out.fail = USBError('gone', errno.ENODEV)
        clock.t += 0.1
        a.tick()                                          # status unchanged: a notice is not due; force a new snapshot
        a.reader = lambda p: status(seq=2, mono=clock())
        a.tick()
        self.assertIsNone(a.endpoint)
        tail = calls.names()[-2:]
        self.assertEqual(tail, ['release_interface', 'dispose'], calls.names())
        a.close()                                         # idempotent after a drop
        self.assertEqual(calls.names().count('dispose'), 1)
        display.out.fail = None
        clock.t += 1
        a.reader = lambda p: status(seq=3, mono=clock())
        a.tick()
        self.assertIsNotNone(a.endpoint)
        self.assertEqual(calls.names().count('claim'), 2)
        a.close()
        self.assertEqual(calls.names()[-2:], ['release_interface', 'dispose'])


if __name__ == '__main__':
    unittest.main()
