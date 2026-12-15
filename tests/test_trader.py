import numpy as np
import pandas as pd
import pytest

from trader import backtest
from trader.rebalance import Order, execute, plan_orders
from trader.strategy import completed_months, target_weights


def make_prices(daily_drift: dict, days: int = 600, start: str = "2020-01-01") -> pd.DataFrame:
    index = pd.bdate_range(start, periods=days)
    return pd.DataFrame({s: 100 * (1 + d) ** np.arange(days) for s, d in daily_drift.items()}, index=index)


def test_picks_strongest_assets_equal_weight():
    prices = make_prices({"A": 0.002, "B": 0.001, "C": 0.0005, "D": -0.001, "CASH": 0.0001})
    w = target_weights(prices, risk_assets=["A", "B", "C", "D"], cash_asset="CASH", top_n=2)
    assert w["A"] == pytest.approx(0.5) and w["B"] == pytest.approx(0.5)
    assert w["C"] == 0 and w["D"] == 0 and w["CASH"] == pytest.approx(0)


def test_assets_losing_to_cash_are_replaced_by_cash():
    prices = make_prices({"A": 0.002, "B": -0.001, "C": -0.002, "CASH": 0.0001})
    w = target_weights(prices, risk_assets=["A", "B", "C"], cash_asset="CASH", top_n=2)
    assert w["A"] == pytest.approx(0.5) and w["CASH"] == pytest.approx(0.5)
    assert w.sum() == pytest.approx(1.0)


def test_short_history_goes_to_cash():
    prices = make_prices({"A": 0.002, "CASH": 0.0001}, days=100)
    w = target_weights(prices, risk_assets=["A"], cash_asset="CASH", top_n=1)
    assert w["CASH"] == pytest.approx(1.0)


def test_completed_months_excludes_current_month():
    prices = make_prices({"A": 0.001})
    history = completed_months(prices, pd.Timestamp("2021-03-17"))
    assert history.index[-1] == pd.Timestamp("2021-02-26")


def test_backtest_has_no_lookahead():
    """A crash on the first day of a month must hit the portfolio: the signal
    from the prior month-end cannot have seen it."""
    prices = make_prices({"A": 0.002, "CASH": 0.0}, days=500)
    crash_day = prices.index[prices.index >= "2021-06-01"][0]
    prices.loc[prices.index >= crash_day, "A"] *= 0.5
    result = backtest.run(prices, cost_bps=0, risk_assets=["A"], cash_asset="CASH", top_n=1)
    day_return = result["equity"].pct_change()[crash_day]
    assert day_return == pytest.approx(0.5 * 1.002 - 1)


def test_backtest_costs_reduce_equity():
    prices = make_prices({"A": 0.002, "B": 0.001, "CASH": 0.0001})
    kwargs = dict(risk_assets=["A", "B"], cash_asset="CASH", top_n=1)
    free = backtest.run(prices, cost_bps=0, **kwargs)["equity"].iloc[-1]
    costly = backtest.run(prices, cost_bps=50, **kwargs)["equity"].iloc[-1]
    assert costly < free


def test_backtest_matches_single_asset_return():
    prices = make_prices({"A": 0.001, "CASH": 0.0})
    result = backtest.run(prices, cost_bps=0, risk_assets=["A"], cash_asset="CASH", top_n=1)
    invested = result.index[result["turnover"] > 0][-1]  # the switch from cash into A
    expected = prices["A"].iloc[-1] / prices["A"][invested]
    assert result["equity"].iloc[-1] / result["equity"][invested] == pytest.approx(expected)


def test_plan_sells_before_buys_and_closes_dropped_positions():
    orders = plan_orders({"SPY": 0.5, "GLD": 0.5}, {"SPY": 2000.0, "TLT": 8000.0}, 10000.0,
                         managed={"SPY", "GLD", "TLT"})
    assert orders[0] == Order("TLT", "sell", 8000.0, close=True)
    assert [o.side for o in orders] == ["sell", "buy", "buy"]
    buys = {o.symbol: o.notional for o in orders if o.side == "buy"}
    assert buys == {"GLD": pytest.approx(4950.0), "SPY": pytest.approx(2950.0)}
    assert sum(buys.values()) <= 8000.0


def test_plan_ignores_small_drift_and_unmanaged_symbols():
    positions = {"SPY": 5100.0, "GLD": 4700.0, "AAPL": 3000.0}
    assert plan_orders({"SPY": 0.5, "GLD": 0.5}, positions, 10000.0, managed={"SPY", "GLD"}) == []


class FakeBroker:
    def __init__(self):
        self.calls = []

    def close_position(self, symbol):
        self.calls.append(("close", symbol))
        return {"id": f"c-{symbol}"}

    def market_order(self, symbol, side, notional):
        self.calls.append((side, symbol, notional))
        return {"id": f"o-{symbol}"}

    def wait_filled(self, ids):
        self.calls.append(("wait", tuple(ids)))


def test_execute_waits_for_sells_before_buying():
    broker = FakeBroker()
    execute(broker, [Order("TLT", "sell", 8000.0, close=True), Order("SPY", "sell", 100.0),
                     Order("GLD", "buy", 500.0)])
    assert broker.calls == [("close", "TLT"), ("sell", "SPY", 100.0),
                            ("wait", ("c-TLT", "o-SPY")), ("buy", "GLD", 500.0)]
