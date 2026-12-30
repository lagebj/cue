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
              verification=Verification.SIMULATED, card_id='experiment', profile=None, status=None, purpose=None, signal='markers'):
    """`verification` SIMULATED means 'experiment scope, operator-observed or fixture'; PERFORMANCE admission still refuses it. `signal`:
    'markers' (sparse pulses for alignment and drift, I01/I04) or 'tone' (a continuous tone for release and STOP, I05; operator-ended only)."""
    if signal == 'tone':
        if cycles is not None:
            raise ValueError('the release tone is operator-ended: it has no finite form')
        plan, data, markers = scenario.release_cue(rate)
    elif signal == 'markers':
        plan, data, markers = scenario.two_bus_cue(rate, cycles=cycles)
    else:
        raise ValueError(f'unknown signal {signal!r}')
    prof = profile or DeviceProfile(card_id, (rate,), channels, tuple((b, c) for b, c in ROUTE.items()), verification)
    st = status or AudioStatus('ready', 'explicit', card_id, 'alsa/' + target, card_id, (card_id,))
    box = {'st': st}
    kind = Termination.OPERATOR_ENDED if cycles is None else Termination.FINITE
    eng = PreparedCueEngine([SimCue(plan.cue.cue_id, kind)])
    sp = SimulatedPlayback(eng, {plan.cue.cue_id: plan}, data, {prof.stable_id: prof}, lambda: box['st'], faults=Faults(abort_ack_delay=None, stop_all_fails=True), executor_completion=True,
                           domain_assets=[Asset(a.asset_id, a.asset_id + '.wav', a.digest) for a in plan.assets], **({'purpose': purpose} if purpose else {}))
    ph = PB.PhysicalPlayback(sp, device, O.OpenParams(target, rate, channels, fmt, block, block * 4), block_frames=block, queue_blocks=queue_blocks)
    ph.status_box = box                      # tests and the operator tool change what discovery reports through this one cell
    ph.signal = signal
    return ph, markers


