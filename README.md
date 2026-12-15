# trader

A small trading bot that runs a monthly ETF momentum rotation, with a backtester
and an Alpaca executor. It trades on a paper (simulated money) account unless you
deliberately point it at a real one.

**No strategy is guaranteed to make money, and this one can lose it.** Read the
backtest section before putting real money behind it.

## The strategy

Once a month the bot ranks ten ETFs covering US, international and emerging-market
stocks, real estate, gold, commodities and Treasuries by their average 3, 6 and
12-month return. It holds the top three in equal weight. An ETF only gets its slot
if it is also beating short-term Treasuries (SHY); otherwise that third of the
portfolio waits in SHY. The parameters are in `trader/config.py`.

## Backtest

`python -m trader backtest`, run on 2026-12-15 with dividend-adjusted Yahoo Finance
prices and 5 bps of cost on every dollar traded:

| 2002-04 to 2026-12 | CAGR | Volatility | Sharpe | Max drawdown | Worst year |
|---|---|---|---|---|---|
| Momentum bot | 8.8% | 14.9% | 0.64 | -32.4% | -7.7% |
| SPY buy & hold | 9.5% | 19.0% | 0.58 | -55.2% | -36.8% |
| 60/40 SPY/IEF | 7.4% | 10.7% | 0.73 | -32.6% | -18.0% |

| 2016-01 to 2026-12 | CAGR | Volatility | Sharpe | Max drawdown | Worst year |
|---|---|---|---|---|---|
| Momentum bot | 8.6% | 14.0% | 0.67 | -20.3% | -7.7% |
| SPY buy & hold | 13.8% | 17.8% | 0.82 | -33.7% | -18.2% |
| 60/40 SPY/IEF | 8.9% | 10.5% | 0.86 | -21.3% | -16.7% |

What this says:

- Over the full period the bot earned slightly less than holding SPY, with much
  smaller losses in 2008 and 2022.
- Over the last eleven years it trailed SPY by about 5 points a year and roughly
  matched a 60/40 portfolio, with a similar drawdown.
- It turns the portfolio over about three times a year. In a taxable account those
  are short-term gains, which the backtest does not deduct.
- The backtest spends roughly its first year in cash while the lookback window fills.

## Usage

```
pip install -r requirements.txt
python -m pytest                   # tests
python -m trader backtest          # history, optionally --start 2016-01-01
python -m trader signal            # what the strategy wants to hold now
```

To trade, create a free account at alpaca.markets, generate **paper** API keys, then:

```
export ALPACA_API_KEY=...
export ALPACA_SECRET_KEY=...
python -m trader rebalance             # dry run: prints the orders
python -m trader rebalance --execute   # places them on the paper account
```

`rebalance` can be run any day. The signal only changes at month end and positions
within 5% of target are left alone, so most runs do nothing. It only touches the
eleven ETFs in its universe, only trades while the market is open, and refuses to
run while other orders are open.

The included GitHub Actions workflow runs `rebalance --execute` every weekday once
you add `ALPACA_API_KEY` and `ALPACA_SECRET_KEY` as repository secrets. Without
them it skips.

### Real money

Set `ALPACA_BASE_URL=https://api.alpaca.markets` with live keys and pass
`--execute --live`. Without `--live` the bot refuses to place orders on a
real-money account.
