"""python3 -m experiments.physical_playback <command>  (operator-run investigation tooling; see docs/PHYSICAL-PLAYBACK-RUNBOOK.md)

Read-only and silent by default: `discover`, `compare`, `mapping-plan`, `mapping-evaluate`, `analyse`, `bench`, and `play-test`
against the default device `null`. Only `mapping-run` and `play-test --device hw:...` can make a sound, and only with --operator-armed
in an interactive terminal with a typed confirmation per step."""
import argparse
import json
import re
import sys
import time

from . import discovery, mapping, measure, output as O, pcm, safety, scenario, signals

_HW = re.compile(r'^(?:plug)?hw:CARD=([A-Za-z0-9_\-]+),DEV=\d+$')


def _dump(obj, out):
    text = json.dumps(obj, indent=2, sort_keys=True)
    if out:
        path = safety.check_scratch(out)
        with open(path, 'x', encoding='utf-8') as f:
            f.write(text + '\n')
        print(f'written: {path}')
    else:
        print(text)


def cmd_discover(a):
    snap = discovery.read_snapshot(a.proc, a.sys)
    _dump(snap.to_dict(), a.out)
    return 0


def cmd_compare(a):
    def load(p):
        with open(p, encoding='utf-8') as f:
            d = json.load(f)
        cards = tuple(discovery.DeviceRecord(
            c['card_id'], c['card_index'], c['long_name'], c['usb_id'], c['serial'], c['usb_path'],
            tuple(discovery.PcmEndpoint(x['device'], x['name'], x['in_use']) for x in c['pcms']),
            tuple(discovery.Altset(x['format'], x['channels'], tuple(x['rates']), x['channel_map']) for x in c['altsets']), tuple(c['warnings']))
            for c in d['cards'])
        return discovery.Snapshot(cards, d['indeterminate'], d['detail'])
    for kind, cid, detail in discovery.compare(load(a.before), load(a.after)):
        print(f'{kind:18} {cid:16} {detail}')
    return 0


def _plan(a):
    bus_map = (('A', (1, 2)), ('B', (3, 4))) if a.channels >= 4 else (('A', (1, 2)),)
    return mapping.build_plan(a.channels, bus_map)


def cmd_mapping_plan(a):
    print(safety.SAFETY_TEXT)
    for s in _plan(a):
        print(f'step {s.index}: {s.label} (about {signals.duration_s(s.channel):.1f} s)' if s.channel else f'step {s.index}: {s.label}')
    return 0


def cmd_mapping_evaluate(a):
    with open(a.answers, encoding='utf-8') as f:
        answers = json.load(f)
    observed = {int(k): tuple(v) for k, v in answers['observed'].items()}
    ev = mapping.evaluate(_plan(a), observed, answers.get('hardware_mixer_note'))
    _dump(ev, a.out)
    return 0 if ev['complete_and_consistent'] else 2


def _open(a, channels, rate):
    m = _HW.match(a.device) if a.device != 'null' else None
    if a.device != 'null':
        if not m:
            raise safety.Refused('--device must be hw:CARD=<id>,DEV=<n> (or plughw:) or null: no default device exists')
        snap = discovery.read_snapshot(a.proc, a.sys)
        sel = discovery.select(snap, m.group(1), a.expect_usb_path, a.expect_serial)
        if sel.record is None:
            raise safety.Refused(sel.refusal)
        if any(p.in_use for p in sel.record.pcms):
            raise safety.Refused('the kernel reports a playback substream OPEN: stop whatever holds the device yourself (see the runbook)')
    dev = O.FakeOutput() if a.device == 'null' and a.fake else O.AlsaOutput()
    p = O.OpenParams(a.device, rate, channels, a.format, a.period, a.buffer)
    g = dev.open(p)
    O.verify_granted(p, g)
    return dev, g


def cmd_mapping_run(a):
    safety.require_arming(a.operator_armed, a.device)
    out = safety.check_scratch(a.out)
    print(safety.SAFETY_TEXT)
    plan = _plan(a)
    dev, g = _open(a, a.channels, a.rate)
    observed = {}
    try:
        for s in plan:
            if not safety.confirm_each(f'step {s.index}: {s.label}'):
                continue
            blocks = (signals.step_blocks(s.channel, a.channels, a.rate, a.format, a.level) if s.channel
                      else signals.silence_blocks(2.0, a.channels, a.rate, a.format))
            try:
                for b in blocks:
                    dev.write(b)
            except KeyboardInterrupt:
                dev.drop()
                raise
            dev.drop()
            heard = input('  which output jacks carried sound? (your labels, comma separated; empty = none): ').strip()
            observed[s.index] = tuple(x.strip() for x in heard.split(',') if x.strip())
    finally:
        dev.drop()
        dev.close()
    note = input('note the interface mixer / monitor / phones switch settings used: ').strip() or None
    ev = mapping.evaluate(plan, observed, note)
    ev['device'] = a.device
    ev['granted'] = g.__dict__
    with open(out, 'x', encoding='utf-8') as f:
        json.dump(ev, f, indent=2, sort_keys=True)
    print(f'written: {out}  status: {ev["status"]}')
    return 0 if ev['complete_and_consistent'] else 2


