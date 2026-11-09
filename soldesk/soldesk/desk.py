"""The desk: wires the six agents with hard hand-offs and runs the scan/monitor loop."""
from __future__ import annotations

import logging
import os
import signal
import time

from .agents.analyst import Analyst
from .agents.executor import PaperExecutor
from .agents.filter import Filter
from .agents.logger import Logger
from .agents.risk import Risk
from .agents.scout import Scout
from .config import Config
from .http import Http
from .models import Kill
from .sources.bundles import BundleChecker
from .sources.dexscreener import DexScreener
from .sources.geckoterminal import GeckoTerminal
from .sources.rugcheck import RugCheck
from .sources.solana_rpc import SolanaRPC


def build_sources(cfg: Config) -> dict:
    http = Http(min_interval={
        "api.dexscreener.com": 0.25,       # ~240 rpm, under the 300 rpm pair limit
        "api.geckoterminal.com": 2.1,      # 30 rpm
        "api.rugcheck.xyz": 0.6,
        "trench.bot": 1.0,
    })
    dex = DexScreener(http)
    return {
        "dex": dex,
        "seeders": [GeckoTerminal(http)] if cfg.use_geckoterminal_seeds else [],
        "rugcheck": RugCheck(http),
        "rpc": SolanaRPC(http, cfg.solana_rpc_url),
        "bundles": BundleChecker(http),
    }


class Desk:
    def __init__(self, cfg: Config, sources: dict | None = None, logger: Logger | None = None):
        self.cfg = cfg
        src = sources or build_sources(cfg)
        self.dex = src["dex"]
        self.logger = logger or Logger(cfg.data_dir)
        self.scout = Scout(cfg, self.dex, src.get("seeders", []))
        self.filter = Filter(cfg, src["rugcheck"], src["rpc"], src["bundles"], self.logger)
        self.analyst = Analyst(cfg, src["rpc"], self.logger, src.get("smart_wallets"))
        self.executor = PaperExecutor(cfg, self.logger)
        self.risk = Risk(cfg, self.logger)
        self._stop = False

    # --- one pipeline pass ----------------------------------------------
    def scan(self) -> dict:
        stats = {"seen": 0, "scout_kill": 0, "filter_kill": 0, "analyst_kill": 0, "exec_kill": 0,
                 "risk_kill": 0, "entries": 0, "skipped_cooldown": 0}
        self.risk.roll_day(self.executor.equity())
        cands, scout_kills = self.scout.run()
        cooldown = self.cfg.recheck_cooldown_min * 60
        for k in scout_kills:
            if not self.logger.in_cooldown(k.mint, cooldown):
                self.logger.kill(k)
                stats["scout_kill"] += 1
        stats["seen"] = len(cands) + len(scout_kills)

        for cand in cands:
            if self._stop:
                break
            mint = cand.pair.mint
            if self.executor.holds(mint):
                continue
            if self.logger.in_cooldown(mint, cooldown):
                stats["skipped_cooldown"] += 1
                continue
            out = self.filter.run(cand)
            if isinstance(out, Kill):
                self.logger.kill(out); stats["filter_kill"] += 1; continue
            out = self.analyst.run(out)
            if isinstance(out, Kill):
                self.logger.kill(out); stats["analyst_kill"] += 1; continue
            ticket = self.executor.propose(out)
            if isinstance(ticket, Kill):
                self.logger.kill(ticket); stats["exec_kill"] += 1; continue
            approved = self.risk.approve(ticket, self.executor)
            if isinstance(approved, Kill):
                # Risk kills are capacity-related; don't cool the token down for long.
                self.logger.kill(approved); stats["risk_kill"] += 1; continue
            self.executor.execute(approved, self.risk)
            self.logger.mark_evaluated(mint)
            stats["entries"] += 1
        self.logger.event("scan", stats)
        self.logger.log.info("SCAN  %s | equity $%.2f cash $%.2f open %d", stats, self.executor.equity(),
                             self.executor.cash, len(self.executor.positions))
        return stats

    def monitor(self) -> None:
        if not self.executor.positions:
            return
        snaps = self.dex.pairs_for_mints(list(self.executor.positions))
        for mint, pos in list(self.executor.positions.items()):
            snap = snaps.get(mint)
            if snap is None:
                self.logger.log.warning("no price for %s %s this tick", pos.symbol, mint[:8])
                continue
            reason = self.risk.check(pos, snap)
            if reason:
                closed = self.executor.close(pos, snap, reason)
                if reason == "liquidity_collapse" and closed.dev_address:
                    self.logger.add_rugged_dev(closed.dev_address, mint)
            else:
                self.logger.save_position(pos)

    def flatten(self, reason: str = "session_end") -> None:
        snaps = self.dex.pairs_for_mints(list(self.executor.positions)) if self.executor.positions else {}
        for mint, pos in list(self.executor.positions.items()):
            self.executor.close(pos, snaps.get(mint), reason)

    # --- loop ----------------------------------------------------------
    def run(self, hours: float | None = None, once: bool = False, flatten_on_exit: bool = False) -> None:
        def stop(*_):
            self.logger.log.info("stop requested, finishing current step")
            self._stop = True
        signal.signal(signal.SIGINT, stop)
        signal.signal(signal.SIGTERM, stop)

        end = time.time() + hours * 3600 if hours else None
        self.logger.log.info("DESK START mode=%s equity=$%.2f open=%d config=%s", self.cfg.mode,
                             self.executor.equity(), len(self.executor.positions), self.cfg.to_dict())
        next_scan = 0.0
        while not self._stop and (end is None or time.time() < end):
            try:
                self.monitor()
                if time.time() >= next_scan:
                    self.scan()
                    next_scan = time.time() + self.cfg.scan_interval_sec
            except Exception:  # keep the desk alive overnight; the error is logged
                self.logger.log.exception("cycle error")
            if once:
                break
            slept = 0.0
            while not self._stop and slept < self.cfg.monitor_interval_sec:
                time.sleep(1); slept += 1
        if flatten_on_exit:
            self.flatten()
        self.logger.log.info("DESK STOP equity=$%.2f open=%d", self.executor.equity(), len(self.executor.positions))


def setup_logging(data_dir: str) -> None:
    os.makedirs(data_dir, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    root = logging.getLogger("desk")
    root.setLevel(logging.INFO)
    root.handlers.clear()
    for h in (logging.StreamHandler(), logging.FileHandler(os.path.join(data_dir, "desk.log"))):
        h.setFormatter(fmt)
        root.addHandler(h)
