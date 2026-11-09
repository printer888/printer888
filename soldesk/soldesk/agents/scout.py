"""Scout: discover Solana pairs aged 30m-72h with mcap $300k-$20M (DexScreener numbers)."""
from __future__ import annotations

import time

from ..config import Config
from ..models import Candidate, Kill


class Scout:
    def __init__(self, cfg: Config, dex, extra_seeders=()):
        self.cfg, self.dex, self.extra = cfg, dex, list(extra_seeders)

    def run(self, now: float | None = None) -> tuple[list[Candidate], list[Kill]]:
        now = time.time() if now is None else now
        mints = set(self.dex.seed_mints())
        for s in self.extra:
            mints |= set(s.seed_mints())
        pairs = self.dex.pairs_for_mints(sorted(mints))
        cands, kills = [], []
        for p in pairs.values():
            age_h = p.age_hours(now)
            reasons = []
            if age_h * 60 < self.cfg.min_age_minutes:
                reasons.append(f"too young {age_h * 60:.0f}m < {self.cfg.min_age_minutes:.0f}m")
            if age_h > self.cfg.max_age_hours:
                reasons.append(f"too old {age_h:.1f}h > {self.cfg.max_age_hours:.0f}h")
            if not (self.cfg.min_mcap_usd <= p.mcap_usd <= self.cfg.max_mcap_usd):
                reasons.append(f"mcap ${p.mcap_usd:,.0f} outside ${self.cfg.min_mcap_usd:,.0f}-${self.cfg.max_mcap_usd:,.0f}")
            if p.price_usd <= 0:
                reasons.append("no price")
            if reasons:
                # too young is not final: it can age into the window
                kills.append(Kill("scout", p.mint, p.symbol, p.pair_address, tuple(reasons),
                                  {"age_h": round(age_h, 2), "mcap": p.mcap_usd},
                                  permanent=age_h > self.cfg.max_age_hours))
            else:
                cands.append(Candidate(p))
        cands.sort(key=lambda c: c.pair.vol_h1, reverse=True)
        return cands, kills
