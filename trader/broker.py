"""Minimal Alpaca REST client. Defaults to the paper-trading endpoint."""
from __future__ import annotations

import os
import time

import requests

PAPER_URL = "https://paper-api.alpaca.markets"


class Alpaca:
    def __init__(self, key: str | None = None, secret: str | None = None, base_url: str | None = None):
        self.base_url = (base_url or os.environ.get("ALPACA_BASE_URL") or PAPER_URL).rstrip("/")
        key = key or os.environ.get("ALPACA_API_KEY")
        secret = secret or os.environ.get("ALPACA_SECRET_KEY")
        if not key or not secret:
            raise SystemExit("Set ALPACA_API_KEY and ALPACA_SECRET_KEY (free paper keys at alpaca.markets).")
        self.session = requests.Session()
        self.session.headers.update({"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret})

    @property
    def is_paper(self) -> bool:
        return self.base_url == PAPER_URL

    def _request(self, method: str, path: str, **kwargs):
        resp = self.session.request(method, self.base_url + path, timeout=30, **kwargs)
        if not resp.ok:
            raise RuntimeError(f"Alpaca {method} {path} failed: {resp.status_code} {resp.text}")
        return resp.json() if resp.content else None

    def market_is_open(self) -> bool:
        return bool(self._request("GET", "/v2/clock")["is_open"])

    def equity(self) -> float:
        return float(self._request("GET", "/v2/account")["equity"])

    def positions(self) -> dict[str, float]:
        """Symbol -> market value in dollars."""
        return {p["symbol"]: float(p["market_value"]) for p in self._request("GET", "/v2/positions")}

    def open_orders(self) -> list[dict]:
        return self._request("GET", "/v2/orders", params={"status": "open"})

    def close_position(self, symbol: str) -> dict:
        return self._request("DELETE", f"/v2/positions/{symbol}")

    def market_order(self, symbol: str, side: str, notional: float) -> dict:
        body = {"symbol": symbol, "side": side, "type": "market", "time_in_force": "day",
                "notional": f"{notional:.2f}"}
        return self._request("POST", "/v2/orders", json=body)

    def wait_filled(self, order_ids: list[str], timeout: float = 90.0) -> None:
        deadline = time.time() + timeout
        pending = set(order_ids)
        while pending and time.time() < deadline:
            for oid in list(pending):
                status = self._request("GET", f"/v2/orders/{oid}")["status"]
                if status == "filled":
                    pending.discard(oid)
                elif status in {"canceled", "expired", "rejected"}:
                    raise RuntimeError(f"Order {oid} ended as {status}")
            if pending:
                time.sleep(2)
        if pending:
            raise RuntimeError(f"Orders not filled after {timeout:.0f}s: {sorted(pending)}")
