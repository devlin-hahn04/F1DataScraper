# Trackside collector implementation plan

- Date: 2026-12-30
- Status: Baseline locked. M1 audit tool implemented and pilot-verified; full historical audit and M2–M7 remain pending.
- Review target: [design.md](design.md), the existing scraper callers, and the inspected Trackside backend migration.
- Scope: Source coverage audit, validated collection and replayable local JSON exports. No backend ingestion or database changes.

## 1. Binding decisions and definition of done

This document turns the domain requirements in [the design](design.md) into an implementation contract. Field names below are locked for the collector's version-1 output. They are not an existing backend upload schema. A future importer maps these source references to generated database IDs.

| Decision | Accepted outcome | Approval |
| --- | --- | --- |
| Delivery boundary | Collector payloads first; no importer, write endpoint or direct PostgreSQL writes | Follow-up interview: Collector payloads first |
| Sources | API-first hybrid: Jolpica post-race standings, FIA documents for post-sprint and verified gaps, OpenF1 modern metadata | Follow-up interview: API-first hybrid |
| Legacy compatibility | No active Flask/Supabase consumers; retire obsolete paths after replacement verification | Follow-up interview: No active consumers |
| Freshness | Target exports 15–30 minutes after upstream publication; GitHub Actions is best-effort | Follow-up interview: About 15–30 minutes |
| D1: structure | Small flat modules, one CLI, no service-class hierarchy | Engineering interview: Smaller arrangement |
| D2: event identity | Version-controlled opaque event keys and verified provider aliases | Engineering interview: Event registry |
| D3: classification | Jolpica championship `-` maps to `unranked`, position null; preserve raw label | Engineering interview: Map to unranked |
| D4: process outcome | Confirmed unpublished data is a valid unavailable result; partial/failed collection fails the run | Engineering interview: Allow expected unavailability |
| Manual factual input | Not approved; decide only after the detailed coverage audit identifies actual gaps | Follow-up interview: Decide after coverage audit |

Done means the verified collectors produce contract-valid exports and the six requested handoff deliverables, with a coverage inventory that exposes every remaining gap. It does not mean that PostgreSQL has been populated. Full historical compliance cannot be claimed while required historical datasets remain unsupported.

The proposed four-event source-proof review date in the design is a planning milestone, not evidence that the review has happened. Include Australia 2014, Miami 2024, Sao Paulo 2024 and Imola 2023; expand regression samples to Australia and Abu Dhabi 2024 for the entry-list failures observed during the audit.

## 2. Locked folder structure and ownership

This is the target structure. M1 now implements the audit entry point, `audit.py`, shared HTTP evidence support and audit tests. The contract/identity/production-adapter modules remain future work. See [M1 source coverage](source-coverage.md) for implementation and verification evidence.

```text
F1DataScraper/
  save_data.py                  # CLI, job orchestration, atomic export bundles
  audit.py                      # M1 source inventory and mutable resumable audit reports
  contract.py                   # version-1 shapes, validation, exact serialization
  identities.py                 # sole owner of registry and alias interpretation
  http_client.py                # HTTP reliability and raw-evidence capture
  jolpica.py                    # Jolpica response semantics and pagination
  openf1.py                     # meeting/session metadata and cancellation evidence
  fia.py                        # document discovery and supported PDF layouts
  data/
    events.json                 # reviewed persistent event registry
    source-aliases.json         # reviewed contextual entity-label crosswalks
  docs/
    design.md                   # domain, source reasoning, historical audit findings
    implementation-plan.md      # this contract, blueprint, tasks and test plan
    source-coverage.md           # M1 live findings and verification limits
  tests/
    test_audit.py                # M1 CLI/inventory/resume behavior
    test_http_client.py          # HTTP retry/cache/evidence boundary
    test_contract.py
    test_sources.py
    test_cli.py
    fixtures/                   # real source captures plus labelled synthetic cases
  exports/                      # generated, Git-ignored bundles and audit checkpoints
  requirements.txt
  README.md
  .gitignore
  .github/workflows/main.yml
```

Retire `app.py` and `F1Scaper.py` after their callers have moved. Retain the existing `save_data.py` entry-point name to avoid an unnecessary rename. Do not create a web server, ORM, repository/service class hierarchy or configurable provider framework.

Eight runtime modules plus the listed data, test, documentation and configuration files total approximately 22 authored paths, excluding fixture captures and the two retired modules. `audit.py` remains the source-inventory owner rather than crowding all inventory logic into the CLI or confusing its report with a database submission. The alternative layered package arrangement adds pass-through boundaries without changing coverage. Source-specific production parsing still belongs in the future source modules and shared wire invariants in `contract.py`.

### Dependencies and runtime

- Retain installed `requests` for HTTP; use standard-library `argparse`, `json`, `decimal`, `datetime`, `uuid`, `hashlib`, `pathlib`, `html.parser` and `unittest` where they fit.
- Evaluate `pypdf` as the initial PDF dependency against captured documents before pinning a compatible version. Text presence was probed; production layout extraction has not been verified.
- Keep the current Python 3.10 workflow baseline unless dependency proof establishes an upgrade requirement. Local audit probes used Python 3.13, so they do not establish 3.10 compatibility.
- M1 local tests pass on Python 3.12 and 3.13; the offline CI matrix covers 3.10 and 3.12. The live FastF1 3.3.9 comparison was verified on 3.12; missing packages in another interpreter are reported explicitly.
- Remove Flask, Supabase, Selenium, dotenv, pandas and FastF1 only when all their runtime callers retire. Add back a schedule dependency only for a demonstrated source gap.
- No paid API access or new external service is required by this baseline. If a coverage/freshness path needs it, report the dependency rather than silently relying on it.

