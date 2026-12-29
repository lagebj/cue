"""V6 physical multichannel playback investigation tooling (investigations I01 to I05, ADR 0029 Proposed).

Standard library only. It REUSES the V5 scheduler, lifecycle and admission contracts (`cue.schedule`, `cue.status`) and adds only
an output boundary: it selects no backend, defines no cue state, timing, gain, routing or termination policy of its own, and a
result it produces is never a qualification: the strongest label it can write is an operator-observed CANDIDATE record.
"""
