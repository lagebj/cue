"""Fixtures for the V6 physical-playback investigation tests: synthetic /proc/asound and /sys/class/sound trees. SIMULATED evidence.

The text layouts follow what the kernel's USB audio driver writes; no real device identity, serial or port of any appliance is used."""
import os


def _w(path, text):
    with open(path, 'w') as f:
        f.write(text)

STREAM = """\
{long} : USB Audio

Playback:
  Status: {status}
  Interface 1
    Altset 1
    Format: S32_LE
    Channels: {ch}
    Endpoint: 0x01 (1 OUT) (ASYNC)
    Rates: {rates}
    Data packet interval: 125 us
    Bits: 32
    Channel map: {cmap}

Capture:
  Status: Stop
  Interface 2
    Altset 1
    Format: S32_LE
    Channels: 2
    Endpoint: 0x82 (2 IN) (ASYNC)
    Rates: 44100, 48000
"""


def card(root, index, card_id, usbid, *, path='usb-0000:00:14.0-1', serial=None, channels=4, rates='44100, 48000, 96000',
         cmap='FL FR FC LFE', in_use=False, stream=True, playback=True, model='Fixture Interface'):
    """Create card `index` under root/proc and root/sys. Returns the proc directory of the card."""
    proc, sys_ = os.path.join(root, 'proc'), os.path.join(root, 'sys')
    base = os.path.join(proc, f'card{index}')
    os.makedirs(base, exist_ok=True)
    _w(os.path.join(base, 'id'), card_id + '\n')
    if usbid:
        _w(os.path.join(base, 'usbid'), usbid + '\n')
    cards = os.path.join(proc, 'cards')
    prev = ''
    if os.path.exists(cards):
        with open(cards) as f:
            prev = f.read()
    long = f'{model} at {path}, high speed'
    _w(cards, prev + f' {index} [{card_id:<15}]: USB-Audio - {model}\n                      {long}\n')
    if playback:
        pcm = os.path.join(base, 'pcm0p')
        os.makedirs(os.path.join(pcm, 'sub0'), exist_ok=True)
        _w(os.path.join(pcm, 'info'), f'card: {index}\ndevice: 0\nname: {model}\nsubdevices_count: 1\n')
        _w(os.path.join(pcm, 'sub0', 'status'), 'state: RUNNING\n' if in_use else 'closed\n')
    if stream:
        _w(os.path.join(base, 'stream0'), STREAM.format(long=long, status='Running' if in_use else 'Stop', ch=channels, rates=rates, cmap=cmap))
    udev = os.path.join(sys_, 'usbdevs', path)
    iface = os.path.join(udev, path + ':1.0')
    os.makedirs(iface, exist_ok=True)
    if serial:
        _w(os.path.join(udev, 'serial'), serial + '\n')
    link = os.path.join(sys_, f'card{index}')
    os.makedirs(link, exist_ok=True)
    dev = os.path.join(link, 'device')
    if not os.path.lexists(dev):
        os.symlink(iface, dev)
    return base


def tree(tmp):
    os.makedirs(os.path.join(tmp, 'proc'), exist_ok=True)
    os.makedirs(os.path.join(tmp, 'sys'), exist_ok=True)
    return os.path.join(tmp, 'proc'), os.path.join(tmp, 'sys')
