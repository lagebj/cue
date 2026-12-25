"""Android Open Accessory (AOA) host side: device abstraction, negotiation and the PyUSB implementation.

Everything above this module (adapter, tests) sees only the small classes below, so the logic is tested with
fake devices and the real transport is one thin class. PyUSB (python3-usb, libusb) is imported only by
PyUsbSystem; nothing else in Cue needs it.

Isolation rules enforced here and in the adapter:
* devices are looked up by USB id first; a control request is only ever sent to a device that matched the
  configured ids (and serial / port, when configured);
* after START the accessory-mode device is correlated with the selected one by its physical bus-port path, never
  by "the newest Google device";
* nothing is reset, unbound or detached; only our own accessory interface is claimed.
"""
import os
import re

GOOGLE_VID = 0x18D1
ACCESSORY_PIDS = (0x2D00, 0x2D01)          # accessory, accessory + adb
REQ_GET_PROTOCOL, REQ_SEND_STRING, REQ_START = 51, 52, 53
STR_MANUFACTURER, STR_MODEL, STR_DESCRIPTION, STR_VERSION = 0, 1, 2, 3
# Must equal android/app/src/main/res/xml/accessory_filter.xml (tests/test_display_android_parity.py checks it).
IDENTITY = {STR_MANUFACTURER: 'Cue', STR_MODEL: 'Cue Display', STR_DESCRIPTION: 'Cue Appliance Status Display',
            STR_VERSION: '1.0'}
# interface class 0xFF / subclass 0xFF is the accessory interface; subclass 0x42 protocol 1 is adb (never used)
ACCESSORY_SUBCLASS, ADB_SUBCLASS = 0xFF, 0x42


class UsbFailure(Exception):
    """kind: permission | gone | timeout | busy | io | protocol | nobackend"""
    def __init__(self, kind: str, detail: str = ''):
        self.kind, self.detail = kind, detail
        super().__init__(f'{kind}: {detail}' if detail else kind)


class Endpoint:
    """The open accessory's bulk OUT pipe. Nothing is ever read from the display."""
    def write(self, data: bytes, timeout_ms: int) -> int:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError


class DeviceRef:
    vid: int
    pid: int
    port_path: str | None          # "bus-port.port...", None if the device has no stable position (root hub)
    stable_path: str | None = None  # "pci-<function>-usb-0:<port chain>": the same physical port in every boot, None if unknown

    def serial(self) -> str | None:
        raise NotImplementedError

    def control_in(self, request: int, length: int, timeout_ms: int) -> bytes:
        raise NotImplementedError

    def control_out(self, request: int, index: int, data: bytes, timeout_ms: int) -> None:
        raise NotImplementedError

    def open_accessory(self) -> Endpoint:
        raise NotImplementedError

    def release(self) -> None:
        raise NotImplementedError


class UsbSystem:
    def find(self, vid: int, pids: tuple[int, ...]) -> list[DeviceRef]:
        """Only devices whose ids match; never an enumeration of everything to be probed."""
        raise NotImplementedError


def negotiate(dev: DeviceRef, timeout_ms: int = 1000) -> int:
    """GET_PROTOCOL, the identity strings and START, sent to ONE already selected device. -> protocol version."""
    raw = dev.control_in(REQ_GET_PROTOCOL, 2, timeout_ms)
    if len(raw) < 2:
        raise UsbFailure('protocol', 'GET_PROTOCOL returned no version')
    version = raw[0] | (raw[1] << 8)
    if version < 1:
        raise UsbFailure('protocol', 'the device does not support Android Open Accessory')
    for index, text in IDENTITY.items():
        dev.control_out(REQ_SEND_STRING, index, text.encode('utf-8') + b'\0', timeout_ms)
    dev.control_out(REQ_START, 0, b'', timeout_ms)
    return version


def port_path(bus, ports) -> str | None:
    return f"{bus}-{'.'.join(str(p) for p in ports)}" if ports else None


_PCI_FUNCTION = re.compile(r'[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]')
_USB_DEVICE = re.compile(r'([0-9]{1,3})-([0-9]{1,3}(?:\.[0-9]{1,3}){0,6})')


def stable_path_from_sysfs(path: str) -> str | None:
    """The physical-port name of a USB device from its resolved sysfs path, in systemd's ID_PATH form
    ("pci-0000:00:1a.0-usb-0:1.1"). The kernel's bus number (the "2" in "2-1.1") is assigned in probe order and can differ
    between boots for the same port; the PCI function and the port chain cannot. Only a controller attached directly to
    one PCI function is supported: behind a bridge, on a platform bus, a root hub or an interface there is no name (None)
    and a configuration in this form then never matches."""
    parts = [p for p in str(path).split('/') if p]
    functions = [i for i, p in enumerate(parts) if _PCI_FUNCTION.fullmatch(p)]
    if len(functions) != 1:
        return None
    i = functions[0]
    if i + 1 >= len(parts) or not re.fullmatch(r'usb[0-9]{1,3}', parts[i + 1]):
        return None
    found = _USB_DEVICE.fullmatch(parts[-1])
    if not found or found.group(1) != parts[i + 1][3:]:
        return None
    return f'pci-{parts[i]}-usb-0:{found.group(2)}'


def _read_stable_path(port, sysfs='/sys/bus/usb/devices') -> str | None:
    if not port:
        return None
    try:
        return stable_path_from_sysfs(os.path.realpath(os.path.join(sysfs, port)))
    except OSError:
        return None


