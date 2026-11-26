"""Persistent bot state (daily counters, bot-owned positions) and trade log."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utc_today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


class State:
    def __init__(self, data_dir: Path, mode: str):
        self.dir = Path(data_dir) / mode  # demo and live never share state
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "state.json"
        self.log_path = self.dir / "trades.jsonl"
        self.lock = threading.RLock()
        self.data: dict[str, Any] = {
            "day": None,
            "trades_today": 0,
            "day_start_equity": None,
            "positions": {},  # symbol -> base qty bought by the bot
            "seen_ids": [],
        }
        if self.path.exists():
            self.data.update(json.loads(self.path.read_text()))

    def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2))
        tmp.replace(self.path)

    def roll_day(self, equity_fn) -> None:
        """Reset daily counters at the start of each UTC day."""
        today = utc_today()
        if self.data["day"] != today:
            self.data["day"] = today
            self.data["trades_today"] = 0
            self.data["day_start_equity"] = equity_fn()
            self.save()

    def position(self, symbol: str) -> float:
        return float(self.data["positions"].get(symbol, 0.0))

    def set_position(self, symbol: str, qty: float) -> None:
        if qty <= 1e-12:
            self.data["positions"].pop(symbol, None)
        else:
            self.data["positions"][symbol] = qty

    def seen(self, alert_id: str) -> bool:
        return alert_id in self.data["seen_ids"]

    def remember(self, alert_id: str) -> None:
        self.data["seen_ids"] = (self.data["seen_ids"] + [alert_id])[-500:]

    def log(self, entry: dict) -> None:
        entry = {"time": datetime.now(timezone.utc).isoformat(), **entry}
        with self.log_path.open("a") as f:
            f.write(json.dumps(entry, default=str) + "\n")

    def recent_trades(self, limit: int = 50) -> list[dict]:
        if not self.log_path.exists():
            return []
        lines = self.log_path.read_text().splitlines()[-limit:]
        return [json.loads(line) for line in lines]
