"""Durable musical library (ADR 0036, V4.2): content-addressed assets, immutable published builds, an atomically
committed catalog and a separate active/previous selection. Not a runtime capability of the deployed appliance:
no module outside `cue.controller.storage_capability` imports this package, and nothing here starts audio.
See docs/STORAGE.md ("Durable store")."""
