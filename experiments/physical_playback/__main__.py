"""python3 -m experiments.physical_playback --scratch-root <dir> <command>  (operator-run investigation tooling; see docs/PHYSICAL-PLAYBACK-RUNBOOK.md)

Read-only and silent by default: `discover`, `compare`, `mapping-plan`, `mapping-evaluate`, `analyse`, `release-analyse`, `expected`,
`scratch-check`, `bench`, `soak`, and `play-test` against the device `null`. Only `mapping-run` and `play-test --device hw:...` can make a
sound, and only with --operator-armed in an interactive terminal with a typed confirmation per step. A real `play-test` additionally
needs a routing record from `mapping-run` that matches the device, endpoint, access path and stream observed now and whose every step
was played to its end; the operator then attests that the hardware mixer and monitor settings recorded with it are unchanged. Every
result is written exclusively into the operator's scratch root (resolved, never through a link), and every limit is validated before a
device is opened. Nothing here is a qualification: results are evidence of the class they are labelled with."""
import argparse
import json
import re
import sys

from . import discovery, limits, mapping, measure, output as O, pcm, safety, scenario, signals

_HW = re.compile(r'^(?:plug)?hw:CARD=([A-Za-z0-9_\-]+),DEV=\d+$')


def make_device(a):
    """The device for a command. A seam so integrated tests can inject a fault-injecting fake; `null` + --fake is the in-memory fake,
    anything else is libasound."""
    if a.device == 'null' and getattr(a, 'fake', False):
        faults = {'underrun': {'underrun_at_write': 5}, 'device-loss': {'lost_at_write': 5}}.get(getattr(a, 'scenario', None), {})
        return O.FakeOutput(capture_limit_frames=1 << 22, **faults)
    return O.AlsaOutput()


def _dump(obj, out, root=None):
    text = json.dumps(obj, indent=2, sort_keys=True)
    if out:
        path = safety.write_exclusive(out, text + '\n', root)
        print(f'written: {path}')
    else:
        print(text)


def _early_out(a) -> None:
    """The destination is validated BEFORE any device is opened, any signal is generated or any long computation starts."""
    out = getattr(a, 'out', None)
    if out:
        safety.check_scratch(out, a.scratch_root)


def _announce(what: str, total_s: float, detail: str) -> None:
    print(f'INTENDED SOUNDING: {what}: {detail}, about {total_s:.1f} s in total ({total_s / 60:.1f} min)', file=sys.stderr)


def cmd_discover(a):
    _early_out(a)
    snap = discovery.read_snapshot(a.proc, a.sys)
    _dump(snap.to_dict(), a.out, a.scratch_root)
    return 0


def cmd_compare(a):
    def load(p):
        d = limits.read_json(p)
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
    return mapping.build_plan(a.channels, bus_map), bus_map


def cmd_mapping_plan(a):
    print(safety.SAFETY_TEXT)
    plan, _ = _plan(a)
    for s in plan:
        print(f'step {s.index}: {s.label} (about {signals.duration_s(s.channel):.1f} s)' if s.channel else f'step {s.index}: {s.label}')
    return 0


def cmd_mapping_evaluate(a):
    _early_out(a)
    answers = limits.read_json(a.answers)
    observed = {int(k): tuple(v) for k, v in answers['observed'].items()}
    plan, _ = _plan(a)
    ev = mapping.evaluate(plan, observed, answers.get('hardware_mixer_note'))
    ev['note_identity'] = 'offline evaluation: it carries no device identity and cannot back a real play-test (only mapping-run records can)'
    _dump(ev, a.out, a.scratch_root)
    return 0 if ev['complete_and_consistent'] else 2


