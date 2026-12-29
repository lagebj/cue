"""Technology-independent device profiles and routing admission (ADR 0019, spec 7.1).

A cue names logical buses, never ALSA devices or connector numbers. A `DeviceProfile` states what one stable device
identity can supply; `admit` decides, BEFORE any sound can start, whether the WHOLE cue can be routed. There is no downmix,
no summing of buses, no fallback to another device and no assumption: an unavailable, ambiguous, indeterminate, unknown,
conflicting or unverified route refuses the cue.

Discovery reuses `cue.status.AudioStatus` with its existing semantics (ready, unavailable, indeterminate-unavailable,
ambiguous, null). The profiles here are SIMULATED values: a profile's `Verification.SIMULATED` is never physical
channel-to-jack qualification, and no code in V5 can produce `Verification.PHYSICAL` for a real device.
"""
from dataclasses import dataclass
from enum import Enum

from cue.status import AudioStatus

from . import plan as P


class Verification(str, Enum):
    UNVERIFIED = 'unverified'
    SIMULATED = 'simulated'      # a software fixture says so: evidence of the contract only
    PHYSICAL = 'physical'        # reserved for a dated acceptance record (A07, A11, A12, A35); nothing in V5 yields it


class Purpose(str, Enum):
    PERFORMANCE = 'performance'  # production routing: needs PHYSICAL verification
    SIMULATION = 'simulation'    # simulated engine and authored preview: SIMULATED is enough, never labelled qualified


@dataclass(frozen=True)
class DeviceProfile:
    stable_id: str                 # the stable device identity (the ALSA card id the existing discovery reports)
    rates: tuple                   # supported sample rates
    channels: int                  # playback channels available
    bus_map: tuple                 # ((bus, (left_channel, right_channel)), ...) with 1-based channel numbers
    verification: Verification = Verification.UNVERIFIED

    def channels_of(self, bus: str):
        return dict(self.bus_map).get(bus)


@dataclass(frozen=True)
class Refusal:
    code: str
    detail: str


@dataclass(frozen=True)
class Admission:
    ok: bool
    refusals: tuple
    purpose: Purpose
    profile: DeviceProfile | None = None
    interface: str | None = None
    route: tuple = ()      # the ADMITTED route: a canonical immutable ((bus, (left, right)), ...) the executor must use, never the profile again

    @property
    def codes(self) -> tuple:
        return tuple(r.code for r in self.refusals)


def profile_refusals(p) -> list:
    """Conflicting or malformed profile content, reported in full."""
    out = []
    if not isinstance(p, DeviceProfile) or not isinstance(p.stable_id, str) or not p.stable_id:
        return [Refusal('PROFILE_INVALID', 'not a device profile with a stable identity')]
    if not isinstance(p.rates, tuple) or not p.rates or any(not P._is_int(r) or r <= 0 for r in p.rates):
        out.append(Refusal('PROFILE_INVALID', 'supported sample rates must be a non-empty tuple of positive integers'))
    if not P._is_int(p.channels) or p.channels < 2:
        out.append(Refusal('PROFILE_INVALID', 'a profile needs at least two playback channels'))
        return out
    if not isinstance(p.bus_map, tuple):
        out.append(Refusal('PROFILE_INVALID', 'the bus mapping must be a tuple of (bus, (left, right)) entries'))
    used: dict = {}
    seen_bus = set()
    for entry in p.bus_map if isinstance(p.bus_map, tuple) else ():
        # strictly immutable nesting: a list anywhere is refused, never trusted to stay as it was at admission
        if not (isinstance(entry, tuple) and len(entry) == 2 and isinstance(entry[0], str)
                and isinstance(entry[1], tuple) and len(entry[1]) == 2):
            out.append(Refusal('PROFILE_INVALID', f'malformed or mutable bus mapping {entry!r}: entries are (bus, (left, right)) tuples'))
            continue
        bus, (l, r) = entry
        if bus not in P.LOGICAL_BUSES or bus in seen_bus:
            out.append(Refusal('MAPPING_CONFLICT', f'bus {bus!r} is unknown or mapped twice'))
        seen_bus.add(bus)
        if not (P._is_int(l) and P._is_int(r)) or l == r or not (1 <= l <= p.channels and 1 <= r <= p.channels):
            out.append(Refusal('MAPPING_CONFLICT', f'bus {bus} maps to channels {l!r}, {r!r} of {p.channels}: a stereo bus needs two distinct existing channels'))
            continue
        for ch in (l, r):
            if ch in used and used[ch] != bus:
                out.append(Refusal('MAPPING_CONFLICT', f'channel {ch} serves both bus {used[ch]} and bus {bus}: buses stay independent'))
            used[ch] = bus
    if not isinstance(p.verification, Verification):
        out.append(Refusal('PROFILE_INVALID', 'unknown verification status'))
    return out