## 3. Version-1 export data model

### 3.1 Primitive and identity rules

| Type | Exact meaning |
| --- | --- |
| `SeasonYear` | JSON integer 2014–32767; booleans are not integers for validation |
| `PositiveSmallInt` | JSON integer 1–32767 |
| `EventKey` | Opaque UUID string assigned once in the reviewed event registry |
| `SourceRef` | Object with nonempty string fields `source` and `key`; never a display name/number manufactured into a permanent ID |
| `ConstructorRef` | `SourceRef` plus `season_year: SeasonYear` |
| `Timestamp` | ISO 8601 string with an explicit offset; serialize UTC using `Z` |
| `ExactDecimal` | Finite decimal string; validate with `Decimal`, never convert through float or round to fixed scale |
| `SnapshotStage` | `post_sprint` or `post_race`; `pending` remains backend acceptance state |
| `DatasetStatus` | `complete`, `partial`, `unavailable`, or `failed` |

Initial source namespaces are `jolpica`, `openf1`, `fia` and `trackside-collector`. Provider numeric keys are serialized as opaque strings. Driver/circuit references have no season; constructor references always do. Names and contextual labels can be matching evidence but are not permanent entity keys.

ExactDecimal accepts ASCII decimal notation with an optional sign, fractional part and decimal exponent. Reject whitespace, underscores, non-ASCII digits and non-finite values; `Decimal` parsing alone is not the complete wire-format check. Changes to required fields or their meaning require a new schema version, not silently changing version 1.

All nullable fields listed below must be present with null when unknown. Reject unsupported schema versions, unknown structural fields, non-finite numbers, duplicate object keys, malformed required fields and invalid cross-references. Source-specific raw fields remain in captured evidence, not arbitrary top-level extensions.

### 3.2 Submission envelope

| Field | Type / rule |
| --- | --- |
| `schema_version` | Integer `1` |
| `submission_id` | UUID string created once per new collection; immutable after bundle finalization |
| `collector_version` | Nonempty build/version string; include commit identification when available |
| `created_at` | Timestamp for envelope creation, distinct from source and backend publication |
| `target` | Object described below |
| `datasets` | Object keyed by the requested concrete dataset names, each a `DatasetResult` |
| `readiness` | Derived object described below, recomputed during offline validation |

`target` contains `season_year`, `event_key` (nullable), `standings_stage` (nullable), and `requested_datasets` (unique list of concrete names). Names are `seasons`, `drivers`, `constructors`, `circuits`, `calendar`, `lineup`, `wdc`, `wcc`. Its list must match the keys in `datasets` exactly; omission is not unavailability.

Lineup/standings requests require an event key registered in the target season. Standings collection requests both WDC and WCC together and requires an explicit stage. Reference/calendar-only requests have a null stage and may have a null event key. Post-sprint requests require a verified sprint event.

Collection includes the reference group whenever calendar, lineup or standings are selected, so the bundle can resolve its own domain references. `requested_datasets` records the expanded set, including these required dependencies.

`readiness` contains `requested_datasets_complete: boolean` and `standings_pair_complete: boolean|null`. The second is null only when standings were not requested. These are facts about collector completeness, not backend acceptance or authorization to apply corrections. A complete lineup/calendar may be useful independently when standings are unavailable.

### 3.3 DatasetResult and completeness

| Field | Type / rule |
| --- | --- |
| `scope` | One of the fixed scopes below |
| `status` | DatasetStatus |
| `reason` | Nullable string; required explanation for unavailable/partial/failed outcomes |
| `records` | List of valid normalized domain records; rejected raw rows stay in evidence/errors |
| `evidence` | List of SourceEvidence objects; evidence IDs are local to this dataset |
| `completeness` | Object: `records_received` integer, `records_rejected` integer, `source_total` integer or null, `pagination_complete` boolean or null, `document_pages_complete` boolean or null, `basis` list of nonempty evidence statements |
| `errors` | List of CollectionError objects |

Scopes are `selected_season` for seasons, `dependency_closure` for driver/constructor/circuit records referenced by this submission, `season_calendar` for calendar, `gp_entries` for lineup, and `event_stage` for WDC/WCC. Reference completeness means all dependencies of the submitted domain records are resolved; it does not claim the entire all-time driver catalogue was fetched.

- **Complete:** required records, relationships, context and source coverage are established; no unresolved errors. Source counts support completeness but do not establish GP eligibility or stage by themselves.
- **Partial:** useful valid records were collected, but required coverage/fields/mappings are unresolved. Do not discard those observations or label them complete.
- **Unavailable:** source context was successfully checked and establishes no published dataset yet, or an audited source explicitly does not provide it. A missing archive path alone does not establish this fact.
- **Failed:** retrieval, source interpretation or validation could not establish a usable dataset. An HTTP 404, homepage redirect, 429 or parser failure must not become a successful empty dataset.

