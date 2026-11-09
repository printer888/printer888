"""Solana JSON-RPC: mint authorities (authoritative) and a sample of recent pool trades."""
from __future__ import annotations

from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor

from ..http import Http, HttpError


class SolanaRPC:
    def __init__(self, http: Http, url: str, workers: int = 4):
        self.http = http
        self.url = url
        self.workers = workers
        self._id = 0

    def call(self, method: str, params: list):
        self._id += 1
        try:
            res = self.http.json(self.url, {"jsonrpc": "2.0", "id": self._id, "method": method, "params": params})
        except HttpError:
            return None
        if not isinstance(res, dict) or "error" in res:
            return None
        return res.get("result")

    def mint_info(self, mint: str) -> dict | None:
        res = self.call("getAccountInfo", [mint, {"encoding": "jsonParsed"}])
        try:
            info = res["value"]["data"]["parsed"]["info"]
        except (TypeError, KeyError):
            return None
        return {"mint_authority": info.get("mintAuthority"), "freeze_authority": info.get("freezeAuthority")}

    def sample_trades(self, pool: str, mint: str, n: int = 50) -> dict | None:
        sigs = self.call("getSignaturesForAddress", [pool, {"limit": n}])
        if not sigs:
            return None
        sigs = [s["signature"] for s in sigs if not s.get("err")]

        def fetch(sig):
            return self.call("getTransaction", [sig, {"encoding": "jsonParsed", "commitment": "confirmed",
                                                      "maxSupportedTransactionVersion": 0}])

        with ThreadPoolExecutor(self.workers) as ex:
            txs = [t for t in ex.map(fetch, sigs) if t]
        return summarize_trades(txs, mint)


def _ui(b: dict) -> float:
    ta = b.get("uiTokenAmount") or {}
    if ta.get("uiAmount") is not None:
        return float(ta["uiAmount"])
    try:
        return int(ta.get("amount", 0)) / 10 ** int(ta.get("decimals", 0))
    except (TypeError, ValueError):
        return 0.0


def summarize_trades(txs: list[dict], mint: str) -> dict | None:
    per_tx = []
    seen = Counter()
    for tx in txs:
        meta = tx.get("meta") or {}
        if meta.get("err"):
            continue
        delta = defaultdict(float)
        for b in meta.get("preTokenBalances") or []:
            if b.get("mint") == mint and b.get("owner"):
                delta[b["owner"]] -= _ui(b)
        for b in meta.get("postTokenBalances") or []:
            if b.get("mint") == mint and b.get("owner"):
                delta[b["owner"]] += _ui(b)
        delta = {o: v for o, v in delta.items() if abs(v) > 1e-12}
        if delta:
            per_tx.append((tx.get("blockTime"), delta))
            seen.update(delta.keys())
    if not per_tx:
        return None
    # The pool vault owner shows up in (nearly) every swap: exclude it.
    pool_owners = {o for o, c in seen.items() if c >= max(3, 0.5 * len(per_tx))}
    buyers, sellers = set(), set()
    buy_tx = sell_tx = 0
    times = []
    for t, d in per_tx:
        d = {o: v for o, v in d.items() if o not in pool_owners}
        if not d:
            continue
        owner, v = max(d.items(), key=lambda kv: abs(kv[1]))
        if t is not None:
            times.append(t)
        if v > 0:
            buyers.add(owner)
            buy_tx += 1
        else:
            sellers.add(owner)
            sell_tx += 1
    span = (max(times) - min(times)) if len(times) >= 2 else 0
    return {"buyers": buyers, "sellers": sellers, "buy_tx": buy_tx, "sell_tx": sell_tx, "span_sec": span}
