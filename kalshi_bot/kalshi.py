"""Kalshi Trade API v2 client: public market data plus signed portfolio and order calls."""
from __future__ import annotations

import base64
import os
import time
import uuid
from pathlib import Path

import requests

PROD_URL = "https://api.elections.kalshi.com/trade-api/v2"
DEMO_URL = "https://demo-api.kalshi.co/trade-api/v2"


class KalshiError(RuntimeError):
    pass


class Kalshi:
    def __init__(self, base_url: str = PROD_URL, key_id: str | None = None, key_path: str | None = None):
        self.base_url = base_url.rstrip("/")
        self.path_prefix = "/" + self.base_url.split("/", 3)[3]   # "/trade-api/v2", part of what is signed
        self.session = requests.Session()
        self.key_id = key_id
        self.private_key = _load_key(key_path) if key_path else None

    @classmethod
    def from_env(cls, demo: bool) -> "Kalshi":
        key_id = os.environ.get("KALSHI_API_KEY_ID")
        key_path = os.environ.get("KALSHI_PRIVATE_KEY_PATH")
        if not key_id or not key_path:
            raise SystemExit("Set KALSHI_API_KEY_ID and KALSHI_PRIVATE_KEY_PATH "
                             "(create a key under Account & security -> API Keys).")
        return cls(DEMO_URL if demo else PROD_URL, key_id, key_path)

    @property
    def is_demo(self) -> bool:
        return self.base_url == DEMO_URL

    # -- transport -------------------------------------------------------------

    def _headers(self, method: str, path: str) -> dict:
        if not self.private_key:
            return {}
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        ts = str(int(time.time() * 1000))
        message = f"{ts}{method}{self.path_prefix}{path.split('?')[0]}".encode()
        if isinstance(self.private_key, Ed25519PrivateKey):
            sig = self.private_key.sign(message)
        else:
            sig = self.private_key.sign(
                message,
                padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH),
                hashes.SHA256(),
            )
        return {"KALSHI-ACCESS-KEY": self.key_id, "KALSHI-ACCESS-TIMESTAMP": ts,
                "KALSHI-ACCESS-SIGNATURE": base64.b64encode(sig).decode()}

    def request(self, method: str, path: str, params=None, json=None, retries: int = 16):
        delay = 0.5
        for attempt in range(retries):
            try:
                resp = self.session.request(method, self.base_url + path, params=params, json=json,
                                            headers=self._headers(method, path), timeout=30)
            except requests.RequestException as e:
                # A dropped connection is retried for reads only: resending an order could fill twice.
                if method != "GET" or attempt == retries - 1:
                    raise KalshiError(f"{method} {path} -> {type(e).__name__}: {e}") from e
                time.sleep(delay)
                delay = min(delay * 2, 30)
                continue
            if resp.status_code == 429 or resp.status_code >= 500:
                if attempt == retries - 1:
                    break
                time.sleep(delay)
                delay = min(delay * 2, 30)
                continue
            if not resp.ok:
                raise KalshiError(f"{method} {path} -> {resp.status_code}: {resp.text[:500]}")
            return resp.json() if resp.content else None
        raise KalshiError(f"{method} {path} -> {resp.status_code} after {retries} attempts")

    def get(self, path: str, **params):
        return self.request("GET", path, params={k: v for k, v in params.items() if v is not None})

    # -- market data (public) --------------------------------------------------

    def events(self, series: str, status: str | None = None, limit: int = 200, cursor: str | None = None):
        return self.get("/events", series_ticker=series, status=status, limit=limit, cursor=cursor)

    def open_events(self, series: str) -> list[dict]:
        return self.events(series, status="open")["events"]

    def series_markets(self, series: str, status: str, limit: int = 1000, cursor: str | None = None,
                       min_close_ts: int | None = None):
        return self.get("/markets", series_ticker=series, status=status, limit=limit, cursor=cursor,
                        min_close_ts=min_close_ts)

    def markets(self, event_ticker: str, limit: int = 1000) -> list[dict]:
        return self.get("/markets", event_ticker=event_ticker, limit=limit)["markets"]

    def orderbook(self, ticker: str) -> dict:
        """{'yes': [(price, size), ...], 'no': [...]}: bids only, best bid last."""
        book = self.get(f"/markets/{ticker}/orderbook")["orderbook_fp"]
        parse = lambda rows: [(float(p), float(c)) for p, c in rows or []]
        return {"yes": parse(book.get("yes_dollars")), "no": parse(book.get("no_dollars"))}

    def candlesticks(self, tickers: list[str], start_ts: int, end_ts: int, minutes: int = 1) -> dict:
        data = self.get("/markets/candlesticks", market_tickers=",".join(tickers),
                        start_ts=start_ts, end_ts=end_ts, period_interval=minutes)
        return {m["market_ticker"]: m["candlesticks"] for m in data["markets"]}

    # -- portfolio (signed) ----------------------------------------------------

    def balance(self) -> float:
        return float(self.get("/portfolio/balance")["balance_dollars"])

    def portfolio_value(self) -> float:
        """Cash plus the marked value of open positions."""
        data = self.get("/portfolio/balance")
        return float(data["balance_dollars"]) + float(data.get("portfolio_value_dollars") or 0)

    def positions(self) -> dict[str, tuple[float, float]]:
        """Ticker -> (signed contracts, dollars at risk) for unsettled markets.

        Contracts are positive for YES and negative for NO.
        """
        out, cursor = {}, None
        while True:
            data = self.get("/portfolio/positions", count_filter="position", limit=200, cursor=cursor)
            for p in data.get("market_positions", []):
                out[p["ticker"]] = (float(p["position_fp"]), abs(float(p["market_exposure_dollars"])))
            cursor = data.get("cursor")
            if not cursor:
                return out

    def buy(self, ticker: str, outcome: str, price: float, count: int) -> dict:
        """Immediate-or-cancel buy of `outcome` ('yes'/'no') at `price` per contract or better.

        The V2 order API quotes everything in YES prices: buying NO at q is an
        `ask` (sell YES) at 1 - q.
        """
        side, yes_price = ("bid", price) if outcome == "yes" else ("ask", 1.0 - price)
        body = {
            "ticker": ticker,
            "client_order_id": str(uuid.uuid4()),
            "side": side,
            "count": f"{count:.2f}",
            "price": f"{yes_price:.4f}",
            "time_in_force": "immediate_or_cancel",
            "self_trade_prevention_type": "taker_at_cross",
        }
        return self.request("POST", "/portfolio/events/orders", json=body, retries=1)


def _load_key(path: str):
    from cryptography.hazmat.primitives import serialization
    return serialization.load_pem_private_key(Path(path).expanduser().read_bytes(), password=None)
