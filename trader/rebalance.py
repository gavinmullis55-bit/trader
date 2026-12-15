"""Turn target weights into orders."""
from __future__ import annotations

from dataclasses import dataclass

from . import config


@dataclass(frozen=True)
class Order:
    symbol: str
    side: str          # "buy" or "sell"
    notional: float    # dollars
    close: bool = False  # sell the entire position


def plan_orders(
    targets: dict[str, float],
    positions: dict[str, float],
    equity: float,
    drift_band: float = config.DRIFT_BAND,
    cash_buffer: float = config.CASH_BUFFER,
    min_order: float = config.MIN_ORDER_USD,
    managed: set[str] | None = None,
) -> list[Order]:
    """Orders that move `positions` (symbol -> dollars) to `targets` (symbol -> weight).

    Sells come first so their proceeds fund the buys. Positions within the drift
    band of their target are left alone, which makes repeated runs a no-op.
    Symbols outside `managed` are never touched.
    """
    managed = set(config.UNIVERSE) if managed is None else managed
    investable = equity * (1 - cash_buffer)
    sells, buys = [], []
    for symbol in sorted(managed):
        held = positions.get(symbol, 0.0)
        want = targets.get(symbol, 0.0) * investable
        diff = want - held
        if want == 0 and held > 0:
            sells.append(Order(symbol, "sell", round(held, 2), close=True))
        elif abs(diff) < max(drift_band * equity, min_order):
            continue
        elif diff < 0:
            sells.append(Order(symbol, "sell", round(-diff, 2)))
        else:
            buys.append(Order(symbol, "buy", round(diff, 2)))
    return sells + buys


def execute(broker, orders: list[Order]) -> None:
    sell_ids = []
    for order in (o for o in orders if o.side == "sell"):
        result = broker.close_position(order.symbol) if order.close else \
            broker.market_order(order.symbol, "sell", order.notional)
        sell_ids.append(result["id"])
    broker.wait_filled(sell_ids)
    for order in (o for o in orders if o.side == "buy"):
        broker.market_order(order.symbol, "buy", order.notional)
