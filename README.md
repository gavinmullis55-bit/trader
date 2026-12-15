# kalshi_bot

A daily trading bot for Kalshi's crypto perpetual futures, plus the research behind
it. Several other strategies were tested and rejected (below).

## The daily bot: BTC + ETH trend portfolio

`python -m kalshi_bot trend` runs once a day. It holds Kalshi's two most liquid
perps, `KXBTCPERP` and `KXETHPERP` (by far the largest open interest and volume),
with half the account in each:

- **Direction:** the average sign of each coin's 20, 60 and 120-day returns, so it
  is long in uptrends and short in downtrends.
- **Size:** scaled so each position aims for 30% annualized volatility
  (30-day realized), capped at 1× that coin's half of the account, in 10% steps,
  then **doubled** (`RISK_MULT = 2.0` in `trend.py`): up to 2× leverage, on average
  about 0.7× the account in total.
- **Orders:** immediate-or-cancel limits 0.2% through the best price; flips close
  first with reduce-only orders. Each coin is capped at `PERP_MAX_NOTIONAL` ($1,000
  by default).

**Evidence, after 0.17% per trade (assumed 0.12% fee + slippage) and funding:**

| Test | Result |
|---|---|
| Backtest 2018–2026 (Coinbase prices), 2× risk (as run) | +42.7%/yr, Sharpe 0.98, **worst fall −50%**, worst year −13% |
| Same at 1× risk (`RISK_MULT = 1`) | +22.8%/yr, worst fall −28%, one losing year (2022: −4%, while BTC fell 64%) |
| 2021–2026 only | 2×: +23.2%/yr, worst fall −50%; 1×: +13.9%/yr, worst fall −28% |
| First half / second half | 2016–2020: +71%/yr; 2021–2026: +14%/yr (holding BTC+ETH: +12%/yr with a −76% fall) |
| Other lookback periods | positive with 8 of 9 alternative lookback sets on BTC and on ETH |
| Doubled trading costs | still positive (+14%/yr from 2021 without volatility targeting) |
| Replay on Kalshi's own perp prices, 4 Jun – 15 Dec 2026 (1×) | $1,000 → $1,191 (+19.2%), worst fall −9.2%, including real spreads and funding |
| Forward paper trading | started 15 Dec 2026 at 1×, 2× from 16 Dec; one row per day in `results/paper_ledger.csv` |

**Limits of this evidence:**

- **It can and will lose money for months at a time.** The second half of history
  earned far less than the first.
- **Recent profits came from a falling market.** Since June, BTC fell about 29% and
  the bot was mostly short.
- **2× risk means 2× the losses.** The backtest's worst fall was half the account,
  and a fall like that can come in weeks. Set `RISK_MULT = 1` to go back.
- **Kalshi's margin rules for 2× are unchecked.** Orders the account can't margin are
  rejected; confirm the margin requirement before going live.
- **The fee rate is unconfirmed.** Kalshi's own fee endpoint needs a logged-in key;
  check it before going live.
- **Only forward results are untouched by hindsight.** The paper ledger is the real
  test: give it months before trusting it with real money.

```
python -m kalshi_bot trend             # dry run: today's targets and orders, no keys needed
python -m kalshi_bot paper             # advance the paper account one day on live Kalshi prices
python -m kalshi_bot trend --demo      # Kalshi demo exchange, fake money
python -m kalshi_bot trend --live      # real money (needs perps enabled on your account)
```

Run `trend` once a day shortly after 00:00 UTC, for example from cron. The scheduled
daily task runs `paper` and `research` and commits the results.

## Other strategies tested

### Hourly and 15-minute BTC event contracts (rejected)

`python -m kalshi_bot run` trades these markets (`--market hourly` or `--market 15m`).
Every 15 seconds it:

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

#### Backtest results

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

#### 15-minute backtest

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

### Single-coin BTC perp trend, including short-only (superseded)

Kalshi also lists perpetual futures, so you can short BTC directly with
`KXBTCPERP` (one contract is 0.0001 BTC). The first version ran a single-coin
trend rule on it. The BTC + ETH portfolio above replaces it.

**The rule.** It averages the direction of BTC's 20, 60 and 120-day returns, a
standard time-series-momentum signal. I chose it before testing and haven't fitted
it to the results. It was tested in two modes: short when the trend is down and flat
otherwise, or long in uptrends and short in downtrends. Each held at most 1× equity.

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

The daily bot keeps the short-only behavior as an option:
`python -m kalshi_bot trend --short-only`.

### Other markets: Kalshi index/metal/energy/FX perps and stock ETFs on Alpaca (rejected)

Tested Dec 2026 with rules fixed before running, daily data 2006–2026, trading at the
next day's open. Buying and holding SPY made +10.5%/yr over the same period.

| Strategy | Costs | Result 2006–2026 | 2021–2026 |
|---|---|---|---|
| Trend across Kalshi's index, metal, energy and FX perps (ETF prices as proxies) | 0.17%/trade | −4.6%/yr | worse |
| Same plus 10 coins | 0.17%/trade | +0.3%/yr (+19.7% before costs) | −8.5%/yr |
| Trend across 20 stock, bond, commodity and FX ETFs on Alpaca, 15% vol, ≤2× | 0.02%/trade, 7% margin interest | +3.8%/yr, worst fall −33% | −0.5%/yr |
| Same at 30% vol, ≤4× | same | +0.5%/yr, worst fall −66% | −7.6%/yr |
| Buy index dips (SPY/QQQ/IWM/DIA: RSI(2) < 10 above the 200-day average, sell above the 5-day), 1× | same | +3.0%/yr, worst fall −15% | +4.6%/yr |
| Same, 2× | same | +5.2%/yr, worst fall −30% | +8.8%/yr |
| Intraday momentum, SPY/QQQ last half hour | any | no edge before costs (t −1.1 / −0.7) | |

Outside crypto, these markets move too little for trend signals to beat Kalshi's fees.
Alpaca's costs are low enough, but none of the strategies beat holding SPY. Dip-buying
is the steadiest, but it is in the market only 22% of days.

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

Trading (the `trend` bot or the event-contract `run` bot) needs an API key. On
Kalshi go to Account & security → API Keys, create a key, and save the private key
file. Then:

```
export KALSHI_API_KEY_ID=...
export KALSHI_PRIVATE_KEY_PATH=~/kalshi-key.pem
python -m kalshi_bot run --demo        # Kalshi's demo exchange, fake money (needs demo keys from demo.kalshi.co)
python -m kalshi_bot run --live        # real money
python -m kalshi_bot trend --demo      # the daily perps bot on the demo exchange
```

Every signal is appended to `logs/trades.csv`.

## Layout

- `kalshi_bot/kalshi.py`: API client (request signing, market data, V2 orders, positions)
- `kalshi_bot/spot.py`: Coinbase BTC-USD prices
- `kalshi_bot/model.py`: volatility, probability, fee and the buy decision
- `kalshi_bot/bot.py`: live loop and risk limits
- `kalshi_bot/history.py`, `kalshi_bot/backtest.py`: historical data and simulation
- `kalshi_bot/perps.py`: perpetual futures (margin) API client
- `kalshi_bot/trend.py`: trend signal, volatility targeting, backtests and order planning
- `kalshi_bot/trend_bot.py`: the daily bot (live and dry run) and the paper account
- `kalshi_bot/research.py`: the daily strategy research report