def _open(a, channels, rate):
    """The explicit open step: the named endpoint must exist on the selected interface, no stream is open elsewhere, and the parameters
    must be OBSERVED (read back) as requested and inside the experimental bounds."""
    card = None
    m = _HW.match(a.device) if a.device != 'null' else None
    if a.device != 'null':
        if not m:
            raise safety.Refused('--device must be hw:CARD=<id>,DEV=<n> (or plughw:) or null: no default device exists')
        snap = discovery.read_snapshot(a.proc, a.sys)
        sel = discovery.select(snap, m.group(1), a.expect_usb_path, a.expect_serial)
        if sel.record is None:
            raise safety.Refused(sel.refusal)
        card = sel.record
        want = O.parse_target(a.device)[2]
        if want not in {p.device for p in card.pcms}:
            raise safety.Refused(f'{a.device}: the interface has no playback PCM endpoint {want} (it has {sorted(p.device for p in card.pcms) or "none"})')
        if card.reported_channels and max(card.reported_channels) < channels:
            raise safety.Refused(f'the interface reports only {max(card.reported_channels)}-channel playback: a {channels}-channel run is not supported on it '
                                 '(a stereo-only interface is never mirrored or downmixed into a second bus)')
        if any(p.in_use for p in card.pcms):
            raise safety.Refused('the kernel reports a playback substream OPEN: stop whatever holds the device yourself (see the runbook)')
    dev = make_device(a)
    p = O.OpenParams(a.device, rate, channels, a.format, a.period, a.buffer)
    try:
        g = dev.open(p)
        O.verify_granted(p, g)
    except Exception:
        dev.close()
        raise
    from .runner import Opened
    return Opened(dev, g, card, None, card.card_id if card else 'experiment')


def _jacks_prompt() -> tuple:
    heard = input('  which output jacks carried sound? (your labels, comma separated; empty = none): ').strip()
    return tuple(x.strip() for x in heard.split(',') if x.strip())


def cmd_mapping_run(a):
    plan, bus_map = _plan(a)
    info = limits.mapping_plan(a, plan)
    safety.require_arming(a.operator_armed, a.device)
    _early_out(a)
    print(safety.SAFETY_TEXT, file=sys.stderr)
    _announce('mapping-run', info['total_sounding_s'], f'{info["steps"]} steps at {info["level_dbfs"]} dBFS')
    op = _open(a, a.channels, a.rate)
    dev, observed, played, problem, interrupted = op.dev, {}, {}, None, False
    try:
        for s in plan:
            if not safety.confirm_each(f'step {s.index}: {s.label}'):
                played[s.index] = {'skipped': True, 'completed': False}
                continue
            blocks = (signals.step_blocks(s.channel, a.channels, a.rate, a.format, info['level_dbfs']) if s.channel
                      else signals.silence_blocks(limits.SILENCE_STEP_S, a.channels, a.rate, a.format))
            try:
                # the signal is submitted completely, then the DEVICE is asked to drain and its own report is awaited; only then is the stream stopped
                res = O.play_blocks(dev, blocks, expected_frames=mapping.expected_step_frames(s, a.rate))
            except KeyboardInterrupt:
                played[s.index] = {'interrupted': True, 'completed': False}
                interrupted = True                           # play_blocks already dropped the stream: the signal was DISCARDED, not completed
                break
            played[s.index] = res
            if not res['completed']:                         # a discarded, incomplete, underrun or failed signal is never an observation
                why = res['error'] or ('the device did not report the drain finished' if not res['drained'] else 'the stream stop was not confirmed')
                problem = f'step {s.index} was not played to its end ({why}): no further step is played'
                break
            observed[s.index] = _jacks_prompt()
    finally:
        dev.drop()
        dev.close()
    note = None if (problem or interrupted) else (input('note the interface mixer / monitor / phones switch settings used: ').strip() or None)
    ev = mapping.evaluate(plan, observed, note)
    rec = mapping.build_record(ev, device=op.device, target=a.device, granted=op.granted, bus_map=bus_map, steps_played=played,
                               interrupted=interrupted, problem=problem)
    _dump(rec, a.out, a.scratch_root)
    print(f'status: {rec["status"]}' + (f'  PROBLEM: {problem}' if problem else '') + ('  INTERRUPTED' if interrupted else '') +
          ('  MISSING: ' + ', '.join(rec['missing']) if rec.get('missing') else ''), file=sys.stderr)
    return 130 if interrupted else (1 if problem else (0 if rec['complete_and_consistent'] else 2))


