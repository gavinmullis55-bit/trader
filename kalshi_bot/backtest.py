"""Replay the strategy on recorded Kalshi quotes and score it against actual settlements.

Each market-minute uses the Kalshi best bid/ask at the end of that minute. The
model only sees BTC prices up to `lag` minutes earlier: with lag=1 the bot is
always a minute behind the market, which is roughly what a polling bot without
a co-located feed should expect. Fills are assumed at the quoted price for the
configured size, so results are optimistic for sizes above what was resting.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import config
from .model import decide, ewma_vol, prob_above, taker_fee


@dataclass
class Params:
    lag: int = 1
    min_edge: float = config.MIN_EDGE
    vol_mult: float = config.VOL_MULT
    contracts: int = config.CONTRACTS_PER_ORDER
    max_per_market: int = config.MAX_CONTRACTS_PER_MARKET
    max_risk_per_event: float = config.MAX_RISK_PER_EVENT
    min_left: float = config.MARKETS["hourly"]["min_left"]
    max_left: float = config.MARKETS["hourly"]["max_left"]


def vol_by_minute(btc: pd.Series, mult: float) -> pd.Series:
    values = btc.to_numpy(float)
    n = config.VOL_LOOKBACK_MIN
    out = np.full(len(values), np.nan)
    for i in range(n, len(values)):
        out[i] = ewma_vol(pd.Series(values[i - n:i + 1]), mult=mult)
    return pd.Series(out, index=btc.index)


def add_model(quotes: pd.DataFrame, btc: pd.Series, lag: int, vol_mult: float) -> pd.DataFrame:
    seen_at = quotes["ts"] - pd.Timedelta(minutes=lag)
    vols = vol_by_minute(btc, vol_mult)
    q = quotes.assign(spot=btc.reindex(seen_at).to_numpy(), vol=vols.reindex(seen_at).to_numpy())
    q = q.dropna(subset=["spot", "vol"])
    q["prob"] = [prob_above(s, k, m, v) for s, k, m, v in
                 zip(q["spot"], q["strike"], q["minutes_left"], q["vol"])]
    return q


def simulate(q: pd.DataFrame, p: Params) -> pd.DataFrame:
    """Returns one row per simulated fill."""
    window = q[(q["minutes_left"] >= p.min_left) & (q["minutes_left"] <= p.max_left)]
    window = window.sort_values(["event", "ts"])
    fills = []
    for event, rows in window.groupby("event", sort=False):
        held: dict[str, int] = {}
        risk = 0.0
        for r in rows.itertuples(index=False):
            bid = None if pd.isna(r.yes_bid) or r.yes_bid <= 0 else r.yes_bid
            ask = None if pd.isna(r.yes_ask) or r.yes_ask >= 1 else r.yes_ask
            sig = decide(r.prob, bid, ask, min_edge=p.min_edge)
            if sig is None:
                continue
            side = 1 if sig.outcome == "yes" else -1
            have = held.get(r.ticker, 0)
            if have * side < 0:
                continue  # never flip a position; just hold to settlement
            count = min(p.contracts, p.max_per_market - abs(have))
            cost = sig.price + taker_fee(sig.price)
            count = min(count, int((p.max_risk_per_event - risk) / cost))
            if count <= 0:
                continue
            won = r.yes_won if sig.outcome == "yes" else not r.yes_won
            fills.append((event, r.ticker, r.ts, r.minutes_left, sig.outcome, sig.price, sig.prob,
                           sig.edge, count, cost * count, float(won) * count - cost * count))
            held[r.ticker] = have + side * count
            risk += cost * count
    return pd.DataFrame(fills, columns=["event", "ticker", "ts", "minutes_left", "outcome", "price",
                                        "prob", "edge", "count", "cost", "pnl"])


def calibration(q: pd.DataFrame, min_left: float, max_left: float) -> pd.DataFrame:
    """Brier score of the model vs the market's own mid price, on the same market-minutes."""
    w = q[(q["minutes_left"] >= min_left) & (q["minutes_left"] <= max_left)]
    w = w.dropna(subset=["yes_bid", "yes_ask"])
    w = w[(w["yes_bid"] > 0) & (w["yes_ask"] < 1)]
    mid = (w["yes_bid"] + w["yes_ask"]) / 2
    y = w["yes_won"].astype(float)
    active = (mid > 0.05) & (mid < 0.95)
    return pd.DataFrame({
        "model": [((w["prob"] - y) ** 2).mean(), ((w["prob"][active] - y[active]) ** 2).mean()],
        "market mid": [((mid - y) ** 2).mean(), ((mid[active] - y[active]) ** 2).mean()],
    }, index=["all strikes", "mid 5%-95%"])


def summarize(fills: pd.DataFrame, days: float) -> dict:
    if fills.empty:
        return {"trades": 0}
    by_event = fills.groupby("event")["pnl"].sum()
    return {
        "trades": len(fills),
        "contracts": int(fills["count"].sum()),
        "win_rate": float((fills["pnl"] > 0).mean()),
        "avg_price": float((fills["price"] * fills["count"]).sum() / fills["count"].sum()),
        "avg_model_edge": float((fills["edge"] * fills["count"]).sum() / fills["count"].sum()),
        "realized_per_contract": float(fills["pnl"].sum() / fills["count"].sum()),
        "pnl": float(fills["pnl"].sum()),
        "pnl_per_day": float(fills["pnl"].sum() / days),
        "worst_hour": float(by_event.min()),
        "worst_day": float(fills.groupby(fills["ts"].dt.date)["pnl"].sum().min()),
        "capital_turned": float(fills["cost"].sum()),
        # Rough t-stat on per-hour P&L: is the result distinguishable from luck?
        "t_stat": float(by_event.mean() / (by_event.std(ddof=1) / np.sqrt(len(by_event))))
        if len(by_event) > 2 else float("nan"),
    }
