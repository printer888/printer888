# Alert messages for indicator / drawing alerts

Use these when your alert isn't from a Pine *strategy* (e.g. an RSI cross or a price line).
Create one alert for buying and one for selling.

**Buy 20 USDT worth:**
```json
{"secret": "PASTE_YOUR_WEBHOOK_SECRET_HERE", "symbol": "{{ticker}}", "action": "buy", "usdt": 20}
```

**Sell half of what the bot bought:**
```json
{"secret": "PASTE_YOUR_WEBHOOK_SECRET_HERE", "symbol": "{{ticker}}", "action": "sell", "percent": 50}
```

**Close the whole position:**
```json
{"secret": "PASTE_YOUR_WEBHOOK_SECRET_HERE", "symbol": "{{ticker}}", "action": "close"}
```
