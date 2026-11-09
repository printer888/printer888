"""Filter: hard kills. Cheap DexScreener checks first, then RugCheck/RPC, then bundle check.
fail_closed=True means anything we cannot verify is a kill."""
from __future__ import annotations

from ..config import Config
from ..models import Candidate, FilteredCandidate, Kill, SafetyReport
from ..sources.rugcheck import parse_report


class Filter:
    def __init__(self, cfg: Config, rugcheck, rpc, bundles, logger):
        self.cfg, self.rugcheck, self.rpc, self.bundles, self.logger = cfg, rugcheck, rpc, bundles, logger

    def _kill(self, c: Candidate, reasons, metrics, permanent=False) -> Kill:
        p = c.pair
        return Kill("filter", p.mint, p.symbol, p.pair_address, tuple(reasons), metrics, permanent)

    def run(self, c: Candidate) -> FilteredCandidate | Kill:
        if not isinstance(c, Candidate):
            raise TypeError("Filter only accepts Scout Candidates")
        cfg, p = self.cfg, c.pair

        # Stage A: market data (free)
        reasons = []
        if p.liquidity_usd < cfg.min_liquidity_usd:
            reasons.append(f"liquidity ${p.liquidity_usd:,.0f} < ${cfg.min_liquidity_usd:,.0f}")
        if p.vol_h1 < cfg.min_volume_1h_usd:
            reasons.append(f"1h volume ${p.vol_h1:,.0f} < ${cfg.min_volume_1h_usd:,.0f}")
        if p.chg_h1 > cfg.max_change_1h_pct:
            reasons.append(f"already +{p.chg_h1:.0f}% in 1h (> {cfg.max_change_1h_pct:.0f}%)")
        metrics = {"liq": p.liquidity_usd, "vol_h1": p.vol_h1, "chg_h1": p.chg_h1, "mcap": p.mcap_usd}
        if reasons:
            return self._kill(c, reasons, metrics)

        # Stage B: contract / holders / LP / dev
        rep = self.rugcheck.report(p.mint)
        r = parse_report(rep, p.pair_address) if rep else {}
        onchain = self.rpc.mint_info(p.mint)
        if onchain is not None:      # RPC is authoritative for authorities
            mint_auth, freeze_auth, auth_known = onchain["mint_authority"], onchain["freeze_authority"], True
        else:
            mint_auth, freeze_auth = r.get("mint_authority"), r.get("freeze_authority")
            auth_known = bool(r.get("has_token_info"))

        def unknown(name):
            if cfg.fail_closed:
                reasons.append(f"{name} unverifiable")

        if not auth_known:
            unknown("mint/freeze authority")
        else:
            if mint_auth:
                reasons.append(f"mint authority not revoked ({mint_auth[:8]})")
            if freeze_auth:
                reasons.append(f"freeze authority not revoked ({freeze_auth[:8]})")
        lp = r.get("lp_locked_pct")
        if lp is None:
            unknown("LP lock/burn")
        elif lp < cfg.min_lp_locked_pct:
            reasons.append(f"LP not burned/locked ({lp:.0f}% < {cfg.min_lp_locked_pct:.0f}%)")
        top10 = r.get("top10_pct")
        if top10 is None:
            unknown("top10 holders")
        elif top10 > cfg.max_top10_pct:
            reasons.append(f"top10 hold {top10:.1f}% > {cfg.max_top10_pct:.0f}%")
        dev, dev_pct = r.get("dev_address"), r.get("dev_pct")
        if dev_pct is None:
            unknown("dev holdings")
        elif dev_pct > cfg.max_dev_pct:
            reasons.append(f"dev holds {dev_pct:.1f}% > {cfg.max_dev_pct:.0f}%")
        past_rugs = bool(r.get("dev_past_rugs")) or self.logger.is_rugged_dev(dev)
        if past_rugs:
            reasons.append("dev has past rugs")
        metrics.update({"mint_auth": mint_auth, "freeze_auth": freeze_auth, "lp_locked_pct": lp,
                        "top10_pct": top10, "dev": dev, "dev_pct": dev_pct, "risks": r.get("risk_names")})
        if reasons:
            return self._kill(c, reasons, metrics, permanent=past_rugs)

        # Stage C: bundled launch
        bundled = self.bundles.bundled_pct(p.mint)
        metrics["bundled_pct"] = bundled
        if bundled is None:
            if cfg.fail_closed:
                return self._kill(c, ["bundled launch % unverifiable"], metrics)
        elif bundled > cfg.max_bundled_pct:
            return self._kill(c, [f"bundled launch {bundled:.1f}% > {cfg.max_bundled_pct:.0f}%"], metrics, permanent=True)

        return FilteredCandidate(p, SafetyReport(
            mint_authority=mint_auth, freeze_authority=freeze_auth, lp_locked_pct=lp, top10_pct=top10,
            dev_address=dev, dev_pct=dev_pct, dev_past_rugs=False, bundled_pct=bundled,
            total_holders=r.get("total_holders"), holder_owners=tuple(r.get("holder_owners") or ())))
