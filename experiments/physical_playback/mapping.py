"""Physical channel-to-jack mapping: the plan, the operator's observations and the evaluation (investigation I03).

The tool never decides what the operator heard. A step names ONE stream channel; the operator states which output jacks (using labels
THEY give, e.g. 'OUT 3' or 'PHONES 1 L') carried sound. The evaluation compares those observations with expectations stated BEFORE the
run. Result vocabulary: OK, MIRRORED (more than one jack), NOT_HEARD (none), WRONG_JACK (one jack, not the expected one),
SILENCE_VIOLATED (sound during a step that should be silent) and INCOMPLETE (an answer is missing). Nothing is inferred from a
manufacturer's output numbering.

The strongest thing this module can produce is a CANDIDATE routing record (`status: operator-observed-candidate`). It never produces
`Verification.PHYSICAL`; that belongs to a dated acceptance record decided by the owner (docs/ACCEPTANCE.md, A12 and A35).
"""
from dataclasses import dataclass

from cue.schedule.devices import DeviceProfile, Verification

from . import output as O

SCHEMA = 'cue-v6-routing-record/2'
STATUS_CANDIDATE = 'operator-observed-candidate'
MAX_CHANNELS = 8


@dataclass(frozen=True)
class Step:
    index: int
    kind: str                       # 'channel' | 'silence'
    channel: int | None             # 1-based stream channel carrying the signal; None for silence
    label: str                      # what the operator is told, with the logical meaning of the channel in the candidate map
    expected_jacks: tuple           # the jack labels the operator expects, stated before the run


def build_plan(channels: int, bus_map: tuple = (), expected_jacks: dict | None = None) -> tuple:
    """One step per stream channel (in order), then one silence step. `bus_map` is the candidate ((bus, (l, r)), ...) under test and only
    adds readable labels; `expected_jacks` maps a channel number to the jack labels the operator expects (empty = no expectation, the
    evaluation then only checks for single-jack, no-mirroring behaviour)."""
    if not (isinstance(channels, int) and 2 <= channels <= MAX_CHANNELS):
        raise ValueError(f'identity signals exist for 2 to {MAX_CHANNELS} channels')
    names = {}
    for bus, (l, r) in bus_map:
        names[l], names[r] = f'Bus {bus} left', f'Bus {bus} right'
    exp = expected_jacks or {}
    steps = [Step(i, 'channel', ch, f'stream channel {ch} ({names.get(ch, "not in the candidate bus map")}): {ch} burst(s)', tuple(exp.get(ch, ())))
             for i, ch in enumerate(range(1, channels + 1))]
    steps.append(Step(channels, 'silence', None, 'all channels digital silence: NOTHING should sound anywhere', ()))
    return tuple(steps)


def evaluate(plan: tuple, observed: dict, hardware_mixer_note: str | None = None) -> dict:
    """`observed`: {step index: tuple of jack labels that carried sound}. Returns one result per step and the overall status. A step with
    no entry is INCOMPLETE (never assumed silent)."""
    results, ok = [], True
    for st in plan:
        if st.index not in observed:
            results.append({'step': st.index, 'channel': st.channel, 'result': 'INCOMPLETE', 'heard': None})
            ok = False
            continue
        heard = tuple(dict.fromkeys(observed[st.index]))
        if st.kind == 'silence':
            res = 'OK' if not heard else 'SILENCE_VIOLATED'
        elif not heard:
            res = 'NOT_HEARD'
        elif len(heard) > 1:
            res = 'MIRRORED'
        elif st.expected_jacks and heard[0] not in st.expected_jacks:
            res = 'WRONG_JACK'
        else:
            res = 'OK'
        ok &= res == 'OK'
        results.append({'step': st.index, 'channel': st.channel, 'result': res, 'heard': list(heard)})
    # a jack that answered two different channels is another form of mirroring, found only across steps
    by_jack: dict = {}
    for r in results:
        if r['result'] == 'OK' and r['channel'] is not None:
            by_jack.setdefault(r['heard'][0], []).append(r['channel'])
    shared = {j: c for j, c in by_jack.items() if len(c) > 1}
    if shared:
        ok = False
    return {'schema': SCHEMA, 'status': STATUS_CANDIDATE if ok else 'not-verified', 'complete_and_consistent': ok,
            'results': results, 'shared_jacks': {j: list(c) for j, c in shared.items()},
            'hardware_mixer_note': hardware_mixer_note,
            'note': 'an operator observation in an experiment; never a physical qualification (that needs a dated acceptance record)'}


