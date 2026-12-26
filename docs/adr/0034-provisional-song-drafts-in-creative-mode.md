# ADR 0034: Allow provisional song drafts to be created, named and developed in CREATIVE without changing publication or activation

Status: Accepted (owner, 2026-12-25). Clarifies ADR 0017 and supersedes nothing. Not implemented; V2 development was authorised on 2026-12-25 (docs/ROADMAP.md), which does not change any other ADR's status.

Implementation (V1 milestone, 2026-12-26): logical foundations only, see [DOMAIN-MODEL](../DOMAIN-MODEL.md); this does not change the status above and the deployed appliance behaviour is unchanged.

Proposal reference: OD-01 (spec §8.10.2, §8.10.13). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

Clarifies: ADR 0017 (Accepted, 2026-12-20). ADR 0017's decision text is not rewritten; it carries a pointer to this ADR.

## Decision scope

Contract: in which mode a provisional song draft may be created, named and developed, and what a draft is *not*. No persistence mechanism, schema or UI is decided.

## Context

ADR 0017 makes the appliance the authority for songs, setlists and the library, with grouping and setlist management in MANAGEMENT and a one-cue song per imported file. A musician who finds a riff in rehearsal must be able to begin capturing without leaving CREATIVE for MANAGEMENT or naming a finished song. The question was recorded as reconciliation conflict C20.

## Decision

**Owner decision OD-01, explicitly approved by the owner on 2026-12-25** (the prompt "Final owner decisions and specification remediation"). Provisional song drafts are created, named and developed directly in CREATIVE:

| Draft lifecycle step | Mode (summary; the matrix of spec §10.4 is authoritative) |
|---|---|
| Create a provisional song draft | CREATIVE or MANAGEMENT |
| Name and rename a provisional song draft | CREATIVE or MANAGEMENT |
| Associate captures and takes with a draft | CREATIVE |
| Create and refine draft cues | CREATIVE |
| Approve creative arrangements | CREATIVE |
| Publish song revisions | MANAGEMENT, subject to the existing admission rules |
| Manage performance setlists | MANAGEMENT |
| Activate a performance build | The existing explicit activation contract |
| Play approved performance material | PERFORMANCE |

- A draft may persist across sessions and appliance restarts and stays reviewable and editable in CREATIVE without publication.
- A draft is **authoring state**. It is not part of the published song library used by PERFORMANCE and appears in no setlist, build or activation until the owner-approved publication workflow runs in MANAGEMENT.
- Creating, naming, approving or completing a draft **never implicitly publishes or activates anything**. Authoring, creative approval, song publication, setlist management and build activation remain five distinct operations.
- Publication, operational setlist management and destructive asset operations keep their MANAGEMENT admission.
- Preserved from ADR 0017 unchanged: the appliance is the authority; a published revision is immutable; one-cue songs for imported files; USB-only versus prepared-show profile semantics; activation-time build; boot always silent PERFORMANCE.

## Acceptance gates

- **Contract gate (no hardware):** Accepted by the owner on 2026-12-25 (this decision).
- Behaviour is specified by planned and proposed scenarios in `features/v2/creative-sessions.feature` and `features/v2/songs-and-setlists.feature`; none is implemented or passing.

## Alternatives

- Require MANAGEMENT for every new song (rejected by the owner: it interrupts capture of an unnamed riff)
- Treat a draft as a published song (rejected: it would put unreviewed material in PERFORMANCE)

## Consequences

The admission matrix of spec §10.4 gains draft rows. A later persistence ADR must keep drafts outside the published library. ADR 0017 is neither superseded nor edited beyond its pointer; conflict C20 is resolved.

## Validation

Governance tests check that the register and reconciliation record the decision, that the matrix lists the draft operations, that ADR 0017 stays Accepted and that scenarios cover creation in CREATIVE and publication in MANAGEMENT.
