from datetime import datetime, timezone

import pandas as pd
import pytest

from kalshi_bot import trend, trend_bot


class FakePerps:
    quotes = {}
    funding = []

    def __init__(self, *_):
        pass

    def best_bid_ask(self, t):
        return self.quotes[t]

    def funding_history(self, t, start, end):
        return [f for f in self.funding if f["market_ticker"] == t]


def test_paper_account_marks_trades_and_funding(tmp_path, monkeypatch):
    monkeypatch.setattr(trend_bot, "PAPER_STATE", tmp_path / "state.json")
    monkeypatch.setattr(trend_bot, "PAPER_LEDGER", tmp_path / "ledger.csv")
    monkeypatch.setattr(trend_bot, "Perps", FakePerps)
    monkeypatch.setattr(trend, "TAKER_FEE", 0.0)
    asof = pd.Timestamp("2026-12-14")
    monkeypatch.setattr(trend_bot, "target_weights", lambda now: ({"BTC": -1.0, "ETH": 0.0}, asof))
    FakePerps.quotes = {"KXBTCPERP": (4.99, 5.01), "KXETHPERP": (1.0, 1.0)}

    day1 = datetime(2026, 12, 15, 0, 10, tzinfo=timezone.utc)
    row = trend_bot.paper_step(1000.0, now=day1)
    # $500 per coin, short BTC at mid 5.00 -> 100 contracts, sold at the 4.99 bid (1c spread cost each).
    assert row["BTC_contracts"] == -100 and row["equity"] == pytest.approx(1000 - 100 * 0.01)

    # Next day BTC falls to 4.50 and shorts receive 0.1% funding once.
    FakePerps.quotes = {"KXBTCPERP": (4.50, 4.50), "KXETHPERP": (1.0, 1.0)}
    FakePerps.funding = [{"market_ticker": "KXBTCPERP", "funding_time": "2026-12-15T13:00:00Z",
                          "mark_price": "4.80", "funding_rate": 0.001}]
    day2 = datetime(2026, 12, 16, 0, 10, tzinfo=timezone.utc)
    row = trend_bot.paper_step(now=day2)
    gain = 100 * (5.00 - 4.50) + 100 * 4.80 * 0.001
    assert row["funding_paid"] == pytest.approx(-0.48)
    # Equity grew, so the target grows to int(-1 x (1049.48 / 2) / 4.50) = -116 contracts: sells 16 more at 4.50.
    assert row["equity"] == pytest.approx(999 + gain)
    assert row["BTC_contracts"] == -116
    assert len(pd.read_csv(tmp_path / "ledger.csv")) == 2
