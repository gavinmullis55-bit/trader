import pandas as pd
import pytest

from kalshi_bot.model import taker_fee
from kalshi_bot.research import price_band_trades, summarize_contracts


def quotes(rows):
    close = pd.Timestamp("2026-12-01 06:00", tz="UTC")
    out = []
    for i, (minutes_left, bid, ask, won) in enumerate(rows):
        out.append({"event": f"E{i}", "ticker": f"E{i}-T", "ts": close - pd.Timedelta(minutes=minutes_left),
                    "minutes_left": float(minutes_left), "yes_bid": bid, "yes_ask": ask, "yes_won": won})
    return pd.DataFrame(out)


def test_buys_the_side_in_the_band_at_its_ask():
    q = quotes([(10, 0.85, 0.86, True),    # YES costs 0.86 -> favorite YES, wins
                (10, 0.08, 0.09, False),   # NO costs 1 - 0.08 = 0.92 -> favorite NO, wins
                (10, 0.50, 0.51, True),    # neither side in 0.80-0.95
                (30, 0.85, 0.86, False)])  # wrong decision time
    t = price_band_trades(q, 10, 0.80, 0.95)
    assert list(t["outcome"]) == ["yes", "no"]
    assert t["price"].tolist() == pytest.approx([0.86, 0.92])
    assert t["pnl"].iloc[0] == pytest.approx(1 - 0.86 - taker_fee(0.86))
    assert t["pnl"].iloc[1] == pytest.approx(1 - 0.92 - taker_fee(0.92))


def test_longshot_loses_its_price_and_fee():
    t = price_band_trades(quotes([(3, 0.04, 0.05, False)]), 3, 0.01, 0.10)
    assert t["outcome"].tolist() == ["yes"]
    assert t["pnl"].iloc[0] == pytest.approx(-0.05 - taker_fee(0.05))


def test_summary_clusters_by_event():
    trades = pd.DataFrame({"event": ["A", "A", "B", "C"], "ts": pd.Timestamp("2026-12-01", tz="UTC"),
                           "price": [0.9] * 4, "pnl": [0.1, 0.1, -0.9, 0.1]})
    s = summarize_contracts(trades)
    assert s["trades"] == 4 and s["pnl_per_contract"] == pytest.approx(-0.15)
    assert s["return_on_cost"] == pytest.approx(-0.6 / 3.6)
