"""Kalshi perpetual futures ("perps", the /margin API): market data, account and orders.

Same authentication as event contracts. Prices are dollars per contract; a
KXBTCPERP contract is 0.0001 BTC, so it trades near BTC / 10,000.
"""
from __future__ import annotations

import uuid

from .kalshi import Kalshi

PROD_URL = "https://external-api.kalshi.com/trade-api/v2"
DEMO_URL = "https://external-api.demo.kalshi.co/trade-api/v2"


class Perps(Kalshi):
    @classmethod
    def from_env(cls, demo: bool) -> "Perps":
        base = Kalshi.from_env(demo)
        client = cls(DEMO_URL if demo else PROD_URL)
        client.key_id, client.private_key = base.key_id, base.private_key
        return client

    @property
    def is_demo(self) -> bool:
        return "demo" in self.base_url

    def market(self, ticker: str) -> dict:
        data = self.get(f"/margin/markets/{ticker}")
        return data.get("market", data)

    def best_bid_ask(self, ticker: str) -> tuple[float, float]:
        book = self.get(f"/margin/markets/{ticker}/orderbook", depth=5)["orderbook"]
        # Don't rely on level order: take the highest bid and the lowest ask.
        bid = max(float(p) for p, _ in book["bids"])
        ask = min(float(p) for p, _ in book["asks"])
        return bid, ask

    def daily_candles(self, ticker: str, start_ts: int, end_ts: int) -> list[dict]:
        return self.get(f"/margin/markets/{ticker}/candlesticks", start_ts=start_ts, end_ts=end_ts,
                        period_interval=1440)["candlesticks"]

    def funding_history(self, ticker: str, start_ts: int, end_ts: int) -> list[dict]:
        return self.get("/margin/funding_rates/historical", ticker=ticker, start_ts=start_ts,
                        end_ts=end_ts)["funding_rates"]

    # -- signed ------------------------------------------------------------------

    def equity(self, subaccount: int = 0) -> float:
        for b in self.get("/margin/balance")["subaccount_balances"]:
            if int(b.get("subaccount", 0)) == subaccount:
                return float(b["account_equity"])
        return 0.0

    def position(self, ticker: str, subaccount: int = 0) -> float:
        """Signed contracts: positive long, negative short."""
        for p in self.get("/margin/positions")["positions"]:
            if p["market_ticker"] == ticker and int(p.get("subaccount", 0)) == subaccount:
                return float(p["position"])
        return 0.0

    def order(self, ticker: str, side: str, count: int, limit_price: float, reduce_only: bool) -> dict:
        """Immediate-or-cancel limit order. side 'bid' buys (long / cover), 'ask' sells (short / exit)."""
        body = {
            "ticker": ticker,
            "client_order_id": str(uuid.uuid4()),
            "side": side,
            "count": f"{count:d}",
            "price": f"{limit_price:.4f}",
            "time_in_force": "immediate_or_cancel",
            "self_trade_prevention_type": "taker_at_cross",
            "reduce_only": reduce_only,
        }
        return self.request("POST", "/margin/orders", json=body, retries=1)
