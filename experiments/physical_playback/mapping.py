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

from . import output as O, signals

SCHEMA = 'cue-v6-routing-record/3'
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
    missing = []
    if not (isinstance(hardware_mixer_note, str) and hardware_mixer_note.strip()):
        ok = False                                      # the mixer / monitor / phones state is part of what a jack observation means
        missing.append('hardware_mixer_note')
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
            'results': results, 'shared_jacks': {j: list(c) for j, c in shared.items()}, 'missing': missing,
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


# What a record lets the machine verify, and what only the operator can attest. A routing record is a bundle of both, and the CLI says so.
MACHINE_VERIFIABLE = (
    'the device identity (vendor:product plus serial or USB port path) discovered now equals the recorded one',
    'the PCM endpoint, the access path and the stream (channels, rate, format) READ BACK now equal the recorded ones',
    'every step of the plan was played to its end: all frames submitted, the DEVICE reported the drain finished, no underrun, the stop confirmed',
    'the step identities, the one-jack-per-channel table and the bus map are complete, consistent and free of mirroring',
)
OPERATOR_ATTESTED = (
    'which physical jack carried each channel (a listening or metering observation)',
    'the hardware mixer, monitor and phones switch settings that were in force during the observation, and that they are STILL in force',
)
MAX_LABEL = 64


def expected_step_frames(step: Step, rate: int) -> int:
    """The frames a COMPLETE step submits, from the signal arithmetic (never from what a run reports about itself)."""
    return signals.step_total_frames(step.channel, rate) if step.kind == 'channel' else signals.silence_total_frames(signals.SILENCE_STEP_S, rate)


def build_record(evaluation: dict, *, device, target: str, granted, bus_map: tuple, steps_played: dict | None = None,
                 interrupted: bool = False, problem: str | None = None) -> dict:
    """The evaluation plus everything it was observed on. `granted` is what the driver reported (`output.Granted`): its `source` and
    `hardware_properties` say whether the figures were read back and whether they describe the hardware or only the client stream.
    `steps_played` is the playback result of EVERY step (`output.play_blocks`), `interrupted`/`problem` the run's own outcome. A run that
    was interrupted, failed, left a step unplayed or lacks the mixer note is `not-verified`, whatever the operator typed."""
    parts = O.parse_target(target)
    rec = dict(evaluation)
    rec.update({
        'device_identity': device_identity(device),
        'endpoint': {'target': target, 'access': parts[0] if parts else 'null', 'pcm_device': parts[2] if parts else None},
        'stream': {'channels': granted.channels, 'rate': granted.rate, 'format': granted.fmt, 'period_frames': granted.period_frames,
                   'buffer_frames': granted.buffer_frames, 'source': granted.source, 'hardware_properties': granted.hardware_properties},
        'bus_map': [[b, list(c)] for b, c in bus_map],
        'channel_to_jack': {str(k): v for k, v in channel_jacks((), evaluation).items()},
        'steps_played': {str(k): v for k, v in (steps_played or {}).items()},
        'interrupted': bool(interrupted), 'problem': problem,
        'evidence_basis': {'machine_verifiable': list(MACHINE_VERIFIABLE), 'operator_attested': list(OPERATOR_ATTESTED)},
    })
    if problem or interrupted:
        rec['status'], rec['complete_and_consistent'] = 'not-verified', False
    return rec


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _label_ok(v) -> bool:
    return isinstance(v, str) and v == v.strip() and 0 < len(v) <= MAX_LABEL


def validate_record(record, *, device, target: str, granted, rate: int, channels: int, fmt: str, bus_map: tuple) -> list:
    """Every reason a recorded observation cannot back a real run on the device and stream observed NOW. The record's own summary flags
    (`status`, `complete_and_consistent`) are NOT trusted: the evidence is reconstructed from the plan, the per-step results and the
    playback results. A malformed, incomplete or contradictory record is a list of refusals, never a partial success. An empty list means
    the record is consistent with the device now; it is still only an operator-observed CANDIDATE, never `Verification.PHYSICAL`."""
    if not isinstance(record, dict):
        return ['the mapping record is not a JSON object']
    why: list = []
    try:
        _check_record(record, why, device, target, granted, rate, channels, fmt, bus_map)
    except Exception as e:                      # noqa: BLE001 - whatever its shape, a record that cannot be read is refused
        why.append(f'the record is malformed ({type(e).__name__})')
    return why


