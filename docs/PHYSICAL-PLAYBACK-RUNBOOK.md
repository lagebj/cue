# Physical playback investigation runbook (I01 to I05, operator-run)

**Every physical investigation below is NOT RUN.** This runbook is a procedure for the operator. Cue, and any coding agent, never SSHes to the appliance, stops a service, installs a package, changes ALSA settings or systemd units, sounds an output or reboots it. You run each command yourself. The investigation tooling is temporary, staged in scratch space, and removed afterwards; it is not part of Cue, is not deployed and creates no service. Background and the candidate comparison: [PHYSICAL-PLAYBACK](PHYSICAL-PLAYBACK.md).

Record results in a dated note outside Git (or as a new row in [ACCEPTANCE](ACCEPTANCE.md) written by the owner). Nothing here is claimed as passed until recorded.

## 0. Evidence classes: keep them apart

| # | Class | Produced by | Can it support qualification? |
|---|---|---|---|
| 1 | Software-only | the repository test suite | no |
| 2 | Simulated or null-device | `play-test --device null` (fake or ALSA `null`), `soak`, `bench` | no (a null device does not pace in real time) |
| 3 | Real device enumeration | section 3 (`discover` on the OptiPlex; opens nothing, silent) | identity and reported capability only |
| 4 | Physical output verification | sections 4 and 6 (an operator hears or measures) | yes, per row |
| 5 | Long-run physical qualification | section 6 (60 minutes, repeated GO and STOP) | yes, per row |
| 6 | Operator listening and acceptance | the owner, recorded in ACCEPTANCE | yes |

A result must always say which class it is. A generated, correctly aligned buffer (class 2, `digital`) is never evidence of physical alignment.

## 1. Equipment

- The OptiPlex (Debian 13) with console or SSH access that **you** open, and the Cue service installed as `cue.service`.
- A replaceable class-compliant USB audio interface with at least **four independent physical outputs** (two logical stereo buses). A stereo-only interface (for example the iD4) can complete I02 and the stereo part of I03 and proves nothing about two buses; it must refuse a two-bus cue (that refusal is itself a result worth recording).
- Monitoring that you control: headphones or a small powered monitor on each output in turn, **FOH, PA and recording rig disconnected or muted**.
- For class 4 alignment (I04): a loopback path from the interface's outputs back to its inputs (or an external recorder or scope), with the loopback latency calibrated by you. Without it, alignment stays digital and the I04 row stays NOT RUN.
- A **scratch directory that you create for this run** (section 2): unique, owned by you, outside Cue's managed storage. Every result, record and capture lives inside it. The tool resolves symbolic links before it decides, refuses anything that resolves outside the directory or into `/var/lib/cue`, `/opt/cue`, `/etc/cue`, `/srv`, `/media`, `/mnt`, the setlist stick or a system path, and never overwrites.
- The interface's manual, for its monitor/mix, headphone source and mode switches.

Do **not** assume which interface is connected. Do not assume channel counts, ALSA card indices or jack numbering from the maker's labelling; this runbook records what you observe.

## 2. Prepare (temporary, reversible)

1. **Create the scratch directory first, before any record is written:** `S=$(mktemp -d /tmp/cue-v6.XXXXXXXX)` (unique, mode 0700, yours). Note its path; it is the only directory this procedure writes to, and the only one you delete in section 8. Every command below takes `--scratch-root "$S"` before the sub-command.
2. Note the starting state, to restore it afterwards: `systemctl is-active cue.service`, `systemctl is-enabled cue.service`, `amixer -c <card> contents > "$S/mixer-before.txt"` for the interface (read-only).
3. Copy the repository checkout (or a release export) to scratch: `mkdir -p "$S/tool" && cp -R <checkout>/cue <checkout>/experiments "$S/tool/"`. Run everything from there with `cd "$S/tool"`. The staged copy is private to your session; the installed `/opt/cue` is never touched and nothing is installed.
4. Check the root (silent): `python3 -m experiments.physical_playback --scratch-root "$S" scratch-check`. Before a long recording also check the space: `... scratch-check --record-seconds 3700 --channels 4 --rate 48000 --bytes-per-sample 4` (a 4-channel, 32-bit, one-hour capture is about 2.8 GB; the tool adds a fixed margin and refuses if the volume cannot hold it).
5. Verify the tooling without sound: `python3 -m experiments.physical_playback --scratch-root "$S" play-test --device null --fake --scenario start-stop --cycles 2` must finish with exit code 0 (simulated evidence), and the same with `--device null` (without `--fake`) exercises the real ALSA `null` PCM through libasound (null-device evidence; it is not paced in real time). A non-zero exit status means an unexpected failure: it is never ignored and no further cycles run.
6. Limits are checked before a device is opened (cycles at most 100, one playback at most 3600 s, all cycles together at most 7200 s of sounding, finite positive numbers, bounded rate, channel count, period and buffer). The tool prints `INTENDED SOUNDING: ... in total` on standard error before it asks you to confirm; read it.

