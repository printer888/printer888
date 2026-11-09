"""Tiny stdlib HTTP client: JSON, retries with backoff, per-host throttling, TTL cache."""
from __future__ import annotations

import json
import random
import threading
import time
import urllib.error
import urllib.parse
import urllib.request


class HttpError(Exception):
    pass


class Http:
    def __init__(self, timeout: float = 15.0, min_interval: dict[str, float] | None = None):
        self.timeout = timeout
        self.min_interval = min_interval or {}
        self._next_slot: dict[str, float] = {}
        self._lock = threading.Lock()

    def _throttle(self, host: str) -> None:
        gap = self.min_interval.get(host, 0.0)
        if gap <= 0:
            return
        with self._lock:
            now = time.monotonic()
            slot = max(now, self._next_slot.get(host, 0.0))
            self._next_slot[host] = slot + gap
        if slot > now:
            time.sleep(slot - now)

    def json(self, url: str, payload=None, retries: int = 3):
        host = urllib.parse.urlsplit(url).hostname or ""
        data = json.dumps(payload).encode() if payload is not None else None
        headers = {"User-Agent": "soldesk/0.1", "Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        last: Exception | None = None
        for attempt in range(retries + 1):
            self._throttle(host)
            req = urllib.request.Request(url, data=data, headers=headers,
                                         method="POST" if data is not None else "GET")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    body = resp.read()
                return json.loads(body) if body else None
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    return None
                last = e
                if e.code not in (408, 429, 500, 502, 503, 504):
                    break
            except (urllib.error.URLError, TimeoutError, ConnectionError, json.JSONDecodeError) as e:
                last = e
            if attempt < retries:
                time.sleep(min(2 ** attempt + random.random(), 20))
        raise HttpError(f"{url}: {last}")


class TTLCache:
    def __init__(self, ttl_sec: float):
        self.ttl = ttl_sec
        self._d: dict = {}

    def get(self, key):
        hit = self._d.get(key)
        if hit and time.time() - hit[0] < self.ttl:
            return hit[1]
        return None

    def put(self, key, value):
        self._d[key] = (time.time(), value)
        return value