def cmd_analyse(a):
    _early_out(a)
    thr = limits.number('--threshold', a.threshold, 0.0, 1.0)
    if thr <= 0:
        raise safety.Refused('--threshold must be greater than 0')
    cap = safety.check_existing(a.capture, a.scratch_root)
    spec = measure.validate_expected(limits.read_json(safety.check_existing(a.expected, a.scratch_root)))    # refuses with EVERY problem listed
    exp = spec['expected']
    rate, frames, det = measure.stream_wav(cap, thr)                    # bounded memory: an hour-long capture is fine
    found, layout = det.found, {'stream_channels': spec['stream_channels'], 'capture_channels': det.channels_in_capture}
    if a.capture_channel_map:
        cm = measure.parse_channel_map(a.capture_channel_map, exp, det.channels_in_capture)    # one-to-one, complete, nothing overwritten
        found = [found[cm[k] - 1] if k in cm else [] for k in range(1, spec['stream_channels'] + 1)]
        layout['capture_channels'] = None                              # the operator stated the layout explicitly
    elif max(exp) > det.channels_in_capture:
        raise safety.Refused(f'the expectation uses channel {max(exp)}, the capture has {det.channels_in_capture} channels')
    rep = measure.analyse_onsets(found, rate, spec['block_frames'], exp, a.evidence_class, offset_frames=a.offset_frames,
                                 capture_frames=frames, expected_frames=spec['frames'], expected_rate=spec['rate'], **layout)
    rep['capture_frames_read'], rep['capture_header_frames'] = frames, det.header_frames
    if det.header_frames != frames:
        rep['problems'].append(f'the capture file ends after {frames} of the {det.header_frames} frames its header claims (truncated)')
        rep['all_conclusive_and_within_tolerance'] = False
    _dump(rep, a.out, a.scratch_root)
    return 0 if rep['all_conclusive_and_within_tolerance'] else 2


def cmd_release_analyse(a):
    """The audible end of the release tone in a loopback or external capture against the STOP timeline of the same play-test run (I05)."""
    _early_out(a)
    cap = safety.check_existing(a.capture, a.scratch_root)
    report = limits.read_json(safety.check_existing(a.report, a.scratch_root))
    channels = None
    if a.channels:
        channels = [limits.integer('--channels', int(x), 1, measure.MAX_CAPTURE_CHANNELS) for x in a.channels.split(',')]
    rate, frames, det = measure.stream_levels(cap)
    rep = measure.release_analysis(det, rate, frames, report, a.cycle, a.evidence_class, channels)
    rep['capture_header_frames'] = det.header_frames
    if det.header_frames != frames:
        rep['problems'].append(f'the capture file ends after {frames} of the {det.header_frames} frames its header claims (truncated)')
        rep['conclusive'] = False
    _dump(rep, a.out, a.scratch_root)
    return 0 if rep['conclusive'] else 2


def cmd_soak(a):
    _early_out(a)
    from .runner import soak
    _dump(soak(limits.check_soak(a.seconds)), a.out, a.scratch_root)
    return 0


def cmd_bench(a):
    """CPU cost of the reference renderer and the PCM path in THIS environment. Not an OptiPlex measurement."""
    _early_out(a)
    from .bench import run
    _dump(run(limits.check_bench(a.seconds)), a.out, a.scratch_root)
    return 0


def cmd_expected(a):
    """The authored expectation file for `analyse`: pulse onsets from authored arithmetic only (never read back from the renderer), bound
    to its sample rate, intended duration, stream layout and block size."""
    limits.check_expected(a)
    _early_out(a)
    from .runner import ROUTE
    plan, _, markers = scenario.two_bus_cue(a.rate)
    total = int(a.seconds * a.rate)
    exp = scenario.expected_onsets(markers, ROUTE, total)
    if sum(len(v) for v in exp.values()) > measure.MAX_MARKERS:
        raise safety.Refused(f'{sum(len(v) for v in exp.values())} expected markers exceed the experimental bound of {measure.MAX_MARKERS}')
    _dump({'schema': 'cue-v6-expected/2', 'rate': a.rate, 'frames': total, 'stream_channels': 4, 'block_frames': a.period,
           'expected': {str(k): v for k, v in exp.items()},
           'note': 'frames counted from cue frame 0. The capture starts BEFORE the cue: state where the cue starts in the capture with '
                   '`analyse --offset-frames` (calibrated, including path latency); without it the offset is estimated and the absolute '
                   'test is reported as not assessed'}, a.out, a.scratch_root)
    return 0


