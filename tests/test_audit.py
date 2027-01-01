"""Synthetic provider fixtures test audit behavior, not actual championship facts."""
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from audit import run_audit
from save_data import main


def response_for(path, query):
    if path.startswith("/jolpica/"):
        parts = path.removeprefix("/jolpica/").removesuffix(".json").split("/")
        year, endpoint = parts[0], parts[-1]
        number = parts[1] if len(parts) == 3 else None
        offset = int(query.get("offset", ["0"])[0])
        circuit = {"circuitId": "test", "circuitName": "Test Circuit", "Location": {"country": "Testland", "lat": "25.125", "long": "-80.25"}}
        drivers = [{"driverId": f"driver{i}", "givenName": "Driver", "familyName": str(i)} for i in range(3)]
        constructors = [{"constructorId": "team", "name": "Test Team"}]
        if endpoint == "races":
            table, key = "RaceTable", "Races"
            rows = [{"season": year, "round": "1", "raceName": "Test Grand Prix", "date": f"{year}-05-05", "time": "20:00:00Z", "Circuit": circuit, "Sprint": {"date": f"{year}-05-04", "time": "16:00:00Z"}}]
        elif endpoint == "drivers":
            table, key, rows = "DriverTable", "Drivers", drivers
        elif endpoint == "constructors":
            table, key, rows = "ConstructorTable", "Constructors", constructors
        elif endpoint == "circuits":
            table, key, rows = "CircuitTable", "Circuits", [circuit]
        elif endpoint == "driverStandings":
            table, key = "StandingsTable", "DriverStandings"
            rows = [{"Driver": driver, "points": points, "positionText": label, **({"position": label} if label != "-" else {})}
                    for driver, points, label in zip(drivers, ("100.125", "83.5", "-0.125"), ("1", "2", "-"))]
        else:
            table, key = "StandingsTable", "ConstructorStandings"
            rows = [{"Constructor": constructors[0], "position": "1", "positionText": "1", "points": "209.125"}]
        page = rows[offset:offset + 2]
        context = {"season": year}
        if number:
            context["round"] = number
            context["StandingsLists"] = [{"season": year, "round": number, key: page}] if page else []
        else:
            context[key] = page
        return 200, {"MRData": {"total": str(len(rows)), "offset": str(offset), "limit": "2", table: context}}
    if path == "/openf1/meetings":
        return 200, [{"meeting_key": 1209, "year": int(query["year"][0]), "meeting_name": "Cancelled fixture event", "is_cancelled": True}]
    if path == "/openf1/sessions":
        return 200, [{"session_key": 9001, "meeting_key": 1209, "year": int(query["year"][0]), "session_name": "Race", "date_start": "2024-05-05T20:00:00Z", "is_cancelled": True}]
    if path == "/fia":
        return 200, '<select><option value="/fia/season/season-2024-1">SEASON 2024</option></select>'
    if path == "/fia/season/season-2024-1":
        return 200, '<select><option value="/fia/season/season-2024-1/event/Test%20Grand%20Prix">Test Grand Prix</option></select>'
    if path.endswith("/event/Test%20Grand%20Prix"):
        return 200, '''<div class="event-title active">Test Grand Prix</div>
        <a href="/files/entry.pdf">Entry List <span>Published on 03.05.24 16:30 CET</span></a>
        <a href="/files/revised.pdf">Revised Entry List</a>
        <a href="/files/sprint.pdf">Championship Points after Sprint</a>
        <a href="/files/race.pdf">Championship Points</a>'''
    return 404, "Not found"


class Handler(BaseHTTPRequestHandler):
    hits = []
    overrides = {}

    def do_GET(self):
        type(self).hits.append(self.path)
        parsed = urlsplit(self.path)
        query = parse_qs(parsed.query)
        responder = type(self).overrides.get(parsed.path, response_for)
        status, body = responder(parsed.path, query)
        data = json.dumps(body).encode() if not isinstance(body, (str, bytes)) else body.encode() if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8" if parsed.path.startswith("/fia") else "application/json")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_):
        pass


