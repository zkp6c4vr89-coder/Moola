"""Universe listing and daily bars for the whole shortable US market, cached on disk.

Uses Alpaca's REST assets endpoint directly: alpaca-py's Exchange enum rejects newer venues (e.g. TXSE).
"""
import re
from datetime import datetime, timedelta, timezone

import pandas as pd
import requests
from alpaca.data.enums import Adjustment, DataFeed
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockBarsRequest
from alpaca.data.timeframe import TimeFrame

from pairs import config

CHUNK = 200


def list_assets() -> pd.DataFrame:
    key, secret = config.credentials(data_only=True)
    r = requests.get("https://paper-api.alpaca.markets/v2/assets",
                     params={"status": "active", "asset_class": "us_equity"},
                     headers={"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret}, timeout=60)
    r.raise_for_status()
    return pd.DataFrame(r.json())


def candidate_symbols(assets: pd.DataFrame) -> list[str]:
    """Static filters; liquidity and volatility are re-checked per formation window."""
    lev = re.compile(config.LEVERAGED_PATTERN, re.I)
    ok = assets[assets["tradable"] & assets["shortable"] & assets["easy_to_borrow"] & assets["marginable"]
                & assets["exchange"].isin(config.EXCHANGES)]
    ok = ok[~ok["name"].fillna("").str.contains(lev)]
    ok = ok[ok["symbol"].str.fullmatch(r"[A-Z]+")]  # skip units, warrants, preferreds (BRK.B, ABC.WS, ...)
    return sorted(set(ok["symbol"]) | {config.BENCHMARK})


def daily_bars(symbols: list[str], start: str, end: str) -> dict[str, pd.DataFrame]:
    """Wide frames {open, close, volume}: rows = ET dates, columns = symbols. Fetched once, then cached."""
    config.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = config.CACHE_DIR / f"daily_{start}_{end}.pkl"
    cached = pd.read_pickle(path) if path.exists() else {"open": pd.DataFrame(), "close": pd.DataFrame(),
                                                         "volume": pd.DataFrame(), "fetched": set()}
    missing = [s for s in symbols if s not in cached["fetched"]]
    if missing:
        key, secret = config.credentials(data_only=True)
        client = StockHistoricalDataClient(key, secret)
        s = datetime.fromisoformat(start).replace(tzinfo=timezone.utc)
        e = datetime.fromisoformat(end).replace(tzinfo=timezone.utc) + timedelta(days=1)
        for i in range(0, len(missing), CHUNK):
            chunk = missing[i:i + CHUNK]
            df = client.get_stock_bars(StockBarsRequest(symbol_or_symbols=chunk, timeframe=TimeFrame.Day, start=s,
                                                        end=e, adjustment=Adjustment.ALL, feed=DataFeed.SIP)).df
            if not df.empty:
                df = df.reset_index()
                df["date"] = pd.to_datetime(df["timestamp"]).dt.tz_convert(config.ET).dt.tz_localize(None).dt.normalize()
                for field in ("open", "close", "volume"):
                    wide = df.pivot_table(index="date", columns="symbol", values=field, aggfunc="last")
                    cached[field] = pd.concat([cached[field], wide], axis=1)
            cached["fetched"] |= set(chunk)
            pd.to_pickle(cached, path)  # checkpoint, so an interrupted download resumes
            print(f"  bars: {min(i + CHUNK, len(missing))}/{len(missing)} symbols", flush=True)
    end_ts = pd.Timestamp(end)
    return {f: cached[f].loc[:end_ts].sort_index().reindex(columns=[c for c in symbols if c in cached[f].columns])
            for f in ("open", "close", "volume")}
