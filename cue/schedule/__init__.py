"""Foundational V5 (ADR 0019): deterministic composite-cue scheduling on one sample-frame timeline, logical buses,
device-profile admission and a SIMULATED playback engine.

Nothing here is imported by any runtime module (tests/test_schedule_isolation.py): the deployed USB-only appliance is
unchanged, no audio backend is selected (ADR 0029 stays Proposed) and nothing here is a production playback path.
See docs/SCHEDULING.md for the contracts."""
