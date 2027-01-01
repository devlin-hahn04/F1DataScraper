"""Small bounded HTTP and evidence helper for the source audit."""
from datetime import datetime, timezone
import hashlib
import json
import math
from email.utils import parsedate_to_datetime
from pathlib import Path
import random
import time
from urllib.parse import urlsplit

import requests


class RequestBudget(Exception):
    """The caller should checkpoint and resume this request later."""


def utc_now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _raw_path(root, relative):
    if not isinstance(relative, str):
        raise ValueError("cached evidence path is invalid")
    path = Path(relative)
    if path.is_absolute() or ".." in path.parts or not path.parts or path.parts[0] != "raw":
        raise ValueError("cached evidence path is invalid")
    root = Path(root).resolve()
    target = root / path
    raw = root / "raw"
    try:
        if raw.is_symlink() or raw.resolve().parent != root or target.is_symlink() or target.resolve().parent != raw.resolve():
            raise ValueError("cached evidence path is invalid")
        target.resolve().relative_to(raw.resolve())
    except (OSError, RuntimeError, ValueError) as exc:
        raise ValueError("cached evidence path is invalid") from exc
    return target


def save_raw(root, key, body):
    body = bytes(body)
    name = hashlib.sha256(key.encode("utf-8") + body).hexdigest() + ".bin"
    relative = "raw/" + name
    path = _raw_path(root, relative)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.read_bytes() != body:
        raise ValueError("existing raw evidence hash is invalid")
    if not path.exists():
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_bytes(body)
        tmp.replace(path)
    return {"raw_path": relative, "sha256": hashlib.sha256(body).hexdigest()}


def read_raw(root, item):
    try:
        path = _raw_path(root, item["raw_path"])
        body = path.read_bytes()
        if not isinstance(item.get("sha256"), str) or hashlib.sha256(body).hexdigest() != item["sha256"]:
            raise ValueError("cached evidence hash is invalid")
        return body
    except (KeyError, OSError) as exc:
        raise ValueError("cached evidence path or hash is invalid") from exc


def save_json(path, value):
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    tmp.replace(path)


class EvidenceHTTP:
    def __init__(self, root, max_requests, session=None, on_change=None):
        self.root = Path(root)
        self.max_requests = max_requests
        self.attempts = 0
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": "F1DataScraper-coverage-audit/1.0"})
        self.on_change = on_change
        self._last_request = {}

    def _changed(self, cache):
        if self.on_change:
            self.on_change(cache)

    @staticmethod
    def _retry_after(value):
        if value is None:
            return None
        try:
            delay = float(value)
            return delay if math.isfinite(delay) and delay >= 0 else None
        except (TypeError, ValueError):
            try:
                date = parsedate_to_datetime(value)
                if date.tzinfo is None:
                    date = date.replace(tzinfo=timezone.utc)
                return max(0.0, (date - datetime.now(timezone.utc)).total_seconds())
            except (TypeError, ValueError, OverflowError):
                return None

    def _pace(self, url):
        host = (urlsplit(url).hostname or "").lower()
        if host in {"localhost", "127.0.0.1", "::1"}:
            return
        interval = 0.35 if host in {"api.jolpi.ca", "jolpi.ca"} else 2.1 if host in {"api.openf1.org", "openf1.org"} else 0
        wait = interval - (time.monotonic() - self._last_request.get(host, -float("inf")))
        if wait > 0:
            time.sleep(wait)

    def fetch(self, url, key, cache):
        item = cache.get(key)
        if item and item.get("ok"):
            if item.get("url") != url:
                raise ValueError("cached evidence URL does not match requested URL")
            return dict(item), read_raw(self.root, item)

        host = urlsplit(url).hostname
        waits = []
        for observed in cache.values():
            if observed.get("status") == 429 and observed.get("retry_after") is not None and urlsplit(observed["url"]).hostname == host:
                attempted = datetime.fromisoformat(observed["attempted_at"].replace("Z", "+00:00"))
                waits.append(float(observed["retry_after"]) - (datetime.now(timezone.utc) - attempted).total_seconds())
        wait = max(waits, default=0)
        if wait > 30:
            raise RequestBudget(f"provider Retry-After still has {math.ceil(wait)} seconds remaining; checkpoint and resume")
        if wait > 0:
            time.sleep(wait)

        last = None
        for attempt in range(3):
            if self.attempts >= self.max_requests:
                if last is not None:
                    cache[key] = last
                    self._changed(cache)
                raise RequestBudget("per-run HTTP request budget reached; checkpoint and resume")
            self._pace(url)
            self.attempts += 1
            self._last_request[(urlsplit(url).hostname or "").lower()] = time.monotonic()
            response = None
            try:
                response = self.session.get(url, timeout=(10, 30), allow_redirects=True)
                status = response.status_code
                headers = response.headers
                body = response.content or b""
                retry_after = self._retry_after(headers.get("Retry-After")) if status == 429 else None
                if status == 429 and retry_after is not None and retry_after > 30:
                    item = self._failure(url, "HTTP 429 Retry-After exceeds 30 seconds", "retry_after", status, headers, body, key, retry_after, response.url)
                    cache[key] = item
                    self._changed(cache)
                    raise RequestBudget(f"HTTP 429 requires {math.ceil(retry_after)} seconds before retry; checkpoint and resume after that wait")
                if status == 429 or status >= 500:
                    last = self._failure(url, f"HTTP {status}", "http", status, headers, body, key, retry_after, response.url)
                    if attempt < 2:
                        delay = retry_after if retry_after is not None else min(8.0, 0.5 * (2 ** attempt) + random.uniform(0, 0.25))
                        time.sleep(delay)
                        continue
                    break
                if status < 200 or status >= 300:
                    last = self._failure(url, f"HTTP {status}", "http", status, headers, body, key, final_url=response.url)
                    break
                evidence = save_raw(self.root, key, body)
                item = {"ok": True, "url": url, "final_url": response.url, "status": status,
                        "content_type": headers.get("Content-Type"), "fetched_at": utc_now(),
                        "etag": headers.get("ETag"), "last_modified": headers.get("Last-Modified"), **evidence}
                cache[key] = item
                self._changed(cache)
                return dict(item), body
            except requests.RequestException as exc:
                last = self._failure(url, str(exc), "network", getattr(response, "status_code", None), getattr(response, "headers", {}), getattr(response, "content", b"") or b"", key, final_url=getattr(response, "url", url))
                if attempt < 2:
                    time.sleep(min(8.0, 0.5 * (2 ** attempt) + random.uniform(0, 0.25)))
            except RequestBudget:
                raise
        cache[key] = last or {"ok": False, "url": url, "error": "request failed", "error_kind": "network", "attempted_at": utc_now()}
        self._changed(cache)
        return dict(cache[key]), b""

    def _failure(self, url, error, kind, status, headers, body, key, retry_after=None, final_url=None):
        item = {"ok": False, "url": url, "final_url": final_url or url,
                "status": status, "content_type": headers.get("Content-Type"), "error": error,
                "error_kind": kind, "attempted_at": utc_now()}
        if retry_after is not None:
            item["retry_after"] = retry_after
        if status is not None:
            item.update(save_raw(self.root, key + ":failed:" + str(status), body))
        return item
