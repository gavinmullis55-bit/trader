# kalshi_bot

A trading bot for Kalshi's Bitcoin markets, with a backtester that replays real
recorded Kalshi quotes. It trades two series, chosen with `--market`:

- `hourly` (`KXBTCD`): "Bitcoin price above $X at 3pm?", about 190 strikes every $100.
- `15m` (`KXBTC15M`): "BTC up or down in the next 15 minutes?", one market per
  window, struck at the opening price.

**In its backtests this strategy loses money on both series. Do not run it with
real money as is.**
The numbers are below.

## How it works

Every 15 seconds the bot:

1. Finds the current hour's event and the strikes within $800 of BTC's price.
2. Estimates BTC volatility from the last three hours of Coinbase one-minute prices.
3. Computes the probability that BTC settles above each strike. Kalshi settles on
   the 60-second average of the CF Benchmarks index just before the hour.
4. Buys YES or NO when that probability beats the ask by more than the taker fee
   (7% × price × (1 − price)) plus a 4¢ margin.
5. Places immediate-or-cancel orders, sized by book depth and risk limits, and
   holds them to settlement.

Risk limits are in `kalshi_bot/config.py`: 10 contracts per order, 30 per market,
$50 at risk per hour, and a stop for the rest of the UTC day after a $100 loss.

## Backtest results

`python -m kalshi_bot backtest` covers 492 settled hours from 24 Nov to 15 Dec 2026:
8,092 markets and 481,218 market-minutes of Kalshi best bid/ask, scored against the
real settlements. Each trade buys at the quoted ask when the model sees an edge.

| Setting | Contracts | Realized per contract | P&L over 20.5 days |
|---|---|---|---|
| Realistic (bot sees BTC 1 minute late), 4¢ min edge | 69,173 | −1.8¢ | −$1,233 |
| Realistic, 10¢ min edge | 55,577 | −1.7¢ | −$936 |
| Optimistic (bot sees BTC instantly), 4¢ min edge | 62,838 | −3.0¢ | −$1,906 |

On paper the model expected +7¢ per contract; it realized −1.8¢. The gap is the
model being wrong, not the market. On the same market-minutes, the market's mid
price predicted the outcome better than the model (Brier score 0.1506 vs 0.1569;
lower is better).

Other things checked:

- **Price source:** Coinbase tracks the settlement index closely (median gap $3,
  typical gap about $24), so that mismatch isn't the cause.
- **Volatility scaling:** scaling the estimate from 0.6× to 1.2× never beat the
  market's own accuracy. The best P&L (+$308 at 0.7×) was picked after seeing the
  results and is indistinguishable from luck (t = +0.7).

The current markets are priced about as well as a textbook model can price them, and
they're too efficient for this approach to beat after fees. Making money here would
need something the market doesn't already have: faster data, a better volatility
forecast, or earning the spread as a market maker instead of paying it.

## 15-minute backtest

`python -m kalshi_bot backtest --market 15m --days 58` covers 5,504 settled windows
from 18 Oct to 15 Dec 2026.

| Setting, 4¢ min edge | Contracts | Realized per contract | P&L over 57 days |
|---|---|---|---|
| Realistic (bot sees BTC 1 minute late) | 146,540 | −1.6¢ | −$2,408 |
| Optimistic (bot sees BTC instantly) | 80,430 | −0.2¢ | −$126 |

The market's mid price beat the model again (Brier score 0.1907 vs 0.2104 with the
1-minute delay, and 0.1931 instantly). In these markets speed matters most: before
fees, the realistic version is about breakeven and the instant version makes about
+1.4¢ per contract. Kalshi's fee then takes that away. Trading the same contracts
through Coinbase adds a broker fee on top of Kalshi's.

## Perps trend bot (shorting BTC)

Kalshi also lists perpetual futures, so you can short BTC directly with
`KXBTCPERP` (one contract is 0.0001 BTC). `python -m kalshi_bot trend` runs a
daily trend-following rule on it.

**The rule.** It averages the direction of BTC's 20, 60 and 120-day returns, a
standard time-series-momentum signal. I chose it before testing and haven't fitted
it to the results. There are two modes:

- `--mode short` is short when the trend is down and flat otherwise.
- `--mode longshort` (the default) is long in uptrends and short in downtrends.