# -- PyUSB implementation -------------------------------------------------------------------------------
def _failure(e) -> UsbFailure:
    import errno
    code = getattr(e, 'errno', None)
    name = type(e).__name__
    if name == 'USBTimeoutError' or code == errno.ETIMEDOUT:
        return UsbFailure('timeout', 'USB transfer timed out')
    if code == errno.EACCES or code == errno.EPERM:
        return UsbFailure('permission', 'no permission to access the USB device (udev rule / group)')
    if code in (errno.ENODEV, errno.ENOENT, errno.EIO, errno.EPIPE, errno.EPROTO, errno.ESHUTDOWN):
        return UsbFailure('gone', 'the USB device is gone or stopped responding')
    if code == errno.EBUSY:
        return UsbFailure('busy', 'the USB interface is in use by another driver or process')
    return UsbFailure('io', f'USB error {code}' if code is not None else 'USB error')


class _PyUsbEndpoint(Endpoint):
    """OWNS the claimed accessory interface and the open device handle from the moment open_accessory() returns until
    close(): nothing else may dispose of them in between. close() is idempotent, touches only the interface this object
    claimed and never resets the device, detaches a driver or unbinds anything."""
    def __init__(self, usb_util, dev, interface_number: int, out):
        self._util, self._dev, self._intf, self._out = usb_util, dev, interface_number, out
        self._closed = False

    def write(self, data: bytes, timeout_ms: int) -> int:
        import usb.core
        if self._closed:
            raise UsbFailure('gone', 'the accessory link is closed')
        try:
            return int(self._out.write(data, timeout=timeout_ms))
        except usb.core.USBError as e:
            raise _failure(e)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        for step in (lambda: self._util.release_interface(self._dev, self._intf), lambda: self._util.dispose_resources(self._dev)):
            try:
                step()                  # each may fail after the device was unplugged; the other must still run
            except Exception:
                pass


class _PyUsbDevice(DeviceRef):
    """A discovered device. Until open_accessory() succeeds this object owns the handle (release() disposes of it);
    after success the returned endpoint owns it and release() does nothing."""
    def __init__(self, dev):
        self._dev = dev
        self.vid, self.pid = dev.idVendor, dev.idProduct
        self.port_path = port_path(dev.bus, dev.port_numbers)
        self.stable_path = _read_stable_path(self.port_path)
        self._transferred = False

    def serial(self) -> str | None:
        import usb.core
        try:
            return self._dev.serial_number
        except usb.core.USBError as e:
            raise _failure(e)
        except ValueError:
            return None

    def control_in(self, request, length, timeout_ms):
        import usb.core
        try:
            return bytes(self._dev.ctrl_transfer(0xC0, request, 0, 0, length, timeout_ms))
        except usb.core.USBError as e:
            raise _failure(e)

    def control_out(self, request, index, data, timeout_ms):
        import usb.core
        try:
            self._dev.ctrl_transfer(0x40, request, 0, index, data, timeout_ms)
        except usb.core.USBError as e:
            raise _failure(e)

    def open_accessory(self) -> Endpoint:
        import usb.core
        import usb.util
        claimed = None
        try:
            cfg = self._dev.get_active_configuration()
            choices = []
            for intf in cfg:
                if intf.bInterfaceClass != 0xFF or intf.bInterfaceSubClass != ACCESSORY_SUBCLASS:
                    continue            # adb (subclass 0x42) and anything else is not ours
                out = usb.util.find_descriptor(intf, custom_match=lambda e: (
                    usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_OUT
                    and usb.util.endpoint_type(e.bmAttributes) == usb.util.ENDPOINT_TYPE_BULK))
                if out is not None:
                    choices.append((intf, out))
            if len(choices) != 1:
                raise UsbFailure('protocol', f'expected one accessory interface with a bulk OUT endpoint, found {len(choices)}')
            intf, out = choices[0]
            if self._dev.is_kernel_driver_active(intf.bInterfaceNumber):
                raise UsbFailure('busy', 'a kernel driver owns the accessory interface; it is not detached')
            usb.util.claim_interface(self._dev, intf.bInterfaceNumber)
            claimed = intf.bInterfaceNumber
            endpoint = _PyUsbEndpoint(usb.util, self._dev, claimed, out)
            self._transferred = True            # from here on the endpoint owns the claim and the handle
            return endpoint
        except usb.core.USBError as e:
            failure = _failure(e)
        except NotImplementedError:
            failure = UsbFailure('io', 'libusb cannot inspect kernel drivers on this platform')
        except UsbFailure as e:
            failure = e
        if claimed is not None:
            try:
                usb.util.release_interface(self._dev, claimed)
            except Exception:
                pass
        raise failure

    def release(self) -> None:
        if self._transferred:
            return
        try:
            import usb.util
            usb.util.dispose_resources(self._dev)
        except Exception:
            pass


class PyUsbSystem(UsbSystem):
    def __init__(self):
        try:
            import usb.core    # noqa: F401
        except ImportError:
            raise UsbFailure('nobackend', 'PyUSB is not installed (apt install python3-usb)')

    def find(self, vid, pids):
        import usb.core
        out = []
        try:
            for pid in pids:
                out += [_PyUsbDevice(d) for d in usb.core.find(find_all=True, idVendor=vid, idProduct=pid)]
        except usb.core.NoBackendError:
            raise UsbFailure('nobackend', 'libusb is not available (apt install libusb-1.0-0)')
        except usb.core.USBError as e:
            raise _failure(e)
        return out

