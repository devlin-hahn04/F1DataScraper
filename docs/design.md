# Trackside data collection and database handoff

- Date: 2026-12-30
- Status: Collector architecture/export-model baseline locked. M1 audit tool implemented; production collection and exhaustive historical coverage verification pending.
- Scope: This repository's transition from a Supabase JSON scraper to an evidence-backed collector for Trackside's PostgreSQL ingestion service.

The [implementation plan](implementation-plan.md) defines the version-1 collector data model, exact module responsibilities, command behavior, build sequence, and verification requirements. This design explains the domain and source decisions. Neither document claims that the proposed collector has been implemented or that the backend has accepted an ingestion schema.

M1 progress is recorded in [source-coverage.md](source-coverage.md). The audit command now saves resumable source observations and evidence; these are not final database submissions. Full 2024 pilot checks and a bounded 2023 cancellation check were executed. The historical corpus and production collectors remain open work.

## 1. Decision and executive summary

Keep a scheduled data collection job, but replace routine browser scraping with API requests. Use Jolpica for core reference information and historical post-race standings, OpenF1 for selected modern event metadata and optional photos, and official FIA documents for publication stages or entry information that the APIs cannot establish.

An HTML/browser scraper is not inherently necessary. A collector still is: the APIs do not populate Trackside, reconcile identities, prove completeness, coordinate championship snapshots, or retry delivery. The remaining non-API work should be narrowly scoped official-document discovery/parsing, preferably over ordinary HTTP. Selenium is justified only if a required source is proven inaccessible without browser rendering.

Do not claim full compliance merely because an endpoint returns data. In particular, pre-race GP entry coverage, historical event identities, cancelled/postponed calendar history, publication revisions, and coverage of every sprint-era championship document remain validation work.

The database and read-only FastAPI service are in the separate repository `C:\Documents\Trackside_Backend`. Its instructions, README, initial schema migration and relevant implementation-plan sections were inspected during the follow-up interview. The implementation plan locks the collector's envelope fields; they are not existing database columns or an agreed backend endpoint schema.

### Follow-up interview decisions

- Deliver collector payloads first: implement validated, replayable JSON exports in this repository. Backend loading, database migrations and ingestion endpoints are separate work.
- Use the API-first hybrid source policy: Jolpica for cumulative post-race standings with source evidence, FIA documents for post-sprint and unresolved cases. This does not authorize guessing through conflicts or skipping validation.
- Audit actual coverage before deciding whether manually reviewed, source-backed inputs are permitted. No manual-input fallback has been approved.
- No active consumers depend on this repository's Flask endpoints or Supabase output. Retire those legacy paths after verifying their collector/export replacements; compatibility adapters are unnecessary.
- Target new exports about 15–30 minutes after upstream publication during event windows. This is a collection target, not a guaranteed upstream or GitHub Actions SLA.
- Keep the small, flat module arrangement with one CLI and no service-class hierarchy.
- Persist opaque event keys and provider aliases in a version-controlled event registry. Adding an OpenF1/FIA alias must not change an existing collector event key.
- Map Jolpica's documented championship `positionText: "-"` label to `unranked` with a null position; preserve the original label and source evidence. This approval does not cover missing or unknown labels.
- A source-confirmed not-yet-published dataset is `unavailable` and does not alone fail a valid collection report. Partial/failed collection and validation errors fail the run. Readiness remains false whenever requested required datasets are incomplete.

### Backend schema findings

`migrations/versions/0001_initial_schema.py` is the backend schema source of truth. It defines eight tables and confirms the handoff's reference, calendar, entry and standings fields.

- `driver.driver_key` and `circuit.circuit_key` are unique text keys. Constructors use unique `(season_year, constructor_key)` keys. Exports must identify their source namespace so the future importer can encode/map these keys consistently.
- `race` has an identity database ID and unique `(season_year, round_number)`, but no durable source event key. Source-event alias persistence remains a backend integration decision; season/round must not become the collector's permanent identity.
- Rounds and positions use positive `SMALLINT`; driver numbers are 1–99. Validate database upper bounds as well as positivity when preparing exports.
- Standings use finite unconstrained `NUMERIC`, with `ranked`, `unranked`, and `excluded` classification checks. Collector decimal strings fit this model without rounding.
- `standings_stage`, `standings_updated_at`, and `lineup_published_at` belong to backend publication state. The collector supplies requested stage and evidence, not fabricated accepted-publication timestamps.
- Production ingestion, retry/freshness policy and source authenticity checks remain unimplemented. The existing read routes are not upload endpoints.