An empty list is complete only if the source explicitly establishes a valid empty dataset. Never infer empty GP entries from absent results, failed requests or an expected grid-size heuristic. Known practice-only exclusions are not rejected GP rows; preserve the exclusion evidence separately in the completeness basis.

### 3.4 Domain records

Every record also carries nonempty `evidence_ids: list[string]` resolving to that dataset's evidence. Types below list the other exact fields; event/stage context for lineup and standings is inherited from `target`, not repeated on each row.

| Record | Fields |
| --- | --- |
| Season | `year: SeasonYear` |
| Driver | `driver_ref: SourceRef`, `name: string`, `photo_url: string or null` |
| Constructor | `constructor_ref: ConstructorRef`, `name: string`, `logo_url: string or null` |
| Circuit | `circuit_ref: SourceRef`, `name: string`, `country: string`, `city: string or null`, `latitude: ExactDecimal or null`, `longitude: ExactDecimal or null` |
| Calendar event | `event_key: EventKey`, `season_year: SeasonYear`, `source_ids: list[SourceRef]`, `circuit_ref: SourceRef`, `name: string`, `round_number: PositiveSmallInt or null`, `race_start: Timestamp or null`, `has_sprint: boolean`, `sprint_start: Timestamp or null`, `status: scheduled/completed/postponed/cancelled` |
| GP entry | `driver_ref: SourceRef`, `constructor_ref: ConstructorRef`, `driver_number: integer 1–99` |
| WDC row | `driver_ref: SourceRef`, `points: ExactDecimal`, `position: PositiveSmallInt or null`, `classification_status: ranked/unranked/excluded`, `source_classification: string or null` |
| WCC row | `constructor_ref: ConstructorRef`, `points: ExactDecimal`, `position: PositiveSmallInt or null`, `classification_status: ranked/unranked/excluded`, `source_classification: string or null` |

Required names/country are nonempty. Optional image URLs remain null when unknown. Latitude is -90..90; longitude is -180..180. Unknown optional values are not placeholders. Missing required status, identity or sprint presence makes the affected calendar incomplete, not permission to invent a value.

Constructor seasons must match the target/race season. Driver refs, constructor refs, circuit refs, event keys and GP racing numbers must be unique at their documented scope. Do not assume championship positions are database-unique or recompute official ties. A driver in WDC need not appear in the GP lineup.

### 3.5 SourceEvidence and CollectionError

SourceEvidence fields:

| Field | Type / meaning |
| --- | --- |
| `evidence_id`, `source` | Nonempty strings |
| `url`, `resolved_url` | Requested and final source URLs; retain redirects for context checks |
| `collected_at` | Timestamp when this observation was obtained |
| `source_published_at`, `source_updated_at` | Timestamp or null; do not interpret an ambiguous timezone as a known UTC time |
| `source_revision`, `raw_publication_label` | String or null; preserve original document/version/publication text |
| `observed_stage` | SnapshotStage or null; the source-established stage, not just the requested one |
| `raw_path`, `sha256` | Bundle-relative file path and digest, nullable if no body was captured |
| `http_status` | Integer or null |
| `transport_headers` | Object with nullable string fields `etag` and `last_modified`; neither automatically authorizes a newer revision |
| `page` | Nullable object: `offset`, `limit`, `row_count`, `total` integers for API pagination |
| `document` | Nullable object: `number` string or null, `declared_pages` integer or null, `parsed_pages` integer or null |

Evidence attached to a complete source-backed dataset must include its captured raw content. A retained historical fact whose original body is unavailable can remain an observation with provenance, but must not pretend it was freshly verified. Raw paths must resolve inside the bundle, with no absolute/traversal paths or symlink escapes. Capture public response bodies, not authentication headers or environment variables.

CollectionError fields are `code`, `message`, `evidence_id` (nullable), `record_index` (nullable integer), `field` (nullable string), and `source_value` (nullable JSON scalar). Initial codes include `http_error`, `rate_limited`, `invalid_response`, `wrong_context`, `incomplete_pagination`, `missing_field`, `invalid_field`, `unmapped_identity`, `unmapped_classification`, `unsupported_layout`, `incomplete_document`, and `source_conflict`.

### 3.6 Points, classifications and stage pairing

- Validate point strings directly using `Decimal`; preserve the original valid decimal representation without a float intermediate or fixed scale. If a source emits JSON numeric tokens, decode them with decimal-aware JSON parsing before normalization.
- Numeric championship labels with matching positive positions map to `ranked`. The approved Jolpica `-` label maps to `unranked` with null position. Explicit source-backed championship exclusion maps to `excluded`; ambiguous labels remain errors until mapped. Preserve the original source label.
- Do not use race-result DSQ labels as championship classifications. Do not derive WCC, rank from points, or post-sprint totals by adding sprint points to an earlier snapshot.
- Establish each dataset's event and stage from source semantics/documents. Both WDC and WCC must be complete and refer to the same event/stage before `standings_pair_complete` becomes true. A complete official document containing distinct WDC/WCC tables can evidence both independently.
- A pair does not claim synchronized upstream revisions. Preserve each observation's revision/evidence and report known conflicts. Fresh collection time, HTTP Last-Modified or a changed digest alone does not authorize correction precedence.
- Backend `standings_stage=pending`, `standings_updated_at`, `lineup_published_at`, database IDs and display-team fallbacks are not collector record fields.

