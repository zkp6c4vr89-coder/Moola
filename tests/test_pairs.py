import numpy as np
import pandas as pd
import pytest

from pairs import backtest, config, strategy
from pairs.selection import Pair, benjamini_hochberg, form_pairs, half_life, shortlist


def ou(n, phi, sigma, rng):
    x = np.zeros(n)
    for t in range(1, n):
        x[t] = phi * x[t - 1] + sigma * rng.standard_normal()
    return x


@pytest.fixture
def market():
    """A cointegrated pair (A ~ 1.5 x B), an untradeable near-duplicate of B, and 6 unrelated random walks."""
    rng = np.random.default_rng(7)
    n = 300
    idx = pd.bdate_range("2020-01-01", periods=n)
    log_b = np.log(50) + np.cumsum(0.012 * rng.standard_normal(n))
    cols = {
        "BBB": np.exp(log_b),
        "AAA": np.exp(0.3 + 1.5 * log_b + ou(n, 0.85, 0.02, rng)),        # half-life about 4 days
        "DUP": np.exp(log_b + 0.0002 * rng.standard_normal(n)),           # same thing as BBB: spread < costs
    }
    for k in range(6):
        cols[f"R{k}"] = np.exp(np.log(40) + np.cumsum(0.015 * rng.standard_normal(n)))
    close = pd.DataFrame(cols, index=idx)
    volume = pd.DataFrame(1e6, index=idx, columns=close.columns)        # $40M+ a day: passes liquidity
    return close, volume


def test_half_life_recovers_known_value():
    rng = np.random.default_rng(1)
    phi = 0.9
    assert half_life(ou(5000, phi, 1.0, rng)) == pytest.approx(-np.log(2) / np.log(phi), rel=0.15)


def test_benjamini_hochberg():
    p = np.array([0.001, 0.008, 0.039, 0.041, 0.6])
    assert list(benjamini_hochberg(p, 0.05)) == [True, True, False, False, False]
    assert not benjamini_hochberg(np.array([0.2, 0.5]), 0.05).any()


def test_shortlist_skips_untradeable_duplicates(market):
    close, _ = market
    pairs = shortlist(close, 50)
    assert ("BBB", "DUP") not in pairs and ("DUP", "BBB") not in pairs


def test_formation_finds_the_real_pair_and_nothing_spurious(market):
    close, volume = market
    pairs = form_pairs(close, volume, close.index[-1] + pd.Timedelta(days=1))
    # DUP is a copy of BBB, so AAA/DUP is as real as AAA/BBB; each symbol may be used once, so exactly one.
    assert len(pairs) == 1 and pairs[0].a == "AAA" and pairs[0].b in ("BBB", "DUP")
    p = pairs[0]
    assert p.beta == pytest.approx(1.5, rel=0.1)
    assert config.HALF_LIFE_RANGE[0] <= p.half_life <= config.HALF_LIFE_RANGE[1]


def test_signal_rules():
    p = Pair("A", "B", beta=1.0, mean=0.0, std=0.1, half_life=5, pvalue=0.001, formed=pd.Timestamp("2020-01-01"))
    assert strategy.entry_side(-2.1) == 1 and strategy.entry_side(2.1) == -1 and strategy.entry_side(1.9) == 0
    assert strategy.exit_reason(p, -0.4, 1, 1) == "revert"
    assert strategy.exit_reason(p, 0.8, 1, 1) == "revert"         # reverted past the mean: still a win
    assert strategy.exit_reason(p, -3.6, 1, 1) == "stop"
    assert strategy.exit_reason(p, 3.6, -1, 1) == "stop"
    assert strategy.exit_reason(p, -2.5, 1, 15) == "time"          # 3 x half-life
    assert strategy.exit_reason(p, -2.5, 1, 14) is None


def test_leg_sizing_is_beta_neutral_whole_shares():
    p = Pair("A", "B", beta=1.5, mean=0, std=0.1, half_life=5, pvalue=0.001, formed=pd.Timestamp("2020-01-01"))
    sa, sb = strategy.leg_shares(p, 1, 100_000, price_a=40.0, price_b=30.0)
    assert sa > 0 > sb and isinstance(sa, int)
    assert abs(sb) * 30.0 / (sa * 40.0) == pytest.approx(1.5, rel=0.02)
    assert strategy.leg_shares(p, 1, 100, price_a=4000.0, price_b=30.0) is None


def test_sell_fees_round_up_and_include_short_sales():
    assert backtest.fill_cost(-1, 100.0) == pytest.approx(0.05 + 0.01 + 0.01)
    assert backtest.fill_cost(1, 100.0) == pytest.approx(0.05)


def test_walk_forward_uses_only_past_data_and_flat_without_pairs(market):
    close, volume = market
    bars = {"close": close, "open": close.shift(1).fillna(close), "volume": volume}
    seen = []

    def spy_form(c, v, d):
        assert c.index.max() < d and v.index.max() < d          # formation never sees the formation day
        seen.append(d)
        return []

    old = config.FIRST_FORMATION
    config.FIRST_FORMATION = "2020-06-01"
    try:
        res = backtest.simulate(bars, form=spy_form)
    finally:
        config.FIRST_FORMATION = old
    assert seen and all(d.day <= 7 for d in seen)                 # first trading day of each month
    assert (res["equity"] == config.INITIAL_EQUITY).all() and not res["trades"]


def test_walk_forward_trades_a_real_pair_and_pays_costs(market):
    close, volume = market
    bars = {"close": close, "open": close, "volume": volume}
    pair = Pair("AAA", "BBB", 1.5, *(lambda s: (s.mean(), s.std()))(np.log(close.AAA) - 1.5 * np.log(close.BBB)),
                half_life=4.0, pvalue=0.001, formed=close.index[0])
    old = config.FIRST_FORMATION
    config.FIRST_FORMATION = "2020-03-01"
    try:
        res = backtest.simulate(bars, form=lambda c, v, d: [pair])
    finally:
        config.FIRST_FORMATION = old
    closed = [t for t in res["trades"] if t.exit_reason != "open at end"]
    assert closed, "the synthetic mean-reverting pair should trade"
    for t in closed:
        assert t.entry_date > t.entry_signal                          # fills the day after the signal
        assert set(t.shares) == {"AAA", "BBB"} and np.sign(t.shares["AAA"]) == -np.sign(t.shares["BBB"])
    s = backtest.score(res, close["BBB"])
    assert s["round_trips"] == len(closed)
