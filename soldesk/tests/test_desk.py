import tempfile
import unittest

from soldesk.agents.analyst import Analyst
from soldesk.agents.executor import PaperExecutor
from soldesk.agents.filter import Filter
from soldesk.agents.logger import Logger
from soldesk.agents.risk import Risk
from soldesk.agents.scout import Scout
from soldesk.config import Config
from soldesk.desk import Desk
from soldesk.models import Candidate, FilteredCandidate, Kill, RiskApproved, ScoredCandidate
from soldesk.sources.dexscreener import parse_pair
from soldesk.sources.rugcheck import parse_report
from soldesk.sources.solana_rpc import summarize_trades
from tests.fakes import NOW, FakeBundles, FakeDex, FakeRPC, FakeRug, pair, rug_report


def cfg(tmp):
    c = Config()
    c.data_dir = tmp
    c.smart_wallets_file = ""
    return c


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.cfg = cfg(self.tmp)
        self.logger = Logger(self.tmp)


class TestScout(Base):
    def test_window(self):
        pairs = [pair("OK"), pair("YOUNG", created_at_ms=int((NOW - 10 * 60) * 1000)),
                 pair("OLD", created_at_ms=int((NOW - 80 * 3600) * 1000)),
                 pair("SMALL", mcap_usd=200_000), pair("BIG", mcap_usd=25_000_000)]
        cands, kills = Scout(self.cfg, FakeDex(pairs)).run(now=NOW)
        self.assertEqual([c.pair.mint for c in cands], ["OK"])
        self.assertEqual({k.mint for k in kills}, {"YOUNG", "OLD", "SMALL", "BIG"})
        self.assertTrue(next(k for k in kills if k.mint == "OLD").permanent)
        self.assertFalse(next(k for k in kills if k.mint == "YOUNG").permanent)

    def test_parse_dexscreener(self):
        raw = {"chainId": "solana", "dexId": "raydium", "pairAddress": "P", "url": "u",
               "baseToken": {"address": "M", "symbol": "MEME"}, "priceUsd": "0.0012",
               "txns": {"h1": {"buys": 10, "sells": 4}}, "volume": {"h1": 1234.5}, "priceChange": {"h1": 12},
               "liquidity": {"usd": 50000}, "fdv": 900000, "pairCreatedAt": 1700000000000}
        p = parse_pair(raw)
        self.assertEqual((p.mint, p.mcap_usd, p.buys_h1, p.vol_h1), ("M", 900000.0, 10, 1234.5))
        self.assertIsNone(parse_pair({**raw, "chainId": "base"}))


class TestFilter(Base):
    def run_filter(self, p=None, rep=None, mint_info=None, bundled=2.0, fail_closed=True):
        self.cfg.fail_closed = fail_closed
        p = p or pair()
        rpc = FakeRPC({p.mint: mint_info} if mint_info is not None else {})
        if mint_info == "down":
            rpc.mint_info = lambda m: None
        f = Filter(self.cfg, FakeRug({p.mint: rep} if rep is not None else {p.mint: rug_report(p.mint)}),
                   rpc, FakeBundles({p.mint: bundled}), self.logger)
        return f.run(Candidate(p))

    def assertKilled(self, out, text):
        self.assertIsInstance(out, Kill)
        self.assertTrue(any(text in r for r in out.reasons), out.reasons)

    def test_pass(self):
        out = self.run_filter()
        self.assertIsInstance(out, FilteredCandidate)
        self.assertAlmostEqual(out.safety.top10_pct, 15.0)   # pool vault excluded

    def test_kills(self):
        self.assertKilled(self.run_filter(mint_info={"mint_authority": "X" * 32, "freeze_authority": None}), "mint authority")
        self.assertKilled(self.run_filter(mint_info={"mint_authority": None, "freeze_authority": "F" * 32}), "freeze authority")
        rep = rug_report(); rep["markets"][0]["lp"]["lpLockedPct"] = 20
        self.assertKilled(self.run_filter(rep=rep), "LP not burned/locked")
        self.assertKilled(self.run_filter(pair(liquidity_usd=39_000)), "liquidity")
        self.assertKilled(self.run_filter(pair(vol_h1=49_000)), "1h volume")
        rep = rug_report(); rep["topHolders"] += [{"address": "WHALE", "owner": "WW", "amount": 150_000_000}]
        self.assertKilled(self.run_filter(rep=rep), "top10")
        self.assertKilled(self.run_filter(rep=rug_report(creatorBalance=40_000_000)), "dev holds")
        out = self.run_filter(rep=rug_report(risks=[{"name": "Creator history of rugged tokens"}]))
        self.assertKilled(out, "past rugs"); self.assertTrue(out.permanent)
        out = self.run_filter(bundled=14.0)
        self.assertKilled(out, "bundled"); self.assertTrue(out.permanent)
        self.assertKilled(self.run_filter(pair(chg_h1=95)), "already +95%")

    def test_local_rugged_dev_blacklist(self):
        self.logger.add_rugged_dev("DEV_GOOD", "OTHER")
        self.assertKilled(self.run_filter(), "past rugs")

    def test_fail_closed(self):
        self.assertKilled(self.run_filter(rep={}), "unverifiable")
        self.assertKilled(self.run_filter(bundled=None), "bundled launch % unverifiable")
        self.assertIsInstance(self.run_filter(bundled=None, fail_closed=False), FilteredCandidate)

    def test_rpc_down_falls_back_to_rugcheck(self):
        rep = rug_report(); rep["token"]["mintAuthority"] = "M" * 32
        self.assertKilled(self.run_filter(rep=rep, mint_info="down"), "mint authority")


