"""Logical V2 domain model (V1 milestone, ADR 0016/0017/0018/0034).

Pure, immutable, in-memory values and deterministic validators. Nothing here performs I/O, persists data,
starts audio or is imported by the deployed runtime (`CueApp`, playback, ingest, HID, display): ordinary
playback has no dependency on this package (tests/test_v1_isolation.py enforces it). Identifier scheme,
digest algorithm and manifest serialisation are deliberately provisional fixture choices; see docs/DOMAIN-MODEL.md.
"""
