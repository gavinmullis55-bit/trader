import base64

import numpy as np
import pandas as pd
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from kalshi_bot import backtest
from kalshi_bot.bot import best_quotes, order_size
from kalshi_bot.kalshi import Kalshi
from kalshi_bot.model import Signal, decide, ewma_vol, prob_above, taker_fee


# -- model ---------------------------------------------------------------------

def test_prob_above_is_half_at_the_money_and_monotone():
    assert prob_above(50_000, 50_000, 30, 0.5) == pytest.approx(0.5, abs=0.01)
    assert prob_above(50_500, 50_000, 30, 0.5) > prob_above(50_000, 50_000, 30, 0.5)
    assert prob_above(50_000, 50_500, 30, 0.5) < 0.5


def test_prob_above_sharpens_as_time_runs_out():
    far, near = prob_above(50_100, 50_000, 50, 0.5), prob_above(50_100, 50_000, 2, 0.5)
    assert 0.5 < far < near < 1
    assert prob_above(50_100, 50_000, 0, 0.5) == 1.0


def test_ewma_vol_recovers_known_volatility():
    rng = np.random.default_rng(0)
    per_min = 0.6 / np.sqrt(365.25 * 24 * 60)
    closes = pd.Series(50_000 * np.exp(np.cumsum(rng.normal(0, per_min, 2000))))
    assert ewma_vol(closes, halflife=500, floor=0) == pytest.approx(0.6, rel=0.1)
    assert ewma_vol(pd.Series([50_000.0] * 100), floor=0.2) == pytest.approx(0.2)


def test_taker_fee_peaks_at_half():
    assert taker_fee(0.5) == pytest.approx(0.0175)
    assert taker_fee(0.1) == pytest.approx(0.0063)


def test_decide_buys_cheap_yes():
    sig = decide(0.70, yes_bid=0.55, yes_ask=0.58, min_edge=0.04)
    assert sig.outcome == "yes" and sig.price == 0.58
    assert sig.edge == pytest.approx(0.70 - 0.58 - taker_fee(0.58))


def test_decide_buys_no_at_one_minus_yes_bid():
    sig = decide(0.30, yes_bid=0.45, yes_ask=0.47, min_edge=0.04)
    assert sig.outcome == "no" and sig.price == pytest.approx(0.55)


def test_decide_respects_edge_and_price_band():
    assert decide(0.60, 0.55, 0.57, min_edge=0.04) is None   # edge too small after fee
    assert decide(0.99, 0.94, 0.95, min_edge=0.01) is None   # outside 0.08-0.92
    assert decide(0.70, None, None) is None


# -- order plumbing --------------------------------------------------------------

def test_best_quotes_converts_no_bids_to_yes_asks():
    book = {"yes": [(0.40, 5.0), (0.42, 13.0)], "no": [(0.50, 7.0), (0.56, 17.0)]}
    assert best_quotes(book) == (0.42, 13.0, 0.44, 17.0)
    assert best_quotes({"yes": [], "no": []}) == (None, 0.0, None, 0.0)


def test_order_size_applies_every_limit():
    sig = Signal("yes", 0.50, 0.60, 0.08)
    assert order_size(sig, available=100, held=0, event_risk=0) == 10
    assert order_size(sig, available=3, held=0, event_risk=0) == 3                 # book depth
    assert order_size(sig, available=100, held=25, event_risk=0) == 5               # per-market cap
    assert order_size(sig, available=100, held=0, event_risk=48) == 3               # per-hour risk
    assert order_size(sig, available=100, held=-5, event_risk=0) == 0               # opposite side held
    assert order_size(Signal("no", 0.5, 0.6, 0.08), available=100, held=-30, event_risk=0) == 0


class Recorder(Kalshi):
    def __init__(self):
        super().__init__()
        self.sent = None

    def request(self, method, path, params=None, json=None, retries=1):
        self.sent = (method, path, json)
        return {"order_id": "x", "fill_count": "0.00", "remaining_count": "0.00"}