def channel_jacks(plan: tuple, evaluation: dict) -> dict:
    """{stream channel: jack label} for channels that came out OK. Anything else is absent: unknown stays unknown."""
    return {r['channel']: r['heard'][0] for r in evaluation['results'] if r['result'] == 'OK' and r['channel'] is not None}


def candidate_profile(stable_id: str, rates: tuple, channels: int, bus_map: tuple, evaluation: dict) -> DeviceProfile:
    """A profile for EXPERIMENT-SCOPE admission only: `Verification.SIMULATED` ('evidence of the contract only') and only when the
    evaluation is complete and consistent; otherwise UNVERIFIED, which the V5 admission refuses. It is never PHYSICAL, so PERFORMANCE
    purpose still refuses it (`MAPPING_UNVERIFIED`)."""
    v = Verification.SIMULATED if evaluation.get('complete_and_consistent') else Verification.UNVERIFIED
    return DeviceProfile(stable_id, tuple(rates), channels, tuple((b, tuple(c)) for b, c in bus_map), v)


# ---- the observation record: what a real two-bus run is bound to -----------------------------------------------------------------
# A routing observation is only meaningful for the device, endpoint, access path and stream shape it was made on. The record carries all
# of them, and a real I01/I04/I05 run refuses it unless every one matches what is observed NOW. Volatile ALSA card numbers are
# recorded for information and never compared.
STRONG_IDENTITY = ('serial', 'port')


def device_identity(rec) -> dict:
    """The identity of a discovered card for a record: the vendor:product with the serial or the USB port path (as strong as the device
    allows) and the strength itself. `card_index` is volatile and informational only."""
    if rec is None:
        return None                      # a null or fake device has no identity: the record can never back a real run
    return {'usb_id': rec.usb_id, 'serial': rec.serial, 'usb_path': rec.usb_path, 'strength': rec.identity_strength,
            'key': rec.identity_key, 'card_id': rec.card_id, 'card_index': rec.card_index}


def build_record(evaluation: dict, *, device, target: str, granted, bus_map: tuple) -> dict:
    """The evaluation plus everything it was observed on. `granted` is what the driver reported (`output.Granted`): its `source` and
    `hardware_properties` say whether the figures were read back and whether they describe the hardware or only the client stream."""
    parts = O.parse_target(target)
    rec = dict(evaluation)
    rec.update({
        'device_identity': device_identity(device),
        'endpoint': {'target': target, 'access': parts[0] if parts else 'null', 'pcm_device': parts[2] if parts else None},
        'stream': {'channels': granted.channels, 'rate': granted.rate, 'format': granted.fmt, 'period_frames': granted.period_frames,
                   'buffer_frames': granted.buffer_frames, 'source': granted.source, 'hardware_properties': granted.hardware_properties},
        'bus_map': [[b, list(c)] for b, c in bus_map],
        'channel_to_jack': {str(k): v for k, v in channel_jacks((), evaluation).items()},
    })
    return rec


