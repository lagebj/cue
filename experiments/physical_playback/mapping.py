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

SCHEMA = 'cue-v6-routing-record/1'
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
