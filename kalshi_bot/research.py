"""Backtest a fixed slate of strategies on fresh Kalshi data and write a dated report.

Every strategy and parameter here was chosen before looking at the results. Many
rows are tested at once, so a few will look good by chance: treat |t| < 2 as noise,
and trust a result only if it holds up over many daily runs.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from . import backtest, config, history, spot, trend
from .model import taker_fee
from .perps import Perps

RESULTS = Path(__file__).resolve().parent.parent / "results"
PUBLIC = "https://api.elections.kalshi.com/trade-api/v2"

# (label, low, high) bands on the price paid for the side bought.
FAVORITE_BANDS = [("favorite 80-90c", 0.80, 0.90), ("favorite 90-95c", 0.90, 0.95),
                  ("favorite 95-99c", 0.95, 0.99)]
LONGSHOT_BANDS = [("longshot 1-10c", 0.01, 0.10)]
DECISION_MINUTES = {"hourly": (30, 10), "15m": (10, 3)}
PERP_COINS = ["BTC", "ETH", "SOL", "XRP", "DOGE", "LTC"]


# -- event contracts ---------------------------------------------------------------

def price_band_trades(quotes: pd.DataFrame, minutes_left: float, low: float, high: float) -> pd.DataFrame:
    """At `minutes_left` before close, buy one contract of whichever side costs low <= ask < high."""
    snap = quotes[(quotes["minutes_left"] - minutes_left).abs() < 0.5]
    snap = snap.dropna(subset=["yes_bid", "yes_ask"])
    rows = []
    for r in snap.itertuples(index=False):
        for outcome, price, won in (("yes", r.yes_ask, r.yes_won), ("no", 1 - r.yes_bid, not r.yes_won)):
            if low <= price < high:
                rows.append((r.event, r.ticker, r.ts, outcome, price, float(won) - price - taker_fee(price)))
    return pd.DataFrame(rows, columns=["event", "ticker", "ts", "outcome", "price", "pnl"])


def summarize_contracts(trades: pd.DataFrame) -> dict:
    """Per-contract return and a t-stat that treats each event (hour or window) as one observation."""
    if trades.empty:
        return {"trades": 0}
    by_event = trades.groupby("event")["pnl"].sum()
    n = len(by_event)
    t = by_event.mean() / (by_event.std(ddof=1) / math.sqrt(n)) if n > 2 and by_event.std() > 0 else float("nan")
    return {
        "trades": len(trades),
        "avg_price": trades["price"].mean(),
        "win_rate": (trades["pnl"] > 0).mean(),
        "pnl_per_contract": trades["pnl"].mean(),
        "return_on_cost": trades["pnl"].sum() / trades["price"].sum(),
        "t_stat": t,
        "last_7d_pnl_per_contract": trades[trades["ts"] >= trades["ts"].max() - pd.Timedelta(days=7)]["pnl"].mean(),
    }


def event_contract_rows(days_hourly: int, days_15m: int) -> list[dict]:
    rows = []
    for market, loader, days in (("hourly", history.load, days_hourly), ("15m", history.load_15m, days_15m)):
        quotes, btc = loader(days)
        span = f"{quotes['ts'].min():%Y-%m-%d} to {quotes['ts'].max():%Y-%m-%d}"
        for minutes in DECISION_MINUTES[market]:
            for label, lo, hi in FAVORITE_BANDS + LONGSHOT_BANDS:
                s = summarize_contracts(price_band_trades(quotes, minutes, lo, hi))
                rows.append({"family": f"{market} event contracts", "strategy": f"{label}, {minutes}m before close",
                             "period": span, **s})
        spec = config.MARKETS[market]
        q = backtest.add_model(quotes, btc, lag=1, vol_mult=1.0)
        fills = backtest.simulate(q, backtest.Params(lag=1, min_edge=config.MIN_EDGE,
                                                     min_left=spec["min_left"], max_left=spec["max_left"]))
        if not fills.empty:
            per = fills.assign(pnl=fills["pnl"] / fills["count"], ts=fills["ts"])
            s = summarize_contracts(per)
            s["trades"] = int(fills["count"].sum())
            rows.append({"family": f"{market} event contracts", "strategy": "volatility model, 1 min delay",
                         "period": span, **s})
    return rows


# -- perps --------------------------------------------------------------------------

def coin_closes(coin: str, now: datetime) -> pd.Series:
    path = history.CACHE / f"{coin}_daily.csv"
    today = pd.Timestamp(now).tz_convert(None).normalize()
    if path.exists():
        cached = pd.read_csv(path, index_col=0, parse_dates=True)["btc"]
        if cached.index[-1] >= today - pd.Timedelta(days=1):
            return cached
    original = spot.BASE
    try:
        spot.BASE = f"https://api.exchange.coinbase.com/products/{coin}-USD"
        closes = spot.daily_closes(datetime(2016, 1, 1, tzinfo=timezone.utc), now)
    finally:
        spot.BASE = original
    closes = closes[closes.index < today]
    history.CACHE.mkdir(exist_ok=True)
    closes.to_frame().to_csv(path)
    return closes


def funding_by_day(client: Perps, ticker: str, now: datetime) -> pd.Series:
    rates = pd.DataFrame(client.funding_history(ticker, int(datetime(2026, 5, 1).timestamp()), int(now.timestamp())))
    if rates.empty:
        return pd.Series(dtype=float)
    rates["day"] = pd.to_datetime(rates["funding_time"]).dt.tz_localize(None).dt.normalize()
    return rates.groupby("day")["funding_rate"].sum()


def perp_rows(now: datetime, start: str = "2021-01-01") -> list[dict]:
    client = Perps(PUBLIC)
    rows, curves = [], {}
    for coin in PERP_COINS:
        closes = coin_closes(coin, now)
        funding = funding_by_day(client, f"KX{coin}PERP", now)
        for mode in ("longshort", "short"):
            eq = trend.backtest(closes, mode, funding=funding)["equity"]
            eq = eq[eq.index >= start]
            eq = eq / eq.iloc[0]
            if mode == "longshort":
                curves[coin] = eq
            s = trend.stats(eq)
            rows.append({"family": "perps (daily, 1x, no leverage)",
                         "strategy": f"{coin} trend {'long/short' if mode == 'longshort' else 'short or flat'}",
                         "period": f"{eq.index[0]:%Y-%m-%d} to {eq.index[-1]:%Y-%m-%d}",
                         "cagr": s["cagr"], "sharpe": s["sharpe"], "max_dd": s["max_dd"],
                         "last_30d": eq.iloc[-1] / eq.iloc[-31] - 1 if len(eq) > 31 else float("nan")})
        hold = closes[closes.index >= start]
        s = trend.stats(hold / hold.iloc[0])
        rows.append({"family": "perps (daily, 1x, no leverage)", "strategy": f"{coin} buy and hold (benchmark)",
                     "period": f"{hold.index[0]:%Y-%m-%d} to {hold.index[-1]:%Y-%m-%d}",
                     "cagr": s["cagr"], "sharpe": s["sharpe"], "max_dd": s["max_dd"],
                     "last_30d": hold.iloc[-1] / hold.iloc[-31] - 1})
    # Equal-weight basket of the per-coin long/short trend, rebalanced daily.
    rets = pd.DataFrame({c: e.pct_change() for c, e in curves.items()}).dropna(how="all")
    basket = (1 + rets.mean(axis=1, skipna=True).fillna(0)).cumprod()
    s = trend.stats(basket)
    rows.append({"family": "perps (daily, 1x, no leverage)", "strategy": f"{len(curves)}-coin trend basket long/short",
                 "period": f"{basket.index[0]:%Y-%m-%d} to {basket.index[-1]:%Y-%m-%d}",
                 "cagr": s["cagr"], "sharpe": s["sharpe"], "max_dd": s["max_dd"],
                 "last_30d": basket.iloc[-1] / basket.iloc[-31] - 1})
    rows.append(funding_carry_row(client, now))
    return rows


def funding_carry_row(client: Perps, now: datetime) -> dict:
    """Short BTC for each 8-hour funding period whose previous rate was positive; flat otherwise."""
    rates = pd.DataFrame(client.funding_history("KXBTCPERP", int(datetime(2026, 5, 1).timestamp()),
                                                int(now.timestamp())))
    rates = rates.sort_values("funding_time")
    mark = rates["mark_price"].astype(float).to_numpy()
    rate = rates["funding_rate"].astype(float).to_numpy()
    cost = trend.TAKER_FEE + trend.SLIPPAGE
    equity, short, path = 1.0, False, []
    for i in range(1, len(rates)):
        if short:
            equity *= 1 - (mark[i] / mark[i - 1] - 1) + rate[i]
        want = rate[i] > 0
        if want != short:
            equity *= 1 - cost
            short = want
        path.append(equity)
    eq = pd.Series(path, index=pd.to_datetime(rates["funding_time"].iloc[1:]).dt.tz_localize(None))
    days = (eq.index[-1] - eq.index[0]).days
    daily = eq.resample("D").last().ffill().pct_change().dropna()
    return {"family": "perps (daily, 1x, no leverage)", "strategy": "BTC funding carry (short while funding > 0)",
            "period": f"{eq.index[0]:%Y-%m-%d} to {eq.index[-1]:%Y-%m-%d}",
            "cagr": eq.iloc[-1] ** (365 / days) - 1, "sharpe": daily.mean() * 365 / (daily.std() * math.sqrt(365)),
            "max_dd": (eq / eq.cummax() - 1).min(), "last_30d": eq.iloc[-1] / eq[eq.index <= eq.index[-1] - pd.Timedelta(days=30)].iloc[-1] - 1}


# -- report -------------------------------------------------------------------------

def _fmt(v, kind):
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return "–"
    return {"pct": f"{v:+.1%}", "cents": f"{v * 100:+.1f}¢", "num": f"{v:+.1f}", "price": f"{v:.2f}",
            "int": f"{int(v):,}", "ratio": f"{v:.2f}"}[kind]


def report(event_rows: list[dict], perp: list[dict], now: datetime) -> str:
    lines = [f"# Kalshi strategy research, {now:%Y-%m-%d}", "",
             "Generated by `python -m kalshi_bot research`. Strategies and parameters are fixed in advance.",
             "Many rows are tested together, so treat |t| below 2 as noise. Fees: Kalshi taker fee on event",
             "contracts; 0.17% per trade (assumed 0.12% fee + slippage) on perps.", ""]
    lines += ["## Event contracts (buy at the ask, hold to settlement)", "",
              "| Market | Strategy | Trades | Avg price | Win rate | P&L per contract | Return on cost | t | Last 7 days |",
              "|---|---|---|---|---|---|---|---|---|"]
    for r in event_rows:
        if not r.get("trades"):
            lines.append(f"| {r['family']} | {r['strategy']} | 0 | | | | | | |")
            continue
        flag = " ✅" if r["t_stat"] >= 2 else (" ❌" if r["t_stat"] <= -2 else "")
        lines.append(f"| {r['family'].split()[0]} | {r['strategy']} | {_fmt(r['trades'], 'int')} | "
                     f"{_fmt(r['avg_price'], 'price')} | {r['win_rate']:.0%} | {_fmt(r['pnl_per_contract'], 'cents')} | "
                     f"{_fmt(r['return_on_cost'], 'pct')} | {_fmt(r['t_stat'], 'num')}{flag} | "
                     f"{_fmt(r['last_7d_pnl_per_contract'], 'cents')} |")
    lines += ["", "## Perpetual futures (daily signal, 1x exposure)", "",
              "| Strategy | Period | CAGR | Sharpe | Max drawdown | Last 30 days |", "|---|---|---|---|---|---|"]
    for r in perp:
        lines.append(f"| {r['strategy']} | {r['period']} | {_fmt(r['cagr'], 'pct')} | {_fmt(r['sharpe'], 'ratio')} | "
                     f"{_fmt(r['max_dd'], 'pct')} | {_fmt(r['last_30d'], 'pct')} |")
    return "\n".join(lines) + "\n"


def run(days_hourly: int = 21, days_15m: int = 58) -> Path:
    now = datetime.now(timezone.utc)
    events = event_contract_rows(days_hourly, days_15m)
    perps = perp_rows(now)
    RESULTS.mkdir(exist_ok=True)
    text = report(events, perps, now)
    path = RESULTS / f"{now:%Y-%m-%d}.md"
    path.write_text(text)
    (RESULTS / "latest.md").write_text(text)
    log = pd.DataFrame(events + perps).assign(run_date=f"{now:%Y-%m-%d}")
    history_csv = RESULTS / "history.csv"
    log.to_csv(history_csv, mode="a", header=not history_csv.exists(), index=False)
    return path
