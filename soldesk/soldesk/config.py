"""All desk thresholds in one place. Override with a JSON file (see config.example.json)."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, fields


@dataclass
class Config:
    # --- Scout (DexScreener) ---
    min_age_minutes: float = 30.0
    max_age_hours: float = 72.0
    min_mcap_usd: float = 300_000.0
    max_mcap_usd: float = 20_000_000.0
    use_geckoterminal_seeds: bool = True   # extra discovery; all numbers still come from DexScreener

    # --- Filter (hard kills) ---
    min_liquidity_usd: float = 40_000.0
    min_volume_1h_usd: float = 50_000.0
    max_top10_pct: float = 25.0           # excludes pool vaults / known program accounts
    max_dev_pct: float = 3.0
    max_bundled_pct: float = 10.0
    max_change_1h_pct: float = 80.0
    min_lp_locked_pct: float = 95.0       # LP burned or locked
    fail_closed: bool = True              # data we cannot verify == kill

    # --- Analyst ---
    min_score: float = 70.0
    trade_sample_size: int = 50           # recent pool txs pulled from Solana RPC
    smart_wallets_file: str = "smart_wallets.txt"

    # --- Executor ---
    max_position_pct: float = 8.0         # of equity, per trade
    max_price_impact_pct: float = 2.0     # never size into more than this impact
    swap_fee_pct: float = 0.25
    min_order_usd: float = 5.0

    # --- Risk ---
    stop_loss_pct: float = 6.0            # set BEFORE entry
    trail_activate_pct: float = 12.0      # trailing stop arms after +12%
    trail_distance_pct: float = 6.0       # trail distance from peak once armed
    max_open_positions: int = 5
    max_daily_loss_pct: float = 15.0      # halt new entries for the UTC day
    liquidity_exit_drop_pct: float = 50.0 # exit if pool liquidity collapses vs entry

    # --- Desk ---
    mode: str = "paper"
    starting_equity_usd: float = 1_000.0
    scan_interval_sec: int = 60
    monitor_interval_sec: int = 15
    recheck_cooldown_min: float = 20.0    # transient kills get re-evaluated after this
    data_dir: str = "data"
    solana_rpc_url: str = "https://api.mainnet-beta.solana.com"

    @classmethod
    def load(cls, path: str | None = None) -> "Config":
        cfg = cls()
        if path:
            with open(path) as fh:
                raw = json.load(fh)
            known = {f.name for f in fields(cls)}
            unknown = set(raw) - known
            if unknown:
                raise ValueError(f"unknown config keys: {sorted(unknown)}")
            for k, v in raw.items():
                setattr(cfg, k, v)
        if os.environ.get("SOLANA_RPC_URL"):
            cfg.solana_rpc_url = os.environ["SOLANA_RPC_URL"]
        if cfg.mode != "paper":
            raise ValueError("only mode='paper' is implemented; live trading is deliberately not wired up")
        if cfg.max_position_pct > 8.0:
            raise ValueError("max_position_pct may not exceed 8")
        return cfg

    def to_dict(self) -> dict:
        return asdict(self)
