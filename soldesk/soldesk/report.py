"""Morning report from the SQLite log."""
from __future__ import annotations

import json
import os
import sqlite3
from collections import Counter


def _bucket(reason: str) -> str:
    for key in ("too young", "too old", "mcap", "liquidity", "1h volume", "already +", "mint authority",
                "freeze authority", "LP", "top10", "dev holds", "past rugs", "bundled", "unverifiable",
                "score", "max open", "daily loss", "below minimum"):
        if key in reason:
            return key
    return reason[:40]


def report(data_dir: str, since_hours: float | None = None) -> str:
    db = sqlite3.connect(os.path.join(data_dir, "desk.sqlite3"))
    where, args = ("WHERE ts > strftime('%s','now') - ?", (since_hours * 3600,)) if since_hours else ("", ())
    out = []
    stages = db.execute(f"SELECT stage, COUNT(*) FROM kills {where} GROUP BY stage", args).fetchall()
    out.append("== Kills by stage ==")
    out += [f"  {s:<9} {n}" for s, n in stages] or ["  (none)"]
    reasons = Counter()
    for (r,) in db.execute(f"SELECT reasons FROM kills {where} AND stage!='scout'" if where else
                           "SELECT reasons FROM kills WHERE stage!='scout'", args):
        for x in json.loads(r):
            reasons[_bucket(x)] += 1
    out.append("== Filter/Analyst/Risk kill reasons ==")
    out += [f"  {k:<22} {n}" for k, n in reasons.most_common()] or ["  (none)"]
    sc = db.execute("SELECT COUNT(*), SUM(passed), AVG(score), MAX(score) FROM scores").fetchone()
    out.append(f"== Analyst == scored {sc[0]} | passed {sc[1] or 0} | avg {sc[2] or 0:.1f} | max {sc[3] or 0:.1f}")
    closed = db.execute("SELECT symbol, cost_usd, proceeds_usd, exit_reason, score FROM positions WHERE status='closed'").fetchall()
    open_ = db.execute("SELECT symbol, cost_usd, qty*last_price, stop_price, trail_active FROM positions WHERE status='open'").fetchall()
    pnl = [p - c for _, c, p, _, _ in closed]
    wins = sum(1 for x in pnl if x > 0)
    out.append(f"== Trades == closed {len(closed)} | wins {wins} | realized ${sum(pnl):+.2f}"
               + (f" | win rate {100 * wins / len(closed):.0f}%" if closed else ""))
    for sym, c, p, why, s in closed:
        out.append(f"  {sym:<10} cost ${c:7.2f} -> ${p:7.2f} ({100 * (p / c - 1):+6.1f}%) {why:<18} score {s:.0f}")
    out.append(f"== Open == {len(open_)}")
    for sym, c, mv, stop, tr in open_:
        out.append(f"  {sym:<10} cost ${c:7.2f} mark ${mv:7.2f} stop {stop:.8g} {'TRAIL' if tr else ''}")
    cash = db.execute("SELECT v FROM state WHERE k='cash'").fetchone()
    if cash:
        eq = float(json.loads(cash[0])) + sum(mv for _, _, mv, _, _ in open_)
        out.append(f"== Equity == ${eq:.2f} (cash ${float(json.loads(cash[0])):.2f})")
    return "\n".join(out)