## 4. Identity registry and calendar retention

`data/events.json` contains `schema_version: 1` and an `events` list. Each entry has `event_key`, `season_year`, `source_ids`, `locators`, `evidence_urls`, and nullable `retained_calendar`. Each locator has `source`, `season_year`, nullable `round_number`, and `url` as retrieval metadata, not identity. `retained_calendar` is an object containing a normalized calendar `record` and its `evidence` list; these retain original collection timestamps. Embedded evidence has a null raw path when the original body is not available in the registry. It is not freshly fetched data and cannot manufacture complete current coverage.

`data/source-aliases.json` contains `schema_version: 1` and an `aliases` list. Each entry has `entity_type` (driver/constructor/circuit), `source`, nullable `source_key`, nullable `source_label`, nullable `season_year`, nullable `event_key`, `target_ref`, and `evidence_urls`. At least one of source key/label must be present. A label alias is matching evidence, never a new permanent driver/constructor ID. Constructor aliases and target references are season-scoped; ambiguous driver abbreviations require event context or remain unresolved. Reject conflicting aliases at the same scope instead of selecting whichever appears first.

`identities.py` is the only module interpreting these registries. It validates uniqueness and resolves verified aliases. Adapters may propose candidates, but cannot silently fuzzy-match or allocate replacement identities. Registry source IDs, rather than names/dates/rounds, take priority. Multiple events at one venue in one season remain separate.

Bootstrap keys from the source inventory and review changes before collection relies on them. Scheduled jobs emit unmapped-event/alias proposals in the coverage report; they do not commit or push registry changes. Reviewed identity metadata and retained machine-collected facts do not authorize manually entered lineups or standings.

Never delete an event because it disappears from a feed. Retain its key and prior evidence, report the discrepancy, and do not infer cancellation/completion. Historical events missing from every collected feed require independent archival evidence. Completion requires reliable classification or explicit completion evidence, independent of standings readiness.

## 5. Technical blueprint and module interfaces

```text
save_data.py: audit / collect / validate
  -> contract.py: validate requested target
  -> identities.py: load reviewed identities and resolve target
  -> source functions through http_client.py
       success -> retain raw body + response metadata
       transient failure -> bounded retry / Retry-After
       exhausted or permanent failure -> structured dataset error
  -> source module: interpret context, pages/documents, domain records
       missing mapping/layout/page -> partial or failed, never guessed
  -> contract.py: validate records, dependency closure, completeness and pair
  -> save_data.py: finalize new immutable bundle
       unavailable only -> valid report, not ready, exit 0
       partial/failed -> preserve report and prior bundles, exit 1
       complete -> ready for requested scope, exit 0

Future importer: validate saved bundle -> map database IDs -> apply backend policy
                -> transactionally publish [separate repository/milestone]
```

The table includes implemented M1 audit/HTTP responsibilities; the remaining production function names define the planned responsibility surface, not existing APIs:

| Module | Planned public functions / owned policy |
| --- | --- |
| `save_data.py` | `main`, `audit`, `collect`, `validate_bundle`, `write_bundle`; argparse, sequencing, checkpoints and filesystem lifetime |
| `audit.py` | `run_audit`; implemented M1 coverage inventory, checkpoint lifecycle, provider observations and FastF1 comparison; separate from the future submission schema |
| `contract.py` | `validate_target`, `validate_dataset`, `validate_submission`, `derive_readiness`; one source of wire validation/serialization rules |
| `identities.py` | `load_registries`, `resolve_event`, `resolve_source_ref`; durable identity and contextual alias rules |
| `http_client.py` | `fetch`; one configured requests session, deadlines, retry/rate budget, response metadata and evidence capture |
| `jolpica.py` | `collect_reference_data`, `collect_calendar`, `collect_standings`; page loops, exact source tokens, explicit round context |
| `openf1.py` | `collect_event_metadata`; meeting/session identity, race start and cancellation observations |
| `fia.py` | `discover_documents`, `collect_lineup`, `collect_standings`; published link discovery, document selection, revisions and layout-specific parsing |

Use plain functions and typed dictionaries; validation is executed, not assumed from type hints. Source modules own source parsing, `contract.py` owns normalized invariants, and the CLI owns bundle writes. Do not leak raw API dictionaries into the interchange format or duplicate classification logic in the CLI.

Jolpica standings calls must use explicit season/round endpoints. Never label a generic latest response as an earlier event. Use historical result-level numbers only as entry cross-checks, not profile `permanentNumber`. Complete GP entries come from the GP entry source and applicable revisions, including DNS and excluding practice-/sprint-only participants.

FIA discovery must validate page identity after redirects, preserve published links and encoding, distinguish post-sprint/post-race documents, parse all relevant pages and separate cumulative totals from event columns. Detect footnotes and P1-only sections. Unsupported/scanned/ambiguous layouts remain errors; OCR or manual-data fallback is not part of this baseline.

### HTTP and failure handling