def cmd_scratch_check(a):
    """Validate the scratch root and, for a long recording, that the volume can hold it. Silent; creates nothing."""
    real = safety.resolve_root(a.scratch_root)
    out = {'scratch_root': real}
    if a.record_seconds is not None:
        secs = limits.number('--record-seconds', a.record_seconds, 0.0, measure.MAX_CAPTURE_S)
        need = int(secs * limits.integer('--rate', a.rate, limits.MIN_RATE, limits.MAX_RATE) *
                   limits.integer('--channels', a.channels, 1, measure.MAX_CAPTURE_CHANNELS) * limits.integer('--bytes-per-sample', a.bytes_per_sample, 2, 4))
        out['recording'] = safety.check_free_space(a.scratch_root, need)
    _dump(out, None)
    return 0


def _load_record(a, opened):
    """The routing record a real run is bound to, validated against what the open step observed NOW. Raises Refused listing EVERY reason."""
    from . import mapping as M
    if not a.mapping_record:
        raise safety.Refused('a real two-bus run needs a routing record from `mapping-run` for THIS device, endpoint, access path and stream '
                             '(--mapping-record); exploratory channel tests are mapping-run')
    record = limits.read_json(safety.check_existing(a.mapping_record, a.scratch_root))
    from .runner import ROUTE
    bus_map = tuple((b, tuple(c)) for b, c in ROUTE.items())
    why = M.validate_record(record, device=opened.device, target=a.device, granted=opened.granted, rate=a.rate, channels=a.channels,
                            fmt=a.format, bus_map=bus_map)
    if why:
        raise safety.Refused('the routing record does not back this run:\n  - ' + '\n  - '.join(why))
    return M.profile_from_record(record, opened.card_id, (a.rate,), a.channels), record


def cmd_play_test(a):
    from .runner import run_scenario
    if a.scenario in ('underrun', 'device-loss') and not (a.device == 'null' and a.fake):
        raise safety.Refused('fault injection exists only on the fake device (--device null --fake); on hardware cause the fault physically, see the runbook')
    info = limits.play_plan(a)
    if a.device == 'null' and a.mapping_record:
        raise safety.Refused('--mapping-record is for a real device: null and the fake run with a labelled synthetic profile')
    safety.require_arming(a.operator_armed, a.device)
    _early_out(a)
    if a.device != 'null':
        print(safety.SAFETY_TEXT, file=sys.stderr)
    _announce('play-test', info['total_sounding_s'], f'{info["cycles"]} cycle(s) of about {info["seconds_per_cycle"]:.1f} s' + (', device ' + a.device if a.device != 'null' else ', no real output'))
    opened = _open(a, a.channels, a.rate)
    try:
        if a.device != 'null':
            opened.profile, record = _load_record(a, opened)
            opened.mapping_evidence = f'operator-observed candidate record {a.mapping_record} (Verification.SIMULATED, never PHYSICAL)'
            opened.attestation = {'machine_verified': list(mapping.MACHINE_VERIFIABLE), 'operator_attested': list(mapping.OPERATOR_ATTESTED),
                                  'mixer_settings_attested_unchanged': False, 'recorded_mixer_note': record['hardware_mixer_note']}
            if not safety.attest_settings(record['hardware_mixer_note']):
                opened.dev.close()
                print('refused: the operator did not attest that the hardware mixer / monitor settings are unchanged', file=sys.stderr)
                return 1
            opened.attestation['mixer_settings_attested_unchanged'] = True
            if not safety.confirm_each('play the two-bus test cue'):
                opened.dev.close()
                return 1
    except BaseException:
        opened.dev.close()
        raise
    return run_scenario(a, opened, _dump_with_root(a))