## 2. Goals and boundaries

Deliver reference records, durable calendar events, complete GP lineups, and separately sourced cumulative WDC/WCC snapshots from 2014 onward. Preserve source identities, exact points, official positions, stages, corrections, and collection evidence.

The collector owns retrieval, source interpretation, local validation, evidence capture, and repeatable delivery. The backend owns canonical database IDs, source-to-database mapping, accepted revision policy, validation at ingestion, atomic standings publication, and publication timestamps.

No new read API, telemetry pipeline, championship scoring engine, or generic provider framework is needed. Photos/logos are optional enrichment and must never block core ingestion. The backend retains the latest accepted event snapshot; evidence artifacts may retain older observations without changing that database retention model.

## 3. Current repository and required changes

| File | Current behavior | Planned change |
| --- | --- | --- |
| `F1Scaper.py` | Selenium scrapes hard-coded 2026 tables; name-keyed dictionaries; current-year FastF1 schedules; latest-session photos | Replace table collection with source-specific API collectors; explicit season/event/stage; add GP entries, identities, validation, and collection evidence |
| `F1Scaper.py` calendar functions | Duplicated name-keyed circuit maps, formatted dates with a CET label, silent Miami fallback, skipped events on errors | Use source circuit records and aware UTC timestamps; preserve events; remove invented metadata; collect sprint and status evidence |
| `save_data.py` | M1 audit CLI implemented; legacy Supabase writer removed | Add production collect/offline-validate operations and immutable submission bundles in M5 |
| `audit.py`, `http_client.py` | M1 source inventory, evidence cache, bounded requests and resume implemented | Use audit findings to drive verified normalized source adapters; keep audit reports distinct from submissions |
| `app.py` | Live-scraping Flask routes; imports missing `getTeamLogos` | Retire the obsolete Flask entry point after collector/export verification; user confirmed no active consumers |
| `.github/workflows/main.yml` | M1 offline tests and bounded manual audit/artifact upload; no Supabase credentials or browser setup | Add scheduled production collection and final-export automation in M7 |
| `requirements.txt` | Selenium, Flask, Supabase, FastF1, pandas, requests | Remove dependencies only after their callers retire; retain requests; evaluate FastF1 compatibility before upgrading/removing; add PDF support only after document samples prove it necessary |
| `README.md` | M1 audit commands, dependencies, report semantics and replay documented | Extend for future collection/submission operations as implemented |

Add small source modules for Jolpica and official documents, plus one validation module and fixture-based tests as these capabilities are implemented. Keep `save_data.py` as the job entry point initially. Do not create a separate service or orchestration platform.

The existing spelling `F1Scaper.py` can stay during migration; renaming it does not help meet the data contract.

## 4. Source feasibility: evidence versus assumptions

Checked public documentation, selected live API responses and document text during the design and follow-up audit. This is a coverage assessment, not an exhaustive historical event/stage audit.

