# ADR 0013: Automatic USB audio interface selection

Status: Accepted (M4). Discovery logic is verified with a simulated `/proc/asound`; behaviour on real interfaces is verified only on the appliance.

## Context

The USB audio interface is a replaceable component and will differ between development and rehearsal. ADR 0001 requires an explicit ALSA output with no fallback; naming a specific interface in YAML would make Cue depend on it.

## Decision

- `audio.selection: auto_usb` (with `backend: alsa`, no `audio.device`) selects the **sole** eligible USB audio interface. `explicit` (the default, unchanged) keeps `audio.device` for diagnostics and advanced use. `null_sink` is unchanged.
- Eligible: a card exposed by the kernel USB-audio driver (`/proc/asound/cardN/usbid`, or a `/usb` sysfs device path) with at least one playback PCM. Onboard, HDMI, capture-only and MIDI-only cards are excluded; names are never used for eligibility. Several playback PCMs of one card are one interface; the primary is the lowest PCM number.
- The target is `plughw:CARD=<card id>,DEV=<n>`: the stable ALSA card id, not the volatile card number, and `plughw` so ALSA converts rate, format and channels. Nothing is persisted. It is resolved when GO is accepted, when playback starts, and continuously by `AudioMonitor` (1 s poll).
- None eligible -> `unavailable`; several -> `ambiguous` (no arbitrary choice). In both GO is rejected before any state change (the cue stays armed). Cue never falls back to onboard, HDMI, a sound server or any default.
- If the selected interface disappears or changes while playing, the session is stopped and ends as an `error` (cue retained, no advance, no resume); the usual STOP acknowledges it. Reconnecting or replacing the interface restores availability only; nothing plays.
- Amendment (M7A, review-corrected): a failure to *read* the ALSA tree other than absence (`/proc/asound`, a card's `id`, `usbid` or PCM listing, or the sysfs fallback, which resolves the card's `device` link with strict `realpath` because the default one silently swallows errors; EIO, EMFILE, ENOMEM, EACCES, ELOOP, ...) is `indeterminate` for the whole listing: one unreadable card is never dropped from the list, so another interface can never be selected from incomplete information (two connected interfaces, one unreadable: GO is refused, not admitted on the other). It is published as `unavailable` with `audio.indeterminate: true` and the fixed detail "cannot inspect USB audio interfaces" (the kernel text and paths stay in the journal), and GO is refused, but it never aborts a running session, because it is not evidence of removal. ENOENT/ENOTDIR/ENODEV (the card or sound subsystem is really gone) is absence. No debounce or timer is used: a real loss is still detected by the next readable listing, or by the mpv process ending, so recovery is bounded by the 1 s poll.
- Cue never touches ALSA mixers, gain or processing (ADR 0003).

## Alternatives

Hard-coding an interface (rejected: breaks replacement); first sound card or PulseAudio/PipeWire default (rejected: silent fallback to the wrong output); a preferred-device policy (deferred until several interfaces are actually used).

## Consequences

Two USB interfaces attached at once block playback until one is removed or `explicit` is configured. A card id is only as stable as the driver's naming; identical interfaces get suffixed ids, which is acceptable because ambiguity is refused.

## Validation

`tests/test_audio.py` (simulated ALSA tree, simulated mpv). Physical: `docs/ACCEPTANCE.md` M4.