- Explicit connect/read deadlines; initially 10/30 seconds, at most three total attempts for network/5xx failures, with exponential backoff and jitter. Respect numeric or HTTP-date `Retry-After`; checkpoint if the wait exceeds the remaining job budget.
- Use a provider-identifying User-Agent and a shared budget across each job's datasets and retries. Revalidate provider limits before implementation. Serialize automated collection jobs; checkpoint backfill progress and quota observations rather than burst-restarting a whole season.
- Verify HTTP status, content type and decoded shape. A successful response can still be the wrong event/homepage. Missing required fields, inconsistent page totals and duplicate IDs prevent completeness.
- Capture available evidence when one source fails; do not lose usable independent datasets. Optional images do not block core output. Final filesystem validation failure never produces a falsely finalized bundle.

## 6. CLI, export lifecycle and scheduling

M1's `audit` command and unittest command below are available now. `collect` and `validate` remain planned M5 commands, not executable promises:

```text
python save_data.py audit --from-season 2014 --to-season 2026 --output exports
python save_data.py collect --season 2024 --event <event-uuid> --stage post_race --output exports
python save_data.py collect --season 2024 --event <event-uuid> --datasets reference,calendar,lineup --output exports
python save_data.py collect --season 2024 --datasets reference,calendar --output exports
python save_data.py validate exports/<submission-uuid>
python -m unittest discover -s tests -v
```

Dataset groups expand deterministically: `reference` -> seasons/drivers/constructors/circuits; `standings` -> wdc/wcc. Default event collection includes reference, calendar, lineup and standings; it therefore requires an explicit stage. Season-only collection requires the reference/calendar selection. Selection errors exit 2 before network access.

`audit` inventories every known event/dataset/stage, records independent expected-event evidence, and distinguishes non-applicable stages in its coverage report. Its report must not infer a complete season from the API's own total alone. Carry checkpoints between bounded batches; unavailable historical paths remain explicit gaps, not fabricated datasets.

M1 uses mutable `exports/audit-<uuid>/report.json`, `checkpoint.json`, hash-checked `raw/` and an OS-backed writer lock. Add `--max-requests 100` for a bounded direct-HTTP batch and `--resume <audit-directory>` to continue the same range. Cached successful observations retain their collection timestamps; a new audit obtains fresh observations. Long Retry-After values pause the batch and are honored across resume. A 60-second child process bounds the optional FastF1 probe; its internal requests are not included in the direct-HTTP cap. These audit files are not finalized M2/M5 submission bundles.

Stage output in `exports/.work/<run-id>/`. Only after validation and complete file writes, rename atomically on the same filesystem into a new `exports/<submission-id>/` directory containing `submission.json`, `coverage.json`, and `raw/`. Refuse an existing destination; do not overwrite old complete or incomplete bundles. A report containing unavailable/partial/failed datasets may be finalized, but its readiness must remain accurate.

Finalized bundles are immutable. Re-validating/copying one preserves its ID and bytes; fresh collection creates a new ID even when facts are unchanged. Record source-body digests for integrity/re-observation evidence, not correction precedence. Checkpoints are mutable work-in-progress, never accepted exports. Offline validation recomputes readiness, verifies raw-file integrity and performs no source requests.

Exit codes: 0 = a valid report with no partial/failed requested required datasets, or successful offline validation; 1 = collection/validation/export failure, including partial datasets; 2 = invalid command/selection. Offline validation checks bundle correctness, not whether all datasets are ready: a structurally valid partial report may validate successfully while retaining false readiness. A valid unavailable collection report can exit 0 while both readiness flags are false, as approved in D4. Confirmed unavailability is not inferred from HTTP errors. For audit, an identified coverage gap is report data; failed audit retrieval still produces a failure outcome.

M1 implements offline tests on push/pull request and a manual bounded audit workflow with 30-day artifact retention. It installs only the required audit dependencies and has no Supabase/browser step. Scheduled current-event collection remains M7 work. Its target is championship/active entry-publication checks every 15 minutes, calendars every six hours and daily recent-correction checks. Historical backfills stay bounded/resumable. Dates trigger polling, not acceptance of completion or stage.

Collection concurrency must preserve running work (`cancel-in-progress: false`). Use source/target validation before external requests. Upload coverage and available bundle evidence even on unsuccessful collection; an export artifact is not a backend acknowledgment. Declare artifact retention explicitly within repository limits and document download/archive recovery; do not promise permanent evidence storage from Actions retention alone.

## 7. Source coverage audit and remaining proof

The earlier read-only audit established 275 API-listed calendar rows for 2014–2026 and available latest-round WDC/WCC for all 13 seasons. It did not inspect every event-stage snapshot. Calendar status/event IDs were absent from checked Jolpica calendar records. OpenF1 provided explicit Imola 2023 cancellation. FIA sample PDFs provided text, separate championship tables, revised entries and practice-only sections.

Four remaining source premises require implementation-time proof: every required historical GP entry set; every required post-sprint championship pair; historical cancellations/postponements not retained by the primary calendar feed; and sufficient context/revision evidence to describe source conflicts honestly. Their unknowns do not justify inventing fields or weakening completeness rules.

The audit report is generated from per-target evidence, not a second manually maintained coverage spreadsheet. Aggregate counts must identify their universe: API-listed races, independently documented events, attempted targets and verified complete datasets are different counts. Preserve source labels, raw responses, failed URLs, and unknown mappings for investigation.

## 8. Blueprint-stage engineering review and decision record

This section records the pre-M1 blueprint review. Code locations and manual reality receipts below are historical, not assertions that the legacy writer is still active. Current M1 verification is in [source-coverage.md](source-coverage.md). No saved gstack clearance for the implemented collector is claimed.