| Requirement | Primary candidate | Evidence and limits | Design consequence |
| --- | --- | --- | --- |
| Drivers, constructors, circuits | Jolpica | Live responses contain `driverId`, `constructorId`, `circuitId`, names, and circuit locations | Use source-qualified IDs; scope constructors by season; validate historical naming rather than assuming profiles are immutable |
| Calendar and sprint schedule | Jolpica; FastF1 where needed | Jolpica documents race and sprint times. FastF1 documents session names, format, local-aware timestamps and naive-UTC fields | Prefer direct calendar API; retain FastF1 only for a demonstrated missing field; do not infer unknown sprint absence from an incomplete response |
| Stable modern event identity | OpenF1 | Documents unique `meeting_key`, `session_key`, and `circuit_key`; history begins in 2023 | Use meeting keys where mapped and verified; establish persistent aliases for other years/sources |
| Cancellation | OpenF1 plus official calendar evidence | Current docs include meeting/session `is_cancelled`; full historical coverage is not established | Preserve cancellation evidence; do not infer cancellation from disappearance |
| Postponement and unassigned rounds | Official calendar evidence | No checked API contract establishes complete historical support | Explicit gap adapter and persistent event registry required; missing evidence blocks the affected calendar record |
| Post-race cumulative WDC/WCC | Jolpica | Separate round-specific standings endpoints expose string points, positions, labels, totals and pagination | Primary API path, conditional on backend acceptance of this secondary source and stage/revision checks |
| Post-sprint cumulative WDC/WCC | FIA championship documents | Miami 2024 FIA event page links separate WDC/WCC PDFs under Sprint Race and Race | A concrete official source exists; verify contents, parsing and coverage before enabling the stage |
| Modern championship enrichment | OpenF1 | Beta championship endpoints are race-session-only; `points_current` can be during or after the race | Not an accepted official snapshot by default; do not substitute live projections or assume a post-sprint endpoint |
| Complete GP lineup before race | Official event entry documents | Neither a session participant endpoint nor a starting grid proves the full GP entry list; document coverage not yet established | Find and validate GP entry documents and revisions; otherwise report unavailable/partial |
| Historical weekend membership/number | Jolpica race results, checked against entries | Verified result-level driver/constructor/number and a DNS case; results are available after the event and do not prove every entry edge case | Backfill candidate only after completeness checks; use result `number`, never profile `permanentNumber` |
| Photos | OpenF1 | Driver session records include headshot URLs but not a cross-season driver ID | Optional enrichment through explicit identity crosswalk; unknown photos stay null |
| Logos | No selected source | Optional and not currently collected | Null initially |
| Source publication/revision | FIA documents; response metadata where supplied | API samples do not expose a reliable publication revision | Capture available evidence; never equate collection time or a content fingerprint with revision precedence |

### Concrete checks

- Miami 2024 round 6: Jolpica returned 21 WDC rows and 10 WCC rows. Bearman is in cumulative WDC despite not appearing in that event's 20-row GP result. Standings must not be filtered to the weekend lineup.
- The same WDC response gives Norris and Sainz 83 points with different official positions. Point sorting is not a substitute for rank.
- Miami 2024 result rows expose Norris's weekend `number` as `4` while his driver reference currently reports `permanentNumber` as `1`. Historical reference profiles must not supply weekend numbers.
- Sao Paulo 2024 round 21: the filtered Albon result has `number: "23"`, `status: "Did not start"`, zero laps and a Williams constructor reference. DNS entrants can appear in this API, but one example is not a guarantee of universal entry coverage.
- Australia 2014 round 1: Jolpica returns circuit ID, circuit name, country/locality/coordinates and a UTC race time, demonstrating early target-season calendar support.
- FIA's Miami 2024 event page exposes separate post-sprint and post-race championship document links. Document links were verified; PDFs were not parsed in this design exercise.

### Follow-up source audit results

- Jolpica calendar endpoints for 2014–2026 returned 275 rows in total, matching each response's reported total. The checked records expose race/sprint schedules but no race status or durable source event ID. These counts describe API-listed events, not the full historical calendar including cancellations.
- Separate season-final/latest-round WDC and WCC endpoints returned data for all 13 seasons after throttled requests were retried. This does not verify every historical round or source revision.
- OpenF1 returns Imola 2023 as meeting `1209` with `is_cancelled: true`, including a cancelled race session and its scheduled start. This establishes a concrete cancellation path, not complete cancellation history before 2023.
- FIA's Australia 2024 entry PDF includes Logan Sargeant; Jolpica's event results return no Sargeant row. Results alone cannot establish the complete GP entry set.
- FIA's Abu Dhabi 2024 entry PDF separates extra P1-only participants and uses superscript footnotes beside numbers. Entry parsing must respect sections and layout.
- Miami 2024 post-sprint PDFs expose text including Verstappen's cumulative 118 points and Red Bull's 209 points. The combined Championship Points after Sprint PDF includes separate driver and constructor tables. Low-level text inspection established feasibility; a production row/layout parser was not built or verified.
- FIA's checked Australia 2014 archive paths return 404. Checked British 2021 pages expose an entry list and post-race championship document but no post-sprint championship link. Other archive paths may exist; these remain coverage gaps to investigate.
- Actual API 429 responses and `Retry-After` values were observed. Collection must checkpoint and distinguish throttling from an unpublished dataset.

