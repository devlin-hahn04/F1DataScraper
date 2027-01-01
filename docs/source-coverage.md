# M1 source coverage and verification

## Status

The audit tool is implemented and verified against local fixtures plus live 2024 sources. A bounded 2023 run verifies cancellation retention. The exhaustive 2014–2026 event/dataset/stage audit is still batch work to run with the tool. M1 is not a claim that every historical entry list or sprint snapshot has been located.

The audit is independent of the locked version-1 database export model in [implementation-plan.md](implementation-plan.md). Its `audit_schema_version` identifies source observations, not accepted domain records or publication state.

## Implemented surface

| File | Responsibility |
| --- | --- |
| `save_data.py` | Validated `audit` CLI; no Supabase credentials/imports required |
| `audit.py` | Per-provider inventory, Jolpica paging/row checks, FIA link discovery, OpenF1 cancellation observations, FastF1 comparison, resumable orchestration |
| `http_client.py` | Request limits/pacing/retries, server cooldowns, raw-body integrity and checkpoint callbacks |
| `tests/test_audit.py` | Local HTTP-server CLI/inventory/resume/source-context tests |
| `tests/test_http_client.py` | Deterministic retry, cooldown, quota, cache and filesystem-boundary tests |

Successful HTTP responses are atomically saved and indexed immediately. Resume verifies hashes and source configuration, rebuilds report checks without duplication, and reuses original response timestamps. The OS lock enforces one writer and releases after process termination. A new audit is needed for fresh successful-source observations; resume is not a freshness update.

FIA discovery follows source-published selector URLs and confirms the active event. It retains all matching entry-list revision links. It deliberately does not parse PDFs or claim that link presence proves complete GP eligibility or championship rows. M4 owns document extraction and layout proof.

FastF1 uses an explicit backend: `fastf1` for 2018 onward, the package's historical `ergast` path for earlier seasons. Backend failures and missing packages are reported rather than treated as an independent corroborating source. The pinned version's historical path is not yet live-verified by this implementation.

## Live 2024 audit

Local evidence directory:

```text
exports/audit-3b8793f4-ea76-4fa9-9f99-b5b0660c76c6/
```

The report's immutable audit ID is `9b695d59-234c-4814-b16a-544728b4a90a`. These generated files are not committed. Collection timestamps are host-clock observations, not source publication timestamps.

The audit initially paused on HTTP 429 with a 37-second Retry-After. It resumed from successful cached requests and completed. A subsequent completed-audit resume with a one-request cap reported `direct_requests_this_run: 0`, preserving the original audit ID, source timestamps and evidence.

| Observation | Measured result | Meaning |
| --- | --- | --- |
| Jolpica calendar | 24 listed events | Not a full cancellation/postponement history |
| Round-specific standings | 24 WDC and 24 WCC response sets checked | Source IDs, required fields, finite exact points, context and pagination checked; no backend acceptance/revision guarantee |
| FastF1 | Version 3.3.9, explicit `fastf1` backend, Python 3.12.4 | Installed package was actually exercised, not inferred from documentation |
| Schedule comparison | 24 rounds and 6 sprint formats; no missing rounds or sprint-format disagreement | Scheduling utility demonstrated for this season; historical coverage remains separate |
| FIA discovery | 82 applicable dataset/stage observations with matching document links | Not 82 unique PDFs; a combined document can evidence two discovered table targets |
| Summary | 54 verified, 4 needs-review, 82 available-unverified, 36 not-applicable, 0 failed, 0 not-checked | 176 source checks; these are not counts of fully verified events |
| Overall coverage | `fully_verified: false` | Expected while calendar semantics and document contents remain unresolved |

### Concrete conflicts and gaps

1. **Calendar status/identity.** The Jolpica calendar does not expose durable event keys or the required event-status model. M2's registry and additional status evidence remain necessary.
2. **Mexico City 2024 post-race documents.** The inspected FIA event index yielded an entry list but no matching championship link for WDC/WCC. This is a discovery gap, not evidence that no official standings were published. Jolpica's round-specific standings were collected independently.
3. **Race-start disagreement.** Both values are preserved; neither is silently promoted to the database calendar:

| Round | Jolpica observation | FastF1 observation |
| --- | --- | --- |
| 21, Sao Paulo | `2024-11-03T17:00:00Z` | `2024-11-03T15:30:00+00:00` |
| 22, Las Vegas | `2024-11-23T06:00:00Z` | `2024-11-24T06:00:00+00:00` |

These disagreements show why a newer collection timestamp alone cannot resolve source correctness. The report compares source observations; it does not establish which time represents an original schedule, revised schedule or actual start.

## Bounded 2023 cancellation check

Command:

```text
py -3.12 -B save_data.py audit --from-season 2023 --to-season 2023 --max-requests 8 --output exports
```

Evidence directory: `exports/audit-4471d19b-c02d-452a-8d37-146fafa463b2/`.

The audit preserved OpenF1 meeting `1209`, Emilia Romagna Grand Prix, with `is_cancelled: true`, plus its cancelled Race session. This record remains separate from Jolpica's held-event list. The run paused after eight direct requests and left unattempted checks explicit. It does not claim a completed 2023 source audit.

## Deterministic verification

Both commands passed 27 tests:

```text
py -3.12 -B -m unittest discover -s tests -v
python -B -m unittest discover -s tests -v
```

The second interpreter was Python 3.13.7. Tests cover nested standings pagination, stalled pages/duplicates, exact fractional and negative point strings, precision-safe coordinate bounds, invalid/unknown classifications, wrong event/season context, FIA wrong-event responses and unverified document links, OpenF1 cancellation retention, missing FastF1, CLI artifacts, request caps, zero-request cached resume, one-writer locking, raw integrity, server cooldowns across resume, and bounded retries. Fixtures are synthetic and do not assert historical championship facts.

The installed FastF1 comparison was also exercised through its 60-second child-process boundary. Python 3.10 is included in CI but was not locally available. The GitHub workflow has not been dispatched; no remote CI success is claimed.

## Remaining M1 corpus work and later milestones

- The full 2014–2026 target has been started in `exports/audit-983e7994-38b7-4a79-b3c0-ec1c47e18bd9/`. Its first batch paused on a real HTTP 429 requiring a 52-second wait. Resume that checkpoint within provider quotas; earlier manual probes of all season endpoints do not replace the tool's event-stage inventory.
- Investigate missing FIA archives/aliases and independently documented cancelled/postponed events. The audit cannot discover every historical event solely from one provider's returned total.
- Decide whether manually reviewed factual inputs are needed only after those specific source gaps are established. No manual standings/lineup fallback was added.
- Keep FastF1 under evaluation. It supplied useful scheduling observations in 2024 but neither GP-entry completeness nor official cumulative championship publications were established through it.
- M2 implements durable identities and the final export contract; M3/M4 supply production normalized collectors; M5 adds `collect`/offline `validate`; M6/M7 complete handoff and scheduled production operation.

Known ceiling: the direct HTTP request counter cannot count FastF1's internal HTTP/cache operations. Its schedule probe is separately bounded to 60 seconds and its result is cached. Instrument the package transport if a strict combined provider quota becomes necessary. Actions artifacts expire after the configured 30-day retention; archive needed evidence separately.
