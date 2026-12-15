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


def cmd_trend_backtest(args) -> None:
    from datetime import datetime, timezone

    import pandas as pd

    from . import spot, trend
    from .perps import Perps

    now = datetime.now(timezone.utc)
    closes = spot.daily_closes(datetime(2015, 7, 21, tzinfo=timezone.utc), now)
    closes = closes[closes.index < pd.Timestamp(now).tz_convert(None).normalize()]
    public = Perps("https://api.elections.kalshi.com/trade-api/v2")
    rates = pd.DataFrame(public.funding_history(config.PERP_TICKER["prod"], int(datetime(2026, 5, 1).timestamp()),
                                                int(now.timestamp())))
    rates["day"] = pd.to_datetime(rates["funding_time"]).dt.tz_localize(None).dt.normalize()
    funding = rates.groupby("day")["funding_rate"].sum()
    print(f"BTC daily closes {closes.index[0].date()} to {closes.index[-1].date()}; Kalshi funding from "
          f"{funding.index[0].date()} (zero assumed before); costs {trend.TAKER_FEE + trend.SLIPPAGE:.2%} per side")
    from . import research
    coins = {c: research.coin_closes(c, now) for c in trend.PORTFOLIO}
    funds = {c: research.funding_by_day(public, f"KX{c}PERP", now) for c in trend.PORTFOLIO}
    portfolio = trend.portfolio_backtest(coins, funds)["equity"]
    for start in args.starts:
        print(f"\nFrom {start}:{'CAGR':>30}{'Total':>10}{'Vol':>8}{'Sharpe':>8}{'MaxDD':>9}")
        hold = closes[closes.index >= start]
        curves = {"Buy and hold BTC": hold / hold.iloc[0]}
        for mode, name in (("short", "Short or flat"), ("longshort", "Long or short")):
            eq = trend.backtest(closes, mode, funding=funding)["equity"]
            eq = eq[eq.index >= start]
            curves[name] = eq / eq.iloc[0]
        eq = portfolio[portfolio.index >= start]
        curves[f"DAILY BOT: BTC+ETH, {trend.RISK_MULT:g}x risk"] = eq / eq.iloc[0]
        for name, eq in curves.items():
            s = trend.stats(eq)
            print(f"  {name:28}{s['cagr']:9.1%}{s['total']:10.0%}{s['vol']:8.1%}{s['sharpe']:8.2f}{s['max_dd']:9.1%}")


def cmd_trend_run(args) -> None:
    from .trend_bot import run_live

    if args.live and args.demo:
        raise SystemExit("Pick one of --demo and --live.")
    dry = None if (args.live or args.demo) else args.equity
    run_live(demo=args.demo, short_only=args.short_only, dry_equity=dry)


def cmd_paper(args) -> None:
    from .trend_bot import paper_step

    row = paper_step(args.start_equity)
    print(f"Paper account: ${row['equity']:,.2f} ({row['return_since_start']:+.2%} since start); "
          f"signal from {row['signal_date']} close; trades: {row['trades'] or 'none'}")


def cmd_research(args) -> None:
    from . import research

    path = research.run(args.days_hourly, args.days_15m)
    print(path.read_text())
    print(f"Saved {path}")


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

    p = sub.add_parser("trend-backtest", help="backtest the BTC perp trend strategies")
    p.add_argument("--starts", nargs="+", default=["2016-01-01", "2021-01-01", "2026-06-03"])
    p.set_defaults(func=cmd_trend_backtest)

    p = sub.add_parser("trend", help="the daily bot: move the BTC + ETH perp positions to today's targets")
    p.add_argument("--short-only", action="store_true", help="never go long (backtests worse)")
    p.add_argument("--demo", action="store_true", help="Kalshi demo exchange (fake money)")
    p.add_argument("--live", action="store_true", help="real money")
    p.add_argument("--equity", type=float, default=1000.0, help="equity to assume in a dry run")
    p.set_defaults(func=cmd_trend_run)

    p = sub.add_parser("paper", help="advance the paper-trading account one day on live Kalshi prices")
    p.add_argument("--start-equity", type=float, default=1000.0)
    p.set_defaults(func=cmd_paper)

    p = sub.add_parser("research", help="backtest every strategy on fresh data and write results/<date>.md")
    p.add_argument("--days-hourly", type=int, default=21)
    p.add_argument("--days-15m", type=int, default=58)
    p.set_defaults(func=cmd_research)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
