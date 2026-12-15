"""Dual-momentum ETF rotation.

Once a month, rank the risk assets by their average 3/6/12-month total return and
hold the top few in equal weight. An asset only gets its slot if it is also beating
the cash asset over the same horizons; otherwise that slot sits in cash. This is the
"relative + absolute momentum" approach (Antonacci; Faber), which trades about a
dozen times a year and steps aside in sustained downtrends.
"""
from __future__ import annotations

import pandas as pd

from . import config


def momentum_scores(history: pd.DataFrame, lookbacks=config.LOOKBACKS) -> pd.Series:
    """Mean trailing return per symbol as of the last row. NaN if history is too short."""
    last = history.iloc[-1]
    returns = [last / history.iloc[-1 - n] - 1 for n in lookbacks if len(history) > n]
    if len(returns) < len(lookbacks):
        return pd.Series(float("nan"), index=history.columns)
    return pd.concat(returns, axis=1).mean(axis=1, skipna=False)


def target_weights(
    history: pd.DataFrame,
    risk_assets=config.RISK_ASSETS,
    cash_asset=config.CASH_ASSET,
    top_n=config.TOP_N,
    lookbacks=config.LOOKBACKS,
) -> pd.Series:
    """Target portfolio weights given daily prices up to and including the signal date."""
    weights = pd.Series(0.0, index=history.columns)
    scores = momentum_scores(history, lookbacks)
    cash_score = scores.get(cash_asset)
    hurdle = 0.0 if pd.isna(cash_score) else cash_score
    ranked = scores[list(risk_assets)].dropna().sort_values(ascending=False)
    winners = [s for s in ranked.index[:top_n] if ranked[s] > hurdle]
    for symbol in winners:
        weights[symbol] = 1.0 / top_n
    weights[cash_asset] = 1.0 - weights.sum()
    return weights


def completed_months(prices: pd.DataFrame, today: pd.Timestamp) -> pd.DataFrame:
    """Prices through the last trading day of the month before `today`.

    The live signal only changes at month end, so the bot can run any day and
    always computes the same targets until the calendar month rolls over.
    """
    month_start = pd.Timestamp(today).normalize().replace(day=1)
    return prices[prices.index < month_start]
