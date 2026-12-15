"""Command line: python -m trader {backtest,signal,rebalance}"""
from __future__ import annotations

import argparse

import pandas as pd

from . import backtest, config, data
from .strategy import completed_months, momentum_scores, target_weights


def cmd_backtest(args) -> None:
    prices = data.load_prices(config.UNIVERSE, args.refresh)
    if args.start:
        # Keep a year of warm-up before the requested start so signals exist from day one.
        prices = prices[prices.index >= pd.Timestamp(args.start) - pd.DateOffset(months=14)]
    result = backtest.run(prices, cost_bps=args.cost_bps)
    if args.start:
        result = result[result.index >= args.start]
        result = result.assign(equity=result["equity"] / result["equity"].iloc[0])
    idx = result.index
    curves = {
        "Momentum bot": result["equity"],
        "SPY buy & hold": backtest.buy_and_hold(prices, {"SPY": 1.0}, idx),
        "60/40 SPY/IEF": backtest.buy_and_hold(prices, {"SPY": 0.6, "IEF": 0.4}, idx),
    }
    print(f"Backtest {idx[0].date()} to {idx[-1].date()}, costs {args.cost_bps} bps per dollar traded\n")
    print(f"{'':16}{'CAGR':>8}{'Vol':>8}{'Sharpe':>8}{'MaxDD':>9}{'WorstYr':>9}{'$1 ->':>9}")
    for name, curve in curves.items():
        s = backtest.stats(curve)
        print(f"{name:16}{s['cagr']:8.1%}{s['vol']:8.1%}{s['sharpe']:8.2f}"
              f"{s['max_drawdown']:9.1%}{s['worst_year']:9.1%}{curve.iloc[-1]:9.2f}")
    years = (idx[-1] - idx[0]).days / 365.25
    print(f"\nAnnual turnover: {result['turnover'].sum() / 2 / years:.0%} of the portfolio")


def current_targets(refresh: bool) -> tuple[pd.Series, pd.Series, pd.Timestamp]:
    prices = data.load_prices(config.UNIVERSE, refresh)
    history = completed_months(prices, pd.Timestamp.now())
    return target_weights(history), momentum_scores(history), history.index[-1]


def cmd_signal(args) -> None:
    weights, scores, asof = current_targets(args.refresh)
    print(f"Signal as of {asof.date()} close\n")
    print(f"{'Symbol':8}{'Momentum':>10}{'Target':>9}")
    for symbol in scores.sort_values(ascending=False).index:
        target = f"{weights[symbol]:.0%}" if weights[symbol] else "-"
        print(f"{symbol:8}{scores[symbol]:10.1%}{target:>9}")


def cmd_rebalance(args) -> None:
    from .broker import Alpaca
    from .rebalance import execute, plan_orders

    broker = Alpaca()
    if args.execute and not broker.is_paper and not args.live:
        raise SystemExit("This is a real-money account. Re-run with --live to confirm.")
    weights, _, asof = current_targets(refresh=True)
    targets = {s: w for s, w in weights.items() if w > 0}
    equity = broker.equity()
    orders = plan_orders(targets, broker.positions(), equity)
    account = "PAPER" if broker.is_paper else "LIVE"
    print(f"[{account}] equity ${equity:,.2f}; signal as of {asof.date()}; "
          f"targets {', '.join(f'{s} {w:.0%}' for s, w in targets.items())}")
    if not orders:
        print("Portfolio is on target. Nothing to do.")
        return
    for o in orders:
        print(f"  {o.side.upper():4} {o.symbol:5} ${o.notional:,.2f}{' (close position)' if o.close else ''}")
    if not args.execute:
        print("Dry run. Add --execute to place these orders.")
        return
    if not broker.market_is_open():
        print("Market is closed. No orders placed.")
        return
    if broker.open_orders():
        print("There are open orders already. No orders placed.")
        return
    execute(broker, orders)
    print("Orders placed.")


def main() -> None:
    parser = argparse.ArgumentParser(prog="trader", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("backtest", help="simulate the strategy on history")
    p.add_argument("--start", help="first date to report, YYYY-MM-DD")
    p.add_argument("--cost-bps", type=float, default=config.COST_BPS)
    p.add_argument("--refresh", action="store_true", help="re-download prices")
    p.set_defaults(func=cmd_backtest)

    p = sub.add_parser("signal", help="show what the strategy wants to hold now")
    p.add_argument("--refresh", action="store_true")
    p.set_defaults(func=cmd_signal)

    p = sub.add_parser("rebalance", help="move the Alpaca account to the target portfolio")
    p.add_argument("--execute", action="store_true", help="place orders (default is a dry run)")
    p.add_argument("--live", action="store_true", help="allow orders on a real-money account")
    p.set_defaults(func=cmd_rebalance)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