### Is scraping necessary?

| Option | Assessment |
| --- | --- |
| Strict API-only | Simplest operation, but full compliance is not demonstrated for pre-race entries, post-sprint official snapshots and calendar history. Cannot be described as complete without another suitable API or changed requirements. |
| API-first hybrid — selected | APIs handle routine structured data; official-source adapters cover proven gaps and conflicts. Most existing Selenium work can be removed after parity verification. |
| Official-source-first | Stronger direct publication evidence, but more document parsing, identity crosswalks and historical discovery work. Use if backend policy requires direct official evidence for every standings publication. |

Jolpica and OpenF1 are data providers, not proof that a row is an official accepted publication. Backend owners must explicitly approve source authority and provisional/final handling. If direct official evidence is mandatory, pair FIA WDC/WCC documents for post-race as well as post-sprint, with API data used for identity and cross-checking.

## 5. Architecture

```text
Scheduled/manual job: season + target event + requested datasets/stage
                  |
     Source retrieval and raw evidence capture
     Jolpica | OpenF1/FastF1 | targeted FIA documents
                  |
     Explicit identity crosswalk + normalized domain records
                  |
     Dataset validation and independent completeness outcomes
                  |
     Immutable submission artifact + coverage report
                  |
     Future backend importer/protected ingestion endpoint [separate milestone]
                  |
     Backend mapping, revision policy and atomic publication
                  |
     Existing PostgreSQL + read-only FastAPI
```

Deliver versioned JSON artifacts with documented fields and validation so a future backend importer can consume them. Backend importers/endpoints and authenticated network delivery are outside the selected implementation scope. Preserve submission identity for later replay without claiming that an export was accepted or published by the database.

Collect reference data, calendar, entries and standings independently. A failed optional photo fetch must not prevent a lineup submission. A failed WCC fetch must not prevent reporting WDC availability, but must prevent publishing a combined standings update.

## 6. Identity and mapping contract

Every identity carries a source namespace and key. A source key is an opaque value even if its spelling resembles a name.

| Entity | Proposed source identity |
| --- | --- |
| Driver | `jolpica` + `driverId` |
| Constructor | `jolpica` + season + `constructorId` |
| Circuit | `jolpica` + `circuitId`; mapped OpenF1 circuit aliases where verified |
| Every event | Persisted opaque collector UUID in `data/events.json`; verified OpenF1 meeting keys, FIA IDs and other provider identities are aliases, not replacements for that key |

Jolpica's year/round is a retrieval locator, not a durable event identity. A Wikipedia URL, event name, circuit/date combination, or year/circuit combination is not automatically a permanent key. Store these as matching evidence only.

Use the approved version-controlled event registry for every event. Assign its collector key once and attach verified provider identities, source locators and evidence. A new provider alias, changed round or changed date does not create a new event key. Registry changes require review; scheduled collection reports proposed/unmapped events without automatically committing repository changes. This key is not a canonical database ID; the future importer must persist its database mapping. Never recreate identities in an ephemeral cache.

Cross-source matching can propose candidates using season, venue, event context and known aliases, but must not silently merge ambiguous records. In particular, multiple events can share one venue in one season. Unmapped identities block affected authoritative datasets and appear in errors.

OpenF1 driver numbers and team names are contextual aliases, not permanent identities. FIA documents may use names and numbers; resolve these through an event-scoped, reviewed crosswalk. Persist approved mappings. Preserve season-specific constructor branding separately from global source profiles.

## 7. Collector interchange baseline

