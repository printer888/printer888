# soldesk: Solana memecoin desk (paper trading)

Six agents with hard hand-offs. Each agent accepts exactly one input type and returns either the
next stage's type or a `Kill`. The Executor refuses to fill anything without a single-use approval from Risk.

```
Scout ──Candidate──▶ Filter ──FilteredCandidate──▶ Analyst ──ScoredCandidate──▶ Executor.propose
   │                    │                              │                              │ OrderTicket
   ▼                    ▼                              ▼                              ▼
 Kill                 Kill                           Kill                 Risk.approve (sets stop)
                                                                                      │ RiskApproved
                          Logger ◀── every Kill / score / fill / exit ── Executor.execute ◀┘
```

| Agent | Rule | Data |
|---|---|---|
| **Scout** | pair age 30m–72h, mcap $300k–$20M | DexScreener (seeds: DexScreener profiles/boosts/search + GeckoTerminal new/trending pools) |
| **Filter** | kills: mint or freeze authority live · LP <95% burned/locked · liq < $40k · 1h vol < $50k · top-10 (excl. pool vaults) > 25% · dev > 3% · dev past rugs · bundled launch > 10% · already > +80% in 1h | DexScreener, Solana RPC `getAccountInfo`, RugCheck report, trench.bot bundle API, local rugged-dev list |
| **Analyst** | 0–100 score, pass ≥ 70 | momentum 20 · unique buyers 20 · buy/sell 15 · holder growth 15 · liq/mcap 15 · smart wallets 15. Unique buyers come from the last 50 pool txs parsed on-chain |
| **Executor** | size = min(8% equity, 2% price-impact cap, cash); paper fills with 0.25% fee + constant-product impact | DexScreener price/liquidity |
| **Risk** | stop −6% from fill, set **before** entry · trailing stop arms at +12%, trails 6% below peak · max 5 open · daily −15% halts entries · exit on 50% liquidity collapse (dev then blacklisted) | polls every 15s |
| **Logger** | every kill (all stages), score, entry and exit | `data/desk.sqlite3`, `data/kills.jsonl`, `data/trades.jsonl`, `data/desk.log` |

**Fail-closed:** if a safety check can't be verified (e.g. RugCheck or trench.bot is down), the token is killed as
`unverifiable`. Set `"fail_closed": false` to relax this. Permanent kills (past rugs, bundled, too old) are never
re-checked. Other kills are re-checked after 20 minutes.

## Run

Python 3.10+, stdlib only, nothing to install.

```bash
cd soldesk
cp config.example.json config.json          # optional overrides
cp smart_wallets.example.txt smart_wallets.txt   # optional: add wallets you track
export SOLANA_RPC_URL=https://mainnet.helius-rpc.com/?api-key=...   # strongly recommended; public RPC rate-limits hard
python3 -m soldesk doctor                   # every source must say OK
./run_overnight.sh 10                       # 10h paper session in the background
tail -f data/desk.log
python3 -m soldesk report                   # morning summary: kills by reason, trades, PnL, equity
python3 -m unittest discover -s tests -t .  # offline tests
```

State persists in `data/`. A restart picks up cash and open positions where it left off.

## Known limits (read before trusting the numbers)
- **Paper only.** `mode` other than `paper` is rejected; there is no live signing or Jupiter routing.
- Stops are checked by polling every 15s. A fast dump fills at the observed price, below the stop, and the logged loss shows that slippage.
- DexScreener has no "all new pairs" feed. Discovery is limited to profiles, boosts, search and GeckoTerminal pools, so some fresh coins will be missed.
- "Past rugs" uses RugCheck's creator-history risk flag plus devs this desk saw collapse liquidity. It is not a full on-chain history of every dev wallet.
- Bundled % comes from trench.bot. Holder growth gets sharper after the second sighting of a token, because it compares against the desk's own earlier snapshots.
