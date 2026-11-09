"""CLI:  python -m soldesk run --hours 10 | report | doctor"""
from __future__ import annotations

import argparse
import sys

from .config import Config
from .desk import Desk, build_sources, setup_logging
from .report import report


def doctor(cfg: Config) -> int:
    """Check every data source is reachable before leaving it overnight."""
    src = build_sources(cfg)
    ok = True
    probe = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"  # BONK, a known mint
    checks = [
        ("DexScreener", lambda: src["dex"].pairs_for_mints([probe])),
        ("GeckoTerminal", lambda: src["seeders"][0].seed_mints() if src["seeders"] else {"skipped"}),
        ("RugCheck", lambda: src["rugcheck"].report(probe)),
        ("Solana RPC", lambda: src["rpc"].mint_info(probe)),
        ("trench.bot bundles", lambda: src["bundles"].bundled_pct(probe) is not None or None),
    ]
    for name, fn in checks:
        try:
            res = fn()
        except Exception as e:  # noqa: BLE001
            res, err = None, e
        else:
            err = None
        good = bool(res)
        ok &= good
        print(f"  {'OK  ' if good else 'FAIL'} {name}" + (f"  ({err})" if err else ""))
    if not ok and cfg.fail_closed:
        print("\nfail_closed=true: a failing safety source means every candidate is killed as 'unverifiable'.")
    return 0 if ok else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="soldesk")
    ap.add_argument("--config", help="JSON config overrides")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--hours", type=float, help="stop after N hours (default: run until killed)")
    r.add_argument("--once", action="store_true", help="single scan + monitor pass")
    r.add_argument("--flatten-on-exit", action="store_true", help="paper-close all positions at the end")
    rp = sub.add_parser("report")
    rp.add_argument("--since-hours", type=float)
    sub.add_parser("doctor")
    a = ap.parse_args(argv)
    cfg = Config.load(a.config)
    if a.cmd == "report":
        print(report(cfg.data_dir, a.since_hours))
        return 0
    if a.cmd == "doctor":
        return doctor(cfg)
    setup_logging(cfg.data_dir)
    Desk(cfg).run(hours=a.hours, once=a.once, flatten_on_exit=a.flatten_on_exit)
    print(report(cfg.data_dir))
    return 0


if __name__ == "__main__":
    sys.exit(main())