## 3. I02 Device discovery and identity (silent; opens no stream)

Purpose: identity and reported capabilities. No sound, no contention with the service (the files are read-only kernel text).

1. With the interface connected: `python3 -m experiments.physical_playback --scratch-root "$S" discover --out "$S/discover-1.json"`.
2. Read it: `card_id` (the stable ALSA id Cue already uses), `usb_id`, `serial` (null = **unknown**, say so in the note), `usb_path` (the port), `reported_channels`, `reported_rates`, per-altset format and channel map, `pcms[].in_use` (true means something holds the playback device, probably the Cue service), `warnings`. **Reported is not opened and not verified.** An empty `altsets` means the kernel text did not say: that capability is unknown until a stream is opened.
3. Move the interface to another USB port, replug it, and after a reboot: run `--scratch-root "$S" discover --out "$S/discover-N.json"` each time, then `python3 -m experiments.physical_playback compare "$S/discover-1.json" "$S/discover-N.json"`. Expected: a changed card index is reported as `renumbered` (never an identity change); a changed port as `moved`; a different serial as `identity_changed`.
4. If you have two interfaces of the same model, connect both and run `discover`: they must appear under `same_model_groups`, and selecting one will require its port path or serial.
5. Record: does the device report a serial; is the ALSA id stable across ports and reboots; which capabilities are only reported. Class 3.

Stop condition: none needed (nothing sounds).

## 4. I03 Physical channel mapping (SOUNDS: explicit operator action)

Purpose: verify, per output, which jack carries which stream channel, without mirroring.

**Safety first (the tool prints it and so should you):** FOH and recording disconnected or muted; interface and monitor level at **minimum**, raised slowly; signals are short (about 1 to 3 s), quiet (default -40 dBFS, never above -20 dBFS at any output channel, checked after gain and never clipped) and carry exactly one channel; each signal is played to its end, the queue is read as empty and only then is the stream stopped, so a signal is never cut short; Ctrl-C drops the stream and closes it.

1. Stop the Cue service **yourself** so it does not hold the device: `sudo systemctl stop cue.service`. (Write down that you did.) The tool will refuse to open a device the kernel reports as busy; it will not stop anything.
2. Choose and label your jacks (for example `OUT 1`, `OUT 2`, `OUT 3`, `OUT 4`, `PHONES 1 L`). Set the interface's own mixer, monitor and phones controls to a known state and **write the settings down**: a hardware monitor mix can make a jack silent or doubled regardless of what Cue sends (a candidate cause of the earlier UMC1820 silence, untested).
3. Print the plan (silent): `python3 -m experiments.physical_playback mapping-plan --channels 4`.
4. Run: `python3 -m experiments.physical_playback --scratch-root "$S" mapping-run --device hw:CARD=<card_id>,DEV=0 --channels 4 --operator-armed --out "$S/mapping-1.json"`. For each step the tool asks you to type `SOUND`; anything else skips it. After each signal you name the jacks that carried sound, in your labels (empty if none). At the end, note the mixer settings (**required**: a record without them backs nothing). If a signal fails, stalls or the driver cannot confirm the stop, no further step is played and the record says so; Ctrl-C discards the signal in progress and the record is marked interrupted. This is the exploratory step: it needs no earlier evidence.
   The record binds the observation to the **device identity** (vendor:product with the serial, or the USB port path if there is no serial; the volatile card number is recorded for information only), the **PCM endpoint and access path** (`hw` or `plughw`), the **stream** (channels, rate, format, period, buffer, read back from the driver) and your mixer note.