def validate_record(record, *, device, target: str, granted, rate: int, channels: int, fmt: str, bus_map: tuple) -> list:
    """Every reason a recorded observation cannot back a real run on the device and stream observed NOW. An empty list means the
    record is consistent with it; it is still only an operator-observed CANDIDATE, never `Verification.PHYSICAL`."""
    if not isinstance(record, dict):
        return ['the mapping record is not a JSON object']
    why = []
    if record.get('schema') != SCHEMA:
        why.append(f'unknown record schema {record.get("schema")!r} (expected {SCHEMA})')
    if record.get('status') != STATUS_CANDIDATE or record.get('complete_and_consistent') is not True:
        why.append('the mapping observation is not complete and consistent')
    results = record.get('results')
    if not isinstance(results, list) or not results:
        why.append('the record has no per-step results')
        results = []
    if any(not isinstance(r, dict) or r.get('result') != 'OK' for r in results):
        why.append('not every step of the mapping observation was OK')
    if record.get('shared_jacks'):
        why.append('one jack answered more than one channel (mirroring)')
    seen = {str(r['channel']): r['heard'][0] for r in results if isinstance(r, dict) and r.get('result') == 'OK' and r.get('channel') is not None
            and isinstance(r.get('heard'), list) and len(r['heard']) == 1}
    if record.get('channel_to_jack') != seen:
        why.append('the channel-to-jack table contradicts the step results')
    needed = {str(c) for _, cs in bus_map for c in cs}
    if not needed <= set(seen):
        why.append(f'channels {sorted(needed - set(seen))} have no single-jack observation')
    if not (isinstance(record.get('hardware_mixer_note'), str) and record['hardware_mixer_note'].strip()):
        why.append('the hardware mixer / monitor / phones settings used were not recorded')
    ident = record.get('device_identity') if isinstance(record.get('device_identity'), dict) else {}
    if device.identity_strength not in STRONG_IDENTITY:
        why.append(f'the selected device has only {device.identity_strength!r} identity: a routing observation cannot be tied to it')
    elif ident.get('strength') != device.identity_strength or ident.get('key') != device.identity_key:
        why.append('the record was made on a different device (identity differs)')
    parts = O.parse_target(target)
    ep = record.get('endpoint') if isinstance(record.get('endpoint'), dict) else {}
    if parts is None or ep.get('access') != parts[0]:
        why.append(f'the record was observed through the {ep.get("access")!r} access path, this run uses {parts[0] if parts else target!r}')
    if parts is not None and ep.get('pcm_device') != parts[2]:
        why.append(f'the record is for PCM endpoint {ep.get("pcm_device")!r}, this run uses {parts[2]}')
    st = record.get('stream') if isinstance(record.get('stream'), dict) else {}
    seen_now = {'channels': granted.channels, 'rate': granted.rate, 'format': granted.fmt}
    want = {'channels': channels, 'rate': rate, 'format': fmt}
    for k in ('channels', 'rate', 'format'):
        if seen_now[k] is None:
            why.append(f'the {k} of the stream could not be read back from the driver: not verified')
        elif st.get(k) != seen_now[k] or seen_now[k] != want[k]:
            why.append(f'stream {k}: record {st.get(k)!r}, observed now {seen_now[k]!r}, requested {want[k]!r}')
    if granted.source != 'queried':
        why.append(f'the stream parameters are {granted.source!r}, not read back from a real driver')
    if st.get('hardware_properties') is not granted.hardware_properties:
        why.append('the record and this run differ in whether the figures describe the hardware or only the client stream')
    reported = device.reported_channels
    if reported and max(reported) < channels:
        why.append(f'the interface reports only {max(reported)}-channel playback: a {channels}-channel two-bus run is not supported on it')
    if [[b, list(c)] for b, c in bus_map] != record.get('bus_map'):
        why.append('the bus map of the record is not the one this experiment routes')
    return why


def profile_from_record(record: dict, stable_id: str, rates: tuple, channels: int) -> DeviceProfile:
    """The profile of a validated record: `Verification.SIMULATED` (experiment scope: operator-observed candidate). It is never PHYSICAL,
    so PERFORMANCE admission still refuses it."""
    return DeviceProfile(stable_id, tuple(rates), channels, tuple((b, tuple(c)) for b, c in record['bus_map']), Verification.SIMULATED)
