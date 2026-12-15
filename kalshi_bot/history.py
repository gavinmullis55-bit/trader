"""Download and cache settled hourly BTC markets with their one-minute Kalshi quotes."""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from . import config, spot
from .kalshi import Kalshi, KalshiError

CACHE = Path(__file__).resolve().parent.parent / ".cache"
STRIKES_EACH_SIDE = 8           # $800 either side of spot at the hour's open


def settled_events(client: Kalshi, start: datetime, end: datetime) -> list[dict]:
    """Settled events whose settlement time falls in [start, end), oldest first."""
    out, cursor = [], None
    while True:
        page = client.events(config.MARKETS["hourly"]["series"], status="settled", limit=200, cursor=cursor)
        for e in page["events"]:
            t = pd.Timestamp(e["strike_date"])
            if start <= t < end:
                out.append({"event": e["event_ticker"], "close": t})
        cursor = page.get("cursor")
        oldest = min((pd.Timestamp(e["strike_date"]) for e in page["events"]), default=None)
        if not cursor or oldest is None or oldest < start:
            return sorted(out, key=lambda e: e["close"])
        time.sleep(0.3)


def strike_ticker(event: str, strike: float) -> str:
    return f"{event}-T{strike - 0.01:.2f}"


def load_event(client: Kalshi, event: str, close: pd.Timestamp, btc: pd.Series) -> dict | None:
    path = CACHE / "events" / f"{event}.json"
    if path.exists():
        return json.loads(path.read_text())
    opened = close - pd.Timedelta(minutes=60)
    ref = btc.asof(opened)
    if pd.isna(ref):
        return None
    center = round(ref / config.STRIKE_STEP) * config.STRIKE_STEP
    strikes = [center + i * config.STRIKE_STEP for i in range(-STRIKES_EACH_SIDE, STRIKES_EACH_SIDE + 1)]
    tickers = [strike_ticker(event, k) for k in strikes]
    try:
        market = client.markets(event, limit=1)
        candles = client.candlesticks(tickers, int(opened.timestamp()), int(close.timestamp()))
    except KalshiError as exc:
        print(f"  skip {event}: {exc}", file=sys.stderr)
        return None
    if not market or market[0].get("expiration_value") in (None, ""):
        return None
    record = {
        "event": event,
        "close": close.isoformat(),
        "settle_value": float(market[0]["expiration_value"]),
        "markets": {t: [_compact(c) for c in candles.get(t, [])] for t in tickers},
        "strikes": dict(zip(tickers, strikes)),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record))
    return record


def _compact(c: dict) -> list:
    num = lambda d, k: None if d is None or d.get(k) is None else float(d[k])
    return [c["end_period_ts"], num(c.get("yes_bid"), "close_dollars"),
            num(c.get("yes_ask"), "close_dollars"), float(c.get("volume_fp") or 0)]


def btc_minutes(start: datetime, end: datetime) -> pd.Series:
    path = CACHE / "btc_1m.csv"
    have = pd.read_csv(path, index_col=0, parse_dates=True)["btc"] if path.exists() else pd.Series(dtype=float)
    if have.empty or have.index[0] > start or have.index[-1] < end - pd.Timedelta(minutes=2):
        print(f"Downloading Coinbase BTC-USD minutes {start:%Y-%m-%d} to {end:%Y-%m-%d}...", file=sys.stderr)
        fresh = spot.minute_closes(start, end)
        have = pd.concat([have, fresh])
        have = have[~have.index.duplicated(keep="last")].sort_index()
        CACHE.mkdir(exist_ok=True)
        have.rename("btc").to_frame().to_csv(path)
    return have[(have.index >= start) & (have.index <= end)]


