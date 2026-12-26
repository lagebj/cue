# Specifications and traceability

One source of truth per concern; link, do not copy.

| Concern | Document | Authority |
|---|---|---|
| Product direction and V2 requirements | [creative-performance-appliance.md](creative-performance-appliance.md) (v0.2) | Proposed target contract; not implemented |
| Current behaviour contract | [REQUIREMENTS](../REQUIREMENTS.md) | Authoritative for the shipped appliance (M1–M5) |
| Reconciliation, conflicts, owner decisions | [reconciliation.md](reconciliation.md) | Working analysis; conflicts are settled only by ADRs |
| Architecture | [ARCHITECTURE](../ARCHITECTURE.md), accepted ADRs 0001–0015 | Authoritative |
| Proposals | Proposed V2 ADRs (Status: Proposed, numbered after ADR 0015), [V2-DECISIONS](../V2-DECISIONS.md) | Not authoritative until accepted |
| Behaviour scenarios | `features/cue.feature` (implemented, tests named) and `features/v2/*.feature` (status-tagged) | See below |
| Investigations | [INVESTIGATIONS](../INVESTIGATIONS.md) | Evidence plans |
| Roadmap | [ROADMAP](../ROADMAP.md) (V0–V12) | Sequencing |
| Hardware dependencies and evidence | [V2-QUALIFICATION](../V2-QUALIFICATION.md), [ACCEPTANCE](../ACCEPTANCE.md) | Physical results |

## Traceability chain

Requirement (spec acceptance row `Axx`, or ID `SP-`/`AI-`) → scenario (`@spec:`) → governing decision (`@adr:` or, while unresolved, `@decision:` → ADR) → tests (`@test:`, implemented only) → acceptance evidence (hardware scenarios → ACCEPTANCE record).

**V2 development is authorised** (owner decision 2026-12-25; the earlier hold is lifted, history in [ROADMAP](../ROADMAP.md)). The specification, ADRs and scenarios remain the plan, and authorisation is not acceptance: Proposed ADRs stay Proposed until the owner accepts them, no scenario is implemented without a resolving test, and physical qualification is separate evidence.

## Scenario lifecycle (`features/v2/`)

| Tag | Meaning | Allowed links |
|---|---|---|
| `@status:proposed` | Awaits an owner decision | must carry `@decision:NNNN` naming a **Proposed** ADR; no `@test` |
| `@status:planned` | Agreed behaviour awaiting implementation | `@adr:` (governing ADR, informational) but never `@decision`; no `@test` |
| `@status:implemented` | Behaviour exists and is backed by existing automated tests | at least one resolving `@test`; governed only by **Accepted** ADRs; no `@decision` |
| `@status:experimental` | May be dropped after qualification; never a dependency of performance playback | no `@test`, no `@decision` |
| `@status:hardware` | A physical qualification procedure | satisfied only by a dated acceptance record; never a `@test` |
| `@requires-hardware` | Independent dimension on a software scenario: its physical behaviour is still unqualified | any lifecycle status except `hardware` |

Existing V1 behaviour stays in `features/cue.feature` (every scenario there is implemented and test-tagged) and is never reclassified because V2 extends it. When an ADR is accepted, change its scenarios from `proposed` to `planned` (`@decision` becomes `@adr`) in the same PR; when a milestone implements a scenario, set `implemented` and add the tests.

## What the tests enforce

`tests/test_v2_features.py` (the real documents) and `tests/test_v2_governance.py` (temporary fixture trees; real proposals are never edited to test transitions) use `tests/v2_governance.py` and a small Gherkin reader (`tests/gherkin.py`: Feature, Rule, Background, Scenario, Example, Scenario Outline/Template with Examples, tags, comments, doc strings; a misspelt scenario keyword is an error, never a silent omission). Checked: recognised ADR statuses (Proposed, Accepted, Rejected, Deprecated, Superseded), heading and filename agreement, existing ADR references, `Depends on:` (an Accepted ADR needs Accepted dependencies), bidirectional `Supersedes:`/`Superseded by`, register status equal to the ADR file, every proposal ADR listed in the register, investigation classes (a contract gate or hardware-free milestone may not name a `hardware` investigation), roadmap dependencies (existing, acyclic) and the mandatory dependency constraints, scenario status rules above, valid `@spec` targets, and that every acceptance row (A01–A103) has a scenario. No ADR count or number is hardcoded. The tests do not execute scenarios; a pass says nothing about planned behaviour or hardware.

Updating the specification: change requirement text and IDs only in the specification; add a matching scenario and, for a durable decision, an ADR. Do not paste specification text into AGENTS.md or other documents; ADRs are the authority for decisions.
