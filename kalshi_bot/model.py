"""Fair value of a binary "BTC above K at time T" contract, and the trade decision."""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import config

MINUTES_PER_YEAR = 365.25 * 24 * 60


def ewma_vol(closes: pd.Series, halflife: float = config.VOL_HALFLIFE_MIN,
             floor: float = config.VOL_FLOOR, mult: float = config.VOL_MULT) -> float:
    """Annualized volatility from one-minute closes, weighting recent minutes more."""
    r = np.diff(np.log(closes.to_numpy(float)))
    r = r[np.isfinite(r)]
    if len(r) < 10:
        return max(floor, 0.5) * mult
    w = 0.5 ** (np.arange(len(r))[::-1] / halflife)
    var_per_min = float(np.sum(w * r * r) / np.sum(w))
    return max(math.sqrt(var_per_min * MINUTES_PER_YEAR), floor) * mult


def prob_above(spot: float, strike: float, minutes_left: float, vol: float,
               settle_window: float = config.SETTLE_WINDOW_MIN) -> float:
    """P(settlement value > strike), driftless lognormal.

    Settlement is the average over the last `settle_window` minutes, which has
    the variance of a point `2/3 * window` earlier.
    """
    t = max(minutes_left - (2 / 3) * min(settle_window, minutes_left), 0.0)
    if t <= 0 or vol <= 0:
        return 1.0 if spot > strike else 0.0
    sd = vol * math.sqrt(t / MINUTES_PER_YEAR)
    d = (math.log(spot / strike) - 0.5 * sd * sd) / sd
    return 0.5 * (1 + math.erf(d / math.sqrt(2)))


def taker_fee(price: float, rate: float = config.TAKER_FEE_RATE) -> float:
    """Per-contract taker fee in dollars."""
    return rate * price * (1 - price)


@dataclass(frozen=True)
class Signal:
    outcome: str      # "yes" or "no"
    price: float      # what we pay per contract for that outcome
    prob: float       # model probability that outcome pays $1
    edge: float       # prob - price - fee


def decide(prob_yes: float, yes_bid: float | None, yes_ask: float | None,
           min_edge: float = config.MIN_EDGE, min_price: float = config.MIN_PRICE,
           max_price: float = config.MAX_PRICE) -> Signal | None:
    """Best positive-edge purchase, or None.

    Buying YES pays the YES ask. Buying NO pays 1 - YES bid.
    """
    candidates = []
    if yes_ask is not None:
        candidates.append(("yes", yes_ask, prob_yes))
    if yes_bid is not None:
        candidates.append(("no", 1.0 - yes_bid, 1.0 - prob_yes))
    best = None
    for outcome, price, prob in candidates:
        if not (min_price <= price <= max_price):
            continue
        edge = prob - price - taker_fee(price)
        if edge >= min_edge and (best is None or edge > best.edge):
            best = Signal(outcome, price, prob, edge)
    return best