5. Result statuses: OK; MIRRORED (more than one jack); NOT_HEARD; WRONG_JACK (against expectations you stated beforehand); SILENCE_VIOLATED (sound during the all-silent step); INCOMPLETE (a step was skipped); a jack that answered two channels is reported as `shared_jacks`. Expected for a correct four-output mapping: channels 1 to 4 each on exactly one distinct jack, and silence during step 4.
6. Repeat for the stream shapes you intend to use (channel count, format) and for the headphone outputs. A mapping holds only for the way the device was addressed; if you change the access path, repeat.
7. A complete and consistent record is an **operator-observed candidate**, not a qualification. `Verification.PHYSICAL` is granted only by a dated acceptance record decided by the owner.
8. **What the stream figures mean.** The tool reads rate, channels, format, period and buffer back from the driver (`snd_pcm_hw_params_current`); a value it cannot read is *unknown* and refuses the run. Through `hw:` they describe the hardware stream. Through `plughw:` or `null` a plugin may convert, so they describe only the **client** stream and the record and reports say so; they are not proof of the hardware's behaviour.

Abort: Ctrl-C at any time, or remove the interface's output level. Class 4.

## 5. Contention and return to the previous state

The Cue service holds the playback device while it plays and may open it at any time it is running; tests need the device free. Stop the service yourself (step 4.1), run, then restore it: `sudo systemctl start cue.service` only if it was active before (check your note). Boot, recovery and reconnection never start audio: after restoring, confirm the dashboard shows READY and no cue is playing. Restore any interface mixer settings you changed, delete the scratch directory when finished (section 8), and re-run `amixer -c <card> contents` to compare with the note.

## 6. I01 / I04 / I05 playback tests (SOUND: explicit operator action)

Prerequisite, **enforced by the tool**: a routing record from section 4 (`--mapping-record "$S/mapping-1.json"`) for the same device identity, PCM endpoint, access path and stream shape as this run. The run is refused, with every reason listed, if the record is missing, incomplete, mirrored, contradictory, lacks the mixer note, was made on another device or endpoint or access path, differs in channels, rate or format, or if the interface reports fewer than four playback channels (a stereo-only interface is never mirrored or downmixed). The cue then runs with the profile of that record (an operator-observed candidate, `simulated`, never `physical`); the fake and ALSA `null` workflows need no record. These use the synthetic two-bus marker cue: Bus A on channels 1 and 2 from frame 0, Bus B on channels 3 and 4 offset by a fixed 2400 frames, loops and pulses at authored positions, quiet.

**Order of runs (each is separate; do not chain them):**

