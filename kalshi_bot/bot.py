"""Live loop: price the current hour's BTC markets and take mispriced quotes."""
from __future__ import annotations

import csv
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from . import config, spot
from .kalshi import Kalshi, KalshiError
from .model import Signal, decide, ewma_vol, prob_above, taker_fee

LOG = Path(__file__).resolve().parent.parent / "logs" / "trades.csv"


def best_quotes(book: dict) -> tuple[float | None, float, float | None, float]:
    """(yes_bid, size, yes_ask, size) from a bids-only book. A NO bid at q is a YES ask at 1 - q."""
    yes_bid, bid_size = book["yes"][-1] if book["yes"] else (None, 0.0)
    no_bid, ask_size = book["no"][-1] if book["no"] else (None, 0.0)
    yes_ask = None if no_bid is None else round(1.0 - no_bid, 4)
    return yes_bid, bid_size, yes_ask, ask_size


def order_size(sig: Signal, available: float, held: float, event_risk: float,
               per_order: int = config.CONTRACTS_PER_ORDER,
               per_market: int = config.MAX_CONTRACTS_PER_MARKET,
               per_event: float = config.MAX_RISK_PER_EVENT) -> int:
    """Contracts to buy given book depth and risk limits. Never adds to the opposite side."""
    side = 1 if sig.outcome == "yes" else -1
    if held * side < 0:
        return 0
    cost = sig.price + taker_fee(sig.price)
    n = min(per_order, int(available), per_market - int(abs(held)), int((per_event - event_risk) / cost))
    return max(n, 0)


@dataclass
class Bot:
    client: Kalshi
    trade: bool                         # False: print what it would do, place nothing
    market: str = "hourly"              # a key of config.MARKETS
    closes: pd.Series = field(default_factory=lambda: pd.Series(dtype=float))
    day: str = ""
    day_start_value: float | None = None
    halted: bool = False
    paper_positions: dict = field(default_factory=dict)

    def run(self) -> None:
        mode = ("DEMO" if self.client.is_demo else "LIVE") if self.trade else "DRY RUN"
        print(f"[{mode}] trading {self.spec['series']}; Ctrl-C to stop")
        while True:
            try:
                self.step()
            except (KalshiError, OSError, ValueError) as exc:
                print(f"{_now():%H:%M:%S} error: {exc}")
            time.sleep(config.POLL_SECONDS)

    def step(self) -> None:
        now = _now()
        if self.trade and self._daily_loss_hit(now):
            return
        event = self._current_event(now)
        if event is None:
            return
        minutes_left = (pd.Timestamp(event["strike_date"]) - now).total_seconds() / 60
        if not self.spec["min_left"] <= minutes_left <= self.spec["max_left"]:
            return

        self._refresh_closes(now)
        btc = spot.price()
        vol = ewma_vol(pd.concat([self.closes, pd.Series([btc], index=[now])]))
        positions = self.client.positions() if self.trade else self.paper_positions
        event_risk = sum(r for t, (_, r) in positions.items() if t.startswith(event["event_ticker"]))

        markets = [m for m in self.client.markets(event["event_ticker"])
                   if m.get("status") in ("active", "open")
                   and abs(float(m["floor_strike"]) - btc) <= 8 * config.STRIKE_STEP]
        for m in markets:
            # "greater" strikes read "above 44399.99"; "greater_or_equal" are exact.
            strike = float(m["floor_strike"]) + (0.01 if m.get("strike_type") == "greater" else 0.0)
            prob = prob_above(btc, strike, minutes_left, vol)
            listed = decide(prob, _f(m.get("yes_bid_dollars")), _f(m.get("yes_ask_dollars")))
            if listed is None:
                continue
            # The market listing can lag slightly; confirm against the live book.
            yes_bid, bid_size, yes_ask, ask_size = best_quotes(self.client.orderbook(m["ticker"]))
            sig = decide(prob, yes_bid, yes_ask)
            if sig is None:
                continue
            available = ask_size if sig.outcome == "yes" else bid_size
            held = positions.get(m["ticker"], (0.0, 0.0))[0]
            count = order_size(sig, available, held, event_risk)
            line = (f"{now:%H:%M:%S} {m['ticker']} BTC {btc:,.0f} vol {vol:.0%} {minutes_left:4.1f}m left: "
                    f"buy {count} {sig.outcome.upper()} @ {sig.price:.2f}, model {sig.prob:.2f}, edge {sig.edge:+.3f}")
            if count <= 0:
                continue
            print(line)
            filled = count
            if self.trade:
                result = self.client.buy(m["ticker"], sig.outcome, sig.price, count)
                filled = float(result.get("fill_count") or 0)
                print(f"    filled {filled:g} of {count}")
            else:
                side = 1 if sig.outcome == "yes" else -1
                self.paper_positions[m["ticker"]] = (held + side * count, positions.get(m["ticker"], (0, 0))[1]
                                                     + count * (sig.price + taker_fee(sig.price)))
            event_risk += filled * (sig.price + taker_fee(sig.price))
            _log(now, m["ticker"], btc, vol, minutes_left, sig, count, filled, self.trade)

    @property
    def spec(self) -> dict:
        return config.MARKETS[self.market]

    def _current_event(self, now: datetime) -> dict | None:
        events = [e for e in self.client.open_events(self.spec["series"]) if pd.Timestamp(e["strike_date"]) > now]
        return min(events, key=lambda e: e["strike_date"], default=None)

    def _refresh_closes(self, now: datetime) -> None:
        minute = now.replace(second=0, microsecond=0)
        if self.closes.empty or self.closes.index[-1] < minute - pd.Timedelta(minutes=1):
            self.closes = spot.recent_minutes(config.VOL_LOOKBACK_MIN)

    def _daily_loss_hit(self, now: datetime) -> bool:
        day = now.strftime("%Y-%m-%d")
        value = self.client.portfolio_value()
        if day != self.day:
            self.day, self.day_start_value, self.halted = day, value, False
        if not self.halted and value < self.day_start_value - config.MAX_DAILY_LOSS:
            self.halted = True
            print(f"{now:%H:%M:%S} down ${self.day_start_value - value:,.2f} today; "
                  f"no new trades until tomorrow (UTC)")
        return self.halted


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _f(x) -> float | None:
    if x in (None, ""):
        return None
    v = float(x)
    return v if 0 < v < 1 else None


def _log(now, ticker, btc, vol, minutes_left, sig, count, filled, live) -> None:
    LOG.parent.mkdir(exist_ok=True)
    new = not LOG.exists()
    with LOG.open("a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["time", "ticker", "btc", "vol", "minutes_left", "outcome", "price", "model_prob",
                        "edge", "ordered", "filled", "real_order"])
        w.writerow([now.isoformat(), ticker, f"{btc:.2f}", f"{vol:.4f}", f"{minutes_left:.2f}", sig.outcome,
                    sig.price, f"{sig.prob:.4f}", f"{sig.edge:.4f}", count, filled, live])