Scope accepted as-is. This change touches three documentation paths, adds no runtime classes, and preserves the approved flat future implementation arrangement; no repeat structure selector is needed. Existing code remains the legacy implementation. Root `DESIGN.md` is moved, not copied, to prevent two competing design documents.

| ID | Section / severity / confidence | Evidence and disposition |
| --- | --- | --- |
| A1 | Architecture / INFORMATIONAL / 10 | Design identity table previously used OpenF1 as the primary modern event identity. D2 instead fixes one persistent collector key and treats providers as aliases; reflected in both docs. |
| A2 | Architecture / INFORMATIONAL / 10 | Design envelope lacked exact fields and mixed future delivery with current export scope. User requested the locked model; sections 3–6 specify it and keep backend publication separate. |
| Q1 | Code quality / INFORMATIONAL / 10 | `save_data.py:48–49` sorts and converts WCC points with `int`. Planned replacement preserves exact source points and official positions; existing code is not claimed fixed. |
| T1 | Tests / INFORMATIONAL / 10 | No existing collector test files; new contract invariants require the behavior/edge/error checks below. |
| T2 | Tests / INFORMATIONAL / 9 | FIA sample entry numbers contain superscripts and P1-only sections. Source-parser fixtures must catch eligibility/number errors, not merely successful extraction. |
| T3 | Tests / INFORMATIONAL / 10 | Existing Supabase writer has no export lifecycle. CLI integration must prove atomic writes, preserved prior bundles and offline replay identity. |
| P1 | Performance / INFORMATIONAL / 10 | Audit observed real 429/Retry-After responses. Bounded retry, shared budgeting and resumable batches are required, not whole-history polling. |

No optional abstractions or standalone shared-code extractions are proposed. One fetch boundary serves the three planned adapters; one contract module serves collection and offline validation. Tests enforce boundary behavior rather than private helper call sequences.

### Reality receipts

These manual receipts do not claim that the gstack automated reality checker ran. Its Bun runtime is unavailable in the checked environment.

- `REALITY: premise-table finding` — four source premises remain unverified, listed in section 7; source evidence is summarized in design section 4.
- `REALITY: already-done pass` — current `save_data.py:1–22` still imports the legacy scraper/Supabase; no replacement collectors or tests exist.
- `REALITY: surface-check pass` — current CLI is `save_data.py:71–72`; section 6 explicitly labels new commands unavailable until implemented.
- `REALITY: binding-decisions pass` — section 1 records actual interview approvals D1–D4 and the earlier scope choices.
- `REALITY: numbers pass` — 275 is the sum of returned calendar rows; 13 is the number of checked seasons, not complete event-stage coverage; section 2 labels future file count as an estimate.
- `REALITY: deferred-asks pass` — section 10 tracks the deferred manual-input decision and backend work without adding either to this milestone.
- `REALITY: pr-count pass` — one implementation workstream with seven sequenced tasks; no commits, pushes, PRs or multi-PR wave are authorized by this document.
- `REALITY: prior-art pass` — requests is installed; stdlib validation/testing is reused; pypdf remains subject to fixture proof, section 2.
- `REALITY: contract-assumptions finding` — backend source-event mapping/accepted-publication contract remains separate; design backend findings and section 3 define the boundary.
- `REALITY: dependency-fallback pass` — source failures retain structured evidence and independent dataset results, sections 3.3 and 5.
- `REALITY: obligation-tiers pass` — collector correctness is required; manual inputs and backend ingestion are not silently included, sections 1 and 10.

### Approval readiness

PASS for the documentation and collector baseline: the current request authorizes the locked model/blueprint and docs move; D1–D4 and earlier answers retain their exact scope. No manual factual fallback or backend implementation has been approved. Source feasibility and parser behavior remain verification work, not assumed approvals or completed features.

## 9. Test plan

Existing coverage: none for the replacement collector. All branches below are planned verification, not tested behavior. Use standard-library unittest; production requests can be exercised through a local HTTP fixture server without a new mocking framework.

```text
CLI input -> target validation
  invalid bounds/group/stage -> exit 2, no network                  [GAP]
  valid target -> registry
    unresolved/ambiguous identity -> structured incomplete output  [GAP]
    resolved -> HTTP/source parsing
      timeout/429/5xx -> retry or checkpoint -> clear failure       [GAP]
      wrong page/shape/target -> failed, never empty success        [GAP]
      API pages -> totals, duplicates, context and exact points    [GAP]
      FIA pages -> sections, revisions, footnotes and full tables   [GAP]
    datasets -> reference closure + pair validation
      unpublished -> unavailable, readiness false, exit 0          [GAP]
      partial/failed/mismatched stage -> readiness false, exit 1    [GAP]
      complete -> scope readiness, exact export                    [GAP]
    final write -> new atomic bundle, prior data preserved         [GAP]
saved bundle -> offline validate -> same ID/bytes, no HTTP          [GAP]
```

### Critical paths and edge cases

