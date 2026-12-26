# ADR 0017: Introduce a song, setlist and library model with the appliance as authority and an explicit USB-only versus prepared-show profile

Status: Accepted (owner, 2026-12-20). Not implemented; V2 development was authorised on 2026-12-25 (docs/ROADMAP.md), which does not change this status.

Implementation (V1 milestone, 2026-12-26): logical foundations only, see [DOMAIN-MODEL](../DOMAIN-MODEL.md); this does not change the status above and the deployed appliance behaviour is unchanged.

Clarified by: [ADR 0034](0034-provisional-song-drafts-in-creative-mode.md) (owner decision OD-01, 2026-12-25): provisional song drafts may be created and developed in CREATIVE. The decision below is unchanged.

Proposal reference: P04, P11 (spec §5). Specification: [creative-performance-appliance](../specs/creative-performance-appliance.md). Register: [V2-DECISIONS](../V2-DECISIONS.md).

## Decision scope

Contract: logical model (library, song, setlist, cue, layer, asset), authority, import and activation semantics, profile semantics. Persistence technology is not decided here (ADR 0020 and its later mechanism).

## Context

A cue today is one root-level file ordered by ADR 0002; ADR 0008 activates an inserted setlist automatically when idle. V2 needs songs with several related audios, setlists that share songs, created and imported audio in one show, and shows that survive USB removal. Conflicts C06, C12.

## Proposal

- **Model.** A **song** is a reusable unit with one or more related audios (imported, created, or both) and the cues and layers built from them (a cue is one GO; a cue may combine layers). A **setlist** is an ordered collection of references to songs; songs are shared, so two setlists can overlap without being identical. The **library** holds all songs. **Rehearsal and creation** work on one song; **live shows and practice** work on a setlist. Rehearsing one song uses the same engine on a temporary, unsaved setlist of that song.
- **The appliance is authoritative.** The show lives on the appliance and owns copies of all its audio, so no stick is needed on stage. The setlist stick is only an **import source**, always read-only, and Cue never writes to it. Created audio is never exported onto the setlist stick; backup and transfer go to a separate, explicitly confirmed device (spec §11.4).
- **Import.** Every file of a stick root becomes a song with one cue named after the file (the legacy adapter); ADR 0002 ordering and the import rules are unchanged. Grouping several files into one song, and adding created audio to a song, are done in MANAGEMENT. Created layers are anchored to imported audio by **content digest**, so re-inserting a stick whose files are identical re-attaches them automatically. If any file is renamed, replaced, added or removed, the stick is staged and resolved by an explicit reconcile; Cue never matches by filename alone.
- **Profiles**, switched only while idle (live shows would normally never change them): **USB-only** (default on existing installations; ADR 0008 auto-activation unchanged) and **prepared show**. In prepared show an inserted stick is imported and staged in any mode, but goes live only by explicit apply while idle; the status shows "staged, not applied" (pending). A missing or corrupt selected build is NOT READY, never a silent substitution.
- **Setlists follow the latest published revision of each song** (owner direction); a draft never affects a setlist. **The show that is *played* is an immutable build resolved when a setlist is activated** (owner decision 2026-12-20). A published song change reaches the active show only through an explicit activation while idle, never mid-performance and never on its own; the previous build is retained for rollback (ADR 0020).
- A prepared show may be activated persistently only when ADR 0020 guarantees its preconditions. Simulated playback against immutable fixtures does not need that.

## Acceptance gates

- **Contract gate (no hardware):** Owner decision taken and ADR Accepted 2026-12-20.
- **Technology gate:** None.
- **Qualification (separate, never a contract gate):** None.

## Alternatives

- Stick authoritative with created audio exported to it (rejected: writes to the setlist stick, exported files would read as raw Bus A cues, the stick would be needed on stage)
- Setlists pin a song revision (considered; the owner chose follow-latest with an activation-time build, which gives the same live safety)
- One profile with auto-activation always (rejected: a concert set could change on USB insertion)
- Replace the USB workflow with published shows only (rejected: breaks the original workflow)

## Consequences

The manifest and song-revision schema become compatibility surfaces. Following the latest revision relies on the explicit activation step to protect a live show. Persistent activation of a prepared show additionally needs ADR 0020 (still Proposed): until it is accepted and implemented, prepared shows exist only as simulated fixtures.

## Validation

Legacy-adapter equivalence tests over every existing ordering scenario; song reuse across setlists, re-attachment and reconcile on fixtures; A06, A20.

## Explicitly not decided

Manifest serialisation, identifier scheme, digest algorithm, persistence technology.
