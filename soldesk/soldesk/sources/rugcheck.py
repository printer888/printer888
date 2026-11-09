"""RugCheck token report: authorities, LP lock/burn, holders, creator, risk flags."""
from __future__ import annotations

from ..http import Http, HttpError, TTLCache

BASE = "https://api.rugcheck.xyz/v1"


def _num(x) -> float | None:
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


class RugCheck:
    def __init__(self, http: Http, ttl_sec: float = 300):
        self.http = http
        self.cache = TTLCache(ttl_sec)

    def report(self, mint: str) -> dict | None:
        hit = self.cache.get(mint)
        if hit is not None:
            return hit
        try:
            rep = self.http.json(f"{BASE}/tokens/{mint}/report")
        except HttpError:
            return None
        return self.cache.put(mint, rep) if rep else None


def parse_report(rep: dict, pair_address: str = "") -> dict:
    """Normalise a RugCheck report into the numbers the Filter needs. Missing data -> None."""
    token = rep.get("token") or {}
    supply = _num(token.get("supply"))
    decimals = int(_num(token.get("decimals")) or 0)
    known = set((rep.get("knownAccounts") or {}).keys())

    markets = rep.get("markets") or []
    excluded = set(known)
    for m in markets:
        for k in ("pubkey", "liquidityAAccount", "liquidityBAccount", "liquidityA", "liquidityB"):
            v = m.get(k)
            if isinstance(v, str):
                excluded.add(v)

    def holder_pct(h: dict) -> float:
        amt = _num(h.get("amount"))
        if supply and amt is not None:
            return amt / supply * 100
        return _num(h.get("pct")) or 0.0

    holders = [h for h in rep.get("topHolders") or []
               if h.get("address") not in excluded and h.get("owner") not in excluded]
    holders.sort(key=holder_pct, reverse=True)
    top10 = sum(holder_pct(h) for h in holders[:10]) if rep.get("topHolders") is not None else None

    # LP: prefer the market matching the DexScreener pair, else the deepest one.
    lp_pct = None
    if markets:
        match = [m for m in markets if m.get("pubkey") == pair_address]
        pool = match[0] if match else max(markets, key=lambda m: _num((m.get("lp") or {}).get("lpLockedUSD")) or 0)
        lp_pct = _num((pool.get("lp") or {}).get("lpLockedPct"))

    creator = rep.get("creator")
    dev_pct = None
    if creator:
        from_holders = sum(holder_pct(h) for h in rep.get("topHolders") or [] if h.get("owner") == creator)
        cb = _num(rep.get("creatorBalance"))
        from_balance = None
        if cb is not None and supply:
            from_balance = cb / supply * 100
            if from_balance > 100:  # reported in UI units rather than raw
                from_balance = cb * 10 ** decimals / supply * 100
        dev_pct = max(from_holders, from_balance or 0.0)

    risk_names = [str(r.get("name", "")).lower() for r in rep.get("risks") or []]
    past_rugs = bool(rep.get("rugged")) or any("rug" in n for n in risk_names)

    return {
        "mint_authority": token.get("mintAuthority"),
        "freeze_authority": token.get("freezeAuthority"),
        "has_token_info": bool(token),
        "lp_locked_pct": lp_pct,
        "top10_pct": top10,
        "dev_address": creator,
        "dev_pct": dev_pct,
        "dev_past_rugs": past_rugs,
        "total_holders": int(_num(rep.get("totalHolders")) or 0) or None,
        "holder_owners": tuple(h.get("owner") for h in holders if h.get("owner")),
        "risk_names": risk_names,
    }
