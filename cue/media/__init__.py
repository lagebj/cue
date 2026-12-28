"""Removable-media subsystem (V4.3, ADR 0042 Proposed): discovery and classification of USB storage, the explicit and
heavily guarded preparation of spare backup media, the archive-name generator and the privileged-helper boundary.

Nothing here runs at insertion time, formats on its own, resumes a destructive operation or exposes a device path to a
controller. The privileged part lives in `cue.media.helper`; Cue Core never runs as root."""
