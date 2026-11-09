"""Executor (paper): sizes at most 8% of equity, fills only Risk-approved orders, models fees + price impact."""
from __future__ import annotations

import time
import uuid

from ..config import Config
from ..models import Kill, OrderTicket, PairSnapshot, Position, RiskApproved, ScoredCandidate


def price_impact(usd: float, liquidity_usd: float) -> float:
    """Constant-product approximation: trading x into a pool whose quote side is liq/2."""
    if liquidity_usd <= 0:
        return 0.99
    return min(usd / (liquidity_usd / 2), 0.99)


class PaperExecutor:
    def __init__(self, cfg: Config, logger):
        self.cfg, self.logger = cfg, logger
        self.cash = float(logger.get_state("cash", cfg.starting_equity_usd))
        self.positions: dict[str, Position] = {p.mint: p for p in logger.load_positions("open")}

    def equity(self) -> float:
        return self.cash + sum(p.market_value for p in self.positions.values())

    def holds(self, mint: str) -> bool:
        return mint in self.positions

    def propose(self, sc: ScoredCandidate) -> OrderTicket | Kill:
        if not isinstance(sc, ScoredCandidate):
            raise TypeError("Executor only sizes Analyst-scored candidates")
        p = sc.pair
        eq = self.equity()
        cap_pct = eq * self.cfg.max_position_pct / 100
        cap_impact = self.cfg.max_price_impact_pct / 100 * p.liquidity_usd / 2
        size = min(cap_pct, cap_impact, self.cash)
        if size < self.cfg.min_order_usd:
            return Kill("executor", p.mint, p.symbol, p.pair_address,
                        (f"order ${size:.2f} below minimum ${self.cfg.min_order_usd:.2f}",),
                        {"equity": eq, "cash": self.cash})
        fill = p.price_usd * (1 + price_impact(size, p.liquidity_usd))
        return OrderTicket(uuid.uuid4().hex[:12], sc, round(size, 2), p.price_usd, fill, eq)

    def execute(self, approved: RiskApproved, risk) -> Position:
        if not isinstance(approved, RiskApproved):
            raise TypeError("Executor only fills RiskApproved orders")
        if not risk.verify(approved):
            raise PermissionError("refusing to fill an order Risk did not approve")
        t = approved.ticket
        p = t.scored.pair
        if not 0 < approved.stop_price < t.expected_fill:
            raise PermissionError("approved order has no valid stop")
        qty = t.size_usd * (1 - self.cfg.swap_fee_pct / 100) / t.expected_fill
        self.cash -= t.size_usd
        pos = Position(None, p.mint, p.symbol, p.pair_address, time.time(), t.expected_fill, qty, t.size_usd,
                       approved.stop_price, t.expected_fill, False, p.liquidity_usd, t.scored.score,
                       last_price=p.price_usd, dev_address=t.scored.safety.dev_address)
        self.logger.save_position(pos)
        self.positions[p.mint] = pos
        self._persist()
        self.logger.trade("ENTRY", pos, ticket=t.ticket_id, approval=approved.approval_id,
                          components=t.scored.components)
        return pos

    def close(self, pos: Position, snap: PairSnapshot | None, reason: str) -> Position:
        price = snap.price_usd if snap else pos.last_price
        liq = snap.liquidity_usd if snap else pos.entry_liquidity
        gross = pos.qty * price
        proceeds = gross * (1 - price_impact(gross, liq)) * (1 - self.cfg.swap_fee_pct / 100)
        pos.status, pos.exit_ts, pos.exit_price = "closed", time.time(), price
        pos.proceeds_usd, pos.exit_reason, pos.last_price = proceeds, reason, price
        self.cash += proceeds
        self.positions.pop(pos.mint, None)
        self.logger.save_position(pos)
        self._persist()
        self.logger.trade("EXIT", pos)
        return pos

    def _persist(self) -> None:
        self.logger.set_state("cash", self.cash)
