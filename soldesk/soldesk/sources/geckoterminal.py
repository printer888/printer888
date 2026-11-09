"""GeckoTerminal: discovery seeds only (new + trending Solana pools). Metrics still come from DexScreener."""
from __future__ import annotations

from ..http import Http, HttpError

BASE = "https://api.geckoterminal.com/api/v2/networks/solana"


class GeckoTerminal:
    def __init__(self, http: Http, new_pool_pages: int = 3):
        self.http = http
        self.pages = new_pool_pages
        self.errors: list[str] = []

    def seed_mints(self) -> set[str]:
        out: set[str] = set()
        paths = [f"/new_pools?page={p}" for p in range(1, self.pages + 1)]
        paths += ["/trending_pools?duration=1h&page=1", "/trending_pools?duration=6h&page=1"]
        for path in paths:
            try:
                data = self.http.json(BASE + path) or {}
            except HttpError as e:
                self.errors.append(str(e))
                continue
            for pool in data.get("data") or []:
                tid = (((pool.get("relationships") or {}).get("base_token") or {}).get("data") or {}).get("id", "")
                if tid.startswith("solana_"):
                    out.add(tid[len("solana_"):])
        return out
