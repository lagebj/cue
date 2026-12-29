# I33: one deterministic scheduler for free-running and musically relative layers

Status: **software investigation complete on synthetic traces (2026-12-29, foundational V5).** It is architecture evidence for the V5T seam. It implements, selects and promotes nothing: no tempo estimation, phase tracking, time stretching or library is chosen or installed, adaptive playback is not implemented or advertised, the production scheduler refuses every `PULSE_FOLLOWING` and `BEAT_SYNCHRONISED` layer, and no V5T scenario or acceptance row (A108, A110, A111, A112, A114, A116, A119, A127) was promoted.

**Hypothesis (INVESTIGATIONS.md):** one deterministic scheduler serves free-running and adaptive layers. **Rejected when:** free-running alignment is disturbed by adaptation, or replay differs.

**Method.** Deterministic, integer-only synthetic tempo maps (`Trace`: steady 120 BPM at 48 kHz, and a speeding map) in `tests/prototypes/i33_timing_seam.py`, a `BeatDriver` that re-resolves still-pending beat-anchored starts through the production `CueScheduler.retime_pending_start`, and the production scheduler unchanged otherwise. Tests: `tests/test_schedule_i33.py` (12). The traces are not an estimator and the driver is test-only code.

| Question | Result | Evidence |
|---|---|---|
| Can one scheduler hold free-running and musically relative events? | **Yes** for starts: a musically relative start is a frame resolved before it is committed to the same queue; ordering, cancellation, release and bounds are the production ones | `test_a_musically_relative_start_follows_the_clock_on_the_same_timeline` |
| Does free-running alignment stay independent of adaptation? | **Yes**: free-running event frames are identical under steady and speeding traces and under mid-cue revisions | `test_free_running_frames_are_independent_of_timing_adaptation` |
| Coupled layers | Preserved when the group is resolved from one anchor plus an authored fixed delta | `test_coupled_layers_keep_their_relative_offset_when_the_group_moves` |
| Replay determinism | Identical events from the same recorded trace for any block size | `test_replay_from_the_same_recorded_trace_is_identical_for_any_block_size` |
| STOP, cancellation, release | A pending adaptive start is cancelled exactly like a free one, a late revision after STOP changes nothing, and an adapted layer's release is its authored fade, not extended by the clock | `test_stop_cancels_a_pending_adaptive_start_exactly_as_it_cancels_a_free_one`, `test_release_of_an_adapted_layer_is_not_extended_by_the_clock` |
| Authored fallback | Representable as a deterministic frame substituted when the reference is lost | `test_authored_fallback_is_a_deterministic_frame_when_the_reference_is_lost` |
| Same-frame ordering | An adaptive start and a free end on one frame follow the documented END-before-START order | `test_an_adaptive_start_and_a_free_end_on_one_frame_keep_the_documented_order` |
| Unsupported combinations | Explicitly refused by plan validation (`TIMING_UNSUPPORTED`), never degraded | `test_the_production_scheduler_still_refuses_every_adaptive_class` |

**Remaining limitations (for V5T, not decided here):**

1. A started layer's *adapted* progress (stretched loops, changing ratio) is **not** investigated: `seam_at_or_after`, `source_frame` and `body_end` assume ratio 1. Because only one event per layer is ever live, the scheduler can recompute it when a ratio changes, so no replacement of the timeline model is indicated, but a per-layer time map strategy (identity for free-running) is needed, and the stretching technology is unselected (I32).
2. A stretched seam can be non-integral; the rounding rule must keep "no accumulating drift" (cumulative integer arithmetic) and is a V5T decision.
3. **Late start policy.** When a revised clock places a still-pending start before the current frame, the seam refuses it (`LateCommand`). Whether to start at once, skip, or fall back to the authored offset is a musical product decision (ADR 0041 degradation), not invented here.
4. Bounded resolution rate (no jumps) and recovery are tracking policy (I31, I37), not scheduler behaviour.
5. Real workload on the OptiPlex is I35 and is not run.

**Raised for the owner:** nothing blocks. No architectural conflict was found: ADR 0038's statement that the musical clock is an interpretation layered on the sample timeline holds for starts.

## V5T resolution (2026-12-29)

Late events, coupled layers, non-integral seams, the per-layer time map, block-size replay and STOP during timing changes are resolved on the production scheduler in V5T (see [MUSICAL-TIMING](MUSICAL-TIMING.md)), still on SIMULATED evidence. Remaining: real clocks, real reference and DSP behaviour (V6T).

## PR 42 review remediation (2026-12-29)

The independent review found that the V5T resolutions above held for the fixtures but not at several boundaries; all eight are corrected and covered by integrated tests in `tests/test_timing_remediation.py` (see [MUSICAL-TIMING](MUSICAL-TIMING.md)): block-size replay now compares full event traces at block sizes 1 to 40000 with a nonzero monotonic origin (F07); STOP during timing changes holds even when the driver and fault handler fail (F06); the headroom window of a beat-synchronised layer is open-ended because no authored datum bounds its start (F08). Still synthetic traces: no estimator, no hardware evidence.
