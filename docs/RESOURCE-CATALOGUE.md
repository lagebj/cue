# Creative sound-resource catalogue

Contract: [ADR 0045](adr/0045-creative-sound-resource-catalogue-and-provisioning.md). Data: `resources/catalogue/*.yaml` (four files). Code: `cue/resources/` (`catalogue.py` strict validator and counts, `install.py` secure ZIP validation and atomic install, `manager.py` lifecycle, derived availability and management operations). Tests: `tests/test_resource_catalogue.py`, `tests/test_resources_manager.py`.

Validate and count: `python3 -m cue.resources.catalogue`.

## What the shipped catalogue contains (computed from the data)

65 provider packages, 151 sound sources, 7 engine candidates (none selected), 11 creative profiles, 8 qualification tasks, 259 completeness rows (65 package, 151 source, 7 engine, 11 profile, 16 reference, 9 excluded). Acquisition routes: 15 direct official archives, 22 operator-assisted, 9 manual, 19 unresolved. Formats: sfz 30, wav 14, dspreset 2, dslibrary 2, kontakt_library 1, mixed 2, unknown 14. **0 of 65 licences are verified for an exact artifact** (the catalogue records claims). Re-run the validator for current numbers; the figures above are not asserted anywhere else.

The completeness report maps every concrete named entry of the owner's catalogue (sections 5 to 11) to a structured entry or to an explicit reference or exclusion with its reason. The mapping to the original document was checked by the transcription step; the working document is not in Git, so CI checks structure (every package, source, engine and profile is mapped, nothing verified, nothing selected), not the original text.

## State of each requirement

| Requirement | Specified | Implemented | Tested | Provisioned | Physically qualified |
|---|---|---|---|---|---|
| Catalogue data and validator | yes | yes | yes | n/a | n/a |
| 50 GiB creative ceiling | yes | yes (category ceiling) | yes | n/a | no |
| Secure archive validation and atomic install | yes | yes (ZIP) | yes (synthetic) | no | no |
| Lifecycle, derived availability, persistent enablement | yes | yes | yes | no | no |
| Management operations (service) | yes | yes | yes | no | no |
| Controller protocol operations and display screens | yes | **no** | no | no | no |
| Fetching / preparation-host tooling | yes | **no** | no | no | no |
| Engine selection and rendering | no (candidates) | no | no | no | no |
| Creative dependency export in archives | yes | **no** | no | no | no |
| Licence verification, audition, qualification | yes | state model only | no | no | no |

Unimplemented items are owned by later waves; none blocks the V4T work of this PR. Engine selection, licence verification of actual downloads, listening and appliance qualification need owner decisions and hardware. **NOT RUN:** every acquisition, every render, every audition, sound quality, throughput and appliance suitability.

## Qualification workflow

Per resource: source and licence evidence of the acquired archive, installed footprint, mapping inspection, short audition from authorised events, renderer and hardware evidence, then enablement. The eight tasks are recorded in the catalogue (`qualification_tasks`).

## Lifecycle evidence and storage admission (third remediation, D-CR-9 and D-CR-10)

Licence verification, integrity, technical qualification and audition approval are recorded per **exact artifact** (archive and content digests) and, for qualification, per renderer or adapter identity and version. A different artifact clears the previous evidence; an exact repair keeps it; uninstall clears it; operator enablement preferences always survive; evidence that does not match the installed artifact is inapplicable even if persisted. Catalogue-level licence claims never count as verification. The persisted state (schema 2) is strict and fails closed.

Storage admission is the creative authority's own ledger (`StorageDomains.probe` for the read-only plan, `admit` for the reservation): the 50 GiB `instruments` ceiling counts installed bytes, retained versions, staged archives, extraction and pending reservations once, with the 10 GiB filesystem reserve separate. Unknown sizes or free space and any unavailable, unsafe, substituted or shared creative domain never fit, and nothing is created on the system filesystem. No acquisition or provisioning executor exists in this build (CR1).

Reservation (F14): only a plan this manager issued can be reserved, for the bytes re-derived from its registered measurements; modified, reused or stale plans are refused. Browsing (F15): the catalogue never needs creative storage; without it, or with an unreadable state document, installed and qualified state is reported unknown and every source is unavailable for the real reason.
