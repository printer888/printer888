"""Turns a TradingView alert into an order, after applying risk checks."""

from __future__ import annotations

from dataclasses import dataclass

from .config import Settings
from .exchange import Broker
from .state import State


class Rejected(Exception):
    """Alert was valid but the bot refused to trade (risk rule, nothing to sell, ...)."""


@dataclass
class Alert:
    symbol: str
    action: str  # buy | sell | close
    usdt: float | None = None
    percent: float = 100.0
    id: str | None = None

    @classmethod
    def from_payload(cls, payload: dict) -> "Alert":
        action = str(payload.get("action", "")).strip().lower()
        aliases = {"long": "buy", "short": "sell", "exit": "close", "flat": "close"}
        action = aliases.get(action, action)
        if action not in ("buy", "sell", "close"):
            raise ValueError(f"action must be buy, sell or close, got {payload.get('action')!r}")
        symbol = str(payload.get("symbol", "")).strip()
        if not symbol:
            raise ValueError("symbol is required")
        usdt = payload.get("usdt")
        percent = payload.get("percent", 100)
        try:
            usdt = float(usdt) if usdt not in (None, "") else None
            percent = float(percent) if percent not in (None, "") else 100.0
        except (TypeError, ValueError) as exc:
            raise ValueError("usdt and percent must be numbers") from exc
        if usdt is not None and usdt <= 0:
            raise ValueError("usdt must be positive")
        if not 0 < percent <= 100:
            raise ValueError("percent must be between 0 and 100")
        alert_id = payload.get("id")
        return cls(symbol, action, usdt, percent, str(alert_id) if alert_id else None)


class Trader:
    def __init__(self, settings: Settings, broker: Broker, state: State):
        self.s = settings
        self.broker = broker
        self.state = state

    def _tv_key(self, ticker: str) -> str:
        return ticker.split(":")[-1].upper().replace("/", "").removesuffix(".P")

    def _allowed_symbols(self) -> list[str]:
        return [self.broker.resolve_symbol(s) for s in sorted(self.s.allowed_symbols)]

    def handle(self, alert: Alert) -> dict:
        with self.state.lock:
            if self.s.paused:
                raise Rejected("Trading is paused (PAUSED=true)")
            if alert.id and self.state.seen(alert.id):
                raise Rejected(f"Duplicate alert id {alert.id}, ignored")
            if self._tv_key(alert.symbol) not in self.s.allowed_symbols:
                raise Rejected(f"{alert.symbol} is not in ALLOWED_SYMBOLS")

            symbol = self.broker.resolve_symbol(alert.symbol)
            self.state.roll_day(lambda: self.broker.equity(self._allowed_symbols()))

            if self.state.data["trades_today"] >= self.s.max_trades_per_day:
                raise Rejected(f"MAX_TRADES_PER_DAY ({self.s.max_trades_per_day}) reached")

            if alert.action == "buy":
                result = self._buy(symbol, alert)
            else:
                pct = 100.0 if alert.action == "close" else alert.percent
                result = self._sell(symbol, pct)

            self.state.data["trades_today"] += 1
            if alert.id:
                self.state.remember(alert.id)
            self.state.save()
            self.state.log({"mode": self.s.mode, "exchange": self.s.exchange, **result})
            return result

    def _check_daily_loss(self) -> None:
        start = self.state.data.get("day_start_equity")
        if not start:
            return
        now = self.broker.equity(self._allowed_symbols())
        drop_pct = (start - now) / start * 100
        if drop_pct >= self.s.max_daily_loss_pct:
            raise Rejected(
                f"Daily loss limit hit: equity down {drop_pct:.2f}% today "
                f"(limit {self.s.max_daily_loss_pct}%). Buys blocked until tomorrow (UTC)."
            )

    def _buy(self, symbol: str, alert: Alert) -> dict:
        self._check_daily_loss()
        cost = alert.usdt if alert.usdt is not None else self.s.default_order_usdt
        if cost > self.s.max_order_usdt:
            raise Rejected(f"Order {cost} {self.s.quote_currency} exceeds MAX_ORDER_USDT ({self.s.max_order_usdt})")
        free = self.broker.free_balance(self.s.quote_currency)
        if free < cost:
            raise Rejected(f"Not enough {self.s.quote_currency}: have {free:.2f}, need {cost:.2f}")
        min_cost = self.broker.min_cost(symbol)
        if min_cost and cost < min_cost:
            raise Rejected(f"Order {cost} is below the exchange minimum of {min_cost} for {symbol}")

        order = self.broker.market_buy_cost(symbol, cost)
        filled = float(order.get("filled") or order.get("amount") or 0.0)
        self.state.set_position(symbol, self.state.position(symbol) + filled)
        return self._summary("buy", symbol, order, filled)

    def _sell(self, symbol: str, percent: float) -> dict:
        # Only sell what the BOT bought, never coins you already held.
        owned = self.state.position(symbol)
        if owned <= 0:
            raise Rejected(f"Bot has no open {symbol} position to sell")
        base = symbol.split("/")[0]
        qty = min(owned * percent / 100.0, self.broker.free_balance(base))
        order = self.broker.market_sell_amount(symbol, qty)
        filled = float(order.get("filled") or order.get("amount") or qty)
        remaining = owned - filled
        if percent >= 100:
            remaining = 0.0
        self.state.set_position(symbol, remaining)
        return self._summary("sell", symbol, order, filled)

    @staticmethod
    def _summary(side: str, symbol: str, order: dict, filled: float) -> dict:
        return {
            "side": side,
            "symbol": symbol,
            "order_id": order.get("id"),
            "filled": filled,
            "avg_price": order.get("average") or order.get("price"),
            "cost": order.get("cost"),
            "status": order.get("status"),
        }