class TestAnalyst(Base):
    def score(self, p, trades=None, smart=None, holders=None):
        rep = rug_report(p.mint)
        if holders is not None:
            rep["totalHolders"] = holders
        f = Filter(self.cfg, FakeRug({p.mint: rep}), FakeRPC(), FakeBundles(), self.logger)
        fc = f.run(Candidate(p))
        self.assertIsInstance(fc, FilteredCandidate)
        rpc = FakeRPC(trades={p.mint: trades} if trades else None)
        return Analyst(self.cfg, rpc, self.logger, smart_wallets=smart or set()).run(fc, now=NOW)

    def test_strong_passes(self):
        out = self.score(pair())
        self.assertIsInstance(out, ScoredCandidate)
        self.assertGreaterEqual(out.score, 70)
        self.assertNotIn("smart_wallets", out.components)

    def test_weak_killed(self):
        weak = pair("WEAK", chg_h1=-4, chg_m5=-3, chg_h6=-10, vol_h6=2_000_000, buys_h1=200, sells_h1=260,
                    buys_m5=10, sells_m5=20, liquidity_usd=60_000, mcap_usd=3_000_000)
        bots = {"buyers": {"b1", "b2"}, "sellers": {"s1", "s2", "s3"}, "buy_tx": 40, "sell_tx": 30, "span_sec": 600}
        out = self.score(weak, trades=bots, holders=300)
        self.assertIsInstance(out, Kill)
        self.assertEqual(out.stage, "analyst")

    def test_smart_wallets_count(self):
        out = self.score(pair(), smart={"b1", "b2", "W3"})
        self.assertEqual(out.components["smart_wallets"], 1.0)


class TestExecutionAndRisk(Base):
    def scored(self, **kw):
        p = pair(**kw)
        f = Filter(self.cfg, FakeRug({p.mint: rug_report(p.mint)}), FakeRPC(), FakeBundles(), self.logger)
        return Analyst(self.cfg, FakeRPC(), self.logger, set()).run(f.run(Candidate(p)), now=NOW)

    def test_hard_handoff_and_sizing(self):
        ex, risk = PaperExecutor(self.cfg, self.logger), Risk(self.cfg, self.logger)
        t = ex.propose(self.scored())
        self.assertLessEqual(t.size_usd, 0.08 * 1000 + 1e-9)
        forged = RiskApproved(t, t.expected_fill * 0.94, "forged")
        with self.assertRaises(PermissionError):
            ex.execute(forged, risk)
        a = risk.approve(t, ex)
        self.assertAlmostEqual(a.stop_price, t.expected_fill * 0.94)
        pos = ex.execute(a, risk)
        self.assertEqual(pos.stop_price, a.stop_price)
        with self.assertRaises(PermissionError):   # approvals are single use
            ex.execute(a, risk)
        with self.assertRaises(TypeError):
            ex.execute(t, risk)

    def test_impact_caps_size_in_thin_pool(self):
        ex = PaperExecutor(self.cfg, self.logger)
        t = ex.propose(self.scored(liquidity_usd=41_000))
        self.assertLessEqual(t.size_usd, 0.02 * 41_000 / 2 + 1e-9)

    def test_stop_and_trailing(self):
        ex, risk = PaperExecutor(self.cfg, self.logger), Risk(self.cfg, self.logger)
        pos = ex.execute(risk.approve(ex.propose(self.scored()), ex), risk)
        e = pos.entry_price
        self.assertIsNone(risk.check(pos, pair(price_usd=e * 0.95)))
        self.assertEqual(risk.check(pos, pair(price_usd=e * 0.939)), "stop_loss")
        pos.stop_price, pos.peak_price = e * 0.94, e
        self.assertIsNone(risk.check(pos, pair(price_usd=e * 1.11)))
        self.assertFalse(pos.trail_active)
        self.assertIsNone(risk.check(pos, pair(price_usd=e * 1.30)))
        self.assertTrue(pos.trail_active)
        self.assertAlmostEqual(pos.stop_price, e * 1.30 * 0.94)
        self.assertEqual(risk.check(pos, pair(price_usd=e * 1.22)), "trailing_stop")

    def test_limits(self):
        self.cfg.max_open_positions = 1
        ex, risk = PaperExecutor(self.cfg, self.logger), Risk(self.cfg, self.logger)
        ex.execute(risk.approve(ex.propose(self.scored()), ex), risk)
        out = risk.approve(ex.propose(self.scored(mint="TWO")), ex)
        self.assertIsInstance(out, Kill)
        self.assertIn("max open positions", out.reasons[0])


