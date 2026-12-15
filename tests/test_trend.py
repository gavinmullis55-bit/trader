import numpy as np
import pandas as pd
import pytest

from kalshi_bot import trend
from kalshi_bot.trend import Trade, plan
from kalshi_bot.trend_bot import limit_price


def series(values, start="2024-01-01"):
    return pd.Series(values, index=pd.date_range(start, periods=len(values), freq="D"), dtype=float)


def test_signal_needs_full_history_and_reads_direction():
    up = series(100 * 1.01 ** np.arange(200))
    s = trend.signal(up)
    assert s.iloc[:120].isna().all() and s.iloc[-1] == 1.0
    assert trend.signal(series(100 * 0.99 ** np.arange(200))).iloc[-1] == -1.0


def test_signal_uses_no_future_prices():
    base = series(100 * 1.01 ** np.arange(200))
    crashed = base.copy()
    crashed.iloc[150:] *= 0.1
    assert trend.signal(base).iloc[:150].equals(trend.signal(crashed).iloc[:150])


def test_short_mode_never_goes_long():
    assert trend.target(1.0, "short") == 0.0
    assert trend.target(-1 / 3, "short") == pytest.approx(-1 / 3)
    assert trend.target(1 / 3, "longshort") == pytest.approx(1 / 3)
    assert trend.target(float("nan"), "longshort") == 0.0


def test_short_profits_in_a_downtrend_and_pays_costs():
    down = series(100 * 0.99 ** np.arange(300))
    bt = trend.backtest(down, "short", cost=0.0)
    assert bt["equity"].iloc[-1] > 1.5
    costly = trend.backtest(down, "short", cost=0.01)
    assert costly["equity"].iloc[-1] < bt["equity"].iloc[-1]


def test_funding_paid_by_longs_is_received_by_shorts():
    down = series(100 * 0.99 ** np.arange(300))
    funding = pd.Series(0.001, index=down.index)
    plain = trend.backtest(down, "short", cost=0.0)["equity"].iloc[-1]
    funded = trend.backtest(down, "short", funding=funding, cost=0.0)["equity"].iloc[-1]
    assert funded > plain


def test_plan_opens_flips_and_closes():
    # $1,000 at 1x short with $4.40 contracts -> 227 contracts short.
    assert plan(-1.0, 1000, 0, 4.40, 10_000) == [Trade("ask", 227, False)]
    # Flip from long to short: close first (reduce only), then open.
    assert plan(-1.0, 1000, 100, 4.40, 10_000) == [Trade("ask", 100, True), Trade("ask", 227, False)]
    assert plan(0.0, 1000, -227, 4.40, 10_000) == [Trade("bid", 227, True)]
    assert plan(-1 / 3, 1000, -227, 4.40, 10_000) == [Trade("bid", 152, True)]
    assert plan(-1.0, 1000, -227, 4.40, 10_000) == []


def test_plan_caps_notional():
    assert plan(-1.0, 50_000, 0, 4.40, 1000) == [Trade("ask", 227, False)]


def test_limit_price_is_marketable_and_on_tick():
    buy = limit_price("bid", 4.3985, 4.3988)
    sell = limit_price("ask", 4.3985, 4.3988)
    assert buy >= 4.3988 * 1.002 - 1e-9 and sell <= 4.3985 * 0.998 + 1e-9
    assert round(buy * 10_000) == pytest.approx(buy * 10_000)
    assert round(sell * 10_000) == pytest.approx(sell * 10_000)


def test_perps_order_body():
    from kalshi_bot.perps import Perps

    class Recorder(Perps):
        def request(self, method, path, params=None, json=None, retries=1):
            self.sent = (method, path, json)
            return {}

    client = Recorder("https://external-api.demo.kalshi.co/trade-api/v2")
    client.order("KXBTCPERP1", "ask", 227, 4.3897, reduce_only=False)
    method, path, body = client.sent
    assert (method, path) == ("POST", "/margin/orders")
    assert body["side"] == "ask" and body["count"] == "227" and body["price"] == "4.3897"
    assert body["time_in_force"] == "immediate_or_cancel" and body["reduce_only"] is False
    assert client.is_demo


def test_coin_weight_is_vol_scaled_capped_and_stepped():
    rng = np.random.default_rng(1)
    calm = series(100 * np.exp(np.cumsum(0.003 + rng.normal(0, 0.005, 300))))     # ~10% vol uptrend
    wild = series(100 * np.exp(np.cumsum(0.003 + rng.normal(0, 0.05, 300))))      # ~95% vol
    assert trend.coin_weight(calm, risk_mult=1).iloc[-1] == pytest.approx(1.0)     # capped at 1x
    w = trend.coin_weight(wild, risk_mult=1).iloc[-1]
    assert abs(w) <= 0.6 and round(w * 10) == pytest.approx(w * 10)   # high vol -> small position
    assert trend.coin_weight(calm, risk_mult=2).iloc[-1] == pytest.approx(2.0)     # leverage doubles it


def test_portfolio_backtest_splits_capital_and_pays_funding():
    up = series(100 * 1.01 ** np.arange(300))
    down = series(100 * 0.99 ** np.arange(300))
    bt = trend.portfolio_backtest({"A": up, "B": down}, cost=0.0, vol_target=10.0)
    half = 0.5 * trend.RISK_MULT   # each coin gets half the capital, scaled by the leverage setting
    assert bt["A"].iloc[-1] == pytest.approx(half) and bt["B"].iloc[-1] == pytest.approx(-half)
    assert bt["equity"].iloc[-1] > 1
    funded = trend.portfolio_backtest({"A": up, "B": down}, cost=0.0, vol_target=10.0,
                                      funding={"A": pd.Series(0.001, index=up.index)})
    assert funded["equity"].iloc[-1] < bt["equity"].iloc[-1]   # long A pays funding