1. **Smoke, bounded:** `python3 -m experiments.physical_playback --scratch-root "$S" play-test --device hw:CARD=<card_id>,DEV=0 --operator-armed --scenario start-stop --seconds 3 --cycles 1 --mapping-record "$S/mapping-1.json" --out "$S/play-1.json"`. Expect: both buses audible on the jacks you verified, STOP fades both, `engine_state` `complete` (the only cue completes), `silence_confirmed` true, `underruns` 0. If a refusal appears (`MAPPING_UNVERIFIED`, `STREAM_MISMATCH`, `OUTPUT_NOT_OPEN`), that is the safe refusal working; read the reason.
2. **Repeated GO and STOP:** the same with `--cycles 20`. Each cycle must END with confirmed termination (the queue read as empty and the stream stopped) before the next is allowed; the first unexpected failure stops further cycles and the exit status is non-zero. Expect 20 identical cycles, no growth of the counters, `deadline_misses` 0.
3. **Hard abort:** `--scenario abort`. Expect an immediate silence, `silence_confirmed` true. If the driver cannot confirm the drop, the abort fails unconfirmed and GO stays refused: record it.
4. **Natural completion:** `--scenario natural`. Expect the finite cue to end by itself, nothing else to start.
5. **Device disappearance:** during a run, unplug the interface's USB cable (your action). Expect the cue to fail with an error, **silence unconfirmed**, GO refused; replugging starts nothing. Record the actual error (`DeviceLost` and the reason text) and whether `drop()` returned or hung.
6. **Underrun** (optional, deliberate): run `taskset -c 0 python3 -c 'while True: pass'` on the same core in a second terminal while a run is in progress and note counted underruns and the failure semantics. Stop the load yourself.
7. **60 minute run (I01 and I04):** use the loopback. Start the recording first in a second terminal, **into the scratch directory** (`arecord -D hw:CARD=<card_id>,DEV=0 -f S32_LE -r 48000 -c 4 -d 3700 "$S/loop.wav"`; check the space beforehand with `scratch-check`), then `play-test ... --seconds 3600 --cycles 1 --mapping-record "$S/mapping-1.json"`. The recording starts **before** playback and the path has its own latency, so capture frame 0 is not cue frame 0: determine where the cue starts in the capture from a separate loopback calibration you performed (the leading silence plus the path latency, in frames) and state it as `--offset-frames`. Afterwards write the expected-onsets file (authored arithmetic, silent; it is bound to the rate, the intended duration and the 4-channel layout): `python3 -m experiments.physical_playback --scratch-root "$S" expected --seconds 3600 --out "$S/expected.json"`, then analyse: `python3 -m experiments.physical_playback --scratch-root "$S" analyse "$S/loop.wav" "$S/expected.json" --evidence-class loopback --offset-frames <frames> --out "$S/align-1.json"` (use `--evidence-class external` for an independent recorder; `--capture-channel-map 1:3,2:4,...` when the capture layout differs from the playback layout). The verdict needs **all** of: at least two channels with at least two markers each and exactly the expected number of markers on every channel (missing or extra is inconclusive); the channels agree with each other **at every marker** within the I04 tolerance (one block, at most 1 ms), so two channels each inside the absolute tolerance but 2 ms apart fail; each channel stays within the tolerance of its own first marker (accumulating drift is reported in ppm); the capture covers the intended span (a truncated capture is inconclusive and reported as such); the sample rate and layout match the expectation. With `--offset-frames` the absolute deviation from the authored time is also judged; without it the common offset is *estimated from the capture itself*, the absolute test is reported as **not assessed**, and only relative alignment and stability count. A passing digital soak says nothing about the interface.
8. **STOP and release latency (I05):** record `stop_queue_frames` (the device queue depth at STOP, from the report) and measure the time from the STOP key press (or the command) to the audible or recorded decay with the loopback; do this for STOP in the middle of a bus, close to a loop boundary (vary `--seconds`), and for the abort. Listening judgement of the release curve is a separate acceptance step.

Abort any run: Ctrl-C (the stream is dropped and closed), remove the output level or the cable.

Real-time note: the tool paces itself on the device's blocking writes. The `bench` command (`python3 -m experiments.physical_playback bench --seconds 5`) reports CPU time per audio second on the machine that runs it; run it **on the OptiPlex** to obtain the number that matters (the container's numbers are in PHYSICAL-PLAYBACK and do not transfer).

## 7. What to record

For each run: date, repository commit, the staged tool version, the kernel and distribution, interface model and how it was addressed, `discover` output, jacks and mixer notes, the JSON result files, whether the evidence is class 3, 4, 5 or 6, the observed anomalies (including inaudible output), and what you did to restore the appliance. Unperformed rows stay NOT RUN. Do not copy results containing device serials or network settings into Git.

## 8. Cleanup

Copy out the result files you want to keep (not into Git if they carry serials or network settings), then, as **your own** action, `rm -rf "$S"` for exactly the directory `mktemp` created for this run (check `echo "$S"` first). The tool never deletes anything. Confirm `systemctl is-active cue.service` equals your starting note. Nothing was installed, enabled, modified or left running by the tooling.

## 9. If no four-output interface is available

Complete section 3 on whatever interface exists (I02 with the iD4 is valid), run the stereo part of section 4 with `--channels 2`, run `bench` on the OptiPlex, and record I01, I03 (two-bus part), I04 and I05 as NOT RUN with the reason. With a stereo interface, the two-bus marker cue must be **refused** (`BUS_UNAVAILABLE`), never mirrored or downmixed: confirming that refusal on the real device is useful evidence.

## 10. Hardware checklist (for the owner)

- [ ] A four-output class-compliant USB interface available on the bench (UMC1820 retest or another)
- [ ] Monitoring that can be muted; FOH and recording disconnected
- [ ] Loopback cable or external recorder for I04
- [ ] OptiPlex access opened by the operator
- [ ] A 60 minute window with the Cue service stopped by the operator
- [ ] I02 identity across ports and reboot; I03 jack-by-jack; I01 repeated GO/STOP, unplug, underrun; I04 alignment and drift; I05 STOP latency and release
- [ ] `bench` on the OptiPlex at the intended layer count