class TestDeskEndToEnd(Base):
    def test_scan_and_monitor(self):
        good, rug = pair("GOOD"), pair("RUGGY")
        reps = {"GOOD": rug_report("GOOD"), "RUGGY": rug_report("RUGGY", token={"mintAuthority": "A" * 32,
                "freezeAuthority": None, "supply": 1e9, "decimals": 6})}
        dex = FakeDex([good, rug, pair("TINY", mcap_usd=100_000)])
        src = {"dex": dex, "rugcheck": FakeRug(reps), "bundles": FakeBundles(), "smart_wallets": set(),
               "rpc": FakeRPC({"RUGGY": {"mint_authority": "A" * 32, "freeze_authority": None}})}
        desk = Desk(self.cfg, src, self.logger)
        stats = desk.scan()
        self.assertEqual(stats["entries"], 1)
        self.assertEqual(stats["filter_kill"], 1)
        self.assertEqual(stats["scout_kill"], 1)
        kills = self.logger.db.execute("SELECT stage, mint FROM kills ORDER BY stage").fetchall()
        self.assertEqual(kills, [("filter", "RUGGY"), ("scout", "TINY")])
        # second scan: cooldown, nothing re-entered
        self.assertEqual(desk.scan()["entries"], 0)
        # price dumps below stop -> exit logged
        pos = desk.executor.positions["GOOD"]
        dex.pairs["GOOD"] = pair("GOOD", price_usd=pos.entry_price * 0.90)
        desk.monitor()
        self.assertNotIn("GOOD", desk.executor.positions)
        closed = self.logger.load_positions("closed")[0]
        self.assertEqual(closed.exit_reason, "stop_loss")
        self.assertLess(closed.pnl_usd, 0)
        # restart resumes cash from disk
        self.assertAlmostEqual(PaperExecutor(self.cfg, self.logger).cash, desk.executor.cash)


class TestTradeSampler(unittest.TestCase):
    def test_summarize(self):
        def tx(t, owner, delta):
            pre = [{"mint": "M", "owner": "POOLV", "uiTokenAmount": {"uiAmount": 1000.0}},
                   {"mint": "M", "owner": owner, "uiTokenAmount": {"uiAmount": 50.0}}]
            post = [{"mint": "M", "owner": "POOLV", "uiTokenAmount": {"uiAmount": 1000.0 - delta}},
                    {"mint": "M", "owner": owner, "uiTokenAmount": {"uiAmount": 50.0 + delta}}]
            return {"blockTime": t, "meta": {"err": None, "preTokenBalances": pre, "postTokenBalances": post}}
        txs = [tx(0, "a", 5), tx(10, "b", 3), tx(20, "a", 2), tx(30, "c", -4), tx(40, "d", 1)]
        s = summarize_trades(txs, "M")
        self.assertEqual(s["buyers"], {"a", "b", "d"})
        self.assertEqual(s["sellers"], {"c"})
        self.assertEqual((s["buy_tx"], s["sell_tx"], s["span_sec"]), (4, 1, 40))


if __name__ == "__main__":
    unittest.main()