| Test destination | Required behavior / regression caught |
| --- | --- |
| `test_contract.py` | Exact signed high-precision points, finite/range checks, booleans rejected as integers, nullable times and sprint rules, required refs and cross-season links. Catches float/int coercion, invented defaults and invalid backend-facing values. |
| `test_contract.py` | Preserve tied official ranks, `-` unranked rows, explicit exclusions and unmapped labels; inactive WDC drivers remain present and WCC stays independent. Catches point-based ranking, lineup filtering and guessed classifications. |
| `test_sources.py` | Multi-page totals, duplicate IDs, changing context/counts, empty/404/homepage responses, 429 numeric/date delays and exhausted retries. Catches silent truncation and false unavailability; use a deterministic fake clock for backoff. |
| `test_sources.py` | Miami championship continuation pages and cumulative total columns; Abu Dhabi FP1 section/superscripts; Australia Sargeant entry; Sao Paulo revision/DNS cases. Catches name/number/eligibility errors that an API-results-only or naive PDF parser would miss. |
| `test_contract.py` / `test_cli.py` | Same event through renumbering/rescheduling, two events at one venue, retained cancellations and unresolved new aliases. Catches key churn and source-disappearance deletion. |
| `test_cli.py` | Local HTTP server -> collect -> real JSON/raw bundle -> offline validate; unavailable versus failed exits; incomplete WDC/WCC cannot produce a ready pair. Catches real command/serialization/boundary failures hidden by isolated parser tests. |
| `test_cli.py` | Existing destination, interrupted/failed write, escaping raw paths, altered raw content, reused bundle versus new observation. Catches data overwrite, unsafe reads, broken integrity and changing replay identity. |

Value cards for the test-plan handoff:

- Value: protects=exact backend-facing records; fails_when=coercion or scope validation changes; why_new=no collector tests exist; seam=none; no_claim=live provider completeness.
- Value: protects=source context and complete paging; fails_when=HTTP errors or missing pages become success; why_new=no HTTP/source contract tests; seam=local HTTP fixture server; no_claim=provider uptime.
- Value: protects=complete GP eligibility and official tables; fails_when=FP1/footnotes/totals are misread; why_new=no document parser tests; seam=none; no_claim=unseen historical layouts.
- Value: protects=stable identity and calendar retention; fails_when=round/name changes create/delete events; why_new=no registry tests; seam=none; no_claim=unknown archival events discovered.
- Value: protects=scope readiness and process exits; fails_when=unavailable becomes ready or errors exit successfully; why_new=new CLI contract; seam=local HTTP fixture server; no_claim=backend acceptance.
- Value: protects=immutable replayable bundle; fails_when=write failure overwrites exports or validation recollects; why_new=no export path exists; seam=none; no_claim=permanent Actions retention.

Do not add database or browser tests to prove this collector-only milestone. Backend transaction tests remain required for future publication, and live pilot checks remain required for source proof. No existing tests are made obsolete because none are present. Keep real captures with source provenance; clearly label synthetic precision/failure fixtures.

## 10. Implementation Tasks

The estimates below are rough active-work estimates, not elapsed-time promises. Archive discovery and unfamiliar document layouts have uncertain effort; the corpus audit may expose further source work without changing the data contract.

- [ ] **T1 (P1, human: 1–2 days / agent-assisted: 3–6 hours)** — coverage — Implement resumable event/dataset/stage inventory and preserve evidence for missing historical paths.
  - Progress: audit code and local/live pilot verification are complete. Full 2014–2026 corpus batches and archive investigations remain open; T1 is not marked fully complete.
  - Surfaced by: A1/T2/P1 and the four unverified source premises.
  - Files: `save_data.py`, source modules, `data/events.json`, `docs/design.md`.
  - Verify: season counts reconcile, event universe distinguishes independent cancellations, failed URLs remain visible, and a resumed batch does not restart completed work.
- [ ] **T2 (P1, human: 1 day / agent-assisted: 2–4 hours)** — contract and identity — Implement section 3, approved classifications, dependency closure and reviewed registries.
  - Surfaced by: A1/A2/Q1/T1.
  - Files: `contract.py`, `identities.py`, `data/events.json`, `data/source-aliases.json`, `tests/test_contract.py`.
  - Verify: `python -m unittest discover -s tests -v`; exact-decimal, bounds, alias, scope and stage cases pass.
- [ ] **T3 (P1, human: 1–2 days / agent-assisted: 3–6 hours)** — APIs — Implement HTTP reliability and Jolpica/OpenF1 adapters with independent dataset results.
  - Surfaced by: A2/Q1/P1 and source-context/paging risks.
  - Files: `http_client.py`, `jolpica.py`, `openf1.py`, `tests/test_sources.py`, relevant fixtures.
  - Verify: deterministic HTTP/paging/retry tests and targeted live pilot captures; no float conversion, inferred completion or silent pagination loss.
- [ ] **T4 (P1, effort uncertain until layouts are proven)** — FIA — Implement discovered-link retrieval, entry/revision handling and complete championship table extraction.
  - Surfaced by: T2 and the observed GP entry/result discrepancy.
  - Files: `fia.py`, `identities.py`, source aliases, `requirements.txt`, `tests/test_sources.py`, document fixtures.
  - Verify: reviewed pilot GP lineups and separate complete WDC/WCC tables match documents; FP1/superscripts/DNS/revisions and multi-page totals pass.
