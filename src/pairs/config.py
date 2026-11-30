"""Pairs-trading settings. Every number here is pre-registered in plans/pairs-trading.md:
change one only through a new, dated plan amendment made before seeing results."""
import os
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
CACHE_DIR = ROOT / "data_cache" / "pairs"
OUT_DIR = ROOT / "logs" / "pairs"
ET = ZoneInfo("America/New_York")

load_dotenv(ROOT / ".env")

# --- Universe ----------------------------------------------------------------------
EXCHANGES = {"NYSE", "NASDAQ", "ARCA", "AMEX", "BATS"}
LEVERAGED_PATTERN = r"\b(?:2x|3x|ultra|ultrapro|leveraged|inverse|bull|bear|short|-1x|daily target|direxion daily)\b"
MIN_PRICE = 5.0
MIN_MEDIAN_DOLLAR_VOLUME = 10e6
MIN_COVERAGE = 0.95
MIN_ANNUAL_VOL = 0.05                # amendment 1: drop flat, cash-like securities

# --- Formation (monthly, trailing window) --------------------------------------------
FORMATION_DAYS = 252
SHORTLIST = 300
FDR_ALPHA = 0.05
HALF_LIFE_RANGE = (2.0, 30.0)        # trading days
ROUND_TRIP_COST = 4 * 5e-4           # amendment 1: two legs, in and out, 5 bps each, in log terms
SPREAD_STD_COST_MULT = 4.0
PAIRS_PER_FORMATION = 10

# --- Signals -----------------------------------------------------------------------------
ENTRY_Z = 2.0
EXIT_Z = 0.5
STOP_Z = 3.5
TIME_STOP_HALF_LIVES = 3.0

# --- Sizing ------------------------------------------------------------------------------
MAX_OPEN_PAIRS = 5
PAIR_GROSS_FRACTION = 0.20

# --- Costs -------------------------------------------------------------------------------
COST_BPS = 5.0                       # half spread + slippage, per leg per side
SEC_FEE_RATE = 0.0000278             # on sell notional, short sales included
TAF_PER_SHARE = 0.000166
TAF_MAX = 8.30
BORROW_RATE = 0.005                  # per year on short notional

# --- Test design ---------------------------------------------------------------------------
DATA_START = "2016-01-01"
FIRST_FORMATION = "2017-01-01"
LAST_DATE = "2026-10-30"
INITIAL_EQUITY = 100_000.0
BENCHMARK = "SPY"
PASS_BAR = {"profit_factor": 1.2, "sharpe": 0.8, "max_drawdown": 0.15, "min_round_trips": 60, "max_abs_beta": 0.2}


def credentials(data_only: bool = False) -> tuple[str, str]:
    """Trading needs the pairs bot's own keys; research may fall back to Moola's for market data."""
    key, secret = os.environ.get("PAIRS_ALPACA_API_KEY"), os.environ.get("PAIRS_ALPACA_SECRET_KEY")
    if data_only and not (key and secret):
        key, secret = os.environ.get("ALPACA_API_KEY"), os.environ.get("ALPACA_SECRET_KEY")
    if not key or not secret:
        raise RuntimeError("Set PAIRS_ALPACA_API_KEY and PAIRS_ALPACA_SECRET_KEY (the third paper account).")
    return key, secret