Use the version-1 JSON envelope and record fields defined in the [implementation plan](implementation-plan.md#3-version-1-export-data-model). This locks the collector's interface for implementation; the future backend importer/endpoint contract remains separate.

### Envelope and dataset metadata

| Field | Meaning |
| --- | --- |
| `schema_version` | Version of the agreed interchange contract |
| `submission_id` | Unique delivery identity created once and retained for all retries |
| `collector_version` | Collector build/version for reproducibility |
| `created_at` | UTC time the export envelope was created; not source publication time |
| `target` | Season, durable event reference where applicable, requested standings stage |
| `datasets` | Reference/calendar/entries/WDC/WCC results, each with its own outcome and evidence |
| `readiness` | Derived completeness for the requested data and paired standings; not database acceptance |
| Dataset `status` | `complete`, `partial`, `unavailable`, or `failed` |
| Dataset `records` | Collected facts; empty records do not independently imply a valid empty dataset |
| Dataset `evidence` | Source namespace, URLs, collection time, publication/update time or revision when known, raw artifact references, reported total and pagination evidence |
| Dataset `errors` | Missing fields, failed pages, unmapped IDs/labels and conflicting evidence |

Unknown source update/revision values are null. Collection timestamps are UTC and distinct from source publication and backend acceptance times. Evidence may reference several requests/documents for one normalized dataset.

### Domain records

| Record | Required fields and rules |
| --- | --- |
| Season | Championship year, initially 2014 onward |
| Driver | Source reference, display name; nullable latest photo URL |
| Constructor | Source reference, season, display name; nullable logo URL |
| Circuit | Source reference, name, country; nullable city, latitude, longitude; enforce geographic ranges |
| Calendar event | Durable event reference, season, circuit reference, name, positive/null round, aware/null race start, boolean sprint flag, aware/null sprint start, evidence-backed scheduled/completed/postponed/cancelled status |
| GP entry | Event reference, driver reference, season-scoped constructor reference, integer weekend number 1–99 |
| WDC row | Driver reference, exact decimal-string cumulative points, classification, official positive/null position |
| WCC row | Season-scoped constructor reference, exact decimal-string cumulative points, classification, official positive/null position |

No placeholder names, images, coordinates or manufactured midnight start times. A missing required field makes the affected dataset incomplete; it is not permission to invent a record. If sprint presence cannot be established, do not emit a fabricated false boolean. If sprint is false, sprint start must be null.

### Standings semantics

- `ranked` requires a positive official position. `unranked` and `excluded` require null positions and source evidence.
- Preserve original classification labels in evidence. Numeric Jolpica position labels with matching positive positions support ranked rows. The approved `-` mapping is `unranked` with a null position. Explicit championship exclusion evidence supports `excluded`; other labels, including ambiguous disqualification meanings, stay unresolved until their source-specific interpretation is established. Do not infer classification from a missing position.
- Race-result `dsq`/status is not championship classification.
- Preserve point strings without binary floating-point conversion, fixed-scale rounding, or integer conversion. If an API uses JSON numbers, decode decimal tokens directly using decimal-aware parsing before normalization. Accept signed finite decimal totals and downward corrections under backend policy.
- Never calculate WCC from driver totals, rankings from points, or cumulative post-sprint snapshots by adding sprint points to an earlier table.
- Do not filter standings to GP entrants. Do not derive GP lineups from standings constructor lists: Jolpica documents these as all constructors a driver represented in that season.
- `pending` describes no accepted event snapshot in the backend. The collector reports availability for a requested stage; it cannot assert that the backend has or has not accepted a snapshot.

### Illustrative row mappings, not complete submissions

Miami 2024 API WDC row: `jolpica/norris`, points `"83"`, official position `4`, classification `ranked`. GP result entry: the same driver reference, constructor `jolpica/2024/mclaren`, weekend number `4`.

Sao Paulo 2024 Albon DNS row remains a GP entry with driver `jolpica/albon`, constructor `jolpica/2024/williams`, number `23`. It must not be discarded because laps are zero.

These examples intentionally omit envelope/evidence fields and do not satisfy the complete-payload handoff deliverable.

## 8. Completeness, stage and calendar rules

### API completeness

Follow every page using returned limit/offset/total, validate target season/round on every response, detect missing/duplicate entities and inconsistent totals, and record all request URLs. A successful HTTP response or an expected grid size does not prove semantic completeness. Jolpica defaults to 30 items and documents a maximum page size of 100.

Unexpected response shape, missing required fields, unknown classification or ambiguous identity prevents complete status. A failed request is failed; a successfully checked source with no published dataset is unavailable; some valid rows plus unresolved omissions is partial.

### Official documents and GP entries

Discover document links from the event's published page rather than constructing filenames. Keep document URL, event/stage context, available revision/date, and raw evidence. Validate extracted headings, rows, continuation pages, footnotes and required fields. Do not accept a PDF parser's success exit as proof of completeness.

Use the GP entry list and applicable revisions for pre-race lineups. Practice participant lists, sprint grids and current driver rosters are insufficient. Historical race results may supply lineup candidates only after validating withdrawals/DNS/substitution coverage against entry evidence. Missing entries remain unknown, never an empty replacement.

### Paired standings

Both WDC and WCC must be complete and demonstrably refer to the same durable event and publication stage. Separate successful fetches, equal collection times, or unchanged responses do not prove matching source revisions. Capture each dataset's evidence independently and the basis for pairing them. If compatibility cannot be established, send observations without marking the pair ready for publication.

For FIA documents, use the event page's Sprint Race/Race section and document contents to establish stage; do not derive stage solely from a guessed filename. A post-sprint pair is valid only for a verified sprint weekend. Do not let a late post-sprint retry overwrite an accepted post-race snapshot.

### Calendar retention

Never delete an event because it disappeared from a feed. Preserve it and report the discrepancy. Only explicit source evidence changes it to postponed/cancelled. Persisted prior observations help retain known events but cannot reconstruct cancellations that were never collected; historical backfill requires archival evidence.

Scheduled end/start times are not completion evidence. Use reliable published classification or explicit session-completion evidence under the approved source policy. Calendar completion is independent from standings readiness. FastF1 UTC fields are documented as timezone-naive UTC; explicitly attach UTC according to that contract before serializing, rather than relabelling arbitrary naive times.

## 9. Delivery, retries and corrections

For this milestone, persist the immutable payload and raw evidence as an export bundle. There is no network delivery or backend receipt. GitHub workflow artifacts support download and later importer replay, but are not automatically permanent storage or a durable delivery queue. Configure explicit retention and document recovery. Local FastF1 cache is not an identity registry.

- Offline validation/reuse of an existing bundle preserves its submission ID and payload. A new collection produces a new observation/submission identity. Future delivery retries must reuse the original bundle.
- Retain an unchanged-data/content fingerprint to identify re-observations separately from network retries. It is not a source revision, proof of authority, or authorization for correction.
- Proposed HTTP policy: explicit connect/read timeouts; at most three total attempts for transient network/5xx failures; exponential backoff with jitter. Respect `Retry-After` for 429 responses, persisting for a later run if the wait exceeds the job budget. Do not repeatedly retry permanent validation/auth failures.
- Backend acknowledgments, accepted/duplicate/rejected outcomes and network-delivery retries belong to the future ingestion milestone; collector exports must not fabricate them.
- Preserve reduced points, changed positions, and changed source evidence. Submit corrections as new observations with available supersession/revision evidence. Backend decides acceptance and precedence.
- A newer fetch time, a larger point total or a later job run cannot authorize replacement. Revisionless conflicts require backend policy, potentially a manual decision.
- Backend publishes WDC/WCC and metadata in one transaction; partial ingestion must never replace accepted lineups or standings. Publication timestamps are set after commit.

## 10. Collection schedule and operations

Before M1, the workflow ran on push/manual triggers, fetched WDC/WCC twice and had no explicit retry policy. M1 replaces that active path with offline tests plus a bounded manual audit, persisted evidence and retry/cooldown handling. Scheduled production collection remains M7 work.

Proposed initial schedule, subject to source limits and product freshness approval:

| Work | Cadence |
| --- | --- |
| Current/announced-next-season calendar | Every six hours; retain known events and report source changes |
| Event entries/documents | Hourly routine event-week discovery, increasing to 15-minute checks in active publication/change windows to meet the approved freshness target |
| Championship publication checks | Every 15 minutes in bounded sprint/race publication windows, scheduled from session times; time triggers polling, not completion/stage acceptance |
| Recent-event corrections | Daily for 14 days, plus manual targeted recollection |
| Historical backfill | Explicit season/event batches with checkpoints, resumable pagination, and shared provider request budget |
| Optional photos | Weekly or when newly mapped drivers appear |

Use GitHub Actions initially, with manual target/backfill inputs and concurrency control so overlapping jobs do not race deliveries. Actions cron is best-effort; use a dedicated scheduler only if a measured freshness requirement cannot tolerate its delays. Existing completed data remains available during upstream failures.

Budget by provider across all datasets and retries. Jolpica currently documents 4 requests/second and 500/hour for unauthenticated access; use a conservative budget below that and its required identifying User-Agent. OpenF1 currently documents 3 requests/second and 30/minute on its free tier. Its live window requires paid access; free historical calls should be scheduled outside that window. Revalidate limits before implementation.

The 14-day correction window is a polling policy, not a claim that later official changes cannot occur. Support targeted historical corrections at any time. Do not automatically recollect all seasons every scheduled run.

## 11. Implementation sequence and deliverables

### Phase A — source and backend contract proof

1. Implement the approved API-first source policy while retaining provisional/final and revision evidence for the future backend acceptance policy.
2. Implement the approved version-controlled collector event registry; leave its database mapping to the backend milestone.
3. Validate four pilot events: Australia 2014 (early history), Miami 2024 (sprint/post-race), Sao Paulo 2024 (DNS), and Imola 2023 (explicit cancellation). Add Australia/Abu Dhabi 2024 entry-parser regression samples as specified in the implementation plan.
4. Find complete GP entry documents and revisions; parse actual FIA WDC/WCC pilot documents. Record supported and unsupported cases instead of extrapolating coverage.
5. Implement the collector export contract in the implementation plan. Importer/endpoint authentication, acknowledgments and accepted-correction policy remain backend work.

Assignment: by 2027-01-06, the collector and backend owners should review these four pilot evidence bundles and decide which source paths qualify for production. This is a proposed review milestone, not a completed verification.

### Phase B — API collector and validation

Replace name-keyed standings output and fabricated calendar fallbacks. Add explicit source IDs, season/event targeting, paging evidence, decimal-string points, official positions, classification handling and independent collection statuses. Keep optional enrichment separate. Update all callers before removing old formats.

### Phase C — authoritative gap handling

Implement only the proven FIA discovery/document formats needed for sprint stages, GP entries and unresolved calendar evidence. Add event/source crosswalks. Do not introduce Selenium unless this source work demonstrates it is required.

### Phase D — collector handoff artifacts

Deliver the six requested handoff items: source/ID catalogue; representative reference/calendar payload; one complete GP lineup; matching complete WDC/WCC for one event/stage; partial/unavailable/correction/retry examples; schedule/retry documentation.

Full payload examples must contain every source row and their evidence; the row excerpts in this document do not replace them. Use verified captures for real complete datasets and clearly labelled synthetic fixtures for rare failure/precision cases.

For this collector milestone, replace Supabase output with export artifacts, remove duplicate collections and credential echoes, update dependencies and docs, and retire Flask/Selenium after replacement verification. No legacy consumer compatibility is required. Backend import and authenticated delivery remain separate milestones after their contract is agreed.

### Phase E — controlled backfill and production enablement

Backfill from 2014 in resumable batches. Produce a coverage report by event/dataset/stage, including missing calendars/entries/documents. Do not label the entire historical corpus complete because the pilot passed. Automated publication and its backend transaction tests remain a separate milestone.

## 12. Acceptance criteria

Collector fixture tests must cover:

- Exact signed decimal strings including `"100.125"`, `"-0.125"`, and higher precision; no rounding or float conversion.
- Official tied-point positions; ranked/unranked/excluded validation; unknown source labels held for mapping.
- A cumulative WDC driver absent from the event lineup; WCC sourced independently.
- DNS inclusion, practice-only exclusion, substitutions, weekend number changes and historical constructor membership.
- A rescheduled/renumbered event retains identity; two weekends at one circuit remain distinct; cancelled events remain present.
- Aware/null timestamps, sprint rules, invalid coordinate ranges, and no invented Miami/TBD metadata.
- Incomplete pagination, duplicate IDs, missing fields, HTTP failures, partial/unavailable distinctions, and parser continuation-page failures.
- WDC ready/WCC unavailable produces no publishable pair; sprint/race mismatch and late stage rollback are rejected.
- Same-submission retry, new-collection repeat, downward correction, ambiguous mappings and stale/revisionless conflicts.

Backend integration checks must establish that paired standings publish atomically, failed/partial lineups never clear accepted entries, duplicate delivery is harmless, and publication times are set only after successful commit.

SUCCESS by 2027-01-06 for the design-validation milestone: four reviewed pilot bundles identify a supported source or explicit blocker for every required dataset; Miami has verified paired post-sprint and post-race evidence; retry/partial/correction examples have an agreed backend outcome. Do not enable full-requirement production publication while any mandatory coverage path or acceptance rule remains unresolved.

## 13. Open decisions and release blockers

1. Collector source selection is approved. The future backend still needs an accepted-publication, provisional/final and revisionless-correction policy.
2. Exact database support for mapping the approved collector event keys and provider aliases.
3. Complete pre-race entry sources and revision handling, including last-minute replacements.
4. FIA document content/parsing reliability and archival coverage, particularly every required sprint stage.
5. Archival cancelled/postponed calendar coverage and ambiguous status handling.
6. Mapping of additional championship labels beyond the approved numeric-rank and `-` cases, where source meaning is ambiguous.
7. Endpoint/importer schema, credentials, acknowledgment behavior, stale/revisionless correction policy, and durable delivery retention.
8. Whether the approved 15–30-minute export target needs paid upstream access or a scheduler beyond best-effort GitHub Actions. Legacy consumer dependencies are resolved: none remain.

## 14. Sources and verification limits

- [Jolpica API documentation](https://github.com/jolpica/jolpica-f1/blob/main/docs/README.md), [driver standings](https://github.com/jolpica/jolpica-f1/blob/main/docs/endpoints/driverStandings.md), [constructor standings](https://github.com/jolpica/jolpica-f1/blob/main/docs/endpoints/constructorStandings.md), [races](https://github.com/jolpica/jolpica-f1/blob/main/docs/endpoints/races.md), [rate limits](https://github.com/jolpica/jolpica-f1/blob/main/docs/rate_limits.md).
- Live samples: [Miami 2024 WDC](https://api.jolpi.ca/ergast/f1/2024/6/driverStandings.json), [WCC](https://api.jolpi.ca/ergast/f1/2024/6/constructorStandings.json), [GP results](https://api.jolpi.ca/ergast/f1/2024/6/results.json), [Albon DNS](https://api.jolpi.ca/ergast/f1/2024/21/drivers/albon/results.json), [Australia 2014 calendar](https://api.jolpi.ca/ergast/f1/2014/1.json).
- [OpenF1 documentation](https://openf1.org/docs/) and [access/coverage information](https://openf1.org/). Championship endpoints are documented as beta and race-session-only. Meeting/session cancellation flags are present in the checked documentation.
- [FastF1 schedule documentation](https://docs.fastf1.dev/events.html), served as version 3.6.1 during review. This repo pins 3.3.9; current documentation does not establish that the installed version supports all described behavior or current upstream backends.
- [FIA Miami 2024 event and timing information](https://www.fia.com/events/fia-formula-one-world-championship/season-2024/miami-grand-prix/eventtiming-information). The initial design checked links; the follow-up audit inspected sample document text. Production row extraction and historical completeness remain unverified.
- Follow-up audit sources: [Miami decision documents](https://www.fia.com/documents/championships/fia-formula-one-world-championship-14/season/season-2024-2043/event/Miami%20Grand%20Prix), [Australia 2024 entries](https://www.fia.com/sites/default/files/decision-document/2024%20Australian%20Grand%20Prix%20-%20Entry%20List.pdf), [Abu Dhabi 2024 entries](https://www.fia.com/sites/default/files/decision-document/2024%20Abu%20Dhabi%20Grand%20Prix%20-%20Entry%20List.pdf), [Imola cancellation](https://api.openf1.org/v1/meetings?year=2023&country_name=Italy), and [British 2021 archive](https://www.fia.com/events/fia-formula-one-world-championship/season-2021/british-grand-prix/eventtiming-information). Sample document text was inspected, not production-parsed.

The design-stage probes used read-only API requests and in-memory document-text inspection. M1 has since implemented and executed the audit tool; current evidence and tests are recorded in source-coverage.md. The backend initial migration, instructions, README and relevant implementation-plan sections were inspected; no backend code was modified or database tests run. Samples do not prove provider-wide completeness, production PDF parser correctness or correction precedence. The initial office-hours supporting files and delegated grilling skill were unavailable; decisions were gathered through the interactive question tool.
