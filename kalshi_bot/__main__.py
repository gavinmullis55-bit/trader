"""python -m kalshi_bot {backtest,run}"""
from __future__ import annotations

import argparse

from . import config


def cmd_backtest(args) -> None:
    from . import backtest, history

    spec = config.MARKETS[args.market]
    quotes, btc = (history.load_15m if args.market == "15m" else history.load)(args.days)
    days = quotes["event"].nunique() * spec["minutes"] / 1440
    print(f"{spec['series']}: {quotes['event'].nunique()} events ({days:.1f} days), "
          f"{quotes['ticker'].nunique()} markets, {len(quotes):,} market-minutes\n")
    for lag in (1, 0):
        q = backtest.add_model(quotes, btc, lag=lag, vol_mult=args.vol_mult)
        label = "bot sees BTC 1 minute late (realistic)" if lag else "bot sees BTC instantly (optimistic)"
        print(f"== {label}")
        print("Brier score, lower is better:")
        print(backtest.calibration(q, spec["min_left"], spec["max_left"]).round(4).to_string(), "\n")
        for edge in args.edges:
            p = backtest.Params(lag=lag, min_edge=edge, vol_mult=args.vol_mult,
                                min_left=spec["min_left"], max_left=spec["max_left"])
            s = backtest.summarize(backtest.simulate(q, p), days)
            if not s["trades"]:
                print(f"min edge {edge:.2f}: no trades")
                continue
            print(f"min edge {edge:.2f}: {s['trades']:5d} trades, {s['contracts']:6d} contracts, "
                  f"win {s['win_rate']:.0%}, avg price {s['avg_price']:.2f}, "
                  f"expected edge {s['avg_model_edge']:+.3f}, realized {s['realized_per_contract']:+.3f}/contract, "
                  f"P&L ${s['pnl']:+,.2f} (${s['pnl_per_day']:+,.2f}/day, t={s['t_stat']:+.1f}), "
                  f"worst day ${s['worst_day']:+,.2f}")
        print()


def cmd_run(args) -> None:
    from .bot import Bot
    from .kalshi import Kalshi

    if args.live and args.demo:
        raise SystemExit("Pick one of --demo and --live.")
    if args.live or args.demo:
        client = Kalshi.from_env(demo=args.demo)
        if args.live:
            print("WARNING: this strategy lost money in its backtest (see README). Ctrl-C now unless you "
                  "have evidence it has an edge.")
            print(f"REAL MONEY. Balance ${client.balance():,.2f}. Limits: ${config.MAX_RISK_PER_EVENT:.0f} "
                  f"at risk per hour, ${config.MAX_DAILY_LOSS:.0f} max daily loss.")
        Bot(client, trade=True, market=args.market).run()
    else:
        Bot(Kalshi(), trade=False, market=args.market).run()


def main() -> None:
    parser = argparse.ArgumentParser(prog="kalshi_bot", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("backtest", help="replay the strategy on recorded Kalshi quotes")
    p.add_argument("--market", choices=list(config.MARKETS), default="hourly")
    p.add_argument("--days", type=int, default=21)
    p.add_argument("--edges", type=float, nargs="+", default=[0.02, 0.04, 0.06, 0.10])
    p.add_argument("--vol-mult", type=float, default=config.VOL_MULT)
    p.set_defaults(func=cmd_backtest)

    p = sub.add_parser("run", help="trade the live market (dry run unless --demo or --live)")
    p.add_argument("--market", choices=list(config.MARKETS), default="hourly")
    p.add_argument("--demo", action="store_true", help="trade on Kalshi's demo exchange (fake money)")
    p.add_argument("--live", action="store_true", help="trade real money")
    p.set_defaults(func=cmd_run)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