def admit(plan: P.CuePlan, status: AudioStatus, profiles: dict, purpose: Purpose = Purpose.PERFORMANCE) -> Admission:
    """Validate the COMPLETE routing requirement of the cue against the discovered device. Every refusal found is reported;
    any refusal means no layer of the cue starts."""
    def refuse(*r, profile=None, interface=None):
        return Admission(False, tuple(r), purpose, profile, interface)

    v = P.validate_plan(plan)
    if v:
        return refuse(*(Refusal('PLAN_' + x.code, f'{x.path}: {x.message}') for x in v))
    if status.state == 'unavailable' and status.indeterminate:
        return refuse(Refusal('INDETERMINATE_INSPECTION', status.detail or 'the audio devices could not be read: the output cannot be verified'))
    if status.state == 'unavailable':
        return refuse(Refusal('NO_DEVICE', status.detail or 'no audio output'))
    if status.state == 'ambiguous':
        return refuse(Refusal('AMBIGUOUS_DEVICE', status.detail or 'several audio interfaces: no device is chosen for you'))
    if status.state != 'ready' or not status.interface:
        return refuse(Refusal('NO_VERIFIABLE_DEVICE', f'audio state {status.state!r} names no stable device identity'))
    if status.interfaces and status.interface not in status.interfaces:
        return refuse(Refusal('DEVICE_IDENTITY_INCONSISTENT', f'{status.interface} is selected but not among the discovered interfaces'),
                      interface=status.interface)
    profile = profiles.get(status.interface) if hasattr(profiles, 'get') else None
    if profile is not None and getattr(profile, 'stable_id', None) != status.interface:
        # a profile is the profile OF a device: being found under the expected key is not identity
        return refuse(Refusal('PROFILE_IDENTITY_MISMATCH',
                              f'the profile found for {status.interface} identifies {getattr(profile, "stable_id", None)!r}: routing is never borrowed'),
                      interface=status.interface)
    if profile is None:
        return refuse(Refusal('PROFILE_UNKNOWN', f'no device profile for {status.interface}: routing is never assumed'), interface=status.interface)
    out = profile_refusals(profile)
    if not out:
        if plan.rate not in profile.rates:
            out.append(Refusal('RATE_UNSUPPORTED', f'{plan.rate} Hz is not supported by {profile.stable_id}: no silent resampling'))
        for bus in plan.buses:
            if profile.channels_of(bus) is None:
                out.append(Refusal('BUS_UNAVAILABLE', f'bus {bus} ({P.BUS_NAMES.get(bus, bus)}) cannot be supplied by {profile.stable_id}: no downmix, no mixing into another bus'))
        need = Verification.PHYSICAL if purpose is Purpose.PERFORMANCE else Verification.SIMULATED
        if profile.verification is Verification.UNVERIFIED or (need is Verification.PHYSICAL and profile.verification is not Verification.PHYSICAL):
            out.append(Refusal('MAPPING_UNVERIFIED', f'{profile.stable_id} mapping is {profile.verification.value}; {purpose.value} routing needs {need.value} verification'))
    if out:
        return refuse(*out, profile=profile, interface=status.interface)
    route = tuple((bus, (int(ch[0]), int(ch[1]))) for bus, ch in profile.bus_map)
    return Admission(True, (), purpose, profile, status.interface, route)


def bound_interface_lost(bound: str | None, status: AudioStatus) -> bool:
    """The existing deployed semantics (cue.playback.audio_changed and the audio monitor): the bound interface is lost only when
    a successful reading no longer lists it. An indeterminate reading is not evidence; another device appearing is not loss."""
    if bound is None or status.indeterminate:
        return False
    return bound not in status.interfaces
