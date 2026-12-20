"""Optional wired status display adapter (V1, ADR 0030; docs/DISPLAY.md).

An independent process that reads the published status file, validates it with `cue.presentation` and forwards
it over USB (Android Open Accessory) to a display application. Cue Core never imports this package and has no
knowledge of it; the adapter can neither control nor block Cue. Only the status contract crosses the link, one
way, host to display.
"""
