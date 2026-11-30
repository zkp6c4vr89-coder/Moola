# Pairs trading: pre-registered plan

_Committed 2026-11-30, before any pair-finding or backtest code existed. Changing anything below after seeing results voids the test. Bug fixes are allowed only if they're disclosed and the whole run is repeated._

## Idea
- **Find the pairs:** search the whole liquid US market for two securities whose prices move together, and whose price gap keeps returning to normal (mean reversion). They don't need to be in the same industry.
- **Trade the gap:** when the gap stretches, short the rich one and buy the cheap one; close both when it returns.
- **Expected profile:** market-neutral, so profit comes from the gap closing, not from market direction.

## Where it runs
`src/pairs/`, a third bot with its **own** Alpaca paper account (`PAIRS_*` keys). It's separate from Moola, whose protected `risk.py` forbids shorting, and from daybot, whose fractional orders can't be shorted.

## Method (fixed)
**Universe, re-checked at every formation date:**
- active, tradable, shortable, easy-to-borrow, marginable;
- listed on NYSE, NASDAQ, ARCA, AMEX or BATS;
- leveraged/inverse products excluded by name;
- price of $5 or more, and median daily dollar volume of $10M or more over the formation window;
- 95% or more of formation-window bars present.

**Formation:** on the first trading day of each month, using the trailing 252 trading days:
1. Normalize each series to cumulative log returns. Shortlist the **300 pairs** with the smallest sum of squared differences (the "distance method").
2. Run an Engle–Granger cointegration test on each shortlisted pair (log A regressed on log B gives the hedge ratio β). Apply a Benjamini–Hochberg false-discovery-rate correction at **5%**.
3. Keep only pairs that also meet all three of these:
   - the gap's half-life (from an AR(1)/Ornstein–Uhlenbeck fit) is **2 to 30 trading days**;
   - the gap's standard deviation is at least **4× the round-trip cost** in log terms;
   - each symbol appears in **at most one** selected pair.
4. Keep the **10 best by p-value** as that month's tradeable pairs.

**Signals** (daily, at the close):
- Gap: `log A − β·log B`.
- z-score: the gap measured against the **formation-window mean and standard deviation**, fixed until the next formation.

| Rule | Value |
|---|---|
| Enter | \|z\| ≥ **2.0**: short the rich leg, buy the cheap leg |
| Exit | \|z\| ≤ **0.5** |
| Stop-loss | \|z\| ≥ **3.5** |
| Time stop | open longer than **3× half-life** trading days |
| Pair dropped at the next formation | close the open trade at that date |

**Sizing and limits:**
- At most **5 open pairs**.
- Each pair: **20% of equity gross**, split β-neutral as A = 1/(1+β) and B = β/(1+β) of the pair's gross.
- Whole shares only. Skip a pair if a leg rounds to fewer than 1 share.

**Execution model:** signals from close *t* fill both legs at the open of *t+1*.

**Costs, per leg per side:**
- half spread + slippage: **5 bps**;
- SEC fee: 0.0000278 × sell notional, short sales included, rounded up to the cent;
- FINRA TAF: $0.000166 per share sold (max $8.30), rounded up to the cent;
- borrow cost: **0.5%/yr** on short notional, accrued daily;
- commission: $0.

**Test design:**
- **Walk-forward:** pairs are chosen only from past data, then traded on the following month, which the search never saw. The months are stitched into one out-of-sample record.
- **Period:** formations from Jan 2017 through Oct 2026; daily bars from 2016.
- **Known bias:** survivorship. Today's listings are used throughout, so companies that later delisted are missing. That flatters results, so treat a marginal pass with suspicion.

### Amendment 1 (2026-11-30, before any pair-finding or backtest code was written or run)
- **The problem:** the distance shortlist would be filled by untradeable near-duplicates: funds tracking the same index (SPY/IVV/VOO), share classes (GOOG/GOOGL), and flat cash-like ETFs. Their gap is smaller than costs, so the cost filter would then remove almost everything. That fails the test for a reason unrelated to the idea.
- **Change to step 1 of formation:**
  - drop securities whose formation-window annualized volatility is below 5%;
  - rank by distance only among pairs whose normalized-difference standard deviation is at least 4× the round-trip cost.
- **Defined term:** round-trip cost = 4 × 5 bps = 0.002 in log terms (two legs, in and out). This applies wherever "4× the round-trip cost" appears above.
- Nothing else changes.

## Pass bar (all must hold, out-of-sample, after costs)
| Metric | Bar |
|---|---|
| Profit factor (closed round trips) | > 1.2 |
| Sharpe (daily, 252-day annualized) | > 0.8 |
| Max drawdown | < 15% |
| Round trips | ≥ 60 |
| Beta of daily returns to SPY | \|β\| < 0.2 |

**If it fails, we stop:** no parameter tuning and no second "improved" run. A new idea needs a new pre-registered plan.

## Phases
| Phase | Work | Gate |
|---|---|---|
| 0 | This file is committed, and the human opens the third paper account | Done when both are in place |
| 1 | Universe and data, pair selection, z-score strategy, walk-forward backtest, tests | **Passes the bar above, or stop** |
| 2 | Execution (both legs; shortability check before entry; if one leg fails or partly fills, close the other at once), its own `risk.py` (15% drawdown kill switch, 3-errors stop, `LIVE` lock), logs, report | 1 week of clean dry runs |
| 3 | Paper trading, started by the Cloudflare Worker (one new cron) | 20 trading days, then a first review |

## Result (2026-11-30): FAIL, stopped at the phase 1 gate
This was the one pre-registered run (commit `aaefc92`, method fixed beforehand). Universe: 4,942 symbols; formations Jan 2017 to Oct 2026, out-of-sample.

| metric | result | bar | |
|---|---|---|---|
| Profit factor | 0.63 | > 1.2 | ✗ |
| Sharpe | −0.77 | > 0.8 | ✗ |
| Max drawdown | 6.6% | < 15% | ✓ |
| Round trips | 271 | ≥ 60 | ✓ |
| Beta to SPY | 0.001 | \|β\| < 0.2 | ✓ |

Total return was −6.2% (−0.65%/yr). Win rate was 37%.

**Diagnosis.** These are analysis results. Nothing was tuned or re-run.

| Exit reason | Trades | Total P&L | Avg P&L | Win rate | Avg hold |
|---|---|---|---|---|---|
| stop | 160 | −$9,880 | −$62 | 26% | 2 days |
| dropped | 65 | −$2,060 | −$32 | | |
| revert | 23 | +$5,411 | +$235 | 100% | |
| time | 23 | +$299 | | | |

- **Before costs** it was about −$3 a trade, so this is no edge, not a cost problem.
- **The equilibrium drifts.** In the month after formation, a spread's own volatility is lower than in the formation year (median 0.73×). But 21% of pairs drift 3.5+ formation standard deviations away from the formation mean within that month, against about 1–2% if the relationship were stable. In-sample "cointegration" across a data-mined universe doesn't hold its level out of sample.
- **Selection was sparse:** 70 of about 118 months produced no pair that passed the FDR and filters (3.6 pairs a month on average).
- **No bug was found:** the signs, sizing, fills and fees behave as designed (all 23 reversions were profitable; 9 unit tests pass).

**Decision.** Stop, as pre-registered. No phase 2, no live bot, no tuning of this method.

**If revisited, it must be a new pre-registered plan, not a tweak.** The obvious candidate is a spread whose mean adapts over time (a rolling or Kalman-filtered hedge ratio and mean), possibly on economically linked pairs only. Treat it as a fresh hypothesis with a low prior: this run is evidence that the market-wide version has no edge after 2017.
