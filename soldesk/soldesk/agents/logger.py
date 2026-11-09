"""Logger agent: the desk's memory. Every kill, score, fill and exit goes to SQLite + JSONL."""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
from dataclasses import asdict

from ..models import Kill, Position, ScoredCandidate

SCHEMA = """
CREATE TABLE IF NOT EXISTS kills(id INTEGER PRIMARY KEY, ts REAL, stage TEXT, mint TEXT, symbol TEXT,
  pair TEXT, reasons TEXT, metrics TEXT, permanent INTEGER);
CREATE TABLE IF NOT EXISTS scores(id INTEGER PRIMARY KEY, ts REAL, mint TEXT, symbol TEXT, score REAL,
  components TEXT, passed INTEGER);
CREATE TABLE IF NOT EXISTS positions(id INTEGER PRIMARY KEY, mint TEXT, symbol TEXT, pair TEXT,
  entry_ts REAL, entry_price REAL, qty REAL, cost_usd REAL, stop_price REAL, peak_price REAL,
  trail_active INTEGER, entry_liquidity REAL, score REAL, last_price REAL, dev_address TEXT, status TEXT,
  exit_ts REAL, exit_price REAL, proceeds_usd REAL, exit_reason TEXT);
CREATE TABLE IF NOT EXISTS holder_snapshots(mint TEXT, ts REAL, holders INTEGER);
CREATE TABLE IF NOT EXISTS evaluated(mint TEXT PRIMARY KEY, ts REAL, permanent INTEGER);
CREATE TABLE IF NOT EXISTS rugged_devs(dev TEXT PRIMARY KEY, ts REAL, mint TEXT);
CREATE TABLE IF NOT EXISTS state(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, ts REAL, kind TEXT, data TEXT);
"""