def cmd_analyse(a):
    with open(a.expected, encoding='utf-8') as f:
        spec = json.load(f)
    exp = {int(k): v for k, v in spec['expected'].items()}
    shift = spec.get('latency_frames', 0)         # a calibrated loopback latency, stated by the operator, removed explicitly
    exp = {k: [x + shift for x in v] for k, v in exp.items()}
    rate, frames, det = measure.stream_wav(a.capture, a.threshold)          # bounded memory: an hour-long capture is fine
    rep = measure.analyse_onsets(det.found, rate, spec.get('block_frames', 256), exp, a.evidence_class)
    rep['capture_frames'] = frames
    _dump(rep, a.out)
    return 0


def cmd_soak(a):
    from .runner import soak
    _dump(soak(a.seconds), a.out)
    return 0


def cmd_bench(a):
    """CPU cost of the reference renderer and the PCM path in THIS environment. Not an OptiPlex measurement."""
    from .bench import run
    _dump(run(a.seconds), a.out)
    return 0


def cmd_expected(a):
    """The authored expectation file for `analyse`: pulse onsets from authored arithmetic only (never read back from the renderer)."""
    from .runner import ROUTE
    plan, _, markers = scenario.two_bus_cue(a.rate)
    total = int(a.seconds * a.rate)
    exp = scenario.expected_onsets(markers, ROUTE, total)
    _dump({'expected': {str(k): v for k, v in exp.items()}, 'latency_frames': a.latency_frames, 'block_frames': a.period,
           'note': 'frames from the start of the cue; latency_frames is YOUR calibrated loopback latency, added to every expectation'}, a.out)
    return 0


def cmd_play_test(a):
    from .runner import run_scenario
    if a.scenario in ('underrun', 'device-loss') and not (a.device == 'null' and a.fake):
        raise safety.Refused('fault injection exists only on the fake device (--device null --fake); on hardware cause the fault physically, see the runbook')
    safety.require_arming(a.operator_armed, a.device)
    if a.device != 'null':
        print(safety.SAFETY_TEXT)
        if not safety.confirm_each('play the two-bus test cue'):
            return 1
    return run_scenario(a, _open, _dump)


def build_parser():
    p = argparse.ArgumentParser(prog='python3 -m experiments.physical_playback', description=__doc__.split('\n')[0])
    p.add_argument('--proc', default='/proc/asound')
    p.add_argument('--sys', default='/sys/class/sound')
    sub = p.add_subparsers(dest='cmd', required=True)

    def add(name, fn, **kw):
        s = sub.add_parser(name, help=kw.get('help'))
        s.set_defaults(fn=fn)
        s.add_argument('--out', required=kw.get('out_required', False))
        return s

    add('discover', cmd_discover, help='read-only device enumeration (opens no stream, makes no sound)')
    s = add('compare', cmd_compare, help='identity differences between two discovery files')
    s.add_argument('before'); s.add_argument('after')
    s = add('mapping-plan', cmd_mapping_plan, help='print the channel test plan and safety text (silent)')
    s.add_argument('--channels', type=int, default=4)
    s = add('mapping-evaluate', cmd_mapping_evaluate, help='evaluate recorded operator observations (silent)')
    s.add_argument('--channels', type=int, default=4); s.add_argument('answers')
    for name, fn in (('mapping-run', cmd_mapping_run), ('play-test', cmd_play_test)):
        s = add(name, fn, out_required=name == 'mapping-run', help='SOUNDS a real output only with --operator-armed' if name != 'play-test' else 'two-bus playback test')
        s.add_argument('--device', required=True, help='hw:CARD=<id>,DEV=<n>, or null (no sound)')
        s.add_argument('--fake', action='store_true', help='with --device null: use the in-memory fake instead of the ALSA null PCM')
        s.add_argument('--operator-armed', action='store_true')
        s.add_argument('--expect-usb-path'); s.add_argument('--expect-serial')
        s.add_argument('--channels', type=int, default=4); s.add_argument('--rate', type=int, default=48000)
        s.add_argument('--format', default='S32_LE', choices=sorted(pcm.FORMATS))
        s.add_argument('--period', type=int, default=256); s.add_argument('--buffer', type=int, default=1024)
        if name == 'mapping-run':
            s.add_argument('--level', type=float, default=signals.DEFAULT_LEVEL_DBFS)
        else:
            s.add_argument('--scenario', default='start-stop', choices=('start-stop', 'abort', 'natural', 'underrun', 'device-loss'))
            s.add_argument('--seconds', type=float, default=2.0); s.add_argument('--cycles', type=int, default=1)
    s = add('analyse', cmd_analyse, help='alignment and drift from a capture (digital, loopback or external)')
    s.add_argument('capture'); s.add_argument('expected')
    s.add_argument('--evidence-class', required=True, choices=measure.EVIDENCE_CLASSES); s.add_argument('--threshold', type=float, default=0.01)
    s = add('expected', cmd_expected, help='write the authored expected-onsets file for `analyse` (silent)')
    s.add_argument('--seconds', type=float, required=True); s.add_argument('--rate', type=int, default=48000)
    s.add_argument('--period', type=int, default=256); s.add_argument('--latency-frames', type=int, default=0)
    s = add('soak', cmd_soak, help='bounded-memory DIGITAL long run on the fake device (no sound)')
    s.add_argument('--seconds', type=float, default=60.0)
    s = add('bench', cmd_bench, help='CPU cost of the reference renderer in this environment')
    s.add_argument('--seconds', type=float, default=2.0)
    return p


def main(argv=None):
    a = build_parser().parse_args(argv)
    try:
        return a.fn(a)
    except (safety.Refused, O.OutputError, signals.SignalRefused) as e:
        print(f'refused: {e}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
