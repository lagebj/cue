"""Logical controller protocol and staged configuration (V2 milestone, ADR 0023).

Transport-independent and SIMULATION-ONLY: nothing here is imported by the deployed runtime (`CueApp`,
playback, ingest, HID, display; tests/test_v1_isolation.py enforces it), opens a socket or device, or
fixes a wire encoding. Messages are plain in-memory values (JSON-compatible dicts) whose representation is
a logical contract, NOT the final wire format (that is a V11 and ADR 0026 decision).

`ControllerCore` is a protocol boundary in front of the one operational authority (`CueApp`): it validates,
orders and admits untrusted requests and delegates every operational effect to `CueApp`. It owns no second
copy of cue, mode or configuration authority.
"""
