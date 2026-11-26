"""Web server that receives TradingView webhook alerts.

Run:  uvicorn bot.main:app --host 0.0.0.0 --port 8000
"""

from __future__ import annotations

import hmac
import json
import logging

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from .config import Settings, load_settings
from .exchange import Broker, create_exchange
from .state import State
from .trader import Alert, Rejected, Trader

log = logging.getLogger("bot")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


def build_app(settings: Settings, broker: Broker) -> FastAPI:
    state = State(settings.data_dir, settings.mode)
    trader = Trader(settings, broker, state)
    app = FastAPI(title="TradingView crypto bot", docs_url=None, redoc_url=None)

    banner = "LIVE - REAL MONEY" if settings.is_live else f"DEMO ({settings.demo_backend})"
    log.warning("Bot started on %s in %s mode", settings.exchange, banner)

    def check_secret(given: str | None) -> None:
        if not given or not hmac.compare_digest(str(given), settings.webhook_secret):
            raise HTTPException(status_code=401, detail="bad secret")

    @app.get("/")
    def health():
        return {"ok": True, "exchange": settings.exchange, "mode": settings.mode}

    @app.post("/webhook")
    async def webhook(request: Request):
        raw = await request.body()
        try:
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                raise ValueError
        except ValueError:
            raise HTTPException(status_code=400, detail="alert message must be a JSON object")

        check_secret(payload.get("secret"))
        try:
            alert = Alert.from_payload(payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        log.info("Alert: %s %s usdt=%s pct=%s", alert.action, alert.symbol, alert.usdt, alert.percent)
        try:
            result = trader.handle(alert)
        except Rejected as exc:
            log.warning("Rejected: %s", exc)
            state.log({"mode": settings.mode, "rejected": str(exc), "alert": alert.__dict__})
            # 200 so TradingView doesn't keep retrying a deliberate refusal
            return JSONResponse({"ok": False, "rejected": str(exc)})
        except Exception as exc:  # exchange / network errors
            log.exception("Order failed")
            state.log({"mode": settings.mode, "error": str(exc), "alert": alert.__dict__})
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=502)

        log.info("Order done: %s", result)
        return {"ok": True, "mode": settings.mode, **result}

    @app.get("/status")
    def status(x_bot_secret: str | None = Header(default=None)):
        check_secret(x_bot_secret)
        return {
            "exchange": settings.exchange,
            "mode": settings.mode,
            "paused": settings.paused,
            "day": state.data["day"],
            "trades_today": state.data["trades_today"],
            "day_start_equity": state.data["day_start_equity"],
            "bot_positions": state.data["positions"],
            "recent": state.recent_trades(20),
        }

    return app


def _create_default_app() -> FastAPI:
    settings = load_settings()
    broker = Broker(create_exchange(settings), settings.quote_currency)
    return build_app(settings, broker)


# Uvicorn entry point. Built lazily so importing the package (e.g. in tests) needs no .env.
def __getattr__(name: str):
    if name == "app":
        global app
        app = _create_default_app()
        return app
    raise AttributeError(name)
