"""The daily trading bot: BTC + ETH trend portfolio on Kalshi perps, live or on paper.

Run it once a day shortly after 00:00 UTC. Targets only change with the daily
close, so running it more often just confirms the position.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from . import config, spot, trend
from .perps import Perps

PUBLIC = "https://api.elections.kalshi.com/trade-api/v2"
PAPER_STATE = Path(__file__).resolve().parent.parent / "results" / "paper_state.json"
PAPER_LEDGER = Path(__file__).resolve().parent.parent / "results" / "paper_ledger.csv"


def ticker(coin: str, demo: bool) -> str:
    return f"KX{coin}PERP" + ("1" if demo else "")


def coin_closes(coin: str, now: datetime) -> pd.Series:
    """Completed UTC daily closes, enough for the longest lookback plus the volatility window."""
    original = spot.BASE
    try:
        spot.BASE = f"https://api.exchange.coinbase.com/products/{coin}-USD"
        closes = spot.daily_closes(now - pd.Timedelta(days=max(trend.LOOKBACKS) + trend.VOL_WINDOW + 60), now)
    finally:
        spot.BASE = original
    return closes[closes.index < pd.Timestamp(now).tz_convert(None).normalize()]


def target_weights(now: datetime, short_only: bool = False) -> tuple[dict[str, float], pd.Timestamp]:
    """Fraction of each coin's capital share to hold (negative = short), from completed days."""
    weights, asof = {}, None
    for coin in trend.PORTFOLIO:
        closes = coin_closes(coin, now)
        w = float(trend.coin_weight(closes).iloc[-1])
        weights[coin] = min(w, 0.0) if short_only else w
        asof = closes.index[-1]
    return weights, asof


def limit_price(side: str, bid: float, ask: float, tick: float = 0.0001) -> float:
    """Marketable limit: a little through the touch, rounded onto the tick grid away from the book."""
    if side == "bid":
        return round(math.ceil(ask * (1 + config.PERP_LIMIT_SLIPPAGE) / tick - 1e-9) * tick, 4)
    return round(math.floor(bid * (1 - config.PERP_LIMIT_SLIPPAGE) / tick + 1e-9) * tick, 4)


def run_live(demo: bool, short_only: bool = False, dry_equity: float | None = None) -> None:
    """Move the account to today's targets. dry_equity set: print only, using public data."""
    now = datetime.now(timezone.utc)
    weights, asof = target_weights(now, short_only)
    dry = dry_equity is not None
    client = Perps(PUBLIC) if dry else Perps.from_env(demo)
    equity = dry_equity if dry else client.equity()
    label = f"DRY RUN, pretend equity ${equity:,.0f}" if dry else ("DEMO" if demo else "LIVE")
    print(f"[{label}] signal from {asof.date()} close; equity ${equity:,.2f}; "
          f"each coin gets half, capped at ${config.PERP_MAX_NOTIONAL:,.0f} notional")
    for coin, w in weights.items():
        t = ticker(coin, demo and not dry)
        held = 0 if dry else int(client.position(t))
        bid, ask = client.best_bid_ask(t)
        trades = trend.plan(w, equity / len(weights), held, (bid + ask) / 2, config.PERP_MAX_NOTIONAL)
        print(f"  {coin}: target {w:+.0%} of its half; holding {held} contracts; "
              f"bid {bid:.4f} ask {ask:.4f}")
        for tr in trades:
            price = limit_price(tr.side, bid, ask)
            print(f"    {'BUY' if tr.side == 'bid' else 'SELL'} {tr.count} {t} @ limit {price:.4f}"
                  f"{' (reduce only)' if tr.reduce_only else ''}")
            if not dry:
                result = client.order(t, tr.side, tr.count, price, tr.reduce_only)
                print(f"      filled {result.get('fill_count')} avg {result.get('average_fill_price')}")
        if not trades:
            print("    on target")
    if dry:
        print("Dry run: no orders placed.")


# -- paper trading -------------------------------------------------------------------

def paper_step(start_equity: float = 1000.0, now: datetime | None = None) -> dict:
    """Advance the paper account by one run, using live Kalshi perp quotes and funding.

    Accounting matches a futures account: profit is contracts x price change, funding is
    paid by longs (received by shorts) when the rate is positive, buys fill at the ask and
    sells at the bid, and every trade pays the taker fee on its notional.
    """
    now = now or datetime.now(timezone.utc)
    client = Perps(PUBLIC)
    state = (json.loads(PAPER_STATE.read_text()) if PAPER_STATE.exists() else
             {"start": now.isoformat(), "start_equity": start_equity, "equity": start_equity,
              "positions": {}, "marks": {}, "last_run": now.isoformat()})
    last_run = pd.Timestamp(state["last_run"])
    equity = state["equity"]
    quotes, funding_paid = {}, 0.0
    for coin in trend.PORTFOLIO:
        t = ticker(coin, False)
        bid, ask = client.best_bid_ask(t)
        mid = (bid + ask) / 2
        quotes[coin] = (bid, ask, mid)
        held = state["positions"].get(coin, 0)
        if held:
            equity += held * (mid - state["marks"][coin])
            for f in client.funding_history(t, int(last_run.timestamp()), int(now.timestamp())):
                if last_run < pd.Timestamp(f["funding_time"]) <= pd.Timestamp(now):
                    paid = held * float(f["mark_price"]) * float(f["funding_rate"])
                    equity -= paid
                    funding_paid += paid

    weights, asof = target_weights(now)
    trades = []
    for coin, w in weights.items():
        bid, ask, mid = quotes[coin]
        held = state["positions"].get(coin, 0)
        plan = trend.plan(w, equity / len(weights), held, mid, config.PERP_MAX_NOTIONAL * 1e6)
        for tr in plan:
            qty = tr.count if tr.side == "bid" else -tr.count
            fill = ask if tr.side == "bid" else bid
            cost = abs(qty) * (abs(fill - mid) + fill * trend.TAKER_FEE)
            equity -= cost
            held += qty
            trades.append(f"{'BUY' if qty > 0 else 'SELL'} {abs(qty)} {coin} @ {fill:.4f}")
        state["positions"][coin] = held
        state["marks"][coin] = mid

    state.update(equity=equity, last_run=now.isoformat())
    PAPER_STATE.parent.mkdir(exist_ok=True)
    PAPER_STATE.write_text(json.dumps(state, indent=1))
    row = {"time": now.isoformat(timespec="seconds"), "signal_date": str(asof.date()),
           "equity": round(equity, 2), "return_since_start": round(equity / state["start_equity"] - 1, 4),
           "funding_paid": round(funding_paid, 4),
           **{f"{c}_weight": weights[c] for c in weights},
           **{f"{c}_contracts": state["positions"][c] for c in weights},
           **{f"{c}_mid": quotes[c][2] for c in weights},
           "trades": "; ".join(trades)}
    pd.DataFrame([row]).to_csv(PAPER_LEDGER, mode="a", header=not PAPER_LEDGER.exists(), index=False)
    return row
