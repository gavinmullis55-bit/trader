"""All tunable numbers in one place."""

SERIES = "KXBTCD"           # Kalshi "Bitcoin price above/below", one event per hour
STRIKE_STEP = 100.0         # strikes are every $100, tickers end in -T{strike - 0.01}

# Fees. Kalshi's quadratic fee: rate * contracts * price * (1 - price).
# Takers pay 0.07; makers pay a quarter of that. Verify against kalshi.com/fee-schedule.
TAKER_FEE_RATE = 0.07

# Model
VOL_HALFLIFE_MIN = 30       # EWMA half-life of one-minute variance
VOL_LOOKBACK_MIN = 180      # minutes of spot history used for the volatility estimate
VOL_FLOOR = 0.20            # annualized; never assume BTC is calmer than this
VOL_MULT = 1.0              # scale the estimate up for fatter tails
SETTLE_WINDOW_MIN = 1.0     # settlement is a 60-second average of the index

# Entry rules
MIN_EDGE = 0.04             # required (model prob - price - fee), in dollars per contract
MIN_PRICE = 0.08            # skip long shots and near-certainties: model error dominates there
MAX_PRICE = 0.92
MIN_MINUTES_LEFT = 3        # stop opening positions this close to settlement
MAX_MINUTES_LEFT = 55

# Risk limits (live)
CONTRACTS_PER_ORDER = 10
MAX_CONTRACTS_PER_MARKET = 30
MAX_RISK_PER_EVENT = 50.0   # dollars at risk across one hour's markets
MAX_DAILY_LOSS = 100.0      # stop trading for the day after losing this much
POLL_SECONDS = 15
