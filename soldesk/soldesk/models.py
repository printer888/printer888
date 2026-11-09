"""Typed hand-off objects. Each agent accepts exactly one input type and emits the next
type or a Kill. Nothing skips a stage: Executor only fills a RiskApproved order."""
from __future__ import annotations

import time
from dataclasses import dataclass, field


@dataclass(frozen=True)
class PairSnapshot:
    mint: str
    symbol: str
    pair_address: str
    dex_id: str
    price_usd: float
    mcap_usd: float
    liquidity_usd: float
    vol_m5: float
    vol_h1: float
    vol_h6: float
    vol_h24: float
    buys_m5: int
    sells_m5: int
    buys_h1: int
    sells_h1: int
    chg_m5: float
    chg_h1: float
    chg_h6: float
    chg_h24: float
    created_at_ms: int
    url: str = ""

    def age_hours(self, now: float | None = None) -> float:
        now = time.time() if now is None else now
        return (now * 1000 - self.created_at_ms) / 3_600_000


@dataclass(frozen=True)
class Kill:
    stage: str                 # scout | filter | analyst | executor | risk
    mint: str
    symbol: str
    pair_address: str
    reasons: tuple[str, ...]
    metrics: dict = field(default_factory=dict)
    permanent: bool = False    # permanent kills are never re-evaluated
    ts: float = field(default_factory=time.time)


# ---- stage outputs -------------------------------------------------------

@dataclass(frozen=True)
class Candidate:                       # Scout -> Filter
    pair: PairSnapshot


@dataclass(frozen=True)
class SafetyReport:
    mint_authority: str | None
    freeze_authority: str | None
    lp_locked_pct: float | None
    top10_pct: float | None
    dev_address: str | None
    dev_pct: float | None
    dev_past_rugs: bool
    bundled_pct: float | None
    total_holders: int | None
    holder_owners: tuple[str, ...] = ()


@dataclass(frozen=True)
class FilteredCandidate:               # Filter -> Analyst
    pair: PairSnapshot
    safety: SafetyReport


@dataclass(frozen=True)
class ScoredCandidate:                 # Analyst -> Executor
    pair: PairSnapshot
    safety: SafetyReport
    score: float
    components: dict
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class OrderTicket:                     # Executor (proposal) -> Risk
    ticket_id: str
    scored: ScoredCandidate
    size_usd: float
    ref_price: float
    expected_fill: float
    equity_usd: float


@dataclass(frozen=True)
class RiskApproved:                    # Risk -> Executor (fill)
    ticket: OrderTicket
    stop_price: float
    approval_id: str


@dataclass
class Position:
    id: int | None
    mint: str
    symbol: str
    pair_address: str
    entry_ts: float
    entry_price: float
    qty: float
    cost_usd: float
    stop_price: float
    peak_price: float
    trail_active: bool
    entry_liquidity: float
    score: float
    last_price: float
    dev_address: str | None = None
    status: str = "open"
    exit_ts: float | None = None
    exit_price: float | None = None
    proceeds_usd: float | None = None
    exit_reason: str | None = None

    @property
    def market_value(self) -> float:
        return self.qty * self.last_price

    @property
    def pnl_usd(self) -> float | None:
        return None if self.proceeds_usd is None else self.proceeds_usd - self.cost_usd