def _pump_for(ph, seconds):
    n = max(1, int(seconds * ph.params.rate) // ph.block)
    return ph.pump(n)


def _summary(ph) -> dict:
    return {'engine_state': ph.pb.engine.state.value, 'silence_confirmed': ph.silence_confirmed, 'diagnostics': ph.diagnostics(),
            'log_tail': [(e.frame, e.kind, e.layer_id) for e in ph.pb.log[-12:]]}


FAULT_EXPECTATIONS = {                  # scenario -> (engine state, silence confirmed by the device): the defined behaviour of an injected fault
    'underrun': ('error', True),        # the fake stays healthy: its drop works, so the device itself confirms the silence
    'device-loss': ('error', False),    # the device vanished: it cannot confirm anything, silence stays OWED and GO is refused
}


class Opened:
    """What the explicit open step observed: the device, the granted stream, the discovered card (None for null/fake) and the profile
    of a validated routing record (None for null/fake: those run with a labelled synthetic experiment profile)."""
    def __init__(self, dev, granted, device=None, profile=None, card_id='experiment', mapping_evidence='none (fake or null device)', attestation=None):
        self.dev, self.granted, self.device, self.profile, self.card_id, self.mapping_evidence = dev, granted, device, profile, card_id, mapping_evidence
        self.attestation = attestation


def _cycle(ph, a, c, entry, route, markers, cycles) -> str | None:
    """One GO..end cycle. Returns a description of an UNEXPECTED problem, or None. Never re-arms or retries by itself."""
    r = ph.go()
    entry['go'] = r.reason or 'started'
    if not r.started:
        return f'cycle {c}: GO refused ({r.reason})'
    stop_frame = None
    if a.scenario == 'natural':
        while ph.running:
            ph.pump(64)
    else:
        n = max(1, int(a.seconds * ph.params.rate) // ph.block)
        ph.pump(n)
        stop_frame = ph.pb.session.now if ph.pb.session is not None else None
        if ph.running and not ph.output_failed:
            ph.stop()
            if a.scenario == 'abort' and ph.running and not ph.output_failed:
                ph.stop()                                   # the second STOP is the hard abort
        while ph.running:
            ph.pump(8)                                      # the release ramp and the bounded wait for the output to END
    entry['stop_frame'] = stop_frame
    eng = ph.pb.engine
    if ph.output_failed:
        return f'cycle {c}: the output failed ({"; ".join(ph.stats.failures[-2:])})'
    if eng.termination_unconfirmed or ph.pb.awaiting_executor:
        return f'cycle {c}: the end of the output was not confirmed'
    return None


def run_scenario(a, opened, dump, scratch_root=None) -> int:
    """Run the named scenario for a.cycles cycles. Exit status: 0 only when every cycle ended with CONFIRMED termination (or, for a
    fault-injection scenario, the defined fault behaviour was observed); 1 on any unexpected failure, which also STOPS further cycles;
    130 when interrupted. The failure stays visible in the report either way."""
    use_fake = a.device == 'null' and a.fake
    cycles = 3 if a.scenario == 'natural' else None
    profile = opened.profile
    route = dict(profile.bus_map) if profile is not None else ROUTE
    signal = getattr(a, 'signal', 'markers')
    ph, markers = build_rig(opened.dev, rate=a.rate, channels=a.channels, fmt=a.format, block=a.period, cycles=cycles, target=a.device,
                            card_id=opened.card_id, profile=profile, signal=signal)
    ph.granted, ph.output_failed = opened.granted, False
    results, mark, unexpected, interrupted = [], 0, None, False
    dev = opened.dev
    try:
        for c in range(a.cycles):
            entry = {'cycle': c}
            if c:
                if ph.output_failed or ph.pb.engine.termination_unconfirmed or ph.running:
                    unexpected = f'cycle {c}: not re-armed because termination of the previous cycle is not confirmed'
                    break
                ph.pb.command('reset')                      # the operator's RESET re-arms the same cue; never automatic
            problem = _cycle(ph, a, c, entry, route, markers, cycles)
            entry.update(_summary(ph))
            entry['stop_timeline'] = ph.stop_timeline()
            if use_fake and dev.captured and signal == 'markers':
                bpf = pcm.bytes_per_frame(a.format, a.channels)
                seg = bytes(dev.captured[mark:])
                mark = len(dev.captured)
                chans = pcm.deinterleave(seg, a.channels, a.format) if seg else []
                if chans:
                    stop_frame = entry.get('stop_frame')
                    upto = min(len(chans[0]), stop_frame if stop_frame is not None else len(chans[0]))
                    chans = [x[:upto] for x in chans]       # the span in which the authored markers are expected (before STOP)
                    exp = scenario.expected_onsets(markers, route, upto, cycles)
                    entry['alignment_digital'] = measure.analyse(chans, a.rate, a.period, exp, 'digital', expected_frames=upto, expected_rate=a.rate)
            results.append(entry)
            if problem:
                unexpected = problem
                break
    except KeyboardInterrupt:
        interrupted = True
    except Exception as e:                                  # noqa: BLE001 - recorded, visible, non-zero; never swallowed
        unexpected = f'unexpected {type(e).__name__}: {e}'
    final = {'engine_state': ph.pb.engine.state.value, 'silence_confirmed': ph.silence_confirmed, 'output_failed': ph.output_failed}
    shutdown = ph.shutdown()                                # requests termination if needed, records the acknowledgement, closes the stream
    fault = None
    if a.scenario in FAULT_EXPECTATIONS:
        state, silence = FAULT_EXPECTATIONS[a.scenario]
        seen = (final['engine_state'], bool(final['silence_confirmed']))
        fault = {'expected': {'engine_state': state, 'silence_confirmed': silence}, 'observed': {'engine_state': seen[0], 'silence_confirmed': seen[1]},
                 'as_defined': seen == (state, silence) and final['output_failed']}
        if fault['as_defined']:
            unexpected = None                               # the injected failure was the point of the run: validated, not hidden
        elif unexpected is None:
            unexpected = f'the injected {a.scenario} did not produce the defined behaviour'
    rc = 130 if interrupted else (1 if unexpected else 0)
    report = {'device': a.device, 'fake': use_fake, 'scenario': a.scenario, 'signal': signal, 'rate': a.rate, 'rc': rc, 'unexpected_failure': unexpected, 'interrupted': interrupted,
              'fault_injection': fault, 'final': final, 'shutdown': shutdown, 'cycles': results,
              'mapping_evidence': opened.mapping_evidence, 'operator_attestation': opened.attestation, 'granted': opened.granted.__dict__,
              'profile_verification': (profile.verification.value if profile is not None else 'synthetic experiment profile (simulated)'),
              'stream_properties_describe': 'the hardware' if opened.granted.hardware_properties else 'the CLIENT stream only (a conversion-capable access path): not proof of the hardware',
              'evidence': 'simulated (fake device)' if use_fake else ('null-device (ALSA null PCM, not paced)' if a.device == 'null' else 'real device: driver-reported facts only')}
    dump(report, a.out)
    return rc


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
    report = measure.analyse_onsets(found, rate, block, exp, 'digital', capture_frames=frames, expected_frames=frames, expected_rate=rate)
    return {'evidence': 'digital soak on the fake device (bounded memory)', 'audio_seconds': frames / rate, 'engine_state': ph.pb.engine.state.value,
            'silence_confirmed': ph.silence_confirmed, 'pump': ph.stats.as_dict(), 'alignment_digital': report,
            'pulses_per_channel': {c: len(v) for c, v in exp.items()}}
