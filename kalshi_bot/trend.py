"""Trend-following short bot for Kalshi crypto perps.

Signal (fixed in advance, not fitted): the average sign of BTC's trailing 20, 60
and 120-day returns, in {-1, -1/3, +1/3, +1}. "short" mode holds
min(signal, 0) of equity as a short and is flat otherwise; "longshort" holds the
signal itself. Exposure never exceeds 1x equity, so there is no leverage.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

LOOKBACKS = (20, 60, 120)
TAKER_FEE = 0.0012        # 0.12% of notional per side, Kalshi perps entry tier (verify in your account)
SLIPPAGE = 0.0005         # allowance for crossing the spread and moving the price
REBALANCE_BAND = 0.10     # ignore target changes smaller than 10% of equity


def signal(closes: pd.Series, lookbacks=LOOKBACKS) -> pd.Series:
    """Trend score per day using closes up to and including that day."""
    signs = [np.sign(closes / closes.shift(n) - 1) for n in lookbacks]
    return (sum(signs) / len(lookbacks)).where(closes.shift(max(lookbacks)).notna())


def target(score: float, mode: str) -> float:
    if not math.isfinite(score):
        return 0.0
    return min(score, 0.0) if mode == "short" else score


def backtest(closes: pd.Series, mode: str, funding: pd.Series | None = None,
             cost: float = TAKER_FEE + SLIPPAGE, band: float = REBALANCE_BAND) -> pd.DataFrame:
    """Daily simulation. The weight chosen at day t's close earns day t+1's return.

    `funding` is the daily sum of funding rates (positive: longs pay shorts),
    indexed like `closes`; missing days count as zero.
    """
    score = signal(closes)
    rets = closes.pct_change().fillna(0.0).to_numpy()
    fund = (funding.reindex(closes.index).fillna(0.0).to_numpy() if funding is not None
            else np.zeros(len(closes)))
    weight, equity = 0.0, 1.0
    rows = []
    for i in range(len(closes)):
        # P&L for holding yesterday's weight through today.
        equity *= 1 + weight * rets[i] - weight * fund[i]
        weight *= (1 + rets[i]) / (1 + weight * rets[i]) if weight else 1.0  # drift with price
        want = target(score.iloc[i], mode)
        traded = 0.0
        if abs(want - weight) >= band or (want == 0 and weight != 0):
            traded = abs(want - weight)
            equity *= 1 - traded * cost
            weight = want
        rows.append((closes.index[i], equity, weight, traded))
    return pd.DataFrame(rows, columns=["date", "equity", "weight", "traded"]).set_index("date")


def stats(equity: pd.Series) -> dict:
    daily = equity.pct_change().dropna()
    years = (equity.index[-1] - equity.index[0]).days / 365.25
    vol = daily.std() * math.sqrt(365)
    return {
        "cagr": (equity.iloc[-1] / equity.iloc[0]) ** (1 / years) - 1 if years > 0 else float("nan"),
        "total": equity.iloc[-1] / equity.iloc[0] - 1,
        "vol": vol,
        "sharpe": daily.mean() * 365 / vol if vol else float("nan"),
        "max_dd": (equity / equity.cummax() - 1).min(),
    }


@dataclass(frozen=True)
class Trade:
    side: str          # "bid" (buy) or "ask" (sell)
    count: int
    reduce_only: bool


def plan(target_weight: float, equity: float, held: int, contract_value: float,
         max_notional: float) -> list[Trade]:
    """Orders that move `held` contracts to the target, never flipping in one order.

    A flip (long to short or back) is split into a reduce-only close and a new order.
    """
    notional = min(abs(target_weight) * equity, max_notional)
    want = int(math.copysign(int(notional / contract_value), target_weight)) if target_weight else 0
    if want == held:
        return []
    trades = []
    if held and (want == 0 or (want > 0) != (held > 0)):
        trades.append(Trade("ask" if held > 0 else "bid", abs(held), True))
        held = 0
    diff = want - held
    if diff:
        reducing = held != 0 and abs(want) < abs(held)
        trades.append(Trade("bid" if diff > 0 else "ask", abs(diff), reducing))
    return trades
