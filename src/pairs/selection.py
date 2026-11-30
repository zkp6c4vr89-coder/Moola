"""Monthly pair formation (pure functions): liquidity filter, distance shortlist, Engle-Granger
cointegration with Benjamini-Hochberg FDR control, half-life and cost filters. See plans/pairs-trading.md."""
from dataclasses import dataclass

import numpy as np
import pandas as pd
from statsmodels.tsa.stattools import coint

from pairs import config


@dataclass(frozen=True)
class Pair:
    a: str
    b: str
    beta: float          # log A ~ alpha + beta * log B
    mean: float          # of the spread log A - beta * log B over the formation window
    std: float
    half_life: float     # trading days
    pvalue: float
    formed: pd.Timestamp


def liquid(close: pd.DataFrame, volume: pd.DataFrame) -> list[str]:
    coverage = close.notna().mean()
    dollar_vol = (close * volume).median()
    annual_vol = np.log(close).diff().std() * np.sqrt(252)
    ok = ((coverage >= config.MIN_COVERAGE) & (close.median() >= config.MIN_PRICE)
          & (dollar_vol >= config.MIN_MEDIAN_DOLLAR_VOLUME) & (annual_vol >= config.MIN_ANNUAL_VOL))
    return list(ok[ok].index)


def shortlist(close: pd.DataFrame, n: int) -> list[tuple[str, str]]:
    """Distance method on normalized cumulative log returns, skipping pairs too tight to trade."""
    logp = np.log(close.ffill().bfill())
    x = (logp - logp.iloc[0]).to_numpy().T                       # securities x days
    sq = (x ** 2).sum(axis=1)
    ssd = sq[:, None] + sq[None, :] - 2 * x @ x.T                # sum of squared differences
    xc = x - x.mean(axis=1, keepdims=True)
    cov = xc @ xc.T / (x.shape[1] - 1)
    diff_var = np.diag(cov)[:, None] + np.diag(cov)[None, :] - 2 * cov
    tradeable = diff_var >= (config.SPREAD_STD_COST_MULT * config.ROUND_TRIP_COST) ** 2
    i, j = np.triu_indices(len(x), k=1)
    keep = tradeable[i, j]
    i, j, d = i[keep], j[keep], ssd[i[keep], j[keep]]
    order = np.argsort(d, kind="stable")[:n]
    cols = list(close.columns)
    return [(cols[i[k]], cols[j[k]]) for k in order]


def half_life(spread: np.ndarray) -> float:
    """From the AR(1) fit  d(s_t) = lam * s_(t-1) + c :  half-life = -ln 2 / lam."""
    lag, delta = spread[:-1], np.diff(spread)
    lam = np.polyfit(lag, delta, 1)[0]
    return float(-np.log(2) / lam) if lam < 0 else float("inf")


def benjamini_hochberg(pvalues: np.ndarray, alpha: float) -> np.ndarray:
    p = np.asarray(pvalues, dtype=float)
    m = len(p)
    if m == 0:
        return np.zeros(0, dtype=bool)
    order = np.argsort(p)
    passed = p[order] <= alpha * np.arange(1, m + 1) / m
    k = np.nonzero(passed)[0].max() + 1 if passed.any() else 0
    mask = np.zeros(m, dtype=bool)
    mask[order[:k]] = True
    return mask


def form_pairs(close: pd.DataFrame, volume: pd.DataFrame, formed: pd.Timestamp) -> list[Pair]:
    """close/volume: the formation window only (rows strictly before the formation date)."""
    window = close.iloc[-config.FORMATION_DAYS:]
    syms = liquid(window, volume.iloc[-config.FORMATION_DAYS:])
    if len(syms) < 2:
        return []
    window = window[syms].ffill().bfill()
    cands = shortlist(window, config.SHORTLIST)
    logp = np.log(window)
    tested = []
    for a, b in cands:
        la, lb = logp[a].to_numpy(), logp[b].to_numpy()
        pvalue = float(coint(la, lb, trend="c", autolag="aic")[1])
        beta = float(np.polyfit(lb, la, 1)[0])
        tested.append((a, b, beta, la - beta * lb, pvalue))
    significant = benjamini_hochberg(np.array([t[4] for t in tested]), config.FDR_ALPHA)

    lo, hi = config.HALF_LIFE_RANGE
    chosen, used = [], set()
    for (a, b, beta, spread, pvalue), sig in sorted(zip(tested, significant), key=lambda t: t[0][4]):
        if not sig or beta <= 0 or a in used or b in used:
            continue
        hl = half_life(spread)
        if not lo <= hl <= hi or spread.std() < config.SPREAD_STD_COST_MULT * config.ROUND_TRIP_COST:
            continue
        chosen.append(Pair(a, b, beta, float(spread.mean()), float(spread.std()), hl, pvalue, formed))
        used |= {a, b}
        if len(chosen) == config.PAIRS_PER_FORMATION:
            break
    return chosen
