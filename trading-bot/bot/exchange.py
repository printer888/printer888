"""Exchange connection (Binance / Bybit spot) via ccxt."""

from __future__ import annotations

import ccxt

from .config import Settings


def create_exchange(settings: Settings) -> ccxt.Exchange:
    cls = getattr(ccxt, settings.exchange)
    exchange: ccxt.Exchange = cls(
        {
            "apiKey": settings.api_key,
            "secret": settings.api_secret,
            "enableRateLimit": True,
            "options": {"defaultType": "spot"},
        }
    )
    if not settings.is_live:
        if settings.demo_backend == "demo_trading":
            exchange.enable_demo_trading(True)
        else:
            exchange.set_sandbox_mode(True)
    return exchange


class Broker:
    """Thin wrapper so the rest of the bot (and tests) don't touch ccxt directly."""

    def __init__(self, exchange: ccxt.Exchange, quote_currency: str):
        self.ex = exchange
        self.quote = quote_currency
        self._markets_loaded = False

    def _ensure_markets(self) -> None:
        if not self._markets_loaded:
            self.ex.load_markets()
            self._markets_loaded = True

    def resolve_symbol(self, tv_ticker: str) -> str:
        """Turn a TradingView ticker like 'BTCUSDT' or 'BINANCE:BTCUSDT' into 'BTC/USDT'."""
        self._ensure_markets()
        raw = tv_ticker.split(":")[-1].upper().replace("/", "")
        raw = raw.removesuffix(".P")  # TradingView perpetual suffix
        for market in self.ex.markets.values():
            if market.get("spot") and market["id"].upper() == raw:
                return market["symbol"]
        raise ValueError(f"Unknown spot symbol on {self.ex.id}: {tv_ticker}")

    def price(self, symbol: str) -> float:
        ticker = self.ex.fetch_ticker(symbol)
        price = ticker.get("last") or ticker.get("close")
        if not price:
            raise RuntimeError(f"No price available for {symbol}")
        return float(price)

    def free_balance(self, currency: str) -> float:
        balance = self.ex.fetch_balance()
        return float(balance.get(currency, {}).get("free") or 0.0)

    def equity(self, symbols: list[str]) -> float:
        """Total value (quote + traded base coins) in quote currency."""
        balance = self.ex.fetch_balance()
        total = float(balance.get(self.quote, {}).get("total") or 0.0)
        seen = set()
        for symbol in symbols:
            base = symbol.split("/")[0]
            if base in seen:
                continue
            seen.add(base)
            qty = float(balance.get(base, {}).get("total") or 0.0)
            if qty > 0:
                total += qty * self.price(symbol)
        return total

    def min_cost(self, symbol: str) -> float:
        self._ensure_markets()
        limits = self.ex.markets[symbol].get("limits", {})
        return float((limits.get("cost") or {}).get("min") or 0.0)

    def market_buy_cost(self, symbol: str, cost: float) -> dict:
        """Buy `cost` worth of quote currency (e.g. 20 USDT of BTC)."""
        price = self.price(symbol)
        amount = float(self.ex.amount_to_precision(symbol, cost / price))
        if amount <= 0:
            raise ValueError(f"Order size {cost} {self.quote} is too small for {symbol}")
        return self.ex.create_order(symbol, "market", "buy", amount)

    def market_sell_amount(self, symbol: str, amount: float) -> dict:
        amount = float(self.ex.amount_to_precision(symbol, amount))
        if amount <= 0:
            raise ValueError(f"Nothing to sell for {symbol}")
        return self.ex.create_order(symbol, "market", "sell", amount)
