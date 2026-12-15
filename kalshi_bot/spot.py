"""BTC-USD spot from Coinbase, a constituent of the CF Benchmarks index Kalshi settles on."""
from __future__ import annotations

import time
from datetime import datetime, timezone

import pandas as pd
import requests

BASE = "https://api.exchange.coinbase.com/products/BTC-USD"


def _get(path: str, **params):
    for attempt in range(6):
        resp = requests.get(BASE + path, params=params, timeout=30, headers={"User-Agent": "kalshi-bot"})
        if resp.status_code == 429 or resp.status_code >= 500:
            time.sleep(1 + attempt)
            continue
        resp.raise_for_status()
        return resp.json()
    resp.raise_for_status()


def price() -> float:
    t = _get("/ticker")
    return (float(t["bid"]) + float(t["ask"])) / 2


def minute_closes(start: datetime, end: datetime) -> pd.Series:
    """One-minute closes indexed by the *end* of each minute (UTC), so a value at t was known at t."""
    rows = []
    cursor = start
    while cursor < end:
        chunk_end = min(cursor + pd.Timedelta(minutes=300), end)
        rows += _get("/candles", granularity=60, start=cursor.isoformat(), end=chunk_end.isoformat())
        cursor = chunk_end
        time.sleep(0.15)
    if not rows:
        return pd.Series(dtype=float)
    frame = pd.DataFrame(rows, columns=["time", "low", "high", "open", "close", "volume"])
    frame = frame.drop_duplicates("time").sort_values("time")
    index = pd.to_datetime(frame["time"] + 60, unit="s", utc=True)
    series = pd.Series(frame["close"].to_numpy(float), index=index, name="btc")
    # Minutes with no trades are missing from Coinbase; carry the last price forward.
    full = pd.date_range(series.index[0], series.index[-1], freq="1min")
    return series.reindex(full).ffill()


def recent_minutes(minutes: int) -> pd.Series:
    end = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    return minute_closes(end - pd.Timedelta(minutes=minutes), end)


def daily_closes(start: datetime, end: datetime) -> pd.Series:
    """Daily BTC-USD closes, indexed by the UTC day the candle covers (close at the end of that day)."""
    rows, cursor = [], start
    while cursor < end:
        chunk_end = min(cursor + pd.Timedelta(days=299), end)
        rows += _get("/candles", granularity=86400, start=cursor.isoformat(), end=chunk_end.isoformat())
        cursor = chunk_end
        time.sleep(0.2)
    frame = pd.DataFrame(rows, columns=["time", "low", "high", "open", "close", "volume"])
    frame = frame.drop_duplicates("time").sort_values("time")
    index = pd.to_datetime(frame["time"], unit="s", utc=True).dt.tz_localize(None)
    return pd.Series(frame["close"].to_numpy(float), index=index, name="btc")