def _dump_with_root(a):
    return lambda obj, out: _dump(obj, out, a.scratch_root)


def _pos_int(v):
    return int(v)


def build_parser():
    p = argparse.ArgumentParser(prog='python3 -m experiments.physical_playback', description=__doc__.split('\n')[0])
    p.add_argument('--proc', default='/proc/asound')
    p.add_argument('--sys', default='/sys/class/sound')
    p.add_argument('--scratch-root', default=None, help='the directory YOU created for this run: every result and capture lives inside it')
    sub = p.add_subparsers(dest='cmd', required=True)

    def add(name, fn, **kw):
        s = sub.add_parser(name, help=kw.get('help'))
        s.set_defaults(fn=fn)
        if kw.get('out', True):
            s.add_argument('--out', required=kw.get('out_required', False))
        return s

    add('discover', cmd_discover, help='read-only device enumeration (opens no stream, makes no sound)')
    s = add('compare', cmd_compare, help='identity differences between two discovery files', out=False)
    s.add_argument('before'); s.add_argument('after')
    s = add('mapping-plan', cmd_mapping_plan, help='print the channel test plan and safety text (silent)', out=False)
    s.add_argument('--channels', type=int, default=4)
    s = add('mapping-evaluate', cmd_mapping_evaluate, help='evaluate recorded operator observations offline (silent; the result cannot back a real run)')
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
            s.add_argument('--signal', default='markers', choices=('markers', 'tone'),
                           help='markers: sparse pulses for alignment (I01/I04); tone: a continuous tone for STOP and release (I05; start-stop and abort only)')
            s.add_argument('--mapping-record', help='the routing record written by mapping-run for this device, endpoint, access path and stream')
    s = add('analyse', cmd_analyse, help='alignment and drift from a capture (digital, loopback or external)')
    s.add_argument('capture'); s.add_argument('expected')
    s.add_argument('--evidence-class', required=True, choices=measure.EVIDENCE_CLASSES); s.add_argument('--threshold', type=float, default=0.01)
    s.add_argument('--offset-frames', type=int, default=None, help='capture frame at which cue frame 0 is expected, INCLUDING calibrated path latency')
    s.add_argument('--capture-channel-map', help='expected-channel:capture-channel pairs, e.g. 1:1,2:2,3:3,4:4, when the capture layout differs')
    s = add('release-analyse', cmd_release_analyse, help='audible end of the release tone against the STOP timeline of a play-test run (I05)')
    s.add_argument('capture'); s.add_argument('report', help='the play-test report written with --out for the same run')
    s.add_argument('--evidence-class', required=True, choices=measure.EVIDENCE_CLASSES)
    s.add_argument('--cycle', type=int, default=0); s.add_argument('--channels', help='capture channels carrying the tone, e.g. 1,2,3,4 (default: all)')
    s = add('expected', cmd_expected, help='write the authored expected-onsets file for `analyse` (silent)')
    s.add_argument('--seconds', type=float, required=True); s.add_argument('--rate', type=int, default=48000)
    s.add_argument('--period', type=int, default=256); s.add_argument('--offset-frames', type=int, default=None, help=argparse.SUPPRESS)
    s = add('scratch-check', cmd_scratch_check, help='validate the scratch root and the free space for a recording (silent)', out=False)
    s.add_argument('--record-seconds', type=float); s.add_argument('--rate', type=int, default=48000)
    s.add_argument('--channels', type=int, default=4); s.add_argument('--bytes-per-sample', type=int, default=4)
    s = add('soak', cmd_soak, help='bounded-memory DIGITAL long run on the fake device (no sound)')
    s.add_argument('--seconds', type=float, default=60.0)
    s = add('bench', cmd_bench, help='CPU cost of the reference renderer in this environment')
    s.add_argument('--seconds', type=float, default=2.0)
    return p


def main(argv=None):
    a = build_parser().parse_args(argv)
    try:
        return a.fn(a)
    except (safety.Refused, O.OutputError, ValueError) as e:       # input, limit and device refusals: visible and non-zero
        print(f'refused: {e}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
