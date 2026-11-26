"""Settings loaded from environment variables / .env file."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

LIVE_CONFIRM_PHRASE = "I_UNDERSTAND_REAL_MONEY"
SUPPORTED_EXCHANGES = ("binance", "bybit")


class ConfigError(RuntimeError):
    pass


def _bool(value: str | None, default: bool = False) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def _float(name: str, default: float) -> float:
    raw = os.getenv(name, "")
    try:
        return float(raw) if raw.strip() else default
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number, got {raw!r}") from exc


@dataclass
class Settings:
    exchange: str
    mode: str  # "demo" or "live"
    api_key: str
    api_secret: str
    demo_backend: str
    webhook_secret: str
    allowed_symbols: set[str] = field(default_factory=set)
    quote_currency: str = "USDT"
    default_order_usdt: float = 20.0
    max_order_usdt: float = 50.0
    max_trades_per_day: int = 10
    max_daily_loss_pct: float = 5.0
    paused: bool = False
    data_dir: Path = Path("./data")

    @property
    def is_live(self) -> bool:
        return self.mode == "live"


def load_settings(env_file: str | None = ".env") -> Settings:
    if env_file:
        load_dotenv(env_file, override=False)

    exchange = os.getenv("EXCHANGE", "binance").strip().lower()
    if exchange not in SUPPORTED_EXCHANGES:
        raise ConfigError(f"EXCHANGE must be one of {SUPPORTED_EXCHANGES}, got {exchange!r}")

    mode = os.getenv("MODE", "demo").strip().lower()
    if mode not in ("demo", "live"):
        raise ConfigError(f"MODE must be 'demo' or 'live', got {mode!r}")

    if mode == "live":
        if os.getenv("LIVE_CONFIRM", "").strip() != LIVE_CONFIRM_PHRASE:
            raise ConfigError(
                "MODE=live trades REAL MONEY. To enable it, set "
                f"LIVE_CONFIRM={LIVE_CONFIRM_PHRASE} in your .env"
            )
        api_key = os.getenv("LIVE_API_KEY", "").strip()
        api_secret = os.getenv("LIVE_API_SECRET", "").strip()
        prefix = "LIVE"
    else:
        api_key = os.getenv("DEMO_API_KEY", "").strip()
        api_secret = os.getenv("DEMO_API_SECRET", "").strip()
        prefix = "DEMO"

    if not api_key or not api_secret:
        raise ConfigError(f"{prefix}_API_KEY and {prefix}_API_SECRET must be set for MODE={mode}")

    demo_backend = os.getenv("DEMO_BACKEND", "testnet").strip().lower()
    if demo_backend not in ("testnet", "demo_trading"):
        raise ConfigError("DEMO_BACKEND must be 'testnet' or 'demo_trading'")

    secret = os.getenv("WEBHOOK_SECRET", "").strip()
    if len(secret) < 16 or secret == "change-me":
        raise ConfigError("WEBHOOK_SECRET must be a random string of at least 16 characters")

    symbols = {
        s.strip().upper().replace("/", "").replace(":", "")
        for s in os.getenv("ALLOWED_SYMBOLS", "").split(",")
        if s.strip()
    }
    if not symbols:
        raise ConfigError("ALLOWED_SYMBOLS must list at least one symbol, e.g. BTCUSDT")

    settings = Settings(
        exchange=exchange,
        mode=mode,
        api_key=api_key,
        api_secret=api_secret,
        demo_backend=demo_backend,
        webhook_secret=secret,
        allowed_symbols=symbols,
        quote_currency=os.getenv("QUOTE_CURRENCY", "USDT").strip().upper(),
        default_order_usdt=_float("DEFAULT_ORDER_USDT", 20.0),
        max_order_usdt=_float("MAX_ORDER_USDT", 50.0),
        max_trades_per_day=int(_float("MAX_TRADES_PER_DAY", 10)),
        max_daily_loss_pct=_float("MAX_DAILY_LOSS_PCT", 5.0),
        paused=_bool(os.getenv("PAUSED")),
        data_dir=Path(os.getenv("DATA_DIR", "./data")),
    )
    if settings.default_order_usdt > settings.max_order_usdt:
        raise ConfigError("DEFAULT_ORDER_USDT cannot be larger than MAX_ORDER_USDT")
    return settings
