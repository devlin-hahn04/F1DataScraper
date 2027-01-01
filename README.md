# Trackside source coverage audit

M1 provides a resumable audit of the Formula 1 sources needed by Trackside. It inventories source coverage and saves evidence. It does not produce the final database submission format or write to PostgreSQL/Supabase.

## Run an audit

Python 3.10+ and `requests` are sufficient. To install only the audit's HTTP dependency using this repository's existing version constraints:

```sh
python -m pip install -c requirements.txt requests
python save_data.py audit --from-season 2024 --to-season 2024 --output exports
```

To include the installed FastF1 package in the comparison, use a compatible interpreter with the repository's existing FastF1 dependency. Python 3.12 was verified with FastF1 3.3.9:

```sh
python -m pip install -c requirements.txt requests fastf1
```

On Windows, use `py -3.12` in place of `python` to select that interpreter. A missing FastF1 package is reported as unavailable; it does not prevent the other source checks.

For the full historical target:

```sh
python save_data.py audit --from-season 2014 --to-season 2026 --max-requests 100 --output exports
```

This is a bounded batch, not a promise to finish every season in one invocation. The command prints its report path and a resume command when the request budget or a long provider cooldown pauses work.

```sh
python save_data.py audit --from-season 2014 --to-season 2026 --resume exports/audit-<uuid> --max-requests 100
```

Keep the same season range on resume. Wait for the printed provider cooldown before retrying. Successful cached responses retain their collection timestamps and are not fetched again. Start a new audit directory for fresh observations. Do not edit its checkpoint or raw evidence.

## What it checks

- **Jolpica:** calendar and driver/constructor/circuit reference pages, followed by separate round-specific WDC and WCC pages. Pagination counts source rows, including rows nested inside a standings snapshot.
- **OpenF1:** meeting and Race-session inventories from 2023 onward. Cancelled events remain separate observations rather than disappearing into the Jolpica calendar.
- **FIA:** published season/event selectors, active-event context, entry-list revisions, and post-sprint/post-race championship document links. A discovered link is `available_unverified`, not a parsed complete lineup or standings table.
- **FastF1:** installed version, explicit schedule backend, round/sprint coverage and race-start comparisons. It is a library/backend observation, not proof of independent official publication. Comparison is isolated in a child process with a 60-second timeout.

`--max-requests` defaults to 100 direct HTTP attempts, including retries. FastF1 owns its internal transport/cache, so its calls are not counted by that cap. Requests use provider pacing and bounded retries; `Retry-After` is also respected across resumes.

## Output and status

```text
exports/audit-<uuid>/
  report.json          # provider inventory, per-dataset checks, gaps and comparison
  checkpoint.json      # target configuration and resumable response index
  raw/                 # hash-checked HTTP bodies and FastF1 library observations
  audit.lock           # OS lock; released automatically when the process exits
  fastf1-cache/        # created only when an installed FastF1 backend is probed
```

These generated files are Git-ignored. Preserve/download the whole directory to resume elsewhere. A directory is single-writer; the command refuses concurrent updates to the same audit.

- `verified` means the stated source rows/context/pagination were checked. It does not mean a backend accepted an official final revision.
- `needs_review` and `available_unverified` identify coverage or interpretation still to establish.
- `unavailable` requires explicit provider/package coverage evidence. An HTTP error does not become an empty successful dataset.
- `failed` identifies actual retrieval/validation problems. `not_checked` identifies work left by a paused batch; `not_applicable` records stages outside the observed event format.
- `state: completed` means this audit finished its attempted scope, not that the historical universe or every dataset is complete. Inspect `fully_verified` and the checks.

Exit codes are 0 for a completed report with no failed checks, 1 for a paused/failed audit or failed source checks, and 2 for invalid command arguments. A completed report can exit 0 while containing review gaps. The M2 database submission schema and M5 `collect`/`validate` commands are not implemented yet.

## Verification and automation

```sh
python -m unittest discover -s tests -v
```

Tests use a local HTTP fixture server and deterministic transport fixtures. CI runs offline tests on Python 3.10 and 3.12. The manual GitHub Actions workflow accepts a season range and request cap, installs FastF1 for comparison, and uploads audit files even after a paused/failed command. Artifact retention is 30 days. Download evidence needed beyond that period. Workflow execution on GitHub has not yet been verified.

## Documentation

- [Design and database requirements](docs/design.md)
- [Data model, folder structure and implementation plan](docs/implementation-plan.md)
- [M1 verification and source-coverage findings](docs/source-coverage.md)

The old Flask app and Selenium module remain legacy files pending later retirement. The entry point and workflow no longer call their Supabase-writing path.