**Size and orders.** The position is at most 1× the account's equity, so there is
no leverage, and it is capped at $1,000 of BTC by `PERP_MAX_NOTIONAL` in
`config.py`. Orders are immediate-or-cancel limits 0.2% through the best price, and
closing orders are reduce-only.

**Backtest.** `python -m kalshi_bot trend-backtest` uses Coinbase BTC daily closes
and Kalshi's real funding since the 3 June 2026 launch (assumed zero before). It
charges 0.17% per trade: an assumed 0.12% taker fee plus 0.05% slippage.

| From | Buy and hold BTC | Short or flat | Long or short |
|---|---|---|---|
| 2016 (CAGR / max drawdown) | 52.9% / −84% | −5.2% / −75% | 56.3% / −53% |
| 2021 | 7.7% / −77% | −5.2% / −61% | 17.5% / −49% |
| 3 Jun 2026 (total) | −29% | +25% | +23% |

What this says:

- **Short or flat** made money only in falling years: 2018, and 2026 since the
  perp launched. Over ten years it lost money. A short-only bot is a bet that BTC
  keeps falling.
- **Long or short** beat holding BTC with smaller drawdowns. Its edge from 2021 is
  modest (Sharpe 0.58), and it still fell about 50% at its worst.
- **Funding:** charging longs about 11% a year in funding before June 2026 barely
  changes the result (16.6% CAGR from 2021).
- **Costs:** doubling trading costs cuts the 2021-on CAGR to 7.9%.

**Unverified assumptions.**

- The 0.12% fee is from third-party sources; Kalshi's own fee endpoint requires a
  logged-in key.
- Perps on production are rolling out to members gradually; `GET /margin/enabled`
  tells you whether your account has them.

**Running it.** Run it once a day shortly after 00:00 UTC, for example from cron:

```
python -m kalshi_bot trend                  # dry run: prints today's target and orders
python -m kalshi_bot trend --demo           # demo exchange (KXBTCPERP1), fake money
python -m kalshi_bot trend --live           # real money
python -m kalshi_bot trend --mode short     # short-or-flat instead
```

## Daily strategy research

`python -m kalshi_bot research` refreshes the data and backtests a fixed slate of
strategies:

- favorite and longshot price bands on the hourly and 15-minute BTC markets
- the volatility model
- trend rules on six coins' perps, plus an equal-weight basket of them
- BTC funding carry: short only while funding is positive

It writes `results/<date>.md`, copies it to `results/latest.md`, and appends to
`results/history.csv`, so a result can be watched across many days instead of
trusted after one. A scheduled task runs it daily and commits the report.

The favorite/longshot rows test the bias that Bürgi, Deng and Whelan found in
Kalshi transaction data ("Makers and Takers: The Economics of the Kalshi Prediction
Market", 2025): cheap contracts lose heavily, while expensive ones earn slightly
positive returns.

## Usage

```
pip install -r requirements.txt
python -m pytest                       # tests
python -m kalshi_bot backtest          # downloads ~3 weeks of history on first run (about 10-60 min)
python -m kalshi_bot backtest --market 15m --days 58
python -m kalshi_bot run               # dry run on live prices: prints trades, places none, needs no keys
python -m kalshi_bot run --market 15m  # same for the 15-minute markets
```

Trading needs an API key. On Kalshi go to Account & security → API Keys, create a
key, and save the private key file. Then:

```
export KALSHI_API_KEY_ID=...
export KALSHI_PRIVATE_KEY_PATH=~/kalshi-key.pem
python -m kalshi_bot run --demo        # Kalshi's demo exchange, fake money (needs demo keys from demo.kalshi.co)
python -m kalshi_bot run --live        # real money
```

Every signal is appended to `logs/trades.csv`.

## Layout

- `kalshi_bot/kalshi.py`: API client (request signing, market data, V2 orders, positions)
- `kalshi_bot/spot.py`: Coinbase BTC-USD prices
- `kalshi_bot/model.py`: volatility, probability, fee and the buy decision
- `kalshi_bot/bot.py`: live loop and risk limits
- `kalshi_bot/history.py`, `kalshi_bot/backtest.py`: historical data and simulation
- `kalshi_bot/perps.py`: perpetual futures (margin) API client
- `kalshi_bot/trend.py`, `kalshi_bot/trend_bot.py`: trend signal, backtest, order planning and the daily run
