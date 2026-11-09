"""Bundled-launch share via trench.bot (percentage of supply bought in bundled launch txs)."""
from __future__ import annotations

from ..http import Http, HttpError, TTLCache

URL = "https://trench.bot/api/bundle/bundle_advanced/{mint}"


class BundleChecker:
    def __init__(self, http: Http, ttl_sec: float = 900):
        self.http = http
        self.cache = TTLCache(ttl_sec)

    def bundled_pct(self, mint: str) -> float | None:
        hit = self.cache.get(mint)
        if hit is not None:
            return hit
        try:
            data = self.http.json(URL.format(mint=mint))
        except HttpError:
            return None
        if not isinstance(data, dict):
            return None
        val = data.get("total_percentage_bundled")
        try:
            return self.cache.put(mint, float(val))
        except (TypeError, ValueError):
            return None
