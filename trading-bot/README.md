# TradingView → Binance / Bybit trading bot

Your TradingView alerts place **spot** orders on Binance or Bybit, using either a
**demo** (testnet) account or a **live** (real-money) account.

```
TradingView alert ──webhook──▶  this bot  ──API──▶  Binance / Bybit
                                 ├─ MODE=demo → testnet / demo trading (fake money)
                                 └─ MODE=live → your real account
```

> ⚠️ **Real money warning.** Trading bots can and do lose money. This bot only follows
> your TradingView signals. If the strategy is bad, it will lose money faster. Run it in
> demo mode for several weeks first, start live trading with small amounts, and never risk
> money you can't afford to lose. You alone are responsible for any trades it makes.

## Safety features

| Feature | Setting |
|---|---|
| Starts in demo mode; live mode needs an extra confirmation phrase | `MODE`, `LIVE_CONFIRM` |
| Separate API keys for demo and live, plus separate logs and state | `DEMO_*` / `LIVE_*` |
| Secret token in every alert, so strangers can't trigger trades | `WEBHOOK_SECRET` |
| Only the coins you list can be traded | `ALLOWED_SYMBOLS` |
| Hard cap on order size | `MAX_ORDER_USDT` |
| Max orders per day | `MAX_TRADES_PER_DAY` |
| Blocks buys for the rest of the day after a % drop in equity | `MAX_DAILY_LOSS_PCT` |
| Kill switch | `PAUSED=true` |
| Only sells coins **the bot** bought, never coins you already hold | automatic |
| Ignores duplicate alerts | `id` field in alert |
| Every trade and refusal is logged | `data/<mode>/trades.jsonl` |

---

## Setup

### 1. Get DEMO API keys (free, fake money)

* **Binance:** go to <https://testnet.binance.vision>, log in with GitHub, then click
  *Generate HMAC_SHA256 Key*. The account comes with test funds.
* **Bybit:** sign up at <https://testnet.bybit.com>, open *API Management*, and create a key
  with trade permission. Request test coins from the faucet/assets page.

(Alternatively, use the *Demo Trading* mode inside your normal Binance or Bybit account, and
set `DEMO_BACKEND=demo_trading`.)

### 2. Get LIVE API keys (only when you're ready)

On binance.com or bybit.com, create an API key with:
* ✅ Spot trading **enabled**
* ❌ Withdrawals **disabled** (important!)
* 🔒 IP restriction set to your server's IP, if possible

### 3. Configure

```bash
cd trading-bot
cp .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(32))"   # use this as WEBHOOK_SECRET
```
Edit `.env`: set `EXCHANGE`, your keys, and your limits. Keep `MODE=demo`.

### 4. Run it

```bash
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn bot.main:app --host 0.0.0.0 --port 8000
```

Send a test buy to the demo account yourself (replace the secret):
```bash
curl -X POST http://localhost:8000/webhook -H "Content-Type: application/json" \
  -d '{"secret":"YOUR_SECRET","symbol":"BTCUSDT","action":"buy","usdt":20}'
```
Check the testnet website to confirm the order went through, then close it:
```bash
curl -X POST http://localhost:8000/webhook -H "Content-Type: application/json" \
  -d '{"secret":"YOUR_SECRET","symbol":"BTCUSDT","action":"close"}'
```
See the bot's status:
```bash
curl http://localhost:8000/status -H "X-Bot-Secret: YOUR_SECRET"
```

### 5. Put it online

TradingView can only send webhooks to a public URL on port 80 or 443 (HTTPS). Options:
* **Quick test:** `ngrok http 8000` gives you a temporary `https://…ngrok…` URL.
* **24/7:** a small VPS (Hetzner, DigitalOcean, AWS Lightsail…) or a host like
  Railway or Render. A `Dockerfile` is included:
  ```bash
  docker build -t tv-bot .
  docker run -d --restart unless-stopped --env-file .env -v $PWD/data:/app/data -p 8000:8000 tv-bot
  ```
  Put HTTPS in front of it (e.g. Caddy: `caddy reverse-proxy --from your.domain --to :8000`).

Your webhook URL is `https://your-address/webhook`.

### 6. Connect TradingView

Webhooks need a paid TradingView plan.

1. Open your chart, use the **same symbol as your exchange** (e.g. `BINANCE:BTCUSDT`), and add
   your strategy.
2. Click **Alert** (⏰). For *Condition*, choose your strategy ("order fills only" is fine).
3. In the **Notifications** tab, tick **Webhook URL** and paste `https://your-address/webhook`.
4. In **Message**, paste the contents of [`tradingview/alert_message.json`](tradingview/alert_message.json)
   and put your secret in it:
   ```json
   {
     "secret": "YOUR_SECRET",
     "symbol": "{{ticker}}",
     "action": "{{strategy.order.action}}",
     "usdt": 20,
     "id": "{{ticker}}-{{timenow}}-{{strategy.order.action}}"
   }
   ```
   TradingView fills in `{{ticker}}` and `{{strategy.order.action}}` (buy or sell) automatically.

For plain indicator or price alerts (not a strategy), see
[`tradingview/manual_alerts.md`](tradingview/manual_alerts.md).

### 7. Switch to real money

When you've tested in demo for a good while:
1. Put your live keys in `LIVE_API_KEY` / `LIVE_API_SECRET`.
2. Set `MODE=live` and `LIVE_CONFIRM=I_UNDERSTAND_REAL_MONEY`.
3. Start with a small `MAX_ORDER_USDT`, then restart the bot.
   The log will say `LIVE - REAL MONEY`.

To switch back to demo, set `MODE=demo` and restart. Demo and live keep separate trade logs
and positions (`data/demo/`, `data/live/`).

---

## Alert message reference

| Field | Required | Meaning |
|---|---|---|
| `secret` | yes | Must match `WEBHOOK_SECRET` |
| `symbol` | yes | e.g. `BTCUSDT` or `{{ticker}}` |
| `action` | yes | `buy`, `sell`, or `close` (sell everything the bot bought) |
| `usdt` | no | Buy size in USDT (default `DEFAULT_ORDER_USDT`, capped by `MAX_ORDER_USDT`) |
| `percent` | no | For `sell`: % of the bot's position to sell (default 100) |
| `id` | no | Unique id; repeated ids are ignored |

## Limitations

* **Spot only.** No leverage and no short selling. A `sell` alert with no open bot
  position is ignored.
* Market orders only. You may pay a little slippage and fees.
* Daily-loss equity counts USDT plus your balance of the allowed coins, valued at
  current prices.
* If you trade the same coin by hand, the bot doesn't know about it. It only tracks
  what it bought.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```
