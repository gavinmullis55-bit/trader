# kalshi_bot

A trading bot for Kalshi's hourly Bitcoin markets ("Bitcoin price above $X at 3pm?",
series `KXBTCD`), with a backtester that replays real recorded Kalshi quotes.

**In its backtest this strategy loses money. Do not run it with real money as is.**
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

## Usage

```
pip install -r requirements.txt
python -m pytest                       # tests
python -m kalshi_bot backtest          # downloads ~3 weeks of history on first run (about 10-60 min)
python -m kalshi_bot run               # dry run on live prices: prints trades, places none, needs no keys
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
