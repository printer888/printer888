"""DexScreener (public API, no key). Source of truth for price, mcap, liquidity, volume, txns, age."""
from __future__ import annotations

from ..http import Http, HttpError
from ..models import PairSnapshot

BASE = "https://api.dexscreener.com"
QUOTE_MINTS = {
    "So11111111111111111111111111111111111111112",   # wSOL
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",  # USDC
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",  # USDT
}


def _f(x) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def parse_pair(d: dict) -> PairSnapshot | None:
    if d.get("chainId") != "solana":
        return None
    base = d.get("baseToken") or {}
    mint = base.get("address")
    if not mint or mint in QUOTE_MINTS or not d.get("pairCreatedAt"):
        return None
    tx = d.get("txns") or {}
    vol = d.get("volume") or {}
    chg = d.get("priceChange") or {}
    mcap = _f(d.get("marketCap")) or _f(d.get("fdv"))
    return PairSnapshot(
        mint=mint,
        symbol=base.get("symbol") or "?",
        pair_address=d.get("pairAddress") or "",
        dex_id=d.get("dexId") or "",
        price_usd=_f(d.get("priceUsd")),
        mcap_usd=mcap,
        liquidity_usd=_f((d.get("liquidity") or {}).get("usd")),
        vol_m5=_f(vol.get("m5")), vol_h1=_f(vol.get("h1")),
        vol_h6=_f(vol.get("h6")), vol_h24=_f(vol.get("h24")),
        buys_m5=int(_f((tx.get("m5") or {}).get("buys"))),
        sells_m5=int(_f((tx.get("m5") or {}).get("sells"))),
        buys_h1=int(_f((tx.get("h1") or {}).get("buys"))),
        sells_h1=int(_f((tx.get("h1") or {}).get("sells"))),
        chg_m5=_f(chg.get("m5")), chg_h1=_f(chg.get("h1")),
        chg_h6=_f(chg.get("h6")), chg_h24=_f(chg.get("h24")),
        created_at_ms=int(_f(d.get("pairCreatedAt"))),
        url=d.get("url") or "",
    )


class DexScreener:
    def __init__(self, http: Http):
        self.http = http
        self.errors: list[str] = []

    def _get(self, path: str):
        try:
            return self.http.json(BASE + path)
        except HttpError as e:
            self.errors.append(str(e))
            return None

    def seed_mints(self) -> set[str]:
        mints: set[str] = set()
        for path in ("/token-profiles/latest/v1", "/token-boosts/latest/v1", "/token-boosts/top/v1",
                     "/community-takeovers/latest/v1"):
            data = self._get(path)
            for item in data if isinstance(data, list) else []:
                if item.get("chainId") == "solana" and item.get("tokenAddress"):
                    mints.add(item["tokenAddress"])
        for q in ("solana", "pump", "pumpswap", "raydium", "meteora"):
            data = self._get(f"/latest/dex/search?q={q}") or {}
            for p in data.get("pairs") or []:
                snap = parse_pair(p)
                if snap:
                    mints.add(snap.mint)
        return mints - QUOTE_MINTS

    def pairs_for_mints(self, mints) -> dict[str, PairSnapshot]:
        """Best (deepest-liquidity) Solana pair per mint where the mint is the base token."""
        mints = list(dict.fromkeys(mints))
        best: dict[str, PairSnapshot] = {}
        for i in range(0, len(mints), 30):
            data = self._get("/tokens/v1/solana/" + ",".join(mints[i:i + 30]))
            for p in data if isinstance(data, list) else []:
                snap = parse_pair(p)
                if not snap:
                    continue
                cur = best.get(snap.mint)
                if cur is None or snap.liquidity_usd > cur.liquidity_usd:
                    best[snap.mint] = snap
        return best
