"""Shared fixtures for the V5 scheduling tests: tiny synthetic stereo assets, plans, simulated device profiles and discovery
states. Everything is original, immutable and in memory; no file, device or network is touched."""
from cue.domain.model import ContentDigest, Cue, Extent, Layer, Termination
from cue.domain.prepared import PreparedCueEngine, SimCue
from cue.schedule import plan as P
from cue.schedule.devices import DeviceProfile, Verification
from cue.schedule.sim import AssetData
from cue.status import AudioStatus

RATE = 48000
DIGEST = ContentDigest('sha256', 'a' * 64)
STEREO = DeviceProfile('card1', (48000, 44100), 2, (('A', (1, 2)),), Verification.SIMULATED)
TWO_BUS = DeviceProfile('card4', (48000,), 4, (('A', (1, 2)), ('B', (3, 4))), Verification.SIMULATED)
PROFILES = {'card1': STEREO, 'card4': TWO_BUS}


def domain_assets(plan) -> list:
    """The immutable domain assets a plan's prepared assets stand for."""
    from cue.domain.model import Asset
    return [Asset(a.asset_id, a.asset_id + '.wav', a.digest) for a in plan.assets]


def ramp(n: int, scale: float = 0.01, sign: int = 1) -> AssetData:
    """Left rises by `scale` per frame; right is `sign` * half of it: the channels, the position and the gain are all legible."""
    return AssetData(tuple(scale * (i + 1) for i in range(n)), tuple(sign * scale * 0.5 * (i + 1) for i in range(n)), DIGEST)


def ready(card: str = 'card4', others: tuple = ()) -> AudioStatus:
    ids = (card,) + tuple(others)
    return AudioStatus('ready', 'auto_usb', f'USB interface {card}', 'alsa/plughw:' + card, card, ids)


UNAVAILABLE = AudioStatus('unavailable', 'auto_usb', 'no USB audio playback interface connected')
INDETERMINATE = AudioStatus('unavailable', 'auto_usb', 'cannot inspect ALSA devices', indeterminate=True)
AMBIGUOUS = AudioStatus('ambiguous', 'auto_usb', 'several USB audio interfaces', interfaces=('card1', 'card4'))


def make(layers, termination=None, *, assets=None, data=None, bound=400, ceiling=-2.0, cue_id='c1', rate=RATE):
    """layers: (layer_id, bus, asset_id, LayerSpec). Returns (plan, data)."""
    layers = list(layers)
    data = dict(data or {})
    for _, _, aid, _ in layers:
        data.setdefault(aid, ramp(20, 0.01))
    prepared = tuple(assets or (P.PreparedAsset(a, DIGEST, len(d.left), rate, 2, d.peak) for a, d in sorted(data.items())))
    indefinite = [isinstance(s.playback, (P.Loop, P.IntroLoopOutro)) and isinstance(s.playback.repeat, P.UntilStop) for *_, s in layers]
    cue = Cue(cue_id, 'cue', termination or (Termination.OPERATOR_ENDED if any(indefinite) else Termination.FINITE),
              tuple(Layer(lid, aid, bus, Extent.INDEFINITE if ind else Extent.FINITE) for (lid, bus, aid, _), ind in zip(layers, indefinite)))
    plan = P.CuePlan(cue, rate, tuple(s for *_, s in layers), prepared, bound, ceiling)
    return plan, data


def one_shot(lid='l1', n=20, offset=0, gain=0.0, bus='A', aid='a1', fade=0):
    return (lid, bus, aid, P.LayerSpec(lid, offset, P.OneShot(P.Region(0, n)), P.StopAt.IMMEDIATE, fade, gain))


def loop(lid='l2', start=0, end=10, repeat=None, offset=0, stop=P.StopAt.IMMEDIATE, fade=0, gain=0.0, bus='B', aid='a2'):
    return (lid, bus, aid, P.LayerSpec(lid, offset, P.Loop(P.Region(start, end), repeat or P.UntilStop()), stop, fade, gain))


def ilo(lid='l3', intro=(0, 4), loop_=(4, 10), repeat=None, outro=None, offset=0, stop=P.StopAt.NEXT_BOUNDARY, fade=0, gain=0.0, bus='B', aid='a3'):
    return (lid, bus, aid, P.LayerSpec(lid, offset, P.IntroLoopOutro(P.Region(*loop_), repeat or P.UntilStop(),
                                                                       P.Region(*intro) if intro else None, P.Region(*outro) if outro else None),
                                       stop, fade, gain))


def engine(*kinds):
    return PreparedCueEngine([SimCue(f'c{i + 1}', k) for i, k in enumerate(kinds)])


def trace(events):
    """The comparable form of an event stream."""
    return [(e.frame, e.kind, e.layer_id, e.detail) for e in events]


def run_blocks(plan, total, block, commands=()):
    """Drive a fresh scheduler over [0, total) in blocks of `block` frames, submitting `commands` ((frame, name, args...))
    before the block that contains them. Returns the full event trace."""
    from cue.schedule.scheduler import CueScheduler
    s, out, pending = CueScheduler(plan), [], sorted(commands, key=lambda c: c[0])
    t = 0
    while t < total:
        end = min(t + block, total)
        while pending and pending[0][0] < end:
            f, name, *args = pending.pop(0)
            s.fail(args[0], f, args[1]) if name == 'fail' else getattr(s, name)(f)
        out += s.run_until(end)
        t = end
    return trace(out), s