- [ ] **T5 (P1, human: 1 day / agent-assisted: 2–4 hours)** — exports — Replace the Supabase writer with audit/collect/validate orchestration and atomic versioned bundles.
  - Surfaced by: A2/T3 and D4's approved process outcomes.
  - Files: `save_data.py`, `contract.py`, `tests/test_cli.py`, `.gitignore`.
  - Verify: local-server CLI flow, offline validation, failure exits, raw integrity, prior-bundle preservation and unchanged replay identity.
- [ ] **T6 (P1, human: 0.5–1 day / agent-assisted: 1–3 hours)** — handoff — Produce verified reference/calendar, complete lineup and matching standings examples, plus labelled failure/correction/repeated-submission examples.
  - Surfaced by: A2/T1/T3 and the six handoff deliverables.
  - Files: source-provenanced fixtures, `README.md`, both docs; generated export artifacts.
  - Verify: every example validates; complete examples contain all source rows; coverage report names unsupported history and does not claim backend acceptance.
- [ ] **T7 (P2, human: 0.5–1 day / agent-assisted: 1–3 hours)** — migration and automation — Retire unused legacy modules/dependencies and switch workflow to tests plus scheduled/manual exports.
  - Surfaced by: Q1/P1, obsolete callers and approved no-consumer retirement.
  - Files: retire `app.py`/`F1Scaper.py`; update workflow, requirements, README and ignore rules.
  - Verify: clean dependency install, all unit/CLI tests, one manual workflow artifact, no Supabase secrets/browser setup/duplicate collection, and documented retention/recovery.

### Dependency and execution order

| Workstream | Depends on | Execution |
| --- | --- | --- |
| Contract, registries and validation | Source inventory evidence | T2 establishes the shared contract before adapters |
| API adapters and HTTP | T2 | T3; source-audit coverage can grow incrementally |
| FIA document adapter | T2 and document proof | T4; parallelizable with T3 only after shared interfaces are fixed |
| CLI/export integration | T2–T4 | T5; sequence edits to shared CLI/contract modules |
| Complete examples and retirement | Verified T3–T5 | T6 then T7 |

T1 begins with the existing audit receipts and becomes reproducible as the collector is built; it is not a claim that exhaustive auditing can finish before any retrieval/parser code exists. One implementation workstream is sufficient. If parallel worktrees are used later, isolate API versus FIA modules/tests after T2; merge them before shared CLI integration. This document does not spawn or authorize a multi-PR wave.

### NOT in scope and genuine deferrals

- Backend ingestion, source-to-database mapping, accepted revision/provisional policy, transaction publication and backend receipts: separate repository milestone.
- Manual factual inputs: deferred by the user's explicit coverage-audit answer; no fallback is silently implemented.
- Browser automation, OCR, paid feeds and another scheduler: investigate only if a concrete source/freshness gap requires one.
- Optional image enrichment and logos: nullable and nonblocking; no invented URLs.
- A new read API, telemetry subsystem, generic provider framework or permanent cloud evidence store: unnecessary for the selected export milestone.

No unsolicited `TODOS.md` is created. Remaining collector source work stays in the coverage report and these tasks.

## 11. Completion and verification record

Blueprint delivery moved the design to `docs/design.md` and established this plan. The subsequent M1 implementation replaces the `save_data.py` Supabase writer with the audit CLI, adds source/evidence auditing and tests, and updates the active workflow caller. `collect`, final submission validation, backend ingestion and scheduled production publication remain future milestones. [source-coverage.md](source-coverage.md) records the actual executed checks and remaining limits.

Engineering review evaluated architecture, code quality, tests and performance against existing callers and approved decisions. Seven informational findings above are mapped to future tasks; they are not fixes or passing tests. No source coverage blocker is silently resolved by documentation.

The gstack preamble ran. Bun-dependent brain/reality/task helpers could not run in this environment. The required review-log write was attempted and also failed because Bun is unavailable; no persisted gstack review clearance exists. Aside/Codex were not available in the checked shell, and the bounded Plan-agent fallback tools are not offered; independent outside-model coverage is unavailable. Missing helper/outside coverage is not a clean-review result. Both main documents and README links were read back, relative paths/field consistency were checked, and Git whitespace checks passed. This documentation verification does not claim a missing automated helper gate passed.

## GSTACK REVIEW REPORT

| Review | Trigger | Why | Runs | Status | Findings |
| --- | --- | --- | --- | --- | --- |
| CEO Review | Not requested | Product scope already selected | 0 | Not run | Existing user scope retained |
| Outside Review | plan-eng-review outside voice | Independent second opinion | 0 completed | Unavailable | No external-model or bounded fallback completion |
| Eng Review | /plan-eng-review | Data model, architecture, tests, performance | 1 native, unlogged | Issues mapped; helper checks incomplete | 7 informational findings, 4 unverified source premises |
| Design Review | Not applicable | No UI work | 0 | Not run | None |
| DX Review | Not requested | No new runtime delivered | 0 | Not run | CLI contract documented for later implementation |

**OUTSIDE COVERAGE:** unavailable; the audit exploration agents are not independent outside-model review evidence.

**VERDICT:** documentation baseline locked; implementation and source proof remain future work. No automated gstack clearance is claimed; eng review required for the implemented collector.

**UNRESOLVED DECISIONS:**
- Whether source-backed manual factual inputs are permitted for specific historical gaps, after the detailed coverage audit. The current plan preserves the explicit deferral and implements no manual fallback.
