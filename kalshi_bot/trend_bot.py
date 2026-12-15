"""Once a day: compute the trend target and move the Kalshi BTC perp position to it."""
from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd

from . import config, spot, trend
from .perps import Perps


def current_score(now: datetime | None = None) -> tuple[float, pd.Timestamp]:
    """Trend score from completed UTC days only."""
    now = now or datetime.now(timezone.utc)
    today = pd.Timestamp(now).tz_convert(None).normalize()
    closes = spot.daily_closes(now - pd.Timedelta(days=max(trend.LOOKBACKS) + 40), now)
    closes = closes[closes.index < today]
    return float(trend.signal(closes).iloc[-1]), closes.index[-1]


def limit_price(side: str, bid: float, ask: float, tick: float = 0.0001) -> float:
    """Marketable limit: a little through the touch, rounded onto the tick grid away from the book."""
    if side == "bid":
        raw = ask * (1 + config.PERP_LIMIT_SLIPPAGE)
        return round(-(-raw // tick) * tick, 4)
    raw = bid * (1 - config.PERP_LIMIT_SLIPPAGE)
    return round((raw // tick) * tick, 4)


def run_once(mode: str, demo: bool, trade: bool, dry_equity: float = 1000.0) -> None:
    score, asof = current_score()
    weight = trend.target(score, mode)
    ticker = config.PERP_TICKER["demo" if demo else "prod"]
    if trade:
        client = Perps.from_env(demo)
        equity, held = client.equity(), int(client.position(ticker))
    else:
        client = Perps("https://api.elections.kalshi.com/trade-api/v2")  # public market data
        ticker = config.PERP_TICKER["prod"]
        equity, held = dry_equity, 0
    bid, ask = client.best_bid_ask(ticker)
    mid = (bid + ask) / 2
    trades = trend.plan(weight, equity, held, mid, config.PERP_MAX_NOTIONAL)
    label = ("DEMO" if demo else "LIVE") if trade else f"DRY RUN, pretend equity ${dry_equity:,.0f}"
    print(f"[{label}] {ticker} bid {bid:.4f} ask {ask:.4f} (BTC ~${mid * 10_000:,.0f}); "
          f"trend score {score:+.2f} as of {asof.date()} close -> target {weight:+.0%} of equity "
          f"(max ${config.PERP_MAX_NOTIONAL:,.0f}); equity ${equity:,.2f}; holding {held} contracts")
    if not trades:
        print("On target. Nothing to do.")
        return
    for t in trades:
        price = limit_price(t.side, bid, ask)
        action = {"bid": "BUY", "ask": "SELL"}[t.side]
        print(f"  {action} {t.count} @ limit {price:.4f}{' (reduce only)' if t.reduce_only else ''}")
        if trade:
            result = client.order(ticker, t.side, t.count, price, t.reduce_only)
            print(f"    filled {result.get('fill_count')} avg {result.get('average_fill_price')}")
    if not trade:
        print("Dry run: no orders placed.")