def fake_fastf1(year, _):
    return {"version": "3.3.9-fixture", "backend": "fastf1", "interpreter": "test interpreter",
            "source_relationship": "Synthetic library result, not independent evidence",
            "events": [{"round": 1, "name": "Test Grand Prix", "format": "sprint_qualifying", "race_start": f"{year}-05-05T20:00:00+00:00"}]}


class AuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"
        cls.bases = {name: cls.base + "/" + name for name in ("jolpica", "openf1", "fia")}

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def setUp(self):
        Handler.hits.clear()
        Handler.overrides.clear()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "audit"

    def run_audit(self, **kwargs):
        return run_audit(self.root, 2024, 2024, bases=self.bases, schedule_loader=fake_fastf1, **kwargs)

    def test_real_cli_artifacts_without_supabase_or_browser(self):
        with patch("audit.JOLPICA", self.bases["jolpica"]), patch("audit.OPENF1", self.bases["openf1"]), patch("audit.FIA", self.bases["fia"]), patch("audit._load_fastf1", side_effect=fake_fastf1), redirect_stdout(io.StringIO()):
            result = main(["audit", "--from-season", "2024", "--to-season", "2024", "--output", self.temp.name])
        self.assertEqual(result, 0)
        directories = list(Path(self.temp.name).glob("audit-*"))
        self.assertEqual(len(directories), 1)
        report = json.loads((directories[0] / "report.json").read_text())
        self.assertEqual(report["state"], "completed")
        self.assertFalse(report["fully_verified"])
        self.assertTrue((directories[0] / "checkpoint.json").is_file())
        self.assertTrue(list((directories[0] / "raw").iterdir()))

    def test_standings_page_source_rows_not_snapshot_objects(self):
        report = self.run_audit()
        wdc = next(c for c in report["checks"] if c["provider"] == "jolpica" and c["dataset"] == "wdc")
        self.assertEqual(wdc["status"], "verified")
        self.assertEqual(wdc["observations"]["rows_received"], 3)
        self.assertEqual([e["page"]["row_count"] for e in wdc["evidence"]], [2, 1])
        raw = b"".join((self.root / e["raw_path"]).read_bytes() for e in wdc["evidence"])
        self.assertIn(b'"100.125"', raw)
        self.assertIn(b'"-0.125"', raw)

    def test_cached_resume_preserves_observation_and_makes_no_requests(self):
        first = self.run_audit()
        requests = list(Handler.hits)
        again = self.run_audit(resume=True)
        self.assertEqual(first["audit_id"], again["audit_id"])
        self.assertEqual(first["created_at"], again["created_at"])
        self.assertEqual(first["checks"], again["checks"])
        self.assertEqual(requests, Handler.hits)
        self.assertEqual(again["direct_requests_this_run"], 0)

    def test_budget_pause_resumes_without_duplicates(self):
        first = self.run_audit(max_requests=1)
        self.assertEqual(first["state"], "paused")
        self.assertGreater(first["summary"]["not_checked"], 0)
        self.assertIn(str(self.root), first["resume"])
        again = self.run_audit(max_requests=100, resume=True)
        self.assertEqual(again["state"], "completed")
        self.assertEqual(first["audit_id"], again["audit_id"])
        calendar_hits = [url for url in Handler.hits if "/races.json" in url]
        self.assertEqual(len(calendar_hits), 1)
        locators = [(c["provider"], c["event_locator"], c["dataset"], c["stage"]) for c in again["checks"]]
        self.assertEqual(len(locators), len(set(locators)))

    def test_resume_rejects_changed_selection_and_tampered_raw_without_overwriting_report(self):
        self.run_audit()
        original = (self.root / "report.json").read_bytes()
        with self.assertRaisesRegex(ValueError, "differs"):
            run_audit(self.root, 2023, 2024, resume=True, bases=self.bases)
        checkpoint = json.loads((self.root / "checkpoint.json").read_text())
        item = next(iter(checkpoint["cache"].values()))
        (self.root / item["raw_path"]).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "hash"):
            self.run_audit(resume=True)
        self.assertEqual((self.root / "report.json").read_bytes(), original)

    def test_invalid_cli_does_not_create_output_or_request_sources(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exc:
            main(["audit", "--from-season", "2025", "--to-season", "2024", "--output", str(self.root)])
        self.assertEqual(exc.exception.code, 2)
        self.assertFalse(self.root.exists())
        self.assertEqual(Handler.hits, [])

    def test_wrong_standings_context_is_reported(self):
        def wrong(path, query):
            status, body = response_for(path, query)
            body["MRData"]["StandingsTable"]["StandingsLists"][0]["round"] = "9"
            return status, body
        Handler.overrides["/jolpica/2024/1/driverStandings.json"] = wrong
        report = self.run_audit()
        check = next(c for c in report["checks"] if c["provider"] == "jolpica" and c["dataset"] == "wdc")
        self.assertEqual(check["status"], "failed")
        self.assertIn("context", check["detail"])

    def test_duplicate_standings_ids_are_not_verified(self):
        def duplicate(path, query):
            status, body = response_for(path, query)
            rows = body["MRData"]["StandingsTable"]["StandingsLists"][0]["DriverStandings"]
            if len(rows) == 2:
                rows[1]["Driver"] = rows[0]["Driver"]
            return status, body
        Handler.overrides["/jolpica/2024/1/driverStandings.json"] = duplicate
        report = self.run_audit()
        check = next(c for c in report["checks"] if c["provider"] == "jolpica" and c["dataset"] == "wdc")
        self.assertEqual(check["status"], "failed")
        self.assertIn("duplicate", check["detail"])

    def test_nonfinite_points_and_unknown_classification_are_not_verified(self):
        def invalid(path, query):
            status, body = response_for(path, query)
            row = body["MRData"]["StandingsTable"]["StandingsLists"][0]["DriverStandings"][0]
            row["points"] = "NaN"
            rows = body["MRData"]["StandingsTable"]["StandingsLists"][0]["DriverStandings"]
            if len(rows) > 1:
                rows[1]["positionText"] = "unknown"
            return status, body
        Handler.overrides["/jolpica/2024/1/driverStandings.json"] = invalid
        report = self.run_audit()
        check = next(c for c in report["checks"] if c["provider"] == "jolpica" and c["dataset"] == "wdc")
        self.assertEqual(check["status"], "failed")
        self.assertIn("non-finite", check["detail"])
        self.assertIn("requires mapping", check["detail"])

    def test_stalled_pagination_is_not_a_complete_snapshot(self):
        def incomplete(path, query):
            status, body = response_for(path, query)
            body["MRData"]["total"] = "5"
            return status, body
        Handler.overrides["/jolpica/2024/1/driverStandings.json"] = incomplete
        report = self.run_audit()
        check = next(c for c in report["checks"] if c["provider"] == "jolpica" and c["dataset"] == "wdc")
        self.assertEqual(check["status"], "failed")
        self.assertIn("incomplete pagination", check["detail"])
        self.assertEqual(check["observations"]["rows_received"], 3)

    def test_coordinate_bounds_do_not_round_away_an_invalid_tail(self):
        def outside_range(path, query):
            status, body = response_for(path, query)
            body["MRData"]["CircuitTable"]["Circuits"][0]["Location"]["lat"] = "90.00000000000000000000000000001"
            return status, body
        Handler.overrides["/jolpica/2024/circuits.json"] = outside_range
        report = self.run_audit()
        check = next(c for c in report["checks"] if c["provider"] == "jolpica" and c["dataset"] == "circuits")
        self.assertEqual(check["status"], "failed")
        self.assertIn("coordinates", check["detail"])

    def test_fia_links_are_unverified_and_keep_all_revisions(self):
        report = self.run_audit()
        checks = [c for c in report["checks"] if c["provider"] == "fia" and c["event_locator"]]
        self.assertEqual(len(checks), 5)
        self.assertTrue(all(c["status"] == "available_unverified" for c in checks))
        lineup = next(c for c in checks if c["dataset"] == "lineup")
        self.assertEqual(len(lineup["observations"]["documents"]), 2)
        self.assertIn("CET", lineup["observations"]["documents"][0]["raw_publication_label"])
        self.assertFalse(any("/files/" in url for url in Handler.hits))

    def test_fia_wrong_event_page_does_not_pass_as_document_discovery(self):
        Handler.overrides["/fia/season/season-2024-1/event/Test%20Grand%20Prix"] = lambda *_: (200, '<div class="event-title active">Different Grand Prix</div><a href="/files/entry.pdf">Entry List</a>')
        report = self.run_audit()
        check = next(c for c in report["checks"] if c["provider"] == "fia" and c["dataset"] == "lineup")
        self.assertEqual(check["status"], "failed")
        self.assertEqual(check["observations"]["documents"], [])

    def test_transport_failure_not_an_unpublished_dataset(self):
        Handler.overrides["/jolpica/2024/1/constructorStandings.json"] = lambda *_: (404, {"error": "missing"})
        report = self.run_audit()
        check = next(c for c in report["checks"] if c["provider"] == "jolpica" and c["dataset"] == "wcc")
        self.assertEqual(check["status"], "failed")
        self.assertIn("404", check["detail"])
        self.assertFalse(report["fully_verified"])

    def test_openf1_cancellation_remains_separate_inventory(self):
        report = self.run_audit()
        meeting = report["inventory"]["openf1"][0]["meetings"][0]
        self.assertTrue(meeting["is_cancelled"])
        self.assertTrue(meeting["has_race_session"])
        self.assertEqual(len(report["inventory"]["jolpica"][0]["events"]), 1)

    def test_fastf1_actual_comparison_is_saved_not_an_api_alias(self):
        report = self.run_audit()
        comparison = report["fastf1_comparisons"][0]
        self.assertEqual(comparison["version"], "3.3.9-fixture")
        self.assertEqual(comparison["status"], "verified")
        self.assertEqual(comparison["sprint_count"], 1)
        self.assertEqual(comparison["evidence"]["evidence_kind"], "library_result")
        self.assertTrue((self.root / comparison["evidence"]["raw_path"]).exists())

    def test_missing_fastf1_package_is_reported_without_crashing_audit(self):
        def unavailable(*_):
            raise ModuleNotFoundError("fastf1")
        report = run_audit(self.root, 2024, 2024, bases=self.bases, schedule_loader=unavailable)
        self.assertEqual(report["state"], "completed")
        self.assertEqual(report["fastf1_comparisons"][0]["status"], "unavailable")

    def test_malformed_openf1_json_is_failed_not_verified_empty(self):
        Handler.overrides["/openf1/meetings"] = lambda *_: (200, b"not JSON")
        report = self.run_audit()
        check = next(c for c in report["checks"] if c["provider"] == "openf1" and c["dataset"] == "meetings")
        self.assertEqual(check["status"], "failed")

    def test_two_writers_cannot_update_the_same_audit(self):
        refused = []
        def while_running(year, directory):
            try:
                run_audit(directory, 2024, 2024, resume=True, bases=self.bases, schedule_loader=fake_fastf1)
            except ValueError as exc:
                refused.append(str(exc))
            return fake_fastf1(year, directory)
        report = run_audit(self.root, 2024, 2024, bases=self.bases, schedule_loader=while_running)
        self.assertEqual(report["state"], "completed")
        self.assertEqual(len(refused), 1)
        self.assertIn("already running", refused[0])


if __name__ == "__main__":
    unittest.main()
