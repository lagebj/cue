"""Builds the experimental rig (V5 lifecycle + an OutputDevice) and runs the named I01/I05 scenarios.

A scenario on the FAKE device is simulated evidence; on ALSA `null` it is null-device evidence (the ALSA null PCM does not pace in real
time, so latency and xrun results from it mean nothing); on a real device it is physical evidence ONLY for what the device itself
reported, and alignment still needs a loopback or external capture (`analyse`)."""
from cue.domain.model import Asset, Termination
from cue.domain.prepared import PreparedCueEngine, SimCue
from cue.schedule.devices import DeviceProfile, Verification
from cue.schedule.sim import Faults, SimulatedPlayback
from cue.status import AudioStatus

from . import measure, output as O, pcm, playback as PB, scenario

ROUTE = {'A': (1, 2), 'B': (3, 4)}


def build_rig(device, *, rate=48000, channels=4, fmt='S32_LE', block=256, queue_blocks=3, cycles=None, target='null',
              verification=Verification.SIMULATED, card_id='experiment', profile=None, status=None, purpose=None):
    """`verification` SIMULATED means 'experiment scope, operator-observed or fixture'; PERFORMANCE admission still refuses it."""
    plan, data, markers = scenario.two_bus_cue(rate, cycles=cycles)
    prof = profile or DeviceProfile(card_id, (rate,), channels, tuple((b, c) for b, c in ROUTE.items()), verification)
    st = status or AudioStatus('ready', 'explicit', card_id, 'alsa/' + target, card_id, (card_id,))
    box = {'st': st}
    kind = Termination.OPERATOR_ENDED if cycles is None else Termination.FINITE
    eng = PreparedCueEngine([SimCue(plan.cue.cue_id, kind)])
    sp = SimulatedPlayback(eng, {plan.cue.cue_id: plan}, data, {prof.stable_id: prof}, lambda: box['st'], faults=Faults(abort_ack_delay=None, stop_all_fails=True),
                           domain_assets=[Asset(a.asset_id, a.asset_id + '.wav', a.digest) for a in plan.assets], **({'purpose': purpose} if purpose else {}))
    ph = PB.PhysicalPlayback(sp, device, O.OpenParams(target, rate, channels, fmt, block, block * 4), block_frames=block, queue_blocks=queue_blocks)
    ph.status_box = box                      # tests and the operator tool change what discovery reports through this one cell
    return ph, markers


def _pump_for(ph, seconds):
    n = max(1, int(seconds * ph.params.rate) // ph.block)
    return ph.pump(n)


def _summary(ph) -> dict:
    return {'engine_state': ph.pb.engine.state.value, 'silence_confirmed': ph.silence_confirmed, 'diagnostics': ph.diagnostics(),
            'log_tail': [(e.frame, e.kind, e.layer_id) for e in ph.pb.log[-12:]]}


def run_scenario(a, open_fn, dump) -> int:
    fake_faults = {}
    if a.scenario == 'underrun':
        fake_faults['underrun_at_write'] = 5
    if a.scenario == 'device-loss':
        fake_faults['lost_at_write'] = 5
    use_fake = a.device == 'null' and a.fake
    cycles = 3 if a.scenario == 'natural' else None
    if use_fake:
        dev = O.FakeOutput(capture_limit_frames=1 << 22, **fake_faults)
        ph, markers = build_rig(dev, rate=a.rate, channels=a.channels, fmt=a.format, block=a.period, cycles=cycles, target=a.device)
        ph.open()
    else:
        # the caller's open function performs the explicit device checks (discovery, identity, contention, granted parameters)
        dev, granted = open_fn(a, a.channels, a.rate)
        ph, markers = build_rig(dev, rate=a.rate, channels=a.channels, fmt=a.format, block=a.period, cycles=cycles, target=a.device)
        ph.granted = granted
    results, mark = [], 0
    try:
        stop_frame = None
        for c in range(a.cycles):
            if c:
                ph.pb.command('reset')              # re-arm the same cue (the operator's RESET); never automatic
            r = ph.go()
            entry = {'cycle': c, 'go': r.reason or 'started'}
            stop_frame = None
            if r.started:
                _pump_for(ph, a.seconds)
                stop_frame = ph.pb.session.now
                if a.scenario == 'abort':
                    ph.stop(); ph.stop()
                elif a.scenario == 'start-stop':
                    ph.stop()
                if a.scenario == 'natural':
                    stop_frame = None
                    while ph.running:
                        ph.pump(64)
                else:
                    _pump_for(ph, 0.5)
                entry['playout_drained'] = ph.finish() if ph.running is False and not ph.output_failed else None
            entry.update(_summary(ph))
            if use_fake:
                bpf = pcm.bytes_per_frame(a.format, a.channels)
                seg = bytes(dev.captured[mark:])
                mark = len(dev.captured)
                chans = pcm.deinterleave(seg, a.channels, a.format) if seg else []
                if chans:
                    upto = min(len(chans[0]), stop_frame if stop_frame is not None else len(chans[0]))
                    chans = [c[:upto] for c in chans]       # the span in which the authored markers are expected (before STOP)
                    exp = scenario.expected_onsets(markers, ROUTE, upto, cycles)
                    entry['alignment_digital'] = measure.analyse(chans, a.rate, a.period, exp, 'digital')
            results.append(entry)
            if ph.output_failed:
                break
    finally:
        ph.close()
    report = {'device': a.device, 'fake': use_fake, 'scenario': a.scenario, 'cycles': results,
              'evidence': 'simulated (fake device)' if use_fake else ('null-device (ALSA null PCM, not paced)' if a.device == 'null' else 'real device: driver-reported facts only')}
    dump(report, a.out)
    return 0


def soak(seconds: float, rate=48000, channels=4, fmt='S32_LE', block=256) -> dict:
    """DIGITAL long run on the fake device with bounded memory: the written blocks are analysed as they pass (onsets only) and never kept.
    It proves the scheduler, renderer and pump over a long span; it says nothing about any interface (evidence class `digital`)."""
    if not (isinstance(seconds, (int, float)) and 0 < seconds <= 4 * 3600):
        raise ValueError('soak duration out of range (at most 4 hours)')
    det = measure.StreamingOnsets(channels, 0.01, int(0.05 * rate))
    dev = O.FakeOutput(sink=lambda data: det.feed(pcm.deinterleave(data, channels, fmt)))
    ph, markers = build_rig(dev, rate=rate, channels=channels, fmt=fmt, block=block)
    ph.open()
    ph.go()
    total = int(seconds * rate) // block
    done = 0
    while done < total and ph.running:
        done += ph.pump(min(2048, total - done))
    frames = ph.stats.frames_rendered
    ph.stop()
    while ph.running:
        ph.pump(8)
    exp = scenario.expected_onsets(markers, ROUTE, frames)
    found = [[o for o in ch if o < frames] for ch in det.found]
    report = measure.analyse_onsets(found, rate, block, exp, 'digital')
    return {'evidence': 'digital soak on the fake device (bounded memory)', 'audio_seconds': frames / rate, 'engine_state': ph.pb.engine.state.value,
            'silence_confirmed': ph.silence_confirmed, 'pump': ph.stats.as_dict(), 'alignment_digital': report,
            'pulses_per_channel': {c: len(v) for c, v in exp.items()}}
