"""Z-score entry/exit rules for one pair (pure functions).

side = +1: long the spread (long A, short B), opened when A is cheap (z <= -ENTRY_Z).
side = -1: short the spread (short A, long B), opened when A is rich (z >= +ENTRY_Z).
Exit when the spread has reverted to within EXIT_Z of its mean, or past it. Stop only on the
losing side (|z| >= STOP_Z further from the mean); time stop after TIME_STOP_HALF_LIVES half-lives.
"""
import math

from pairs import config
from pairs.selection import Pair


def zscore(pair: Pair, price_a: float, price_b: float) -> float:
    spread = math.log(price_a) - pair.beta * math.log(price_b)
    return (spread - pair.mean) / pair.std


def entry_side(z: float) -> int:
    if z <= -config.ENTRY_Z:
        return 1
    if z >= config.ENTRY_Z:
        return -1
    return 0


def exit_reason(pair: Pair, z: float, side: int, days_held: int) -> str | None:
    if side * z >= -config.EXIT_Z:            # reverted to within the band, or beyond it
        return "revert"
    if side * z <= -config.STOP_Z:            # moved further against us
        return "stop"
    if days_held >= config.TIME_STOP_HALF_LIVES * pair.half_life:
        return "time"
    return None


def leg_shares(pair: Pair, side: int, equity: float, price_a: float, price_b: float) -> tuple[int, int] | None:
    """Whole shares for a beta-neutral pair using PAIR_GROSS_FRACTION of equity. None if a leg < 1 share."""
    gross = config.PAIR_GROSS_FRACTION * equity
    sh_a = math.floor(gross / (1 + pair.beta) / price_a)
    sh_b = math.floor(gross * pair.beta / (1 + pair.beta) / price_b)
    if sh_a < 1 or sh_b < 1:
        return None
    return side * sh_a, -side * sh_b