class Logger:
    def __init__(self, data_dir: str, quiet_stages: tuple[str, ...] = ("scout",)):
        os.makedirs(data_dir, exist_ok=True)
        self.db = sqlite3.connect(os.path.join(data_dir, "desk.sqlite3"))
        self.db.executescript(SCHEMA)
        self.kill_file = open(os.path.join(data_dir, "kills.jsonl"), "a", buffering=1)
        self.trade_file = open(os.path.join(data_dir, "trades.jsonl"), "a", buffering=1)
        self.quiet = quiet_stages
        self.log = logging.getLogger("desk")

    # --- kills -----------------------------------------------------------
    def kill(self, k: Kill) -> None:
        self.db.execute("INSERT INTO kills(ts,stage,mint,symbol,pair,reasons,metrics,permanent) VALUES(?,?,?,?,?,?,?,?)",
                        (k.ts, k.stage, k.mint, k.symbol, k.pair_address, json.dumps(list(k.reasons)),
                         json.dumps(k.metrics, default=str), int(k.permanent)))
        self.mark_evaluated(k.mint, k.permanent)
        self.kill_file.write(json.dumps(asdict(k), default=str) + "\n")
        if k.stage not in self.quiet:
            self.log.info("KILL  [%s] %-10s %s | %s", k.stage, k.symbol, k.mint[:8], "; ".join(k.reasons))

    def mark_evaluated(self, mint: str, permanent: bool = False) -> None:
        self.db.execute("INSERT INTO evaluated(mint,ts,permanent) VALUES(?,?,?) ON CONFLICT(mint) DO UPDATE "
                        "SET ts=excluded.ts, permanent=MAX(permanent, excluded.permanent)",
                        (mint, time.time(), int(permanent)))
        self.db.commit()

    def in_cooldown(self, mint: str, cooldown_sec: float) -> bool:
        row = self.db.execute("SELECT ts, permanent FROM evaluated WHERE mint=?", (mint,)).fetchone()
        return bool(row) and (bool(row[1]) or time.time() - row[0] < cooldown_sec)

    # --- analyst ---------------------------------------------------------
    def score(self, sc: ScoredCandidate, passed: bool) -> None:
        self.db.execute("INSERT INTO scores(ts,mint,symbol,score,components,passed) VALUES(?,?,?,?,?,?)",
                        (time.time(), sc.pair.mint, sc.pair.symbol, sc.score, json.dumps(sc.components), int(passed)))
        self.db.commit()
        if passed:
            self.log.info("PASS  [analyst] %-10s %s | score %.1f %s", sc.pair.symbol, sc.pair.mint[:8], sc.score,
                          {k: round(v, 2) for k, v in sc.components.items()})

    def holder_snapshot(self, mint: str, holders: int | None) -> None:
        if holders:
            self.db.execute("INSERT INTO holder_snapshots VALUES(?,?,?)", (mint, time.time(), holders))
            self.db.commit()

    def earliest_holders(self, mint: str, within_sec: float = 3 * 3600):
        return self.db.execute("SELECT ts, holders FROM holder_snapshots WHERE mint=? AND ts>? ORDER BY ts LIMIT 1",
                               (mint, time.time() - within_sec)).fetchone()

    def add_rugged_dev(self, dev: str, mint: str) -> None:
        self.db.execute("INSERT OR IGNORE INTO rugged_devs VALUES(?,?,?)", (dev, time.time(), mint))
        self.db.commit()

    def is_rugged_dev(self, dev: str | None) -> bool:
        return bool(dev) and self.db.execute("SELECT 1 FROM rugged_devs WHERE dev=?", (dev,)).fetchone() is not None

    # --- positions / portfolio ------------------------------------------
    _PCOLS = ("mint", "symbol", "pair_address", "entry_ts", "entry_price", "qty", "cost_usd", "stop_price",
              "peak_price", "trail_active", "entry_liquidity", "score", "last_price", "dev_address", "status", "exit_ts",
              "exit_price", "proceeds_usd", "exit_reason")

    def save_position(self, p: Position) -> Position:
        vals = [getattr(p, c) for c in self._PCOLS]
        cols = [c if c != "pair_address" else "pair" for c in self._PCOLS]
        if p.id is None:
            cur = self.db.execute(f"INSERT INTO positions({','.join(cols)}) VALUES({','.join('?' * len(cols))})", vals)
            p.id = cur.lastrowid
        else:
            self.db.execute(f"UPDATE positions SET {','.join(c + '=?' for c in cols)} WHERE id=?", vals + [p.id])
        self.db.commit()
        return p

    def load_positions(self, status: str = "open") -> list[Position]:
        cols = ["id"] + [c if c != "pair_address" else "pair" for c in self._PCOLS]
        rows = self.db.execute(f"SELECT {','.join(cols)} FROM positions WHERE status=?", (status,)).fetchall()
        out = []
        for r in rows:
            d = dict(zip(["id", *self._PCOLS], r))
            d["trail_active"] = bool(d["trail_active"])
            out.append(Position(**d))
        return out

    def trade(self, kind: str, p: Position, **extra) -> None:
        rec = {"ts": time.time(), "kind": kind, **asdict(p), **extra}
        self.trade_file.write(json.dumps(rec, default=str) + "\n")
        self.event(kind, rec)
        if kind == "ENTRY":
            self.log.info("ENTRY %-10s %s | $%.2f @ %.8g stop %.8g score %.1f", p.symbol, p.mint[:8], p.cost_usd,
                          p.entry_price, p.stop_price, p.score)
        else:
            self.log.info("EXIT  %-10s %s | %s @ %.8g pnl $%.2f (%.1f%%)", p.symbol, p.mint[:8], p.exit_reason,
                          p.exit_price, p.pnl_usd, 100 * p.pnl_usd / p.cost_usd)

    def get_state(self, k: str, default=None):
        row = self.db.execute("SELECT v FROM state WHERE k=?", (k,)).fetchone()
        return json.loads(row[0]) if row else default

    def set_state(self, k: str, v) -> None:
        self.db.execute("INSERT INTO state VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, json.dumps(v)))
        self.db.commit()

    def event(self, kind: str, data) -> None:
        self.db.execute("INSERT INTO events(ts,kind,data) VALUES(?,?,?)", (time.time(), kind, json.dumps(data, default=str)))
        self.db.commit()
