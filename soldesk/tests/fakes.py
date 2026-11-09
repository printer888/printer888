import time

from soldesk.models import PairSnapshot

NOW = time.time()


def pair(mint="GOOD", **kw) -> PairSnapshot:
    base = dict(mint=mint, symbol=mint, pair_address="POOL_" + mint, dex_id="pumpswap", price_usd=0.001,
                mcap_usd=2_000_000, liquidity_usd=300_000, vol_m5=20_000, vol_h1=250_000, vol_h6=900_000,
                vol_h24=2_000_000, buys_m5=120, sells_m5=60, buys_h1=1500, sells_h1=700, chg_m5=3, chg_h1=25,
                chg_h6=40, chg_h24=90, created_at_ms=int((NOW - 6 * 3600) * 1000))
    base.update(kw)
    return PairSnapshot(**base)


def rug_report(mint="GOOD", **kw):
    supply = 1_000_000_000
    rep = {
        "token": {"mintAuthority": None, "freezeAuthority": None, "supply": supply, "decimals": 6},
        "creator": "DEV_" + mint, "creatorBalance": 5_000_000,  # 0.5%
        "markets": [{"pubkey": "POOL_" + mint, "liquidityAAccount": "VAULT_A", "liquidityBAccount": "VAULT_B",
                     "lp": {"lpLockedPct": 100, "lpLockedUSD": 150_000}}],
        "topHolders": [{"address": "VAULT_A", "owner": "POOL_AUTH", "amount": 200_000_000}]
                      + [{"address": f"H{i}", "owner": f"W{i}", "amount": 15_000_000} for i in range(12)],
        "knownAccounts": {"POOL_AUTH": {"name": "PumpSwap", "type": "AMM"}},
        "totalHolders": 4000, "risks": [], "rugged": False,
    }
    rep.update(kw)
    return rep


class FakeDex:
    def __init__(self, pairs):
        self.pairs = {p.mint: p for p in pairs}

    def seed_mints(self):
        return set(self.pairs)

    def pairs_for_mints(self, mints):
        return {m: self.pairs[m] for m in mints if m in self.pairs}


class FakeRug:
    def __init__(self, reports):
        self.reports = reports

    def report(self, mint):
        return self.reports.get(mint)


class FakeRPC:
    def __init__(self, mint_infos=None, trades=None):
        self.mint_infos, self.trades = mint_infos or {}, trades or {}

    def mint_info(self, mint):
        return self.mint_infos.get(mint, {"mint_authority": None, "freeze_authority": None})

    def sample_trades(self, pool, mint, n):
        return self.trades.get(mint, {"buyers": {f"b{i}" for i in range(40)}, "sellers": {f"s{i}" for i in range(12)},
                                      "buy_tx": 44, "sell_tx": 14, "span_sec": 300})


class FakeBundles:
    def __init__(self, pcts=None, default=2.0):
        self.pcts, self.default = pcts or {}, default

    def bundled_pct(self, mint):
        return self.pcts.get(mint, self.default)
