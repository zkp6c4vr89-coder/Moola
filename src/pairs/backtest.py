"""Walk-forward backtest of the pre-registered pairs strategy (plans/pairs-trading.md).

Each month: form pairs from the trailing 252 trading days BEFORE the formation date, then trade them
until the next formation. Signals at the close of day t fill both legs at the open of t+1.
The stitched out-of-sample record is scored against the pre-registered pass bar.

    python -m pairs.backtest
"""
import json
import math
from dataclasses import asdict, dataclass, field

import numpy as np
import pandas as pd

from pairs import config, data, strategy
from pairs.selection import Pair, form_pairs


@dataclass
class Trade:
    pair: Pair
    side: int
    entry_signal: pd.Timestamp
    shares: dict[str, int] = field(default_factory=dict)   # filled shares per leg
    pnl: float = 0.0
    entry_date: pd.Timestamp | None = None
    exit_date: pd.Timestamp | None = None
    exit_reason: str = ""
    days_held: int = 0


def fill_cost(shares: int, price: float) -> float:
    """Slippage on every fill, plus SEC and FINRA TAF fees on sells (short sales included)."""
    notional = abs(shares) * price
    cost = notional * config.COST_BPS / 1e4
    if shares < 0:
        cost += math.ceil(notional * config.SEC_FEE_RATE * 100) / 100
        cost += math.ceil(min(-shares * config.TAF_PER_SHARE, config.TAF_MAX) * 100) / 100
    return cost


def formation_dates(dates: pd.DatetimeIndex) -> list[pd.Timestamp]:
    d = dates[dates >= pd.Timestamp(config.FIRST_FORMATION)]
    return list(pd.Series(d, index=d).groupby([d.year, d.month]).first())


def simulate(bars: dict[str, pd.DataFrame], form=form_pairs) -> dict:
    close, open_, volume = bars["close"], bars["open"], bars["volume"]
    last_close = close.ffill()  # for marking positions on days a symbol didn't trade
    dates = close.index
    months = set(formation_dates(dates))
    start = min(months)
    cash = config.INITIAL_EQUITY
    pos: dict[str, int] = {}
    active: dict[tuple[str, str], Pair] = {}
    trades: list[Trade] = []
    open_trades: list[Trade] = []
    pending_entries: list[Trade] = []
    pending_exits: list[Trade] = []
    equity, formations = {}, []

    def trade_fill(t: Trade, sym: str, sh: int, px: float):
        nonlocal cash
        c = fill_cost(sh, px)
        cash -= sh * px + c
        t.pnl -= sh * px + c
        pos[sym] = pos.get(sym, 0) + sh
        if pos[sym] == 0:
            del pos[sym]

    for i, d in enumerate(dates):
        if d < start:
            continue
        o, c = open_.loc[d], close.loc[d]

        # 1. fills at today's open
        for t in list(pending_exits):
            if all(not np.isnan(o.get(s, np.nan)) for s in t.shares):
                for s, sh in list(t.shares.items()):
                    trade_fill(t, s, -sh, float(o[s]))
                t.exit_date = d
                pending_exits.remove(t)
                open_trades.remove(t)
                trades.append(t)
        for t in pending_entries:
            pa, pb = o.get(t.pair.a, np.nan), o.get(t.pair.b, np.nan)
            if np.isnan(pa) or np.isnan(pb):
                continue  # entry cancelled
            for s, sh in t.shares.items():
                trade_fill(t, s, sh, float(o[s]))
            t.entry_date = d
            open_trades.append(t)
        pending_entries = []

        # 2. borrow cost on short legs, then mark to market at the close
        for t in open_trades:
            for s, sh in t.shares.items():
                if sh < 0 and not np.isnan(c.get(s, np.nan)):
                    fee = -sh * float(c[s]) * config.BORROW_RATE / 252
                    cash -= fee
                    t.pnl -= fee
        held = last_close.loc[d]
        equity[d] = cash + sum(sh * float(held[s]) for s, sh in pos.items())

        # 3. monthly formation from data strictly before today
        if d in months:
            hist = slice(max(0, i - config.FORMATION_DAYS), i)
            pairs = form(close.iloc[hist], volume.iloc[hist], d)
            active = {(p.a, p.b): p for p in pairs}
            formations += [{"formed": d.date().isoformat(), **{k: v for k, v in asdict(p).items() if k != "formed"}}
                           for p in pairs]
            for t in open_trades:
                if (t.pair.a, t.pair.b) in active:
                    t.pair = active[(t.pair.a, t.pair.b)]  # refreshed parameters for a re-selected pair
                elif t not in pending_exits:
                    t.exit_reason = "dropped"
                    pending_exits.append(t)

        # 4. exits and entries on today's close
        for t in open_trades:
            t.days_held += 1
            if t in pending_exits:
                continue
            pa, pb = c.get(t.pair.a, np.nan), c.get(t.pair.b, np.nan)
            if np.isnan(pa) or np.isnan(pb):
                continue
            reason = strategy.exit_reason(t.pair, strategy.zscore(t.pair, pa, pb), t.side, t.days_held)
            if reason:
                t.exit_reason = reason
                pending_exits.append(t)
        busy = {s for t in open_trades for s in (t.pair.a, t.pair.b)}
        slots = config.MAX_OPEN_PAIRS - (len(open_trades) - len(pending_exits))
        signals = []
        for p in active.values():
            if p.a in busy or p.b in busy:
                continue
            pa, pb = c.get(p.a, np.nan), c.get(p.b, np.nan)
            if np.isnan(pa) or np.isnan(pb):
                continue
            z = strategy.zscore(p, pa, pb)
            if side := strategy.entry_side(z):
                signals.append((abs(z), p, side, pa, pb))
        for _, p, side, pa, pb in sorted(signals, key=lambda s: -s[0])[:max(0, slots)]:
            legs = strategy.leg_shares(p, side, equity[d], pa, pb)
            if legs:
                pending_entries.append(Trade(p, side, d, {p.a: legs[0], p.b: legs[1]}))

    for t in open_trades:  # still open at the end: mark to the last close
        t.pnl += sum(sh * float(close[s].dropna().iloc[-1]) for s, sh in t.shares.items())
        t.exit_reason = "open at end"
        trades.append(t)
    return {"equity": pd.Series(equity), "trades": trades, "formations": formations}


