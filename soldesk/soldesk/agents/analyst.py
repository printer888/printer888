"""Analyst: 0-100 score from momentum, unique buyers, buy/sell, holder growth, liq/mcap, smart wallets."""
from __future__ import annotations

import os
import time

from ..config import Config
from ..models import FilteredCandidate, Kill, ScoredCandidate

WEIGHTS = {"momentum": 20, "unique_buyers": 20, "buy_sell": 15, "holder_growth": 15, "liq_mcap": 15,
           "smart_wallets": 15}


def lin(x: float, lo: float, hi: float) -> float:
    if hi == lo:
        return 1.0 if x >= hi else 0.0
    return max(0.0, min(1.0, (x - lo) / (hi - lo)))


def load_smart_wallets(path: str) -> set[str]:
    if not path or not os.path.exists(path):
        return set()
    with open(path) as fh:
        return {ln.split("#")[0].strip() for ln in fh if ln.split("#")[0].strip()}


class Analyst:
    def __init__(self, cfg: Config, rpc, logger, smart_wallets: set[str] | None = None):
        self.cfg, self.rpc, self.logger = cfg, rpc, logger
        self.smart = load_smart_wallets(cfg.smart_wallets_file) if smart_wallets is None else smart_wallets

    def run(self, fc: FilteredCandidate, now: float | None = None) -> ScoredCandidate | Kill:
        if not isinstance(fc, FilteredCandidate):
            raise TypeError("Analyst only accepts Filter output")
        now = time.time() if now is None else now
        p, s = fc.pair, fc.safety
        notes: list[str] = []
        trades = self.rpc.sample_trades(p.pair_address, p.mint, self.cfg.trade_sample_size)
        if trades is None:
            notes.append("no on-chain trade sample: unique-buyer score from DexScreener only")

        # Momentum: rising but not parabolic, with accelerating volume.
        h1_band = lin(p.chg_h1, -5, 10) if p.chg_h1 < 10 else (1.0 if p.chg_h1 <= 50 else 1 - lin(p.chg_h1, 50, 80) * 0.6)
        accel = p.vol_h1 / (p.vol_h6 / 6) if p.vol_h6 > 0 else 1.0
        momentum = 0.4 * h1_band + 0.2 * lin(p.chg_m5, -3, 5) + 0.15 * lin(p.chg_h6, -10, 40) + 0.25 * lin(accel, 0.7, 2.0)

        # Unique buyers: breadth + organic ratio (low unique/tx ratio = bot looping).
        if trades and trades["buy_tx"]:
            ub = len(trades["buyers"])
            span_min = max(trades["span_sec"] / 60, 1.0)
            unique_buyers = (0.5 * lin(ub / span_min, 0.5, 5) + 0.3 * lin(ub / trades["buy_tx"], 0.4, 0.9)
                             + 0.2 * lin(p.buys_h1, 100, 1000))
        else:
            unique_buyers = 0.5 * lin(p.buys_h1, 100, 1000)  # capped at half without on-chain proof

        # Buy/sell pressure.
        r_h1 = p.buys_h1 / max(p.sells_h1, 1)
        r_m5 = p.buys_m5 / max(p.sells_m5, 1)
        if trades and (trades["buyers"] or trades["sellers"]):
            r_u = len(trades["buyers"]) / max(len(trades["sellers"]), 1)
            buy_sell = 0.6 * lin(r_h1, 1.0, 2.0) + 0.2 * lin(r_m5, 1.0, 2.5) + 0.2 * lin(r_u, 1.0, 2.0)
        else:
            buy_sell = 0.75 * lin(r_h1, 1.0, 2.0) + 0.25 * lin(r_m5, 1.0, 2.5)

        # Holder growth: lifetime pace + recent growth from our own snapshots.
        holder_growth = 0.0
        if s.total_holders:
            pace = lin(s.total_holders / max(p.age_hours(now), 0.5), 50, 600)
            prev = self.logger.earliest_holders(p.mint)
            if prev and now - prev[0] >= 600 and prev[1]:
                pct_per_h = (s.total_holders - prev[1]) / prev[1] * 100 / ((now - prev[0]) / 3600)
                holder_growth = 0.6 * lin(pct_per_h, 0, 15) + 0.4 * pace
            else:
                holder_growth = pace
            self.logger.holder_snapshot(p.mint, s.total_holders)
        else:
            notes.append("holder count unavailable")

        liq_mcap = lin(p.liquidity_usd / p.mcap_usd if p.mcap_usd else 0, 0.05, 0.20)

        comps = {"momentum": momentum, "unique_buyers": unique_buyers, "buy_sell": buy_sell,
                 "holder_growth": holder_growth, "liq_mcap": liq_mcap}
        weights = dict(WEIGHTS)
        if self.smart:
            pool = set(trades["buyers"]) if trades else set()
            hits = len((pool | set(s.holder_owners)) & self.smart)
            comps["smart_wallets"] = {0: 0.0, 1: 0.6, 2: 0.85}.get(hits, 1.0)
            if hits:
                notes.append(f"{hits} smart wallet(s) in buyers/holders")
        else:
            weights.pop("smart_wallets")
            notes.append("no smart_wallets list: weight redistributed")

        total_w = sum(weights.values())
        score = round(sum(comps[k] * w for k, w in weights.items()) * 100 / total_w, 1)
        sc = ScoredCandidate(p, s, score, comps, tuple(notes))
        passed = score >= self.cfg.min_score
        self.logger.score(sc, passed)
        if not passed:
            return Kill("analyst", p.mint, p.symbol, p.pair_address,
                        (f"score {score:.1f} < {self.cfg.min_score:.0f}",),
                        {"score": score, **{k: round(v, 3) for k, v in comps.items()}, "notes": notes})
        return sc
