"""Source observations for M1, not accepted standings or database submissions."""
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
import importlib
import importlib.metadata
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
import unicodedata
from urllib.parse import unquote, urljoin, urlsplit
import uuid

from http_client import EvidenceHTTP, RequestBudget, read_raw, save_json, save_raw, utc_now

JOLPICA = "https://api.jolpi.ca/ergast/f1"
OPENF1 = "https://api.openf1.org/v1"
FIA = "https://www.fia.com/documents/championships/fia-formula-one-world-championship-14"

TABLES = {
    "calendar": ("RaceTable", "Races", "races"),
    "drivers": ("DriverTable", "Drivers", "drivers"),
    "constructors": ("ConstructorTable", "Constructors", "constructors"),
    "circuits": ("CircuitTable", "Circuits", "circuits"),
    "wdc": ("StandingsTable", "DriverStandings", "driverStandings"),
    "wcc": ("StandingsTable", "ConstructorStandings", "constructorStandings"),
}
STATUSES = ("verified", "needs_review", "available_unverified", "unavailable", "failed", "not_checked", "not_applicable")


def _name(value):
    return " ".join(unicodedata.normalize("NFC", value).casefold().split())


class DocumentIndex(HTMLParser):
    """Read published selectors and PDF links, not navigation's Entry List labels."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.options = []
        self.links = []
        self.active_events = []
        self.option = None
        self.anchor = None
        self.active_depth = 0
        self.active_text = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "option":
            self.option = [attrs.get("value", ""), []]
        elif tag == "a":
            self.anchor = [attrs.get("href", ""), []]
        if tag == "div":
            if self.active_depth:
                self.active_depth += 1
            elif {"event-title", "active"} <= set(attrs.get("class", "").split()):
                self.active_depth = 1
                self.active_text = []

    def handle_data(self, data):
        if self.option is not None:
            self.option[1].append(data)
        if self.anchor is not None:
            self.anchor[1].append(data)
        if self.active_depth:
            self.active_text.append(data)

    def handle_endtag(self, tag):
        if tag == "option" and self.option is not None:
            self.options.append((self.option[0], " ".join("".join(self.option[1]).split())))
            self.option = None
        elif tag == "a" and self.anchor is not None:
            self.links.append((self.anchor[0], " ".join("".join(self.anchor[1]).split())))
            self.anchor = None
        if tag == "div" and self.active_depth:
            self.active_depth -= 1
            if not self.active_depth:
                self.active_events.append(" ".join("".join(self.active_text).split()))


def _check(report, year, provider, locator, dataset, stage, status, detail, evidence=(), **observations):
    report["checks"].append({
        "season": year, "provider": provider, "event_locator": locator,
        "dataset": dataset, "stage": stage, "status": status, "detail": detail,
        "evidence": list(evidence), "observations": observations,
    })


def _json(body):
    return json.loads(body, parse_float=Decimal)


def _integer(value, minimum=0):
    if isinstance(value, bool) or not re.fullmatch(r"[0-9]+", str(value)):
        raise ValueError("invalid integer source field")
    result = int(value)
    if result < minimum:
        raise ValueError("integer source field out of bounds")
    return result


def _pages(http, cache, base, year, dataset, round_number=None):
    table_name, row_name, endpoint = TABLES[dataset]
    path = f"{year}/{endpoint}" if round_number is None else f"{year}/{round_number}/{endpoint}"
    rows, evidence, errors, seen = [], [], [], set()
    offset, total = 0, None
    while True:
        url = f"{base}/{path}.json?limit=100&offset={offset}"
        ev, body = http.fetch(url, url, cache)
        evidence.append(ev)
        if not ev["ok"]:
            errors.append(ev["error"])
            break
        try:
            data = _json(body)["MRData"]
            table = data[table_name]
            if str(table.get("season")) != str(year):
                raise ValueError("wrong season context")
            if round_number is not None and str(table.get("round")) != str(round_number):
                raise ValueError("wrong round context")
            page_total = _integer(data["total"])
            limit = _integer(data["limit"], 1)
            if _integer(data["offset"]) != offset or (total is not None and total != page_total):
                raise ValueError("inconsistent pagination metadata")
            total = page_total
            if dataset in {"wdc", "wcc"}:
                snapshots = table["StandingsLists"]
                if not isinstance(snapshots, list) or len(snapshots) > 1:
                    raise ValueError("unexpected standings snapshot count")
                for snapshot in snapshots:
                    if str(snapshot.get("season")) != str(year) or str(snapshot.get("round")) != str(round_number):
                        raise ValueError("wrong standings event context")
                page_rows = snapshots[0][row_name] if snapshots else []
            else:
                page_rows = table[row_name]
            if not isinstance(page_rows, list) or any(not isinstance(row, dict) for row in page_rows):
                raise ValueError("expected source rows")
            if len(page_rows) > limit or offset + len(page_rows) > total:
                raise ValueError("pagination bounds exceeded")
            for row in page_rows:
                if dataset == "calendar":
                    identity = str(row.get("round"))
                elif dataset == "wdc":
                    identity = row.get("Driver", {}).get("driverId")
                elif dataset == "wcc":
                    identity = row.get("Constructor", {}).get("constructorId")
                else:
                    identity = row.get({"drivers": "driverId", "constructors": "constructorId", "circuits": "circuitId"}[dataset])
                if identity is None or identity in seen:
                    raise ValueError("missing or duplicate source identifier")
                seen.add(identity)
            ev["page"] = {"offset": offset, "limit": limit, "row_count": len(page_rows), "total": total}
            rows.extend(page_rows)
            offset += len(page_rows)
            if offset == total:
                break
            if not page_rows:
                raise ValueError("pagination ended before the reported total")
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            errors.append(f"invalid {dataset} response: {exc}")
            break
    if total is not None and len(rows) != total:
        errors.append(f"incomplete pagination: received {len(rows)} of {total}")
    return rows, errors, evidence, total


def _row_errors(dataset, rows):
    errors = []
    for index, row in enumerate(rows):
        try:
            if dataset == "calendar":
                _integer(row["round"], 1)
                if not row.get("raceName") or not row.get("Circuit", {}).get("circuitId") or not row.get("date"):
                    raise ValueError("missing event name, circuit identity or date")
            elif dataset == "drivers":
                if not all(row.get(field) for field in ("driverId", "givenName", "familyName")):
                    raise ValueError("missing driver reference fields")
            elif dataset == "constructors":
                if not row.get("constructorId") or not row.get("name"):
                    raise ValueError("missing constructor reference fields")
            elif dataset == "circuits":
                if not row.get("circuitId") or not row.get("circuitName") or not row.get("Location", {}).get("country"):
                    raise ValueError("missing circuit reference fields")
                for field, bound in (("lat", 90), ("long", 180)):
                    value = row["Location"].get(field)
                    if value is not None:
                        number = Decimal(str(value))
                        if not number.is_finite() or number < -bound or number > bound:
                            raise ValueError("invalid circuit coordinates")
            else:
                entity = row.get("Driver" if dataset == "wdc" else "Constructor", {})
                fields = ("driverId", "givenName", "familyName") if dataset == "wdc" else ("constructorId", "name")
                if not all(entity.get(field) for field in fields):
                    raise ValueError("missing standings identity/name")
                if "points" not in row or not Decimal(str(row["points"])).is_finite():
                    raise ValueError("missing or non-finite championship points")
                label = row.get("positionText")
                if label == "-":
                    if row.get("position") is not None:
                        raise ValueError("ineligible label conflicts with numeric position")
                elif isinstance(label, str) and label.isascii() and label.isdigit():
                    if _integer(label, 1) != _integer(row.get("position"), 1):
                        raise ValueError("official rank/label mismatch")
                else:
                    raise ValueError(f"classification label requires mapping: {label!r}")
        except (ValueError, KeyError, TypeError, AttributeError, InvalidOperation) as exc:
            errors.append(f"row {index}: {exc}")
    return errors


def _api_check(report, http, cache, base, year, dataset, round_number=None):
    rows, errors, evidence, total = _pages(http, cache, base, year, dataset, round_number)
    errors.extend(_row_errors(dataset, rows))
    if dataset == "calendar" and any(str(row.get("season")) != str(year) for row in rows):
        errors.append("wrong season in calendar rows")
    status = "failed" if errors else "verified" if rows else "needs_review"
    gaps = []
    if dataset == "calendar":
        gaps = ["No durable event identity/status in this calendar API", "API total does not include independently documented cancellations"]
        if not errors:
            status = "needs_review"
    _check(report, year, "jolpica", None if round_number is None else f"{year}/{round_number}", dataset,
           "post_race" if dataset in {"wdc", "wcc"} else None, status,
           "; ".join(errors or gaps or (["No rows; publication completeness requires review"] if not rows else ["Source rows, context and pagination verified; official revision precedence is not established"])),
           evidence, rows_received=len(rows), source_total=total, gaps=gaps)
    return rows


def _index(http, cache, url):
    ev, body = http.fetch(url, url, cache)
    if not ev["ok"]:
        return None, ev, ev["error"]
    if urlsplit(ev["final_url"]).path.rstrip("/") != urlsplit(url).path.rstrip("/"):
        return None, ev, "wrong-page redirect"
    try:
        parser = DocumentIndex()
        parser.feed(body.decode("utf-8"))
        return parser, ev, None
    except (UnicodeError, ValueError) as exc:
        return None, ev, f"invalid document index: {exc}"


def _fia_season(http, cache, base, year):
    parser, ev, error = _index(http, cache, base)
    if error:
        return None, [ev], error, "failed"
    if not any("/season/" in value for value, _ in parser.options):
        return None, [ev], "Document index has no published season selectors; wrong or unsupported page", "failed"
    candidates = [urljoin(base, value) for value, label in parser.options
                  if "/season/" in value and re.fullmatch(rf"season\s*{year}", _name(label))]
    if len(set(candidates)) != 1:
        return None, [ev], "No unique published season selector; archival coverage needs investigation", "needs_review"
    url = candidates[0]
    parser, season_ev, error = _index(http, cache, url)
    evidence = [ev, season_ev]
    if error:
        return None, evidence, error, "failed"
    options = [(urljoin(url, value), label) for value, label in parser.options if "/event/" in value]
    if not options:
        return None, evidence, "Season page has no published event selectors; not proof of unavailable data", "needs_review"
    return options, evidence, None, None


def _fia_event(report, http, cache, year, race, options, season_evidence, season_error, season_status):
    locator = f"{year}/{race['round']}"
    documents, error, status = [], season_error, season_status
    evidence = list(season_evidence)
    if options:
        candidates = [(url, label) for url, label in options
                      if _name(race["raceName"]) in {_name(label), _name(unquote(urlsplit(url).path.rsplit("/", 1)[-1]))}]
        if len(candidates) != 1:
            error, status = "No unique exact published event selector; requires source alias review", "needs_review"
        else:
            url, label = candidates[0]
            parser, ev, error = _index(http, cache, url)
            evidence.append(ev)
            if error:
                status = "failed"
            elif not any(_name(active) in {_name(label), _name(race["raceName"])} for active in parser.active_events):
                error, status = "Active event heading does not confirm requested event", "failed"
            else:
                for href, title in parser.links:
                    document_url = urljoin(url, href)
                    if not unquote(urlsplit(document_url).path).lower().endswith(".pdf"):
                        continue
                    heading = re.split(r"published on", title, flags=re.I)[0].strip()
                    lower = _name(heading)
                    if "entry list" in lower:
                        datasets, stage = ["lineup"], None
                    elif "championship" in lower:
                        datasets = ["wcc"] if "constructor" in lower else ["wdc"] if "driver" in lower else ["wdc", "wcc"]
                        stage = "post_sprint" if "sprint" in lower else "post_race"
                    else:
                        continue
                    documents.append({"url": document_url, "title": heading, "raw_publication_label": title,
                                      "datasets": datasets, "stage": stage})
    for dataset, stage in (("lineup", None), ("wdc", "post_race"), ("wcc", "post_race"), ("wdc", "post_sprint"), ("wcc", "post_sprint")):
        matching = [doc for doc in documents if dataset in doc["datasets"] and doc["stage"] == stage]
        if stage == "post_sprint" and "Sprint" not in race:
            outcome, reason = "not_applicable", "Jolpica calendar has no Sprint field; FastF1 comparison reports conflicting formats separately"
        elif error:
            outcome, reason = status, error
        elif matching:
            # shortcut: published links establish discovery, not complete rows; M4 must parse and validate the PDFs.
            outcome, reason = "available_unverified", "Published document links found; PDF contents, GP eligibility and table completeness remain unverified"
        else:
            outcome, reason = "needs_review", "No matching published document link; not proof that the dataset was never published"
        _check(report, year, "fia", locator, dataset, stage, outcome, reason, evidence, documents=matching)


def _openf1(report, http, cache, base, year):
    if year < 2023:
        _check(report, year, "openf1", None, "calendar", None, "unavailable", "Documented provider coverage starts in 2023")
        return
    values = {}
    for kind, query in (("meetings", f"year={year}"), ("sessions", f"year={year}&session_name=Race")):
        url = f"{base}/{kind}?{query}"
        ev, body = http.fetch(url, url, cache)
        errors = []
        rows = []
        if ev["ok"]:
            try:
                rows = _json(body)
                if not isinstance(rows, list):
                    raise ValueError("expected a list")
                key = "meeting_key" if kind == "meetings" else "session_key"
                seen = set()
                for row in rows:
                    identity = _integer(row[key], 1)
                    if identity in seen or _integer(row["year"]) != year:
                        raise ValueError("duplicate identity or wrong year")
                    seen.add(identity)
                    _integer(row["meeting_key"], 1)
                    if kind == "sessions" and row.get("session_name") != "Race":
                        raise ValueError("wrong session context")
                    if "is_cancelled" in row and not isinstance(row["is_cancelled"], bool):
                        raise ValueError("invalid cancellation flag")
            except (ValueError, KeyError, TypeError) as exc:
                rows, errors = [], [f"invalid OpenF1 response: {exc}"]
        else:
            errors = [ev["error"]]
        values[kind] = rows
        _check(report, year, "openf1", None, kind, None, "failed" if errors else "verified" if rows else "needs_review",
               "; ".join(errors or ["Source-listed observations only, not full historical calendar proof"]), [ev], rows_received=len(rows))
    race_meetings = {row["meeting_key"] for row in values["sessions"]}
    selected = []
    for row in values["meetings"]:
        selected.append({key: row.get(key) for key in ("meeting_key", "meeting_name", "circuit_key", "date_start", "is_cancelled")})
        selected[-1]["has_race_session"] = row["meeting_key"] in race_meetings
    report["inventory"]["openf1"].append({"year": year, "meetings": selected,
        "race_sessions": [{key: row.get(key) for key in ("session_key", "meeting_key", "date_start", "is_cancelled")} for row in values["sessions"]],
        "scope": "Meetings without a Race session stay unclassified, not silently dropped as testing; inventories are not automatically merged with Jolpica"})


def _fastf1_observation(year, directory):
    module = importlib.import_module("fastf1")
    version = importlib.metadata.version("fastf1")
    cache_path = directory / "fastf1-cache"
    cache_path.mkdir(exist_ok=True)
    module.Cache.enable_cache(str(cache_path))
    backend = "fastf1" if year >= 2018 else "ergast"
    # shortcut: FastF1 owns its HTTP/cache; the direct-request cap cannot count its calls. Instrument its transport if a combined quota is required.
    schedule = module.get_event_schedule(year, include_testing=False, backend=backend)
    events = []
    for _, row in schedule.iterrows():
        start = None
        for index in range(1, 6):
            if row.get(f"Session{index}") == "Race":
                value = row.get(f"Session{index}DateUtc")
                if value is not None and str(value) != "NaT":
                    start = value.to_pydatetime() if hasattr(value, "to_pydatetime") else value
                    if start.tzinfo is None:
                        start = start.replace(tzinfo=timezone.utc)
                    start = start.astimezone(timezone.utc).isoformat()
        events.append({"round": int(row["RoundNumber"]), "name": str(row["EventName"]),
                       "format": str(row["EventFormat"]), "race_start": start})
    return {"version": version, "backend": backend, "interpreter": sys.version,
            "events": events, "source_relationship": "Library/backend observation, not proof of an independent official source"}


def _load_fastf1(year, directory):
    if importlib.util.find_spec("fastf1") is None:
        raise ModuleNotFoundError("fastf1")
    # The package does not expose a schedule timeout; bound its network work in a child process.
    script = "import json,sys; from pathlib import Path; from audit import _fastf1_observation; print(json.dumps(_fastf1_observation(int(sys.argv[1]),Path(sys.argv[2]))))"
    result = subprocess.run([sys.executable, "-B", "-c", script, str(year), str(directory.resolve())],
                            cwd=Path(__file__).resolve().parent, capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=60, check=False)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "FastF1 child process failed")
    return json.loads(result.stdout)


def _timestamp(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timezone missing")
    return parsed.astimezone(timezone.utc)


def _fastf1(report, root, checkpoint, year, races, loader):
    key = str(year)
    cached = checkpoint["fastf1"].get(key)
    try:
        if cached:
            observed = _json(read_raw(root, cached))
            evidence = dict(cached)
        else:
            observed = loader(year, root)
            body = json.dumps(observed, ensure_ascii=False, allow_nan=False).encode("utf-8")
            evidence = {"provider": "fastf1", "evidence_kind": "library_result", "fetched_at": utc_now(),
                        **save_raw(root, f"fastf1:{year}", body)}
            checkpoint["fastf1"][key] = evidence
        direct = {_integer(race["round"], 1): race for race in races}
        alternate = {_integer(event["round"], 1): event for event in observed["events"]}
        if len(alternate) != len(observed["events"]):
            raise ValueError("duplicate FastF1 round locators")
        sprint_mismatches, date_mismatches = [], []
        for number in sorted(direct.keys() & alternate.keys()):
            race, event = direct[number], alternate[number]
            if ("Sprint" in race) != ("sprint" in event["format"].lower()):
                sprint_mismatches.append(number)
            if race.get("time") and event.get("race_start"):
                if _timestamp(race["date"] + "T" + race["time"]) != _timestamp(event["race_start"]):
                    date_mismatches.append({"round": number, "api": race["date"] + "T" + race["time"], "fastf1": event["race_start"]})
        comparison = {"year": year, "version": observed["version"], "backend": observed["backend"],
                      "interpreter": observed["interpreter"], "event_count": len(alternate),
                      "sprint_count": sum("sprint" in row["format"].lower() for row in alternate.values()),
                      "only_api_rounds": sorted(direct.keys() - alternate.keys()),
                      "only_fastf1_rounds": sorted(alternate.keys() - direct.keys()),
                      "sprint_mismatches": sprint_mismatches, "race_start_mismatches": date_mismatches,
                      "evidence": evidence, "source_relationship": observed["source_relationship"]}
        changed = any(comparison[field] for field in ("only_api_rounds", "only_fastf1_rounds", "sprint_mismatches", "race_start_mismatches"))
        comparison["status"] = "needs_review" if changed or not races else "verified"
        comparison["detail"] = "Retrieval locators compared, not permanent identities or GP eligibility"
    except ImportError as exc:
        comparison = {"year": year, "status": "unavailable", "detail": f"FastF1 or its dependencies are not installed in {sys.executable}: {exc}"}
    except (ValueError, OSError) as exc:
        if cached:
            raise
        comparison = {"year": year, "status": "failed", "detail": f"FastF1 comparison failed: {exc}"}
    except Exception as exc:
        comparison = {"year": year, "status": "failed", "detail": f"FastF1 backend failed: {type(exc).__name__}: {exc}"}
    comparison.setdefault("backend", "fastf1" if year >= 2018 else "ergast")
    comparison.setdefault("interpreter", sys.executable)
    if "version" not in comparison:
        try:
            comparison["version"] = importlib.metadata.version("fastf1")
        except importlib.metadata.PackageNotFoundError:
            comparison["version"] = None
    report["fastf1_comparisons"].append(comparison)
    _check(report, year, "fastf1", None, "schedule_comparison", None, comparison["status"], comparison["detail"],
           [comparison["evidence"]] if "evidence" in comparison else [])


def _pending_checks(report, first, last):
    existing = {(c["season"], c["provider"], c["event_locator"], c["dataset"], c["stage"]) for c in report["checks"]}
    expected = [(year, "jolpica", None, dataset, None)
                for year in range(first, last + 1) for dataset in ("calendar", "drivers", "constructors", "circuits")]
    for year in range(first, last + 1):
        expected.extend([(year, "fia", None, "season_discovery", None), (year, "fastf1", None, "schedule_comparison", None)])
        for dataset in (("meetings", "sessions") if year >= 2023 else ("calendar",)):
            expected.append((year, "openf1", None, dataset, None))
    for season in report["inventory"]["jolpica"]:
        for race in season["events"]:
            for dataset in ("wdc", "wcc"):
                expected.append((season["year"], "jolpica", race["locator"], dataset, "post_race"))
            for dataset, stage in (("lineup", None), ("wdc", "post_race"), ("wcc", "post_race"), ("wdc", "post_sprint"), ("wcc", "post_sprint")):
                expected.append((season["year"], "fia", race["locator"], dataset, stage))
    for year, provider, locator, dataset, stage in expected:
        if (year, provider, locator, dataset, stage) not in existing:
            _check(report, year, provider, locator, dataset, stage, "not_checked", "Audit paused before this source check; resume the same directory")


@contextmanager
def _audit_lock(root):
    with (root / "audit.lock").open("a+b") as lock:
        try:
            if sys.platform == "win32":
                import msvcrt
                if not lock.seek(0, 2):
                    lock.write(b"0")
                    lock.flush()
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError("an audit is already running in this directory") from exc
        try:
            yield
        finally:
            if sys.platform == "win32":
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock, fcntl.LOCK_UN)


def run_audit(directory, first, last, max_requests=100, resume=False, bases=None, schedule_loader=None):
    if not 2014 <= first <= last <= 32767 or max_requests < 1:
        raise ValueError("invalid audit selection")
    root = Path(directory)
    if not resume:
        root.mkdir(parents=True, exist_ok=False)
    with _audit_lock(root):
        return _run_audit(root, first, last, max_requests, resume, bases, schedule_loader)


def _run_audit(root, first, last, max_requests, resume, bases, schedule_loader):
    bases = bases or {"jolpica": JOLPICA, "openf1": OPENF1, "fia": FIA}
    if resume:
        try:
            previous = json.loads((root / "report.json").read_text(encoding="utf-8"))
            checkpoint = json.loads((root / "checkpoint.json").read_text(encoding="utf-8"))
            if not isinstance(previous, dict) or not isinstance(checkpoint, dict) or not isinstance(checkpoint.get("cache"), dict) or not isinstance(checkpoint.get("fastf1"), dict):
                raise ValueError("invalid audit checkpoint shape")
            if not {"audit_schema_version", "request", "audit_id", "created_at"} <= previous.keys() or not {"audit_schema_version", "bases"} <= checkpoint.keys():
                raise ValueError("missing audit checkpoint fields")
            if any(not isinstance(item, dict) for item in [*checkpoint["cache"].values(), *checkpoint["fastf1"].values()]):
                raise ValueError("invalid cached response metadata")
        except (TypeError, KeyError, json.JSONDecodeError) as exc:
            raise ValueError("invalid audit checkpoint") from exc
        if previous["audit_schema_version"] != 1 or checkpoint.get("audit_schema_version") != 1:
            raise ValueError("unsupported audit checkpoint schema")
        if previous["request"] != {"from_season": first, "to_season": last} or checkpoint["bases"] != bases:
            raise ValueError("resume source configuration or range differs from original audit")
        for item in checkpoint["cache"].values():
            if item.get("raw_path"):
                read_raw(root, item)
        for item in checkpoint["fastf1"].values():
            read_raw(root, item)
        audit_id, created_at = previous["audit_id"], previous["created_at"]
    else:
        try:
            audit_id = str(uuid.UUID(root.name.removeprefix("audit-")))
        except ValueError:
            audit_id = str(uuid.uuid4())
        created_at = utc_now()
        checkpoint = {"audit_schema_version": 1, "bases": bases, "cache": {}, "fastf1": {}}
    report = {"audit_schema_version": 1, "audit_id": audit_id, "created_at": created_at,
              "updated_at": utc_now(), "request": {"from_season": first, "to_season": last},
              "state": "paused", "coverage_scope": "Source observations, not a database submission or proof of the complete historical event universe",
              "inventory": {"jolpica": [], "openf1": []}, "checks": [], "errors": [],
              "summary": {}, "fastf1_comparisons": [], "direct_requests_this_run": 0}
    save_json(root / "report.json", report)
    save_json(root / "checkpoint.json", checkpoint)
    http = EvidenceHTTP(root, max_requests, on_change=lambda _: save_json(root / "checkpoint.json", checkpoint))
    paused, finished = None, False
    try:
        for year in range(first, last + 1):
            races = _api_check(report, http, checkpoint["cache"], bases["jolpica"], year, "calendar")
            report["inventory"]["jolpica"].append({"year": year, "events": [
                {"locator": f"{year}/{race.get('round')}", "race_name": race.get("raceName"),
                 "circuit_id": race.get("Circuit", {}).get("circuitId"), "date": race.get("date"),
                 "time": race.get("time"), "sprint_schedule_present": "Sprint" in race}
                for race in races]})
            for dataset in ("drivers", "constructors", "circuits"):
                _api_check(report, http, checkpoint["cache"], bases["jolpica"], year, dataset)
            _openf1(report, http, checkpoint["cache"], bases["openf1"], year)
            options, evidence, error, status = _fia_season(http, checkpoint["cache"], bases["fia"], year)
            _check(report, year, "fia", None, "season_discovery", None, status or "verified", error or "Published season and event selectors found", evidence)
            for race in races:
                try:
                    number = _integer(race["round"], 1)
                except (ValueError, KeyError):
                    continue
                for dataset in ("wdc", "wcc"):
                    _api_check(report, http, checkpoint["cache"], bases["jolpica"], year, dataset, number)
                _fia_event(report, http, checkpoint["cache"], year, race, options, evidence, error, status)
                report["updated_at"] = utc_now()
                save_json(root / "report.json", report)
            _fastf1(report, root, checkpoint, year, races, schedule_loader or _load_fastf1)
            save_json(root / "checkpoint.json", checkpoint)
        finished = True
    except RequestBudget as exc:
        paused = str(exc)
    except (Exception, KeyboardInterrupt) as exc:
        report["errors"].append({"code": "audit_interrupted", "message": f"{type(exc).__name__}: {exc}"})
        raise
    finally:
        http.session.close()
        report["state"] = "paused" if paused else "completed" if finished else "failed"
        report["pause_reason"] = paused
        if paused:
            report["resume"] = f'python save_data.py audit --from-season {first} --to-season {last} --resume "{root}"'
            _pending_checks(report, first, last)
        report["updated_at"] = utc_now()
        report["direct_requests_this_run"] = http.attempts
        report["summary"] = {status: sum(check["status"] == status for check in report["checks"]) for status in STATUSES}
        report["fully_verified"] = finished and not paused and bool(report["checks"]) and all(check["status"] in {"verified", "not_applicable"} for check in report["checks"])
        save_json(root / "checkpoint.json", checkpoint)
        save_json(root / "report.json", report)
    return report