def _check_record(record, why, device, target, granted, rate, channels, fmt, bus_map) -> None:
    if record.get('schema') != SCHEMA:
        why.append(f'unknown record schema {record.get("schema")!r} (expected {SCHEMA})')
        return                                  # an unknown shape is not interpreted further
    # -- the run's own outcome, and contradictions between the flags
    if record.get('interrupted') is not False:
        why.append('the mapping run was interrupted (or does not say it was not)')
    if record.get('problem') is not None:
        why.append(f'the mapping run recorded a problem: {record.get("problem")!r}')
    if record.get('status') != STATUS_CANDIDATE or record.get('complete_and_consistent') is not True:
        why.append('the mapping observation is not complete and consistent')
    if record.get('status') == STATUS_CANDIDATE and (record.get('problem') is not None or record.get('interrupted') is not False):
        why.append('contradictory record: it is marked a candidate although the run recorded a problem or an interruption')
    if not (isinstance(record.get('hardware_mixer_note'), str) and record['hardware_mixer_note'].strip()):
        why.append('the hardware mixer / monitor / phones settings used were not recorded')
    # -- the plan, reconstructed from the stream and the bus map (never from the record)
    bus_channels = [c for _, cs in bus_map for c in cs]
    if len(set(bus_channels)) != len(bus_channels) or not all(_is_int(c) and 1 <= c <= channels for c in bus_channels):
        why.append('the bus map assigns a channel twice or outside the stream (mirroring or an impossible assignment)')
        return
    plan = build_plan(channels, bus_map)
    results = record.get('results')
    if not isinstance(results, list):
        why.append('the record has no per-step results')
        return
    ids = [r.get('step') if isinstance(r, dict) else None for r in results]
    if not all(_is_int(i) for i in ids) or ids != [s.index for s in plan]:
        why.append(f'the step identities are {ids}, the plan has {[s.index for s in plan]}: a step is missing, duplicated or out of order')
        return
    jacks: dict = {}
    for st, r in zip(plan, results):
        if r.get('channel') != st.channel:
            why.append(f'step {st.index} observes channel {r.get("channel")!r}, the plan has {st.channel!r}')
        if r.get('result') != 'OK':
            why.append(f'step {st.index} is {r.get("result")!r}, not OK')
        heard = r.get('heard')
        if not isinstance(heard, list) or not all(_label_ok(h) for h in heard):
            why.append(f'step {st.index} has no valid jack observation')
        elif st.kind == 'silence' and heard:
            why.append('sound was heard during the all-channel silence step')
        elif st.kind == 'channel' and len(heard) != 1:
            why.append(f'channel {st.channel} was heard on {len(heard)} jacks: exactly one is required (mirroring or no signal)')
        elif st.kind == 'channel':
            jacks[st.channel] = heard[0]
    by_jack: dict = {}
    for ch, j in jacks.items():
        by_jack.setdefault(j, []).append(ch)
    for j, cs in by_jack.items():
        if len(cs) > 1:
            why.append(f'jack {j!r} carried channels {cs}: one jack answers more than one channel (mirroring)')
    if record.get('shared_jacks'):
        why.append('the record itself reports a shared jack')
    if record.get('channel_to_jack') != {str(c): j for c, j in jacks.items()}:
        why.append('the channel-to-jack table contradicts the step results')
    if [[b, list(c)] for b, c in bus_map] != record.get('bus_map'):
        why.append('the bus map of the record is not the one this experiment routes')
    # -- the playback result of EVERY step: submitted completely, drained by the device, no underrun, stopped, not skipped or interrupted
    played = record.get('steps_played')
    if not isinstance(played, dict) or set(played) != {str(s.index) for s in plan}:
        why.append('the playback result of at least one step is missing (or unknown steps are present)')
        played = {}
    for st in plan:
        r = played.get(str(st.index))
        if r is None:
            continue
        want = expected_step_frames(st, rate)
        if not isinstance(r, dict) or r.get('skipped'):
            why.append(f'step {st.index} was skipped or has no playback result')
        elif not (r.get('completed') is True and r.get('error') is None and r.get('interrupted') is False and r.get('drain_started') is True
                  and r.get('drained') is True and r.get('underrun') is False and r.get('stopped') is True and r.get('submitted_all') is True):
            why.append(f'step {st.index} was not played to its end (drained={r.get("drained")!r}, underrun={r.get("underrun")!r}, '
                       f'stopped={r.get("stopped")!r}, error={r.get("error")!r}): a discarded or failed signal is not an observation')
        elif not (_is_int(r.get('frames')) and r['frames'] == r.get('expected_frames') == want):
            why.append(f'step {st.index} submitted {r.get("frames")!r} frames, a complete step is {want}')
    # -- the device, endpoint, access path and stream observed NOW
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
    if st.get('source') != 'queried':
        why.append(f'the stream parameters of the record are {st.get("source")!r}, not read back from a driver: provenance is not hardware')
    if granted.source != 'queried':
        why.append(f'the stream parameters are {granted.source!r}, not read back from a real driver')
    if st.get('hardware_properties') is not granted.hardware_properties:
        why.append('the record and this run differ in whether the figures describe the hardware or only the client stream')
    if st.get('hardware_properties') is not (ep.get('access') == 'hw'):
        why.append('the record claims figures that describe the hardware through an access path that may convert (plughw, null), or the reverse')
    reported = device.reported_channels
    if reported and max(reported) < channels:
        why.append(f'the interface reports only {max(reported)}-channel playback: a {channels}-channel two-bus run is not supported on it')


def profile_from_record(record: dict, stable_id: str, rates: tuple, channels: int) -> DeviceProfile:
    """The profile of a validated record: `Verification.SIMULATED` (experiment scope: operator-observed candidate). It is never PHYSICAL,
    so PERFORMANCE admission still refuses it."""
    return DeviceProfile(stable_id, tuple(rates), channels, tuple((b, tuple(c)) for b, c in record['bus_map']), Verification.SIMULATED)