def score(result: dict, benchmark_close: pd.Series) -> dict:
    eq = result["equity"]
    rets = eq.pct_change().dropna()
    bench = benchmark_close.reindex(eq.index).ffill().pct_change().dropna()
    both = pd.concat([rets, bench], axis=1, join="inner").dropna()
    closed = [t.pnl for t in result["trades"] if t.exit_reason != "open at end"]
    wins = sum(p for p in closed if p > 0)
    losses = -sum(p for p in closed if p < 0)
    return {
        "total_return": float(eq.iloc[-1] / eq.iloc[0] - 1),
        "cagr": float((eq.iloc[-1] / eq.iloc[0]) ** (365 / max((eq.index[-1] - eq.index[0]).days, 1)) - 1),
        "sharpe": float(rets.mean() / rets.std() * np.sqrt(252)) if rets.std() > 0 else 0.0,
        "max_drawdown": float(-(eq / eq.cummax() - 1).min()),
        "profit_factor": float(wins / losses) if losses > 0 else float("inf"),
        "round_trips": len(closed),
        "win_rate": float(np.mean([p > 0 for p in closed])) if closed else 0.0,
        "beta": float(np.cov(both.iloc[:, 0], both.iloc[:, 1])[0, 1] / both.iloc[:, 1].var()) if len(both) > 2 else 0.0,
    }


def verdict(s: dict) -> dict[str, bool]:
    b = config.PASS_BAR
    return {
        f"profit factor > {b['profit_factor']}": s["profit_factor"] > b["profit_factor"],
        f"Sharpe > {b['sharpe']}": s["sharpe"] > b["sharpe"],
        f"max drawdown < {b['max_drawdown']:.0%}": s["max_drawdown"] < b["max_drawdown"],
        f"round trips >= {b['min_round_trips']}": s["round_trips"] >= b["min_round_trips"],
        f"|beta to SPY| < {b['max_abs_beta']}": abs(s["beta"]) < b["max_abs_beta"],
    }


def main() -> None:
    print("Listing assets...")
    symbols = data.candidate_symbols(data.list_assets())
    print(f"{len(symbols)} candidate symbols; loading daily bars {config.DATA_START}..{config.LAST_DATE}")
    bars = data.daily_bars(symbols, config.DATA_START, config.LAST_DATE)
    print("Running walk-forward simulation...")
    res = simulate(bars)
    s = score(res, bars["close"][config.BENCHMARK])
    v = verdict(s)

    out = config.OUT_DIR / "backtest"
    out.mkdir(parents=True, exist_ok=True)
    res["equity"].rename("equity").to_csv(out / "equity.csv", index_label="date")
    pd.DataFrame(res["formations"]).to_csv(out / "formations.csv", index=False)
    pd.DataFrame([{"a": t.pair.a, "b": t.pair.b, "side": t.side, "entry": t.entry_date, "exit": t.exit_date,
                   "days": t.days_held, "reason": t.exit_reason, "pnl": round(t.pnl, 2)} for t in res["trades"]]
                 ).to_csv(out / "trades.csv", index=False)
    (out / "summary.json").write_text(json.dumps({"stats": s, "pass_bar": v, "passed": all(v.values())}, indent=2))

    print("\n| metric | value |\n|---|---|")
    for k in ("total_return", "cagr", "sharpe", "max_drawdown", "profit_factor", "round_trips", "win_rate", "beta"):
        val = s[k]
        print(f"| {k} | {val:.2%} |" if k in ("total_return", "cagr", "max_drawdown", "win_rate") else f"| {k} | {val:.3f} |"
              if isinstance(val, float) else f"| {k} | {val} |")
    print("\n| pass bar | result |\n|---|---|")
    for k, ok in v.items():
        print(f"| {k} | {'PASS' if ok else 'FAIL'} |")
    print(f"\nOVERALL: {'PASS' if all(v.values()) else 'FAIL'}  (outputs in {out})")


if __name__ == "__main__":
    main()
