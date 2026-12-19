# Specifications and traceability

One source of truth per concern; link, do not copy.

| Concern | Document | Authority |
|---|---|---|
| Product direction and V2 requirements | [creative-performance-appliance.md](creative-performance-appliance.md) (v0.2) | Proposed target contract; not implemented |
| Current behaviour contract | [REQUIREMENTS](../REQUIREMENTS.md) | Authoritative for the shipped appliance (M1–M5) |
| Reconciliation, conflicts, owner decisions | [reconciliation.md](reconciliation.md) | Working analysis; conflicts are settled only by ADRs |
| Architecture | [ARCHITECTURE](../ARCHITECTURE.md), accepted ADRs 0001–0015 | Authoritative |
| Proposals | ADRs 0016–0024 (Status: Proposed), [V2-DECISIONS](../V2-DECISIONS.md) | Not authoritative until accepted |
| Behaviour scenarios | `features/cue.feature` (implemented, tests named) and `features/v2/*.feature` (status-tagged) | See below |
| Investigations | [INVESTIGATIONS](../INVESTIGATIONS.md) | Evidence plans |
| Roadmap | [ROADMAP](../ROADMAP.md) (V0–V12) | Sequencing |
| Hardware dependencies and evidence | [V2-QUALIFICATION](../V2-QUALIFICATION.md), [ACCEPTANCE](../ACCEPTANCE.md) | Physical results |

## Traceability chain

Requirement (spec acceptance row `Axx`, or ID `SP-`/`AI-`) → scenario (`@spec:`) → decision (`@decision:NNNN` → ADR) → tests (`@test:`, only when implemented) → acceptance evidence (hardware scenarios → ACCEPTANCE record).

Scenario status tags in `features/v2/`: `implemented`, `planned`, `proposed`, `experimental`, `hardware`. `tests/test_v2_features.py` enforces: exactly one status; `@test` tags only on implemented scenarios and only for tests that exist; valid `@spec` and `@decision` targets; every acceptance row A01–A38 covered. It does not execute scenarios and a passing run says nothing about planned behaviour. When a milestone implements a scenario, change its status to `implemented` in the same PR and add the test tags (or move it to `cue.feature`).

Updating the specification: change requirement text and IDs only in the specification; add a matching scenario and, if a durable decision is involved, an ADR. Do not paste specification text into AGENTS.md or other documents.
