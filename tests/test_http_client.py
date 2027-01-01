import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from unittest.mock import patch

import requests

from http_client import EvidenceHTTP, RequestBudget, read_raw, save_json, save_raw


class Response:
    def __init__(self, status, body=b"body", headers=None, url="https://example.test/data"):
        self.status_code, self.content, self.headers, self.url = status, body, headers or {}, url


class Session:
    def __init__(self, results):
        self.results = iter(results)
        self.headers = {}
        self.calls = 0

    def get(self, *args, **kwargs):
        self.calls += 1
        result = next(self.results)
        if isinstance(result, Exception):
            raise result
        return result


class HTTPClientTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def client(self, results, cap=10, changes=None):
        session = Session(results)
        callbacks = []
        client = EvidenceHTTP(self.root, cap, session, lambda cache: callbacks.append(dict(cache)))
        return client, session, callbacks

    def test_retry_after_numeric_and_http_date_are_honored(self):
        date = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=7), usegmt=True)
        for header, minimum in (("2", 2), (date, 6)):
            client, session, _ = self.client([Response(429, headers={"Retry-After": header}), Response(200)])
            with patch("http_client.time.sleep") as sleep:
                meta, body = client.fetch("https://example.test/data", "k" + header, {})
            self.assertTrue(meta["ok"])
            self.assertEqual(body, b"body")
            self.assertGreaterEqual(sleep.call_args_list[0].args[0], minimum)
            self.assertEqual(client.attempts, 2)

    def test_long_retry_after_pauses_and_checkpoints_failure(self):
        client, session, callbacks = self.client([Response(429, headers={"Retry-After": "31"})])
        cache = {}
        with self.assertRaisesRegex(RequestBudget, "31 seconds"):
            client.fetch("https://example.test/data", "key", cache)
        self.assertEqual(session.calls, 1)
        self.assertEqual(len(callbacks), 1)
        self.assertEqual(cache["key"]["status"], 429)

    def test_resume_honors_previous_provider_retry_after(self):
        client, _, _ = self.client([Response(429, headers={"Retry-After": "120"})])
        cache = {}
        with self.assertRaises(RequestBudget):
            client.fetch("https://example.test/data", "key", cache)
        resumed, session, _ = self.client([Response(200)])
        with self.assertRaisesRegex(RequestBudget, "still has"):
            resumed.fetch("https://example.test/other", "other", cache)
        self.assertEqual(session.calls, 0)
        self.assertEqual(resumed.attempts, 0)

    def test_server_error_retries_and_success_is_cached_as_copy(self):
        client, session, callbacks = self.client([Response(503), Response(200)])
        cache = {}
        with patch("http_client.time.sleep"):
            meta, body = client.fetch("https://example.test/data", "key", cache)
        self.assertEqual(session.calls, 2)
        self.assertEqual(len(callbacks), 1)
        meta["parser_annotation"] = True
        original_time = cache["key"]["fetched_at"]
        cached, cached_body = client.fetch("https://example.test/data", "key", cache)
        self.assertEqual(cached_body, body)
        self.assertNotIn("parser_annotation", cached)
        self.assertEqual(cached["fetched_at"], original_time)
        with self.assertRaisesRegex(ValueError, "URL"):
            client.fetch("https://other.test/data", "key", cache)

    def test_404_is_captured_once_and_not_reused_as_success(self):
        client, session, callbacks = self.client([Response(404, b"missing")])
        cache = {}
        item, body = client.fetch("https://example.test/data", "key", cache)
        self.assertFalse(item["ok"])
        self.assertEqual(body, b"")
        self.assertEqual(item["error_kind"], "http")
        self.assertEqual(read_raw(self.root, item), b"missing")
        self.assertEqual((session.calls, client.attempts, len(callbacks)), (1, 1, 1))

    def test_network_errors_stop_after_three_and_request_cap_counts_retries(self):
        client, session, _ = self.client([requests.ConnectionError("down") for _ in range(3)])
        with patch("http_client.time.sleep"):
            item, _ = client.fetch("https://example.test/data", "key", {})
        self.assertFalse(item["ok"])
        self.assertEqual((session.calls, client.attempts), (3, 3))
        client, session, _ = self.client([Response(503), Response(200)], cap=1)
        with patch("http_client.time.sleep"):
            with self.assertRaisesRegex(RequestBudget, "per-run"):
                client.fetch("https://example.test/data", "key", {})
        self.assertEqual((session.calls, client.attempts), (1, 1))

    def test_raw_integrity_traversal_symlink_and_json_safety(self):
        item = save_raw(self.root, "key", b"evidence")
        self.assertEqual(read_raw(self.root, item), b"evidence")
        with self.assertRaises(ValueError):
            read_raw(self.root, {"raw_path": "../outside", "sha256": item["sha256"]})
        outside = self.root / "outside.bin"
        outside.write_bytes(b"evidence")
        link = self.root / "raw" / "linked.bin"
        try:
            link.symlink_to(outside)
        except (OSError, NotImplementedError):
            pass
        else:
            with self.assertRaises(ValueError):
                read_raw(self.root, {"raw_path": "raw/linked.bin", "sha256": item["sha256"]})
        with self.assertRaises(ValueError):
            save_json(self.root / "checkpoint.json", {"bad": float("nan")})
        (self.root / item["raw_path"]).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "hash"):
            save_raw(self.root, "key", b"evidence")
        self.assertEqual((self.root / item["raw_path"]).read_bytes(), b"changed")

    def test_pacing_uses_monotonic_clock_and_skips_localhost(self):
        client, session, _ = self.client([Response(200), Response(200)])
        clock = iter([0.0, 0.0, 0.0, 0.0])
        with patch("http_client.time.monotonic", side_effect=lambda: next(clock)), patch("http_client.time.sleep") as sleep:
            client.fetch("https://api.openf1.org/data", "one", {})
            client.fetch("https://api.openf1.org/data", "two", {})
        self.assertGreaterEqual(sleep.call_args_list[-1].args[0], 2.1)
        self.assertEqual(session.calls, 2)


if __name__ == "__main__":
    unittest.main()