def test_buy_no_is_an_ask_at_the_yes_price():
    client = Recorder()
    client.buy("KXBTCD-X-T50099.99", "no", 0.37, 4)
    method, path, body = client.sent
    assert (method, path) == ("POST", "/portfolio/events/orders")
    assert body["side"] == "ask" and body["price"] == "0.6300" and body["count"] == "4.00"
    assert body["time_in_force"] == "immediate_or_cancel"
    client.buy("KXBTCD-X-T50099.99", "yes", 0.37, 4)
    assert client.sent[2]["side"] == "bid" and client.sent[2]["price"] == "0.3700"


def test_signature_verifies_against_full_path_without_query():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    client = Kalshi(key_id="abc")
    client.private_key = key
    h = client._headers("GET", "/portfolio/positions?limit=5")
    message = f"{h['KALSHI-ACCESS-TIMESTAMP']}GET/trade-api/v2/portfolio/positions".encode()
    key.public_key().verify(base64.b64decode(h["KALSHI-ACCESS-SIGNATURE"]), message,
                            padding.PSS(mgf=padding.MGF1(hashes.SHA256()),
                                        salt_length=padding.PSS.DIGEST_LENGTH), hashes.SHA256())
    assert h["KALSHI-ACCESS-KEY"] == "abc"


# -- backtest --------------------------------------------------------------------

def make_hour(prob_true: float, yes_ask: float, won: bool) -> pd.DataFrame:
    close = pd.Timestamp("2026-12-01 06:00", tz="UTC")
    ts = pd.date_range(close - pd.Timedelta(minutes=59), close, freq="1min")
    return pd.DataFrame({
        "event": "E", "ticker": "E-T1", "strike": 1.0, "ts": ts, "yes_bid": yes_ask - 0.02,
        "yes_ask": yes_ask, "volume": 0.0, "settle_value": 2.0 if won else 0.0, "close": close,
        "minutes_left": (close - ts).total_seconds() / 60, "yes_won": won, "prob": prob_true,
    })


def test_simulate_scores_against_settlement_and_caps_size():
    p = backtest.Params(min_edge=0.04, contracts=10, max_per_market=30, max_risk_per_event=1000)
    fills = backtest.simulate(make_hour(0.8, 0.5, won=True), p)
    assert fills["count"].sum() == 30
    assert fills["pnl"].sum() == pytest.approx(30 * (1 - 0.5 - taker_fee(0.5)))
    lost = backtest.simulate(make_hour(0.8, 0.5, won=False), p)
    assert lost["pnl"].sum() == pytest.approx(-30 * (0.5 + taker_fee(0.5)))


def test_simulate_uses_only_the_trading_window():
    fills = backtest.simulate(make_hour(0.8, 0.5, won=True), backtest.Params(contracts=1, max_per_market=999))
    assert fills["minutes_left"].min() >= 3 and fills["minutes_left"].max() <= 55


def test_simulate_window_follows_market_spec():
    from kalshi_bot import config
    spec = config.MARKETS["15m"]
    hour = make_hour(0.8, 0.5, won=True)
    p = backtest.Params(contracts=1, max_per_market=999, min_left=spec["min_left"], max_left=spec["max_left"])
    fills = backtest.simulate(hour, p)
    assert fills["minutes_left"].min() >= 1 and fills["minutes_left"].max() <= 14


def test_dropped_connection_retries_reads_but_never_orders(monkeypatch):
    import requests
    from kalshi_bot import kalshi
    monkeypatch.setattr(kalshi.time, "sleep", lambda s: None)
    client = kalshi.Kalshi("https://example.invalid/trade-api/v2")
    calls = []

    class Ok:
        status_code, ok, content = 200, True, b"{}"
        def json(self): return {"fine": True}

    def flaky(method, url, **kw):
        calls.append(method)
        if len(calls) == 1:
            raise requests.ConnectionError("proxy dropped it")
        return Ok()
    monkeypatch.setattr(client.session, "request", flaky)
    assert client.get("/markets") == {"fine": True} and calls == ["GET", "GET"]

    calls.clear()
    with pytest.raises(kalshi.KalshiError):
        client.request("POST", "/portfolio/events/orders", json={})
    assert calls == ["POST"]   # not resent
