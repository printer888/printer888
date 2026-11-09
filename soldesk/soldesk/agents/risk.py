"""Risk: gates every entry (stop set BEFORE the fill) and manages exits (-6% stop, trail after +12%)."""
from __future__ import annotations

import time
import uuid
from datetime import datetime, timezone

from ..config import Config
from ..models import Kill, OrderTicket, PairSnapshot, Position, RiskApproved


class Risk:
    def __init__(self, cfg: Config, logger):
        self.cfg, self.logger = cfg, logger
        self._approved: set[str] = set()

    # --- entry gate ------------------------------------------------------
    def roll_day(self, equity: float) -> None:
        today = datetime.now(timezone.utc).date().isoformat()
        if self.logger.get_state("day") != today:
            self.logger.set_state("day", today)
            self.logger.set_state("day_start_equity", equity)
            self.logger.set_state("halted", False)

    def halted(self, equity: float) -> bool:
        start = self.logger.get_state("day_start_equity", equity)
        if self.logger.get_state("halted", False):
            return True
        if start and equity < start * (1 - self.cfg.max_daily_loss_pct / 100):
            self.logger.set_state("halted", True)
            self.logger.log.warning("RISK HALT: equity $%.2f down >%.0f%% on the day", equity, self.cfg.max_daily_loss_pct)
            return True
        return False

    def approve(self, t: OrderTicket, executor) -> RiskApproved | Kill:
        if not isinstance(t, OrderTicket):
            raise TypeError("Risk only approves Executor OrderTickets")
        p = t.scored.pair
        eq = executor.equity()
        reasons = []
        if self.halted(eq):
            reasons.append(f"daily loss limit {self.cfg.max_daily_loss_pct:.0f}% hit: entries halted")
        if len(executor.positions) >= self.cfg.max_open_positions:
            reasons.append(f"max open positions ({self.cfg.max_open_positions})")
        if executor.holds(p.mint):
            reasons.append("already holding")
        if t.size_usd > eq * self.cfg.max_position_pct / 100 + 1e-6:
            reasons.append(f"size ${t.size_usd:.2f} exceeds {self.cfg.max_position_pct:.0f}% of equity")
        if t.size_usd > executor.cash + 1e-6:
            reasons.append("insufficient cash")
        if reasons:
            return Kill("risk", p.mint, p.symbol, p.pair_address, tuple(reasons),
                        {"size": t.size_usd, "equity": eq, "open": len(executor.positions)})
        stop = t.expected_fill * (1 - self.cfg.stop_loss_pct / 100)
        aid = uuid.uuid4().hex[:12]
        self._approved.add(aid)
        return RiskApproved(t, stop, aid)

    def verify(self, a: RiskApproved) -> bool:
        if a.approval_id in self._approved:
            self._approved.discard(a.approval_id)   # single use
            return True
        return False

    # --- position management --------------------------------------------
    def check(self, pos: Position, snap: PairSnapshot | None) -> str | None:
        """Update peak/stop from a fresh snapshot; return an exit reason or None."""
        if snap is None or snap.price_usd <= 0:
            return None
        price = snap.price_usd
        pos.last_price = price
        pos.peak_price = max(pos.peak_price, price)
        if not pos.trail_active and pos.peak_price >= pos.entry_price * (1 + self.cfg.trail_activate_pct / 100):
            pos.trail_active = True
            self.logger.log.info("TRAIL %-10s armed at peak %.8g (+%.1f%%)", pos.symbol, pos.peak_price,
                                 100 * (pos.peak_price / pos.entry_price - 1))
        if pos.trail_active:
            pos.stop_price = max(pos.stop_price, pos.peak_price * (1 - self.cfg.trail_distance_pct / 100))
        if price <= pos.stop_price:
            return "trailing_stop" if pos.trail_active else "stop_loss"
        if snap.liquidity_usd < pos.entry_liquidity * (1 - self.cfg.liquidity_exit_drop_pct / 100):
            return "liquidity_collapse"
        return None
