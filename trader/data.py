"""Daily dividend-adjusted closes from Yahoo Finance, cached on disk."""
from __future__ import annotations

import time
from pathlib import Path

import pandas as pd
import requests

CACHE_DIR = Path(__file__).resolve().parent.parent / ".cache"
URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
MAX_AGE_SECONDS = 6 * 3600


def fetch_symbol(symbol: str) -> pd.Series:
    resp = requests.get(
        URL.format(symbol=symbol),
        params={"period1": 0, "period2": 9999999999, "interval": "1d", "events": "div,splits"},
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=30,
    )
    resp.raise_for_status()
    result = resp.json()["chart"]["result"][0]
    dates = pd.to_datetime(result["timestamp"], unit="s").normalize()
    series = pd.Series(result["indicators"]["adjclose"][0]["adjclose"], index=dates, name=symbol)
    series = series.dropna()
    return series[~series.index.duplicated(keep="last")]


def load_symbol(symbol: str, refresh: bool = False) -> pd.Series:
    path = CACHE_DIR / f"{symbol}.csv"
    fresh = path.exists() and time.time() - path.stat().st_mtime < MAX_AGE_SECONDS
    if fresh and not refresh:
        return pd.read_csv(path, index_col=0, parse_dates=True)[symbol]
    series = fetch_symbol(symbol)
    CACHE_DIR.mkdir(exist_ok=True)
    series.to_frame().to_csv(path)
    return series


def load_prices(symbols: list[str], refresh: bool = False) -> pd.DataFrame:
    """Wide frame of adjusted closes, one column per symbol, NaN before a fund existed."""
    return pd.concat([load_symbol(s, refresh) for s in symbols], axis=1).sort_index()
