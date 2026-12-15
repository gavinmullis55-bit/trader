"""Daily-resolution backtest with no look-ahead.

The signal is computed on the last close of each month and the portfolio is
rebalanced at the close of the *next* trading day, paying `cost_bps` on every
dollar traded. Between rebalances the weights drift with prices.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import config
from .strategy import target_weights


def run(prices: pd.DataFrame, cost_bps: float = config.COST_BPS, **strategy_kwargs) -> pd.DataFrame:
    """Returns a frame indexed by date with columns `equity` and `turnover`."""
    prices = prices.sort_index()
    returns = prices.pct_change(fill_method=None).fillna(0.0)
    period = prices.index.to_period("M")
    is_month_end = np.append(period[1:] != period[:-1], False)

    weights = pd.Series(0.0, index=prices.columns)
    pending = None
    equity = 1.0
    started = False
    rows = []
    for i, date in enumerate(prices.index):
        day_return = float((weights * returns.iloc[i]).sum())
        equity *= 1 + day_return
        if started:
            weights = weights * (1 + returns.iloc[i]) / (1 + day_return)

        turnover = 0.0
        if pending is not None:
            turnover = float((pending - weights).abs().sum())
            equity *= 1 - turnover * cost_bps / 1e4
            weights, pending, started = pending, None, True
        if is_month_end[i]:
            history = prices.iloc[: i + 1].dropna(axis=1, how="all")
            target = target_weights(history, **_available(history, strategy_kwargs))
            if target.sum() > 0 and not history.iloc[-1].reindex(target[target > 0].index).isna().any():
                pending = target.reindex(prices.columns).fillna(0.0)
        if started:
            rows.append((date, equity, turnover))

    out = pd.DataFrame(rows, columns=["date", "equity", "turnover"]).set_index("date")
    out["equity"] /= out["equity"].iloc[0]
    return out


def _available(history: pd.DataFrame, kwargs: dict) -> dict:
    """Restrict the risk universe to funds that existed at the signal date."""
    risk = kwargs.get("risk_assets", config.RISK_ASSETS)
    return {**kwargs, "risk_assets": [s for s in risk if s in history.columns]}


def stats(equity: pd.Series) -> dict:
    daily = equity.pct_change().dropna()
    years = (equity.index[-1] - equity.index[0]).days / 365.25
    drawdown = equity / equity.cummax() - 1
    vol = daily.std() * np.sqrt(252)
    return {
        "cagr": (equity.iloc[-1] / equity.iloc[0]) ** (1 / years) - 1,
        "vol": vol,
        "sharpe": daily.mean() * 252 / vol if vol else float("nan"),
        "max_drawdown": drawdown.min(),
        "worst_year": equity.resample("YE").last().pct_change().min(),
    }


def buy_and_hold(prices: pd.DataFrame, weights: dict, index: pd.DatetimeIndex) -> pd.Series:
    """Benchmark: fixed weights rebalanced monthly, no costs."""
    rets = prices[list(weights)].pct_change(fill_method=None).reindex(index).fillna(0.0)
    w = pd.Series(weights)
    monthly = (1 + rets).groupby(index.to_period("M")).prod() - 1
    month_curve = (1 + (monthly * w).sum(axis=1)).cumprod()
    # Daily curve within each month from the start-of-month weights.
    start = month_curve.shift(1).fillna(1.0)
    within = (1 + rets).groupby(index.to_period("M")).cumprod()
    daily = ((within * w).sum(axis=1)) * start.reindex(index.to_period("M")).to_numpy()
    return daily / daily.iloc[0]