def load_15m(days: int, end: datetime | None = None) -> tuple[pd.DataFrame, pd.Series]:
    """Same output as `load`, for the 15-minute up/down series (one market per window)."""
    spec = config.MARKETS["15m"]
    end = end or datetime.now(timezone.utc)
    start = end - pd.Timedelta(days=days)
    btc = btc_minutes(start - pd.Timedelta(minutes=config.VOL_LOOKBACK_MIN + 60), end)
    client = Kalshi()
    path = CACHE / "15m.json"
    cache = json.loads(path.read_text()) if path.exists() else {}

    markets, cursor = [], None
    try:
        while True:
            page = client.series_markets(spec["series"], "settled", cursor=cursor,
                                         min_close_ts=int(start.timestamp()))
            markets += [m for m in page["markets"] if m.get("expiration_value") not in (None, "")]
            cursor = page.get("cursor")
            if not cursor or not page["markets"]:
                break
            time.sleep(0.3)
    except KalshiError as exc:
        print(f"  market listing failed ({exc}); using cached windows only", file=sys.stderr)
        markets = [{"ticker": t, "close_time": r["close"]} for t, r in cache.items()
                   if pd.Timestamp(r["close"]) >= start]
    markets = sorted({m["ticker"]: m for m in markets}.values(), key=lambda m: m["close_time"])
    todo = [m for m in markets if m["ticker"] not in cache]
    print(f"{len(markets)} settled {spec['series']} markets, {len(todo)} to download", file=sys.stderr)

    batch = 25  # the request is charged tickers x minutes spanned, capped at 10,000
    for i in range(0, len(todo), batch):
        group = todo[i:i + batch]
        t0 = int(pd.Timestamp(group[0]["open_time"]).timestamp())
        t1 = int(pd.Timestamp(group[-1]["close_time"]).timestamp())
        span = (t1 - t0) // 60
        if span * len(group) > 10_000:   # a gap in the listing; fall back to one at a time
            parts = [[m] for m in group]
        else:
            parts = [group]
        for part in parts:
            a = int(pd.Timestamp(part[0]["open_time"]).timestamp())
            b = int(pd.Timestamp(part[-1]["close_time"]).timestamp())
            try:
                candles = client.candlesticks([m["ticker"] for m in part], a, b)
            except KalshiError as exc:
                print(f"  skip {part[0]['ticker']}..: {exc}", file=sys.stderr)
                continue
            for m in part:
                lo = pd.Timestamp(m["open_time"]).timestamp()
                hi = pd.Timestamp(m["close_time"]).timestamp()
                cache[m["ticker"]] = {
                    "strike": float(m["floor_strike"]), "settle_value": float(m["expiration_value"]),
                    "close": m["close_time"], "yes_won": m["result"] == "yes",
                    "candles": [_compact(c) for c in candles.get(m["ticker"], []) if lo < c["end_period_ts"] <= hi],
                }
            time.sleep(0.3)
        if i // batch % 20 == 0:
            print(f"  {i + len(group)}/{len(todo)}", file=sys.stderr)
            CACHE.mkdir(exist_ok=True)
            path.write_text(json.dumps(cache))
    CACHE.mkdir(exist_ok=True)
    path.write_text(json.dumps(cache))

    rows = []
    for m in markets:
        rec = cache.get(m["ticker"])
        if not rec:
            continue
        close = pd.Timestamp(rec["close"])
        for ts, bid, ask, vol in rec["candles"]:
            rows.append((m["ticker"], m["ticker"], rec["strike"], ts, bid, ask, vol, rec["settle_value"],
                         close, rec["yes_won"]))
    frame = pd.DataFrame(rows, columns=["event", "ticker", "strike", "ts", "yes_bid", "yes_ask", "volume",
                                        "settle_value", "close", "yes_won"])
    frame["ts"] = pd.to_datetime(frame["ts"], unit="s", utc=True)
    frame["minutes_left"] = (frame["close"] - frame["ts"]).dt.total_seconds() / 60
    return frame, btc


def load(days: int, end: datetime | None = None) -> tuple[pd.DataFrame, pd.Series]:
    """Quotes for every near-the-money market of the last `days` days, plus BTC minutes.

    Returns a frame with one row per market-minute: event, ticker, strike, ts
    (end of the minute, UTC), yes_bid, yes_ask, volume, settle_value, minutes_left.
    """
    end = end or datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    start = end - pd.Timedelta(days=days)
    btc = btc_minutes(start - pd.Timedelta(minutes=config.VOL_LOOKBACK_MIN + 60), end)
    client = Kalshi()
    try:
        events = settled_events(client, start, end)
    except KalshiError as exc:
        print(f"  event listing failed ({exc}); using cached events only", file=sys.stderr)
        events = []
        for f in sorted((CACHE / "events").glob("*.json")):
            close = pd.Timestamp(json.loads(f.read_text())["close"])
            if start <= close < end:
                events.append({"event": f.stem, "close": close})
    print(f"{len(events)} settled {config.MARKETS["hourly"]["series"]} events", file=sys.stderr)
    rows = []
    for i, e in enumerate(events):
        cached = (CACHE / "events" / f"{e['event']}.json").exists()
        record = load_event(client, e["event"], e["close"], btc)
        if not cached:
            time.sleep(0.4)
            if i % 50 == 0:
                print(f"  {i}/{len(events)} {e['event']}", file=sys.stderr)
        if not record:
            continue
        close = pd.Timestamp(record["close"])
        for ticker, candles in record["markets"].items():
            for ts, bid, ask, vol in candles:
                rows.append((record["event"], ticker, record["strikes"][ticker], ts, bid, ask, vol,
                             record["settle_value"], close))
    frame = pd.DataFrame(rows, columns=["event", "ticker", "strike", "ts", "yes_bid", "yes_ask",
                                        "volume", "settle_value", "close"])
    frame["ts"] = pd.to_datetime(frame["ts"], unit="s", utc=True)
    frame["minutes_left"] = (frame["close"] - frame["ts"]).dt.total_seconds() / 60
    frame["yes_won"] = frame["settle_value"] > frame["strike"] - 0.01
    return frame, btc
