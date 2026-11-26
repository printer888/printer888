import pytest
from fastapi.testclient import TestClient

from bot.config import ConfigError, Settings, load_settings
from bot.main import build_app

SECRET = "test-secret-0123456789"


class FakeBroker:
    """Pretends to be an exchange: BTC at 50,000, ETH at 2,500."""

    def __init__(self, usdt=1000.0):
        self.quote = "USDT"
        self.prices = {"BTC/USDT": 50_000.0, "ETH/USDT": 2_500.0}
        self.bal = {"USDT": usdt, "BTC": 0.0, "ETH": 0.0}
        self.orders = []

    def resolve_symbol(self, tv):
        raw = tv.split(":")[-1].upper().replace("/", "").removesuffix(".P")
        for s in self.prices:
            if s.replace("/", "") == raw:
                return s
        raise ValueError(tv)

    def price(self, s):
        return self.prices[s]

    def free_balance(self, c):
        return self.bal.get(c, 0.0)

    def equity(self, symbols):
        return self.bal["USDT"] + sum(self.bal[s.split("/")[0]] * self.prices[s] for s in symbols)

    def min_cost(self, s):
        return 5.0

    def market_buy_cost(self, s, cost):
        qty = cost / self.prices[s]
        self.bal["USDT"] -= cost
        self.bal[s.split("/")[0]] += qty
        self.orders.append(("buy", s, qty))
        return {"id": str(len(self.orders)), "filled": qty, "average": self.prices[s], "cost": cost}

    def market_sell_amount(self, s, qty):
        self.bal[s.split("/")[0]] -= qty
        self.bal["USDT"] += qty * self.prices[s]
        self.orders.append(("sell", s, qty))
        return {"id": str(len(self.orders)), "filled": qty, "average": self.prices[s]}


def make(tmp_path, broker=None, **overrides):
    settings = Settings(
        exchange="binance", mode="demo", api_key="k", api_secret="s", demo_backend="testnet",
        webhook_secret=SECRET, allowed_symbols={"BTCUSDT", "ETHUSDT"}, data_dir=tmp_path,
        default_order_usdt=20, max_order_usdt=50, max_trades_per_day=10, max_daily_loss_pct=5,
    )
    for k, v in overrides.items():
        setattr(settings, k, v)
    broker = broker or FakeBroker()
    return TestClient(build_app(settings, broker)), broker


def send(client, **body):
    return client.post("/webhook", json={"secret": SECRET, **body})


def test_rejects_wrong_secret(tmp_path):
    client, broker = make(tmp_path)
    r = client.post("/webhook", json={"secret": "nope", "symbol": "BTCUSDT", "action": "buy"})
    assert r.status_code == 401
    assert broker.orders == []


def test_buy_then_close(tmp_path):
    client, broker = make(tmp_path)
    r = send(client, symbol="BINANCE:BTCUSDT", action="buy", usdt=25)
    assert r.json()["ok"] and r.json()["side"] == "buy"
    r = send(client, symbol="BTCUSDT", action="close")
    assert r.json()["ok"] and r.json()["side"] == "sell"
    assert broker.bal["BTC"] == pytest.approx(0)
    assert broker.bal["USDT"] == pytest.approx(1000)


def test_never_sells_coins_bot_did_not_buy(tmp_path):
    fake = FakeBroker()
    fake.bal["BTC"] = 1.0  # user's own BTC
    client, broker = make(tmp_path, broker=fake)
    r = send(client, symbol="BTCUSDT", action="sell")
    assert r.json()["ok"] is False
    send(client, symbol="BTCUSDT", action="buy", usdt=50)  # bot buys 0.001
    send(client, symbol="BTCUSDT", action="close")
    assert broker.bal["BTC"] == pytest.approx(1.0)


def test_partial_sell(tmp_path):
    client, broker = make(tmp_path)
    send(client, symbol="ETHUSDT", action="buy", usdt=50)
    send(client, symbol="ETHUSDT", action="sell", percent=50)
    assert broker.bal["ETH"] == pytest.approx(0.01)


def test_max_order_size(tmp_path):
    client, broker = make(tmp_path)
    r = send(client, symbol="BTCUSDT", action="buy", usdt=500)
    assert "MAX_ORDER_USDT" in r.json()["rejected"]
    assert broker.orders == []


def test_symbol_whitelist(tmp_path):
    client, broker = make(tmp_path)
    r = send(client, symbol="DOGEUSDT", action="buy")
    assert "ALLOWED_SYMBOLS" in r.json()["rejected"]


def test_max_trades_per_day(tmp_path):
    client, broker = make(tmp_path, max_trades_per_day=2)
    send(client, symbol="BTCUSDT", action="buy")
    send(client, symbol="BTCUSDT", action="buy")
    r = send(client, symbol="BTCUSDT", action="buy")
    assert "MAX_TRADES_PER_DAY" in r.json()["rejected"]
    assert len(broker.orders) == 2


def test_daily_loss_limit_blocks_buys_but_allows_selling(tmp_path):
    client, broker = make(tmp_path)
    send(client, symbol="BTCUSDT", action="buy", usdt=50)
    broker.bal["USDT"] -= 100  # simulate losing 10% of equity
    r = send(client, symbol="BTCUSDT", action="buy")
    assert "Daily loss limit" in r.json()["rejected"]
    r = send(client, symbol="BTCUSDT", action="close")
    assert r.json()["ok"]


def test_paused(tmp_path):
    client, broker = make(tmp_path, paused=True)
    r = send(client, symbol="BTCUSDT", action="buy")
    assert "paused" in r.json()["rejected"]


def test_duplicate_alert_id(tmp_path):
    client, broker = make(tmp_path)
    send(client, symbol="BTCUSDT", action="buy", id="abc")
    r = send(client, symbol="BTCUSDT", action="buy", id="abc")
    assert "Duplicate" in r.json()["rejected"]
    assert len(broker.orders) == 1


def test_bad_payload(tmp_path):
    client, _ = make(tmp_path)
    assert send(client, symbol="BTCUSDT", action="moon").status_code == 400
    assert client.post("/webhook", content=b"not json").status_code == 400


def test_status_requires_secret(tmp_path):
    client, _ = make(tmp_path)
    assert client.get("/status").status_code == 401
    assert client.get("/status", headers={"X-Bot-Secret": SECRET}).json()["mode"] == "demo"


def test_live_mode_requires_confirmation(monkeypatch):
    for k, v in {
        "EXCHANGE": "binance", "MODE": "live", "LIVE_API_KEY": "k", "LIVE_API_SECRET": "s",
        "WEBHOOK_SECRET": SECRET, "ALLOWED_SYMBOLS": "BTCUSDT", "LIVE_CONFIRM": "",
    }.items():
        monkeypatch.setenv(k, v)
    with pytest.raises(ConfigError, match="REAL MONEY"):
        load_settings(env_file=None)
    monkeypatch.setenv("LIVE_CONFIRM", "I_UNDERSTAND_REAL_MONEY")
    assert load_settings(env_file=None).is_live


def test_demo_and_live_use_separate_keys(monkeypatch):
    for k, v in {
        "EXCHANGE": "bybit", "MODE": "demo", "DEMO_API_KEY": "demo-k", "DEMO_API_SECRET": "demo-s",
        "LIVE_API_KEY": "live-k", "LIVE_API_SECRET": "live-s",
        "WEBHOOK_SECRET": SECRET, "ALLOWED_SYMBOLS": "BTCUSDT",
    }.items():
        monkeypatch.setenv(k, v)
    assert load_settings(env_file=None).api_key == "demo-k"
